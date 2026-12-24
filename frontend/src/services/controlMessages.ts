import { ControlError } from "./control";
import type { Snapshot } from "../types/robot";

export type ControlProblem = {
  title: string;
  detail: string;
  /** True when taking control again may simply work: the link or a sensor hiccuped. */
  retry: boolean;
  /** No specific reason: the server or robot did not answer in time. */
  dropped?: boolean;
};

const SENSOR_NAMES: Record<string, string> = {
  imu: "IMU", encoders: "encoder bánh xe", diagnostics: "mạch motor (ESP32)",
};
const NAV_REASONS: Record<string, string> = {
  "localization lost": "robot mất định vị trên bản đồ", "robot position unavailable": "không có vị trí robot",
  "Nav2 not responding": "Nav2 không trả lời", "collision safety route not ready": "hệ thống chống va chạm chưa sẵn sàng",
  "map unavailable": "mất bản đồ", "another goal took over": "có mục tiêu khác chen vào",
};

/** Turns the robot's English status into one Vietnamese sentence. */
export function readableReason(reason: string | null | undefined): string {
  const text = (reason ?? "").replace(/^Control (not ready|blocked): /, "").trim();
  const sensors = [...text.matchAll(/\b(imu|encoders|diagnostics): /g)].map(match => SENSOR_NAMES[match[1]]);
  if (sensors.length) return `Chưa có dữ liệu mới từ ${sensors.join(" và ")}.`;
  if (/operator gate|disabled (by|in|or)\b|publishing disabled/i.test(text)) return "Chức năng điều khiển đang tắt trong cấu hình máy chủ hoặc robot.";
  if (/DEMO mode/i.test(text)) return "Máy chủ đang chạy chế độ DEMO, chưa nối với robot.";
  if (/clock/i.test(text)) return "Đồng hồ của máy tính và robot lệch nhau quá 5 giây.";
  if (/bridge (unavailable|response stale|has not connected)|hardware unavailable/i.test(text)) return "Robot không trả lời.";
  if (/telemetry|websocket|backend|fetch|abort|timed out/i.test(text)) return "Máy chủ chưa trả lời.";
  if (/STOP requested/i.test(text)) return "Robot đã dừng theo lệnh STOP.";
  if (/Publisher conflict/i.test(text)) return "Có chương trình khác đang điều khiển motor.";
  if (/Connection changed|dead-man|Mode changed|finished|cancellation/i.test(text)) return "Robot đang dừng, sẵn sàng nhận quyền mới.";
  if (!text || /not connected/i.test(text)) return "Robot chưa kết nối.";
  return `Robot chưa sẵn sàng (${text.replace(/[.!?]$/, "")}).`;
}

/** Why nobody can drive right now, or null when the robot is ready. */
export function driveBlocker(snapshot: Snapshot | null): string | null {
  if (snapshot?.status.controlVerified) return null;
  if (!snapshot || snapshot.source === "unavailable" || !snapshot.bridge?.connected) return "Robot không trả lời.";
  if (!snapshot.status.hardwareConnected) return "Mạch motor (ESP32) chưa kết nối. Kiểm tra nguồn và cáp của robot.";
  return readableReason(snapshot.control?.reason);
}

export function navigationFailure(result: string | null | undefined): string | undefined {
  if (!result) return undefined;
  const code = result.match(/Nav2 error (\d+)/)?.[1];
  if (code) return `Nav2 báo lỗi ${code}. Hãy thử một điểm khác.`;
  if (/rejected/i.test(result)) return "Nav2 không nhận mục tiêu này.";
  return "Nav2 dừng giữa chừng. Kiểm tra đường đi có bị chắn không.";
}

export function describeControlProblem(error: unknown): ControlProblem {
  const dropped = { title: "Mất kết nối, robot đã dừng", detail: "Robot tự dừng khi đường truyền bị ngắt.", retry: true, dropped: true };
  if (!(error instanceof ControlError)) return dropped;
  const { status, detail } = error;
  if (/bridge (unavailable|response stale|has not connected)|hardware unavailable/i.test(detail)) return dropped;
  if (/STOP requested/i.test(detail)) return { title: "Robot đã bị dừng", detail: "Có người bấm STOP. Hãy nhận quyền lại khi an toàn.", retry: false };
  if (/Another operator/i.test(detail)) return { title: "Người khác đang điều khiển", detail: "Hãy chờ họ trả quyền.", retry: false };
  if (/lease changed|already held/i.test(detail)) return { title: "Quyền lái đã chuyển sang tab khác", detail: "Robot đang được điều khiển từ một cửa sổ khác của tài khoản này.", retry: false };
  if (/Publisher conflict/i.test(detail)) return { title: "Chương trình khác đang điều khiển motor", detail: "Hãy tắt node điều khiển motor còn lại trên robot rồi nhận quyền lại.", retry: false };
  if (/Navigation stopped: /i.test(detail)) {
    const causes = detail.replace(/^.*Navigation stopped: /i, "").split(", ").map(cause => NAV_REASONS[cause] ?? cause);
    return { title: "Hành trình bị dừng", detail: `Lý do: ${causes.join(", ")}.`, retry: false };
  }
  if (/Prior navigation goal|Cancel\/finish current goal/i.test(detail)) return { title: "Mục tiêu trước chưa dừng hẳn", detail: "Hãy thử lại sau vài giây.", retry: true };
  if (/cancellation requested/i.test(detail)) return { title: "Đã hủy hành trình", detail: "Robot đã dừng.", retry: false };
  if (/Nav2 rejected|goal acceptance|goal transport|Invalid goal/i.test(detail)) return { title: "Nav2 không nhận mục tiêu", detail: "Hãy chọn một điểm robot tới được trong vùng trống của bản đồ.", retry: false };
  if (/Navigation|localization/i.test(detail)) return { title: "Chưa thể tự hành", detail: "Kiểm tra robot đã định vị trên bản đồ và Nav2 đang chạy.", retry: false };
  if (/not ready|blocked|disabled/i.test(detail)) return { title: "Robot chưa sẵn sàng", detail: readableReason(detail), retry: !/gate|disabled/i.test(detail) };
  if (status === 403) return { title: "Không được phép điều khiển", detail: "Tài khoản hoặc địa chỉ web này không có quyền điều khiển robot.", retry: false };
  if (status === 429) return { title: "Thao tác quá nhanh", detail: "Hãy chờ vài giây rồi thử lại.", retry: true };
  if (status === 401) return { title: "Phiên điều khiển đã hết hạn", detail: "Hãy nhận quyền lại để tiếp tục.", retry: true };
  return dropped;
}
