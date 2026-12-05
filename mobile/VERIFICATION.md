# Authentication delivery verification — 2026-11-28

The current mobile implementation adds real authentication and ADMIN user management.
The earlier UI-only report is preserved below as history; its "no backend/auth" claims
apply only to that earlier phase. No commit/push, Android APK installation or physical
robot command was performed in this delivery. No frontend source/configuration or
Neon schema was changed. The explicitly approved backend native adapter is deployed
in the local Docker stack; frontend was recreated from its existing image for Nginx.

Installed versions: `expo@58.1.0`, `expo-router@58.0.33`, `expo-secure-store@58.0.3`.

## Current checks

| Command/check | Result |
| --- | --- |
| `npm run typecheck` | PASS, Node 22.23.5 |
| `npm run lint` | PASS, no warnings in final run |
| `npm test` with isolated HTTP integration enabled | 29/29 PASS, including the original 8 safety tests |
| `npx expo install --check` | PASS after aligning Expo/Router within SDK 58 |
| `npx expo-doctor` | 20/20 PASS |
| `npm run export:android` | PASS, final Android/Hermes bundle in ignored `dist/`; not an APK |
| Backend auth/registration/reset/admin/permission suites | 50 PASS in combined run; final native suite 6 PASS after adding the website-registration direction (51 unique checks total) |
| Real HTTP mobile client ↔ FastAPI ↔ isolated PostgreSQL | PASS: mobile registration/verification, website list visibility, native login, role change and disable revoke mobile sessions |
| Existing website cookie/Origin and native transport coexistence | PASS in isolated backend tests |
| Original motion reducer comparison | Identical to HEAD; command math unchanged and watchdog still 500 ms |
| Local Docker API/website smoke check | PASS; native response schema deployed, anonymous access denied, browser native-header CORS preflight blocked |
| Android device/emulator manual acceptance | NOT RUN; checklist remains in AUTHENTICATION.md |

All account-writing automated tests used loopback PostgreSQL `pbl6_test_mobile_auth`
and stub SMTP, never Neon/Brevo. The temporary test backend/database are stopped
and removed after verification. No raw passwords/OTPs/reset tokens are persisted
by mobile. Session credentials use SecureStore, not AsyncStorage. Runtime expiry
and account permissions remain controlled by the existing database-backed APIs.

The first Expo check identified two package versions needing alignment. They were
updated within SDK 58, and the checks above passed afterward. Expo Doctor was run
with a temporary Node 22/npm tool prefix because the shell initially provided
Node 20; no global Node/npm replacement was made.

## Files created or changed

- Configuration: `mobile/app.json`, `mobile/package.json`, `mobile/package-lock.json`,
  new `mobile/.env.example`.
- Router: updated `mobile/app/_layout.tsx`; new `mobile/app/(auth)/_layout.tsx`,
  `login.tsx`, `register.tsx`, `verify-email.tsx`, `forgot-password.tsx` in that group;
  new `mobile/app/reset-password.tsx`, `profile.tsx`, `manage-users.tsx`, `+native-intent.tsx`.
- New screens in `mobile/src/screens/`: `Login.tsx`, `Register.tsx`, `VerifyEmail.tsx`,
  `ForgotPassword.tsx`, `ResetPassword.tsx`, `Profile.tsx`, `ManageUsers.tsx`.
- Existing screens updated only for auth/permissions/configuration:
  `ManualControl.tsx`, `Mapping.tsx`, `More.tsx`, `Settings.tsx`.
- Shared UI: new `mobile/src/components/auth/AuthUI.tsx`; updates to
  `mobile/src/components/common/UI.tsx` and `AppShell.tsx`.
- Context: new `mobile/src/contexts/AuthContext.tsx`; guarded/reset-aware
  `mobile/src/contexts/RobotContext.tsx`.
- New services: `mobile/src/services/apiClient.ts`, `authSession.ts`, `authService.ts`,
  `secureSession.ts`, `authLinks.ts`, `authValidation.ts`, `userService.ts`.
- Existing `mobile/src/services/demoControl.ts`: adds an authorization predicate and
  opt-in development loopback validation; the motion reducer itself is unchanged.
