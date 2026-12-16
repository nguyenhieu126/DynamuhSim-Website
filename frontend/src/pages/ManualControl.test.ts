import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import ManualControl from "./ManualControl";

const robot = vi.hoisted(() => ({
  mode: "live", canOperate: true, owner: null as string | null, selectedDriveMode: "manual" as string | null,
  claimInProgress: false, claim: vi.fn(), selectDriveMode: vi.fn(), requestStop: vi.fn(),
  snapshot: { status: { controlVerified: true }, control: { ready: true, reason: "Operator STOP requested" } },
}));

vi.mock("../contexts/RobotContext", () => ({ useRobot: () => robot }));
vi.mock("../hooks/useManualControl", () => ({ useManualControl: () => ({ enabled: robot.owner === "manual" }) }));
vi.mock("../components/robot/RobotSummary", () => ({ WheelTable: () => null }));
vi.mock("../components/camera/CameraViewer", () => ({ CameraViewer: () => null }));

it("distinguishes Manual selection from acquiring and holding control", () => {
  const render = () => renderToStaticMarkup(createElement(ManualControl));
  const selected = render();
  expect(selected).not.toMatch(/Robot Status|Navigation Goal|Safety Timeout/);
  expect(selected).toContain("Manual selected");
  expect(selected).toContain("Ready to acquire");
  expect(selected).toMatch(/<input(?=[^>]*id="speed")(?![^>]*disabled)[^>]*>/);
  expect(selected).toMatch(/<button(?![^>]*disabled)[^>]*>25%<\/button>/);
  expect(selected).toContain("Acquire live manual control");
  expect(selected).toMatch(/<button[^>]*key-w[^>]*disabled/);
  expect(robot.claim).not.toHaveBeenCalled();

  robot.claimInProgress = true;
  expect(render()).toContain("Acquiring control");
  robot.claimInProgress = false;
  robot.owner = "manual";
  const acquired = render();
  expect(acquired).toContain("Manual control acquired");
  expect(acquired).toContain("Release control");
  expect(acquired).not.toMatch(/<button[^>]*key-w[^>]*disabled/);

  robot.owner = null;
  robot.selectedDriveMode = null;
  const unselected = render();
  expect(unselected).toContain("Switch to Manual");
  expect(unselected).toMatch(/<input(?=[^>]*id="speed")(?=[^>]*disabled)[^>]*>/);
});
