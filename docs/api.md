# API và WebSocket

Mặc định `http://localhost:8000`; frontend production proxy cùng origin qua `/api` và `/ws`. Swagger `/docs`, schema `/openapi.json`. API không điều khiển phần cứng.

## Health

`GET /api/health` → 200:

```json
{"status":"ok","mode":"demo","hardware_connected":false,"ros_connected":false,"physical_control_enabled":false}
```

`status=ok` chỉ xác nhận FastAPI đang chạy. Không xác nhận Jetson/ESP32/ROS/AI.

## Status

`GET /api/robot/status` → RobotStatus, camelCase để trùng frontend:

```json
{"state":"OFFLINE","robot":"PBL6-01","hardwareConnected":false,"rosConnected":false,"ownership":null,"battery":null,"voltage":null,"temperature":null,"moving":null,"controlVerified":false}
```

`moving=null` là chưa biết, không được hiểu là stopped. Ownership: null/manual/autonomous. State: DEMO/OFFLINE/CONNECTING/STOPPED/MANUAL/AUTONOMOUS/FAULT.

## Telemetry

`GET /api/robot/telemetry` và `WS /ws/telemetry` dùng cùng envelope:

```text
Snapshot
  source: demo | live | unavailable
  timestamp: ISO-8601 UTC
  status: RobotStatus
  telemetry: Telemetry | null
  events: RobotEvent[]
```

Trong demo: các giá trị mẫu có `source=demo`, hardware/ROS/camera/nav2 false. Trong live chưa có bridge: source unavailable, telemetry null, battery/voltage/temp/moving null. Không có nguồn live giả.

| Telemetry field | Đơn vị / ý nghĩa |
| --- | --- |
| velocity, commanded | vx/vy m/s, wz rad/s; feedback vs command |
| pose | x/y m, yaw °, frame map; ước lượng |
| wheels[] | wheel FL/FR/RL/RR, rpm, velocity m/s |
| imu | acceleration[3] m/s², angular[3] rad/s, orientation[3] ° |
| lidar | ranges[] m, rate Hz, min/max/nearest m |
| camera | rgb/depth capabilities độc lập, fps, rgbUrl/depthUrl nullable |
| tracks[] | id, label, confidence, distance m, velocity m/s, risk, box phần trăm [x,y,w,h], position [x,y] m nullable, predicted [x,y][] m |
| navigation | mapping/localized/nav2, status, goal nullable |

Camera URL dùng cùng origin absolute path hoặc HTTP(S); không chấp nhận script URL. Dùng stream URL không có embedded secrets. LIVE provider không dùng camera capability của depth để suy ra RGB. Frame live phải còn mới ≤5 s, sai lệch đồng hồ ±5 s; mất WS/error sẽ xóa dữ liệu UI.

Top view chỉ vẽ track có `position` trong robot frame. Không suy ra bearing từ khoảng cách hoặc ID. Đường dự đoán dùng đúng tọa độ `predicted`; không tạo trajectory cho track thiếu dữ liệu.

WebSocket phát khoảng 2 Hz, kiểm tra Origin theo CORS allowlist. CLI client không có Origin được phép đọc. Incoming text được bỏ qua, không phải lệnh. Binary frame không được hỗ trợ. Retry frontend 3 s, không tự resume motion.

## Demo settings

`GET /api/settings` → DemoSettings, `PUT /api/settings` nhận cùng object hoặc các default hợp lệ. Xem schema đầy đủ trên Swagger.

```bash
curl http://localhost:8000/api/settings
curl -X PUT http://localhost:8000/api/settings \
  -H 'Content-Type: application/json' \
  -d '{"robotName":"Lab Demo","maxSpeed":0.8,"safetySpeed":0.8,"commandTimeout":0.5,"watchdogTimeout":1.0}'
```

PUT thành công: `{"saved":true,"scope":"demo_only","hardware_changed":false}`. Lỗi validation trả 422, mode live hoặc motion không chắc stopped trả 423, lỗi lưu/đọc file trả 503. Named volume giữ dữ liệu khi recreate/down thông thường. UI demo không tự gọi API settings; nó lưu độc lập trong browser.

