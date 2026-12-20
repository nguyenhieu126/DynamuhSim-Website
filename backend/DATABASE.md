# PBL6 PostgreSQL foundation — Task 1

**Updated:** real cookie login, session checks and logout are now implemented; see [AUTHENTICATION.md](AUTHENTICATION.md). The initial Task 1 notes below describe the original database-only delivery.

This change originally added storage infrastructure, not authentication APIs. Existing DEMO health,
REST responses and status-only WebSocket remain unchanged. No login/session/email delivery,
public registration or authorization behavior is enabled. Brevo belongs to Task 2.

## Room captures — revision `20261220_0003`

Parent `20261219_0002`. Creates `room_captures` (one row per Jetson RGB capture; the JPEG
itself stays on the `PBL6_ROOM_CAPTURE_DIR` volume, `image_path` is a file name relative to it)
and widens `ck_notifications_type_values` with `ROOM_RECOGNIZED` and `ROOM_UNVERIFIED`.

| Column | Type | Notes |
|---|---|---|
| id | VARCHAR(39) PK | `capture_id`, `^(manual-)?[0-9a-f]{32}$`, CHECK length 32..39 |
| goal_id | VARCHAR(32), indexed | Nav2 goal id; NULL for `manual` (CHECK) |
| trigger | VARCHAR(24) | CHECK `nav_goal_succeeded` / `manual` |
| robot_name, captured_at, goal_succeeded_at, received_at | VARCHAR(64), TIMESTAMPTZ | `received_at` server default now, indexed |
| robot_pose | JSONB | `{frame_id,x,y,yaw}` or NULL |
| map_name, expected_room, expected_room_distance_m | VARCHAR, VARCHAR(32), FLOAT | Jetson hint only |
| image_path, image_width, image_height, image_bytes | VARCHAR(255), INTEGER | CHECK all > 0 |
| status | VARCHAR(16), indexed | CHECK `queued` / `processing` / `done` / `error`, default queued |
| result | VARCHAR(16) | CHECK NULL or `recognized` / `uncertain` / `not_found` |
| room_id, confidence | VARCHAR(32), FLOAT | CHECK confidence NULL or 0..1 |
| match | VARCHAR(16) | CHECK NULL or `match` / `mismatch` / `no_expected` |
| reads, timings_ms | JSONB | every text region (box, raw text, filter outcome, confidence); det/rec/total ms |
| model_version, error_message, processed_at | VARCHAR(128), TEXT, TIMESTAMPTZ | |

Downgrade drops `room_captures` and deletes only `ROOM_*` notifications before restoring the
old CHECK. Tested upgrade/downgrade/upgrade with metadata drift check on PostgreSQL 16
(`tests/test_database.py::test_room_capture_migration_roundtrip_keeps_existing_notifications`).
Flow and API: [docs/room-recognition.md](../docs/room-recognition.md).

## Configuration and connection ownership

- `PBL6_DATABASE_URL`: runtime **pooled** Neon PostgreSQL URL.
- `PBL6_DATABASE_URL_DIRECT`: **direct**, non-pooler URL for Alembic and the first-Admin CLI.
- Both are optional `SecretStr` settings excluded from dumps and repr. Missing database
  configuration leaves DEMO APIs usable. Root `.env` is loaded when running from repository
  root; exported environment variables take precedence. Never print `.env`, full Compose
  config or engine URLs to a shared terminal/log.
- Compose passes the two existing root variables to **backend runtime only**. They are not
  build args, frontend variables, image layers or committed values. Operators with Docker
  daemon/container inspection privileges can still inspect runtime environment variables;
  restrict those privileges and use an appropriate secret manager for deployment.
- SQLAlchemy 2.0.46 + Psycopg 3.3.3; Alembic 1.18.4. Small bounded runtime connection pool,
  connection pre-ping, 5-second connect timeout, hidden SQL parameters, disabled SQL echo.
  Psycopg automatic prepared statements are disabled for pooler compatibility.
- PostgreSQL URL variants are normalized to `postgresql+psycopg`. Remote connections require
  TLS (`require`, `verify-ca`, `verify-full`); existing `channel_binding`/TLS query parameters
  are preserved. Missing remote `sslmode` becomes `require`. Local tests may use non-TLS.
