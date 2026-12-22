# Báo cáo độ tin cậy kết nối Website ↔ Jetson (PBL6)

Phạm vi: nhánh `feat/refactor-website` (repo Website) và `feat/refactor-hardware` (repo Hardware).
Ngoài phạm vi theo yêu cầu: OCR, nhận diện/xác minh số phòng, room capture.
Ngày đo: 2026-12-22. Tất cả số liệu dưới đây đo trên laptop dev (x86) bằng công cụ trong repo; **chưa đo trên Jetson thật và hotspot thật** — xem mục 7 "NOT TESTED".

Hướng dẫn xử lý sự cố: [`NETWORK_TROUBLESHOOTING.md`](NETWORK_TROUBLESHOOTING.md).

---

## 1. Kiến trúc

### 1.1 Trước khi sửa

```
Browser ──WS /ws/telemetry (0.5 s, FULL map+keepout+costmap mỗi frame, build trên event loop)──┐
   │  HTTP heartbeat 120 ms (manual) / 350 ms (auto)                                       │
   ▼                                                                                        │
Backend FastAPI (laptop)                                                                    │
   ├─ poll loop ── asyncio.to_thread (executor mặc định, dùng chung) ──► GET /snapshot ─────┤
   │      lỗi 1 lần ⇒ latest=None ⇒ source="unavailable" ⇒ UI halt()/release/STOP/cancel Nav2
   │      backoff 0.5→8 s
   ├─ control/STOP ── asyncio.to_thread (CHUNG executor với poll + 21 heartbeat in-flight)
   └─ HTTP keep-alive: POST bị gửi lại khi RemoteDisconnected/Reset ⇒ trùng sequence/goal
                │  Wi-Fi hotspot 2.4 GHz
                ▼
Jetson bridge (uvicorn + rclpy cùng process, chung GIL với CommandOwner)
   ├─ /snapshot: model_dump toàn bộ (≈566 KB JSON / 34 KB gzip mỗi poll, 9–21 ms CPU)
   ├─ camera: encode RGB+Depth 15 FPS liên tục kể cả khi không ai xem
   ├─ /control/stop chạy trong threadpool chung của anyio
   └─ ROS 2 Jazzy, ROS_AUTOMATIC_DISCOVERY_RANGE không đặt (mặc định SUBNET ⇒ DDS ra Wi-Fi)
                │  serial (micro-ROS agent)
                ▼
             ESP32 (motor, IMU, encoder)
```

### 1.2 Sau khi sửa

```
Browser ──WS /ws/telemetry?grids=delta (2 Hz NORMAL / 1 Hz LOW_BANDWIDTH, grid chỉ gửi khi đổi version)
   │  watchdog im lặng 6 s ⇒ reconnect (backoff 0.5–8 s, jitter 0.5–1.5×)
   │  LinkState: CONNECTING / CONNECTED / DEGRADED / RECONNECTING / OFFLINE (badge trên header)
   ▼
Backend FastAPI
   ├─ POLL executor (1)    ─► GET /snapshot + X-PBL6-Grid-Have ⇒ delta (≈7 KB gzip)
   │      lỗi ⇒ giữ bản cuối, link=DEGRADED (connected=false + tuổi dữ liệu); ≥3 s ⇒ OFFLINE
   │      backoff ≤2 s + jitter; phát hiện bridge restart (bootId), out-of-order (sequence), clock skew
   ├─ CONTROL executor (6) ─► heartbeat/command/claim/goal + X-Request-ID; ≤4 in-flight, dư thì bỏ frame
   │                          không-zero (zero/STOP không bao giờ bị bỏ)
   ├─ SAFETY executor (3)  ─► STOP / release / watchdog — không bao giờ xếp hàng sau poll/camera
   │      STOP: thử lại tối đa 3 lần trong 2.5 s, trả {delivered, attempts}
   ├─ retry chỉ khi socket keep-alive cũ chết VÀ request replay-safe (GET hoặc có X-Request-ID)
   └─ GET /api/robot/link: link, profile, RTT p95, tỉ lệ lỗi, counters, camera, inflight
                │  Wi-Fi hotspot
                ▼
Jetson bridge
   ├─ /snapshot delta theo content-hash grid (blake2b), số thực LiDAR/path làm tròn mm
   ├─ IdempotencyCache: cùng X-Request-ID ⇒ trả lại kết quả cũ, KHÔNG thực thi lại
   ├─ /control/stop, /navigation/cancel: executor riêng 2 luồng
   ├─ camera on-demand: chỉ encode khi có người đọc trong 3 s; profile NORMAL/LOW_BANDWIDTH
   ├─ /health có bootId + đồng hồ; /metrics (auth) cho chẩn đoán
   └─ ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST (mặc định, có thể ghi đè trong .env)
                │  serial — không đổi
                ▼
             ESP32 — dead-man Arbiter 1.0 s, mux 0.35 s, Collision Monitor: KHÔNG đổi
```

