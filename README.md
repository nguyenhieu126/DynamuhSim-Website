# PBL6 — Autonomous Mobile Robot Control & Monitoring System

Website điều khiển và giám sát robot tự hành bốn bánh Mecanum của đồ án PBL6. Giao diện được chuyển từ sáu bản xuất Stitch sang React/TypeScript; backend FastAPI chạy độc lập. Mặc định **DEMO**, hoạt động khi không có robot và không gửi lệnh đến động cơ.

> **Tích hợp server–phần cứng chưa hoàn tất.** Camera/telemetry và luồng control đang được tích hợp; chưa xác nhận đầy đủ chuyển động thật, STOP, mất kết nối hoặc Autonomous. Không coi bản này là bản vận hành đã nghiệm thu.

## 1. Tổng quan và phần cứng

| Thành phần | Vai trò dự kiến | Trạng thái tích hợp website |
| --- | --- | --- |
| Jetson Orin Nano | ROS 2, SLAM, Nav2, AI | Chưa kết nối |
| ESP32-S3 | Điều khiển thấp tầng, encoder, micro-ROS | Chưa xác minh giao thức |
| Khung Mecanum, 4 DC motor + encoder | Di chuyển đa hướng | Chỉ mô phỏng UI |
| LiDAR | Bản đồ và tránh vật cản | Dữ liệu demo |
| Depth Camera | Khoảng cách và ảnh độ sâu | Ảnh minh họa; RGB được xác nhận riêng |
| ICM-20948 IMU | Gia tốc, vận tốc góc, hướng | Dữ liệu demo |

Không có firmware ESP32 hoặc ROS node trong checkout ban đầu; không có tích hợp phần cứng hiện hữu bị thay đổi.

## 2. Kiến trúc và công nghệ

```text
Browser: React + TypeScript + Vite + React Router
  ├─ DemoProvider: dữ liệu cục bộ, không gọi API điều khiển
  └─ LiveProvider: REST bootstrap + WebSocket, kiểm tra schema và độ mới
       ↓ /api, /ws qua Nginx (production) hoặc Vite proxy (development)
FastAPI + Pydantic + Uvicorn
  ├─ health, status, telemetry, demo settings
  └─ ROSBridge protocol: ranh giới đọc dữ liệu, chưa có adapter thật
Jetson / ROS 2 Jazzy / ESP32: hệ thống bên ngoài, chưa tích hợp
```

Frontend dùng Tailwind CSS cùng CSS variables theo token Stitch, Lucide React, Recharts và font Inter/JetBrains Mono lưu trong bundle. Các primitive Button/Card/Badge được viết nhỏ, tái sử dụng; không thêm shadcn/ui vì chưa cần các widget phức tạp. Không dùng iframe hay nhúng nguyên HTML.

## 3. Cấu trúc repository

```text
frontend/
  src/
    assets/                 # SVG tách từ Stitch và 3 ảnh tham chiếu đã tải về
    components/             # common, robot, charts, camera, mapping
    contexts/               # nguồn dữ liệu, ownership, theme, watchdog UI
    data/                   # demo fixture, settings defaults/validation
    hooks/                  # điều khiển giữ phím/nút và release
    layouts/                # sidebar/header/STOP chung
    pages/                  # sáu trang
    services/               # DemoProvider, LiveProvider, kiểm tra payload
    types/                  # giao diện dữ liệu dùng chung
    styles/                 # token sáng/tối và responsive
  tests/                    # Playwright smoke/safety checks
  Dockerfile, nginx.conf
backend/
  app/{api,core,schemas,services,websocket}/
  tests/
  requirements.txt, requirements-dev.txt, Dockerfile
pbl6-web-bridge/            # Nguồn bridge duy nhất; chép nguyên gói sang Jetson
  jetson_bridge/            # ROS/HTTP bridge, .env.example và start.sh
  backend/                  # Chỉ DTO robot.py và requirements, không chạy backend web
.venv/                      # Python backend trên máy tính (ignored)
pbl6-ui-reference/          # Bản gốc được giữ nguyên
docs/                      # architecture.md, api.md, verification.md
compose.yaml, .env.example, run.sh
```

