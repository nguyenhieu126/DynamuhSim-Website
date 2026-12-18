# ThingsBoard telemetry mapping

The adapter reads each fresh `TelemetryCache.snapshot()` under its existing
freshness policy. `TelemetryCache.receive()` already validates source messages,
converts signed wheel angular velocity to RPM and converts measured IMU
quaternions to degrees. The mapper uses those values directly. Simulator
snapshots use the same deployment schema and explicitly set `source="demo"`.

| ThingsBoard key | Source file and interface | Snapshot/system field | Unit | Availability |
|---|---|---|---|---|
| `data_source` | telemetry.py / snapshot() or simulator.py | source | text | live/demo |
| `robot_online` | telemetry.py / snapshot() | rosConnected, hardwareConnected, diagnostics health | boolean | Fresh ROS and ESP32 diagnostics |
| `ros_connected` | telemetry.py / snapshot() | status.rosConnected | boolean | ROS graph age ≤ 3 s |
| `esp32_connected` | telemetry.py / snapshot() | status.hardwareConnected, sensors.diagnostics | boolean | Fresh diagnostics with agent_connected=true |
| `imu_connected` | telemetry.py / snapshot() | sensors.imu, telemetry.imu | boolean | Fresh usable sample |
| `encoder_connected` | telemetry.py / snapshot() | sensors.encoders, telemetry.wheels | boolean | Fresh four-wheel RPM |
| `lidar_connected` | telemetry.py / snapshot() | sensors.lidar, telemetry.lidar | boolean | Fresh usable scan |
| `camera_connected` | telemetry.py / snapshot(), camera.py / CameraFrames | sensors.rgb, telemetry.camera.rgb | boolean | Fresh encoded RGB preview |
| `depth_connected` | telemetry.py / snapshot(), camera.py / CameraFrames | sensors.depth, telemetry.camera.depth | boolean | Fresh encoded depth preview |
| `rpm_fl` | telemetry.py / receive(), snapshot() | telemetry.wheels [FL].rpm | rev/min | Fresh encoder sample |
| `rpm_fr` | telemetry.py / receive(), snapshot() | telemetry.wheels [FR].rpm | rev/min | Fresh encoder sample |
| `rpm_rl` | telemetry.py / receive(), snapshot() | telemetry.wheels [RL].rpm | rev/min | Fresh encoder sample |
| `rpm_rr` | telemetry.py / receive(), snapshot() | telemetry.wheels [RR].rpm | rev/min | Fresh encoder sample |
| `imu_roll` | telemetry.py / euler(), snapshot() | telemetry.imu.orientation[0] | deg | Measured orientation available |
| `imu_pitch` | telemetry.py / euler(), snapshot() | telemetry.imu.orientation[1] | deg | Measured orientation available |
| `imu_yaw` | telemetry.py / euler(), snapshot() | telemetry.imu.orientation[2] | deg | Measured orientation available |
| `linear_vx` | telemetry.py / receive(), snapshot() | telemetry.velocity.vx | m/s | Fresh odometry |
| `linear_vy` | telemetry.py / receive(), snapshot() | telemetry.velocity.vy | m/s | Fresh odometry |
| `angular_wz` | telemetry.py / receive(), snapshot() | telemetry.velocity.wz | rad/s | Fresh odometry |
| `pose_x` | telemetry.py / receive(), snapshot() | telemetry.odomPose.x | m | Fresh odometry, odom frame |
| `pose_y` | telemetry.py / receive(), snapshot() | telemetry.odomPose.y | m | Fresh odometry, odom frame |
| `obstacle_distance` | telemetry.py / receive(), snapshot() | telemetry.lidar.nearest | m | Fresh scan with valid range |
| `jetson_cpu` | telemetry_mapper.py / SystemMetrics.read() | /proc/stat counter delta | % | Consecutive valid CPU counter reads |
| `jetson_ram` | telemetry_mapper.py / SystemMetrics.read() | MemTotal, MemAvailable in /proc/meminfo | % | Valid memory counters |
| `jetson_temperature` | telemetry_mapper.py / SystemMetrics.read() | CPU thermal zone maximum in /sys/class/thermal | °C | Readable CPU-labelled thermal zone |
| `actual_speed` (additional) | telemetry_mapper.py / map_snapshot() | hypot(telemetry.velocity.vx, telemetry.velocity.vy) | m/s | Both measured components fresh and finite |

LIVE availability depends on source data and the existing cache timestamps.
The cache picks odometry from `/odometry/filtered`, `/odom` or `/wheel/odom`
in that order when publishers match expected types. The actual selected source
is recorded in `sensors.odom.topic`. Odom coordinates can drift; use their
odom-frame meaning consistently when configuring the position chart.

IMU orientation can be unavailable, for example if the ROS IMU message marks
orientation covariance as unavailable. Sensor connectivity can therefore be true
even when the orientation fields are absent. Likewise, LiDAR can be connected
with no valid range return. Non-finite or unavailable numerical values are
omitted from the MQTT payload. ThingsBoard can retain prior Latest Telemetry
values for omitted numeric keys, so widgets must evaluate the point timestamp
and the corresponding connection status before displaying a current measurement.
CPU and RAM come from the local host running the LIVE adapter. CPU temperature
is selected from CPU-labelled Linux thermal zones, whose availability and
calibration must be confirmed on the target Jetson. System values in DEMO
are provided by the simulator and marked by `data_source=demo`.

LiDAR uses the existing nearest-return value only. The underlying ROS scan
remains available in the native snapshot; radar plotting is deferred until a
Dashboard JSON or a specific display contract is provided.