---

## 2. Nguyên nhân gốc đã xác minh

Mỗi mục có bằng chứng trong code **và** được tái hiện bằng `pbl6-web-bridge/tools/fault_soak.py` (bridge uvicorn thật + proxy TCP gây lỗi) hoặc `bench_payload.py` (map thật `room.pgm` của Hardware).

| # | Nguyên nhân | Bằng chứng | Hệ quả quan sát |
|---|---|---|---|
| R1 | Backend xoá `latest` sau **một** lần poll lỗi | `providers.py` cũ dòng 157 `self.latest = None` | Snapshot `source="unavailable"` ⇒ frontend `halt()` (RobotContext.tsx dòng 141–146): release lease, STOP, cancel Nav2, xoá UI. Mất 2 s mạng ⇒ 1 lần OFFLINE trong khi robot vẫn chạy. Đây là triệu chứng "website báo mất kết nối dù robot vẫn chạy". |
| R2 | Mỗi poll gửi **toàn bộ** map + keepout + costmap + LiDAR/path độ chính xác đầy đủ | `service.py` cũ dòng 257 `state.snapshot().model_dump()` | 566 KB JSON / 33.9 KB gzip mỗi poll ⇒ 678 kbit/s ở 2.5 Hz, 1085 kbit/s ở 4 Hz trên hotspot 2.4 GHz. Bridge tốn 9–21 ms CPU/poll trong **cùng process (GIL)** với CommandOwner. Backend validate 10–13 ms; frame WS 763 KB build 32–44 ms **trên event loop** cho mỗi browser. |
| R3 | Backoff tới 8 s | `providers.py` cũ dòng 160 | Mất mạng 60 s ⇒ dữ liệu quay lại sau **8.4 s** dù link đã có. |
| R4 | POST bị gửi lại khi `RemoteDisconnected`/`BrokenPipe`/`ConnectionReset`, kể cả trên kết nối mới | `providers.py` cũ dòng 80 | Heartbeat/command trùng ⇒ Arbiter `Sequence must increase` ⇒ `stop()` + mất lease. Goal trùng ⇒ 423 trong khi goal đang chạy. |
| R5 | STOP, heartbeat, poll, camera dùng **chung** executor | `api/control.py` cũ dòng 81, `routes.py` dòng 47, `main.py` dòng 49; bridge `stop()` dòng 278 đồng bộ trong threadpool anyio | Tới ~21 heartbeat in-flight (mỗi cái chặn tới timeout 1.2 s) làm STOP phải xếp hàng. Đo: STOP ở 1 Mbps + 2 camera 348 ms. |
| R6 | Camera encode 15 FPS × 2 kênh liên tục, kể cả khi không ai xem; relay chỉ dùng 5 FPS | `camera.py` cũ dòng 9 | CPU Jetson và GIL bị chiếm vô ích; ~2/3 frame encode xong bị bỏ. |
| R7 | `start_web_nav.sh` / `start_web_robot.sh` (Hardware) không đặt `ROS_AUTOMATIC_DISCOVERY_RANGE` | so với `start_social_demo.sh` và docs đã dùng LOCALHOST | Jazzy mặc định SUBNET ⇒ DDS multicast/discovery có thể đi ra hotspot. **Chỉ là hardening**: chưa đo trên hotspot thật để chứng minh nó gây rớt. |

## 3. Giả thuyết CHƯA xác minh

| Giả thuyết | Dấu hiệu | Cách kiểm |
|---|---|---|
| Wi-Fi power-save trên Jetson gây spike 100–300 ms / rớt AP | Power-save đang **ON** trên laptop (diag_jetson.sh chạy thử) | `diag_jetson.sh` → `WIFI_POWER_SAVE_ON`; tắt thử theo TROUBLESHOOTING §3 |
| Hotspot đổi IP DHCP của Jetson | `.env` bridge đang bind `192.168.1.7` nhưng máy hiện có `192.168.1.8` | `diag_jetson.sh` → `BRIDGE_IP_CHANGED`; `diag_link.py` TCP fail |
| DDS ra Wi-Fi làm nghẽn hotspot | Jazzy mặc định SUBNET | `diag_jetson.sh` → `DDS_ON_WIFI` (chỉ khi có process ROS) |
| Jetson throttle nhiệt / thiếu nguồn | — | `diag_jetson.sh` (thermal zones, tegrastats) |
| Lệch đồng hồ > 5 s giữa laptop và Jetson | — | `diag_link.py` → `clock_skew_ms` |
| Hotspot client isolation (điện thoại chặn client↔client) | — | `diag_link.py`: ICMP + TCP fail dù cùng subnet |

