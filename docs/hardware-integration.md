# DynamuhSim Website ↔ Hardware integration

## Scope, revisions and ownership

This local integration was implemented against:

- Website: `d961af0e67159767ccac42e5717d42166efdc98b`.
- Hardware: `85e9bcb095fe0517677d5c01cf742f862127e717`.

Local source, not GitHub HEAD or old prose, is authoritative. No pull/push,
commits, remote branches, PRs, SSH deployment, firmware upload or hardware
activation was performed. Tests use fake ROS messages, publishers and action
clients. **Offline verified does not mean hardware verified.**

```text
React browser — same-origin HTTPS — Website FastAPI (PC / Docker)
                   | backend-only bearer credential, HTTP over trusted LAN/TLS
                   v
Jetson native FastAPI bridge + rclpy executor
  telemetry: latest ROS samples + one-frame camera slots
  control: Hardware dynamuhsim_control.CommandOwner (optional, disarmed by default)
                   |
       ROS 2 Jazzy / existing Nav2 / SLAM / TF
                   |
   sole /dynamuhsim/cmd_vel publisher → micro-ROS Agent → USB Serial → ESP32
```

The Website owns UI/data schemas, authenticated browser sessions, backend provider,
bridge HTTP transport, telemetry/camera conversion and Nav2 action adapter. The
Hardware repository owns the **single** command arbitration policy and ROS output
node in `ros2/dynamuhsim_navigation/dynamuhsim_control/`. The existing
`cmd_vel_bridge_node.py` entry point delegates to that node. There is no second
implementation of navigation or firmware control in Website.

Website containers import no ROS modules, mount no USB devices and join no DDS
network. The Jetson bridge is a separate process. It can be deployed with only
`jetson_bridge/`, `backend/app/schemas/robot.py` and `backend/requirements.txt`
from Website, preserving those relative paths; frontend assets/builds are not
needed on Jetson. The calibrated Hardware ROS package must additionally be
installed/sourced **only for optional motor control**.

## Verified topic contracts

Runtime graph discovery checks actual publisher types/QoS before subscribing;
absence of a configured driver is normal, not an invitation to invent data.

| Interface | Type | Verified source / semantics |
|---|---|---|
| `/dynamuhsim/diagnostics` | `diagnostic_msgs/msg/DiagnosticArray` | micro-ROS, best effort, ~1 Hz, name `dynamuhsim_base`, hardware ID `esp32-s3` |
| `/dynamuhsim/imu/data_raw` | `sensor_msgs/msg/Imu` | best effort, up to 20 Hz, acceleration m/s²; gyro already rad/s |
| `/dynamuhsim/joint_states` | `sensor_msgs/msg/JointState` | best effort; calibrated positions rad, velocities rad/s |
| `/scan` | `sensor_msgs/msg/LaserScan` | optional YDLIDAR launch; valid bounds and angles preserved |
| `/odom` | `nav_msgs/msg/Odometry` | wheel/EKF or LiDAR ICP, chosen by existing launch |
| `/map` | `nav_msgs/msg/OccupancyGrid` | optional Nav2/SLAM; offered transient-local durability supported |
| `/tf`, `/tf_static` | `tf2_msgs/msg/TFMessage` | tf2 map → base_link; graph types verified first |
| `/amcl_pose` | `geometry_msgs/msg/PoseWithCovarianceStamped` | Nav2 AMCL; runtime availability required |
| `/plan` | `nav_msgs/msg/Path` | actual path topic in Hardware Nav2 RViz config; map frame only |
| `/navigate_to_pose` | `nav2_msgs/action/NavigateToPose` | configured navigator; runtime `server_is_ready()` required |
| `/navigate_to_pose/_action/status` | `action_msgs/msg/GoalStatusArray` | observed goal ID/state/cancel evidence |
| `/navigate_to_pose/_action/feedback` | `nav2_msgs/action/NavigateToPose_FeedbackMessage` | distance/time feedback, optional at runtime |
| `/camera/camera/color/image_raw` | `sensor_msgs/msg/Image` | RealSense launch namespace/name + RViz, RGB8/BGR8 |
| `/camera/camera/depth/image_rect_raw` | `sensor_msgs/msg/Image` | RealSense Z16/16UC1 millimetres; unaligned depth preview |
| `/cmd_vel` | `geometry_msgs/msg/Twist` | Nav2 unstamped output; `enable_stamped_cmd_vel=false` in existing YAML |
| `/dynamuhsim/cmd_vel` | `geometry_msgs/msg/Twist` | ESP32 subscriber: best effort, volatile, keep-last depth 1 |

