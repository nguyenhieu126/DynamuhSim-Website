import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, RotateCcw, RotateCw } from "lucide-react";
import { useEffect, useState } from "react";
import { useRobot } from "../contexts/RobotContext";
import { useManualControl, type Direction } from "../hooks/useManualControl";
import { CameraViewer } from "../components/camera/CameraViewer";
import { Button, num } from "../components/common/UI";
import { driveBlocker } from "../services/controlMessages";

// Same places as on the keyboard: Q W E above A S D.
const keys = [
  ["q", "Xoay trái", RotateCcw],
  ["w", "Tiến", ArrowUp],
  ["e", "Xoay phải", RotateCw],
  ["a", "Sang trái", ArrowLeft],
  ["s", "Lùi", ArrowDown],
  ["d", "Sang phải", ArrowRight],
] as const;
const presets = [25, 50, 75, 100];
/** The motors have no acceleration ramp, so every new driving session starts slow. */
const START_SPEED = 25;
/** Below this the motor controller lifts sideways and rotation to its own minimum speed. */
const MOTOR_MINIMUM_PERCENT = 40;

function Readouts() {
  const { telemetry: t, snapshot } = useRobot();
  const groups: [string, [string, string][]][] = [
    ["Vận tốc", [
      ["Tiến / lùi", num(t?.velocity?.vx, 2, "m/s")],
      ["Đi ngang", num(t?.velocity?.vy, 2, "m/s")],
      ["Xoay", num(t?.velocity?.wz, 2, "rad/s")],
    ]],
    ["Bánh xe", (["FL", "FR", "RL", "RR"] as const).map(wheel =>
      [wheel, num(t?.wheels.find(item => item.wheel === wheel)?.rpm, 0, "rpm")])],
    ["Robot", [
      ["Hướng", num(t?.imu?.orientation?.[2], 0, "°")],
      ["Vật cản", num(t?.lidar?.nearest, 2, "m")],
      ["Jetson", num(snapshot?.status.temperature, 0, "°C")],
    ]],
  ];
  return (
    <div className="readouts">
      {groups.map(([name, values]) => (
        <section key={name} aria-label={name}>
          <h2>{name}</h2>
          <dl>{values.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
        </section>
      ))}
    </div>
  );
}

export default function ManualControl() {
  const [speed, setSpeed] = useState(START_SPEED);
  const { active, press, release, enabled } = useManualControl(speed);
  const { canOperate, owner, controlState, recoveryCause, link, snapshot, takeControl, releaseControl } = useRobot();
  // Whenever control ends, the next start is slow again, also after an automatic reconnect.
  useEffect(() => {
    if (owner === "manual") return () => setSpeed(START_SPEED);
  }, [owner]);
  const ready = snapshot?.status.controlVerified === true;
  const elsewhere = !owner && snapshot?.status.ownership === "manual";
  const navigating = owner === "autonomous" || (!owner && snapshot?.status.ownership === "autonomous");
  const driving = owner === "manual";
  const waiting = controlState === "acquiring" || controlState === "recovering";
  const limit = snapshot?.control?.limits?.[0];

  const status = !canOperate ? "Chỉ tài khoản Quản trị viên và Người vận hành được lái."
    : controlState === "recovering" ? `${recoveryCause} Đang lấy lại quyền lái…`
    : controlState === "acquiring" ? "Đang chờ robot trả lời…"
    : driving ? (enabled ? "Giữ phím để chạy, thả ra là dừng." : link === "CONNECTED" ? "Đang chờ robot xác nhận…" : "Đang chờ dữ liệu mới…")
    : elsewhere ? "Người khác đang lái."
    : navigating ? "Nhận quyền lái sẽ dừng hành trình tự động đang chạy."
    : driveBlocker(snapshot) ?? "Robot sẵn sàng.";

  return (
    <div className="drive-layout">
      <div className="drive-main">
        <CameraViewer variant="manual" />
        <Readouts />
      </div>
      <section className={`drive-panel ${driving ? "driving" : ""}`} aria-label="Lái robot">
        <div className="drive-authority">
          <h2>{driving ? "Bạn đang có quyền lái" : waiting ? "Chờ một chút" : "Lái robot"}</h2>
          <p role="status">{status}</p>
          {driving ? (
            <Button onClick={releaseControl}>Trả quyền lái</Button>
          ) : (
            <Button variant="primary" disabled={!canOperate || waiting || elsewhere || !ready} onClick={() => void takeControl("manual")}>
              {controlState === "acquiring" ? "Đang nhận quyền…" : controlState === "recovering" ? "Đang lấy lại quyền…" : "Nhận quyền lái"}
            </Button>
          )}
        </div>
        <div className="drive-keys" aria-label="Phím lái">
          {keys.map(([key, label, Icon]) => (
            <button
              key={key}
              type="button"
              aria-label={`${label} (${key.toUpperCase()})`}
              className={`drive-key ${active === key ? "held" : ""}`}
              disabled={!enabled}
              onPointerDown={(e) => {
                e.preventDefault();
                press(key as Direction, "pointer");
              }}
              onPointerUp={() => release("pointer")}
              onPointerCancel={() => release("pointer")}
              onContextMenu={(e) => e.preventDefault()}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.repeat) {
                  e.preventDefault();
                  press(key, "button");
                }
              }}
              onKeyUp={(e) => {
                if (e.key === "Enter") release("button");
              }}
              onBlur={() => release("button")}
            >
              <kbd>{key.toUpperCase()}</kbd>
              <Icon size={26} aria-hidden="true" />
              <span>{label}</span>
            </button>
          ))}
        </div>
        <p className="drive-hint"><kbd>Space</kbd> dừng robot và trả quyền lái.</p>
        <div className="drive-speed">
          <label htmlFor="speed">Giới hạn tốc độ</label>
          <output htmlFor="speed">{speed}%{limit ? ` · ${(limit * speed / 100).toFixed(2)} m/s` : ""}</output>
          <input id="speed" type="range" min="5" max="100" step="5" value={speed} disabled={!canOperate}
            onChange={(e) => setSpeed(e.currentTarget.valueAsNumber)} />
          <div className="drive-presets">
            {presets.map((value) => (
              <button key={value} type="button" aria-pressed={value === speed} disabled={!canOperate} onClick={() => setSpeed(value)}>
                {value}%
              </button>
            ))}
          </div>
          {speed < MOTOR_MINIMUM_PERCENT && (
            <p>Ở mức này, đi ngang và xoay chạy theo tốc độ tối thiểu của motor nên nhanh hơn tiến / lùi.</p>
          )}
        </div>
      </section>
    </div>
  );
}
