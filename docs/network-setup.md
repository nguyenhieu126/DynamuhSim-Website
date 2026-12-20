# Chạy web/app và đổi IP backend hoặc Jetson

## 1. Luồng kết nối

Website → Nginx/Vite `/api`, `/ws` → FastAPI → Jetson bridge → ROS 2/phần cứng.
Android → URL backend cấu hình ở Login → FastAPI (auth/quản lý user).

Mobile hiện chỉ có auth/quản lý user dùng API thật. Telemetry/điều khiển robot trên app vẫn là DEMO; đổi IP không tự biến app thành bộ điều khiển phần cứng.

Ví dụ bên dưới dùng máy chạy backend/web **192.168.1.10** và Jetson **192.168.1.20**. Thay bằng IP thật (xem `hostname -I` trên từng máy). Các IP này chỉ là ví dụ, không được script tự ghi vào `.env` riêng của bạn.

## 2. Chạy backend và frontend

Tại thư mục gốc `DynamuhSim-Website`:

```bash
./run.sh --build       # build code hiện tại và recreate cả frontend/backend
# Website: http://localhost:8080
```

Hoặc chạy local ở **hai terminal**, không chạy trùng cổng với Docker:

```bash
# Terminal 1
./run.sh --backend
# Terminal 2
./run.sh --frontend
# Website: http://localhost:5173
```

Các lệnh local đọc cấu hình ở `.env` gốc. Backend dùng `.venv/`; frontend tự proxy API/WebSocket đến `BACKEND_BIND_HOST:BACKEND_PORT` (0.0.0.0 được đổi thành 127.0.0.1 khi kết nối). Không còn ép DEMO khi `.env` đã chọn live. Nếu chạy npm trực tiếp thay vì launcher, đặt `PBL6_DEV_API_TARGET=http://127.0.0.1:8000` khi cần đổi target.

## 3. Khi Jetson đổi IP

Sửa **`.env` gốc trên máy chạy backend**, không sửa React, mobile hay địa chỉ database:

```dotenv
ROBOT_PROVIDER=jetson_ros
PBL6_DATA_MODE=live
VITE_DATA_MODE=live
PBL6_JETSON_BRIDGE_URL=http://192.168.1.20:8765
# PBL6_JETSON_BRIDGE_TOKEN phải trùng token trên Jetson, ít nhất 32 ký tự.
PBL6_ENABLE_LIVE_CONTROL=false
PBL6_ENABLE_NAVIGATION=false
```

Giữ hai cờ cuối false để kiểm tra nhận dữ liệu trước. Bật điều khiển là bước riêng theo [hướng dẫn phần cứng](hardware-integration.md), không cần cho việc đổi IP. Frontend có thể chọn LIVE từ bộ chọn nguồn dữ liệu; `VITE_DATA_MODE=live` chỉ đặt nguồn ban đầu khi build/start Vite.

**Trên Jetson**, bridge phải lắng nghe trên địa chỉ LAN thật, không chỉ 127.0.0.1. Từ thư mục dự án sau khi source ROS Jazzy và workspace:

```bash
# Dùng .venv có --system-site-packages và các requirements của bridge đã cài.
export PBL6_BRIDGE_HOST=192.168.1.20
export PBL6_BRIDGE_PORT=8765
# Đặt PBL6_BRIDGE_TOKEN qua cấu hình riêng trên Jetson, trùng backend.
.venv/bin/python -m jetson_bridge.service
```

Bridge yêu cầu IP LAN cụ thể; không chấp nhận 0.0.0.0. Nếu chạy bridge bằng service, sửa biến môi trường của service rồi restart service. Chỉ máy backend cần truy cập cổng bridge 8765; không đưa token này vào frontend/mobile.

Sau khi chỉ đổi URL Jetson trong Docker:

```bash
./run.sh --recreate
```

Nếu đồng thời đổi `VITE_DATA_MODE` hoặc code frontend:

```bash
./run.sh --build
```

Backend local: dừng rồi chạy lại `./run.sh --backend` sau khi sửa `.env`; auto-reload code không đảm bảo nạp lại file môi trường.

## 3b. Jetson đẩy ảnh nhận diện phòng lên backend

