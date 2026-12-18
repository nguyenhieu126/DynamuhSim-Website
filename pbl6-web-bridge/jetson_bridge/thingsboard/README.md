# Tích hợp ThingsBoard Cloud

## Kiến trúc và audit

Audit tại nhánh `fix/jetson-live-integration`, working tree ban đầu sạch.
Cấu trúc deployment chứa schema và requirements của backend, không cần chạy
FastAPI trên PC để ThingsBoard thu thập telemetry. Lifecycle ROS2 thực tế nằm
trong `service.create_app()` (lifespan), còn `runtime.py` là facade điều khiển.

```mermaid
flowchart TD
    ROS[ROS2 Jazzy / robot] --> NODE[RosTelemetryNode]
    NODE --> CACHE[TelemetryCache.snapshot]
    NODE --> CAMERA[CameraFrames]
    CACHE --> API[Native FastAPI /snapshot]
    CAMERA --> API
    API --> PC[JetsonRosProvider / PC FastAPI]
    PC --> WEB[Website / App]
    CACHE --> TB[ThingsBoard Adapter / worker]
    TB --> CLOUD[ThingsBoard Cloud / MQTT TLS]
    CLOUD --> LOCK[LIVE RPC bị khóa]
    WEB --> OP[OperatorControl / RBAC / lease]
    OP --> RT[ControlRuntime]
    RT --> OWNER[Hardware CommandOwner / Nav2]
    SIM[Ubuntu Simulator / DEMO] --> TBS[Adapter riêng]
    TBS <--> DEMO[ThingsBoard Device DEMO]
```

| Chức năng hiện có | File / lớp hoặc hàm | Interface | Tái sử dụng / cần bổ sung |
|---|---|---|---|
| Telemetry, timestamp và freshness | `telemetry.py`, `TelemetryCache.receive/store/snapshot/is_fresh` | Snapshot Pydantic, RLock, monotonic + ROS epoch | Tái sử dụng snapshot; mapper bỏ trường thiếu/stale |
| ROS graph, cảm biến | `ros_node.py`, `RosTelemetryNode.discover/transform` | QoS KEEP_LAST depth 1, QoS theo publisher, TF | Tái sử dụng; không thêm node/subscriber |
| IMU | `telemetry.py`, `euler/receive` | `/dynamuhsim/imu/data_raw`, Imu | Góc độ nếu orientation covariance hợp lệ |
| Encoder | `TelemetryCache.receive` | `/dynamuhsim/joint_states`, JointState | FL/FR/RL/RR theo tên joint, RPM có dấu |
| Odom | `RosTelemetryNode.discover` | `/odometry/filtered`, `/odom`, `/wheel/odom` ưu tiên theo thứ tự; Odometry | Velocity và odomPose |
| LiDAR | `TelemetryCache.receive` | `/scan`, LaserScan | nearest từ range hợp lệ |
| ESP32 | `TelemetryCache.receive` | `/dynamuhsim/diagnostics`, DiagnosticArray | agent_connected, encoder_available, imu_initialized |
| RGB/Depth | `camera.py`, `CameraFrames.submit/run/read` | Image, JPEG latest-only; TTL 1s | Trạng thái camera; không encode lại vào MQTT |
| Graph/Nav2 | `ros_node.py`, `NavigationAdapter` | TF map→base_link, /map, /amcl_pose, /pose, /plan, /navigate_to_pose action | Tái sử dụng readiness và cancel trong hệ thống hiện có |
| Điều khiển | `runtime.py`, `ControlRuntime.claim/command/stop/sync` | Lease, sequence, deadline, policy trong Hardware CommandOwner | LIVE ThingsBoard khóa; cần nghiệm thu phân xử nguồn |
| Native HTTP | `service.py`, `create_app` | GET /snapshot, /health, /ready, /camera/{channel}; POST /control/{claim,command,heartbeat,stop}, /navigation/{goal,initialpose,cancel} | Bearer ≥32 ký tự, rate limit 60/s, STOP ngoại lệ; worker dùng cache nội bộ |
| ROS lifecycle | `service.py`, lifespan | ROS executor telemetry 2 threads và control executor tách riêng nếu enabled | Gắn start/stop worker sau khi ROS đã chạy |
| Web/App | PC `backend/app/services/providers.py`, `JetsonRosProvider` | HTTP snapshot có gzip, bounded response, freshness và backoff | Giao diện hiện có |
| Quyền vận hành | PC `OperatorControl`, `ControlAuthority`, `api/control.py` | Session, RBAC, CSRF/origin, account grant, lease và dead-man | Không được bypass khi chuyển sang LIVE RPC |
| Launcher | `start.sh`, `readonly.launch.py` | .env bash source, ROS Jazzy, .venv, default --readonly | Giữ nguyên default; DEMO chạy riêng |
| CPU/RAM/temp | Chưa có trong snapshot hiện tại | Linux system metrics | Đọc /proc và thermal sysfs khi khả dụng |

