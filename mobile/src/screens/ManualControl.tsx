import React from "react";
import { Screen } from "../components/common/AppShell";
import { Action, Label, Row, SectionCard } from "../components/common/UI";
import { CameraPanel } from "../components/camera/CameraPanel";
import { SensorReadings } from "../components/robot/Telemetry";
import { useRobot } from "../contexts/RobotContext";
import { useDriveControl } from "./useDriveControl";

const keys = [
  ["Forward", { vx: 1, vy: 0, wz: 0 }],
  ["Backward", { vx: -1, vy: 0, wz: 0 }],
  ["Left", { vx: 0, vy: 1, wz: 0 }],
  ["Right", { vx: 0, vy: -1, wz: 0 }],
  ["Rotate left", { vx: 0, vy: 0, wz: 1 }],
  ["Rotate right", { vx: 0, vy: 0, wz: -1 }],
] as const;

export default function ManualControl() {
  const control = useDriveControl();
  const { canStop, notice } = useRobot();
  return <Screen title="Robot Control">
    <CameraPanel />
    <SectionCard title="Drive Control" icon="game-controller-outline">
      <Row>
        <Action disabled={!control.canOperate} tone={control.selected === "manual" ? "primary" : "neutral"}
          onPress={() => control.select("manual")}>Manual</Action>
        <Action disabled={!canStop} tone="danger" onPress={control.stop}>STOP</Action>
      </Row>
      {control.selected && <Action disabled={!control.owner && !control.canAcquire}
        onPress={control.owner ? control.release : () => void control.acquire()}>
        {control.owner ? "Release control" : "Acquire live manual control"}
      </Action>}
      {control.selected === "manual" && keys.map(([label, vector]) =>
        <Action key={label} disabled={!control.canDrive} onPressIn={() => control.press(vector)}
          onPressOut={control.unpress}>{label}</Action>
      )}
      {!!control.message && <Label muted>{control.message}</Label>}
      {!!notice && <Label muted accessibilityLiveRegion="polite">{notice}</Label>}
    </SectionCard>
    <SensorReadings />
  </Screen>;
}
