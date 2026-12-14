> Login asks only for account credentials. API origin is developer configuration
> (EXPO_PUBLIC_API_BASE_URL); USB debug defaults to 127.0.0.1:8000.

# Mobile authentication and user management

Implemented on 2026-11-28. Native React Native screens share the existing FastAPI
application, `users`, `auth_sessions`, verification/recovery challenges and Neon
configuration. No separate backend/database, migration, robot endpoint or frontend
source change is involved. The user explicitly approved the minimal native
transport addition after the cookie/Origin incompatibility was identified.

## API contract inspected and reused

All paths below belong to the existing backend. Public auth requests use
`X-PBL6-Client: native`, omit browser cookies and do not forge a website Origin.
Protected requests additionally use `Authorization: Bearer <opaque-session-token>`.

| Method/path | Payload / response |
| --- | --- |
| POST `/api/auth/login` | `{email,password,remember:true}` → native `{user,session_token,expires_at}`; website response/cookie remain unchanged. |
| GET `/api/auth/me` | Current `{id,email,full_name,role,permissions}`; validates the current database account/session. No account-status field. |
| POST `/api/auth/logout` | `{}`; revokes this session, HTTP 204. |
| POST `/api/auth/register` | `{full_name,email,password}` → `{challenge_id,email,resend_after,delivery_status}`. Public registrations never choose a role; backend defaults to VIEWER. |
| POST `/api/auth/verify-email` | `{challenge_id,code}` → `{verified:true}`; returns to Login, never creates a session. |
| POST `/api/auth/resend-verification` | `{challenge_id}` → new challenge metadata and cooldown. |
| POST `/api/auth/forgot-password` | `{email}` → same eligibility-preserving message for known/unknown accounts. |
| POST `/api/auth/reset-password` | `{challenge_id,token,password}` → `{reset:true}`; existing sessions are revoked by backend. |
| GET `/api/admin/users` | `q`, optional `role/status`, `page`, `page_size=10`; returns items, matched total, page metadata and global status summary. |
| GET `/api/admin/users/{id}` | Account fields including status, verification and timestamps. |
| POST `/api/admin/users` | Admin `{full_name,email,password,role}` → `{user,delivery_status}`; verification remains required. |
| POST `/api/admin/users/{id}` | Admin `{full_name,role}` → committed account. Email cannot be edited here. |
| POST `/api/admin/users/{id}/status` | Admin `{enabled:boolean}` → committed account. No deletion endpoint is invented. |
| GET `/api/health` | Existing public connection probe; does not establish robot readiness. |

Roles are exactly ADMIN, OPERATOR and VIEWER; statuses are ACTIVE, PENDING and
DISABLED. Passwords follow the website/backend rules: 8–128 characters with lower
case, upper case, a digit and a non-whitespace symbol. OTP is six digits, valid for
five minutes; the backend owns attempt budgets and expiry. Reset links are valid
for 15 minutes and single-use. UI respects server cooldown and Retry-After.

## Session transport and storage

Backend `auth.py` adds an opt-in **non-browser** transport. It uses the same
opaque random session token and hashed session row as cookie login. No JWT,
refresh credential, refresh endpoint, signing key or new table is added. Native
login requests Remember Me and therefore uses the existing 30-day server expiry.
The API's OpenAPI login response describes both website and native shapes.

The opt-in applies only with `X-PBL6-Client: native`, no Origin header and no
`pbl6_session` cookie. Browser/cookie writes still require a trusted Origin; the
existing CORS configuration is unchanged and does not allow this custom native
header for cross-origin browser requests. Cookie CSRF rules are not weakened.

Credentials are kept in memory and `expo-secure-store`, together with expiry and
the exact backend origin. They are never stored in AsyncStorage. AsyncStorage
contains existing non-secret preferences/URL and a sign-out tombstone; the latter
blocks restoration even if deleting SecureStore fails offline. Credential writes
are serialized. Passwords, OTPs and reset tokens are never persisted or logged.