These names/types are verified in source. Their existence, offered QoS and rates
on the physical Jetson remain runtime acceptance items. Bridge subscriptions use
bounded keep-last queues and best effort compatible with micro-ROS. Map/status
subscriptions adapt to offered durability. No reliable subscription is forced on
a best-effort publisher.

## Telemetry and units

- FL/FR/RL/RR match front_left/front_right/rear_left/rear_right_wheel_joint.
  RPM = measured rad/s × 60/(2π). Rim speed = rad/s × **0.031 m**, from inspected
  output-wheel calibration. PWM is not RPM and is never converted into measured
  velocity. Joint position/velocity remain separately available.
- Raw IMU sets `orientation_covariance[0]=-1`; orientation is **null/N/A**. The
  bridge does not integrate gyro or synthesize roll/pitch/yaw. No duplicate
  degrees-to-radians conversion is applied to the ROS gyro.
- Odometry twist uses m/s and rad/s. Map/odom yaw converts to degrees once for
  the existing UI. Odometry pose stays in `odomPose`; only composed fresh
  map → base_link TF becomes the UI map pose. Frames are never relabeled.
- Invalid/out-of-range LaserScan returns are null gaps, preserving index/angle.
  Occupancy values -1..100, origin rotation/translation and resolution are kept.
  Real planned route is separate from robot pose and feedback; no historical
  trajectory is synthesized. Large maps >262144 cells report unavailable.
- Battery, voltage, temperature and AI inference have no verified adapter and
  remain N/A in Live. Demo data is never promoted into Live.
- Per-sensor health includes availability, validity, last update, age and reason.
  Fresh samples, stale samples, missing sensors and control faults are distinct.
  IMU/encoder expire after 0.5 s; scan/odom/camera after 1 s; TF/localization/path/
  feedback after 2 s; diagnostics/navigation status after 3 s; static map after
  300 s. ROS executor/graph heartbeat expires after 3 s.
- Source stamp age and monotonic receipt age accumulate through backend caching;
  a new HTTP envelope cannot make old sensor data fresh. UTC clocks must be
  synchronized. Zero/unsynchronized sensor stamps are rejected; diagnostics may
  use explicitly receipt-based time when firmware reports a zero stamp.

RGB and Depth capabilities are independent. A worker retains only one pending
frame per channel and encodes JPEG off the ROS callback, up to 5 Hz, max 480×360.
Depth preview is pseudocolor over a fixed 0..5 m scale; zero depth pixels remain
invalid/black. No distance/object inference is derived from this preview. JPEGs
are proxied through authenticated Jetson API → same-origin Website `/api/camera/*`;
the browser never sees ROS addresses or the bridge token. Missing OpenCV/numpy
only disables camera preview. WS telemetry is capped at 2 Hz, backend polling at
4 Hz, response size at 3 MB, charts at 7200 samples and path at 2000 poses.
There are no append-only frame or command queues.

## Default safe startup — operator runs later

From `PBL6/DynamuhSim-Website` on Jetson, in a terminal with the actual ROS 2
installation and robot workspace sourced:

```bash
source /opt/ros/jazzy/setup.bash
source /path/to/robot_ws/install/setup.bash
python3 -m venv --system-site-packages venv
venv/bin/python -m pip install -r jetson_bridge/requirements.txt
```

This root `venv/` is shared with the backend; do not create separate environments
inside `backend/` or `jetson_bridge/`. Activate it with `source venv/bin/activate`.
Use system Python matching the apt ROS Python ABI. Camera preview additionally
needs native `python3-opencv` and `python3-numpy` on Jetson; check them before
installation. No such installation is required for the website containers.

Generate separate random secrets for bridge and operator with
`python3 -c 'import secrets; print(secrets.token_urlsafe(48))'`. Set secrets only
in private shell/systemd environment files, never Git, Vite variables or URLs.
The operator key is a separate credential entered into the password field of
Manual Control; the **bridge** token must never be entered in the browser.

