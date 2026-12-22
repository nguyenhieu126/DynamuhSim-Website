# Xử lý sự cố mạng Website ↔ Jetson

Đọc kèm: [`NETWORK_RELIABILITY_REPORT.md`](NETWORK_RELIABILITY_REPORT.md) (nguyên nhân, số đo, cấu hình).

Nguyên tắc: **đo trước, sửa sau**. Không đổi driver, firewall hay cấu hình mạng hệ điều hành khi chưa có bằng chứng từ các script dưới đây. Không áp packet loss lên interface đang dùng để SSH vào Jetson.

---

## 1. Đọc trạng thái trên UI

Badge cạnh trạng thái robot trên header (chỉ ở chế độ LIVE):

| Badge | Nghĩa | Robot |
|---|---|---|
| (không có) | CONNECTED: WS sống, dữ liệu mới | Bình thường |
| `DEGRADED · 1.4s` (vàng) | Backend mất vài poll, đang hiển thị dữ liệu cuối cùng kèm tuổi; `bridge.connected=false` | Nếu đang lái tay mà heartbeat không tới Jetson ⇒ dead-man 1 s **trên Jetson** dừng robot |
| `CONNECTING` (vàng) | WS đang mở lần đầu | — |
| `RECONNECTING` (đỏ) | WS rớt hoặc im lặng > 6 s, đang thử lại (0.5–8 s, có jitter) | — |
| `OFFLINE` (đỏ) | Không có dữ liệu mới ≥ 3 s (backend) hoặc ≥ 5 s (browser) | UI tự `halt()` như trước: release, STOP, cancel Nav2 |

DEGRADED **không** phải lỗi website; nó nói "link chập chờn, dữ liệu đang hiển thị có tuổi X giây".

STOP trả về `{delivered, attempts}`:
- `delivered=true`: bridge đã nhận STOP (server-side).
- `delivered=false`: không tới được Jetson sau 3 lần/2.5 s. Robot vẫn dừng nhờ dead-man trên Jetson khi không còn heartbeat, nhưng **hãy kiểm tra robot bằng mắt / E-stop vật lý**.
- "Motor đã dừng thật" chỉ xác nhận qua telemetry (`status.moving`, encoder/odom) khi link trở lại.

## 2. Chẩn đoán nhanh

### Trên laptop

```bash
.venv/bin/python scripts/diag_link.py
```

Tuỳ chọn: `--samples 40`, `--env path/to/.env`, `--backend http://127.0.0.1:8000`. Kết quả JSON nằm ở `diag_reports/link_*.json` (đã gitignore).

### Trên Jetson

```bash
bash ~/pbl6-web-bridge/jetson_bridge/diag_jetson.sh <IP_LAPTOP> 20
```

Chỉ đọc, không đổi gì. Token đọc từ `.env` và không in ra. Báo cáo ở `pbl6-web-bridge/diag_reports/jetson_*.txt`.

### Qua API (đang đăng nhập)

```bash
curl -s -b cookies.txt http://127.0.0.1:8000/api/robot/link | python3 -m json.tool
```

Hoặc mở `/api/robot/link` trên trình duyệt đã đăng nhập. Xem `link`, `profile.effective`, `metrics.rttMs.p95`, `metrics.recentFailureRatio`, `metrics.lastError`, `metrics.counters` (`disconnects`, `reconnects`, `retries`, `bridge_restarts`, `grid_desync`, `out_of_order`, `stop_failures`), `control.congestedFramesShed`, `camera`.

## 3. Bảng VERDICT → hành động

