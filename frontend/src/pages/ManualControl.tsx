import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  Bot,
  Compass,
  Gamepad2,
  Gauge,
  RotateCcw,
  RotateCw,
  ShieldCheck,
} from "lucide-react";
import { useState } from "react";
import { useRobot } from "../contexts/RobotContext";
import { useManualControl, type Direction } from "../hooks/useManualControl";
import { LiveNavigationControls } from "../components/robot/LiveNavigationControls";
import { CameraViewer } from "../components/camera/CameraViewer";
import { RobotSummary, WheelTable } from "../components/robot/RobotSummary";
import { Badge, Button, Card, Notice, num } from "../components/common/UI";
const keys = [
  ["q", "Rotate Left", RotateCcw],
  ["w", "Forward", ArrowUp],
  ["e", "Rotate Right", RotateCw],
  ["a", "Left", ArrowLeft],
  ["d", "Right", ArrowRight],
  ["s", "Backward", ArrowDown],
] as const;
export default function ManualControl() {
  const [speed, setSpeed] = useState(100);
  const { active, press, release, enabled } = useManualControl(speed);
  const {
    mode,
    canOperate,
    owner,
    selectedDriveMode,
    selectDriveMode,
    claim,
    claimInProgress,
    command,
    telemetry: t,
    snapshot,
    requestStop,
  } = useRobot();
  const ownsManual = owner === "manual";
  const manualSelected = selectedDriveMode === "manual";
  const liveReady = snapshot?.status.controlVerified === true;
  const ownedElsewhere = mode === "live" && snapshot?.status.ownership != null && owner !== snapshot.status.ownership;
  const canAcquire = canOperate && manualSelected && !claimInProgress && owner === null &&
    !ownedElsewhere;
  const canRelease = canOperate && ownsManual;
  const controlBadge = !canOperate ? "Operator role required" : claimInProgress ? "Acquiring control" :
    enabled ? "Manual control acquired" : ownsManual ? "Awaiting robot confirmation" :
    canAcquire && (mode === "demo" || liveReady) ? "Ready to acquire" : "Robot not ready";
  return (
    <div className="page-stack">
      <RobotSummary />
      {!canOperate && <Notice>An Admin or Operator role is required to control the robot.</Notice>}
      <div className="grid manual-grid">
        <div className="page-stack">
          <CameraViewer variant="manual" />
          <div className="grid velocity-wheels">
            <Card title="Current Velocity" icon={Gauge}>
              <div className="velocity-list">
                {(["vx", "vy", "wz"] as const).map((k, i) => (
                  <div key={k}>
                    <i>{["vₓ", "vᵧ", "ω (yaw)"][i]}</i>
                    <strong className="mono">
                      {num(mode === "demo" ? command[k] : t?.velocity?.[k], 2)}{" "}
                      <small>{i === 2 ? "rad/s" : "m/s"}</small>
                    </strong>
                  </div>
                ))}
              </div>
            </Card>
            <Card title="Motor / Wheel Status" icon={Gauge}>
              <WheelTable />
            </Card>
          </div>
        </div>
        <div className="page-stack">
          <Card
            title="Drive Control"
            icon={Gamepad2}
            action={<Badge tone={enabled ? "green" : "purple"}>{controlBadge}</Badge>}
          >
            <div className="control-authorization">
              <span role="status">
                {!manualSelected ? "Select Manual to request drive control." :
                  claimInProgress ? "Waiting for the robot to accept your request." :
                  enabled ? "Hold a drive button or key to move." :
                  ownsManual ? "Waiting for fresh control status from Jetson." :
                  ownedElsewhere ? "Control is already held." :
                  canAcquire && (mode === "demo" || liveReady) ? "Manual selected. Acquire control to enable driving." :
                  snapshot?.control?.reason ?? "Live movement disabled"}
              </span>
              {canOperate && !manualSelected ? (
                <Button
                  variant="secondary"
                  onClick={() => selectDriveMode?.("manual")}
                >
                  Switch to Manual
                </Button>
              ) : null}
              <Button
                variant="primary"
                disabled={!canAcquire && !canRelease}
                onClick={() => void claim(ownsManual ? null : "manual")}
              >
                {ownsManual ? "Release control" : claimInProgress ? "Acquiring…" :
                  mode === "demo" ? "Enable demo control" : "Acquire live manual control"}
              </Button>
            </div>
            <div className="dpad" aria-label="Mecanum drive controls">
              {keys.map(([key, label, Icon]) => (
                <button
                  key={key}
                  className={`drive-key key-${key} ${active === key ? "held" : ""}`}
                  disabled={!enabled}
                  onPointerDown={(e) => {
                    e.preventDefault();
                    press(key as Direction);
                  }}
                  onPointerUp={release}
                  onPointerCancel={release}
                  onKeyDown={(e) => {
                    if ((e.key === " " || e.key === "Enter") && !e.repeat) {
                      e.preventDefault();
                      press(key);
                    }
                  }}
                  onKeyUp={(e) => {
                    if (e.key === " " || e.key === "Enter") release();
                  }}
                  onBlur={release}
                >
                  <Icon size={28} />
                  <span>{label}</span>
                  <kbd>({key.toUpperCase()})</kbd>
                </button>
              ))}
              <button
                className="dpad-center"
                aria-label="Request STOP"
                onClick={() => void requestStop()}
              >
                <Bot size={35} />
              </button>
            </div>
            <div className="keyboard-hint">
              <strong>Keyboard Hint</strong>
              <p>
                <kbd>W</kbd> <kbd>A</kbd> <kbd>S</kbd> <kbd>D</kbd> Move ·{" "}
                <kbd>Q</kbd> <kbd>E</kbd> Rotate
              </p>
              <span className="small muted">
                Hold to move. Release to stop. One direction at a time.
              </span>
            </div>
            <div className="speed-control">
              <label htmlFor="speed">
                <Gauge size={18} /> Speed{" "}
                <strong className="mono">{speed}%</strong>
              </label>
              <input
                id="speed"
                type="range"
                min="0"
                max="100"
                value={speed}
                disabled={!canOperate || mode === "live"}
                onChange={(e) => { if (canOperate && mode === "demo") setSpeed(+e.target.value); }}
              />
              <div className="speed-presets">
                {[25, 50, 60, 75, 100].map((v) => (
                  <Button
                    key={v}
                    disabled={!canOperate || mode === "live"}
                    variant={v === speed ? "primary" : "secondary"}
                    onClick={() => { if (canOperate && mode === "demo") setSpeed(v); }}
                  >
                    {v}%
                  </Button>
                ))}
              </div>
            </div>
          </Card>
          <LiveNavigationControls />
          <Card title="Safety Timeout" icon={ShieldCheck}>
            <p>
              {mode === "demo" ? "Demo watchdog:" : "Backend / Jetson dead-man:"} <b className="mono">{mode === "demo" ? "0.5 s" : "0.2 s"}</b> without fresh commands.
            </p>
            <p className="muted small">
              Stops on release, lost focus, hidden page, ownership change and
              route departure.
            </p>
            <Notice>
              Live output defaults to disabled. Operator authentication, fresh ownership
              and safety readiness are required; the ESP32 watchdog remains 300 ms.
            </Notice>
          </Card>
          <Card title="Telemetry" icon={Compass}>
            <div className="grid grid-four mini-metrics">
              <div>
                IMU yaw<strong>{num(t?.imu?.orientation?.[2], 1, "°")}</strong>
              </div>
              <div>
                Accel |a|
                <strong>
                  {num(t?.imu ? Math.hypot(...t.imu.acceleration) : null, 2, "m/s²")}
                </strong>
              </div>
              <div>
                LiDAR<strong>{num(t?.lidar?.rate, 1, "Hz")}</strong>
              </div>
              <div>
                Jetson temp
                <strong>{num(snapshot?.status.temperature, 1, "°C")}</strong>
              </div>
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}