```bash
export ROS_DOMAIN_ID=0                  # replace with verified robot domain
export PBL6_BRIDGE_HOST=127.0.0.1        # or specific trusted Jetson LAN IP
export PBL6_BRIDGE_PORT=8765
# Set PBL6_BRIDGE_TOKEN privately, at least 32 random characters.
export PBL6_ENABLE_LIVE_CONTROL=false
export PBL6_SAFETY_ACCEPTED=false
export PBL6_ENABLE_NAVIGATION=false
venv/bin/python -m jetson_bridge.service
```

This starts a ROS telemetry client only; it does not start sensors, Agent, Nav2,
firmware or a command publisher. `ros2 launch jetson_bridge/readonly.launch.py`
is an alternative from this working directory and forces output/navigation off.
Stop with Ctrl+C; native lifecycle closes camera workers, executor and nodes.

For another PC to connect, bind to the Jetson's **specific private LAN IP** and
firewall TCP/8765 to the Website backend host only. The service rejects wildcard
binding; do not forward it publicly. Use TLS reverse proxy or an authenticated
private tunnel. Bearer authentication over plain HTTP does not encrypt traffic.
DDS must stay on a trusted robot network; graph checks are not DDS authentication.
All bridge endpoints including health/readiness require its server-side bearer
credential. STOP bypasses request rate limiting and invalidates both sources.

Website root `.env` (use real local values; placeholders are not working secrets):

```dotenv
ROBOT_PROVIDER=jetson_ros
PBL6_DATA_MODE=live
PBL6_JETSON_BRIDGE_URL=http://ACTUAL_JETSON_LAN_IP:8765
PBL6_JETSON_BRIDGE_TOKEN=SET_PRIVATELY
PBL6_BRIDGE_TIMEOUT=0.8
PBL6_BRIDGE_POLL_INTERVAL=0.25
PBL6_ENABLE_LIVE_CONTROL=false
PBL6_ENABLE_NAVIGATION=false
PBL6_OPERATOR_KEY=SET_SEPARATELY_AND_PRIVATELY
PBL6_SECURE_COOKIES=true
VITE_DATA_MODE=demo
```

Then, on the Website host, only when ready to update the local website:

```bash
docker compose config -q
docker compose up -d --build
./run.sh --check
```

No deployment was run automatically during this task. Existing run.sh/menu,
ports, volumes and healthcheck remain. Compose adds only backend environment
variables, no ROS/DDS/USB access. In a container, 127.0.0.1 means that container,
so configure the actual Jetson LAN address. Browser starts in Demo and must be
explicitly switched to Live. Reconnect never switches mode or grants ownership.
`ROBOT_PROVIDER=demo` remains the default. Legacy Wi-Fi/HTTP stays separate and
is not contacted by this provider.

## Safe connection verification (read only)

On Jetson after sourcing the actual environment:

```bash
printf 'ROS_DISTRO=%s ROS_DOMAIN_ID=%s\n' "$ROS_DISTRO" "${ROS_DOMAIN_ID:-0}"
ros2 node list
ros2 topic list -t
ros2 topic info /dynamuhsim/cmd_vel --verbose
ros2 topic info /dynamuhsim/imu/data_raw --verbose
ros2 topic info /dynamuhsim/joint_states --verbose
ros2 topic echo /dynamuhsim/diagnostics --once --qos-reliability best_effort
ros2 action list -t
```

No command above publishes motion. Check runtime types before proceeding; a
missing topic is unavailable, not zero. Interrupt echo if the device is absent.
Check authenticated bridge health without putting secrets in process arguments:

```bash
venv/bin/python - <<'PY'
import json, os, urllib.request
base='http://'+os.environ.get('PBL6_BRIDGE_HOST','127.0.0.1')+':'+os.environ.get('PBL6_BRIDGE_PORT','8765')
for path in ('/health','/ready'):
    req=urllib.request.Request(base+path, headers={'Authorization':'Bearer '+os.environ['PBL6_BRIDGE_TOKEN']})
    with urllib.request.urlopen(req,timeout=3) as response:
        print(path,json.load(response))
PY
```

On Website host:

```bash
curl -fsS http://localhost:8000/api/health
curl -fsS http://localhost:8000/api/robot/diagnostics
curl -fsS http://localhost:8000/api/navigation/status
```