- New types: `mobile/src/types/auth.ts`.
- Tests: new `mobile/tests/auth.test.cjs`, `load.cjs`,
  `native-api.integration.test.cjs`; existing `safety.test.cjs` only renames its
  provider test to distinguish robot networking from the new auth networking.
- Documentation: new `mobile/AUTHENTICATION.md`; updated `mobile/README.md` and this file.
- Approved backend compatibility exception: updated `backend/app/api/auth.py`,
  `backend/AUTHENTICATION.md`; new `backend/tests/test_native_auth.py`.

## Remaining limits

The backend uses opaque expiring sessions, not access/refresh token pairs; there is
no refresh endpoint to call. Expiry/revocation requires sign-in. Email reset links
still open the website; native supports trusted-link paste and the declared pbl6
scheme without putting secrets in Router parameters. Automatic verified Android
App Links would require a separate domain association/email-link configuration.
Profile cannot invent the status field or an authenticated password-change endpoint
missing from `/me`; it uses the existing email-recovery flow. Native storage, keyboard,
Back behavior and touch/lifecycle behavior still need real Android acceptance.

Full reused endpoint contracts, role matrix, secure USB/LAN setup and manual checklist:
[AUTHENTICATION.md](AUTHENTICATION.md).

---

## Historical UI-only delivery

# Mobile UI verification

Implemented and checked on 2026-11-26. Only the new `mobile/` directory is delivered.
No commit/push, APK build, publishing, backend connection, or robot command occurred.

## Automated results

| Check | Result |
| --- | --- |
| TypeScript strict check | PASS |
| Expo/React hooks lint | PASS |
| Expo dependency alignment | PASS |
| Expo Doctor | 20/20 PASS |
| Safety/validation tests | 8/8 PASS |
| Android JS/Hermes export | PASS, native bundle generated; not an APK |
| Expo start | PASS, Metro and app preview started |
| Six screens + More, 360×800 / 390×844 / 412×915 | PASS in Expo browser preview; no horizontal page overflow |
| One shared bottom bar | PASS, five equal-width tabs within viewport |
| Hold/release, joystick watchdog, STOP | PASS in preview; local velocity returns to zero |
| Route change / no auto-resume / Live lockout | PASS in preview and reducer tests |
| Theme and local settings restored after reload | PASS in preview |
| System theme follows light/dark device preference | PASS in delivered app preview |
| Android launch manifest from delivered mobile/ directory | HTTP 200, SDK 58, launch asset present |
| Track selection and map goal preview | PASS in preview |
| Backend API / telemetry socket requests | None observed; no adapter implementation exists |

Screenshots of the six implemented screens were visually reviewed against the six
Stitch references. The supplied spelling `telematry` was respected when reading
references. See README for image differences, touch-target adjustments and the
navigation normalization required by the task.

## Acceptance checklist

- [x] Expo app and TypeScript configuration in `mobile/`.
- [x] Expo Router routes, tabs and native stack structure.
- [x] Six screens, shared components, More menu.
- [x] Shared design tokens and bundled Inter / JetBrains Mono fonts.
- [x] Light, Dark, System theme choices and device-local preference storage.
- [x] Existing PBL6 branding and local DEMO image assets.
- [x] Clearly labeled local fixtures, unavailable hardware values marked N/A.
- [x] DEMO controls, slider, track selection, filters, maps and settings.
- [x] Live motor control disabled; no physical STOP acknowledgment claimed.
- [x] No unintended backend API calls.
- [x] Preview phone-size checks and Android bundle compilation.
- [x] Existing website, backend, Docker, run script and Stitch references untouched.
- [ ] Verify on an actual Android device/emulator: native touch cancellation,
  system safe areas, Android Back, backgrounding and font-scale behavior.
- [ ] Future authenticated FastAPI/WebSocket adapter and hardware safety validation.

Browser checks exercise React Native's Expo preview renderer. They cannot prove
native Android runtime behavior. No Android emulator binary or connected device
was available in this environment. All app components use native primitives; the
preview adapters are development dependencies only.