Startup validates the stored expiry/origin and calls `/me` before exposing
protected screens. Restore is single-flight; stale login/restore responses cannot
reopen the app after logout. Foreground and 60-second active-app checks validate
permissions/session state. A 401 clears credentials and redirects to Login. A
403 reports insufficient permissions. Offline/timeout bootstrap fails closed and
allows an explicit retry without manufacturing an authenticated session.

There is **no refresh-token API** in this backend. Expired or revoked opaque
sessions require sign-in; no nonexistent refresh call, silent mock renewal or
unbounded retry is used. Logout revokes local motion immediately, attempts server
revocation and clears local credentials. If server revocation fails offline, the
app explicitly says it signed out locally and does not claim remote success.

## Screens, navigation and permissions

Native screens: Login, Register, Verify Email, Forgot Password, Reset Password,
Profile and Manage Users. Auth pages use native inputs, 48 dp controls, password
visibility controls, safe areas and keyboard avoidance. Duplicate submissions are
blocked. Dark/light colors and bundled fonts are reused.

Expo Router protected groups remove dashboard history after sign-out. Startup
shows branded session verification. Auth routes omit the normal app header,
robot STOP and bottom navigation; the existing five-tab bar stays unchanged for
protected application screens. Reset Password is public even for an already
signed-in user, and is also outside the normal shell.

| Capability | ADMIN | OPERATOR | VIEWER |
| --- | --- | --- | --- |
| View dashboard/camera/map/AI/sensors/account | Yes | Yes | Yes |
| Live robot telemetry | Yes | Yes | Yes |
| Save local system-settings preferences | Yes | No | No |
| Personal light/dark/system appearance | Yes | Yes | Yes |
| Manage Users entry, screen and API | Yes | No | No |
| Local STOP | Yes | Yes | Yes |
| Physical movement or physical STOP acknowledgment | Unavailable | Unavailable | Unavailable |

UI uses server `permissions` and the ADMIN role for Manage Users; backend checks
remain authoritative. Admin mutations confirm role/status changes, block self
role changes/deactivation in UI and still rely on backend safeguards. Search is
debounced 200 ms, cancels older requests and keeps existing cards during reload.
Confirmed updates appear immediately before background revalidation. Losing
permission clears previously displayed list data.

RobotContext guards movement/settings actions as well as buttons. Existing speed
calculation, reducer, joystick, STOP text and 500 ms watchdog remain in place.
Logout, revoked session, changed permissions, background and Control route blur
clear local motion/authority. Authentication never enables physical control.

## Android connection configuration

Use Node 22.13+ and an SDK 58-compatible Expo client. `expo-secure-store` is the
only new native module. Expo/Router were aligned to SDK compatibility checks.
Copy `.env.example` to `.env.local` and configure only public origins. Restart
Metro after changing EXPO_PUBLIC variables. A nonempty `EXPO_PUBLIC_API_BASE_URL`
is the deployment origin. Legacy saved Login URL preferences are no longer used.

**Safest USB development path with the current loopback-only Docker ports:**

```sh
# Repository root: start the updated backend (no migrations required).
./run.sh --build
adb reverse tcp:8000 tcp:8000
adb reverse tcp:8080 tcp:8080
adb reverse tcp:8081 tcp:8081
```

Then in mobile/.env.local:

```dotenv
EXPO_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
# Match PBL6_PUBLIC_WEB_URL exactly. localhost and 127.0.0.1 are different origins.
EXPO_PUBLIC_WEB_URL=http://localhost:8080
```

```sh
cd mobile
nvm use
npm ci
npx expo start --localhost --port 8081
# For the native development app instead of Expo Go:
npx expo run:android --device --port 8081
```

Root `run.sh --mobile-usb` / `--mobile-usb-update` automatically reverse Metro, BACKEND_PORT and FRONTEND_PORT to the selected USB phone. They do not start the backend. If a debug app
was built before installing SecureStore, rebuild it once. USB forwarding is
independent of scanning a Metro QR code. The 8080 reverse also lets a USB-connected
phone reach localhost website reset links; forward different configured ports
accordingly. A physical device connected only through Wi-Fi cannot use PC
localhost without USB forwarding.

