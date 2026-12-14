import React from "react";
import { Screen } from "../components/common/AppShell";
import { KeyValue, SectionCard } from "../components/common/UI";
import { MapPanel } from "../components/mapping/MapPanel";
import { useRobot } from "../contexts/RobotContext";

export default function Mapping() {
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
  </Screen>;
}
