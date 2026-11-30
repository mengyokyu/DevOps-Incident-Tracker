import base64
import hashlib
import hmac
import json
import logging
import os
import time
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, StringConstraints
from sqlalchemy import create_engine, inspect, text

app = FastAPI(title="Pulse Incident Tracker API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)
engine = create_engine(os.getenv("DATABASE_URL", "sqlite:///./incidents.db"))
requests = Counter(
    "pulse_requests_total", "HTTP requests", ["method", "path", "status"]
)
request_seconds = Histogram(
    "pulse_request_seconds", "HTTP request duration in seconds", ["method", "path"]
)


# --- Logging ------------------------------------------------------------------
class JsonFormatter(logging.Formatter):
    """One JSON object per line, so the log pipeline can index the fields."""

    def format(self, record):
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "message": record.getMessage(),
        }
        entry.update(getattr(record, "fields", {}))
        return json.dumps(entry)


logger = logging.getLogger("pulse")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


# --- Admin authentication -----------------------------------------------------
# One administrator. Every /api request needs a bearer token from POST /api/login
# (enforced by the require_login middleware below).
# SQLite (local development) falls back to a known password; any other database
# must be given real values, so a deployment can never start with the defaults.
IS_SQLITE = engine.dialect.name == "sqlite"
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD") or ("admin" if IS_SQLITE else None)
SECRET_KEY = os.getenv("SECRET_KEY") or ("dev-secret" if IS_SQLITE else None)
if not ADMIN_PASSWORD or not SECRET_KEY:
    raise RuntimeError("ADMIN_PASSWORD and SECRET_KEY must be set")
TOKEN_HOURS = 8


def _sign(payload: str) -> str:
    return hmac.new(SECRET_KEY.encode(), payload.encode(), hashlib.sha256).hexdigest()


def make_token() -> str:
    expires = str(int(time.time()) + TOKEN_HOURS * 3600)
    return base64.urlsafe_b64encode(expires.encode()).decode() + "." + _sign(expires)


def token_is_valid(token: str) -> bool:
    try:
        encoded, signature = token.split(".")
        expires = base64.urlsafe_b64decode(encoded.encode()).decode()
        return hmac.compare_digest(signature, _sign(expires)) and (
            int(expires) > time.time()
        )
    except ValueError:  # malformed token, bad base64 or a non-numeric expiry
        return False


# --- Request and response models ----------------------------------------------
Priority = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
Status = Literal["OPEN", "INVESTIGATING", "RESOLVED"]
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class Login(BaseModel):
    password: str


class AppIn(BaseModel):
    name: Name
    environment: Name = "Production"
    description: Note = ""


class AppUpdate(BaseModel):
    name: Name | None = None
    environment: Name | None = None
    description: Note | None = None


class ServiceIn(BaseModel):
    name: Name
    description: Note = ""


class ServiceUpdate(BaseModel):
    name: Name | None = None
    description: Note | None = None


class MemberIn(BaseModel):
    name: Name
    role: Name = "Responder"
    email: Note = ""


class MemberUpdate(BaseModel):
    name: Name | None = None
    role: Name | None = None
    email: Note | None = None


class IncidentIn(BaseModel):
    title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)
    ]
    description: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]
    priority: Priority = "MEDIUM"
    service_id: int
    assignee_id: int | None = None


class IncidentUpdate(BaseModel):
    title: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)
        ]
        | None
    ) = None
    description: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
        ]
        | None
    ) = None
    priority: Priority | None = None
    status: Status | None = None
    service_id: int | None = None
    assignee_id: int | None = None


# --- Database -----------------------------------------------------------------
SCHEMA = [
    "CREATE TABLE IF NOT EXISTS apps (id INTEGER PRIMARY KEY, name TEXT NOT NULL, environment TEXT NOT NULL, description TEXT NOT NULL, created_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS services (id INTEGER PRIMARY KEY, app_id INTEGER NOT NULL, name TEXT NOT NULL, description TEXT NOT NULL, created_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS members (id INTEGER PRIMARY KEY, app_id INTEGER NOT NULL, name TEXT NOT NULL, role TEXT NOT NULL, email TEXT NOT NULL, created_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS incidents (id INTEGER PRIMARY KEY, app_id INTEGER NOT NULL, service_id INTEGER NOT NULL, assignee_id INTEGER, title TEXT NOT NULL, description TEXT NOT NULL, priority TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL)",
]
INCIDENT_ID_FLOOR = 1040  # incidents are shown as INC-1041, INC-1042, ...


def now() -> str:
    return datetime.now(UTC).isoformat()


