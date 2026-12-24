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
control session. Grants expire after at most 120 seconds without a successful check and never
outlive the account session. A separate task refreshes the active owner every
5 seconds; slow/failed checks cannot extend old grants, but no longer revoke them.
Local logout/Admin role/status changes revoke local grants and leases; external
DB/session changes are seen by the next refresh (5 seconds while the database answers). The independent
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

## Speed

Every manual session starts at 25 % of the robot limits (0.22 m/s forward with `max_vx: 0.88`), also after an
automatic reconnect. There is no acceleration ramp between the website and the motors, so the first key press
applies the selected speed at once. `control_owner.yaml` in the Hardware repository lifts slow manual commands to
`min_vy_active` 0.35 m/s sideways and `min_wz_active` 1.20 rad/s in rotation; below about 40 % those two
directions are therefore faster than the percentage suggests.

## What ends control, and what does not

| Event | Result |
| --- | --- |
| STOP, Space while driving, Release, sign-out, role change | Control ends at once |
| No frame reaches the Jetson for one lease (1 s manual, 3 s autonomous) | The robot stops. Manual control is taken back automatically for up to ~10 s, at zero speed: a drive key must be pressed again. A navigation goal is never resumed; press Đi tới again |
| One lost heartbeat, one slow poll, a database outage under 120 s | Nothing, as long as the Jetson keeps confirming frames |
| A route of several stops loses control, or a stop fails | The robot stops and the route is paused with the reason. Only a person pressing Đi tiếp continues it, from the same stop |
| Somebody presses STOP or drives while a route rests between two stops | The next claim is a continuation (`resume`) and is refused; the route is paused |
| Window loses focus, telemetry WebSocket reconnects | Motion stops, control stays |
| Tab hidden for 2 minutes in manual mode | Control is released with a message |
| Another operator holds control | Claim is refused (409); control is never taken over |

The lease is the smaller of the server setting (`PBL6_CONTROL_LEASE_MS`, `PBL6_AUTO_LEASE_MS`) and what the
Jetson grants (`PBL6_MAX_LEASE_MS`, `PBL6_AUTO_LEASE_MS` in `jetson_bridge/.env`), so the two files no longer
have to match. HTTP 422/423 from the Jetson remain final; the page shows the reason in words and logs the code
in the browser console.
