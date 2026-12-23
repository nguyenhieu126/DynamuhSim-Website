# Website login and sessions

The website always checks `/api/auth/me` before rendering the shared dashboard layout.
Anonymous visits to `/`, all dashboard deep links and reloads redirect to `/login`.
There is no DEMO login or authenticated localStorage flag. A still-valid server session
can reopen Dashboard without typing a password again; expiry/revocation requires sign-in.
The robot simulation is still available *after* sign-in and never creates an identity.

## API / security

- `POST /api/auth/login`: JSON `{email, password, remember}`. Verifies the existing
  Argon2 password hash and requires ACTIVE + verified account. Email is normalized.
  Website returns UUID, email, full_name, role and permissions, never password/hash/session token. Native response is documented below.
- `GET /api/auth/me`: resolves the cookie or approved native bearer against database sessions and current account
  status/role on every request. Expired, revoked, disabled and unverified accounts fail closed.
- `POST /api/auth/logout`: revokes the DB session, audits logout and clears the cookie.
- Cookie `pbl6_session`: random 256-bit token; only its SHA-256 digest is persisted.
  HttpOnly, host-only, Path=/, SameSite=Lax. New sign-ins rotate a previous browser session.
  Persistent cookie. Sign-in is required again after sign-out or 48 hours without use
  (30 days with Remember Me). An open website polls `/api/auth/me`, which slides the expiry
  to 48 hours from now at most once per hour. Only HTTP 401 signs the browser out; a database
  or network failure keeps the current user on screen and is retried. The password is never remembered.
- Set `PBL6_AUTH_COOKIE_SECURE=true` for HTTPS. The default false supports localhost HTTP.
  Compose passes this setting to backend runtime. Prefer a same-origin frontend/API;
  CORS permits credentials only for explicitly configured `PBL6_CORS_ORIGINS`.
- Login, logout and settings writes require an allowed Origin. Cookie credentials alone
  do not authorize cross-origin mutations. Auth request validation never echoes credentials.
  All API responses use Cache-Control: no-store.
- DB audit counters rate-limit failed login attempts: 5/normalized email address (known or unknown) or 100/backend-observed
  client IP in 15 minutes. Audit context stores only a SHA-256 email correlation key,
  not the supplied email/password. Transaction locks coordinate multiple backend workers. Request
  forwarding headers are not blindly trusted; behind the current proxy multiple browsers
  can share an observed IP. Configure trusted deployment edges before changing that policy.
- Robot status/telemetry/settings APIs require authentication; settings writes additionally
  require ADMIN. Health remains public for Docker. No movement/physical STOP
  endpoints were added or enabled. WebSocket requires allowed Origin + session and rechecks
  session validity every 5 seconds. Existing snapshot schemas and robot behavior are unchanged.
- The frontend profile shows the real `/me` name, email and role and includes Sign Out.
  Manage Users reads and mutates real users through `/api/admin/users`; every
  operation requires a live ADMIN session. Native and website clients share these records.
- `POST /api/auth/register` accepts `{full_name,email,password}`, creates a PENDING VIEWER
  with an Argon2 password, and sends a six-digit code over authenticated TLS SMTP to Brevo.
  An existing pending account can retry using its original password. Existing active/disabled
  accounts are never overwritten. After committing the PENDING account/challenge, HTTP 201
  returns `delivery_status: "queued"`; Brevo delivery runs after the response without holding
  authentication locks or DB connections. This is not confirmation of sent/delivered email.
  SMTP failure invalidates that challenge and records `verification_delivery: FAILURE`;
  the account remains PENDING, cannot sign in, and can retry/resend after cooldown.
  SMTP acceptance does not guarantee inbox delivery;
  check Brevo transactional logs, verified sender, account limits, and the spam folder.
- `POST /api/auth/verify-email` accepts `{challenge_id,code}`: five-minute expiry, maximum
  five attempts, constant-time comparison of HMAC-SHA256 (keyed by `PBL6_OTP_PEPPER`).
  A successful one-time code activates the VIEWER and redirects the website to Login.
  Verification never creates a login session. No plaintext codes are stored in DB/logs.
- `POST /api/auth/resend-verification` accepts `{challenge_id}`, invalidates the previous
  code, and sends a replacement. Delivery limits: 60-second cooldown, five/user/hour,
  ten/backend-observed IP/hour. SMTP failures count toward the IP delivery budget.