---

## 4. Bảng lỗi

Dòng "cũ" tham chiếu HEAD `1df9d25`-tương ứng của repo Website trước khi sửa; dòng "mới" là vị trí fix hiện tại.

| Mức | File (dòng cũ → mới) | Nguyên nhân | Hệ quả | Cách sửa |
|---|---|---|---|---|
| **Critical** | `backend/app/services/providers.py` 157 → `poll()` 314, `snapshot()` 418 | `latest=None` sau 1 lỗi | False OFFLINE ⇒ UI halt/release/STOP | Giữ bản cuối; `bridge.link`=DEGRADED, `connected=false`, `error` ghi tuổi dữ liệu; OFFLINE khi tuổi ≥ `PBL6_BRIDGE_STALE_AFTER_S` (3 s). Sensor vẫn được "già hoá" theo thời gian ⇒ `controlVerified` tự rơi theo TTL như cũ. |
| **Critical (safety)** | `providers.py` 80 → `_keepalive_request` 185 | Replay POST trên mọi lỗi kết nối | Trùng sequence ⇒ STOP/mất lease; goal trùng | Retry chỉ 1 lần, chỉ khi socket keep-alive **được tái sử dụng** và request replay-safe (GET hoặc có `X-Request-ID`). Bridge `IdempotencyCache` (service.py 114, `once()` 419) trả lại kết quả cũ ⇒ không thực thi hai lần. STOP **không** dedup (luôn thực thi). |
| **High (safety)** | `api/control.py` 81, `routes.py` 47, `main.py` 49 → `services/network.py` | Executor dùng chung | STOP bị kẹt sau heartbeat/poll | `SAFETY`(3)/`CONTROL`(6)/`POLL`(1) riêng. STOP/release/watchdog/shutdown chạy trên SAFETY. |
| **High (safety)** | bridge `service.py` 278 → 493 | `/control/stop` đồng bộ trong threadpool chung | STOP chờ sau serialize snapshot | `async` + `stop_executor` riêng (2 luồng) cho `/control/stop` và `/navigation/cancel`. |
| **High** | bridge `service.py` 257 → `serialize_snapshot` 87; `telemetry.py` | Gửi full grid mỗi poll | 678 kbit/s, GIL bị chiếm 9–21 ms | Delta theo version grid (`X-PBL6-Grid-Have`, `gridVersions`), làm tròn mm cho LiDAR/path. Client cũ (không header) vẫn nhận format cũ y hệt (không có field mới). |
| **High** | `backend/app/websocket/telemetry.py` 46–61 → `encode_frame` 18 | Frame 763 KB build trên event loop / browser | Event loop chặn 32–44 ms × số browser | `?grids=delta` theo từng socket; build trong threadpool; `send_text`. |
| **Medium** | `providers.py` 160 | Backoff 8 s | Phục hồi chậm 8 s | Trần `PBL6_BRIDGE_MAX_BACKOFF_S`=2 s + jitter 0.8–1.2. |
| **Medium** | `backend/app/services/control.py` → 147 | Không giới hạn heartbeat in-flight | Chồng request trên link chậm | ≤ `max_inflight_control` (4); frame không-zero vượt ngưỡng trả `superseded/congested` (không đổi state, không gửi). Zero/STOP luôn đi. |
| **Medium** | `providers.py` → `stop()` 489 | STOP 1 lần, không biết có tới không | Không phân biệt "server nhận STOP" và "đã gửi tới robot" | Thử lại tối đa 3 lần/2.5 s, trả `delivered` + `attempts`. "Motor đã dừng" vẫn chỉ xác nhận được qua telemetry odom/encoder (`status.moving`) — không giả định. |
| **Medium** | bridge `camera.py` 9 → `PROFILES` 13, `run()` 134 | Encode 15 FPS liên tục | CPU/GIL Jetson | On-demand (`PBL6_CAMERA_IDLE_S`=3), profile NORMAL 6 FPS 480×360 q70 / LOW_BANDWIDTH 3 FPS 320×240 q55. Health camera vẫn cập nhật từ header CDR khi idle (không giả dữ liệu). |
| **Medium** | `frontend/src/services/providers.ts` 223/231 → `reconnectDelay` 183, watchdog 228 | WS mở nhưng im lặng không bị phát hiện; reconnect đồng loạt; 1008 bị coi là unauthorized | Treo UI; bão reconnect; logout nhầm | Watchdog 6 s đóng socket (4000); jitter; 1008 retry (401 thật vẫn được HTTP fetch báo). Guard socket cũ. |
| **Low** | `backend/app/api/control.py` 177 | `/api/camera/{channel}` gọi bridge trực tiếp mỗi request | Nhân băng thông camera theo số tab | Đi qua `CameraRelay` (rate limit, chia sẻ frame). |
| **Low** | Hardware `start_web_nav.sh`, `start_web_robot.sh` | Không đặt discovery range | DDS có thể ra Wi-Fi | `export ROS_AUTOMATIC_DISCOVERY_RANGE="${ROS_AUTOMATIC_DISCOVERY_RANGE:-LOCALHOST}"`; tương tự `jetson_bridge/start.sh`. |
| Info | — | Không có quan sát link | Không chẩn đoán được | `/api/robot/link`, bridge `/metrics`, `scripts/diag_link.py`, `jetson_bridge/diag_jetson.sh`. |

