# Auth/mobile and hardware integration review

Integration branch: `integration/auth-mobile-hardware`.
Auth/mobile base: `e073970`; hardware merge: `0e1e56b60ee694d3d5ccf6cd56fff237a5ed2a07`.

## Integration decisions

- Keep shared cookie/native account authentication and ADMIN/OPERATOR/VIEWER permissions.
- Live motion requires both an authorized account and the existing operator key, CSRF token, ownership lease and hardware readiness checks.
- Bind operator sessions to the account session so another account cannot reuse an operator cookie. Logout releases the bound lease before revoking authentication.
- Preserve emergency STOP, command sequencing, freshness checks and the original 200 ms hardware watchdog. Keep the separate DEMO watchdog unchanged.
- Preserve live telemetry, camera, navigation and settings integration; keep physical movement disabled by default.
- Keep the seven-option launcher, `.venv` support and explicit build/recreate flow.
- Mobile source remains unchanged; its robot control provider remains DEMO-only.

## Verification

- Backend: 101 tests passed against disposable local PostgreSQL and fake bridge services.
- Frontend: production build and 18 unit tests passed.
- Mobile: typecheck and 29 tests passed, including native authentication against the isolated backend.
- Browser integration: 14 tests passed for hardware UI, account management and role enforcement.
- No Neon migrations, real email delivery, hardware activation or deployment performed.

## Before enabling physical movement

The account authorization dependency reads the database on live command/heartbeat requests. Real Neon/network latency must be measured against the unchanged 200 ms hardware deadline. A slow request must fail safely; this merge does not relax the watchdog or introduce an authorization cache. Physical STOP, lease expiry, reconnect, camera and navigation need acceptance testing with the hardware owner before live control is enabled.

The merge is staged for review; no commit or push is performed automatically.