## Điểm đã lưu và lộ trình

| Method | Endpoint | Xác thực / quyền |
| --- | --- | --- |
| GET | `/api/places` | Cookie hoặc bearer; danh sách `{id, name, x, y, yaw, map, createdBy, createdAt}` |
| POST | `/api/places` | Origin + `OPERATE_ROBOT`; `{name (1–40), x, y, yaw (độ), map}` → 201; trùng tên trên cùng bản đồ hoặc quá 500 điểm → 409 |
| PUT | `/api/places/{id}` | Origin + `OPERATE_ROBOT`; `{name}`; 404 / 409 |
| DELETE | `/api/places/{id}` | Origin + `OPERATE_ROBOT`; 204 / 404 |

`map` do giao diện tính từ kích thước, độ phân giải và gốc tọa độ của bản đồ, nên một điểm chỉ hiện trên đúng bản đồ đã lưu nó. File `PBL6_PLACES_FILE` hỏng hoặc không ghi được trả 503 và không bị ghi đè.

Phòng đánh dấu bằng công cụ của repo Hardware đến từ topic latched `/semantic_map/rooms` (`std_msgs/String`, JSON). Backend xin thêm bằng header `X-PBL6-Features: rooms`, bridge trả trong `telemetry.rooms`; bridge cũ bỏ qua header và danh sách phòng để trống. Website chỉ đọc, không sửa được các phòng này.

Lộ trình nhiều điểm do trang web điều phối: mỗi điểm là một mục tiêu Nav2 riêng, có lần nhận quyền riêng. Từ điểm thứ hai, claim gửi `resume: true` nên máy chủ từ chối (409) nếu có người bấm STOP hoặc lái robot trong lúc nghỉ. `POST /api/control/goal` nhận thêm `waypoint: true` cho các điểm giữa đường: tới nơi thì không tạo thông báo hay email.

## Nhận diện số phòng

Jetson đẩy một ảnh RGB khi robot tới goal Nav2; OCR chạy trên server. Hợp đồng, mã lỗi và lệnh `curl`: [room-recognition.md](room-recognition.md).

| Method | Endpoint | Xác thực / quyền |
| --- | --- | --- |
| POST | `/api/robot/room-captures` | Bearer `PBL6_ROOM_CAPTURE_TOKEN` + IP thuộc `PBL6_ROOM_CAPTURE_TRUSTED_NETWORKS`; multipart `image` + `metadata`; `Idempotency-Key`. 202 / 409 / 400 / 401 / 403 / 413 / 415 / 422 / 503 |
| GET | `/api/robot/room-captures?limit=&before=&goal_id=` | Cookie, `VIEW_DATA`; `{items, next_before, as_of}` |
| GET | `/api/robot/room-captures/{capture_id}` | Cookie, `VIEW_DATA`; thêm `reads` |
| GET | `/api/robot/room-captures/{capture_id}/image?annotated=` | Cookie, `VIEW_DATA`; `image/jpeg`, `Cache-Control: private` |
| POST | `/api/robot/room-captures/{capture_id}/reprocess` | Cookie + Origin, `OPERATE_ROBOT`; 202 |
| DELETE | `/api/robot/room-captures/{capture_id}` | Cookie + Origin, `MANAGE_USERS`; 204 |

Bản ghi: `capture_id`, `goal_id`, `trigger`, `captured_at`, `received_at`, `robot_pose`, `map_name`, `expected_room`, `image{width,height,bytes}`, `status` (queued/processing/done/error), `result` (recognized/uncertain/not_found), `room_id`, `confidence` 0..1, `match` (match/mismatch/no_expected/null), `model_version`, `timings_ms`, `error_message`, `processed_at`. Không trả đường dẫn file trên server.

## Điều khiển chưa triển khai

POST `/api/robot/move`, `/api/robot/stop`, `/api/cmd_vel`, `/api/navigation/goal` trả 404. Không có physical STOP acknowledgment. Không tích hợp ESP32, micro-ROS, SLAM, Nav2 hay AI inference. Bổ sung endpoint điều khiển cần review giao thức an toàn riêng và test hardware; không nối trực tiếp browser vào motor driver.
