import os
import tempfile
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite:///" + str(Path(tempfile.mkdtemp()) / "test.db")
os.environ["ADMIN_PASSWORD"] = "test-password"
os.environ["SECRET_KEY"] = "test-secret"
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from backend.app import main
from backend.app.main import app

anon = TestClient(app)  # never logged in
client = TestClient(app)  # logged in: the gate turns everything else away
_token = client.post("/api/login", json={"password": "test-password"}).json()["token"]
client.headers["Authorization"] = "Bearer " + _token


@pytest.fixture(scope="module")
def admin():
    return {"Authorization": "Bearer " + _token}


@pytest.fixture
def workspace(admin):
    """A fresh application with one service and one member, removed afterwards."""
    created = client.post(
        "/api/apps", json={"name": "Shop", "environment": "Staging"}, headers=admin
    ).json()
    base = f"/api/apps/{created['id']}"
    service = client.post(
        base + "/services", json={"name": "Checkout"}, headers=admin
    ).json()
    member = client.post(
        base + "/members", json={"name": "Dana Lee", "role": "SRE"}, headers=admin
    ).json()
    yield {"base": base, "service": service, "member": member}
    client.delete(base, headers=admin)


def new_incident(workspace, admin, **extra):
    body = {
        "title": "Checkout is slow",
        "description": "Payments time out",
        "priority": "HIGH",
        "service_id": workspace["service"]["id"],
        "assignee_id": workspace["member"]["id"],
        **extra,
    }
    return client.post(workspace["base"] + "/incidents", json=body, headers=admin)


# --- Login -------------------------------------------------------------------
def test_login_and_token_checks(admin):
    assert anon.post("/api/login", json={"password": "nope"}).status_code == 401
    assert anon.post("/api/apps", json={"name": "X"}).status_code == 401
    bad = {"Authorization": "Bearer abc.def"}
    assert anon.post("/api/apps", json={"name": "X"}, headers=bad).status_code == 401
    wrong_scheme = {"Authorization": admin["Authorization"].replace("Bearer", "Basic")}
    assert (
        anon.post("/api/apps", json={"name": "X"}, headers=wrong_scheme).status_code
        == 401
    )
    expired = main.base64.urlsafe_b64encode(b"1").decode() + "." + main._sign("1")
    assert main.token_is_valid(expired) is False


def test_nothing_is_readable_without_logging_in(workspace):
    base = workspace["base"]
    for url in [
        "/api/apps",
        base,
        base + "/services",
        base + "/members",
        base + "/incidents",
        base + "/incidents/1041",
        base + "/dashboard",
        "/api/no-such-route",
    ]:
        response = anon.get(url)
        assert response.status_code == 401, url
        assert response.json() == {"detail": "Login required"}
    assert (
        anon.get("/api/apps", headers={"Authorization": "Bearer x.y"}).status_code
        == 401
    )


