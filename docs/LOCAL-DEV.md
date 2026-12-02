# Local Docker Development

Moved out of `CLAUDE.md` on 2026-11-04 so it loads only when needed. `CLAUDE.md` keeps the rules that apply everywhere: iterate locally, staging for the final pass, never `flask db migrate` locally.

The project can be run locally via Docker Compose. This mirrors the staging/production stack (PostgreSQL, Redis, Flask, Celery, React) without needing to install dependencies on the host.

**Start dev environment**: `make dev` (or `make dev-build` to force rebuild)
**Stop**: `make stop`
**Logs**: `make logs`
**Shell into backend**: `make shell`

The dev stack runs:
- Backend on `http://localhost:5010` (Flask dev server with hot reload)
- Frontend on `http://localhost:3001` (React dev server with HMR)
- PostgreSQL, Redis, and Celery are internal to the Docker network
- **No Celery beat by default**: `celery-beat` sits behind the Compose profile `beat` in `docker-compose.override.yml`, so no periodic job (profile updates, recent-context summaries, embedding sweeps, digests, ...) runs locally. The worker still runs, so jobs you trigger (replies, transcription, TTS) work. To run beat, set `COMPOSE_PROFILES=beat` in `.env` (or `docker compose --profile beat up`); to fire one job, `.delay()` it from a flask shell.

Source code is volume-mounted, so edits are reflected immediately without rebuilding.

