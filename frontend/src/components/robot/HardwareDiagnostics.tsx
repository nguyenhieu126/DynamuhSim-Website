import { useRobot } from "../../contexts/RobotContext";
import { Badge, num } from "../common/UI";

export function HardwareDiagnostics() {
  const { mode, snapshot } = useRobot();
  if (mode === "demo") return null;
  return <div>
    <p className="small muted">Provider: {snapshot?.bridge?.provider ?? "N/A"} · ROS domain: {snapshot?.bridge?.rosDomainId ?? "N/A"}. Configuration is backend-only; operator gate: {snapshot?.control?.ready ? "ready" : "locked"}.</p>
    <p className="small muted">STOP request: {snapshot?.control?.requestedStopId ?? "none"} · Applied PWM zero observed: {snapshot?.control?.outputZeroObserved ? "yes" : "unconfirmed"} · Physical stop: unconfirmed.</p>
    <dl>
      {Object.entries(snapshot?.sensors ?? {}).map(([name, sensor]) => <div key={name}>
        <dt title={`${sensor.topic} · Last update: ${sensor.updatedAt ?? "N/A"}`}>{name}</dt>
        <dd><Badge tone={sensor.valid ? "green" : "neutral"}>{sensor.valid ? "Fresh" : "N/A"}</Badge> {num(sensor.ageMs, 0, "ms")} · {sensor.reason}</dd>
      </div>)}
    </dl>
    <p className="small muted">{snapshot?.bridge?.error || "Physical motor stoppage remains unconfirmed."}</p>
  </div>;
}
