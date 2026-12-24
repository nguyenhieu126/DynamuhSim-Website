# DynamuhSim – Notification & Email

## Kiến trúc

Trước thay đổi, Header sử dụng số lượng sự kiện telemetry tại thời điểm nhận snapshot. Event Timeline nằm trong AI Monitoring. Brevo SMTP được sử dụng cho OTP và khôi phục mật khẩu. NavigationAdapter nhận kết quả Nav2 dưới dạng chuỗi trạng thái.

Sau thay đổi:

1. Jetson nhận kết quả từ `NavigateToPose`. Chỉ kết quả SUCCEEDED của mục tiêu đã được chấp nhận và còn quyền điều khiển hợp lệ, không có lỗi Nav2, mới được ghi vào `navigationCompletions`. Mỗi mục có UUID mục tiêu, tọa độ trong frame map và thời gian bắt đầu/kết thúc UTC.
2. Backend đọc snapshot của Bridge qua kết nối HTTP có bearer token hiện tại. Chế độ demo và snapshot unavailable không tạo thông báo.
3. Tác vụ ingestion độc lập với vòng polling và watchdog lưu notification cho từng Admin/Operator hợp lệ. PostgreSQL khóa giao dịch theo event ID và unique constraint ngăn bản ghi lặp.
4. Worker độc lập claim notification PENDING, commit trạng thái PROCESSING rồi gửi qua Brevo SMTP. Website đọc notification ngay khi đã lưu, kể cả khi SMTP thất bại.
5. API REST và WebSocket telemetry hiện tại cung cấp dữ liệu riêng cho tài khoản đang đăng nhập. Header, toast và Event Timeline dùng chung trạng thái notification.

Control, Nav2, ThingsBoard và firmware tiếp tục vận hành theo cấu hình hiện có. Hiện Bridge quản lý từng mục tiêu NavigateToPose, chưa có một action nhiệm vụ nhiều waypoint. Khi bổ sung nhiệm vụ nhiều waypoint, cần phát sự kiện tại kết quả cuối cùng của nhiệm vụ đó.

## Database

Migration `20261219_0002` nối tiếp `20261127_0001`. Bảng `notifications` gồm:

| Cột | Kiểu PostgreSQL | Ý nghĩa |
|---|---|---|
| id | UUID | PK |
| user_id | UUID | FK users.id, cascade khi xóa người dùng |
| event_id | VARCHAR(160) | ID sự kiện ổn định |
| type, severity | VARCHAR(32), VARCHAR(16) | Loại và mức độ |
| title, message | VARCHAR(255), TEXT | Nội dung |
| recipient_email | VARCHAR(254) | Địa chỉ gửi tại thời điểm tạo |
| email_status | VARCHAR(16) | Trạng thái gửi |
| provider_message_id | VARCHAR(255), nullable | ID nhà cung cấp nếu có |
| metadata | JSONB | Robot, mục tiêu, thời gian và trạng thái |
| is_read | BOOLEAN | Đã đọc |
| retry_count | INTEGER | Số lần claim để gửi |
| error_message | TEXT, nullable | Lỗi đã loại bỏ nội dung nhạy cảm |
| created_at, sent_at, read_at | TIMESTAMPTZ | Thời gian tạo, SMTP chấp nhận, đọc |
| claimed_at, next_attempt_at | TIMESTAMPTZ | Quản lý claim và lịch retry |

Unique (event_id, user_id). Index (user_id, is_read), (user_id, created_at), (email_status, next_attempt_at). CHECK ràng buộc loại, severity, email status và số lần thử.