Các thư mục rỗng không được tạo module giả. `dist/`, `venv/`, `.venv/`, `node_modules/`, `.env`, kết quả kiểm thử và dữ liệu chạy được ignore.

## 4. Sáu trang

| Route | Nội dung và tương tác |
| --- | --- |
| `/` | KPI robot, pin, tốc độ, mode; RGB/Depth; SLAM; LiDAR/IMU/encoder; cảnh báo |
| `/manual-control` | Bấm Nhận quyền lái, giữ W/S tiến/lùi, A/D đi ngang, Q/E xoay; Space = STOP; tốc độ luôn bắt đầu ở 25% mỗi lần nhận quyền; số liệu bánh xe |
| `/mapping-navigation` | Bấm lên bản đồ để chọn đích rồi bấm Đi tới (tự lấy quyền tự hành); **Điểm đã lưu**: bấm tên phòng hoặc điểm để đi ngay; **Nhiều điểm**: chọn các điểm theo thứ tự, nghỉ ở mỗi điểm, lặp lại, tạm dừng/đi tiếp; đặt vị trí bắt đầu; lớp keep-out/costmap/người/vật thể; camera |
| `/ai-monitoring` | Bounding box demo, chọn track, confidence/khoảng cách, depth, risk/trajectory, lọc timeline |
| `/sensors-telemetry` | Biểu đồ IMU, encoder, command/feedback; LiDAR; depth; filter thời gian/topic; device/ROS status |
| `/settings` | General, Connections, Motion/Mecanum, Sensors, AI, Safety, Advanced; Save/Cancel/Reset; cảnh báo chưa lưu |

Các trang có cùng sidebar, header, theme toggle, notification và nút STOP. Responsive có thanh điều hướng thu gọn/tablet và menu mobile. Refresh hoặc mở trực tiếp route hoạt động qua SPA fallback Nginx.

## 5. Yêu cầu môi trường

- Ubuntu với Docker Engine và **Docker Compose v2** (`docker compose`). Docker daemon phải chạy và tài khoản cần có quyền truy cập.
- `bash`, `python3`, `curl` cho tiện ích `run.sh` và smoke checks.
- Chạy frontend ngoài Docker: Node.js 20.19+ hoặc 22+, npm.
- Chạy backend ngoài Docker: Python 3.12+, gói `python3-venv`.
- Lần build đầu cần Internet để tải npm/pip và base images. DEMO sau khi build không cần Internet.
- Cổng mặc định: frontend **8080**, backend **8000**, Vite **5173**.

## 6. Khởi chạy bằng Docker

Từ thư mục dự án:

```bash
cp .env.example .env
chmod +x run.sh
./run.sh
# Chọn 1, hoặc nhấn Enter
```

Tương đương không tương tác:

```bash
./run.sh --build
# Hoặc:
docker compose build frontend backend &&
  docker compose up -d --no-build --pull never --force-recreate --wait --wait-timeout 120 frontend backend
```

- Website: <http://localhost:8080>
- Swagger/OpenAPI: <http://localhost:8000/docs>
- API health: <http://localhost:8000/api/health>

Chỉ bind loopback theo mặc định. Nginx proxy bằng tên service `backend:8000`; không hardcode IP Jetson/container. Backend chạy user riêng. Volume `demo-settings` chỉ lưu cấu hình demo của API.

## 7. Sử dụng run.sh

Script tự xác định project root nên có thể gọi từ thư mục khác. `bash run.sh` cũng hoạt động. Nếu chưa có `.env`, các thao tác Docker tạo từ cấu hình mẫu an toàn.

Menu đã được gom từ 12 thành **7 mục chính** và đánh số lại. Các lệnh CLI cũ (`--build`, `--quick`, `--frontend`, `--backend`, `--recreate`, `--status`, `--check`, `--stop`, `--mobile` và các lệnh mobile trực tiếp) vẫn hoạt động.