Danh sách interface ROS bổ sung từ `telemetry.TOPICS`, các topic chính đã
nêu ở bảng trên:

| Topic | Message type | TTL |
|---|---|---:|
| /map | nav_msgs/msg/OccupancyGrid | 86400 s |
| /tf (+ /tf_static) | tf2_msgs/msg/TFMessage | 4 s cho map→base_link |
| /camera/camera/color/image_raw | sensor_msgs/msg/Image | 1 s |
| /camera/camera/depth/image_rect_raw | sensor_msgs/msg/Image | 1 s |
| /amcl_pose | geometry_msgs/msg/PoseWithCovarianceStamped | 86400 s |
| /pose | geometry_msgs/msg/PoseWithCovarianceStamped | 2 s |
| /plan | nav_msgs/msg/Path | 2 s |
| /navigate_to_pose/_action/feedback | nav2_msgs/action/NavigateToPose_FeedbackMessage | 2 s |
| /navigate_to_pose/_action/status | action_msgs/msg/GoalStatusArray | 3 s |

`RosTelemetryNode` có action client và lifecycle service probe
`/collision_monitor/get_state`, không phát motor. Khi kích hoạt control
hiện hữu, `CommandOwner` của Hardware (source sibling
`DynamuhSim-Hardware/ros2/dynamuhsim_navigation/dynamuhsim_control`) thực thi
policy Arbiter với source manual/autonomous, lease, sequence, connectivity,
deadline và STOP. Publisher cuối mặc định `/dynamuhsim/cmd_vel` (Twist);
Nav2 route đầu vào `/cmd_vel_mux` và các cổng freshness/collision đã có.
`NavigationAdapter` chỉ tạo publisher `/initialpose` kiểu
PoseWithCovarianceStamped khi navigation được enable. Không thêm publisher
mới cho ThingsBoard.

TTL hiện hữu: diagnostics 3s, IMU/encoder theo
`PBL6_CONTROL_SENSOR_TTL_SEC` (0.5–5s), LiDAR/odom/RGB/depth 1s, ROS graph
3s. Không tạo giá trị thay thế cho dữ liệu mất. `temperature` cũ không có
ý nghĩa mặc định là nhiệt độ CPU Jetson.

## Cài đặt và cấu hình

Chỉ dùng môi trường Python của deployment. Có thể dùng venv hiện tại trên
Ubuntu nếu đã có Pydantic 2 và paho-mqtt 2.x. Ví dụ cài dependency trong venv
riêng tại thư mục deployment:

```bash
cd pbl6-web-bridge
python3 -m venv .venv
.venv/bin/python -m pip install -r jetson_bridge/requirements.txt
```

Trên Jetson dùng hướng dẫn `--system-site-packages` ở README cha để tương
thích ROS. Bổ sung các dòng sau vào `jetson_bridge/.env` riêng tư (giữ các biến
cũ). Không nhập token vào command line hoặc widget.

```dotenv
PBL6_THINGSBOARD_ENABLED=true
PBL6_THINGSBOARD_MODE=demo
PBL6_THINGSBOARD_HOST=mqtt.thingsboard.cloud
PBL6_THINGSBOARD_PORT=8883
PBL6_THINGSBOARD_ACCESS_TOKEN=
PBL6_THINGSBOARD_TLS=true
PBL6_THINGSBOARD_QOS=1
PBL6_THINGSBOARD_PUBLISH_INTERVAL=1.0
PBL6_THINGSBOARD_SYSTEM_INTERVAL=5.0
PBL6_THINGSBOARD_STATUS_INTERVAL=10.0
PBL6_THINGSBOARD_RPC_ENABLED=true
PBL6_THINGSBOARD_LIVE_CONTROL_ENABLED=false
```