### Các bảo đảm an toàn (giữ nguyên hoặc chặt hơn)

- **Không replay lệnh vận tốc cũ**: backend/frontend không có hàng đợi lệnh; sequence mới mỗi frame; retry chỉ cho cùng request id và bridge trả kết quả cũ thay vì thực thi lại.
- **Lệnh hết hạn**: Arbiter Jetson (`arbiter.py` `output()` dòng 116) dừng khi quá `command_timeout_s` 1.0 s và `stop()` xoá lease ⇒ token cũ bị từ chối (`Invalid or expired ownership`). **Không đổi** timeout/lease.
- **Không tự cấp lại quyền**: backend không bao giờ tự claim; sau khi lease mất, frontend nhận `ownership` khác ⇒ `halt()` như cũ; người dùng phải acquire lại.
- **Goal không thực thi 2 lần**: `X-Request-ID` + IdempotencyCache (30 s, 512 mục).
- **STOP ưu tiên cao nhất**: executor riêng ở cả backend và bridge; không bao giờ bị shed; camera chạy pool riêng.
- Collision Monitor, velocity limits, interlock: **không đụng tới**.
- DEGRADED không tắt fail-safe: heartbeat không tới Jetson ⇒ dead-man 1 s dừng robot; sau 3 s UI chuyển OFFLINE ⇒ `halt()` như trước.

---

## 5. Thay đổi hợp đồng giao tiếp (producer ↔ consumer đồng bộ)

| Hợp đồng | Producer | Consumer | Tương thích ngược |
|---|---|---|---|
| `X-PBL6-Grid-Have: map=<v>,keepoutMap=<v>,costmap=<v>` hoặc `none` | backend `JetsonRosProvider.request` | bridge `/snapshot` | Không có header ⇒ bridge trả format cũ, không có field mới |
| `Snapshot.gridVersions`, `BridgeInfo.{bootId,sequence,link,lastContactAgeMs,rttMs,clockSkewMs,sourceTimestamp,profile}` | bridge + backend | backend + frontend (`types/robot.ts`) | Tất cả optional; schema 2 bản (`backend/app/schemas/robot.py`, `pbl6-web-bridge/backend/app/schemas/robot.py`) giống hệt (có test) |
| `X-Request-ID` (8–64 ký tự `[A-Za-z0-9_-]`) cho claim/command/heartbeat/goal/initialpose | backend | bridge | Không có header ⇒ xử lý như cũ |
| WS `?grids=delta` | frontend | backend | Không có ⇒ full grid mỗi frame như cũ |
| `GET /metrics` (bridge, cần token), `GET /api/robot/link` (backend, cần đăng nhập) | — | diag scripts / người vận hành | Mới |

Thứ tự deploy an toàn: **bridge trước** (hiểu cả hai format) → backend → frontend. Backend mới + bridge cũ: bridge bỏ qua header, trả full ⇒ vẫn chạy (không có delta).

---

## 6. File đã thay đổi

### Website (`feat/refactor-website`)

