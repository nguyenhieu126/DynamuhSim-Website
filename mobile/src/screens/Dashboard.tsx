import React from "react";
import { View } from "react-native";
import { router } from "expo-router";
import { Screen } from "../components/common/AppShell";
import { Action, Label, SectionCard, StatCard, styles } from "../components/common/UI";
import { CameraPanel } from "../components/camera/CameraPanel";
import { MapPanel } from "../components/mapping/MapPanel";
import { SensorStatusCard } from "../components/robot/Telemetry";
import { EventTimeline } from "../components/robot/EventTimeline";
import { useRobot } from "../contexts/RobotContext";

export default function Dashboard() {
  const { snapshot, connection } = useRobot();
  const status = snapshot?.status;
  const velocity = snapshot?.telemetry?.velocity;
  return <Screen>
    {connection && <Label muted>{connection}</Label>}
    <View style={styles.grid}>
      <StatCard label="Robot Status" value={status?.state ?? "OFFLINE"} icon="wifi" />
      <StatCard label="Battery" value={status?.battery == null ? "N/A" : status.battery + "%"} icon="battery-half" />
      <StatCard label="Speed" value={velocity ? Math.hypot(velocity.vx, velocity.vy).toFixed(2) + " m/s" : "N/A"} icon="speedometer-outline" />
      <StatCard label="Operating Mode" value={status?.ownership ?? "N/A"} icon="layers-outline" />
    </View>
    <CameraPanel />
    <SectionCard title="SLAM Map (2D)" icon="map-outline" aside={<Action onPress={() => router.push("/map")}>Open map ↗</Action>}><MapPanel /></SectionCard>
    <SectionCard title="System Connections">
      <SensorStatusCard name="Jetson Orin Nano" />
      <SensorStatusCard name="ESP32-S3" />
      <SensorStatusCard name="ROS 2 Jazzy" />
    </SectionCard>
    <EventTimeline />
  </Screen>;
}