def test_open_endpoints_need_no_login():
    assert anon.get("/health").status_code == 200
    assert anon.get("/ready").status_code == 200
    assert anon.get("/metrics").status_code == 200
    assert anon.get("/").status_code == 200
    assert (
        anon.post("/api/login", json={"password": "test-password"}).status_code == 200
    )
    # A browser preflight carries no token and must reach the CORS layer.
    preflight = anon.options(
        "/api/apps",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert preflight.status_code == 200


def test_every_change_needs_admin(workspace):
    base = workspace["base"]
    service, member = workspace["service"]["id"], workspace["member"]["id"]
    changes = [
        ("patch", base, {"name": "Y"}),
        ("delete", base, None),
        ("post", base + "/services", {"name": "Y"}),
        ("patch", f"{base}/services/{service}", {"name": "Y"}),
        ("delete", f"{base}/services/{service}", None),
        ("post", base + "/members", {"name": "Y"}),
        ("patch", f"{base}/members/{member}", {"name": "Y"}),
        ("delete", f"{base}/members/{member}", None),
        ("post", base + "/incidents", {"title": "Y"}),
        ("patch", base + "/incidents/1041", {"status": "OPEN"}),
        ("delete", base + "/incidents/1041", None),
    ]
    for method, url, body in changes:
        response = getattr(anon, method)(url, **({"json": body} if body else {}))
        assert response.status_code == 401, (method, url)


# --- Applications ------------------------------------------------------------
def test_application_crud(admin):
    created = client.post(
        "/api/apps",
        json={"name": " Billing ", "description": "Invoices"},
        headers=admin,
    )
    assert created.status_code == 201
    app_json = created.json()
    assert app_json["name"] == "Billing" and app_json["environment"] == "Production"
    url = "/api/apps/" + str(app_json["id"])
    assert client.get(url).json()["description"] == "Invoices"
    assert any(a["id"] == app_json["id"] for a in client.get("/api/apps").json())
    updated = client.patch(url, json={"environment": "Staging"}, headers=admin).json()
    assert updated["environment"] == "Staging" and updated["name"] == "Billing"
    assert client.delete(url, headers=admin).status_code == 204
    assert client.get(url).status_code == 404
    assert client.patch(url, json={"name": "Z"}, headers=admin).status_code == 404
    assert (
        client.post("/api/apps", json={"name": " "}, headers=admin).status_code == 422
    )


def test_deleting_an_application_removes_everything_in_it(workspace, admin):
    incident = new_incident(workspace, admin).json()
    assert client.delete(workspace["base"], headers=admin).status_code == 204
    assert client.get(workspace["base"] + "/incidents").status_code == 404
    with main.engine.connect() as conn:
        left = conn.execute(
            text("SELECT COUNT(*) FROM incidents WHERE id=:id"), {"id": incident["id"]}
        ).scalar()
    assert left == 0


# --- Services and members ---------------------------------------------------
def test_service_crud_and_rules(workspace, admin):
    base = workspace["base"]
    sid = workspace["service"]["id"]
    assert client.get(base + "/services").json()[0]["active_incidents"] == 0
    duplicate = client.post(
        base + "/services", json={"name": "checkout"}, headers=admin
    )
    assert duplicate.status_code == 409
    other = client.post(
        base + "/services", json={"name": "Search"}, headers=admin
    ).json()
    clash = client.patch(
        f"{base}/services/{other['id']}", json={"name": "Checkout"}, headers=admin
    )
    assert clash.status_code == 409
    renamed = client.patch(
        f"{base}/services/{sid}", json={"description": "Pay"}, headers=admin
    )
    assert renamed.json()["description"] == "Pay"
    assert (
        client.patch(
            f"{base}/services/{sid}", json={"name": "Checkout"}, headers=admin
        ).status_code
        == 200
    )
    incident = new_incident(workspace, admin).json()
    assert client.get(base + "/services").json()[0]["active_incidents"] == 1
    blocked = client.delete(f"{base}/services/{sid}", headers=admin)
    assert blocked.status_code == 409
    client.delete(f"{base}/incidents/{incident['id']}", headers=admin)
    assert client.delete(f"{base}/services/{sid}", headers=admin).status_code == 204
    assert client.delete(f"{base}/services/{sid}", headers=admin).status_code == 404


def test_member_crud_and_unassign_on_delete(workspace, admin):
    base = workspace["base"]
    mid = workspace["member"]["id"]
    assert client.get(base + "/members").json()[0]["role"] == "SRE"
    changed = client.patch(
        f"{base}/members/{mid}", json={"role": "Lead"}, headers=admin
    )
    assert changed.json()["role"] == "Lead"
    incident = new_incident(workspace, admin).json()
    assert incident["assignee"] == "Dana Lee"
    assert client.delete(f"{base}/members/{mid}", headers=admin).status_code == 204
    kept = client.get(f"{base}/incidents/{incident['id']}").json()
    assert kept["assignee"] == "Unassigned" and kept["assignee_id"] is None
    assert (
        client.patch(
            f"{base}/members/{mid}", json={"name": "Z"}, headers=admin
        ).status_code
        == 404
    )


# --- Incidents ---------------------------------------------------------------
def test_incident_lifecycle(workspace, admin):
    base = workspace["base"]
    response = new_incident(workspace, admin)
    assert response.status_code == 201
    item = response.json()
    assert item["status"] == "OPEN" and item["category"] == "Checkout"
    url = f"{base}/incidents/{item['id']}"
    assert client.get(url).json()["title"] == "Checkout is slow"
    resolved = client.patch(url, json={"status": "RESOLVED"}, headers=admin).json()
    assert resolved["status"] == "RESOLVED"
    edited = client.patch(
        url,
        json={"title": "Edited", "priority": "LOW", "assignee_id": None},
        headers=admin,
    ).json()
    assert edited["title"] == "Edited" and edited["assignee"] == "Unassigned"
    assert client.get(base + "/dashboard").json() == {
        "total": 1,
        "open": 0,
        "investigating": 0,
        "resolved": 1,
    }
    assert [i["id"] for i in client.get(base + "/incidents").json()] == [item["id"]]
    assert client.delete(url, headers=admin).status_code == 204
    assert client.get(url).status_code == 404
    assert client.delete(url, headers=admin).status_code == 404


def test_incident_validation(workspace, admin):
    base = workspace["base"]
    assert new_incident(workspace, admin, title=" ").status_code == 422
    assert new_incident(workspace, admin, priority="INVALID").status_code == 422
    assert new_incident(workspace, admin, service_id=999999).status_code == 422
    assert new_incident(workspace, admin, assignee_id=999999).status_code == 422
    item = new_incident(workspace, admin, assignee_id=None).json()
    assert item["assignee"] == "Unassigned"
    url = f"{base}/incidents/{item['id']}"
    for body in [
        {"status": "INVALID"},
        {"status": None},
        {"title": None},
        {"service_id": None},
        {"service_id": 999999},
        {"assignee_id": 999999},
    ]:
        assert client.patch(url, json=body, headers=admin).status_code == 422, body
    assert (
        client.patch(
            base + "/incidents/999999", json={"status": "OPEN"}, headers=admin
        ).status_code
        == 404
    )
    assert client.get("/api/apps/999999/incidents").status_code == 404
    assert client.get("/api/apps/999999/dashboard").status_code == 404


def test_other_applications_data_is_not_reachable(workspace, admin):
    other = client.post("/api/apps", json={"name": "Other"}, headers=admin).json()
    try:
        item = new_incident(workspace, admin).json()
        url = f"/api/apps/{other['id']}/incidents/{item['id']}"
        assert client.get(url).status_code == 404
        wrong = client.post(
            f"/api/apps/{other['id']}/incidents",
            json={
                "title": "T",
                "description": "D",
                "service_id": workspace["service"]["id"],
            },
            headers=admin,
        )
        assert wrong.status_code == 422
    finally:
        client.delete(f"/api/apps/{other['id']}", headers=admin)


def test_sample_application_is_seeded():
    sample = next(a for a in client.get("/api/apps").json() if a["name"] == "Acme")
    incidents = client.get(f"/api/apps/{sample['id']}/incidents").json()
    assert len(incidents) == 6
    assert incidents[0]["id"] == 1046
    assert incidents[0]["title"] == "Elevated API response times"


# --- Upgrade from the single-application database ---------------------------
def test_old_database_is_migrated(monkeypatch):
    old = create_engine("sqlite://")
    with old.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE incidents (id INTEGER PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL, priority TEXT NOT NULL, status TEXT NOT NULL, category TEXT NOT NULL, assignee TEXT NOT NULL, created_at TEXT NOT NULL)"
            )
        )
        for n, (service, owner) in enumerate(
            [("API", "Ann"), ("API", "Bob"), ("DB", "Ann")]
        ):
            conn.execute(
                text(
                    "INSERT INTO incidents VALUES (:id, :t, 'd', 'HIGH', 'OPEN', :c, :a, 'now')"
                ),
                {"id": 1042 + n, "t": f"Old {n}", "c": service, "a": owner},
            )
    monkeypatch.setattr(main, "engine", old)
    main.init_database()
    main.init_database()  # running it again changes nothing
    with old.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM apps")).scalar() == 1
        assert conn.execute(text("SELECT COUNT(*) FROM services")).scalar() == 2
        assert conn.execute(text("SELECT COUNT(*) FROM members")).scalar() == 2
        rows = conn.execute(
            text(
                "SELECT i.id, s.name, m.name FROM incidents i JOIN services s ON s.id=i.service_id JOIN members m ON m.id=i.assignee_id ORDER BY i.id"
            )
        ).all()
    assert rows == [(1042, "API", "Ann"), (1043, "API", "Bob"), (1044, "DB", "Ann")]