**Iterative development happens HERE, not on staging** (workflow decision 2026-07-02): staging deploys cost 6–15 min + a DB wipe, local is hot-reload. Use staging only for the final pre-review pass (real TLS/nginx topology, wiped-DB onboarding, deploy pipeline). Practical notes:
- **No encryption locally, stated explicitly**: `ENCRYPTION_DISABLED=true` is the only thing that turns encryption off, and in every environment the app (web, Celery workers, beat, `flask` commands, scripts) refuses to start with neither that line nor `GCP_KMS_KEY_NAME`; with the line, a key name beside it only serves reads of content stored encrypted earlier. `docker-compose.override.yml` sets the line for every service; for anything run outside Docker (native Flask on sqlite, a script, a worktree) put `ENCRYPTION_DISABLED=true` in the uncommitted root `.env` or in the command's environment. The tests set it themselves.
- Dark feature flags (`SHARE_V1`, etc.) go in the local uncommitted `.env` — the compose files pass them through.
- Schema drift after model changes: sync additively with `db.create_all()` in a container Python shell. Do NOT run `flask db migrate` locally — deploy auto-generates and commits migrations, and local ones collide.
- Login without SMTP: mint a magic link inside the backend container with `token = make_link_token(email)` (optional `next_url`, `max_age`) from `backend.utils.sign_in_links`, which stores the link's row for the account that holds the address, and open `http://localhost:5010/auth/magic-link/verify?token=…`. A token made with `generate_magic_link_token` alone, or by setting `user.magic_link_token_hash`, does not sign in. `ios/scripts/local_backend.sh magic-link` does this for the iOS test user. The `sign_in_link` table comes with `db.create_all()`.
- After `package.json` changes: FIRST `docker compose build frontend` (bakes the new deps into the image), THEN `docker compose up -d --force-recreate --renew-anon-volumes frontend`. Renewal without the rebuild resets `node_modules` to the OLD image's state and the dev server fails with "Module not found" (a bare `docker compose exec frontend npm install <pkg>` patches the running container, but the anon volume loses it on the next recreate)..
- Unset env vars reach containers as EMPTY STRINGS (not absent) — guard numeric parses with `or "default"`, not a `get()` default.
- Dev API calls are SAME-ORIGIN through the CRA proxy (`src/setupProxy.js`, target `PROXY_TARGET` — `http://backend:5010` in Docker). `frontend/.env.development` keeps `REACT_APP_API_URL`/`BACKEND_URL` EMPTY on purpose; absolute URLs there force CORS requests the backend doesn't serve.
- `COMMUNITY_ARCHIVE_API_KEY` (#688): a personal key for the Community Archive API v1 (create one while signed in at community-archive.org, Settings, API keys; it starts with `cak_`). The archive account lookups (whitelist, coverage check) and the "fetch donated archive" import use API v1, the pre-fill reads the latest export first and only the newer tweets through API v1 (#712), and while the archive's bulk export is stale (newest tweet older than 36 h) the background refresh caches the last day from it for Glean. Unset, each of them says the key is missing and requests nothing (the archive's old Supabase REST API was retired on 2026-11-19 and its code removed, #721). It is a secret: keep it in the uncommitted `.env` only (the compose files pass it through), never in code, logs or the frontend. One key allows 60 requests a minute and 20,000 a day, shared by every environment that uses it. Check it from a flask shell with `from backend.utils import community_archive as ca; ca._v1_get("/me")["data"]["requests_per_day"]`.

**Python dependencies** (A.143). Every environment installs the backend's packages only from two generated lock files, with exact versions and the SHA-256 of every file, so all run the same packages and pip refuses a file that differs (`pip install --require-hashes`):
- `backend/requirements.lock.txt`: what the server runs. `deploy.sh` and `backend/Dockerfile` (staging) install it.
- `backend/requirements-dev.lock.txt`: the same packages at the same versions, plus the tools (pytest, flake8, pip-audit, watchmedo, uv). CI, the deploy workflow's tests and `backend/Dockerfile.dev` install it.

Both are made for Python 3.12 on Linux x86_64 and arm64, by `scripts/refresh_dependency_lock.sh` from the ranges in `backend/requirements.txt` and `backend/requirements-dev.txt`. Never edit a lock by hand. The script takes only releases uploaded at least 7 days earlier (`COOLDOWN_DAYS`, enforced by the resolver against each file's upload time). It needs `python3` and network access; it installs uv, the resolver, from its hash-pinned entry in the dev lock into a temporary directory and removes it afterwards.
- **Add a package, or change a range:** edit `backend/requirements.txt` (the server needs it) or `backend/requirements-dev.txt` (only tests and tools need it), run `scripts/refresh_dependency_lock.sh`, and commit the requirements file with both locks. Every package keeps its locked version where the ranges still allow it. Then `make dev-build` to get the new lock into the local images.
- **Monthly refresh:** `.github/workflows/dependency-lock-refresh.yml` runs `scripts/refresh_dependency_lock.sh --upgrade` on the 1st of each month: every package to its newest release that is at least 7 days old. It installs both locks on x86_64 and arm64, runs the backend tests, and opens a pull request. The same command by hand refreshes in between.
- **Security fix:** for a package the dependency audit names, `scripts/refresh_dependency_lock.sh --now NAME` moves that package alone to its newest release, without the wait; every other package keeps its version. The script records it in `backend/requirements.cooldown-exceptions.txt`, so a later refresh keeps the release, and drops the line once the release is 7 days old. If the fixed release is outside the package's range in a requirements file, raise the range there first.
- **The audit:** `.github/workflows/dependency-audit.yml` runs pip-audit on both locks on every push to a branch and every Monday on main; a finding fails the run. By hand, in the backend container (`make shell`): `pip-audit --disable-pip -r backend/requirements.lock.txt -r backend/requirements-dev.lock.txt`.
- A deploy never uninstalls: a package that left the lock stays in the server's environment. `deploy.sh` prints how many such packages there are and writes their names to `deployment.log` on the VM.

**Important Docker Compose notes**:
- Ports are NOT defined in the base `docker-compose.yml` — they live only in the override files (`docker-compose.override.yml` for dev, `docker-compose.staging.yml` for staging). This prevents Docker Compose from concatenating port arrays across files.
- Backend code is mounted at `/app/backend/` inside containers to match the project-root import layout (`from backend.X import Y`).
- The `migrations/` directory is at the project root, outside the backend Docker build context. For staging, it's volume-mounted into the container.
