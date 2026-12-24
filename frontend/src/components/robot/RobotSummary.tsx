import { Gauge, Layers, Wifi } from "lucide-react";
import { useRobot } from "../../contexts/RobotContext";
import { readableReason } from "../../services/controlMessages";
import { Metric, num } from "../common/UI";

const states = { DEMO: "Demo", OFFLINE: "Mất kết nối", CONNECTING: "Đang kết nối", STOPPED: "Đang dừng", MANUAL: "Lái tay", AUTONOMOUS: "Tự hành", FAULT: "Có lỗi" };

export function RobotMetrics() {
  const { snapshot, telemetry: t, owner, connection } = useRobot();
  const s = snapshot?.status;
  const driver = s?.ownership ? (owner === s.ownership ? "Bạn" : "Người khác") : "Không có";
  return (
    <div className="grid grid-three">
      <Metric
        label="Robot"
        value={states[connection]}
        detail={s?.hardwareConnected ? "Mạch motor đang trả lời" : "Mạch motor không trả lời"}
        icon={Wifi}
      />
      <Metric
        label="Tốc độ"
        value={num(t?.velocity ? Math.hypot(t.velocity.vx, t.velocity.vy) : null, 2, "m/s")}
        detail={`Xoay ${num(t?.velocity?.wz, 2, "rad/s")}`}
        icon={Gauge}
      />
      <Metric
        label="Người lái"
        value={driver}
        detail={s?.controlVerified ? "Sẵn sàng nhận lệnh" : readableReason(snapshot?.control?.reason ?? snapshot?.bridge?.error)}
        icon={Layers}
      />
    </div>
  );
}