- Runtime SMTP settings: `PBL6_EMAIL_PROVIDER=brevo` (existing `smtp` also supported),
  `PBL6_SMTP_HOST`, `PBL6_SMTP_PORT` (587 STARTTLS or 465 TLS), `PBL6_SMTP_USERNAME`,
  `PBL6_SMTP_PASSWORD` (SMTP key), `PBL6_EMAIL_FROM` (verified sender),
  `PBL6_EMAIL_FROM_NAME`, `PBL6_OTP_PEPPER` (stable random secret, at least 32 characters).
  Compose passes them to the backend only. Auth proxy timeout is 60s to allow Neon wake-up
  and slow network operations; the browser waits up to 65s.
- `POST /api/auth/forgot-password` accepts `{email}` and returns the same conditional message
  for active, unknown, pending and disabled accounts. Only verified ACTIVE accounts receive mail.
  Per-email cooldown is 60 seconds, budget five/hour; IP budget 20/hour, including unknown emails.
  Brevo mail runs in an in-process background task after the generic response so SMTP latency
  does not reveal account existence. Delivery success/failure is audited without secrets;
  failed delivery invalidates that challenge. Check Brevo transactional logs if mail is absent.
- Recovery links use trusted `PBL6_PUBLIC_WEB_URL` (an origin; HTTPS except loopback HTTP),
  never request Host headers. The random 256-bit token is in the URL fragment, which is not sent
  to HTTP access logs. Only its SHA-256 digest is stored. Links expire after 15 minutes, are
  single use, allow at most five attempts, and are invalidated when a new link is requested.
- `POST /api/auth/reset-password` accepts `{challenge_id,token,password}`. Successful recovery
  stores a new Argon2 hash, consumes recovery challenges, revokes every existing session,
  clears the browser cookie, and returns the website to Login. It never activates pending or
  disabled accounts or grants a session. Earlier per-email login failures are ignored after a
  password change, without deleting audit history; the global IP budget still applies.
- SMTP background tasks are not a durable queue: a backend restart during delivery can lose
  an email/code. Request a new code or link after cooldown. No new database schema is required.
- Mail is scheduled only after a successful database commit. A failed commit sends no email.
  Background deliveries do not provide durable retries; a durable encrypted outbox/worker would
  require a separate schema/operations change. No migration was introduced here.

## Authentication latency

Before accepting HTTP requests, backend startup prepares two database connections with
read-only `SELECT 1` probes. This moves initial TLS/SQLAlchemy dialect setup out of the
first sign-in request. A failed warmup logs a sanitized warning and still permits status/DEMO
service startup; authentication continues to fail closed when the database is unavailable.
The runtime pool retains up to five connections (the same total concurrent limit as before),
uses LIFO reuse and still checks stale connections with pre-ping. It does not periodically
ping Neon or disable compute suspension. Direct migration/CLI connections retain NullPool.

Login reads the locked account and both failure budgets in one statement, including
unknown-email budgets, then writes session/audit/user timestamps in one DML-CTE statement.
Registration similarly combines account/counter reads and creates the pending account,
challenge and audit atomically in one statement. Forgot-password batches both locks,
its three counters, and challenge/audit writes. All cookies/mail tasks still follow a
successful commit. Password hashing parameters, verification and cross-worker limits
are unchanged. Registration/recovery HTTP responses do not wait for SMTP delivery.

Measured on the development machine on 2026-11-27:

| Probe | Before | After |
| --- | ---: | ---: |
| First Login after app startup | 6092 ms | 2155 ms |
| Later Login | 2425 ms | 2144 ms |
| Register | 2739 ms | 2148 ms |

These are real FastAPI requests against isolated local PostgreSQL through a TCP proxy
adding 150 ms in each direction (300 ms RTT), with SMTP mocked. First-connection setup
now happens during startup, not inside the first Login measurement. They are not a claim
of live-user end-to-end timings or inbox delivery time. No test account/session/audit was
written to Neon. A separate read-only Neon probe measured initial checkout at 4538 ms,
a complete lock + three-read + commit probe at 6275 ms cold and 1940–2044 ms warm.