def new_id(conn, table: str, floor: int = 0) -> int:
    # Serialize ID allocation across database workers.
    if engine.dialect.name == "postgresql":
        conn.execute(text(f"LOCK TABLE {table} IN EXCLUSIVE MODE"))
    return conn.execute(
        text(f"SELECT COALESCE(MAX(id), :floor) + 1 FROM {table}"), {"floor": floor}
    ).scalar()


def insert(conn, table: str, floor: int = 0, **values) -> int:
    values["id"] = new_id(conn, table, floor)
    columns = ", ".join(values)
    params = ", ".join(":" + key for key in values)
    conn.execute(text(f"INSERT INTO {table} ({columns}) VALUES ({params})"), values)
    return values["id"]


def create_application(conn, name, environment, description="") -> int:
    return insert(
        conn,
        "apps",
        name=name,
        environment=environment,
        description=description,
        created_at=now(),
    )


def migrate_single_app_database(conn):
    """Move an older database (one incidents table, service and owner as text) into
    the app/service/member layout under a default application, keeping every row."""
    old = [
        dict(row)
        for row in conn.execute(text("SELECT * FROM incidents_old")).mappings()
    ]
    app_id = create_application(conn, "Acme", "Production")
    services, members = {}, {}
    for row in old:
        if row["category"] not in services:
            services[row["category"]] = insert(
                conn,
                "services",
                app_id=app_id,
                name=row["category"],
                description="",
                created_at=now(),
            )
        if row["assignee"] not in members:
            members[row["assignee"]] = insert(
                conn,
                "members",
                app_id=app_id,
                name=row["assignee"],
                role="Responder",
                email="",
                created_at=now(),
            )
        conn.execute(
            text(
                "INSERT INTO incidents (id, app_id, service_id, assignee_id, title, description, priority, status, created_at) VALUES (:id, :app_id, :service_id, :assignee_id, :title, :description, :priority, :status, :created_at)"
            ),
            {
                **{k: row[k] for k in ("id", "title", "description", "priority")},
                **{k: row[k] for k in ("status", "created_at")},
                "app_id": app_id,
                "service_id": services[row["category"]],
                "assignee_id": members[row["assignee"]],
            },
        )
    conn.execute(text("DROP TABLE incidents_old"))


def seed_sample_application(conn):
    app_id = create_application(
        conn, "Acme", "Production", "Sample application with example incidents."
    )
    services = {
        name: insert(
            conn, "services", app_id=app_id, name=name, description="", created_at=now()
        )
        for name in [
            "API Gateway",
            "Database",
            "CI/CD Pipeline",
            "Authentication",
            "Infrastructure",
        ]
    }
    members = [
        insert(
            conn,
            "members",
            app_id=app_id,
            name=name,
            role=role,
            email="",
            created_at=now(),
        )
        for name, role in [
            ("Alex Morgan", "On-call lead"),
            ("Sarah Chen", "Backend engineer"),
            ("James Wilson", "SRE"),
        ]
    ]
    samples = [
        ("Elevated API response times", "API Gateway", "CRITICAL", "INVESTIGATING",
         "Production response latency is above the expected threshold. Investigating upstream dependencies."),
        ("Database connection pool exhausted", "Database", "HIGH", "OPEN",
         "Connection saturation detected on the primary database during peak traffic."),
        ("Deployment pipeline failing on main", "CI/CD Pipeline", "HIGH", "INVESTIGATING",
         "Container build fails during dependency installation."),
        ("Intermittent authentication timeouts", "Authentication", "MEDIUM", "RESOLVED",
         "Users experienced login timeouts. Service has recovered."),
        ("Storage utilization above 80%", "Infrastructure", "LOW", "OPEN",
         "Review retention policy and increase persistent volume capacity."),
        ("SSL certificate renewal completed", "API Gateway", "LOW", "RESOLVED",
         "Certificates rotated successfully across production endpoints."),
    ]  # fmt: skip
    # Oldest first, so the newest incident gets the highest number.
    for n, (title, service, priority, status, description) in reversed(
        list(enumerate(samples))
    ):
        insert(
            conn,
            "incidents",
            INCIDENT_ID_FLOOR,
            app_id=app_id,
            service_id=services[service],
            assignee_id=members[n % 3],
            title=title,
            description=description,
            priority=priority,
            status=status,
            created_at=(datetime.now(UTC) - timedelta(hours=n + 1)).isoformat(),
        )


