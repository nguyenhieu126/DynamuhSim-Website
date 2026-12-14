import React from "react";
import { Screen } from "../components/common/AppShell";
import { KeyValue, Label, SectionCard } from "../components/common/UI";
import { CameraPanel } from "../components/camera/CameraPanel";
import { useRobot } from "../contexts/RobotContext";

export default function AI() {
  const telemetry = useRobot().snapshot?.telemetry;
  const tracks = telemetry?.aiAvailable ? telemetry.tracks : [];
  return <Screen title="AI Monitoring">
    <CameraPanel />
    <SectionCard title="Tracked Objects">
      {!tracks.length && <Label muted>{telemetry?.aiAvailable ? "No objects detected." : "AI inference unavailable."}</Label>}
      {tracks.map(track => <KeyValue key={track.id} label={track.label} value={(track.confidence * 100).toFixed(0) + "% · " + track.distance.toFixed(2) + " m"} />)}
    </SectionCard>
  </Screen>;
}