Điền token của Device DEMO riêng, chmod 600 file .env. Git ignore đã bao phủ
.env. Cấu hình mặc định trong .env.example tắt adapter và RPC. Mỗi credential
chỉ vận hành một process tại một thời điểm.

## Chạy mô phỏng trên Ubuntu

Từ deployment root `pbl6-web-bridge` (không cần source ROS):

```bash
set -a
source jetson_bridge/.env
set +a
.venv/bin/python -m jetson_bridge.thingsboard.simulator
```

Có thể dùng `../.venv/bin/python` nếu đang dùng venv repository root chứa đủ
dependency. Ctrl+C dừng worker. Simulator dùng dữ liệu tổng hợp và state
động học minh họa, không cần camera, micro-ROS, Jetson, PC Backend hay Nav2 thật.
Trạng thái kết nối cảm biến trong DEMO là trạng thái mô phỏng.

## MQTT và dashboard

MQTT/TLS tới host configured, mặc định 8883, access token làm username, QoS 1.
Topic telemetry `v1/devices/me/telemetry`, subscribe
`v1/devices/me/rpc/request/+`, trả lời `v1/devices/me/rpc/response/{request_id}`.
Giữ TLS certificate verification và clean session; không dùng persistent RPC.
Transport dùng client Paho MQTT 2.x, tạo instance mới mỗi lần reconnect để bỏ
hàng đợi phiên trước. Xem [Paho Client API](https://eclipse.dev/paho/files/paho.mqtt.python/html/client.html).
Telemetry dùng envelope `{"ts": epoch_ms, "values": {...}}` theo
[ThingsBoard MQTT Telemetry API](https://thingsboard.io/docs/reference/mqtt-api/telemetry/).
Timestamp là thời điểm gom snapshot và đưa vào hàng đợi publish của bridge,
không phải timestamp ROS riêng của từng cảm biến. Cần đồng bộ NTP.
Nếu mất kết nối, Cloud giữ giá trị và cờ kết nối cuối cùng; kiểm tra Device
activity + timestamp để phát hiện mất MQTT.
Chọn Device DEMO tại Entities → Devices → Latest telemetry để xem keys,
timestamp và data_source=demo. Trên Dashboard dùng cùng device alias cho
Latest Values và Timeseries chart. Khi trường số stale/missing được bỏ khỏi
payload, ThingsBoard có thể vẫn giữ giá trị Latest Telemetry trước đó; hiển thị
timestamp và các key kết nối ở cạnh biểu đồ để tránh hiểu sai độ mới.

RPC contract trong phần tiếp theo là đề xuất vì chưa có Dashboard JSON. Dùng
RPC two-way để xem acknowledgment; các slider nên gửi khi thả tay. Đối chiếu
widget settings với phiên bản dashboard của tài khoản, tham khảo
[RPC MQTT](https://thingsboard.io/docs/reference/mqtt-api/rpc/) và
[RPC widget](https://thingsboard.io/docs/user-guide/contribution/widgets-development/rpc-control/).

## Camera và LiDAR

RGB/depth hiện có JPEG xác thực qua native `/camera/{channel}`; PC backend
relay GET `/api/camera/{channel}` và WS `/ws/camera/{channel}` với user
session, kiểm Origin và freshness. Không gửi ảnh Base64 MQTT. Cloud Dashboard
HTTPS không thể mặc định dùng ảnh LAN HTTP (mixed content, routing, CORS, CSP,
cookie/Bearer). Không chèn bridge token vào URL/widget. Camera Cloud hiển thị
placeholder + camera_connected/depth_connected. Video Cloud **BLOCKED** cho
đến khi có đường HTTPS xác thực, chính sách CORS/CSP phù hợp và truy cập mạng
được phê duyệt. Không mở cổng router. LiDAR gửi nearest; chưa có yêu cầu radar
2D/dashboard schema nên chưa gửi scan rút gọn.

## Triển khai LIVE telemetry trên Jetson

Khi có Jetson, copy cấu trúc ở README cha, cài requirements, source ROS2 Jazzy
và workspace hardware đã kiểm chứng. Đặt `PBL6_THINGSBOARD_ENABLED=true`,
`PBL6_THINGSBOARD_MODE=live`, Device token LIVE riêng,
`PBL6_THINGSBOARD_RPC_ENABLED=false`, `PBL6_THINGSBOARD_LIVE_CONTROL_ENABLED=false`.
Sau đó chạy:

```bash
cd ~/pbl6-web-bridge
bash jetson_bridge/start.sh --readonly
```

Lệnh thường của bridge `bash jetson_bridge/start.sh` vẫn dùng read-only mặc
định. Extra adapter chỉ khởi động trong native lifecycle khi được enable.
Quan sát Latest Telemetry, so sánh /snapshot và ROS topic thật, kiểm tra stale
khi ngắt publisher, CPU/thermal thực tế và việc PC Backend tiếp tục nhận data.
Kiểm tra TLS CA, DNS, clock/NTP, port 8883 outbound, token Device, các flag
enable/mode/rpc, và không chạy hai process dùng cùng token. Log lỗi theo loại
exception/status, không cần chia sẻ secret.

## Nghiệm thu trước khi mở LIVE RPC

Hiện không có đường RPC ThingsBoard tới motor. Cờ LIVE_CONTROL_ENABLED không
đủ để kích hoạt. Cần có Jetson, kiểm chứng package `dynamuhsim_control` bên
ngoài repository, quyền ThingsBoard operator theo robot, đảm bảo một arbiter
giữa Web/App/ThingsBoard/Nav2, lease và deadline end-to-end, revoke khi mất
kết nối, watchdog MCU, mapping motor, tốc độ/deadband thực theo cấu hình
Hardware, xung đột publisher, cancel Nav2 và physical Emergency Stop. Thử
trước với motor vô hiệu hoặc bánh nâng an toàn. Sau nghiệm thu mới triển khai
adapter điều khiển dùng shared interface `ControlRuntime.claim/command/stop`
và cấp quyền cùng hệ thống hiện tại. Không tự thêm publisher /cmd_vel.
STOP từ RPC DEMO chỉ dừng mô phỏng. STOP phần mềm hiện hữu báo requested,
outputZeroObserved nếu có diagnostics mới; xác nhận dừng vật lý vẫn cần
hardware. Chưa kiểm thử robot thật.

## Telemetry mapping và tần suất

[Bảng mapping đầy đủ 25 key + actual_speed](mapping.md).
IMU, RPM, odom/velocity, nearest obstacle tại 1 Hz, system metrics 0.2 Hz.
Hardware và control state gửi khi phát hiện thay đổi (kiểm tra mỗi chu kỳ
sensor) hoặc heartbeat 10s. `actual_speed` lấy hypot(vx, vy) từ odometry;
target chỉ là setpoint DEMO. Mỗi bản tin gộp các nhóm đến hạn cùng lúc.
Các interval cấu hình từ .env, có thể tăng để giảm tiêu thụ quota.

Ước tính nếu chạy 24h, đủ mọi dữ liệu, mặc định, trạng thái ổn định:

| Nhóm | Số keys mỗi lần | Chu kỳ | Data points/ngày |
|---|---:|---:|---:|
| Motion + obstacle + actual_speed | 14 | 1 s | 1.209.600 |
| CPU/RAM/nhiệt độ | 3 | 5 s | 51.840 |
| Hardware/source | 9 | 10 s | 77.760 |
| Control state DEMO | 6 | 10 s | 51.840 |
| Tổng DEMO | | | 1.391.040 |

LIVE tối đa 1.356.480 points/ngày với 2 key control (control_enabled,
command_status), nếu đủ dữ liệu. State thay đổi, reconnect, RPC và retransmission
làm tăng lưu lượng. Bỏ trường thiếu giảm points. Số message telemetry lý tưởng
khi các chu kỳ trùng nhau là 86.400/ngày; tối đa 112.320/ngày cho các lịch độc lập
chưa tính reconnect. Theo dõi usage trong tài khoản Cloud thực tế và kiểm tra
quota theo gói đang sử dụng.

## RPC contract và thiết lập widget

Method và params dưới đây áp dụng cho Device DEMO khi
`PBL6_THINGSBOARD_RPC_ENABLED=true`. Response JSON có `accepted` boolean,
state hiện tại và `error` nếu bị từ chối. RPC LIVE chỉ có thể đọc trạng thái
khóa qua getControlState nếu đã bật subscription; mọi mutation bị từ chối.
Không dùng persistent RPC.

| Widget | Method | Params |
|---|---|---|
| Target Speed slider | setTargetSpeed | `{"speed":0.3}` (0–1 m/s, step UI 0.05) |
| Angular Speed slider | setAngularSpeed | `{"speed":0.6}` (0–1.2 rad/s) |
| Forward | moveRobot | direction=forward |
| Backward | moveRobot | direction=backward |
| Strafe Left | moveRobot | direction=strafe_left |
| Strafe Right | moveRobot | direction=strafe_right |
| Rotate Left | moveRobot | direction=rotate_left |
| Rotate Right | moveRobot | direction=rotate_right |
| STOP | stopRobot | `{}` |
| Auto / Nav2 | setControlMode | `{"mode":"auto"}` |
| Manual | setControlMode | `{"mode":"manual"}` |
| Get Control State | getControlState | `{}` |

Mỗi RPC moveRobot còn bắt buộc `issuedAtMs` và `expiresAtMs` theo UTC epoch
milliseconds lấy tại thời điểm thao tác. Ví dụ params tạo trong custom widget
khi giữ nút Forward:

```js
const issuedAtMs = Date.now();
const params = {
  direction: "forward",
  issuedAtMs,
  expiresAtMs: issuedAtMs + 1000
};
```

Gửi params qua control API của widget (two-way RPC method moveRobot). Nếu
widget hiện có chỉ hỗ trợ static params, cần tùy chỉnh widget để sinh thời
điểm mỗi lần gửi. Máy trình duyệt và Ubuntu phải đồng bộ giờ. Lease chuyển động
DEMO tối đa 1 giây; gửi request mới với deadline mới khoảng mỗi 250ms khi thực
sự giữ nút, và gửi STOP ngay khi thả nút, mất focus hoặc rời trang. Không phát
lặp sau khi nhả. Deadline hết hạn, duplicate/reordered từ trước STOP, đổi mode
hoặc kết nối lại bị từ chối; reconnect không tự resume. Auto chỉ chuyển state,
không chạy Nav2 hoặc di chuyển tự động. Slider không khởi động chuyển động
và không resume sau STOP.

Hiển thị `target_linear_speed`, `target_angular_speed`, `actual_speed`,
`control_mode`, `control_enabled`, `command_status`, `active_control_source`.
Target slider bind giá trị chấp nhận từ response hoặc latest telemetry.
Dùng trục X/Y cho odom coordinates; yaw theo độ và angular velocity rad/s.

Kiểm thử Dashboard sau khi kết nối Device DEMO:

1. Trong Latest Telemetry kiểm tra data_source, 25 key, timestamp tăng theo chu kỳ.
2. Kéo slider từ 0.30 đến 0.50. Kiểm tra target thay đổi còn actual_speed và RPM
   vẫn 0 nếu đang đứng yên.
3. Giữ từng nút di chuyển. Forward/Backward đổi vx, Strafe Left/Right đổi vy,
   Rotate Left/Right đổi wz và yaw. Quan sát RPM có dấu và pose thay đổi theo
   heading. Giới hạn demo không đại diện robot thật.
4. Thả nút, STOP hoặc ngừng gửi heartbeat. Vận tốc/RPM về 0 trong thời hạn
   lease; pose/yaw dừng biến đổi.
5. Chuyển Auto; lệnh moveRobot phải bị từ chối. Chuyển Manual và gửi yêu cầu mới.
6. Ngắt mạng trong lúc di chuyển, kết nối lại; không tự chạy. Gửi lệnh với
   deadline cũ và quan sát rejection. SSL lỗi hoặc sai credential không làm
   gián đoạn native bridge; log chỉ chứa trạng thái/loại lỗi.

## Kết quả kiểm chứng tại Ubuntu (18/12/2026)

| Hạng mục | Kết quả |
|---|---|
| ThingsBoard mapper, RPC, simulator, MQTT mock, lifecycle | TESTED – 62 passed, bao gồm luồng RPC → simulator → telemetry → reconnect, TLS context, auth/TLS/publish lỗi, stale/duplicate/reordered command, clock rollback, STOP và shutdown |
| Regression telemetry, camera freshness/encoder, backend provider, watchdog và authority | TESTED – 23 passed (27 deselected) |
| Regression Nav2 cancel race, control lease/deadline/superseded, STOP evidence | TESTED – 7 passed (17 deselected) khi thêm Hardware Python package vào PYTHONPATH; lần chạy đầu 7 failed vì thiếu package trên import path. Chạy chung hai nhóm regression lần cuối: 30 passed, 20 deselected |
| Website Vitest | TESTED – 26 passed |
| Mobile node:test | TESTED – 3 nhóm passed |
| Syntax Python / bash, Git diff whitespace | TESTED – pass |
| Suite Backend API/WS đầy đủ | BLOCKED – TestClient bị treo tại anyio blocking portal, đã timeout ở test health; cùng test treo trên bản HEAD trích xuất riêng. Thử lại bằng HTTPX ASGITransport cũng timeout. Các test PostgreSQL yêu cầu test database riêng cũng đã skip. Cảnh báo Starlette deprecation httpx hiện hữu. |
| Simulator thuần Python | TESTED – 26 key gồm 25 key cũ và actual_speed, data_source demo, không import rclpy |
| Kết nối Paho thật + Dashboard ThingsBoard | BLOCKED – venv chưa có paho-mqtt, chưa cấu hình token test, chưa có Dashboard JSON |
| Jetson / ROS2 graph thật / motor / Emergency Stop vật lý | NOT TESTED – cần thiết bị và nghiệm thu hardware |
| LIVE RPC / video trên Cloud | BLOCKED – cần nghiệm thu quyền điều khiển và đường camera HTTPS xác thực |

Chạy lại từ repository root:

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest pbl6-web-bridge/tests -q
.venv/bin/python -m compileall -q pbl6-web-bridge/jetson_bridge pbl6-web-bridge/tests
bash -n pbl6-web-bridge/jetson_bridge/start.sh
git diff --check
```

Regression thuần Python của Hardware policy khi có source sibling:

```bash
cd backend
hardware_py="$(realpath ../../DynamuhSim-Hardware/ros2/dynamuhsim_navigation)"
PBL6_DATABASE_URL='' PBL6_DATABASE_URL_DIRECT='' \
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONPATH="..:$hardware_py" \
../.venv/bin/python -m pytest -q tests/test_control_api.py \
  -k 'nav_goal_race or stop_zero_evidence or runtime_exposes or bridge_reports_dead_man or control_deadline_uses or slow_heartbeat_response or bridge_ignores_superseded'
```

## File triển khai

```text
pbl6-web-bridge/
├── backend/                     # Deployment DTO/requirements hiện có
├── jetson_bridge/
│   ├── .env.example             # Bổ sung config
│   ├── README.md                # Link tài liệu
│   ├── requirements.txt         # Paho MQTT 2.x
│   ├── runtime.py               # Optional worker lifecycle
│   ├── service.py               # Gắn vào native lifespan
│   └── thingsboard/
│       ├── __init__.py
│       ├── config.py
│       ├── mqtt_client.py
│       ├── telemetry_mapper.py
│       ├── publisher.py
│       ├── rpc_handler.py
│       ├── simulator.py
│       ├── README.md
│       └── mapping.md
└── tests/
    ├── conftest.py
    ├── test_thingsboard_lifecycle.py
    ├── test_thingsboard_mapper.py
    ├── test_thingsboard_mqtt.py
    └── test_thingsboard_rpc.py
```

Các file camera, telemetry, navigation, ROS node, launch, start.sh,
Backend PC, Frontend, Mobile và .env private giữ nguyên. Không có commit/push.
