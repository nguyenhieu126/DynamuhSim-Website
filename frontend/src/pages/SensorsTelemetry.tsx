import { Activity, Camera, Cpu, Gauge, Radar } from "lucide-react";
import { useState } from "react";
import { useRobot } from "../contexts/RobotContext";
import { Badge, Card, DataTable, num } from "../components/common/UI";
import { TelemetryChart } from "../components/charts/TelemetryChart";
import { HardwareDiagnostics } from "../components/robot/HardwareDiagnostics";
import { LidarView } from "../components/mapping/LidarView";
import { CameraViewer } from "../components/camera/CameraViewer";
import { sensorStateLabel } from "../services/vietnamese";
const ranges = [
  ["10 giây", 10],
  ["1 phút", 60],
  ["5 phút", 300],
  ["15 phút", 900],
  ["1 giờ", 3600],
] as const;
export default function SensorsTelemetry() {
  const { telemetry: t, mode, snapshot } = useRobot();
  const [seconds, setSeconds] = useState(10);
  const [topics, setTopics] = useState("all");
  const showIMU = topics === "all" || topics === "imu";
  const showVision = topics === "all" || topics === "vision";
  return (
    <div className="page-stack">
      <div className="page-heading">
        <Activity />
        <div>
          <h1>Cảm biến</h1>
          <p>Dữ liệu cảm biến và trạng thái robot theo thời gian thực</p>
        </div>
      </div>
      <div className="telemetry-filters">
        <span>Khoảng thời gian:</span>
        <div className="segmented">
          {ranges.map(([label, sec]) => (
            <button
              key={sec}
              className={seconds === sec ? "active" : ""}
              onClick={() => setSeconds(sec)}
            >
              {label}
            </button>
          ))}
        </div>
        <label>
          Hiển thị:{" "}
          <select value={topics} onChange={(e) => setTopics(e.target.value)}>
            <option value="all">Tất cả</option>
            <option value="imu">IMU và encoder</option>
            <option value="vision">LiDAR và camera</option>
            <option value="power">Tình trạng hệ thống</option>
          </select>
        </label>
        <Badge tone={mode === "demo" ? "purple" : "neutral"}>
          {mode === "demo" ? "Mô phỏng" : "Số liệu đo thật"}
        </Badge>
      </div>
      {showIMU && (
        <div className="grid grid-two">
          <Card title="IMU – Gia tốc (m/s²)" icon={Activity}>
            <TelemetryChart
              seconds={seconds}
              unit="m/s²"
              series={[
                { key: "ax", label: "ax" },
                { key: "ay", label: "ay" },
                { key: "az", label: "az" },
              ]}
            />
          </Card>
          <Card title="IMU – Vận tốc góc (rad/s)" icon={Activity}>
            <TelemetryChart
              seconds={seconds}
              unit="rad/s"
              series={[
                { key: "wx", label: "ωx" },
                { key: "wy", label: "ωy" },
                { key: "wz", label: "ωz" },
              ]}
            />
          </Card>
        </div>
      )}
      {showVision && (
        <div className="grid grid-two">
          <Card title="Quét LiDAR (2D)" icon={Radar}>
            <div className="lidar-detail">
              <LidarView />
              <dl>
                <div>
                  <dt>Tầm đo</dt>
                  <dd>{t?.lidar ? `${t.lidar.min}–${t.lidar.max} m` : "—"}</dd>
                </div>
                <div>
                  <dt>Tần số quét</dt>
                  <dd>{num(t?.lidar?.rate, 1, "Hz")}</dd>
                </div>
                <div>
                  <dt>Số điểm mỗi lượt</dt>
                  <dd>{t?.lidar?.ranges.length ?? "—"}</dd>
                </div>
                <div>
                  <dt>Góc quét</dt>
                  <dd>{mode === "demo" ? "360°" : t?.lidar?.angleIncrement ? num(Math.abs(t.lidar.angleIncrement) * Math.max(0, t.lidar.ranges.length - 1) * 180 / Math.PI, 1, "°") : "—"}</dd>
                </div>
              </dl>
            </div>
          </Card>
          <CameraViewer variant="sensor" />
        </div>
      )}
      {showIMU && (
        <div className="grid grid-two">
          <Card title="Encoder bánh xe – RPM" icon={Gauge}>
            <TelemetryChart
              seconds={seconds}
              unit="RPM"
              series={(["FL", "FR", "RL", "RR"] as const).map((key) => ({
                key,
                label: key,
              }))}
            />
          </Card>
          <Card title="Motor – Lệnh và thực tế" icon={Gauge}>
            <TelemetryChart
              seconds={seconds}
              unit="m/s · rad/s"
              series={[
                { key: "cmdVx", label: "Lệnh vₓ", dashed: true },
                { key: "fbVx", label: "Đo vₓ" },
                { key: "cmdVy", label: "Lệnh vᵧ", dashed: true },
                { key: "fbVy", label: "Đo vᵧ" },
                { key: "cmdWz", label: "Lệnh ω", dashed: true },
                { key: "fbWz", label: "Đo ω" },
              ]}
            />
            <p className="small muted">
              So sánh vận tốc ra lệnh và vận tốc đo được. Biểu đồ chỉ có dữ liệu từ lúc
              mở trang, nên khoảng dài sẽ đầy dần.
            </p>
          </Card>
        </div>
      )}
      <div className="grid telemetry-summary">
        <Card title="Tình trạng cảm biến" icon={Activity}>
          <dl>
            {[["lidar", "LiDAR"], ["rgb", "Camera RGB"], ["depth", "Camera độ sâu"], ["imu", "IMU"], ["encoders", "Encoder (×4)"]].map(
              ([key, name]) => (
                <div key={name}>
                  <dt>{name}</dt>
                  <dd>
                    <Badge tone="neutral">
                      {mode === "demo" ? "Chưa kết nối" : sensorStateLabel[snapshot?.sensors?.[key]?.state ?? "UNAVAILABLE"]}
                    </Badge>
                  </dd>
                </div>
              ),
            )}
          </dl>
          <HardwareDiagnostics />
        </Card>
        <Card title="Các node ROS 2" icon={Cpu}>
          <dl>
            {(mode === "live" ? snapshot?.bridge?.nodes ?? [] : [
              "slam_toolbox",
              "nav2_controller",
              "detect_tracking",
              "micro_ros_agent",
              "robot_state_publisher",
            ]).map((name) => (
              <div key={name}>
                <dt className="mono">/{name}</dt>
                <dd>
                  <Badge>{snapshot?.bridge?.nodes.includes(name) ? "Đang chạy" : "Không thấy"}</Badge>
                </dd>
              </div>
            ))}
          </dl>
        </Card>
        <Card title="Tóm tắt trạng thái robot" icon={Camera}>
          <DataTable
            columns={["Thông số", "Giá trị"]}
            rows={[
              ["Trạng thái", { DEMO: "Demo", OFFLINE: "Mất kết nối", CONNECTING: "Đang kết nối", STOPPED: "Đang dừng", MANUAL: "Lái tay", AUTONOMOUS: "Tự hành", FAULT: "Có lỗi" }[snapshot?.status.state ?? "OFFLINE"]],
              ["Nhiệt độ Jetson", num(snapshot?.status.temperature, 1, "°C")],
              ["Vận tốc thẳng", num(t?.velocity?.vx, 2, "m/s")],
              ["Vận tốc góc", num(t?.velocity?.wz, 2, "rad/s")],
              [
                "Vị trí (ước tính)",
                t?.pose
                  ? `(${t.pose.x.toFixed(2)}, ${t.pose.y.toFixed(2)}, ${t.pose.yaw.toFixed(1)}°)`
                  : "—",
              ],
            ]}
          />
        </Card>
      </div>
    </div>
  );
}
