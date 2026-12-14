import React, { useState } from "react";
import { TextInput } from "react-native";
import { Screen } from "../components/common/AppShell";
import { Action, Label, Row, SectionCard } from "../components/common/UI";
import { CameraPanel } from "../components/camera/CameraPanel";
import { SensorReadings } from "../components/robot/Telemetry";
import { useTheme } from "../contexts/ThemeContext";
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
  const { colors } = useTheme();
  const { canStop, notice } = useRobot();
  const [goal, setGoal] = useState({ x: "", y: "", yaw: "" });
  const values = { x: Number(goal.x), y: Number(goal.y), yaw: Number(goal.yaw) };
  const validGoal = Object.values(goal).every(value => value.trim() && Number.isFinite(Number(value))) &&
    Math.abs(values.x) <= 100 && Math.abs(values.y) <= 100 && Math.abs(values.yaw) <= 180;
  return <Screen title="Robot Control">
    <CameraPanel />
    <SectionCard title="Drive Control" icon="game-controller-outline">
      <Row>
        <Action disabled={!control.canOperate} tone={control.selected === "manual" ? "primary" : "neutral"}
          onPress={() => control.select("manual")}>Manual</Action>
        <Action disabled={!control.canOperate} tone={control.selected === "autonomous" ? "primary" : "neutral"}
          onPress={() => control.select("autonomous")}>Auto</Action>
        <Action disabled={!canStop} tone="danger" onPress={control.stop}>STOP</Action>
      </Row>
      {control.selected && <Action disabled={!control.owner && !control.canAcquire}
        onPress={control.owner ? control.release : () => void control.acquire()}>
        {control.owner ? "Release control" : control.selected === "manual" ? "Acquire live manual control" : "Acquire autonomous control"}
      </Action>}
      {control.selected === "manual" && keys.map(([label, vector]) =>
        <Action key={label} disabled={!control.canDrive} onPressIn={() => control.press(vector)}
          onPressOut={control.unpress}>{label}</Action>
      )}
      {control.selected === "autonomous" && <>
        <Row>
          {(["x", "y", "yaw"] as const).map(key => <TextInput key={key}
            accessibilityLabel={key === "yaw" ? "Yaw in degrees" : `${key.toUpperCase()} in metres`}
            placeholder={key === "yaw" ? "Yaw (°)" : `${key.toUpperCase()} (m)`}
            placeholderTextColor={colors.muted} style={{ color: colors.text, flex: 1, padding: 8 }}
            editable={control.canGoal} keyboardType="numbers-and-punctuation" value={goal[key]}
            onChangeText={text => setGoal({ ...goal, [key]: text })} />)}
        </Row>
        <Row>
          <Action disabled={!control.canGoal || !validGoal} onPress={() => void control.goal(values)}>Send goal</Action>
          <Action disabled={!control.canGoal} onPress={() => void control.goal(null)}>Cancel goal</Action>
        </Row>
      </>}
      {!!control.message && <Label muted>{control.message}</Label>}
      {!!notice && <Label muted accessibilityLiveRegion="polite">{notice}</Label>}
    </SectionCard>
    <SensorReadings />
  </Screen>;
}