- Direct tools use `NullPool` and reject Neon `-pooler.` endpoints. No fallback to the pooled URL.
- Engine creation is lazy; no network access or DDL on module import/application startup.
  Shutdown disposes the engine. Sessions roll back unfinished work; commits are explicit.

## Schema / migration

Revision: **`20261127_0001`**, parent: base.

- `users`: UUID ID, canonical unique email, name, password hash, ADMIN/OPERATOR/VIEWER
  role, PENDING/ACTIVE/DISABLED status, verification/login/password-change timestamps.
  Both ORM and server defaults are **VIEWER / PENDING**. ACTIVE requires a verified timestamp.
- `auth_sessions`: UUID, cascading user reference, unique token digest, expiry/revocation/
  last-seen timestamps, optional IP/user agent. Store a digest of high-entropy random
  session secrets, never bearer tokens. The schema does not issue sessions.
- `auth_challenges`: purpose VERIFY_EMAIL/RESET_PASSWORD, destination email, digest,
  expiry/consumed timestamps, bounded attempt counter. Task 2 must store keyed HMACs for
  low-entropy OTPs, with a separate secret, rather than a bare OTP SHA-256 hash. Digests
  are 64 characters; schema constraints alone cannot guarantee cryptographic generation.
- `auth_audit_logs`: actor/target references (SET NULL on user deletion), event/outcome,
  timestamp, IP and JSONB context. Keep context allowlisted and free of credentials/raw tokens.
- Foreign keys, enum CHECK constraints, expiry/attempt bounds and lookup/cleanup indexes
  are in the migration. UUIDs are generated by Python; no PostgreSQL extension is required.
- `updated_at` is maintained on SQLAlchemy updates, not by a database trigger. Direct SQL
  updates must set it explicitly. Future session/challenge validation, revocation, cleanup,
  rate limits and backend RBAC are not implemented by this foundation.

## Health

`GET /api/health/database`: `200 {"status":"ok"}` after a read-only `SELECT 1`, or
`503 {"status":"not_configured"}` / `503 {"status":"unavailable"}`. No credentials,
hostnames, SQL or exception details are returned. Read-only health has a local 5-second
statement timeout. Success means connectivity, not applied migrations or authentication readiness.

Existing `/api/health` and the Docker healthcheck are unchanged, so an unavailable Neon
branch cannot disable the robot DEMO stack. No startup migration or schema `create_all` exists.

## Safe local setup and inspection (no schema changes)

Use only the project-root `.venv/`, shared by backend tools and `run.sh`.
This environment does not inherit system-site packages. Run from repository root. Confirm the private `.env` points to the intended Neon
**development branch**, not production. Obtain the direct URL using Neon's non-pooled
connection option; do not merely rename a pooled URL variable. Keep URL passwords encoded.

```bash
python3 -m venv .venv
env -u PYTHONPATH .venv/bin/python -m pip install -r backend/requirements-dev.txt

# Local revision files and SQL only: no database connection or .env credentials required.
PYTHONPATH=backend .venv/bin/python -m alembic -c backend/alembic.ini heads
PYTHONPATH=backend .venv/bin/python -m alembic -c backend/alembic.ini history
PYTHONPATH=backend .venv/bin/python -m alembic -c backend/alembic.ini upgrade head --sql > /tmp/pbl6-auth-development.sql
less /tmp/pbl6-auth-development.sql

# Connectivity only. These explicitly use READ ONLY transactions and SELECT 1.
PYTHONPATH=backend .venv/bin/python -m app.db.cli check
PYTHONPATH=backend .venv/bin/python -m app.db.cli check --direct

# Read current migration revision via DIRECT URL. No --verbose URL output.
PYTHONPATH=backend .venv/bin/python -m alembic -c backend/alembic.ini current
```

Do not use `source .env` or put database URLs/passwords in command-line arguments.
`alembic current` uses Alembic's non-mutating inspection mode. Review SQL against the
branch's existing tables before approving the initial migration; it does not adopt any
unrelated existing schema.

## Apply ONLY AFTER explicit approval to migrate Neon development

**These commands were NOT run against Neon.** After approval, recheck the private URLs,
review the offline SQL and use:

```bash
PYTHONPATH=backend .venv/bin/python -m alembic -c backend/alembic.ini upgrade 20261127_0001
PYTHONPATH=backend .venv/bin/python -m alembic -c backend/alembic.ini current
PYTHONPATH=backend .venv/bin/python -m alembic -c backend/alembic.ini check
```

