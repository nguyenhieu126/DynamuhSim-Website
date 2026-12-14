import React from "react";
import { Screen } from "../components/common/AppShell";
import { SensorReadings } from "../components/robot/Telemetry";

export default function Sensors() {
  return <Screen title="Sensors & Telemetry"><SensorReadings /></Screen>;
}
