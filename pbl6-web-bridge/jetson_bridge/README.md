# Jetson telemetry bridge

FastAPI website/backend runs on the PC. This separate native process runs on
Jetson, reads existing ROS 2 topics and serves the PC on port 8765. It does not
start firmware, micro-ROS Agent, drivers, SLAM or Nav2. Keep existing hardware
bringup running separately. No ROS installation is needed in the PC containers.

## Files to copy from Website

Preserve these paths under a separate `~/pbl6-web-bridge/` on Jetson:

```text
pbl6-web-bridge/
├── jetson_bridge/              # Entire directory, INCLUDING private .env
└── backend/
    ├── requirements.txt
    └── app/schemas/robot.py
```

`jetson_bridge/` alone is insufficient: Python imports the shared schema and
requirements references the backend dependency list. This small backend subtree
is not another running website backend. No database/SMTP credentials are needed
on Jetson. Do not copy PC .venv, node_modules, root .env or frontend builds.

## One-time setup on Jetson

```bash
cd ~/pbl6-web-bridge
source /opt/ros/jazzy/setup.bash
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r jetson_bridge/requirements.txt
chmod 600 jetson_bridge/.env
```

Use system Python compatible with the installed ROS Python ABI. Do not copy a
PC virtual environment. Camera preview additionally needs importable `cv2` and
`numpy`; absent camera dependencies do not disable other telemetry.

## Start on Jetson

Source Jazzy and the actual robot workspace's `install/setup.bash`, preserving
its ROS_DOMAIN_ID and DDS configuration. Then:

```bash
cd ~/pbl6-web-bridge
bash jetson_bridge/start.sh
```

With no arguments this launcher reads `jetson_bridge/.env`, checks required
paths and **forces read-only operation**. It creates no motor command owner. It works from another
working directory too. Keep this process running. The optional
`ros2 launch jetson_bridge/readonly.launch.py` uses the same launcher.

Set PBL6_BRIDGE_HOST to the Jetson's specific private LAN IP (not 0.0.0.0),
PBL6_BRIDGE_PORT to 8765, and PBL6_BRIDGE_TOKEN to the same secret as the PC's
PBL6_JETSON_BRIDGE_TOKEN. Tokens must be at least 32 characters. Never commit .env.
Do not override ROS_DOMAIN_ID unless it matches the existing robot environment.

The PC points PBL6_JETSON_BRIDGE_URL to http://JETSON_IP:8765.
Check `ss -ltnp | grep ':8765'` on Jetson, and `/api/health` on the PC website.
A listening bridge does not prove sensors are publishing: verify `ros2 topic list`
and the website sensor freshness. Keep both machines' clocks synchronized.

Optional motor control is a separate supervised procedure requiring the Hardware
`dynamuhsim_control` package, reviewed safety gates and a single command owner.
The default read-only mode does not enable it. Explicit `bash jetson_bridge/start.sh --manual` requires PBL6_SAFETY_ACCEPTED=true in the Jetson private .env and the Hardware package already sourced; it forces navigation off. Follow `docs/manual-control-auth.md` on the PC for the activation and acceptance procedure.

Full repository docs (on PC): `docs/network-setup.md` and
`docs/hardware-integration.md`. Physical Jetson acceptance is still required.

## Preview rate and network profile

`PBL6_NETWORK_PROFILE` picks the preview defaults:

| Profile | Encode FPS | Max size | JPEG quality |
|---|---|---|---|
| NORMAL (default, also AUTO) | 6 | 480x360 | 70 |
| LOW_BANDWIDTH | 3 | 320x240 | 55 |

`PBL6_CAMERA_FPS` (1–30), `PBL6_CAMERA_MAX_WIDTH`, `PBL6_CAMERA_MAX_HEIGHT` and
`PBL6_CAMERA_JPEG_QUALITY` override single values; leave them empty to follow
the profile. A channel nobody has read for `PBL6_CAMERA_IDLE_S` (default 3 s) is
not encoded; its health still updates from the ROS header stamp, and the newest
frame is encoded on the next read. RGB and Depth share a worker with only latest
frames retained; overloaded hardware drops frames rather than queues them. The
PC relay shares channel fetches across viewers. No control/telemetry safety
limits change.

Live camera panels open RGB by default and stream only the selected channel;
hidden tabs pause video. With ThingsBoard media enabled, thumbnails and the
compact scan are sent every `PBL6_THINGSBOARD_MEDIA_INTERVAL` seconds (default 10).

