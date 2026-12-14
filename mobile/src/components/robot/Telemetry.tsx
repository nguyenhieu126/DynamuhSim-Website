import React from "react";
import { useRobot } from "../../contexts/RobotContext";
import { KeyValue, Label, SectionCard } from "../common/UI";

export function SensorStatusCard({ name }: { name: string }) {
  const { snapshot } = useRobot();
  const available = name.startsWith("Jetson") ? snapshot?.bridge?.connected
    : name.startsWith("ROS") ? snapshot?.status.rosConnected
    : snapshot?.status.hardwareConnected;
  return <KeyValue label={name} value={available ? "Confirmed" : "Unavailable"} />;
}

export function SensorReadings() {
  const t = useRobot().snapshot?.telemetry;
  return <>
    <SectionCard title="LiDAR">
      <KeyValue label="Scan rate" value={t?.lidar?.rate == null ? "N/A" : t.lidar.rate.toFixed(1) + " Hz"} />
      <KeyValue label="Nearest obstacle" value={t?.lidar?.nearest == null ? "N/A" : t.lidar.nearest.toFixed(2) + " m"} />
    </SectionCard>
    <SectionCard title="IMU">
      <KeyValue label="Acceleration (m/s²)" value={t?.imu?.acceleration.map(n => n.toFixed(2)).join(" / ") ?? "N/A"} />
      <KeyValue label="Angular velocity (rad/s)" value={t?.imu?.angular.map(n => n.toFixed(2)).join(" / ") ?? "N/A"} />
    </SectionCard>
    <SectionCard title="Wheel Encoders">
      {t?.wheels.length ? t.wheels.map(w => <KeyValue key={w.wheel} label={w.wheel} value={w.rpm == null ? "N/A" : w.rpm.toFixed(1) + " RPM"} />)
        : <Label muted>Wheel telemetry unavailable.</Label>}
    </SectionCard>
  </>;
}