Ngược với bridge (backend kéo dữ liệu từ Jetson), khi tới goal Jetson **gọi vào** backend
`POST /api/robot/room-captures`. Cách được chọn: bind backend lên IP LAN của PC và chỉ mở firewall cho Jetson.
Mặc định trong `compose.yaml` vẫn là loopback; chỉ đổi trong `.env` riêng:

```dotenv
BACKEND_BIND_HOST=192.168.1.10
PBL6_ROOM_CAPTURE_TOKEN=<token ngẫu nhiên >= 32 ký tự, khác PBL6_JETSON_BRIDGE_TOKEN>
PBL6_ROOM_CAPTURE_TRUSTED_NETWORKS=192.168.1.20/32
```

```bash
sudo ufw allow from 192.168.1.20 to any port 8000 proto tcp
./run.sh --recreate
```

Trên Jetson: URL `http://192.168.1.10:8000/api/robot/room-captures`, token trong
`~/.dynamuhsim/room_capture.token` (chmod 600). Cách đi qua Nginx (cổng 8080) và lệnh `curl` thử:
[room-recognition.md](room-recognition.md#6-mạng-jetson-gọi-tới-backend).

## 4. Truy cập bằng điện thoại / khi máy backend đổi IP

Mặc định web/API chỉ bind localhost. Để dùng qua Wi-Fi trong mạng tin cậy, sửa `.env` gốc:

```dotenv
FRONTEND_BIND_HOST=0.0.0.0
BACKEND_BIND_HOST=0.0.0.0
FRONTEND_PORT=8080
BACKEND_PORT=8000
PBL6_PUBLIC_WEB_URL=http://192.168.1.10:8080
PBL6_CORS_ORIGINS=["http://localhost:8080","http://127.0.0.1:8080","http://localhost:5173","http://127.0.0.1:5173","http://192.168.1.10:8080","http://192.168.1.10:5173"]
```

0.0.0.0 là địa chỉ **lắng nghe**, không phải URL nhập trên điện thoại. Trên điện thoại mở `http://192.168.1.10:8080`; app dùng `http://192.168.1.10:8000`. Giới hạn firewall ở mạng/thiết bị thử nghiệm. HTTP chỉ dành cho phát triển; triển khai thực tế dùng HTTPS và cookie Secure.

Chạy `./run.sh --recreate` sau khi thay các biến runtime trên; local thì khởi động lại cả hai tiến trình. Khi IP máy backend đổi, cập nhật IP trong `PBL6_PUBLIC_WEB_URL`, danh sách CORS và URL app. Website cùng origin qua Nginx/Vite không cần hardcode IP backend trong React. Không đổi tên service Docker `backend:8000` theo IP LAN.

Nếu web/frontend nằm trên máy khác với backend, xem cấu hình `VITE_API_BASE_URL` / `VITE_WS_URL` trong `.env.example`; đó là cấu hình build frontend, cần build lại. Hướng dẫn ở đây ưu tiên web và API cùng máy, cùng origin.

## 5. QR / Expo Go qua Wi-Fi

Cần Node **22.13+**, Expo Go tương thích SDK của dự án và máy/điện thoại cùng Wi-Fi. Backend phải chạy trước để đăng nhập.

Khi chạy Docker, Expo Go có thể gọi API qua cổng web (`FRONTEND_PORT`, mặc định 8080). Cho phép web lắng nghe trên LAN và giữ cổng FastAPI trực tiếp ở localhost. Ví dụ trong **`.env` gốc**:

```dotenv
FRONTEND_BIND_HOST=0.0.0.0
BACKEND_BIND_HOST=127.0.0.1
PBL6_PUBLIC_WEB_URL=http://192.168.1.10:8080
```

Thay IP ví dụ bằng IP máy chạy server. Thêm URL web LAN vào `PBL6_CORS_ORIGINS` và chạy `./run.sh --recreate` sau khi thay cấu hình.

```bash
./run.sh --mobile-qr
```

Quét QR trong **Expo Go**. Launcher lấy cổng web từ `FRONTEND_PORT` và app dùng IP LAN của Metro. Nếu đã đặt `EXPO_PUBLIC_API_BASE_URL` trong `mobile/.env.local`, giá trị đó được ưu tiên. Chỉ đặt giá trị này khi API dùng địa chỉ khác. Khi thay IP hoặc cấu hình, khởi động lại Metro và mở lại app. Debug USB mặc định dùng `127.0.0.1:8000`.

## 6. USB: cài app hoặc cập nhật

Nếu app debug đã được cài và muốn bỏ dây USB, dùng `./run.sh --mobile-lan` (menu **7 → 4**). Để máy tính và điện thoại cùng Wi-Fi. Mở Dev Menu trong app, vào **Dev Settings → Debug server host & port for device**, điền địa chỉ Metro do lệnh in ra (ví dụ `192.168.1.10:8081`), rồi chọn **Reload**. Dev Menu có thể mở bằng cách lắc điện thoại. App gọi API qua `PBL6_PUBLIC_WEB_URL` trong `.env` gốc và cần Metro đang chạy. Nếu quay lại USB, xóa địa chỉ LAN đã lưu trong Dev Settings để dùng lại cổng được ánh xạ qua ADB.

Bật USB debugging trên Android, cắm cáp, chấp nhận cấp quyền ADB. Build cần Android SDK và JDK đã cấu hình.

```bash
./run.sh --mobile-usb          # build và cài/cập nhật app debug
./run.sh --mobile-usb-update   # lần sau: chỉ phục vụ JS, không build lại APK
```

Launcher tự `adb reverse` ba cổng Metro (**8081** mặc định), API (`BACKEND_PORT`) và web (`FRONTEND_PORT`) cho đúng điện thoại được chọn. API/web vẫn phải chạy trên máy tính. USB localhost forwarding cần bind 127.0.0.1 hoặc 0.0.0.0, không chỉ bind vào một IP LAN riêng.

Nếu `PBL6_PUBLIC_WEB_URL` là địa chỉ Wi-Fi của máy tính, cả mục USB build và USB update dùng origin LAN cho API mặc định. Hãy khởi động lại Metro và tải lại app khi chuyển từ bản JavaScript cũ dùng localhost.

Nếu dùng USB thay cho Wi-Fi, sửa `mobile/.env.local`:

```dotenv
EXPO_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
EXPO_PUBLIC_WEB_URL=http://localhost:8080
```

Ví dụ này giả định backend đặt `PBL6_PUBLIC_WEB_URL=http://localhost:8080`. Nếu vẫn dùng web URL LAN, giữ hai WEB_URL cùng giá trị đó. Khi dùng cổng khác, thay URL app cho khớp. Với web local Vite 5173 thay vì Docker8080, tự forward thêm `adb reverse tcp:5173 tcp:5173` và dùng WEB_URL/CORS đúng 5173.

`--mobile-usb-update` yêu cầu app debug đã được cài bằng bước build, cùng MOBILE_PORT. Thay native dependency/plugin cần build lại. QR/USB là luồng phát triển cần Metro đang chạy; không phải phát hành APK production hoặc OTA production. Nếu Android client chặn HTTP, dùng HTTPS; launcher không tắt kiểm tra TLS.

## 7. Kiểm tra khi chưa thấy dữ liệu

```bash
./run.sh --status
./run.sh --check
./run.sh --logs
```

- App không đăng nhập: kiểm tra API URL, backend đang chạy, LAN bind hoặc USB reverse. `localhost` trên điện thoại là chính điện thoại trừ khi đã reverse qua USB.
- Browser báo origin không tin cậy: thêm đúng origin truy cập web (gồm scheme/port) vào `PBL6_CORS_ORIGINS`; recreate/restart backend.
- Web vẫn DEMO: chọn LIVE hoặc build lại sau khi đặt `VITE_DATA_MODE=live`.
- Web LIVE nhưng disconnected: kiểm tra URL Jetson, bind LAN của bridge, token hai bên, firewall và ROS environment. Không cần mở điều khiển chỉ để xem telemetry.
- Khi dùng HTTP localhost, cookie auth và operator có cấu hình riêng. `PBL6_SECURE_COOKIES=true` mặc định dành cho operator HTTPS; không đổi cờ này để thử điều khiển trước khi hoàn thành kiểm thử phần cứng.
- Đổi IP không sửa Neon URL, SMTP, migrations hoặc code điều khiển.