def init_database():
    with engine.begin() as conn:
        inspector = inspect(conn)
        columns = (
            {c["name"] for c in inspector.get_columns("incidents")}
            if inspector.has_table("incidents")
            else set()
        )
        legacy = bool(columns) and "app_id" not in columns
        if legacy:
            conn.execute(text("ALTER TABLE incidents RENAME TO incidents_old"))
        for statement in SCHEMA:
            conn.execute(text(statement))
        if legacy:
            migrate_single_app_database(conn)
        elif conn.execute(text("SELECT COUNT(*) FROM apps")).scalar() == 0:
            seed_sample_application(conn)


init_database()


def fetch(conn, sql: str, what: str, **params):
    row = conn.execute(text(sql), params).mappings().first()
    if row is None:
        raise HTTPException(404, f"{what} not found")
    return dict(row)


def require_app(conn, app_id: int):
    return fetch(conn, "SELECT * FROM apps WHERE id=:id", "Application", id=app_id)


def require_child(conn, table: str, app_id: int, child_id: int | None, what: str):
    """The row must exist inside this application (None is allowed to mean 'unset')."""
    if child_id is None:
        return None
    row = conn.execute(
        text(f"SELECT id FROM {table} WHERE id=:id AND app_id=:app"),
        {"id": child_id, "app": app_id},
    ).first()
    if row is None:
        raise HTTPException(422, f"{what} does not belong to this application")
    return child_id


def update_row(conn, table: str, row_id: int, changes: dict):
    # Column names come from the Pydantic models above, never from the request.
    if changes:
        assignments = ", ".join(f"{key}=:{key}" for key in changes)
        conn.execute(
            text(f"UPDATE {table} SET {assignments} WHERE id=:row_id"),
            {**changes, "row_id": row_id},
        )


INCIDENT_SELECT = (
    "SELECT i.id, i.app_id, i.title, i.description, i.priority, i.status, "
    "i.service_id, s.name AS category, i.assignee_id, "
    "COALESCE(m.name, 'Unassigned') AS assignee, i.created_at "
    "FROM incidents i JOIN services s ON s.id = i.service_id "
    "LEFT JOIN members m ON m.id = i.assignee_id "
)
ACTIVE = "status <> 'RESOLVED'"


def get_incident(conn, app_id: int, incident_id: int):
    return fetch(
        conn,
        INCIDENT_SELECT + "WHERE i.app_id=:app AND i.id=:id",
        "Incident",
        app=app_id,
        id=incident_id,
    )


# --- Authentication gate ---------------------------------------------------------
# Every /api request needs a valid login token except the login itself. Probes,
# metrics and the web page stay open: Kubernetes and Prometheus cannot log in, and
# the page only shows a login form until the browser holds a token.
PUBLIC_API_PATHS = {"/api/login"}


@app.middleware("http")
async def require_login(request, call_next):
    path = request.url.path
    if (
        path.startswith("/api/")
        and path not in PUBLIC_API_PATHS
        and request.method != "OPTIONS"  # CORS preflights carry no credentials
    ):
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token_is_valid(token):
            return JSONResponse({"detail": "Login required"}, status_code=401)
    return await call_next(request)