| VERDICT | Ý nghĩa | Hành động (người vận hành tự làm) |
|---|---|---|
| `WIFI_POWER_SAVE_ON` | Card Wi-Fi ngủ giữa các gói ⇒ spike 100–300 ms, rớt khi tải thấp | Thử tạm (mất khi reboot): `sudo iw dev <iface> set power_save off`. Lâu dài với NetworkManager: `sudo nmcli connection modify <ssid> 802-11-wireless.powersave 2` rồi `nmcli connection up <ssid>`. Đo lại bằng `diag_link.py`. |
| `BRIDGE_IP_CHANGED` | Hotspot cấp IP mới cho Jetson, bridge vẫn bind IP cũ | Cập nhật `PBL6_BRIDGE_HOST` (bridge `.env`) và `PBL6_JETSON_BRIDGE_URL` (backend `.env`), restart bridge + backend. Lâu dài: đặt IP cố định cho Jetson trong hotspot nếu điện thoại hỗ trợ (README bridge yêu cầu bind IP LAN cụ thể, không dùng `0.0.0.0`). |
| `BRIDGE_BIND_LOOPBACK` | Bridge bind 127.0.0.1 | Laptop không thể kết nối; đặt `PBL6_BRIDGE_HOST` = IP Wi-Fi của Jetson. |
| `DDS_ON_WIFI` | Process ROS đang chạy với discovery SUBNET (mặc định Jazzy) | Khởi động lại stack bằng `start_web_nav.sh` / `start_web_robot.sh` mới (đã đặt LOCALHOST). **Mọi** node của robot phải cùng giá trị, nếu không sẽ không thấy nhau. |
| `TCP_RETRANSMITS` cao | Link vô tuyến xấu | Di chuyển điện thoại gần robot, tránh kênh 2.4 GHz đông, chuyển `PBL6_NETWORK_PROFILE=LOW_BANDWIDTH`. |
| `THERMAL` / CPU cao | Jetson throttle | Kiểm tra quạt/nguồn; tắt camera khi không cần (on-demand đã tự làm khi không ai xem). |
| laptop: `TCP fail` dù ping được | Sai port/IP hoặc bridge chưa chạy | `curl -H "Authorization: Bearer …" http://<jetson>:8765/health` từ laptop (không dán token vào log/chat). |
| laptop: ping và TCP đều fail, cùng subnet | Có thể hotspot bật client isolation | Kiểm tra cài đặt hotspot điện thoại; thử router/AP riêng. |
| laptop: `clock_skew_ms` > 5000 | Lệch đồng hồ, backend sẽ từ chối snapshot | `timedatectl` trên cả hai máy; bật NTP (`sudo timedatectl set-ntp true`) khi có Internet. |
| laptop: `delta` ≈ `legacy` bytes | Bridge cũ chưa có delta | Deploy lại `jetson_bridge` (mục 6). |

## 4. Triệu chứng thường gặp

**"Website báo mất kết nối nhưng robot vẫn chạy"**
- Trước sửa: 1 poll lỗi ⇒ OFFLINE + halt.
- Sau sửa: phải thấy DEGRADED, chuyển OFFLINE chỉ khi ≥ 3 s.
- Nếu vẫn OFFLINE thường xuyên: chạy `diag_link.py`, xem RTT p95 và tỉ lệ lỗi (`/api/robot/link` → `metrics.recentFailureRatio`). Nếu RTT p95 > 400 ms ⇒ `PBL6_NETWORK_PROFILE=LOW_BANDWIDTH` hoặc `AUTO`.

**"Dữ liệu chậm / giật"**
- `/api/robot/link` → `metrics.rttMs.p95`, `metrics.snapshotBytes`, `metrics.requests` (theo pool).
- Camera mở nhiều tab sẽ nhân băng thông xem; đóng bớt.
- Kiểm tra `.env` bridge **không** còn `PBL6_CAMERA_FPS=15` (để trống ⇒ theo profile).

**"Bản đồ trắng/không cập nhật sau reconnect"**
- `counters.grid_desync` > 0 ⇒ backend đã tự yêu cầu full grid lại. Nếu kéo dài: tắt tạm `PBL6_BRIDGE_GRID_DELTA=false` và báo lỗi kèm `diag_reports`.

**"Mất quyền điều khiển sau khi mạng chập"**
- Đúng thiết kế: dead-man Arbiter (1.0 s) xoá lease; hệ thống **không tự cấp lại quyền**. Bấm acquire lại.
- Không tăng `PBL6_CONTROL_LEASE_MS` hay `command_timeout_s` để che lỗi mạng.

**"Lệnh lái tay bị bỏ qua khi mạng chậm"**
- `control.congestedFramesShed` tăng ⇒ đã có ≥ 4 request đang chờ; frame mới bị bỏ thay vì xếp hàng (tránh robot chạy theo lệnh cũ). Lệnh 0 và STOP không bao giờ bị bỏ.

## 5. Chạy lại toàn bộ với cấu hình đã sửa

Jetson (repo Hardware và bridge):

```bash
cd ~/DynamuhSim-Hardware && ./start_web_nav.sh
```

```bash
bash ~/pbl6-web-bridge/jetson_bridge/start.sh
```

Laptop (repo Website):

```bash
./run.sh
```

Biến cấu hình liên quan: xem `NETWORK_RELIABILITY_REPORT.md` §9.

## 6. Deploy bridge mới lên Jetson