| File | Thay đổi |
|---|---|
| `backend/app/services/providers.py` | Link state, giữ bản cuối, backoff trần, retry an toàn, grid merge, skew/restart/out-of-order, STOP retry, pool tách theo loại request, metrics |
| `backend/app/services/network.py` (mới) | Executors SAFETY/CONTROL/POLL, profile NORMAL/LOW_BANDWIDTH/AUTO (hysteresis 15 s) |
| `backend/app/services/control.py` | Giới hạn in-flight, đếm congestion |
| `backend/app/services/camera.py` | Period động theo profile, stats |
| `backend/app/api/control.py`, `backend/app/api/routes.py` | Executor riêng, `/api/robot/link`, camera HTTP qua relay |
| `backend/app/main.py` | Wiring profile/executor, poll loop chống crash |
| `backend/app/websocket/telemetry.py` | Delta grid theo socket, encode ngoài event loop, ack camera 4 s |
| `backend/app/core/config.py` | Biến cấu hình mới (mục 9) |
| `backend/app/schemas/robot.py`, `pbl6-web-bridge/backend/app/schemas/robot.py` | Field optional mới |
| `pbl6-web-bridge/jetson_bridge/service.py` | Delta snapshot, idempotency, STOP executor, `/metrics`, `/health` có bootId |
| `pbl6-web-bridge/jetson_bridge/telemetry.py` | Version grid, làm tròn mm |
| `pbl6-web-bridge/jetson_bridge/camera.py` | On-demand, profile |
| `pbl6-web-bridge/jetson_bridge/start.sh`, `.env.example` | DDS LOCALHOST, profile |
| `pbl6-web-bridge/jetson_bridge/diag_jetson.sh` (mới) | Chẩn đoán phía Jetson (chỉ đọc) |
| `pbl6-web-bridge/tools/bench_payload.py`, `fault_soak.py` (mới) | Benchmark payload, tái hiện lỗi mạng |
| `scripts/diag_link.py` (mới) | Chẩn đoán phía laptop |
| `frontend/src/types/robot.ts`, `services/providers.ts`, `contexts/RobotContext.tsx`, `layouts/AppLayout.tsx` | LinkState, delta grid, watchdog, jitter, badge |
| `frontend/src/services/providers.test.ts`, `backend/tests/test_camera_rate.py`, `backend/tests/test_network_reliability.py` (mới) | Test |
| `.env.example`, `compose.yaml`, `.gitignore` | Biến mới, bỏ qua `diag_reports/` |
| `docs/NETWORK_RELIABILITY_REPORT.md`, `docs/NETWORK_TROUBLESHOOTING.md`, `README.md`, `pbl6-web-bridge/jetson_bridge/README.md` | Tài liệu |

File `pbl6-web-bridge/jetson_bridge/.env ` (có khoảng trắng cuối tên, đang staged bởi người dùng, chứa token) **không bị sửa**.

### Hardware (`feat/refactor-hardware`)

| File | Thay đổi |
|---|---|
| `start_web_nav.sh`, `start_web_robot.sh` | `ROS_AUTOMATIC_DISCOVERY_RANGE` mặc định LOCALHOST |
| `docs/NETWORK_RELIABILITY_REPORT.md`, `docs/NETWORK_TROUBLESHOOTING.md`, `README.md` | Tóm tắt + trỏ sang repo Website |

Không đổi: SLAM, Nav2 (`nav2_mecanum.yaml`), keepout mask, perception, Social-STGCNN, `control_owner.yaml`, firmware, tần số ROS nội bộ.

---

## 7. Kết quả kiểm thử

### 7.1 Test tự động

| Bộ test | Trước (HEAD sạch) | Sau | Ghi chú |
|---|---|---|---|
| Backend + bridge pytest | 218 pass / 21 fail / 66 skip | **241 pass / 21 fail / 65 skip** (gồm 22 test mới) | 21 fail **giống hệt nhau** trước và sau, đều có sẵn: 7 `test_control_api` (giá trị lease 200 ms cũ), 1 `test_navigation_completion[6-0]`, 1 `test_camera_freshness_does_not_build_full_snapshot` (TTL rgb 3 s vs test 1 s), 12 `test_room_captures` (ngoài phạm vi) |
| `test_network_reliability.py` (mới) | — | **22/22 PASS** | |
| Frontend `tsc -b` | PASS | **PASS** | Chạy trong container `node:22-bookworm-slim` (TROUBLESHOOTING §8) |
| Frontend `vitest` | 34 pass / 4 fail | **36 pass / 4 fail** (gồm 2 test mới `mergeGrids`, `reconnectDelay`) | 4 fail **giống hệt** bản gốc, đều có sẵn trong `src/services/control.test.ts` (kỳ vọng nhịp heartbeat cũ), file này không bị sửa |
| Playwright e2e | — | **NOT TESTED** | |

Lệnh chạy (từ `backend/`, bỏ PYTHONPATH của ROS):

