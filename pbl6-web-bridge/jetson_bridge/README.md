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

## Preview rate

`PBL6_CAMERA_FPS=5` sets the preview encoder rate per channel. Legacy
values above 5 up to 30 are capped at 5. The backend shares a latest-frame
cache for HTTP and WebSocket viewers, with a maximum of 5 RGB and 5 Depth
fetches per second per process. RGB previews fit 416×312 and Depth fits
320×240, both at JPEG quality 60. Live camera panels open RGB by default.
Selecting Depth closes the RGB socket and vice versa. Only the selected
channel streams to the viewer at up to 5 FPS. Hidden tabs pause video.

When optional ThingsBoard media is enabled, `PBL6_THINGSBOARD_MEDIA_INTERVAL=10.0`
sends thumbnails and the compact scan every ten seconds. Preview settings
do not change ROS sensor rates, navigation, control deadlines or OCR captures.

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