Email status: NOT_REQUIRED, PENDING, PROCESSING, SENT, FAILED, UNKNOWN. SENT xác nhận SMTP đã chấp nhận thư. SMTP hiện tại không cung cấp Brevo API message ID cho ứng dụng, vì vậy provider_message_id để null. Timeout/mất kết nối khi đã bắt đầu gửi có thể dẫn đến UNKNOWN. Claim quá hạn 10 phút cũng chuyển UNKNOWN. Lỗi SMTP tạm thời được thử tối đa 3 lần, khoảng nghỉ 60 và 120 giây. UNKNOWN cần đối chiếu log Brevo trước khi quyết định gửi lại.

## Quyền và API

ADMIN và OPERATOR, trạng thái ACTIVE, email đã xác thực và địa chỉ hợp lệ là người nhận. Tình trạng tài khoản được kiểm tra lại trước khi gửi. Các API sau yêu cầu session hợp lệ, kiểm tra quyền sở hữu từng bản ghi; thao tác ghi kiểm tra Origin theo cơ chế auth hiện tại.

| Method | Endpoint | Chức năng |
|---|---|---|
| GET | /api/notifications | items, total, unread_count; limit, offset, type, severity, email_status, is_read, since, until |
| GET | /api/notifications/unread-count | Số chưa đọc |
| GET | /api/notifications/{id} | Chi tiết thuộc tài khoản |
| POST | /api/notifications/{id}/read | Đọc một thông báo |
| POST | /api/notifications/read-all | Đọc tất cả |
| WS | /ws/telemetry?notifications=1 | Snapshot riêng tài khoản, gửi ngay khi có thay đổi (tối thiểu 30 giây/lần), cùng luồng telemetry |

Thời gian REST dùng ISO 8601. Snapshot lịch sử và phản hồi đọc gồm user_id cùng thời điểm as_of; Frontend kiểm tra tài khoản và gửi expected_user_id khi đánh dấu đọc để tránh thao tác nhầm phiên giữa nhiều tab. Dữ liệu người nhận và thông tin lỗi SMTP không trả về client. Không có API công khai để tạo sự kiện robot hoặc chỉ định email gửi.

## Loại sự kiện

GOAL_REACHED (SUCCESS) đã nối vào kết quả Nav2. ROOM_RECOGNIZED (SUCCESS) và ROOM_UNVERIFIED (WARNING) đến từ nhận diện số phòng trên ảnh Jetson đẩy lên (migration `20261220_0003` mở rộng CHECK `type_values`); `event_id = ROOM_CAPTURE:<capture_id>`, metadata có `goal_id` để UI gắn với GOAL_REACHED cùng goal; email theo `PBL6_ROOM_NOTIFICATION_EMAIL` (mặc định none). Xem [room-recognition.md](room-recognition.md). Các loại NAVIGATION_FAILED, ROBOT_DISCONNECTED, COLLISION_WARNING, LOW_BATTERY, EMERGENCY_STOP và SYSTEM_INFO có sẵn schema, mức độ và service để mở rộng. Chưa kích hoạt nguồn cảnh báo email tự động của các loại này. Các cảnh báo an toàn telemetry đã có vẫn hiển thị trong hệ thống.

Lộ trình nhiều điểm: các điểm giữa đường (`waypoint: true`) tới nơi không tạo thông báo hay email; điểm cuối và mọi lần không tới được vẫn báo như bình thường. Lộ trình lặp không có điểm cuối nên chỉ báo khi có lỗi.

## Cấu hình

Tái sử dụng `PBL6_DATABASE_URL`, `PBL6_DATABASE_URL_DIRECT`, `ROBOT_PROVIDER` hoặc `PBL6_ROBOT_PROVIDER`, `PBL6_JETSON_BRIDGE_URL`, `PBL6_JETSON_BRIDGE_TOKEN`, `PBL6_DATA_MODE`, `PBL6_ENABLE_LIVE_CONTROL`, `PBL6_ENABLE_NAVIGATION`, `PBL6_EMAIL_PROVIDER`, `PBL6_SMTP_HOST`, `PBL6_SMTP_PORT`, `PBL6_SMTP_USERNAME`, `PBL6_SMTP_PASSWORD`, `PBL6_EMAIL_FROM`, `PBL6_EMAIL_FROM_NAME`. OTP tiếp tục sử dụng `PBL6_OTP_PEPPER`. Không cần tài khoản dịch vụ email mới.