`bridge.connected` means authenticated HTTP response, `rosConnected` requires a
fresh native graph heartbeat, and `hardwareConnected` requires fresh ESP32
`agent_connected=true` diagnostics. API health alone is not hardware readiness.
Backend retries use exponential backoff 0.5–8 s; its snapshot cache expires at
2 s. Browser WS reconnect backs off to 8 s and transport expires at 5 s.

## Operator authentication and control flow

Default gates are off at backend and Jetson. CORS alone is not authorization.
`POST /api/control/session` verifies `PBL6_OPERATOR_KEY`, sets a five-minute
HttpOnly SameSite=Strict cookie, and returns a CSRF token kept only in browser
memory. Control writes require both, reject unknown origins, and login attempts
are bounded. Cookies default to Secure: deploy the website behind HTTPS. Only
for loopback development may an operator explicitly set
`PBL6_SECURE_COOKIES=false`; do not use that on a public/plaintext deployment.
The site should also sit behind its normal user authentication/network boundary.

The backend holds the Jetson credential and downstream control lease; neither is
returned to the browser. Backend sends only authenticated bounded RPCs. Finite
vx/vy/wz limits are **0.10/0.10 m/s, 0.30 rad/s**, and browser-generated commands
must be at most 200 ms old. Sequence numbers strictly increase. Backend expires
its ownership independently. Jetson uses the same 200 ms dead-man and checks the
forwarded absolute deadline, so network delay cannot extend it. Synchronize PC
and Jetson clocks before motion testing.

Hardware Arbiter states are OFFLINE / STOPPED / MANUAL / AUTONOMOUS / FAULT.
Only one source holds a random lease. STOP and mode switch erase command/lease;
reconnect and publisher conflict never revive them. Manual rejects Nav2 input.
Autonomous rejects manual commands, requires heartbeats **and a freshly accepted
owned NavigateToPose goal**, and clamps Nav2 Twist to conservative output limits.
No autonomous lease is granted simply by launching Nav2.

Browser key/pointer release, pointer cancel, blur, hidden tab, page hide and route
exit release remote ownership. No held key survives a mode/owner change. The
browser has at most one control request in flight. A control failure requires a
fresh user acquisition. Backend and Jetson timeouts remain effective even if the
browser cannot deliver STOP. The ESP32's existing local **300 ms** watchdog and
WAITING_ZERO_CMD reconnect latch are unchanged. The optional armed owner sends
zero while awaiting that latch; read-only mode creates no command publisher.

`POST /api/control/stop` is always permitted and returns STOP **requested**, never
an HTTP-derived physical acknowledgement. Later diagnostics can report
`outputZeroObserved` only from applied PWM data whose synchronized source timestamp and receipt are both newer than the request.
`physicalStopConfirmed` remains false: zero PWM is not proof of mechanical stop.
Use the physical emergency stop as needed. STOP also cancels any owned Nav2 goal;
a late goal acceptance after STOP is canceled without authorizing Auto output.

## Single final publisher and supervised activation

Existing Hardware `navigation.launch.py` now has:

- `enable_motor_output:=false` by default.
- `external_command_owner:=false` by default; it launches the disabled arbiter.
- With native Website bridge owning output, use
  **`external_command_owner:=true`** so this launch does not start another owner.

The old script no longer forwards Nav2 directly; it invokes the same reusable
CommandOwner class. Enabled owner checks actual Twist subscribers and refuses a
competing publisher on every output. A graph conflict revokes ownership and stops
publishing nonzero commands; the firmware watchdog remains the final fallback.
ROS graph discovery is not an atomic distributed lock, so do not concurrently
start teleop/other owners. Verify exactly one intended publisher before arming.

Later physical testing requires an operator, secured wheels and accessible power
cut/physical STOP. These steps are **not** performed by automated tests:

1. Verify current firmware, calibration, wheel ordering, USB port and Agent domain.
2. Install the locally modified Hardware ROS package on Jetson, after review:
   `colcon build --packages-select dynamuhsim_navigation`, then source install.
3. Use existing bringup/Nav2 as appropriate with `external_command_owner:=true`.
   Do not start a second command publisher. Do not send a navigation goal yet.
