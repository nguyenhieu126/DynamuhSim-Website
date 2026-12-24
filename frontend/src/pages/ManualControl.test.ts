import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, expect, it, vi } from "vitest";
import ManualControl from "./ManualControl";

const robot = vi.hoisted(() => ({
  canOperate: true, owner: null as string | null, otherOwner: null as string | null, controlState: "idle", link: "CONNECTED", telemetry: null,
  takeControl: vi.fn(), releaseControl: vi.fn(),
  snapshot: { status: { controlVerified: true, ownership: null as string | null, temperature: null, hardwareConnected: true },
    control: { reason: "Control blocked: imu: Stale data", limits: [0.8, 0.8, 4] }, bridge: { error: null, connected: true } },
}));
vi.mock("../contexts/RobotContext", () => ({ useRobot: () => robot }));
vi.mock("../hooks/useManualControl", () => ({ useManualControl: () => ({ enabled: robot.owner === "manual" }) }));
vi.mock("../components/camera/CameraViewer", () => ({ CameraViewer: () => null }));
const render = () => renderToStaticMarkup(createElement(ManualControl));
const forwardDisabled = /<button[^>]*aria-label="Tiến \(W\)"[^>]*disabled/;
const take = (attribute: string) => new RegExp(`<button${attribute}[^>]*>Nhận quyền lái</button>`);

beforeEach(() => {
  Object.assign(robot, { owner: null, otherOwner: null, controlState: "idle", canOperate: true });
  Object.assign(robot.snapshot.status, { controlVerified: true, ownership: null });
});

it("needs one step to take control and never does it by itself", () => {
  expect(render()).toMatch(take("(?![^>]*disabled)"));
  expect(render()).toMatch(forwardDisabled);
  expect(robot.takeControl).not.toHaveBeenCalled();
  robot.owner = "manual";
  expect(render()).toContain("Bạn đang có quyền lái");
  expect(render()).toContain("Trả quyền lái");
  expect(render()).not.toMatch(forwardDisabled);
});

it("starts every session at 25 percent speed", () => {
  expect(render()).toMatch(/<input(?=[^>]*id="speed")(?=[^>]*value="25")[^>]*>/);
  expect(render()).toContain("25% · 0.20 m/s");
});

it("says in plain words why driving is not possible", () => {
  robot.snapshot.status.controlVerified = false;
  expect(render()).toContain("Chưa có dữ liệu mới từ IMU.");
  expect(render()).toMatch(take("(?=[^>]*disabled)"));
  robot.snapshot.status.controlVerified = true;
  robot.otherOwner = "manual";
  expect(render()).toContain("Người khác đang lái.");
  robot.canOperate = false;
  expect(render()).toContain("Chỉ tài khoản Quản trị viên và Người vận hành được lái.");
});