## Migration và triển khai

Chạy từ repository root, trước tiên kiểm tra migration và SQL offline:

```bash
PYTHONPATH=backend .venv/bin/python -m alembic -c backend/alembic.ini heads
PYTHONPATH=backend .venv/bin/python -m alembic -c backend/alembic.ini upgrade 20261127_0001:20261219_0002 --sql
```

Sau khi xác minh direct URL trỏ đúng database development và có quyền áp dụng migration:

```bash
PYTHONPATH=backend .venv/bin/python -m alembic -c backend/alembic.ini current
PYTHONPATH=backend .venv/bin/python -m alembic -c backend/alembic.ini upgrade head
PYTHONPATH=backend .venv/bin/python -m alembic -c backend/alembic.ini current
```

Không cần chạy lại bootstrap Admin. Nâng cấp backend trước, sau đó đồng bộ các DTO và Jetson Bridge đã thay đổi với gói cài trên Jetson. Khởi động Bridge theo README hiện tại (`bash jetson_bridge/start.sh`) khi đã được phép. Bridge cũ vẫn tương thích nhưng chưa cung cấp completion có UUID và timestamp.

Chạy local với môi trường dự án đã cài:

```bash
cd backend
../.venv/bin/python -m uvicorn app.main:app --env-file ../.env --host 127.0.0.1 --port 8000
```

```bash
cd frontend
npm run dev
```

Hoặc sử dụng Docker Compose theo README. Không đổi cấu hình vận hành robot chỉ để kiểm thử notification.

## Nghiệm thu

- Backend mock tests dùng địa chỉ example.com và SMTP mock; không gửi email thật.
- Kiểm thử email thật chỉ sau khi được phê duyệt địa chỉ nhận, trên môi trường test chỉ có Admin/Operator thử nghiệm đủ điều kiện. Kiểm tra notification xuất hiện trước trạng thái SENT, nội dung email và timestamps Asia/Ho_Chi_Minh; đối chiếu Brevo nếu UNKNOWN.
- Sau khi được phép nghiệm thu robot và bảo đảm quy trình an toàn hiện hành, đăng nhập bằng tài khoản Operator hoặc Admin, lấy quyền Auto, chọn mục tiêu hợp lệ trên map và chạy nhiệm vụ. Kiểm tra Action Result thực tế SUCCEEDED, ID mục tiêu, một notification mỗi người nhận, email, toast, badge và Event Timeline. Thử đánh dấu đọc ở cả hai nơi, refresh/reconnect. Kiểm tra nhiệm vụ hủy/thất bại/STOP không tạo GOAL_REACHED.
- Bridge giữ 64 kết quả gần nhất trong RAM; nếu Bridge restart hoặc mất kết nối đủ lâu để lịch sử bị thay thế trước khi Backend lưu, kết quả có thể mất. Khi đã lưu, thông báo và hàng đợi SMTP tồn tại qua restart Backend. Không thể đảm bảo exactly-once qua SMTP khi phản hồi nhà cung cấp bị mất.
- Thông báo được đồng bộ tức thời theo chu kỳ WebSocket, với REST fallback khi stream gián đoạn. Thao tác đọc không thay đổi trạng thái an toàn hay quyền điều khiển robot. Mọi thông báo tạm thời dùng chung một khung cố định ở góc trái dưới (phía trên sidebar), nên không che bản đồ hay nút điều khiển. Mỗi chủ đề chỉ có một thông báo, tối đa ba cái cùng lúc, tự ẩn sau 4–8 giây và luôn có nút đóng. Ngoại lệ duy nhất: STOP không tới được robot thì giữ lại cho đến khi người dùng đóng.