# --- Operations --------------------------------------------------------------
def test_operational_endpoints():
    assert client.get("/health").json()["status"] == "healthy"
    assert client.get("/ready").json()["status"] == "ready"
    assert client.get("/").json()["docs"] == "/docs"
    assert "pulse_requests_total" in client.get("/metrics").text


def test_turned_away_requests_are_labelled(workspace):
    anon.get("/api/apps")
    assert 'path="unauthorized"' in anon.get("/metrics").text


def test_metrics_use_route_templates(workspace):
    client.get(workspace["base"] + "/incidents")
    client.get("/no/such/page")
    metrics = client.get("/metrics").text
    assert 'path="/api/apps/{app_id}/incidents"' in metrics
    assert 'path="unmatched"' in metrics
    assert workspace["base"] not in metrics


def test_requests_are_logged_as_json_and_timed(caplog):
    import json
    import logging

    from backend.app.main import JsonFormatter

    with caplog.at_level(logging.INFO, logger="pulse"):
        client.get("/api/apps")
    record = next(r for r in caplog.records if r.getMessage() == "request")
    entry = json.loads(JsonFormatter().format(record))
    assert entry["level"] == "INFO"
    assert entry["path"] == "/api/apps"
    assert entry["status"] == 200
    assert "pulse_request_seconds_count" in client.get("/metrics").text
