import { useRobot } from "../../contexts/RobotContext";
import { describeDecision } from "../../services/socialDecision";
import { Badge } from "../common/UI";

/** One line on what the robot does about the people around it. Nothing without a running social planner. */
export function SocialDecisionLine() {
  const decision = useRobot().telemetry?.socialDecision;
  if (!decision) return null;
  const { title, detail, tone, stuck } = describeDecision(decision);
  return (
    <p className="social-decision" role={stuck ? "status" : undefined}>
      <Badge tone={tone}>{title}</Badge>
      <span className="muted small">{detail}</span>
    </p>
  );
}