No auto-migration on container startup is needed. `downgrade base` drops these tables
and their data; it is not a normal inspection/recovery command. Restore/snapshot planning
must precede any real rollback.

Docker alternative after approval (build does not change running services):

```bash
docker compose build backend
docker compose run --rm --no-deps backend python -m alembic -c /app/alembic.ini upgrade 20261127_0001
docker compose run --rm --no-deps backend python -m alembic -c /app/alembic.ini current
```

## First Admin — explicit operation after approved migrations

```bash
PYTHONPATH=backend .venv/bin/python -m app.db.cli bootstrap-admin --email admin@example.com --name 'PBL6 Admin'
# Or, with the rebuilt Docker image:
docker compose run --rm --no-deps backend python -m app.db.cli bootstrap-admin --email admin@example.com --name 'PBL6 Admin'
```

Use the actual intended email. The command requires a TTY, an explicit confirmation and
hidden password entry twice (12–128 characters). No password option/environment input is
accepted. Passwords use Argon2id (64 MiB, 3 passes, parallelism 4) with random salt. The
bootstrap creates a manually trusted, ACTIVE/verified ADMIN and an audit record atomically,
without sending mail. A PostgreSQL transaction advisory lock prevents simultaneous first
Admins; any existing ADMIN, including a disabled one, prevents re-bootstrap. Existing
emails are never upgraded. Database failures roll back and are reported without sensitive details.
No Admin was created on Neon during implementation.

## Tests and implementation results

Offline tests:

```bash
PYTHONPATH=backend .venv/bin/python -m pytest backend/tests -q
```

PostgreSQL integration tests require `PBL6_TEST_DATABASE_URL` for a **dedicated disposable
local** database named `pbl6_test_*`. Load that test-only value privately in your shell;
never use either Neon URL. The fixture refuses non-loopback hosts/non-test database names,
creates a unique schema per test and drops only that schema afterward. Example invocation
once the isolated URL is provided:

```bash
PYTHONPATH=backend .venv/bin/python -m pytest backend/tests -q
```

Migration upgrade/downgrade/upgrade, metadata drift, constraints/defaults, foreign keys,
secret redaction, DB health, rollback, password hashing/auditing, refusal and concurrent
bootstrap are tested with real PostgreSQL/Psycopg; existing API/WebSocket tests also run.
Tests do not need Brevo or send email.

Current verification:
- **25/25 backend tests passed**, including all existing DEMO API/WebSocket tests.
- PostgreSQL 17 disposable Docker database on a random loopback port and tmpfs; no Neon
  schema access during integration tests. Test credentials kept in a private temporary file.
- Neon pooled connectivity: **passed**, read-only SELECT 1 only.
- Configured direct endpoint: **blocked safely** because the private value still identifies
  a pooler hostname. Replace `PBL6_DATABASE_URL_DIRECT` privately with the actual development
  direct endpoint before migration/first-Admin commands. `.env` was not modified.
- Compose configuration validated without dumping credentials. Backend image built under
  a separate test tag; existing services were not restarted or replaced.
- Built-image dependency check, packaged Alembic head and isolated non-root container
  DEMO health/telemetry smoke checks passed. Optional database health returned not_configured
  without affecting DEMO.
- Offline migration SQL generated and reviewed. No Neon upgrade, downgrade, stamp,
  bootstrap or email operation was executed.

## Files

Updated: `backend/requirements.txt`, `backend/Dockerfile`, `backend/app/core/config.py`,
`backend/app/main.py`, `backend/app/api/routes.py`, `compose.yaml`, `.env.example`.

Added: `backend/app/db/{__init__,models,database,bootstrap,cli}.py`, `backend/alembic.ini`,
`backend/alembic/env.py`, `backend/alembic/script.py.mako`,
`backend/alembic/versions/20261127_0001_initial_auth_storage.py`,
`backend/tests/test_database.py`, this document.

References: [SQLAlchemy PostgreSQL/Psycopg](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#module-sqlalchemy.dialects.postgresql.psycopg),
[Psycopg binary installation](https://www.psycopg.org/psycopg3/docs/basic/install.html),
[Alembic offline SQL](https://alembic.sqlalchemy.org/en/latest/offline.html).
