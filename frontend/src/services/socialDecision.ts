import type { SocialDecision } from "../types/robot";

/** What the social planner is doing, in words for the operator. Unknown codes are shown as they are. */
const actions: Record<string, string> = {
  KEEP: "Đi bình thường", GRID: "Đi bình thường", YIELD: "Đi chậm nhường người", STOP: "Đứng lại nhường người",
  LEFT: "Lách sang trái", RIGHT: "Lách sang phải", BACK: "Lùi lại nhường người", BASE: "Chưa có dự báo về người",
};
const escapes: Record<string, string> = {
  WAIT: "Đang chờ người phía trước đi khỏi", HOLD: "Đứng yên vì chưa có lối an toàn",
  GO: "Đi tiếp qua lối trống", GO_LEFT: "Vòng tránh bên trái", GO_RIGHT: "Vòng tránh bên phải",
  SIDE_LEFT: "Dịch ngang sang trái", SIDE_RIGHT: "Dịch ngang sang phải", BACK: "Lùi lại theo đường vừa đi",
};
const percent = (value: number) => `${Math.round(value * 100)} %`;

export interface DecisionText {
  title: string;
  detail: string;
  tone: "green" | "amber" | "red" | "neutral";
  stuck: boolean;
}

export function describeDecision(d: SocialDecision): DecisionText {
  const stuck = d.escape !== "" && d.escape !== "ASIDE" && d.stuckSeconds > 0;
  const aside = d.escape === "ASIDE"; // many people at once: stand at the side until they are through
  const title = aside ? "Nép sang bên, chờ đoàn người đi qua" : stuck ? (escapes[d.escape] ?? d.escape) : (actions[d.action] ?? d.action);
  const parts: string[] = [];
  if (stuck) parts.push(`không tiến được ${Math.round(d.stuckSeconds)} giây`);
  if (d.trackId != null) parts.push(`${d.group ? "nhóm có người" : "người"} #${d.trackId}`);
  if (!stuck && !aside && d.timeToMeeting != null) parts.push(`gặp sau ${d.timeToMeeting.toFixed(1).replace(".", ",")} giây nếu đi tiếp`);
  if (d.risk != null) {
    parts.push(d.riskAfter != null ? `rủi ro ${percent(d.risk)}, còn ${percent(d.riskAfter)} sau khi tránh` : `rủi ro ${percent(d.risk)}`);
  } else if (d.conflict != null) parts.push(`khả năng gặp ${percent(d.conflict)}`);
  const calm = d.action === "KEEP" || d.action === "GRID";
  return {
    title,
    detail: parts.length ? parts.join(" · ") : d.action === "BASE" ? "Robot chỉ né vật cản" : "Không có ai trên đường đi",
    tone: stuck ? (d.escape === "HOLD" ? "red" : "amber") : d.action === "BASE" ? "neutral" : calm ? "green" : "amber",
    stuck,
  };
}
