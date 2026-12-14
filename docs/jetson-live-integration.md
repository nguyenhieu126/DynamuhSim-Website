# Tích hợp robot thật PBL6

## ROS Jazzy trên Jetson

Jetson dùng domain 0. Overlay ưu tiên `~/dynamuhsim_ros2_ws/install` trước `~/ydlidar_ros2_ws/install` và `/opt/ros/jazzy`. Các file launch `dynamuhsim_navigation` trong overlay là symlink tới Hardware. Bản chạy khi kiểm tra là `slam.launch.py` với ICP odometry và camera. Server `/navigate_to_pose`, AMCL và Collision Monitor vắng mặt trên graph này.

| Nguồn | Topic | Kiểu ROS | QoS publisher | Frame mẫu | Hạn bridge |
|---|---|---|---|---|---|
| ESP32 | `/dynamuhsim/diagnostics` | `diagnostic_msgs/msg/DiagnosticArray` | Best effort, volatile | rỗng | 3 s |
| IMU | `/dynamuhsim/imu/data_raw` | `sensor_msgs/msg/Imu` | Best effort, volatile | `imu_link` | 0,5 s |
| Encoder | `/dynamuhsim/joint_states` | `sensor_msgs/msg/JointState` | Best effort, volatile | rỗng, định danh khớp theo tên | 0,5 s |
| ICP | `/odom` | `nav_msgs/msg/Odometry` | Best effort, volatile | `odom → base_footprint` | 1 s |
| LiDAR | `/scan` | `sensor_msgs/msg/LaserScan` | Reliable, volatile | `laser_frame` | 1 s |
| RGB | `/camera/camera/color/image_raw` | `sensor_msgs/msg/Image` | Reliable, transient local | `camera_color_optical_frame` | 1 s |
| Depth | `/camera/camera/depth/image_rect_raw` | `sensor_msgs/msg/Image` | Reliable, transient local | `camera_depth_optical_frame` | 1 s |
| Bản đồ SLAM | `/map` | `nav_msgs/msg/OccupancyGrid` | Reliable, transient local | `map` | 300 s |
| SLAM pose | `/pose` | `geometry_msgs/msg/PoseWithCovarianceStamped` | Reliable, volatile | `map` theo cấu hình, chưa nhận mẫu | 2 s |
| AMCL | `/amcl_pose` | `geometry_msgs/msg/PoseWithCovarianceStamped` | Không có publisher trong phiên SLAM | `map` theo cấu hình | 2 s |
| TF | `/tf`, `/tf_static` | `tf2_msgs/msg/TFMessage` | Reliable, volatile / transient local | Tra `map → base_link` | 2 s |

Vận tốc tịnh tiến dùng m/s, góc của vận tốc dùng rad/s. Goal HTTP dùng tọa độ mét và yaw độ. Bridge tính tuổi từ ROS timestamp và thời gian monotonic kể từ lúc nhận. Backend cộng thời gian lưu cache. Dữ liệu sensor và cổng cấp quyền có điều kiện độ mới riêng.

## Định tuyến và lease

Theo cấu hình Navigation của Hardware, luồng Nav2 qua `/cmd_vel_nav → velocity_smoother → /cmd_vel_smoothed → command_multiplexer → /cmd_vel_mux → CommandOwner`. Với `use_traversability_safety`, CommandOwner đưa `TwistStamped` qua `/traversability/velocity_limit → collision_monitor → /traversability/collision_checked`. CommandOwner kiểm tra phản hồi trước khi phát `Twist` cuối lên `/dynamuhsim/cmd_vel`. Các endpoint monitor phải khớp và lifecycle phải Active. Cổng Auto yêu cầu graph Nav2, AMCL, TF và map hợp lệ. Các publisher teleop tại đầu vào mux hoặc một action client ROS khác sẽ khóa Auto. Phần cứng tiếp tục giám sát thời hạn lệnh và quyền phát cuối.

Action Jazzy `/navigate_to_pose` dùng `nav2_msgs/action/NavigateToPose`. Bridge gửi `PoseStamped` frame `map`, đọc feedback tiến độ, nhận trạng thái terminal từ goal handle, hủy theo handle. Web và Android dùng cùng API backend và dead-man 200 ms. Backend xác nhận đã chuyển yêu cầu STOP sang Jetson. PWM bằng 0 sau yêu cầu là bằng chứng từ firmware. Trạng thái dừng vật lý vẫn cần xác nhận độc lập.

## Jetson

Đồng bộ file code từ bản nguồn. Các lệnh sau chỉ sao chép file được thay đổi.

```bash
cd ~/DynamuhSim-Website/pbl6-web-bridge
install -m 0644 jetson_bridge/{navigation,ros_node,runtime,service,telemetry}.py ~/pbl6-web-bridge/jetson_bridge/
install -m 0644 jetson_bridge/{start.sh,.env.example} ~/pbl6-web-bridge/jetson_bridge/
install -m 0644 backend/app/schemas/robot.py ~/pbl6-web-bridge/backend/app/schemas/robot.py
```

Ở phiên bảo trì, dùng chính overlay ROS Jazzy đã kiểm chứng trên Jetson. Sau khi dừng bridge cũ theo quy trình vận hành, có thể mở bridge ở chế độ đọc để kiểm tra telemetry.

```bash
source /opt/ros/jazzy/setup.bash
source ~/dynamuhsim_ros2_ws/install/setup.bash
export ROS_DOMAIN_ID=0
cd ~/pbl6-web-bridge
bash jetson_bridge/start.sh --readonly
```

Khi nghiệm thu quyền điều khiển thật, dùng tùy chọn Hardware `external_command_owner:=true` cùng `use_traversability_safety:=true` để duy trì một nguồn phát cuối. Xác nhận không còn teleop trên topic motor, đúng topic odometry và Collision Monitor Active. `--manual` giữ Auto khóa. `--control` đọc cờ `PBL6_ENABLE_NAVIGATION` từ tệp cấu hình riêng và vẫn yêu cầu nghiệm thu an toàn. Những bước nghiệm thu này chưa được chạy trên robot.

## Máy backend / web

Dùng bản Website đã cập nhật và token bridge hiện có trong cấu hình riêng của backend. Có thể truyền IP Jetson hiện tại bằng biến môi trường mà không chỉnh tệp riêng.

```bash
cd ~/DynamuhSim-Website
export PBL6_DATA_MODE=live ROBOT_PROVIDER=jetson_ros
export PBL6_JETSON_BRIDGE_URL=http://10.145.89.12:8765
docker compose build frontend backend
docker compose up -d --no-build --pull never --wait frontend backend
```

Android dùng địa chỉ máy backend trong cấu hình app. Build lại app từ thư mục `mobile` sau khi cài dependency bằng `npm ci`. Với cấu hình Expo phát triển sẵn có, dùng `npm run android` khi có Android SDK hoặc thiết bị đã kết nối.
