import { useRobot } from "../../contexts/RobotContext";
import { readableReason } from "../../services/controlMessages";
import { sensorReason } from "../../services/vietnamese";
import { Badge, num } from "../common/UI";

export function HardwareDiagnostics() {
  const { mode, snapshot } = useRobot();
  if (mode === "demo") return null;
  return <div>
    <p className="small muted">Nguồn dữ liệu: {snapshot?.bridge?.provider ?? "—"} · ROS domain: {snapshot?.bridge?.rosDomainId ?? "—"} · Cổng điều khiển: {snapshot?.control?.ready ? "sẵn sàng" : "đang khóa"}.</p>
    <p className="small muted">Mã STOP gần nhất: {snapshot?.control?.requestedStopId ?? "không có"} · Motor đã về 0: {snapshot?.control?.outputZeroObserved ? "có" : "chưa xác nhận"}.</p>
    <dl>
      {Object.entries(snapshot?.sensors ?? {}).map(([name, sensor]) => <div key={name}>
        <dt title={`${sensor.topic} · Cập nhật: ${sensor.updatedAt ?? "—"}`}>{name}</dt>
        <dd><Badge tone={sensor.valid ? "green" : "neutral"}>{sensor.valid ? "Mới" : "Chưa có"}</Badge> {num(sensor.ageMs, 0, "ms")} · {sensorReason(sensor.reason)}</dd>
      </div>)}
    </dl>
    {snapshot?.bridge?.error && <p className="small muted">{readableReason(snapshot.bridge.error)}</p>}
  </div>;
}