```bash
env -u AMENT_PREFIX_PATH PYTHONPATH=<Hardware>/ros2/dynamuhsim_navigation ../.venv/bin/python -m pytest -q -p no:cacheprovider tests ../pbl6-web-bridge/tests
```

### 7.2 Kịch bản yêu cầu

"Emulated" = bridge uvicorn thật + `FaultProxy` TCP trong `fault_soak.py` trên localhost, không phải Wi-Fi thật. Proxy thêm độ trễ theo từng chunk 16 KB nên phạt payload lớn nặng hơn link thật một chút.

| # | Kịch bản | Kết quả | Bằng chứng |
|---|---|---|---|
| 1 | Bình thường | **PASS** (emulated) | 21/21 poll OK, 0 flip |
| 2 | RTT 100–500 ms | **PASS** cho 300 và 500 ms (emulated); 100 ms **NOT TESTED** riêng | 0 flip OFFLINE (cũ: 1 flip mỗi mức) |
| 3 | Packet loss 1/5/10 % | **NOT TESTED** | Cần `tc netem` trên interface không dùng để SSH (TROUBLESHOOTING §7); không áp dụng trên máy này |
| 4 | Băng thông 1 / 3 Mbps | **PASS** (emulated, kèm 2 camera) | Mục 8 |
| 5 | Mất mạng 5 / 30 / 60 s | **PASS** (emulated) | OFFLINE đúng khi > 3 s; phục hồi 0.08 / 1.85 / 1.93 s |
| 6 | HTTP reset giữa request | **PASS** (emulated + unit) | Reset mỗi 2 s: 0 poll lỗi, 6 retry trên socket cũ; unit test: POST chỉ retry trên socket keep-alive cũ, cùng request id |
| 7 | Restart bridge | **PASS** (emulated) | `bridge_restarts_detected=1`, 0 flip OFFLINE (cũ: 1 s OFFLINE) |
| 8 | Restart backend | **NOT TESTED** end-to-end | Chỉ có unit test `reconnectDelay` (vitest PASS) |
| 9 | Refresh browser | **NOT TESTED** | |
| 10 | WebSocket mở nhưng im lặng | Đã cài watchdog 6 s; **NOT TESTED** (frontend) | |
| 11 | RGB + Depth cùng lúc | **PASS** (emulated, 2 kênh giả 25 KB/frame) | kịch bản 04/04b |
| 12 | Điều hướng khi đang stream | **NOT TESTED** (cần robot) | |
| 13 | Mất mạng khi đang chạy goal | Unit **PASS** (dedup goal); trên robot **NOT TESTED** | Dead-man Jetson không đổi |
| 14 | Mất ACK | **PASS** (unit) | Gửi lại cùng `X-Request-ID` ⇒ bridge trả kết quả cũ, `replays` tăng, goal không chạy lại |
| 15 | Lệch đồng hồ, dữ liệu sai thứ tự | **PASS** (unit) | skew > 5 s ⇒ từ chối (ngưỡng 5 s có từ trước, nay ước lượng theo điểm giữa RTT và báo lý do rõ); sequence lùi ⇒ bỏ; bootId mới ⇒ chấp nhận như restart |
| 16 | Lệnh trùng | **PASS** (unit) | heartbeat/goal trùng id ⇒ thực thi 1 lần; STOP không dedup |
| 17 | STOP khi tải cao | **PASS** (unit + emulated) | STOP < 0.5 s khi CONTROL pool bão hoà; 1 Mbps + 2 camera: 348 → 218 ms |
| 18 | Reconnect sau khi lease hết hạn | Review code; **NOT TESTED** chạy thật | Arbiter xoá lease khi dead-man; backend không tự claim |
| 19 | Nhiều browser | Unit **PASS** cho delta theo từng socket; nhiều browser thật **NOT TESTED** | |
| 20 | Soak ≥ 60 phút | **PASS** (emulated, 60 phút) | 12 OFFLINE trùng đúng 12 lần mất mạng cố ý; 0 desync; xem 7.3. Trên phần cứng thật NOT TESTED |

### 7.3 Soak 60 phút

Lệnh: `fault_soak.py --only none --soak-min 60`, chạy trên code mới với bridge uvicorn thật, proxy gây lỗi và 2 kênh camera giả được đọc liên tục. Chaos:
- Mỗi 20 s đổi ngẫu nhiên độ trễ (0, 50, 150 hoặc 250 ms) và băng thông (không giới hạn, 3 Mbps hoặc 1 Mbps).
- Mỗi 5 phút mất mạng hoàn toàn 4 s, tổng cộng 12 lần.

