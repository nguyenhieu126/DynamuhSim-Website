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
  const { snapshot, connection } = useRobot();
  const t = snapshot?.telemetry;
  const source = (key: string) => snapshot?.sensors?.[key]?.state ?? "UNAVAILABLE";
  return <>
    {!!connection && <Label muted>{connection}</Label>}
    <SectionCard title="Sensor Sources">
      {([["diagnostics", "ESP32"], ["imu", "IMU"], ["encoders", "Encoders"], ["odom", "Odometry"],
        ["lidar", "LiDAR"], ["rgb", "RGB"], ["depth", "Depth"], ["map", "Map"],
        ["localization", "AMCL"], ["slam_pose", "SLAM Pose"]]).map(([key, label]) =>
        <KeyValue key={key} label={label} value={source(key)} />)}
      {snapshot?.control?.requestedStopId && <>
        <KeyValue label="STOP request" value="Received by Jetson" />
        <KeyValue label="PWM zero observed" value={snapshot.control.outputZeroObserved ? "Yes" : "Unconfirmed"} />
        <KeyValue label="Physical stop" value={snapshot.control.physicalStopConfirmed ? "Confirmed" : "Unconfirmed"} />
      </>}
    </SectionCard>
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