Thứ tự an toàn: **bridge → backend → frontend** (bridge mới vẫn trả format cũ cho backend cũ).

```bash
rsync -av --exclude '.env*' --exclude diag_reports pbl6-web-bridge/ jetson@<IP_JETSON>:~/pbl6-web-bridge/
```

Không đồng bộ `.env` (chứa token). Trên Jetson, so sánh với `.env.example` mới và thêm `PBL6_NETWORK_PROFILE`, `PBL6_CAMERA_IDLE_S`, `ROS_AUTOMATIC_DISCOVERY_RANGE` nếu cần.

## 7. Tái hiện lỗi mạng an toàn

### Không cần quyền root (khuyến nghị)

```bash
.venv/bin/python pbl6-web-bridge/tools/fault_soak.py > /tmp/soak.json
```

Bridge thật + proxy TCP gây độ trễ, giới hạn băng thông, mất mạng, reset. Chọn kịch bản bằng `--only 05` (ví dụ); soak dài: `--only none --soak-min 60`. So sánh với code cũ: `--backend-root <worktree cũ>/backend`.

```bash
.venv/bin/python pbl6-web-bridge/tools/bench_payload.py
```

Đo kích thước/CPU snapshot với map thật của Hardware.

### Packet loss thật bằng netem (chưa chạy — NOT TESTED)

Không đặt netem lên Wi-Fi đang SSH. Dùng network namespace riêng trên **laptop**: backend chạy trong namespace, đi tới Jetson qua relay `socat` ở namespace gốc; netem chỉ áp lên cặp veth.

```bash
sudo ip netns add pbl6lab
sudo ip link add veth-host type veth peer name veth-lab
sudo ip link set veth-lab netns pbl6lab
sudo ip addr add 10.77.0.1/24 dev veth-host
sudo ip link set veth-host up
sudo ip netns exec pbl6lab ip addr add 10.77.0.2/24 dev veth-lab
sudo ip netns exec pbl6lab ip link set veth-lab up
sudo ip netns exec pbl6lab ip link set lo up
```

Relay tới Jetson (namespace gốc):

```bash
socat TCP-LISTEN:8765,bind=10.77.0.1,fork,reuseaddr TCP:<IP_JETSON>:8765
```

Áp lỗi (ví dụ 5 % loss + 200 ± 50 ms, hai chiều):

```bash
sudo tc qdisc add dev veth-host root netem delay 200ms 50ms loss 5%
```

```bash
sudo ip netns exec pbl6lab tc qdisc add dev veth-lab root netem delay 200ms 50ms loss 5%
```

Chạy backend trong namespace với `PBL6_JETSON_BRIDGE_URL=http://10.77.0.1:8765`, mở UI tại `http://10.77.0.2:<port>`, đo bằng `/api/robot/link`. Đổi mức: `tc qdisc change ... loss 1%` / `10%`. Dọn dẹp:

```bash
sudo ip netns del pbl6lab
```

## 8. Kiểm tra frontend

Cần Node.js 20+:

```bash
cd frontend && npx tsc -b && npx vitest run
```

Không có Node trên máy: dùng container (tải image `node:22-bookworm-slim`, glibc giống host nên dùng được `node_modules` sẵn có):

```bash
docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD/frontend":/app -w /app node:22-bookworm-slim sh -c "npm run typecheck && npx vitest run"
```

`-u` giữ quyền sở hữu file build. Kết quả hiện tại: typecheck PASS; vitest 36 pass / 4 fail, và 4 test fail trong `control.test.ts` cũng fail trên bản gốc.

## 9. Log

- Backend: không log mỗi poll (tránh spam), không in token/URL/body. Chỉ log WARNING khi bridge restart (bootId đổi) và khi STOP không tới Jetson. Lỗi poll gần nhất, số lần lỗi theo loại và counters xem qua `/api/robot/link` (`metrics.errors`, `metrics.lastError`).
- Bridge: `/metrics` (cần token) cho số request/lỗi/thời gian theo route, idempotency replays, camera encode/idle, tài nguyên host.

## 10. Rollback

Xem `NETWORK_RELIABILITY_REPORT.md` §11. Tóm tắt:
- Nhanh: `PBL6_BRIDGE_GRID_DELTA=false`, `PBL6_NETWORK_PROFILE=NORMAL`, restart backend.
- Code: `git restore <file>` từng file trong danh sách thay đổi (đừng `git restore .` vì sẽ ảnh hưởng file bạn đang stage), hoặc `git revert` nếu đã commit.