Auth responses include a credential-free `Server-Timing: app;dur=...` header, visible in
browser DevTools Network, to distinguish backend execution from browser/proxy overhead.
Startup warmup is not a guarantee against later reconnects, Neon resume time, connection
pool contention or network jitter. The current database is in `us-east-1`; consistent
1–2 second responses still depend on backend/database proximity and network conditions.
See [Neon latency guidance](https://neon.com/faster),
[Psycopg pipeline mode](https://www.psycopg.org/psycopg3/docs/advanced/pipeline.html),
and [SQLAlchemy LIFO/pre-ping](https://docs.sqlalchemy.org/en/20/core/pooling.html#using-fifo-vs-lifo).

No new migration is required: revision `20261127_0001` already contains the required tables.
No test user, session or audit fixture is written to Neon by automated tests. No production
Admin password is known to or stored in this code. First Admin uses the existing interactive CLI.

## Run

Use root `.venv/`. `./run.sh --backend` loads root `.env` privately via Uvicorn's env-file
option. `./run.sh --frontend` uses the Vite same-origin API proxy. For the Docker website:

```bash
docker compose up -d --build backend frontend
```

Open `http://localhost:8080/`; it redirects to Login unless a valid session already exists.
Sign in with the Admin account created by `bootstrap-admin`. Database/configuration/network
errors show an error and never grant Dashboard access. Neither startup nor this command
runs migrations automatically.

## Verification

Backend: real PostgreSQL 17 fixtures on loopback/tmpfs; `PYTHONPATH=backend .venv/bin/python
-m pytest backend/tests -q` with `PBL6_TEST_DATABASE_URL` pointing to a dedicated local
`pbl6_test_*` database. Fixture guards prohibit remote/Neon DDL. Without that test DB,
integration cases skip. Existing robot behavior tests use a dependency override solely
within tests; authentication cases use actual Argon2 verification and persisted sessions.

Frontend: typecheck, production build and Vitest. Playwright `auth-users.spec.mjs` and
`console.spec.mjs` use `PBL6_E2E_EMAIL`/`PBL6_E2E_PASSWORD` for a dedicated disposable
local test user and real test backend, not mocked authentication. Never point these login
fixtures at a production account or Neon: the tests intentionally create/revoke sessions
and exercise failed-login counters. Required viewports include 1920×1080, 1440×900,
1366×768, 768×1024 and 390×844.

References: [Starlette cookies](https://www.starlette.io/responses/#set-cookie),
[OWASP session management](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html),
[OWASP CSRF prevention](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html).

## Admin user management

`/manage-users` now reads PostgreSQL accounts instead of browser-memory sample records.
It is independent of the robot's DEMO/live data source. Only authenticated, verified,
ACTIVE users with the ADMIN role may call these endpoints:

- `GET /api/admin/users?q=&role=&status=&page=1&page_size=10`: literal name/email search,
  enum filters, stable pagination (up to 100/page) and global account summary. A single
  database statement returns public rows, filtered count and summary from one snapshot.
- `GET /api/admin/users/{id}`: public profile, verification and login/creation timestamps.
- `POST /api/admin/users`: `{full_name,email,password,role}` creates a PENDING account
  with an Argon2 password hash. Role defaults to VIEWER. The verification email is queued
  after commit and contains a code and `/verify-email#challenge_id=...&email=...` link.
  The recipient verifies their own email before signing in. Initial passwords are never
  returned or emailed; the recipient can use Forgot Password after verification.
- `POST /api/admin/users/{id}`: `{full_name,role}` updates name/role. Email is immutable
  here because it is tied to verification; password/hash and verification state cannot
  be changed through this endpoint.
- `POST /api/admin/users/{id}/status`: `{enabled: boolean}` disables or enables an account.
  Enabling an unverified account returns it to PENDING, never ACTIVE.

Mutations require a trusted Origin and serialize using a transaction advisory lock.
The caller's session, ADMIN role and ACTIVE status are rechecked inside that transaction,
so a request authorized before a concurrent demotion/revocation cannot write afterward.
Admins cannot disable themselves or remove their own Admin role; the last active Admin
is protected. Role/status changes revoke the target's existing sessions. Each committed
mutation records the actor, target and allowlisted role/status metadata in auth_audit_logs.
All list/detail output is schema-allowlisted and never exposes hashes, tokens or OTPs.
No DELETE endpoint or automatic changes to existing users are introduced.

Uses the existing `20261127_0001` schema; no new migration is needed. Tests write only to
loopback `pbl6_test_*` PostgreSQL and mock SMTP. The browser mutation suite additionally
requires an explicit isolated-local opt-in and the dedicated test server at port 5174;
it must not be pointed at the normal Docker/Neon website.

## Role permissions

The canonical policy is `app/core/permissions.py`. Login and `/api/auth/me` return a
computed, read-only `permissions` array derived from the database role. The frontend
uses those grants for navigation/buttons and fails closed if the auth response lacks
valid permissions. Client-supplied role/permissions are never accepted during login.
Each API request still authenticates against the current database user/session; UI
grants do not authorize server writes.

| Function | ADMIN | OPERATOR | VIEWER |
| --- | --- | --- | --- |
| Dashboard, camera, SLAM view, AI detections/events, telemetry | View | View | View |
| Manual ownership/keyboard/speed and navigation/map actions | Operate | Operate | View only |
| System Settings, motion geometry/limits, AI/safety configuration | Edit | View only | View only |
| User directory, account/role/status management | Manage | Denied | Denied |
| Theme, filters, map zoom/fullscreen, camera view selection | Own view | Own view | Own view |
| STOP safety action | Available | Available | Available |

Operators are responsible for operation, not changes to system calibration, watchdog,
safety limits or account permissions. Viewers can inspect Manual Control and Mapping
pages but cannot claim ownership, drive with keys/pointers, stage/cancel goals or
save/load map selections. These checks also exist in action handlers and shared robot
context, so removing a disabled attribute is insufficient. Losing operation permissions
or switching users clears local ownership and velocity. STOP remains available to every
signed-in role; it only invokes the existing safe stop implementation.

Authorization and hardware capability remain separate: physical movement, Nav2 goal,
map import/export and calibration APIs are still unavailable for ALL roles until a
verified adapter exists. Current operations remain explicitly labelled DEMO/local;
no command endpoint was created by this role policy.

Settings now reads `GET /api/settings` and Admin saves use `PUT /api/settings` rather
than browser-only localStorage. Thus all roles see the same server configuration.
Only ADMIN may PUT, with trusted Origin and existing stopped/demo safety checks;
Operator/Viewer receive 403 even for direct requests. No success is shown until the
server confirms persistence. Theme remains a personal browser preference for all roles.
This store is still DEMO-only and is never consumed by hardware drivers. Existing
browser-only drafts are not silently uploaded or treated as server configuration.

This follows [OWASP's authorization guidance](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html)
for explicit grants and per-request checks. No database migration or existing-account
role update is necessary.

For browser regression tests, use `backend/tests/e2e_app.py` ONLY with a disposable
loopback `pbl6_test_*` database. It seeds test accounts (`admin`, `operator`, `viewer`
at `example.com`, password `Test-Only-Admin-2026!`) and stubs SMTP. For example:

```bash
PBL6_TEST_DATABASE_URL='postgresql+psycopg://TEST_USER:TEST_PASSWORD@127.0.0.1:55433/pbl6_test_rbac' \
PYTHONPATH=backend:backend/tests .venv/bin/python -m uvicorn e2e_app:app --host 127.0.0.1 --port 8001
```

Serve a separate Vite frontend on localhost:5174 with API/WS proxy targeting localhost:8001.
The role browser suite requires `PBL6_TEST_URL=http://127.0.0.1:5174` and
`PBL6_E2E_RBAC=isolated-local`; it refuses to run against the normal Docker website.
Use `npm run test:e2e -- roles.spec.mjs` with these variables. SQL-backed unit/integration
tests use the existing loopback-only `PBL6_TEST_DATABASE_URL` fixture guard.


## Native mobile compatibility (2026-11-28)

The explicitly approved native extension uses the existing opaque `auth_sessions`
credentials and expiry, with no migrations or new token tables. Requests opt in
with `X-PBL6-Client: native`, no Origin and no `pbl6_session` cookie. Native
`POST /api/auth/login` returns `{user, session_token, expires_at}` without Set-Cookie;
protected HTTP requests use `Authorization: Bearer <session_token>`. Login's OpenAPI
response union documents both shapes. Public registration/verification/recovery
and Admin endpoints keep their exact methods and payloads.

This opt-in is not authentication by itself. Cookie/browser writes still require
trusted Origin. CORS is unchanged and does not permit the custom native header for
cross-origin browser calls. Hybrid cookie/native attempts cannot bypass CSRF;
a request with a browser Origin is never given the native token response. Tokens
are hashed in the same table and are revoked by logout, reset and Admin role/status
changes exactly as browser sessions are. Native logout revokes the supplied bearer.
There is no refresh endpoint or separate mobile backend. Production native clients
must use HTTPS. Mobile storage, connection configuration, tests and remaining
email-link limitations: [mobile/AUTHENTICATION.md](../mobile/AUTHENTICATION.md).