## Phạm vi file

| Nhóm | File |
|---|---|
| ORM và migration | `backend/app/db/models.py`, `backend/alembic/versions/20261219_0002_notifications.py` |
| Service và worker | `backend/app/services/notifications.py`, `backend/app/services/notification_runtime.py`, `backend/app/services/verification_mail.py`, `backend/app/main.py` |
| API/realtime | `backend/app/api/notifications.py`, `backend/app/websocket/telemetry.py`, `backend/app/schemas/robot.py` |
| Bridge | `pbl6-web-bridge/backend/app/schemas/robot.py`, `pbl6-web-bridge/jetson_bridge/navigation.py`, `pbl6-web-bridge/jetson_bridge/telemetry.py` |
| Frontend | `frontend/src/contexts/NotificationContext.tsx`, `frontend/src/contexts/AuthContext.tsx`, `frontend/src/services/notifications.ts`, `frontend/src/services/providers.ts`, `frontend/src/types/robot.ts`, `frontend/src/components/notifications/`, `frontend/src/components/auth/RequireAuth.tsx`, `frontend/src/layouts/AppLayout.tsx`, `frontend/src/pages/AIMonitoring.tsx`, `frontend/src/styles/index.css` |
| Tests | `backend/tests/test_database.py`, `backend/tests/test_notification_api.py`, `backend/tests/test_notification_runtime.py`, `backend/tests/test_notifications_storage.py`, `backend/tests/test_navigation_completion.py`, `frontend/src/services/notifications.test.ts`, `frontend/tests/notifications.spec.mjs`, `frontend/tests/console.spec.mjs`, `frontend/tests/hardware.spec.mjs` |

Không có thay đổi vào Hardware repository, firmware, ThingsBoard hay thông tin bí mật. Migration Cloud và triển khai Jetson cần thực hiện tại môi trường đích sau khi xác nhận cấu hình.

## Kết quả kiểm thử backend và Bridge

| Phạm vi | Kết quả | Bằng chứng / môi trường |
|---|---|---|
| Toàn bộ backend | PASS | 167 test, PostgreSQL 16 tạm loopback, mock SMTP/Bridge |
| Notification API, runtime, storage, migration, Nav2 completion sau chỉnh sửa review | PASS | 41 test, gồm PostgreSQL thực trên database test, mock SMTP và Nav2 |
| Bridge / ThingsBoard | PASS | 62 test offline |
| Migration forward/downgrade, bảo toàn user và metadata ORM | PASS | PostgreSQL test, schema disposable |
| Auth, registration, OTP, reset password, quản lý user, quyền điều khiển, STOP | PASS | Các test backend hiện có trong suite |
| Brevo gửi thật và xác nhận Gmail | NOT TESTED | SMTP chỉ được mock |
| ROS 2/Nav2 trên robot vật lý | NOT TESTED | Chỉ test với Action Result mô phỏng |

Lượt test backend đầu tiên có 3 thất bại. Hai test TTL chạy từ root đã đọc TTL 4500 ms trong cấu hình dự án, trong khi test giả định 500 ms; lượt test cô lập đặt TTL 500 ms. Lỗi thứ ba liên quan worker khởi chạy khi startup, đã điều chỉnh để bắt đầu sau chu kỳ polling đầu tiên. Lượt đầy đủ tiếp theo đạt 167/167 và kiểm tra lại các phần thay đổi sau review đạt 41/41. Starlette phát cảnh báo deprecation của TestClient/httpx.

Trong trường hợp mọi bản ghi recipient của một event đều bị xóa hoặc event không có recipient hợp lệ, hiện không có bảng ledger sự kiện riêng. Bridge còn giữ kết quả thì khi Backend restart, một tài khoản đã xác thực email trước sự kiện nhưng mới được chuyển role/status hợp lệ có thể nhận thông báo cũ. Với các event vẫn còn bản ghi, khóa theo event và unique constraint ngăn việc phát lại.

