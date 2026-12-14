# Khởi động PBL6 từ Jetson đã dừng các tiến trình

Quy trình này dùng Jetson `192.168.1.13`, ROS Jazzy và Hardware
`feat/e08-advanced-slam`. Backend và website chạy trên máy tính. Giữ các
terminal đang chạy mở. Mỗi terminal mới cần source môi trường ROS riêng.

## Terminal 1 trên Jetson — Agent, LiDAR và camera

Kiểm tra cổng USB ESP32 vẫn đúng trước khi chạy.

```bash
source /opt/ros/jazzy/setup.bash
source ~/dynamuhsim_agent_ws/install/setup.bash
source ~/sllidar_ros2_ws/install/setup.bash
source ~/ydlidar_ros2_ws/install/setup.bash
source ~/dynamuhsim_ros2_ws/install/setup.bash
export ROS_DOMAIN_ID=0

git -C ~/DynamuhSim-Hardware branch --show-current
ros2 pkg prefix dynamuhsim_bringup
ls -l /dev/serial/by-id/

ros2 launch dynamuhsim_bringup robot.launch.py \
  use_agent:=true \
  agent_port:=/dev/serial/by-id/usb-1a86_USB_Single_Serial_5C39022240-if00 \
  use_lidar:=true lidar_model:=rplidar_c1 \
  use_camera:=true rviz:=false
```

Lệnh trên đã chạy Agent. Dùng workspace đã build từ E08 vì nhánh Git và bản
ROS trong `install/` có thể khác nhau.

Nếu cần **SLAM Map**, dùng launch dưới đây **thay cho** `robot.launch.py`
trong terminal 1. Dừng launch cũ trước. Bản SLAM dùng Agent tích hợp nếu
`/dev/dynamuhsim_base` trỏ đúng ESP32.

```bash
ls -l /dev/dynamuhsim_base
ros2 launch dynamuhsim_navigation slam.launch.py \
  odom_source:=lidar use_agent:=true use_lidar:=true use_camera:=true rviz:=false
```

Nếu chưa có alias đó, dùng `use_agent:=false` với SLAM và mở **một** terminal
Agent riêng đã source Jazzy và workspace Agent:

```bash
ros2 run micro_ros_agent micro_ros_agent serial \
  --dev /dev/serial/by-id/usb-1a86_USB_Single_Serial_5C39022240-if00 -b 115200 -v4
```

## Terminal 2 trên Jetson — kiểm tra ROS

```bash
source /opt/ros/jazzy/setup.bash
export ROS_DOMAIN_ID=0

ros2 topic info /scan
ros2 topic info /camera/camera/color/image_raw
ros2 topic info /camera/camera/depth/image_rect_raw
timeout 10 ros2 topic echo /dynamuhsim/diagnostics --once --qos-reliability best_effort
ros2 topic info /dynamuhsim/cmd_vel --verbose
```

Camera/LiDAR cần có publisher. Diagnostics cần báo `agent_connected=true`,
`imu_initialized=true`, `imu_status=OK` và encoder `ready`. Trước khi chạy
bridge Manual, `/dynamuhsim/cmd_vel` cần có **0 publisher** và subscription
ESP32. Nếu có publisher, xác định đúng tên node và dừng node phát trùng.
Trong buổi thử Manual web, giữ teleop, bộ `cmd_vel_bridge_node.py` thử tại chỗ
và Navigation launch tắt. SLAM dùng chung được nếu không phát lệnh motor.

Nếu chạy SLAM, kiểm tra thêm `ros2 topic info /map`. Dữ liệu `/scan` hiển thị
phần quét LiDAR, còn bản đồ trên web cần `/map`.

## Terminal 3 trên Jetson — bridge

```bash
source /opt/ros/jazzy/setup.bash
source ~/ydlidar_ros2_ws/install/setup.bash
source ~/dynamuhsim_ros2_ws/install/setup.bash
export ROS_DOMAIN_ID=0
cd ~/pbl6-web-bridge
bash jetson_bridge/start.sh --readonly
```

Bridge đọc file riêng `jetson_bridge/.env` với IP `192.168.1.13`, cổng
`8765` và token khớp backend. Nếu cổng bận, dùng
`ss -ltnp 'sport = :8765'` để tìm tiến trình cũ.

Để chuyển sang **Manual web**, hoàn tất kiểm tra phần cứng, kê chắc bánh và
chuẩn bị ngắt nguồn vật lý. Sau khi xác nhận an toàn, cấu hình
`PBL6_SAFETY_ACCEPTED=true` trong file riêng trên Jetson. Dừng đúng bridge
chỉ đọc bằng Ctrl+C, rồi chạy trong cùng terminal:

```bash
bash jetson_bridge/start.sh --manual
```

Kiểm tra lại từ terminal 2. Lúc này chỉ nên có **một publisher motor** là
`dynamuhsim_command_owner_...` của bridge. Nếu web báo `Publisher conflict`,
quay lại danh sách endpoint để tìm node còn trùng.

## Terminal trên máy tính — backend và web

Trong `.env` gốc của Website, dùng `ROBOT_PROVIDER=jetson_ros`,
`PBL6_DATA_MODE=live`, `PBL6_JETSON_BRIDGE_URL=http://192.168.1.13:8765`
và token tương ứng. Đặt `PBL6_ENABLE_LIVE_CONTROL=true` cho buổi thử Manual
và giữ `PBL6_ENABLE_NAVIGATION=false`. Với HTTPS, giữ cookie Secure.

```bash
./run.sh --recreate
curl -fsS http://localhost:8080/api/health | python3 -m json.tool
```

Dùng `./run.sh --build` nếu code Website thay đổi kể từ lần build gần nhất.
Đăng nhập ADMIN hoặc OPERATOR, mở **Manual** và chỉ nhận quyền khi
**Drive Control** báo sẵn sàng. Xác nhận phản hồi nhả nút và STOP trong buổi
thử có giám sát. Thông báo STOP đã gửi chưa xác nhận bánh đã dừng.

Khi kết thúc, dừng bridge Manual và khởi động lại với `--readonly` nếu vẫn
cần xem dữ liệu. Tích hợp chuyển động thật qua web vẫn cần nghiệm thu.
