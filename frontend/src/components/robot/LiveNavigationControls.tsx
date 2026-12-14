import { useState } from "react";
import { Flag } from "lucide-react";
import { useRobot } from "../../contexts/RobotContext";
import { operatorControl } from "../../services/control";
import { Button, Card } from "../common/UI";

export function LiveNavigationControls() {
  const { mode, canOperate, owner, selectedDriveMode, claim, halt, telemetry, snapshot } = useRobot();
  const [goal, setGoal] = useState({ x: "", y: "", yaw: "" });
  const [message, setMessage] = useState("");
  if (mode !== "live") return null;

  const nav = telemetry?.navigation;
  const auto = canOperate && selectedDriveMode === "autonomous";
  const canEdit = auto && owner === "autonomous" && snapshot?.status.ownership === "autonomous" &&
    nav?.goalSubmissionEnabled === true;
  const values = { x: Number(goal.x), y: Number(goal.y), yaw: Number(goal.yaw) };
  const validGoal = Object.values(goal).every(value => value.trim() && Number.isFinite(Number(value))) &&
    Math.abs(values.x) <= 100 && Math.abs(values.y) <= 100 && Math.abs(values.yaw) <= 180;

  return <Card title="Navigation Goal" icon={Flag}>
    <Button disabled={!auto || owner !== null || !nav?.acquireEnabled}
      onClick={() => void claim("autonomous")}>Acquire autonomous control</Button>
    <div className="grid grid-three">
      {(["x", "y", "yaw"] as const).map((key) => <label className="field" key={key}>
        {key === "yaw" ? "Yaw (°)" : `${key.toUpperCase()} (m)`}
        <input type="number" value={goal[key]} disabled={!canEdit} step="0.1"
          onChange={event => setGoal({ ...goal, [key]: event.target.value })} />
      </label>)}
    </div>
    <div className="button-row">
      <Button disabled={!canEdit || !validGoal} onClick={() => {
        void operatorControl.goal(values).then(result => setMessage(result.message)).catch(error => setMessage(String(error)));
      }}>Send goal</Button>
      <Button disabled={!canEdit} onClick={() => {
        void operatorControl.cancelGoal().then(result => { setMessage(result.message); halt(); })
          .catch(error => { setMessage(String(error)); halt(); });
      }}>Cancel goal</Button>
    </div>
    <p className="small muted" role="status">{message || nav?.result || nav?.status || "Navigation unavailable"}</p>
  </Card>;
}