| Mục mới | Hành động và điểm khác biệt |
| --- | --- |
| 1 / `--build` | Dùng lần đầu hoặc khi đổi code/dependency/biến build `VITE_`: build mã hiện tại, tạo lại cả frontend/backend từ image vừa build, đợi healthcheck. |
| 2 / `--quick` | Chạy image đã build, không build/pull. Phù hợp sau khi khởi động máy hoặc dừng dịch vụ mà chưa sửa code. Không cập nhật mã nguồn mới; Compose vẫn có thể tạo lại container khi cấu hình runtime thay đổi. |
| 3 / `--dev` | Menu phụ: **1** chạy Vite frontend, **2** chạy FastAPI backend. Chạy trực tiếp ngoài Docker, tự reload khi sửa code; chạy cả hai bằng hai terminal nếu cần. Vite cần API backend để đăng nhập thật. FastAPI dùng `.venv/` ở gốc, nạp root `.env`; DEMO ở đây chỉ là dữ liệu robot. |
| 4 / `--recreate` | Tạo lại cả hai container từ image đã có để nạp runtime `.env`, giữ volume. Nhanh hơn mục 1 vì không build; sửa code hoặc biến build `VITE_` phải dùng mục 1. |
| 5 / `--diagnostics` | Menu phụ: **1** trạng thái container và API health, **2** theo dõi logs frontend/backend/all, **3** kiểm tra API, Nginx proxy, telemetry yêu cầu đăng nhập và bảy SPA routes. Chỉ kiểm tra, không build hoặc sửa dữ liệu. |
| 6 / `--stop` | Dừng dịch vụ Docker; giữ container, image và dữ liệu. Không dừng các tiến trình Vite/FastAPI/Metro chạy riêng ở terminal khác. |
| 7 / `--mobile` | Chạy mobile độc lập: **1** QR/Expo Go cùng Wi-Fi, **2** build/cài hoặc cập nhật Android debug app qua USB, **3** cập nhật JavaScript qua USB không build lại APK. QR mở app trong Expo Go, không cài APK độc lập. |
| 0 | Thoát menu, dịch vụ đang chạy vẫn tiếp tục. |

Đối chiếu đủ 12 mục trước đây:

| Mục cũ | Xử lý | Lý do |
| --- | --- | --- |
| 1 — Build full stack | Giữ ở mục 1 | Cập nhật mã nguồn và tạo lại cả hai container. |
| 2 — Quick start | Giữ ở mục 2 | Chạy nhanh image có sẵn, khác build mã mới. |
| 3 — Frontend | Gom vào mục 3 → 1; vẫn có `--frontend` | Chế độ phát triển UI với Vite, không thay thế full stack Docker. |
| 4 — Backend | Gom vào mục 3 → 2; vẫn có `--backend` | Phát triển/debug API với auto-reload, khác Vite. |
| 5 — Recreate / reload .env | Chuyển thành mục 4 | Áp dụng runtime `.env` mà không phải build lại. |
| 6 — Status | Gom vào mục 5 → 1; vẫn có `--status` | Xem nhanh dịch vụ đang chạy và sức khỏe API. |
| 7 — Logs | Gom vào mục 5 → 2; thêm `--logs` | Đọc diễn biến/lỗi ứng dụng; khác xem trạng thái hiện tại. |
| 8 — Open website / API docs | Bỏ | Script đã in URL; mở đường dẫn không cần một mục riêng. |
| 9 — System checks | Gom vào mục 5 → 3; vẫn có `--check` | Kiểm tra phản hồi HTTP và yêu cầu đăng nhập, kỹ hơn status. |
| 10 — Stop | Chuyển thành mục 6 | Dừng nhưng không xóa container hoặc dữ liệu. |
| 11 — Clean containers | Bỏ khỏi menu, chỉ giữ `--clean` nâng cao | Không cần trước khi build. Chỉ dùng khi thật sự muốn gỡ container/network của dự án; vẫn yêu cầu gõ `CLEAN`, giữ image/volume. |
| 12 — Mobile | Chuyển thành mục 7 | Cần cho quy trình QR/USB, hoạt động độc lập website/backend. |