## Network reliability

- `/snapshot` sends map/keepout/costmap only when their content version differs
  from the `X-PBL6-Grid-Have` header the backend sends. Without the header the
  response is the old full format, so an old backend keeps working. Deploy the
  bridge before the backend.
- Control POSTs with `X-Request-ID` are deduplicated (30 s): a retried heartbeat
  or goal returns the first result instead of running twice. STOP is never
  deduplicated and runs on its own executor.
- `/health` returns `bootId` and clocks; `GET /metrics` (token required) returns
  per-route request/error/latency counters, camera encode stats and host load.
- `start.sh` exports `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST` unless `.env`
  sets it, so DDS discovery does not go out over the Wi-Fi hotspot. Every node
  of the robot must use the same value (the Hardware `start_web_*.sh` do).
- Read-only diagnosis: `bash jetson_bridge/diag_jetson.sh <LAPTOP_IP> 20`
  (changes nothing; token read from `.env`, never printed).

See `docs/NETWORK_RELIABILITY_REPORT.md` and `docs/NETWORK_TROUBLESHOOTING.md`
in the Website repo.

## ThingsBoard Cloud (optional)

See [ThingsBoard integration](thingsboard/README.md) for the audit, telemetry
mapping, Ubuntu simulator, MQTT/RPC contract, Dashboard configuration and
Jetson acceptance checklist. ThingsBoard is disabled by default. Native mode
shares the existing telemetry cache; ThingsBoard movement commands remain
locked on physical hardware.

### Laptop backend with a phone hotspot

When the laptop runs Docker and the Jetson runs the native bridge, the
laptop needs the Jetson's Wi-Fi address. Use the same trusted hotspot on
both machines. Check the active profile on the Jetson with
`nmcli -f NAME,UUID,DEVICE connection show --active`. In the Jetson bridge
`.env` you may set these optional values instead of hard-coding a DHCP address.

```dotenv
PBL6_BRIDGE_HOST=127.0.0.1
PBL6_BRIDGE_WIFI_INTERFACE=wlP1p1s0
PBL6_BRIDGE_WIFI_UUIDS=<trusted-NetworkManager-profile-UUID>
```

Use comma-separated UUIDs without spaces for multiple profiles. The launcher
checks the active profile, selects one IPv4 address and prints the URL for
`PBL6_JETSON_BRIDGE_URL` in the laptop's backend environment. The service
still requires a private address and the matching token. Treat this as a
trusted LAN only. A profile UUID identifies a saved local configuration and
does not authenticate the remote hotspot.

If the IP changes, stop the robot and verify its state, restart the bridge,
update the laptop backend URL and recreate the backend container with the
new environment. Check that the laptop can reach the printed address. Some
hotspots isolate clients. Acquire a fresh control session before issuing a
new goal. Do not run a second controller on the Jetson.

## Social decision

The bridge also reads `/social/decision` (`mecanum_social_grid/msg/SocialDecision`) when the robot workspace has that
message. The map page, the route panel and the AI page then show in one line what the robot does about the people around
it: yield, dodge, wait, or its safe way out when it is stuck. Risk, group and the way out need
`social_profile:=jmid_risk` of the hardware branch `feat/jmid-risk-mppi`. Older workspaces simply leave them empty, and
older website backends never receive the field.

Each method has its own pair of checkouts, on branches with the same name in both repositories. On the Jetson
`bash v4.sh bridge MODE` of a hardware checkout starts the bridge of the website checkout with the same ending:

| Method | Hardware checkout | Website checkout | Branch |
|---|---|---|---|
| `jmid` | `~/DynamuhSim-Hardware-demo-jmid` | `~/DynamuhSim-Website-demo-jmid` | `feat/demo-jmid` |
| `near_far` | `~/DynamuhSim-Hardware-demo-near-far` | `~/DynamuhSim-Website-demo-near-far` | `feat/demo-near-far` |
| `jmid_risk` | `~/DynamuhSim-Hardware-jmid-risk` | `~/DynamuhSim-Website-jmid-risk` | `feat/jmid-risk-mppi` |

Run one method at a time: they share the ports, the ESP32 and the ROS domain. `jetson_bridge/.env` is one file for all of
them, linked from `~/DynamuhSim-Website`.