## Kết quả frontend

- `npm run build` – PASS (TypeScript và Vite).
- `npm test` – PASS, 30/30 unit test.
- `npm run test:e2e -- notifications.spec.mjs` – PASS, 1 test Playwright sử dụng API/WS giả lập. Bao gồm badge 0/1/n, toast, đóng toast không đọc, đọc một/đọc tất cả, đồng bộ Events/Header, lọc, refresh/reconnect, loại bỏ snapshot cũ và dữ liệu sai tài khoản, light/dark, kiểm tra toast không giao với nút điều khiển/bản đồ trên hai route điều khiển. Đã kiểm tra ảnh render light/dark.
- E2E browser dùng Vite local 127.0.0.1:5187 và Chrome có sẵn; các request notification/telemetry được chặn bằng fixture, không gửi mail hay lệnh robot thật.

```bash
cd frontend
npm test
npm run build
PBL6_TEST_URL=http://127.0.0.1:5187 PBL6_BROWSER_PATH=/usr/bin/google-chrome npm run test:e2e -- notifications.spec.mjs
```

Để tái lập integration PostgreSQL, dùng `PBL6_TEST_DATABASE_URL` trỏ đến database loopback có tên bắt đầu bằng `pbl6_test_`, kết hợp các test fixture tạo schema riêng. Test không được dùng URL Cloud. Đặt `PBL6_CONTROL_SENSOR_TTL_MS=500` khi chạy regression từ root để dùng TTL mặc định của các test điều khiển.

Git working tree gồm các thay đổi phạm vi mô tả bên trên. Diff đã kiểm tra bằng `git diff --check`. Không commit hoặc push.

- Playwright `hardware.spec.mjs` – PASS 3/3, giả lập telemetry/camera, các trang Dashboard, Manual, Mapping, AI, Sensors, Settings, thao tác STOP và điều khiển khóa khi mất điều kiện. Lượt đầu 2/3 do selector X (m) khớp đồng thời Initial Pose và Goal; test được giới hạn vào card Goal rồi chạy lại.
- Playwright `registration.spec.mjs password-recovery.spec.mjs auth-messages.spec.mjs` – PASS 9/9, API giả lập cho Login, Register, OTP, Forgot/Reset Password và responsive.
- Playwright `admin-users.spec.mjs auth-users.spec.mjs` – PASS 10/10 (57,3 giây), ứng dụng `backend/tests/e2e_app.py` với PostgreSQL 16 local, tài khoản thử nghiệm và SMTP stub. Đã kiểm tra login/session/logout, quản lý user/role/trạng thái, invitation/OTP, direct route, reload, shell, theme và viewport. Backend, frontend và PostgreSQL test được dừng sau khi chạy.
- Tổng Playwright: 23/23 test đã chọn PASS (13 mock UI/hardware và 10 browser integration cục bộ). Các bộ browser khác không được chạy toàn bộ; xác minh robot thật và Brevo thật vẫn NOT TESTED.

Tổng phạm vi Git tại bàn giao: 19 tệp tracked được chỉnh sửa (387 dòng thêm, 41 dòng xóa theo `git diff --numstat`) và 16 tệp mới chưa tracked, gồm migration, module, test và tài liệu.

## Tốc độ gửi email

Sự kiện mới đánh thức worker ngay (không chờ chu kỳ). Worker nhận tối đa 10 thư mỗi lượt, gửi qua một kết nối
SMTP dùng lại và ghi kết quả một lần. Mã xác minh và liên kết đặt lại mật khẩu dùng kết nối riêng, không xếp hàng
sau thông báo robot. Với độ trễ đo được (Neon us-east-1 ~270 ms, Brevo ~140 ms mỗi vòng), 4 người nhận mất ~6,5 giây
thay vì ~33 giây. Phần còn lại chủ yếu là khoảng cách tới database.
