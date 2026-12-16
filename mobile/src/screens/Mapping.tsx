import React, { useState } from "react";
import { TextInput } from "react-native";
import { Screen } from "../components/common/AppShell";
import { Action, KeyValue, Label, Row, SectionCard } from "../components/common/UI";
import { MapPanel } from "../components/mapping/MapPanel";
import { useRobot } from "../contexts/RobotContext";

import { useTheme } from "../contexts/ThemeContext";
import { useDriveControl } from "./useDriveControl";

export default function Mapping() {
  const control = useDriveControl();
  const { colors } = useTheme();
  const [goal, setGoal] = useState({ x: "", y: "", yaw: "" });
  const values = { x: Number(goal.x), y: Number(goal.y), yaw: Number(goal.yaw) };
  const validGoal = Object.values(goal).every(value => value.trim() && Number.isFinite(Number(value))) &&
    Math.abs(values.x) <= 100 && Math.abs(values.y) <= 100 && Math.abs(values.yaw) <= 180;
  const telemetry = useRobot().snapshot?.telemetry;
  const pose = telemetry?.pose;
  return <Screen title="Mapping & Navigation">
    <SectionCard title="SLAM Map (2D)" icon="map-outline">
      <MapPanel />
      <KeyValue label="Pose (map)" value={pose ? [pose.x.toFixed(2), pose.y.toFixed(2), pose.yaw.toFixed(1) + "°"].join(" / ") : "N/A"} />
    </SectionCard>
    <SectionCard title="Navigation">
      <KeyValue label="Status" value={telemetry?.navigation.status ?? "Unavailable"} />
      <KeyValue label="Localization" value={telemetry?.navigation.localized ? "Confirmed" : "Unavailable"} />
    </SectionCard>
    <SectionCard title="Navigation Goal">
      {control.selected !== "autonomous" ?
        <Action disabled={!control.canOperate} onPress={() => control.select("autonomous")}>Auto</Action> :
        <Action disabled={!control.owner && !control.canAcquire}
          onPress={control.owner ? control.release : () => void control.acquire()}>
          {control.owner ? "Release control" : "Acquire autonomous control"}
        </Action>}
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
      {!!control.message && <Label muted>{control.message}</Label>}
    </SectionCard>
  </Screen>;
}