An Android emulator can use `http://10.0.2.2:8000` in development. For physical
Wi-Fi testing, use a reachable trusted HTTPS host, or explicitly bind a local
development backend on the trusted LAN and restrict the firewall to the test
phone. Compose defaults to loopback; configure BACKEND_BIND_HOST / FRONTEND_BIND_HOST explicitly for trusted LAN access (see ../docs/network-setup.md); do not
expose the database or disable TLS validation. Non-development builds require
HTTPS. Android debug cleartext policy/device behavior must be checked on device;
use HTTPS if the development client blocks HTTP.

## Email links and remaining compatibility limits

Brevo is called only by the existing backend. Email links still target the
website; no Android App Links/domain association or email-template change is
silently added. Users may finish recovery in the browser or paste the complete
trusted website link into native Reset Password. `EXPO_PUBLIC_WEB_URL` must match
the email origin. A `pbl6://reset-password#challenge_id=...&token=...` development
link is also supported by the declared app scheme. `+native-intent` extracts
secrets into an ephemeral subscribed store before returning a sanitized route;
tokens never become Router parameters/history. Repeated incoming links while the
screen is open are supported. Scheme links require a client that registers pbl6;
Expo Go users can use the paste/browser fallback.

There is no authenticated Change Password endpoint or user-status field on `/me`;
Profile explains the verified session and routes password changes through email
recovery. Robot telemetry is read from the authenticated backend. Settings are on-device preferences.
Browser preview is not proof of native session/storage behavior. The current native bearer/SecureStore transport targets Android/iOS; Expo web preview can inspect auth forms but does not add a CORS bypass or a browser token-storage fallback. Use the existing website for browser authentication.

## Focused automated checks and device acceptance

Run with Node 22.13+:

```sh
npm run typecheck
npm test
npm run lint
npx expo install --check
npx expo-doctor
npm run export:android
```

`tests/auth.test.cjs` covers success/failure, duplicate login, restore, expired or
revoked sessions, logout, stale responses, storage failure, role gates, 401/403,
offline/timeouts, API contracts, SecureStore separation, reset-link privacy and
motion revocation. The existing eight robot safety tests still run unchanged in
behavior. `native-api.integration.test.cjs` is skipped unless explicitly pointed
to the disposable loopback backend on port 8001. See its isolated-local guard;
never point account-writing tests at Neon or normal application accounts.
Backend `test_native_auth.py` exercises real PostgreSQL state and stubbed SMTP,
including native/cookie coexistence, browser CSRF, website-created login,
mobile-created account visibility, cross-client revocation and password reset.

Android manual checklist (not claimed as executed):

- [ ] Login using an existing website account; verify incorrect/offline feedback.
- [ ] Register, receive Brevo OTP, resend cooldown, verify and return to Login.
- [ ] Restart/force-stop app and verify secure session restore without dashboard flash.
- [ ] Change role/disable user on website; check mobile request/foreground validation returns to Login.
- [ ] ADMIN can list/search/create/edit/enable/disable; self-demotion/disable blocked.
- [ ] OPERATOR has no Manage Users; VIEWER cannot operate or save Settings.
- [ ] Email reset browser/paste/custom-scheme flow; expired and reused tokens fail.
- [ ] Keyboard, large text, safe area and Android Back work on auth/modals.
- [ ] Logout and Back never reopen protected screens; offline logout reports its limitation.
- [ ] With the bridge disconnected, robot data displays as unavailable.
- [ ] Light/dark mode and the original five-item bottom bar remain consistent.

References: [Expo Router protected routes](https://docs.expo.dev/router/advanced/authentication/),
[Expo SecureStore](https://docs.expo.dev/versions/latest/sdk/securestore/),
[React Native networking](https://reactnative.dev/docs/network).
