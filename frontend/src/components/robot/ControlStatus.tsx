import { useRobot } from "../../contexts/RobotContext";
import { driveBlocker, readableReason } from "../../services/controlMessages";
import type { RobotState } from "../../types/robot";

const STATE_LABEL: Record<RobotState, string> = {
  DEMO: "Demo", OFFLINE: "Mất kết nối robot", CONNECTING: "Đang kết nối…", STOPPED: "Đang dừng",
  MANUAL: "Lái tay", AUTONOMOUS: "Tự hành", FAULT: "Có lỗi",
};

/** Robot and link in one place, so a short network pause never needs its own banner. */
export function RobotChip() {
  const { connection, link, dataAgeMs, error, snapshot } = useRobot();
  const paused = link === "RECONNECTING" || link === "DEGRADED";
  const offline = !paused && (link === "OFFLINE" || connection === "OFFLINE");
  const tone = connection === "FAULT" ? "bad" : paused ? "warn" : offline || link === "CONNECTING" ? "off" : "ok";
  // The Jetson can answer while the motor board is off or a sensor is silent; each needs a different fix.
  const partly = offline && snapshot?.bridge?.connected === true
    ? (snapshot.status.hardwareConnected ? "Chưa sẵn sàng" : "Mạch motor chưa nối") : null;
  const label = connection === "FAULT" ? STATE_LABEL.FAULT : paused ? "Đang kết nối lại…" : partly ? partly
    : offline ? STATE_LABEL.OFFLINE : STATE_LABEL[connection];
  const age = paused && dataAgeMs != null ? ` Dữ liệu đã cũ ${(dataAgeMs / 1000).toFixed(1)} giây.` : "";
  return <span className={`state-chip ${tone}`} role="status" title={error ? `${readableReason(error)}${age}` : partly ? driveBlocker(snapshot) ?? undefined : undefined}><i aria-hidden="true" />{label}</span>;
}

/** Who is driving, on every page, with the way out next to it. */
export function ControlChip() {
  const { canOperate, owner, otherOwner, controlState, releaseControl, cancelNavigation, route } = useRobot();
  if (!canOperate) return null;
  // A route also holds between two stops, when nobody has control for a moment.
  if (route && route.phase !== "paused") return (
    <div className="control-chip mine" role="status">
      <span>Lộ trình {route.index + 1}/{route.stops.length}</span>
      <button type="button" onClick={cancelNavigation}>Tạm dừng</button>
    </div>
  );
  const elsewhere = controlState === "idle" && otherOwner !== null;
  const label = controlState === "acquiring" ? "Đang nhận quyền…"
    : controlState === "recovering" ? "Đang lấy lại quyền…"
    : owner === "manual" ? "Bạn đang lái"
    : owner === "autonomous" ? "Đang tự hành"
    : elsewhere ? "Người khác đang lái" : null;
  if (!label) return null;
  return (
    <div className={`control-chip ${owner ? "mine" : ""}`} role="status">
      <span>{label}</span>
      {(owner || controlState !== "idle") && !elsewhere && (
        <button type="button" onClick={owner === "autonomous" ? cancelNavigation : releaseControl}>
          {owner === "manual" ? "Trả quyền" : "Hủy"}
        </button>
      )}
    </div>
  );
}