Mục 1 chỉ tạo lại container khi cả hai image build thành công, giữ nguyên volume và dữ liệu. Docker vẫn tái sử dụng các lớp cache còn hợp lệ để tiết kiệm thời gian. Không cần dọn container trước khi build.

`./run.sh --help` liệt kê menu và lệnh trực tiếp. Ctrl+C ngắt tác vụ hiện hành; không xóa dữ liệu. Không dùng `docker system prune` hay `down -v`. Có thể gọi trực tiếp `./run.sh --logs`, `./run.sh --status` hoặc `./run.sh --check` mà không đi qua menu phụ.

## 8. Development độc lập

Trên máy tính, môi trường `.venv/` ở gốc dùng để phát triển backend và chạy test. Jetson tự tạo `.venv/` riêng bên trong gói triển khai:

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r backend/requirements-dev.txt -r pbl6-web-bridge/jetson_bridge/requirements.txt
source .venv/bin/activate
```

`--system-site-packages` cho phép dùng thư viện ROS 2 cài bằng hệ thống trên Jetson; cần source ROS Jazzy và robot workspace trước khi chạy bridge. Không sao chép môi trường Python của máy tính sang Jetson. Lệnh `./run.sh --backend` (mục 3 → 2) cũng tự tạo và dùng `.venv/` ở gốc. Docker dùng môi trường riêng trong container.

Terminal backend:

```bash
# Chạy từ thư mục gốc dự án; dùng duy nhất .venv/ ở gốc.
python3 -m venv .venv
env -u PYTHONPATH .venv/bin/python -m pip install -r backend/requirements-dev.txt
source .venv/bin/activate
cd backend
../.venv/bin/python -m uvicorn app.main:app --env-file ../.env --host 127.0.0.1 --port 8000 --reload
```

Terminal bridge chạy trên Jetson: `cd ~/pbl6-web-bridge` rồi `bash jetson_bridge/start.sh`. Xem [hướng dẫn gói bridge](pbl6-web-bridge/jetson_bridge/README.md).

Terminal frontend:

```bash
cd frontend
npm ci
npm run dev
```

Vite proxy `/api` và `/ws` đến backend local; `./run.sh --frontend` tự đọc `BACKEND_PORT` trong `.env`. Website bắt buộc đăng nhập qua backend và Neon trước khi vào Dashboard; DEMO chỉ là nguồn dữ liệu robot sau đăng nhập. Khi chạy Vite trực tiếp bằng npm, có thể đặt `PBL6_DEV_API_TARGET=http://127.0.0.1:PORT`. Backend cũng có thể đọc biến môi trường hoặc `.env` trong working directory của nó; root `.env` được Docker Compose nạp.

## 9. Biến môi trường