| Chỉ số | Kết quả |
|---|---|
| Thời lượng | 60 phút: LIVE 3557.7 s, DEGRADED 20.0 s, OFFLINE 22.6 s |
| Poll (provider) | 8084 lần, 24 lỗi; không có retry nào |
| Báo OFFLINE | 12 lần, trùng đúng 12 lần mất mạng 4 s đã gây ra (4 s > ngưỡng 3 s), trung bình ~1.9 s mỗi lần; không có lần OFFLINE ngoài các đợt mất mạng |
| Reconnect | 12 lần mất kết nối / 12 lần reconnect; cuối test `consecutive_failures=0` |
| Grid delta | 3 lần tải full, 24 177 lần dùng lại, 0 desync, 0 out-of-order |
| RTT poll | p50 315 ms, p95 578 ms, p99 705 ms (gồm độ trễ và giới hạn băng thông giả lập, có camera chạy song song) |
| Downlink trung bình | 1247 kbit/s, chủ yếu là 2 kênh camera |
| RSS tối đa của process test | 111 MB; chỉ đo giá trị đỉnh, chưa có chuỗi theo thời gian để kết luận chắc chắn không rò bộ nhớ |

Kết luận: **PASS** trong môi trường giả lập. Chưa chạy soak trên Jetson và hotspot thật (NOT TESTED).

---

## 8. Benchmark trước / sau

### 8.1 Payload (bench_payload.py, map thật `room.pgm` lát 5×3 cho map/keepout/costmap, đồng hồ cache cố định)

| Chỉ số | Trước | Sau | Thay đổi |
|---|---|---|---|
| `/snapshot` JSON | 565 778 B | 22 416 B (steady) | −96 % |
| `/snapshot` gzip trên dây | 33 911 B | 7 195 B (steady); full lần đầu 25 019 B | −79 % |
| CPU bridge build+dump (p50) | 9.1 ms (tới 21 ms) | 0.54 ms | ~17× |
| Backend validate (p50) | 12.6 ms | 0.3 ms (poll+merge) | ~40× |
| Frame WS / browser | 763 505 B, 31.9 ms trên event loop | 23 099 B, 1.4 ms trong threadpool | −97 % |
| Băng thông poll 2.5 Hz | 678 kbit/s | 144 kbit/s steady; ~177 kbit/s tính cả costmap đổi mỗi ~2.5 s | −74 % |
| Băng thông poll 4 Hz | 1085 kbit/s | ~264 kbit/s | −76 % |
| LOW_BANDWIDTH (poll 2 Hz) | — | ~148 kbit/s | |

### 8.2 Hành vi link (fault_soak.py, emulated; "cũ" = worktree HEAD sạch, "mới" = code hiện tại)

| Kịch bản | Cũ | Mới |
|---|---|---|
| Bình thường: RTT poll p50 / downlink | 126 ms / 523 kbit/s | 11.5 ms / 174 kbit/s |
| RTT +300 ms: poll OK / flip OFFLINE | 15 / 1 | 21 / 0 |
| RTT +500 ms: poll OK / flip OFFLINE | 10 / 1 | 16 / 0 |
| 1 Mbps + 2 camera: RTT p50 / STOP | 613 ms / 348 ms | 330 ms / 218 ms |
| 3 Mbps + 2 camera: RTT p50 / STOP | 276 ms / 102 ms | 32.5 ms / 6.6 ms |
| Mất mạng 2 s | 1 flip OFFLINE (0.8–0.9 s) | 0 flip, DEGRADED 0.8 s |
| Mất mạng 5 s: phục hồi sau khi có link | 152 ms | 83 ms |
| Mất mạng 30 s: phục hồi | 1573 ms | 1850 ms (phụ thuộc pha backoff) |
| Mất mạng 60 s: phục hồi | **8420 ms** | **1931 ms** |
| Reset TCP mỗi 2 s | 0 poll lỗi | 0 poll lỗi, 6 retry an toàn |
| Restart bridge | OFFLINE 1.0 s | DEGRADED 1.0 s, phát hiện restart |
| STOP khi mất mạng | 1.2 s, `delivered` không có | 2.5 s, 2 lần thử, `delivered=false` (báo thật) |

Mất mạng ≥ 5 s vẫn có 1 lần OFFLINE ở cả hai bản — **đúng thiết kế**: quá 3 s không có dữ liệu thì UI phải báo OFFLINE, không được hiển thị dữ liệu cũ như LIVE.

---

## 9. Cấu hình NORMAL và LOW_BANDWIDTH

