# Account-based control sessions

Manual and autonomous acquisition no longer require a shared Operator key.
An authenticated ADMIN or OPERATOR clicks Acquire control; the frontend first
creates a short-lived control session using the existing account session, then
requests the lease. VIEWER and anonymous accounts are denied by the backend.

The control session remains HttpOnly, bound to the account session and protected
by a CSRF token and trusted Origin. Native clients use existing native account
authentication. Logout invalidates bound control sessions and releases ownership.
The Jetson bridge token is unchanged and must never be entered in the browser.
PBL6_OPERATOR_KEY is no longer read or needed. Old instructions mentioning it
are superseded by this document.

This change does not enable motor output. Backend and Jetson readiness gates,
controlVerified, single-owner lease, 200 ms watchdog, limits and STOP are retained.
The default Jetson launcher still forces output off. `--manual` is an explicit
activation mode requiring PBL6_SAFETY_ACCEPTED=true and an importable Hardware
control package. Navigation stays disabled in both launcher modes.

Command/heartbeat use an in-memory grant bound to the account token hash and
control session. Grants expire after at most 5 seconds and never outlive the
account session. A separate task batches a DB refresh for the active owner,
waiting 1 second between checks; slow/failed checks cannot extend old grants.
Local logout/Admin role/status changes revoke local grants and leases; external
DB/session changes are bounded by the 5-second grant lifetime. The independent
200 ms movement lease/watchdog remains unchanged. No global login boolean exists.

## Manual activation (operator performs on secured hardware)

1. Keep Agent/drivers running, source Jazzy and the actual control workspace.
   Confirm fresh diagnostics/IMU/encoders and one final command owner only.
2. On Jetson set PBL6_SAFETY_ACCEPTED=true in its private jetson_bridge/.env
   only after physical acceptance. Stop the read-only bridge and run
   `bash jetson_bridge/start.sh --manual`. It may publish zero to clear the
   firmware reconnect latch but does not grant movement ownership by itself.
3. On PC set PBL6_ENABLE_LIVE_CONTROL=true, PBL6_ENABLE_NAVIGATION=false in
   root .env, and rebuild/recreate backend with the updated code.
4. Sign in ADMIN/OPERATOR, acquire manual control and test bounded movement
   with wheels secured off the ground and physical power cut available.
   Verify release, STOP, disconnect and watchdog independently.
5. End with STOP, stop the manual bridge and restart it without --manual.

Do not run a standalone cmd_vel bridge/teleop/another command owner alongside
the armed bridge. Do not relax watchdogs or forge readiness diagnostics.