4. Verify fresh calibrated diagnostics, synchronized time, IMU and encoder data.
   The native owner requires motor_enabled, verified_open_loop calibration,
   encoder ready and time_sync=synced. The bridge additionally requires fresh
   IMU/encoders; optional navigation requires fresh map, TF, AMCL covariance and
   verified action server. AMCL covariance gates (x/y ≤0.25 m², yaw ≤0.10 rad²)
   are conservative software readiness checks, not a physical localization proof.
5. Only after supervised safety acceptance set **both** Jetson
   `PBL6_ENABLE_LIVE_CONTROL=true` and `PBL6_SAFETY_ACCEPTED=true`; separately set
   backend `PBL6_ENABLE_LIVE_CONTROL=true`. Restart those services deliberately.
   This is a documented future activation step, not the default or a test action.
6. Authenticate in Manual Control using the separate operator key, acquire a
   fresh manual lease and test minimal bounded movement. Measure release,
   lost-tab/network and watchdog stop latency; confirm PWM-zero evidence and
   actual wheel stoppage independently. Never change firmware limits to pass.
7. Navigation stays off until separately accepted. Then explicitly set
   `PBL6_ENABLE_NAVIGATION=true` on backend and bridge, authenticate, acquire Auto
   ownership on Mapping page, verify readiness, then submit a bounded goal.
   Check feedback/result and cancellation with the operator at STOP. No automatic
   goal submission or motion resumption exists.

Current firmware is **not assumed disarmed**: local `MOTOR_OUTPUT_ENABLED=true`,
confirmed calibration, max PWM 255, max limits 0.88/0.88/4.4, encoder calibration
900.8 counts/rev and radius 0.031 m were inspected. No GPIO, polarity, dimensions,
calibration, PWM limits, encoder configuration, MotorDriver or firmware code was
changed. USB `esp32s3_microros` and legacy Wi-Fi/HTTP `esp32-s3-devkitc-1` are
mutually exclusive images; never run/merge competing motor command channels.

## Tests, page mapping and known limits

```bash
# From Website; no ROS nodes or motor outputs are started by these tests.
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONPATH=backend:.:../DynamuhSim-Hardware/ros2/dynamuhsim_navigation \
  venv/bin/python -m pytest backend/tests ../DynamuhSim-Hardware/ros2/dynamuhsim_navigation/tests -q
npm --prefix frontend test
npm --prefix frontend run build
docker compose config -q
bash -n run.sh
# From Hardware: fake motor/clock C++ host regression tests only.
python3 microros/tests/run_tests.py --baseline 85e9bcb095fe0517677d5c01cf742f862127e717
```

The older host runner default references a historical commit absent in this local
checkout. Its new optional `--baseline` selects the inspected local revision;
original source/firmware isolation checks remain. Encoder host test also verifies
quadrature, invalid edge rejection, calibration and rad/rad/s conversion.
No ESP32 build artifacts/dependencies were present; firmware was not rebuilt or
flashed because it is unchanged. Python native ROS wrappers were tested with
mock modules, not DDS/hardware processes.

Existing browser suite covers all six routes, Light/Dark/mobile, Demo controls,
Live freshness, partial telemetry, authenticated bounded manual requests and
release. Use a Demo backend on port 8000 and an isolated frontend dev server:
`PBL6_TEST_URL=http://127.0.0.1:5177 PBL6_BROWSER_PATH=/opt/google/chrome/chrome npm --prefix frontend run test:e2e`.

Dashboard shows measured connectivity/velocity and health; Sensors shows null
chart gaps, measured wheel values and discovery/freshness. Mapping renders real
occupancy/TF and actual path/feedback separately. AI reports unavailable without a
verified detector. Manual shows readiness/authentication; Settings shows safe
connection/STOP diagnostics and never exposes secrets or firmware writes. Sidebar,
logos/assets, layouts and themes are preserved.

Pending physical acceptance: actual ROS graph/QoS and camera encoding, USB/Agent
reconnect, driver rates, calibrated odom/map/AMCL convergence, real control/STOP
timing, network/firewall/TLS, and supervised Nav2 cancellation. No battery or AI
service is implemented; map save/load remains demo-only; historical trajectory is
not synthesized. Measured camera FPS is N/A unless a future adapter reports it;
preview encoding ceiling is not claimed as the sensor's measured frame rate.