| Thông số | NORMAL | LOW_BANDWIDTH | Biến |
|---|---|---|---|
| Poll tối thiểu backend | 0.2 s (giữ `PBL6_BRIDGE_POLL_INTERVAL` nếu lớn hơn) | 0.5 s | `PBL6_NETWORK_PROFILE` (backend) |
| WS telemetry | 2 Hz | 1 Hz | `PBL6_TELEMETRY_WS_HZ` ghi đè (0.5–5) |
| Camera relay | 5 FPS | 2 FPS | `PBL6_CAMERA_RELAY_FPS` ghi đè (1–15) |
| Camera encode trên Jetson | 6 FPS, 480×360, JPEG 70 | 3 FPS, 320×240, JPEG 55 | `PBL6_NETWORK_PROFILE` (bridge) + `PBL6_CAMERA_FPS/MAX_WIDTH/MAX_HEIGHT/JPEG_QUALITY` |
| Ngừng encode khi không ai xem | 3 s | 3 s | `PBL6_CAMERA_IDLE_S` |
| Grid delta | bật | bật | `PBL6_BRIDGE_GRID_DELTA` |
| Ngưỡng OFFLINE | 3 s | 3 s | `PBL6_BRIDGE_STALE_AFTER_S` |
| Backoff tối đa | 2 s | 2 s | `PBL6_BRIDGE_MAX_BACKOFF_S` |

`AUTO` (chỉ backend): chuyển sang LOW_BANDWIDTH khi tỉ lệ poll lỗi ≥ 10 % hoặc RTT p95 ≥ 400 ms; quay lại NORMAL khi 0 lỗi và p95 < 200 ms; giữ tối thiểu 15 s mỗi lần đổi. Bridge dùng `AUTO` = NORMAL (camera on-demand đã tự giảm tải).

**Không đổi** (cố ý): dead-man Arbiter 1.0 s, mux web 0.35 s, `PBL6_CONTROL_LEASE_MS`, Collision Monitor, giới hạn vận tốc, tần số ROS nội bộ.

Khuyến nghị cho `.env` bridge hiện tại của bạn: đang có `PBL6_CAMERA_FPS=15` ⇒ nên **để trống** để profile áp dụng.

---

## 10. Script chẩn đoán

| Script | Chạy ở | Làm gì |
|---|---|---|
| `scripts/diag_link.py` | Laptop | ICMP, Wi-Fi cục bộ (tín hiệu, bitrate, power-save), TCP connect, `/health`, `/snapshot` legacy vs delta, `/metrics`, clock skew, backend `/api/health`; in VERDICT và ghi `diag_reports/link_*.json` |
| `pbl6-web-bridge/jetson_bridge/diag_jetson.sh` | Jetson | Chỉ đọc: Wi-Fi link/power-save/tín hiệu, ping gateway/backend, sự kiện NetworkManager/wpa, TCP retransmit, IP bind của bridge, `/health` + `/metrics` (token đọc từ `.env`, không in ra), DDS range/domain của process ROS, nhiệt độ/tegrastats; in VERDICT |
| `GET /api/robot/link` | Browser/curl (đăng nhập) | Link state, profile, RTT p95, tỉ lệ lỗi, counters, camera stats, inflight |
| `pbl6-web-bridge/tools/fault_soak.py` | Laptop | Tái hiện các kịch bản mạng (không đụng interface thật) |
| `pbl6-web-bridge/tools/bench_payload.py` | Laptop | Đo kích thước/CPU snapshot |

Chi tiết lệnh: [`NETWORK_TROUBLESHOOTING.md`](NETWORK_TROUBLESHOOTING.md).

---

## 11. Rollback

1. Rollback nhanh không cần đổi code: `PBL6_BRIDGE_GRID_DELTA=false` (backend) ⇒ quay lại full snapshot; `PBL6_NETWORK_PROFILE=NORMAL`.
2. Rollback code: các thay đổi chưa commit; `git diff` / `git restore <file>` từng file trong bảng mục 6 (tránh `git restore .` vì sẽ đụng file staged của bạn). Nếu đã commit: `git revert <commit>`.
3. Deploy lại theo thứ tự ngược: frontend → backend → bridge. Bridge mới tương thích backend cũ, nên có thể chỉ rollback backend/frontend.
4. Hardware: xoá dòng `export ROS_AUTOMATIC_DISCOVERY_RANGE=...` trong `start_web_nav.sh`/`start_web_robot.sh`, hoặc đặt `ROS_AUTOMATIC_DISCOVERY_RANGE=SUBNET` trong môi trường (lưu ý: mọi node ROS cùng robot phải cùng giá trị, nếu không sẽ không thấy nhau).
