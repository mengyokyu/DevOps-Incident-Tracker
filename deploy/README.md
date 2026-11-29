# Local deployment (CD)

The app runs in Docker on your own machine; a Cloudflare quick tunnel gives it a public
`https://*.trycloudflare.com` URL. Needs no account, card or domain.

## One-time setup
1. Install Docker (with the compose plugin).
2. In the GitHub repo: **Settings → Actions → Runners → New self-hosted runner**, and
   follow the steps on your machine. Leave it running (`./run.sh`, or install as a service
   with `sudo ./svc.sh install && sudo ./svc.sh start`).
3. Add the repository secret `POSTGRES_PASSWORD` (any strong password).
4. Optional: create an environment named `production` to add approvals.

## How it runs
CI passes on `main` → CD publishes images to GHCR → the runner pulls them and runs
`scripts/deploy.sh` → the public URL is printed in the job summary and in `~/…/pulse-app/.public_url`.
Run it by hand from the Actions tab with **CD → Run workflow**.

## Notes
- The URL works only while your machine, Docker and the runner are on, and **changes if the
  tunnel container is recreated** (a normal deploy keeps it).
- The app has no login, so everything is public. Only the frontend is exposed; Postgres and
  the backend are not.
- Use a self-hosted runner only on a private repo, or on a public repo that does not run
  fork pull requests on it. CD here runs only after CI on pushes to `main`.
- Changing `POSTGRES_PASSWORD` later does not change an existing database's password.
