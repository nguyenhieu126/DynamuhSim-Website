# Nhận diện số phòng (Jetson chụp ảnh → server OCR)

> **Đã tắt.** Giao diện web đã gỡ bỏ. Backend mặc định `PBL6_ROOM_RECOGNITION_ENABLED=false`: không chụp ảnh
> tại goal, không OCR, không tạo thông báo phòng, upload trả 503. Ảnh và bản ghi cũ được giữ nguyên.
> Tài liệu dưới đây chỉ áp dụng khi bật lại biến này; giao diện cũ nằm trong lịch sử git.

Khi robot tới một goal Nav2, Jetson chụp **một ảnh RGB** và đẩy lên backend qua HTTP. Toàn bộ
nhận diện số phòng (ví dụ `E2.104`) chạy trên server này; Jetson không chạy OCR. Luồng bridge
kéo dữ liệu (`PBL6_JETSON_BRIDGE_URL`), các khóa điều khiển và chế độ DEMO không thay đổi.

```text
Jetson (Nav2 SUCCEEDED) ── POST /api/robot/room-captures (bearer riêng, LAN tin cậy) ──► FastAPI
   multipart: image (JPEG) + metadata (JSON v1)                                 │ 202 ngay
                                                                                ▼
                   volume PBL6_ROOM_CAPTURE_DIR/<capture_id>.jpg + bảng room_captures (queued)
                                                                                │
                     worker 1 thread ──► tiến trình con OCR (spawn, nạp model 1 lần, timeout)
                       DBNet ONNX → lọc box → crop + CLAHE → TrOCR (1 batch) → lọc tên phòng
                                                                                │
                   room_captures: done/error + reads, timings_ms, model_version
                   notifications: ROOM_RECOGNIZED | ROOM_UNVERIFIED (event_id ROOM_CAPTURE:<id>)
                                                                                ▼
           Website: panel "Nhận diện phòng" (/mapping-navigation) + lịch sử (/ai-monitoring)
```

## 1. Model

```text
models/room_ocr/
├── ch_PP-OCRv4_det_infer.onnx   # DBNet text detection (PP-OCRv4 mobile)
└── trocr-base-str/              # microsoft/trocr-base-str (config, weights, tokenizer)
```

- `models/` bị `.gitignore` và `backend/.dockerignore` loại trừ. Model **không** được copy vào image;
  Compose mount read-only `./models/room_ocr:/models/room_ocr:ro`. Đường dẫn: `PBL6_ROOM_OCR_MODEL_DIR`
  (mặc định khi chạy local từ `backend/`: `../models/room_ocr`).
- Model nạp một lần, lazy, trong tiến trình con khi có ảnh đầu tiên, hoặc ngay sau khởi động nếu
  `PBL6_ROOM_OCR_PRELOAD=true`. Luôn `local_files_only=True` và `HF_HUB_OFFLINE=1`: không tải gì từ
  Hugging Face lúc chạy.
- Transformers mới từ chối `pytorch_model.bin` khi torch < 2.6. Khi đó chuyển một lần (trên máy có
  torch ≥ 2.6, thư mục model phải ghi được):

  ```bash
  cd backend
  ../.venv/bin/python -m app.services.room_recognition convert-safetensors --model-dir ../models/room_ocr
  ```

  Lệnh gọi `VisionEncoderDecoderModel.from_pretrained(...).save_pretrained(dir, safe_serialization=True)`
  và tạo `trocr-base-str/model.safetensors`; engine tự ưu tiên file này.
- Thử pipeline trên một ảnh, không cần backend/DB:

  ```bash
  cd backend
  ../.venv/bin/python -m app.services.room_recognition recognize room_109.jpg --model-dir ../models/room_ocr --expected E2.109
  ```

## 2. Dependency

| File | Nội dung | Khi nào cần |
| --- | --- | --- |
| `backend/requirements.txt` | FastAPI, SQLAlchemy… | Dùng chung **byte-for-byte** với `pbl6-web-bridge/backend/requirements.txt` (có test kiểm tra), nên không thêm gói web vào đây |
| `backend/requirements-server.txt` | `-r requirements.txt` + `python-multipart`, `pillow` | Backend web (Docker, `run.sh --backend`, `requirements-dev.txt`) |
| `backend/requirements-ocr.txt` | torch, numpy, opencv-python-headless, onnxruntime, transformers, tokenizers, safetensors, pillow | Chỉ khi muốn chạy OCR |