| Biến | Mặc định | Ý nghĩa |
| --- | --- | --- |
| `FRONTEND_PORT` | 8080 | Cổng Nginx trên host |
| `BACKEND_PORT` | 8000 | Cổng backend trên host |
| `DEV_FRONTEND_PORT` | 5173 | Cổng Vite dùng bởi run.sh |
| `VITE_DATA_MODE` | demo | Chế độ ban đầu, build-time |
| `VITE_API_BASE_URL` | rỗng | Same-origin hoặc URL backend đã xác minh; dùng khi chạy riêng |
| `VITE_WS_URL` | suy ra từ API/origin | URL WebSocket, tự chọn ws/wss |
| `PBL6_DATA_MODE` | demo | Backend demo hoặc live; live hiện trả unavailable |
| `PBL6_ROBOT_NAME` | PBL6-01 | ID hiển thị trong status backend |
| `PBL6_CORS_ORIGINS` | JSON danh sách localhost | HTTP CORS và kiểm tra Origin WebSocket |
| `PBL6_SETTINGS_FILE` | data/demo-settings.json | File demo settings; Compose đặt trong volume |
| `PBL6_PLACES_FILE` | data/places.json | Điểm đã lưu trên bản đồ, dùng chung cho mọi tài khoản; Compose đặt trong volume |
| `PBL6_CONTROL_LEASE_MS` / `PBL6_AUTO_LEASE_MS` | 1000 / 3000 | Trần dead-man khi lái tay / chạy tự động; backend tự dùng giá trị nhỏ hơn mà Jetson cho phép |
| `PBL6_ROOM_RECOGNITION_ENABLED` | false | Nhận diện số phòng đã tắt và gỡ khỏi giao diện; các biến `PBL6_ROOM_*` bên dưới chỉ có tác dụng khi bật |
| `PBL6_ROOM_CAPTURE_TOKEN` | rỗng (tắt, 503) | Bearer riêng cho Jetson đẩy ảnh tại goal, ≥ 32 ký tự, khác token bridge |
| `PBL6_ROOM_CAPTURE_TRUSTED_NETWORKS` | loopback + dải LAN riêng | IP được phép upload ảnh phòng |
| `PBL6_ROOM_CAPTURE_TRUSTED_PROXIES` | rỗng | Proxy được tin `X-Forwarded-For` (chỉ khi upload qua Nginx) |
| `PBL6_ROOM_CAPTURE_MAX_BYTES` / `_RETENTION_DAYS` | 8 MiB / 30 | Giới hạn request và thời gian lưu ảnh |
| `PBL6_ROOM_OCR_MODEL_DIR` / `_PRELOAD` / `_TIMEOUT_S` | `../models/room_ocr` / false / 120 | Model OCR (mount read-only), nạp sớm, timeout mỗi ảnh |
| `PBL6_ROOM_PATTERN` / `PBL6_ROOM_ALLOWED` / `PBL6_ROOM_MIN_CONFIDENCE` | `^E2\.[0-9]{3}$` / rỗng / 0.7 | Lọc tên phòng và ngưỡng `recognized` |
| `PBL6_ROOM_NOTIFICATION_EMAIL` | none | Email cho thông báo phòng: none / unverified / all |
| `PBL6_BACKEND_INSTALL_OCR` | false | Docker build: thêm stack OCR CPU (vài GB) vào image backend |
| `PBL6_NETWORK_PROFILE` | NORMAL | NORMAL / LOW_BANDWIDTH / AUTO: tần số WS, FPS camera relay, poll tối thiểu ([chi tiết](docs/NETWORK_RELIABILITY_REPORT.md#9-cấu-hình-normal-và-low_bandwidth)) |
| `PBL6_TELEMETRY_WS_HZ` / `PBL6_CAMERA_RELAY_FPS` | rỗng (theo profile) | Ghi đè tần số WS telemetry (0.5–5) và FPS relay camera (1–15) |
| `PBL6_BRIDGE_STALE_AFTER_S` | 3.0 | Sau bao lâu không có snapshot mới thì báo OFFLINE (trước đó là DEGRADED, giữ dữ liệu cuối kèm tuổi) |
| `PBL6_BRIDGE_MAX_BACKOFF_S` | 2.0 | Trần backoff khi poll bridge lỗi (có jitter) |
| `PBL6_BRIDGE_GRID_DELTA` | true | Chỉ tải lại map/keepout/costmap khi đổi; `false` để quay lại full snapshot |

Thay cổng browser phải thêm origin tương ứng vào `PBL6_CORS_ORIGINS`. Không đặt secret vào biến `VITE_` vì nội dung có trong bundle. Không có thông tin đăng nhập hoặc IP thiết bị được hardcode.

## 10. Dữ liệu LIVE

Website hiện chỉ sử dụng LIVE, không có bộ chọn DEMO hoặc tự chèn dữ liệu giả khi mất kết nối. Backend phải đặt ROBOT_PROVIDER=jetson_ros và PBL6_DATA_MODE=live để nhận dữ liệu từ bridge. Các fixture/provider DEMO còn lại phục vụ kiểm thử độc lập và mobile robot preview, không phải luồng vận hành website.

Camera dùng WebSocket riêng với FPS hiển thị đo từ khung hình đã giải mã; Dashboard mặc định mở RGB, mỗi lần chỉ xem một luồng RGB hoặc Depth; Jetson chỉ encode khi có người xem, tốc độ theo `PBL6_NETWORK_PROFILE` (NORMAL: encode 6 FPS, relay 5 FPS; LOW_BANDWIDTH: 3 FPS / 2 FPS). Telemetry có kiểm tra độ mới và trả N/A khi dữ liệu không hợp lệ. Manual cần tài khoản ADMIN/OPERATOR, lease và readiness; các cờ điều khiển mặc định tắt. Xem [control auth](docs/manual-control-auth.md). Live settings và calibration chưa có adapter ghi phần cứng.

## 11. API và WebSocket

| Endpoint | Chức năng |
| --- | --- |
| `GET /api/health` | Tình trạng ứng dụng, mode, kết nối và physical-control capability |
| `GET /api/robot/status` | RobotStatus; giá trị thiếu là null |
| `GET /api/robot/telemetry` | Snapshot có source, timestamp, status, telemetry, events |
| `WS /ws/telemetry` | Snapshot cùng schema, 2 Hz (NORMAL) / 1 Hz (LOW_BANDWIDTH); `?grids=delta` chỉ gửi grid khi đổi version; read-only |
| `GET /api/robot/link` | Chẩn đoán link backend↔Jetson: LIVE/DEGRADED/OFFLINE, RTT, lỗi, counters, profile (không chứa secret) |
| `GET /api/settings` | Demo settings đã lưu hoặc mặc định |
| `PUT /api/settings` | Validate và lưu demo-only; live hoặc motion unknown trả 423 |
| `GET /api/places` | Danh sách điểm đã lưu (cần đăng nhập) |
| `POST /api/places`, `PUT/DELETE /api/places/{id}` | Lưu, đổi tên, xóa điểm (`OPERATE_ROBOT`) |
| `POST /api/robot/room-captures` | Jetson đẩy ảnh RGB tại goal (bearer riêng, LAN tin cậy), trả 202 trước khi OCR |
| `GET /api/robot/room-captures[/{id}[/image]]` | Kết quả nhận diện số phòng, ảnh gốc/annotate (`VIEW_DATA`) |

Không có `/api/robot/move`, `/api/robot/stop` hay publisher `/cmd_vel`. Xem [docs/api.md](docs/api.md) và Swagger để biết schema. Nhận diện số phòng (Jetson chụp ảnh tại goal, OCR chạy trên server): [docs/room-recognition.md](docs/room-recognition.md).

## 12. An toàn

- UI model: DEMO, OFFLINE, CONNECTING, STOPPED, MANUAL, AUTONOMOUS, FAULT. Status vật lý chỉ nhận từ backend. Ownership manual/autonomous loại trừ lẫn nhau.
- Demo yêu cầu acquire manual ownership trước khi di chuyển. Giữ phím/nút mới có heartbeat; thả, blur, hidden, pointer cancel, đổi ownership hoặc rời route đều stop. Watchdog UI 0.5 s.
- STOP toàn cục xóa command/ownership demo. Thông báo nêu rõ **không gửi hoặc xác nhận physical stop**.
- STOP trong LIVE báo **STOP NOT ACKNOWLEDGED** vì endpoint thật chưa được xác minh; không báo thành công vật lý.
- Không tự resume sau reconnect. Settings quan trọng khóa khi di chuyển; backend khóa khi trạng thái moving không xác nhận false.
- Browser, Wi-Fi và watchdog UI **không thay thế mạch emergency-stop vật lý**.
- Trước khi mở điều khiển thật cần authentication/authorization, command ownership có expiry, heartbeat/dead-man, watchdog backend/ESP32, STOP ack, timeout, giới hạn động học và thử nghiệm có người giám sát.

Hệ thống thông báo và email Brevo, migration, API và quy trình nghiệm thu được mô tả trong [docs/NOTIFICATIONS.md](docs/NOTIFICATIONS.md).

## 13. Kiểm thử

```bash
cd frontend
npm run build
npm run typecheck
npm test
# Stack Docker phải đang chạy. Dùng Chrome có sẵn trên Ubuntu:
PBL6_BROWSER_PATH=/opt/google/chrome/chrome npm run test:e2e
# Hoặc cài Chromium test browser một lần: npx playwright install chromium

cd ../backend
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONPATH=.. ../.venv/bin/python -m pytest -q
cd ..
./run.sh --check
```

`PBL6_TEST_URL` đổi base URL Playwright. Ảnh QA được tạo trong `frontend/test-results/`, được ignore. `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` tránh plugin ROS từ môi trường shell can thiệp test Python; không sửa cài đặt ROS. Xem [docs/verification.md](docs/verification.md) cho kết quả triển khai.

## 14. Troubleshooting

- **Docker access denied/daemon unavailable:** kiểm tra `docker info`, service Docker và quyền tài khoản theo cấu hình máy. Script không tự cấp quyền hay chạy sudo.
- **Port occupied:** kiểm tra tiến trình bằng `ss -ltnp`, đổi `FRONTEND_PORT`/`BACKEND_PORT` hoặc dừng service đang dùng cổng. Không tự kill tiến trình khác.
- **Quick start thiếu image:** dùng `./run.sh --build` lần đầu.
- **LIVE không có dữ liệu:** đây là trạng thái đúng khi backend demo hoặc chưa có adapter. Quay về DEMO để xem UI; không đổi nhãn thành Online.
- **WS bị từ chối:** đối chiếu Origin browser với `PBL6_CORS_ORIGINS`; recreate backend sau khi sửa `.env`.
- **Refresh route 404:** dùng Nginx cấu hình đi kèm hoặc Vite; static hosting khác cần SPA fallback `/index.html`.
- **Chạy development trên cổng khác:** đặt `BACKEND_PORT` trong `.env` rồi khởi động lại hai tiến trình bằng `run.sh`.
- **Settings không lưu:** bật browser storage; API demo settings kiểm tra quyền thư mục/volume. File lỗi được giữ nguyên và GET trả 503.
- **Pytest load plugin ROS:** dùng lệnh có `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` bằng venv/ ở gốc dự án.
- **Website báo DEGRADED/OFFLINE, robot chập chờn qua hotspot:** chạy `.venv/bin/python scripts/diag_link.py` trên laptop và `bash jetson_bridge/diag_jetson.sh <IP_LAPTOP>` trên Jetson; làm theo [NETWORK_TROUBLESHOOTING](docs/NETWORK_TROUBLESHOOTING.md).
- **Không mở browser tự động:** copy URL do script in ra; xdg-open chỉ dùng khi có phiên desktop.

## 15. Độ trung thực thiết kế

Ưu tiên Stitch HTML và `DESIGN.md`. Sidebar navy 250 px trên desktop, primary #1769E0, canvas sáng, card viền mảnh, Inter và JetBrains Mono được giữ. Dark theme dùng cùng token semantic. Bố cục camera/map/sensor, manual pad, AI overlay, telemetry grid và settings hai cột theo HTML.

Screenshot gốc có artwork photorealistic/gradient và vị trí chi tiết khác HTML (đặc biệt SLAM và depth). Ứng dụng dùng SVG map/depth và ảnh đã có trong HTML, không chụp/cắt screenshot để giả giao diện. Badge “Online/Running/Calibrated” và tên IMU BMI088/BNO085 trong mẫu được đổi thành unavailable/demo và ICM-20948 đúng ngữ cảnh dự án. Thêm data-source bar, trạng thái STOP và unsaved dialog để đáp ứng yêu cầu vận hành.

URL ảnh manual trong HTML thực tế trả về một screenshot của toàn trang; SVG viewport chỉ hiển thị vùng ảnh robot bên trong asset đó. Các control, text và card đều là React thật. URL ảnh AI trong HTML trả về ảnh thiết bị camera, khác cảnh người đi bộ trong screenshot; bản triển khai ưu tiên asset HTML và gắn nhãn reference/demo rõ ràng.

## 16. Trạng thái triển khai

- [x] Website sáu trang, Light/Dark, responsive, đăng nhập và phân quyền.
- [x] Auth/quản lý user dùng chung backend web/mobile; robot provider mobile vẫn là preview.
- [x] Bridge ROS, kiểm tra freshness, camera RGB/Depth và relay tối đa 5 FPS cho mỗi kênh RGB và Depth.
- [x] Control session theo tài khoản, lease, watchdog và launcher Manual tùy chọn đã có code/test.
- [x] Docker, Nginx proxy, launcher local và Android QR/USB.
- [ ] Nghiệm thu end-to-end Manual trên phần cứng thật: chuyển động, STOP, mất mạng và timeout.
- [ ] Hoàn tất tích hợp mapping/navigation, bản đồ lớn, đồng bộ thời gian và các nguồn sensor còn thiếu.
- [x] Nhận diện số phòng trên server từ ảnh Jetson đẩy lên tại goal (code/test; chưa nghiệm thu với camera và biển phòng thật).
- [ ] AI inference thật và adapter ghi cấu hình phần cứng.
- [ ] Nghiệm thu vận hành ngoài localhost/TLS và bảo mật mạng thực tế.

## 17. Tích hợp Jetson/ROS 2 đang thực hiện

Bridge duy nhất nằm trong `pbl6-web-bridge/jetson_bridge/`. Backend chạy trên máy tính; bridge và ROS chạy trên Jetson. Các thao tác mở output phải theo [hướng dẫn Manual](docs/manual-control-auth.md), không tự bật khi chỉ thử camera/telemetry. Code/test đã có không đồng nghĩa phần cứng đã nghiệm thu; tích hợp server–phần cứng **chưa hoàn tất**.

For optional native Jetson telemetry and authenticated, disabled-by-default
Manual/Auto integration, see [Hardware integration](docs/hardware-integration.md).

## 18. Độ tin cậy mạng Website ↔ Jetson

Báo cáo audit/sửa lỗi và số đo: [docs/NETWORK_RELIABILITY_REPORT.md](docs/NETWORK_RELIABILITY_REPORT.md). Xử lý sự cố: [docs/NETWORK_TROUBLESHOOTING.md](docs/NETWORK_TROUBLESHOOTING.md).

Thứ tự khởi động: Hardware (`./start_web_nav.sh` hoặc `./start_web_robot.sh` trong repo Hardware) → bridge trên Jetson (`bash ~/pbl6-web-bridge/jetson_bridge/start.sh`) → backend/frontend trên laptop (`./run.sh`). Khi deploy bản mới: bridge trước, rồi backend, rồi frontend.

Chẩn đoán:

```bash
.venv/bin/python scripts/diag_link.py
```

```bash
bash ~/pbl6-web-bridge/jetson_bridge/diag_jetson.sh <IP_LAPTOP> 20
```

Hotspot yếu: đặt `PBL6_NETWORK_PROFILE=LOW_BANDWIDTH` ở cả `.env` laptop và `jetson_bridge/.env`, để trống `PBL6_CAMERA_FPS`. Dead-man/lease/Collision Monitor không đổi theo profile.

Tái hiện lỗi mạng không cần root (bridge thật + proxy gây trễ/băng thông/mất mạng/reset):

```bash
env -u PYTHONPATH .venv/bin/python pbl6-web-bridge/tools/fault_soak.py > /tmp/soak.json
```

## Cấu hình IP backend, Jetson và Android

Xem [hướng dẫn kết nối LAN / USB / QR](docs/network-setup.md) để đổi IP, cổng và nguồn dữ liệu mà không sửa code.

Nguồn bridge duy nhất nằm tại `pbl6-web-bridge/jetson_bridge/`; không còn bản ở gốc repo. Các bản DTO/requirements trong gói phải đồng bộ với backend; test kiểm tra tính đồng bộ.
