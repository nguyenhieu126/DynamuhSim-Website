# Authentication status

Login is now real and mandatory. `/` and every dashboard route require a server-validated
cookie session. There is no Open DEMO dashboard link, mock login or localStorage identity.
Successful sign-in alone opens Dashboard. Reload restores a valid server session; logout,
expiry, revocation or disabled account denies subsequent access. Robot telemetry DEMO mode
remains a separate simulation source available after authentication.

See [backend authentication documentation](../backend/AUTHENTICATION.md) for API, cookie,
configuration, verification and deployment details. New shared frontend pieces are
`src/contexts/AuthContext.tsx` and `src/components/auth/RequireAuth.tsx`.

AuthLayout and the original transparent robot image are reused. The profile dropdown
uses real account data and Sign Out. ProtectedApp mounts RobotProvider only after login;
no dashboard shell or robot provider is mounted while checking/denying access. The frontend
never stores credentials or auth tokens. Cross-tab logout uses a non-sensitive timestamp
notification only; the server is always the source of truth.

Registration and email verification now use real backend APIs with Brevo SMTP. Registration
returns after the PENDING account/challenge is committed; email is queued in the backend
so the form does not wait for SMTP. A queued delivery never grants access or claims the
email was delivered. A successful
verification clears the pending challenge and immediately replaces the route with `/login`;
users must then sign in. Invalid/expired codes remain on the verification form. Only the pending
challenge UUID and email are kept in sessionStorage, never the password, OTP or a login token.
Registration no longer shows the preview banner/checklist/sample-state controls.

Password recovery now uses real `/api/auth/forgot-password` and `/api/auth/reset-password`
endpoints and Brevo email. The reset token is read from the emailed URL fragment and is never
stored in localStorage/sessionStorage. Missing/expired/used links cannot change a password.
After success, the current session is cleared and the browser returns to Login with a short
confirmation. No sample success or preview-state controls remain in the recovery forms.

Remaining previews:
- `/manage-users`: signed-in ADMIN only, sample records and disposable local actions.
  No account/role changes are persisted to Neon. Backend CRUD is not implemented.

Verification commands remain `npm run typecheck`, `npm run build`, `npm test`. Browser tests
require a real test backend with a disposable local PostgreSQL account. Set private
`PBL6_E2E_EMAIL` and `PBL6_E2E_PASSWORD` environment variables for the isolated test user,
then run `npm run test:e2e -- auth-users.spec.mjs console.spec.mjs`. Authenticated cases skip
when those variables are absent. No real Admin credentials should appear in test files.