Server không có GPU: cài torch bản CPU trước, rồi phần còn lại:

```bash
.venv/bin/python -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.16.0
.venv/bin/python -m pip install -r backend/requirements-ocr.txt
```

Docker: image backend mặc định **không** có stack OCR (`INSTALL_OCR=false`). Đặt
`PBL6_BACKEND_INSTALL_OCR=true` trong `.env` rồi `./run.sh --build` để build image có OCR CPU (nặng
thêm vài GB). Khi thiếu dependency hoặc thiếu model, endpoint **vẫn nhận và lưu ảnh**; bản ghi chuyển
`status=error` với thông báo rõ ràng ("OCR dependencies are not installed…" / "OCR model files are
missing…"). Sau khi cài xong, dùng nút **Chạy lại** (hoặc API reprocess) cho các ảnh đó.

Đo trên laptop CPU: DBNet ~160 ms; TrOCR fp32 ~1,4–1,9 s cho một batch nhỏ; nạp model ~5 s lần đầu.
Mỗi goal chỉ có một ảnh nên CPU là đủ. Có CUDA thì TrOCR chạy fp16 (`PBL6_ROOM_OCR_DEVICE=auto|cpu|cuda`).

## 3. Hợp đồng Jetson → backend (schema v1)

```text
POST /api/robot/room-captures
Authorization: Bearer <PBL6_ROOM_CAPTURE_TOKEN>     # >= 32 ký tự, khác token bridge
Idempotency-Key: <capture_id>
Content-Type: multipart/form-data
  image     file "capture.jpg", image/jpeg
  metadata  JSON (UTF-8); field hoặc file đều được
```

| Trường | Quy tắc |
| --- | --- |
| `schema_version` | Phải là `1`, khác thì 422 |
| `capture_id` | `^(manual-)?[0-9a-f]{32}$`; khóa idempotency, tên file, PK bản ghi; validate trước khi dùng làm đường dẫn |
| `trigger` | `nav_goal_succeeded` hoặc `manual`; `manual` thì `goal_id` phải `null` |
| `goal_id` | 32 hex, trùng `goalId` của `NavigationCompletion` / `GOAL_REACHED` |
| `captured_at` | ISO-8601 **có múi giờ** |
| `robot_pose`, `map`, `goal_succeeded_at`, `expected_room`, `image` | Có thể `null` |
| `expected_room` | Phòng gần nhất đánh dấu trên Jetson: chỉ là **gợi ý** để so khớp, không phải nhãn đúng |
| Trường lạ | Bỏ qua (Jetson được thêm trường mới mà không hỏng upload) |

| Phản hồi | Khi nào | Jetson xử lý |
| --- | --- | --- |
| **202** `{"capture_id","status":"queued"}` | Đã lưu file + bản ghi; OCR chạy sau, không chờ | Thành công |
| **409** | `capture_id` đã tồn tại (hoặc đang được lưu song song); không xử lý lại, không tạo bản ghi thứ hai | Thành công |
| **400** | Thiếu `Idempotency-Key` hoặc khác `metadata.capture_id`; multipart hỏng | Bỏ vào `failed/` |
| **401** | Thiếu/sai bearer | `failed/` |
| **403** | IP không thuộc `PBL6_ROOM_CAPTURE_TRUSTED_NETWORKS`, hoặc request đi qua proxy không tin cậy | `failed/` |
| **413** | Request > `PBL6_ROOM_CAPTURE_MAX_BYTES` (mặc định 8 MiB), kiểm tra cả khi không có Content-Length | `failed/` |
| **415** | Không phải multipart; ảnh không phải JPEG thật (magic bytes + giải mã đầy đủ); ảnh > 4096×4096 | `failed/` |
| **422** | Metadata sai schema | `failed/` |
| **503** | Token server chưa cấu hình (rỗng/< 32 ký tự, log cảnh báo một lần); DB hoặc đĩa tạm thời lỗi | Thử lại / outbox |

Token so sánh bằng `hmac.compare_digest`, không bao giờ được log hay trả về. Endpoint không dùng cookie
hay CSRF của người dùng. Ảnh được ghi file tạm, `fsync`, rồi `os.replace`; DB chỉ lưu đường dẫn tương đối.

### Thử bằng curl (giả lập Jetson, không cần robot)

```bash
export PBL6_ROOM_CAPTURE_TOKEN='<giá trị trong .env>'
curl -i -X POST http://127.0.0.1:8000/api/robot/room-captures \
  -H "Authorization: Bearer $PBL6_ROOM_CAPTURE_TOKEN" \
  -H "Idempotency-Key: 31293fc4e29b4691972432a4af332254" \
  -F 'metadata={"schema_version":1,"capture_id":"31293fc4e29b4691972432a4af332254","trigger":"nav_goal_succeeded","goal_id":"31293fc4e29b4691972432a4af332254","robot_name":"PBL6-01","captured_at":"2026-12-20T06:39:44.295Z","goal_succeeded_at":"2026-12-20T06:39:43.163Z","image":{"width":640,"height":480,"encoding":"jpeg","frame_id":"camera_color_optical_frame"},"robot_pose":{"frame_id":"map","x":2.0,"y":2.25,"yaw":1.5708},"map":"corridor_new.yaml","expected_room":{"name":"E2.104","distance_m":0.05}};type=application/json' \
  -F 'image=@room_109.jpg;type=image/jpeg'
```

Gửi lại đúng lệnh trên → `409`. Đổi `capture_id` (và `Idempotency-Key`) sang 32 hex khác để gửi ảnh mới.
Kết quả xem trên website hoặc `GET /api/robot/room-captures` (cần đăng nhập).

## 4. Pipeline nhận diện (`backend/app/services/room_recognition.py`)

1. **DBNet ONNX** (onnxruntime, tham số RapidOCR): resize `limit_type=min`, `limit_side_len=736`, bội số 32;
   chuẩn hóa BGR/255, mean (0.485, 0.456, 0.406), std (0.229, 0.224, 0.225); prob > 0.3, dilate 2×2,
   `findContours`, `minAreaRect`; box score (trung bình prob trong polygon) ≥ 0.5; unclip ratio 1.6
   (`d = area·1.6/perimeter` mỗi cạnh) rồi scale về ảnh gốc.
2. Lọc box: cao ≥ 8 px, rộng/cao 1,2–15; giữ tối đa 6 box score cao nhất.
3. Crop theo trục, nới 20 % kích thước box mỗi phía (tối thiểu 4 px), CLAHE kênh Y (clip 2.5, tile 4×4).
   Không phóng to 4×: processor TrOCR luôn resize 384×384.
4. **TrOCR** `trocr-base-str`: mọi crop trong **một batch**; `generate(max_new_tokens=12, num_beams=1)`;
   confidence = `exp(mean log-prob)` của các token tới EOS (`compute_transition_scores`). fp16 nếu CUDA.
5. **Lọc tên phòng** (`normalize_room`, hàm thuần, có test bảng): viết hoa, bỏ khoảng trắng, `, : ; - _ ·`
   → `.`, chỉ giữ `[A-Z0-9.]`. Không khớp `PBL6_ROOM_PATTERN` thì dựng lại `<chữ><số>.<3 số>` và sửa
   nhầm lẫn theo vị trí (số: O/Q/D/U→0, I/L/J/T→1, Z→2, S→5, B→8, G→6, A→4; chữ: 3→E, 0→O, 1→I, 5→S,
   8→B, 6→G, 2→Z, 4→A). Chỉ chèn lại dấu chấm vẫn là đọc đúng; đã thay ký tự thì `corrected`.
   Có `PBL6_ROOM_ALLOWED` thì chỉ nhận phòng trong danh sách, kéo về phòng gần nhất khi sai **đúng một**
   ký tự và chỉ có một ứng viên (`corrected`); mơ hồ hoặc xa hơn thì loại.

   | OCR đọc | Kết quả |
   | --- | --- |
   | `E2.104`, `E2104`, `E2-104` | `E2.104`, đúng |
   | `E2.1O4`, `32.104` | `E2.104`, đã sửa ký tự |
   | `F2.104` (có whitelist) | `E2.104`, đã sửa ký tự |
   | `109`, `EXIT`, `E2.04`, `E2.10` | loại |

6. **Kết luận một ảnh** (bảo thủ, không có bỏ phiếu nhiều frame):
   `recognized` = đúng một room id, có lần đọc không sửa ký tự với confidence ≥ `PBL6_ROOM_MIN_CONFIDENCE`
   (0,7); `uncertain` = chỉ có kết quả đã sửa, confidence thấp, hoặc nhiều room id khác nhau;
   `not_found` = không có room id hợp lệ. `match`: `match` / `mismatch` / `no_expected` (không có gợi ý);
   `null` khi có gợi ý nhưng không đọc được phòng nào.
7. Worker: một thread đọc hàng đợi tuần tự, gọi **tiến trình con** (spawn) giữ model. Quá
   `PBL6_ROOM_OCR_TIMEOUT_S` (mặc định 120 s, gồm cả lần nạp model đầu) thì tiến trình con bị kill,
   bản ghi `error`, lần sau tự khởi động lại. Mọi lỗi ghi `status=error` + `error_message`; worker không
   chết. Sau khởi động ~2 s, worker quét DB và xử lý lại bản ghi `queued`/`processing`. Lưu `timings_ms`
   (`det`, `rec`, `total`, `load` khi vừa nạp model, `worker_total`) và `model_version`.
8. Ảnh annotate (`?annotated=true`): khung vàng là vùng chữ, nhãn xanh là tên phòng hợp lệ, đỏ là bị loại,
   `*` là đã sửa ký tự. Tạo khi được yêu cầu, cache cạnh ảnh gốc, xóa khi xử lý lại.

## 5. Lưu trữ, thông báo, API đọc

- Bảng `room_captures` (migration `20261220_0003`, sau `20261219_0002`); xem [DATABASE.md](../backend/DATABASE.md).
  Ảnh nằm trên volume `room-captures` (`/app/data/room_captures`), không lưu trong DB.
- Lưu giữ `PBL6_ROOM_CAPTURE_RETENTION_DAYS` (30; `0` = tắt): mỗi giờ worker xóa cả file lẫn bản ghi cũ
  hơn hạn (trừ bản ghi đang xử lý) và file tạm mồ côi.
- Thông báo: `ROOM_RECOGNIZED` (SUCCESS, "Robot đã tới phòng E2.104") khi `recognized` và `match`/`no_expected`;
  `ROOM_UNVERIFIED` (WARNING) khi `uncertain`, `not_found` hoặc `mismatch`, kèm phòng kỳ vọng. Lỗi OCR
  (`status=error`) không tạo thông báo. `event_id = ROOM_CAPTURE:<capture_id>` nên xử lý lại không gửi
  lại. Metadata có `capture_id`, `goal_id`, `room_id`, `expected_room`, `confidence`; UI gắn phòng vào
  thông báo `GOAL_REACHED` cùng `goal_id`. Dùng chung cơ chế realtime (WS) và hàng đợi email.
  Email mặc định **tắt** cho cả hai loại (`PBL6_ROOM_NOTIFICATION_EMAIL=none`); `unverified` chỉ gửi
  `ROOM_UNVERIFIED`; `all` gửi cả hai.

| Endpoint (cookie session) | Quyền |
| --- | --- |
| `GET /api/robot/room-captures?limit=&before=&goal_id=` | `VIEW_DATA`; `before` = `capture_id` cuối trang trước, trả `next_before` |
| `GET /api/robot/room-captures/{capture_id}` | `VIEW_DATA`; có `reads` (box, text thô, kết quả lọc, confidence) |
| `GET /api/robot/room-captures/{capture_id}/image?annotated=true\|false` | `VIEW_DATA`; `image/jpeg`, `Cache-Control: private` |
| `POST /api/robot/room-captures/{capture_id}/reprocess` | `OPERATE_ROBOT` + Origin tin cậy; dùng sau khi đổi pattern/whitelist hoặc cài OCR |
| `DELETE /api/robot/room-captures/{capture_id}` | `MANAGE_USERS` (Admin) + Origin tin cậy |

Không trả `image_path` hay đường dẫn server cho client.

## 6. Mạng: Jetson gọi tới backend

Backend mặc định chỉ bind `127.0.0.1:8000`; `compose.yaml` **không** đổi mặc định này. Cách được chọn
và kiểm chứng là **(a) bind backend lên IP LAN của PC, firewall chỉ mở cho Jetson**:

```dotenv
# .env gốc trên PC (ví dụ PC 192.168.1.10, Jetson 192.168.1.20)
BACKEND_BIND_HOST=192.168.1.10
PBL6_ROOM_CAPTURE_TOKEN=<python3 -c "import secrets; print(secrets.token_urlsafe(32))">
PBL6_ROOM_CAPTURE_TRUSTED_NETWORKS=192.168.1.20/32
```

```bash
sudo ufw allow from 192.168.1.20 to any port 8000 proto tcp   # chỉ Jetson
./run.sh --recreate
```

Với cấu hình Docker mặc định (iptables), cổng publish giữ IP nguồn của máy LAN nên kiểm tra mạng tin cậy thấy đúng IP Jetson; kiểm tra lại nếu bạn dùng userland-proxy hoặc NAT khác. Request có
`X-Forwarded-For`/`X-Real-IP` từ peer không nằm trong `PBL6_ROOM_CAPTURE_TRUSTED_PROXIES` bị 403, để proxy
trong mạng Docker riêng không làm mọi client trông như "nội bộ".

(b) Đi qua Nginx của frontend (cổng 8080) cũng được: `nginx.conf` đã có `location = /api/robot/room-captures`
với `client_max_body_size 10m` và ghi đè `X-Forwarded-For $remote_addr`. Khi đó đặt
`PBL6_ROOM_CAPTURE_TRUSTED_PROXIES=172.16.0.0/12` (mạng Docker của Nginx), `FRONTEND_BIND_HOST` là IP LAN
và URL Jetson dùng cổng 8080. Cách này chưa được thử với Jetson thật.

Phía Jetson (không cần sửa code): URL `http://<IP_LAN_PC>:8000/api/robot/room-captures`, token đặt ở
`~/.dynamuhsim/room_capture.token` (quyền 600), trùng `PBL6_ROOM_CAPTURE_TOKEN`.

## 7. Website

- `/mapping-navigation`: card **Nhận diện phòng** cạnh khu vực goal: ảnh mới nhất (click để xem ảnh annotate
  và bảng các vùng chữ), phòng nhận diện, confidence, phòng kỳ vọng, badge `Khớp` / `Không khớp` /
  `Không chắc chắn` / `Không thấy biển` (/ `Đã nhận diện` khi không có gợi ý, `Lỗi nhận diện`), thời gian
  chụp, `goal_id` rút gọn, trạng thái `Đang xử lý…`.
- `/ai-monitoring#room-history`: lịch sử phân trang, nút **Chạy lại** (Operator/Admin) và **Xóa** (Admin).
- Cập nhật realtime: mỗi khi luồng thông báo WS thay đổi, panel tải lại; khi panel đang mở thì poll
  2,5 s lúc ảnh đang xử lý, 10 s lúc rảnh. Payload được kiểm tra schema runtime (`parseRoomCapture`).
- DEMO: không gọi API, hiển thị 4 kết quả minh họa có nhãn "DEMO · dữ liệu và ảnh minh họa". LIVE chưa có
  dữ liệu: trạng thái rỗng, không bịa kết quả.

## 8. Kiểm thử

```bash
cd backend
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONPATH=.:..:../../DynamuhSim-Hardware/ros2/dynamuhsim_navigation \
  ../.venv/bin/python -m pytest tests/test_room_recognition.py tests/test_room_captures.py -q
cd ../frontend
npm test -- roomCaptures
PBL6_TEST_URL=http://127.0.0.1:5187 PBL6_BROWSER_PATH=/usr/bin/google-chrome npm run test:e2e -- room-recognition.spec.mjs
```

`test_room_recognition.py::test_real_models_read_a_synthetic_blue_room_sign` chạy model thật trên ảnh
tổng hợp (biển xanh, chữ trắng "E2.104", 640×480) và tự skip nếu thiếu `models/room_ocr` hoặc dependency.
Test migration nằm trong `test_database.py` và cần `PBL6_TEST_DATABASE_URL` (PostgreSQL loopback `pbl6_test_*`).

**Chưa kiểm chứng trên robot thật:** ảnh từ camera RealSense thật (ánh sáng, góc nhìn, mờ chuyển động),
độ chính xác trên biển phòng thật của tòa E2, upload từ Jetson qua LAN/firewall thật, outbox/retry của
Jetson, và cách (b) qua Nginx.