# --- Metrics and request logging ---------------------------------------------
@app.middleware("http")
async def metrics(request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    elapsed = time.perf_counter() - started
    # The route template (/api/apps/{app_id}/incidents) keeps label values bounded;
    # requests that match no route share one label.
    route = request.scope.get("route")
    path = route.path if route else "unmatched"
    if not route and response.status_code == 401:
        path = "unauthorized"  # turned away by the login gate before any route ran
    requests.labels(request.method, path, response.status_code).inc()
    request_seconds.labels(request.method, path).observe(elapsed)
    # Probes and metric scrapes would drown out real traffic in the logs.
    if path not in ("/health", "/ready", "/metrics"):
        logger.info(
            "request",
            extra={
                "fields": {
                    "method": request.method,
                    "path": path,
                    "status": response.status_code,
                    "duration_ms": round(elapsed * 1000, 1),
                }
            },
        )
    return response


# --- Login ----------------------------------------------------------------------
@app.post("/api/login")
def login(body: Login):
    if not hmac.compare_digest(body.password.encode(), ADMIN_PASSWORD.encode()):
        raise HTTPException(401, "Wrong password")
    return {"token": make_token(), "expires_in": TOKEN_HOURS * 3600}


# --- Applications -----------------------------------------------------------------
@app.get("/api/apps")
def list_apps():
    with engine.connect() as conn:
        return [
            dict(row)
            for row in conn.execute(text("SELECT * FROM apps ORDER BY id")).mappings()
        ]


@app.post("/api/apps", status_code=201)
def create_app(body: AppIn):
    with engine.begin() as conn:
        app_id = create_application(conn, body.name, body.environment, body.description)
        return require_app(conn, app_id)


@app.get("/api/apps/{app_id}")
def read_app(app_id: int):
    with engine.connect() as conn:
        return require_app(conn, app_id)


@app.patch("/api/apps/{app_id}")
def update_app(app_id: int, body: AppUpdate):
    with engine.begin() as conn:
        require_app(conn, app_id)
        update_row(conn, "apps", app_id, body.model_dump(exclude_none=True))
        return require_app(conn, app_id)


@app.delete("/api/apps/{app_id}", status_code=204)
def delete_app(app_id: int):
    with engine.begin() as conn:
        require_app(conn, app_id)
        for table in ("incidents", "members", "services"):
            conn.execute(
                text(f"DELETE FROM {table} WHERE app_id=:app"), {"app": app_id}
            )
        conn.execute(text("DELETE FROM apps WHERE id=:id"), {"id": app_id})
    return Response(status_code=204)


@app.get("/api/apps/{app_id}/dashboard")
def dashboard(app_id: int):
    with engine.connect() as conn:
        require_app(conn, app_id)
        counts = dict(
            conn.execute(
                text(
                    "SELECT status, COUNT(*) FROM incidents WHERE app_id=:app GROUP BY status"
                ),
                {"app": app_id},
            ).all()
        )
    return {
        "total": sum(counts.values()),
        "open": counts.get("OPEN", 0),
        "investigating": counts.get("INVESTIGATING", 0),
        "resolved": counts.get("RESOLVED", 0),
    }


# --- Services and team members ---------------------------------------------------
def active_count(table_column: str) -> str:
    return (
        f"(SELECT COUNT(*) FROM incidents WHERE {table_column} = t.id AND {ACTIVE}) "
        "AS active_incidents"
    )


@app.get("/api/apps/{app_id}/services")
def list_services(app_id: int):
    with engine.connect() as conn:
        require_app(conn, app_id)
        return [
            dict(row)
            for row in conn.execute(
                text(
                    f"SELECT t.*, {active_count('service_id')} FROM services t WHERE app_id=:app ORDER BY t.name"
                ),
                {"app": app_id},
            ).mappings()
        ]


@app.post("/api/apps/{app_id}/services", status_code=201)
def create_service(app_id: int, body: ServiceIn):
    with engine.begin() as conn:
        require_app(conn, app_id)
        ensure_service_name_free(conn, app_id, body.name)
        service_id = insert(
            conn,
            "services",
            app_id=app_id,
            name=body.name,
            description=body.description,
            created_at=now(),
        )
        return fetch(
            conn, "SELECT * FROM services WHERE id=:id", "Service", id=service_id
        )


def ensure_service_name_free(conn, app_id: int, name: str, except_id: int = 0):
    taken = conn.execute(
        text(
            "SELECT 1 FROM services WHERE app_id=:app AND LOWER(name)=LOWER(:name) AND id<>:id"
        ),
        {"app": app_id, "name": name, "id": except_id},
    ).first()
    if taken:
        raise HTTPException(409, "A service with this name already exists")


def get_child(conn, table: str, app_id: int, child_id: int, what: str):
    return fetch(
        conn,
        f"SELECT * FROM {table} WHERE app_id=:app AND id=:id",
        what,
        app=app_id,
        id=child_id,
    )


@app.patch("/api/apps/{app_id}/services/{service_id}")
def update_service(app_id: int, service_id: int, body: ServiceUpdate):
    with engine.begin() as conn:
        get_child(conn, "services", app_id, service_id, "Service")
        changes = body.model_dump(exclude_none=True)
        if "name" in changes:
            ensure_service_name_free(conn, app_id, changes["name"], service_id)
        update_row(conn, "services", service_id, changes)
        return get_child(conn, "services", app_id, service_id, "Service")


@app.delete("/api/apps/{app_id}/services/{service_id}", status_code=204)
def delete_service(app_id: int, service_id: int):
    with engine.begin() as conn:
        get_child(conn, "services", app_id, service_id, "Service")
        used = conn.execute(
            text("SELECT COUNT(*) FROM incidents WHERE service_id=:id"),
            {"id": service_id},
        ).scalar()
        if used:
            raise HTTPException(
                409, f"Service still has {used} incident(s); delete or move them first"
            )
        conn.execute(text("DELETE FROM services WHERE id=:id"), {"id": service_id})
    return Response(status_code=204)


@app.get("/api/apps/{app_id}/members")
def list_members(app_id: int):
    with engine.connect() as conn:
        require_app(conn, app_id)
        return [
            dict(row)
            for row in conn.execute(
                text(
                    f"SELECT t.*, {active_count('assignee_id')} FROM members t WHERE app_id=:app ORDER BY t.name"
                ),
                {"app": app_id},
            ).mappings()
        ]


@app.post("/api/apps/{app_id}/members", status_code=201)
def create_member(app_id: int, body: MemberIn):
    with engine.begin() as conn:
        require_app(conn, app_id)
        member_id = insert(
            conn,
            "members",
            app_id=app_id,
            name=body.name,
            role=body.role,
            email=body.email,
            created_at=now(),
        )
        return get_child(conn, "members", app_id, member_id, "Member")


@app.patch("/api/apps/{app_id}/members/{member_id}")
def update_member(app_id: int, member_id: int, body: MemberUpdate):
    with engine.begin() as conn:
        get_child(conn, "members", app_id, member_id, "Member")
        update_row(conn, "members", member_id, body.model_dump(exclude_none=True))
        return get_child(conn, "members", app_id, member_id, "Member")


@app.delete("/api/apps/{app_id}/members/{member_id}", status_code=204)
def delete_member(app_id: int, member_id: int):
    with engine.begin() as conn:
        get_child(conn, "members", app_id, member_id, "Member")
        # Their incidents stay, shown as "Unassigned".
        conn.execute(
            text("UPDATE incidents SET assignee_id=NULL WHERE assignee_id=:id"),
            {"id": member_id},
        )
        conn.execute(text("DELETE FROM members WHERE id=:id"), {"id": member_id})
    return Response(status_code=204)


# --- Incidents ----------------------------------------------------------------------
@app.get("/api/apps/{app_id}/incidents")
def list_incidents(app_id: int):
    with engine.connect() as conn:
        require_app(conn, app_id)
        return [
            dict(row)
            for row in conn.execute(
                text(INCIDENT_SELECT + "WHERE i.app_id=:app ORDER BY i.id DESC"),
                {"app": app_id},
            ).mappings()
        ]


@app.post("/api/apps/{app_id}/incidents", status_code=201)
def create_incident(app_id: int, body: IncidentIn):
    with engine.begin() as conn:
        require_app(conn, app_id)
        require_child(conn, "services", app_id, body.service_id, "Service")
        require_child(conn, "members", app_id, body.assignee_id, "Assignee")
        incident_id = insert(
            conn,
            "incidents",
            INCIDENT_ID_FLOOR,
            app_id=app_id,
            service_id=body.service_id,
            assignee_id=body.assignee_id,
            title=body.title,
            description=body.description,
            priority=body.priority,
            status="OPEN",
            created_at=now(),
        )
        return get_incident(conn, app_id, incident_id)


@app.get("/api/apps/{app_id}/incidents/{incident_id}")
def read_incident(app_id: int, incident_id: int):
    with engine.connect() as conn:
        return get_incident(conn, app_id, incident_id)


@app.patch("/api/apps/{app_id}/incidents/{incident_id}")
def update_incident(app_id: int, incident_id: int, body: IncidentUpdate):
    # exclude_unset keeps an explicit "assignee_id": null, which means "unassign".
    changes = body.model_dump(exclude_unset=True)
    if "service_id" in changes and changes["service_id"] is None:
        raise HTTPException(422, "service_id cannot be empty")
    for field in ("title", "description", "priority", "status"):
        if field in changes and changes[field] is None:
            raise HTTPException(422, f"{field} cannot be empty")
    with engine.begin() as conn:
        get_incident(conn, app_id, incident_id)
        if "service_id" in changes:
            require_child(conn, "services", app_id, changes["service_id"], "Service")
        if "assignee_id" in changes:
            require_child(conn, "members", app_id, changes["assignee_id"], "Assignee")
        update_row(conn, "incidents", incident_id, changes)
        return get_incident(conn, app_id, incident_id)


@app.delete("/api/apps/{app_id}/incidents/{incident_id}", status_code=204)
def delete_incident(app_id: int, incident_id: int):
    with engine.begin() as conn:
        get_incident(conn, app_id, incident_id)
        conn.execute(text("DELETE FROM incidents WHERE id=:id"), {"id": incident_id})
    return Response(status_code=204)


# --- Operations -------------------------------------------------------------------
@app.get("/health")
def health():
    return {"status": "healthy"}


@app.get("/ready")
def ready():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ready"}


@app.get("/metrics")
def prometheus_metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/")
def root():
    return {"message": "Pulse Incident Tracker API", "docs": "/docs"}
