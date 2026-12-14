import React from "react";
import { Screen } from "../components/common/AppShell";
import { Label, SectionCard } from "../components/common/UI";
import { CameraPanel } from "../components/camera/CameraPanel";
import { SensorReadings } from "../components/robot/Telemetry";

export default function ManualControl() {
  return <Screen title="Manual Control">
    <CameraPanel />
    <SectionCard title="Drive Control" icon="game-controller-outline">
      <Label muted>Manual driving is unavailable in the mobile app.</Label>
    </SectionCard>
    <SensorReadings />
  </Screen>;
}
