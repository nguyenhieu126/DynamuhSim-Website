import { expect, it } from "vitest";
import { ControlError } from "./control";
import { describeControlProblem, navigationFailure, readableReason } from "./controlMessages";

it.each([
  [423, "Control dead-man expired", true],
  [409, "Lease expired; acquire fresh ownership", true],
  [422, "Stale/future browser command timestamp", true],
  [503, "Jetson operation unavailable; ownership must be reacquired", true],
  [401, "Control authority expired; acquire control again.", true],
  [423, "Control not ready: imu: Stale data", true],
  [423, "Operator STOP requested", false],
  [409, "Another operator is controlling the robot", false],
  [409, "Control lease changed; acquire fresh ownership", false],
  [423, "Navigation stopped: localization lost", false],
  [423, "Publisher conflict", false],
  [403, "This account cannot operate the robot.", false],
])("HTTP %i %s: recover by itself = %s, without codes in the text", (status, detail, retry) => {
  const problem = describeControlProblem(new ControlError(status, detail));
  expect(problem.retry).toBe(retry);
  expect(`${problem.title} ${problem.detail}`).not.toMatch(/HTTP|\b4\d\d\b|\b5\d\d\b|\blease\b|ownership|dead-man/i);
});

it("treats a timeout or network failure as a dropped link", () => {
  expect(describeControlProblem(new DOMException("signal timed out", "TimeoutError")).retry).toBe(true);
});

it("names the sensors that block driving", () => {
  expect(readableReason("Control not ready: imu: Stale data; encoders: Stale data")).toBe("Chưa có dữ liệu mới từ IMU và encoder bánh xe.");
  expect(readableReason("Jetson bridge unavailable (TimeoutError)")).toBe("Robot không trả lời.");
  expect(readableReason(null)).toBe("Robot chưa kết nối.");
});

it.each([
  ["Live control disabled in backend configuration", /cấu hình/],
  ["Live control disabled by backend operator gate", /cấu hình/],
  ["Connection changed; acquire new lease", /sẵn sàng nhận quyền/],
  ["Telemetry is stale or backend clock differs by more than 5 seconds.", /Đồng hồ/],
  ["WebSocket unavailable. Live control remains disabled.", /Máy chủ chưa trả lời/],
])("translates the robot status %s", (reason, expected) => {
  expect(readableReason(reason)).toMatch(expected);
});

it("explains a failed run without raw Nav2 text", () => {
  expect(navigationFailure("Aborted (Nav2 error 204)")).toBe("Nav2 báo lỗi 204. Hãy thử một điểm khác.");
  expect(navigationFailure("Aborted")).not.toMatch(/Aborted/);
});