Native ROS/TF/Nav2 and OpenCV/numpy modules are not installed in the local Website
test environment. Native imports/builds must therefore be checked on Jetson after
installation; ROS node tests here deliberately use fakes. Unstamped Nav2 Twist has
no source sequence/timestamp: freshness is bounded from receipt, not claimed as
a measured upstream network age. Manual commands additionally carry absolute
deadlines and increasing sequence numbers.

## Local verification results

- Website/backend/bridge: 30 tests passed.
- Hardware ROS arbitration and fake-node tests: 13 passed.
- Frontend unit/provider tests: 9 passed.
- Browser suite: 9 passed, including six routes, theme/mobile, partial Live data,
  authenticated bounded commands and reconnect without ownership resumption.
- TypeScript/Vite production build, Docker backend/frontend image builds, Compose
  validation, run.sh syntax and firmware-source preservation checks passed.
- Existing C++ host control and encoder tests passed. The historical-baseline
  runner required the documented local --baseline because 2c08c1d is absent.
- No physical hardware verification, ROS colcon build, camera encoder runtime,
  ESP32 compilation/upload, SSH or deployment was performed.
- The existing Starlette TestClient reports an httpx deprecation warning; no test
  dependency was replaced for this integration.

## Changed files

### Website

Modified:

- `.env.example`
- `.gitignore`
- `README.md`
- `run.sh`
- `backend/app/api/routes.py`
- `backend/app/core/config.py`
- `backend/app/main.py`
- `backend/app/schemas/robot.py`
- `backend/app/services/robot.py`
- `backend/app/services/ros_bridge.py`
- `backend/app/websocket/telemetry.py`
- `backend/tests/test_api.py`
- `compose.yaml`
- `frontend/src/components/mapping/LidarView.tsx`
- `frontend/src/components/mapping/MapViewer.tsx`
- `frontend/src/components/robot/RobotSummary.tsx`
- `frontend/src/contexts/RobotContext.tsx`
- `frontend/src/hooks/useManualControl.ts`
- `frontend/src/layouts/AppLayout.tsx`
- `frontend/src/pages/AIMonitoring.tsx`
- `frontend/src/pages/Dashboard.tsx`
- `frontend/src/pages/ManualControl.tsx`
- `frontend/src/pages/MappingNavigation.tsx`
- `frontend/src/pages/SensorsTelemetry.tsx`
- `frontend/src/pages/Settings.tsx`
- `frontend/src/services/providers.test.ts`
- `frontend/src/services/providers.ts`
- `frontend/src/types/robot.ts`
- `frontend/tests/console.spec.mjs`

Created:

- `backend/app/api/control.py`
- `backend/app/services/control.py`
- `backend/app/services/providers.py`
- `backend/tests/test_control_api.py`
- `backend/tests/test_hardware_integration.py`
- `docs/hardware-integration.md`
- `frontend/src/components/mapping/LiveMap.tsx`
- `frontend/src/components/robot/HardwareDiagnostics.tsx`
- `frontend/src/services/control.ts`
- `frontend/tests/hardware.spec.mjs`
- `jetson_bridge/.env.example`
- `jetson_bridge/README.md`
- `jetson_bridge/__init__.py`
- `jetson_bridge/camera.py`
- `jetson_bridge/navigation.py`
- `jetson_bridge/readonly.launch.py`
- `jetson_bridge/requirements.txt`
- `jetson_bridge/ros_node.py`
- `jetson_bridge/runtime.py`
- `jetson_bridge/service.py`
- `jetson_bridge/telemetry.py`

### Hardware

Modified:

- `microros/tests/run_tests.py`
- `ros2/dynamuhsim_navigation/CMakeLists.txt`
- `ros2/dynamuhsim_navigation/launch/navigation.launch.py`
- `ros2/dynamuhsim_navigation/package.xml`
- `ros2/dynamuhsim_navigation/scripts/cmd_vel_bridge_node.py`

Created:

- `README.md`
- `docs/website_ros_integration.md`
- `ros2/dynamuhsim_navigation/dynamuhsim_control/__init__.py`
- `ros2/dynamuhsim_navigation/dynamuhsim_control/arbiter.py`
- `ros2/dynamuhsim_navigation/dynamuhsim_control/ros_node.py`
- `ros2/dynamuhsim_navigation/tests/test_arbiter.py`
- `ros2/dynamuhsim_navigation/tests/test_ros_node_mock.py`

