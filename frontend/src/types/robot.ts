import type { NotificationList } from "../services/notifications";
export type DataMode = "demo" | "live";
export type RobotState =
  | "DEMO"
  | "OFFLINE"
  | "CONNECTING"
  | "STOPPED"
  | "MANUAL"
  | "AUTONOMOUS"
  | "FAULT";
export type Ownership = "manual" | "autonomous" | null;
/** Browser view of the data path (browser <-> backend <-> Jetson), separate from robot state. */
export type LinkState = "CONNECTING" | "CONNECTED" | "DEGRADED" | "RECONNECTING" | "OFFLINE";
export interface RobotVelocity {
  vx: number;
  vy: number;
  wz: number;
}
export interface RobotPose {
  x: number;
  y: number;
  yaw: number;
}
export interface WheelTelemetry {
  wheel: "FL" | "FR" | "RL" | "RR";
  rpm: number;
  velocity: number;
}
export interface IMUTelemetry {
  acceleration: [number, number, number];
  angular: [number, number, number];
  orientation: [number, number, number] | null;
}
export interface LidarScan {
  ranges: (number | null)[];
  rate: number | null;
  min: number;
  max: number;
  nearest: number | null;
  angleMin?: number;
  angleIncrement?: number | null;
  frame?: string;
}
export interface CameraStatus {
  rgb: boolean;
  depth: boolean;
  fps: number | null;
  rgbUrl: string | null;
  depthUrl: string | null;
}
export interface DetectionResult {
  id: number;
  label: string;
  confidence: number;
  distance: number;
  box: [number, number, number, number];
}
export interface TrackedObject extends DetectionResult {
  velocity: number;
  risk: "High" | "Medium" | "Low";
  position?: [number, number] | null;
  predicted: [number, number][];
}
export interface SocialTrack {
  id: number;
  position: [number, number];
  history: [number, number][];
  predicted: [number, number][];
  heading: number | null;
  warming: boolean;
  held: boolean;
}
/** What the social planner on the robot is doing. Risk, group and escape only come from social_profile jmid_risk. */
export interface SocialDecision {
  action: string;
  trackId: number | null;
  timeToMeeting: number | null;
  conflict: number | null;
  risk: number | null;
  riskAfter: number | null;
  group: boolean;
  stuckSeconds: number;
  escape: string;
}
export interface FusedObject {
  id: number;
  label: "person" | "object";
  motion: "static" | "dynamic" | "unknown";
  sources: string;
  position: [number, number];
  radius: number;
  speed: number;
  heading: number | null;
  confidence: number | null;
}
/** Marked on the robot with the Hardware room tools; read-only here. */
export interface Room {
  name: string;
  x: number;
  y: number;
  yaw: number;
}
export interface NavigationStatus {
  mapping: boolean;
  localized: boolean;
  nav2: boolean;
  status: string;
  goal: RobotPose | null;
  poseAvailable?: boolean;
  activeGoalId?: string | null;
  cancellation?: string;
  acquireEnabled?: boolean;
  goalSubmissionEnabled?: boolean;
  plannedPath?: RobotPose[];
  pathFrame?: string | null;
  distanceRemaining?: number | null;
  navigationTime?: number | null;
  result?: string | null;
}
export interface RobotEvent {
  id: string;
  time: string;
  level: "info" | "warning" | "critical";
  title: string;
  detail: string;
}
export interface RobotStatus {
  state: RobotState;
  robot: string;
  hardwareConnected: boolean;
  rosConnected: boolean;
  ownership: Ownership;
  battery: number | null;
  voltage: number | null;
  temperature: number | null;
  moving: boolean | null;
  controlVerified: boolean;
  dataState?: "DEMO" | "LIVE" | "OFFLINE" | "STALE" | "UNAVAILABLE" | "FAULT";
}
export interface Telemetry {
  velocity: RobotVelocity | null;
  commanded: RobotVelocity | null;
  pose: RobotPose | null;
  odomPose?: RobotPose | null;
  map?: OccupancyGrid | null;
  keepoutMap?: OccupancyGrid | null;
  costmap?: OccupancyGrid | null;
  wheels: WheelTelemetry[];
  imu: IMUTelemetry | null;
  lidar: LidarScan | null;
  camera: CameraStatus;
  tracks: TrackedObject[];
  socialTracks?: SocialTrack[];
  socialDecision?: SocialDecision | null;
  fusedObjects?: FusedObject[];
  aiAvailable?: boolean;
  rooms?: Room[];
  navigation: NavigationStatus;
}
export interface SensorHealth {
  available: boolean;
  valid: boolean;
  updatedAt: string | null;
  timestampSource?: "ros" | "receipt";
  ageMs: number | null;
  reason: string;
  state?: "LIVE" | "STALE" | "UNAVAILABLE" | "FAULT";
  topic: string;
  type: string;
}
export interface OccupancyGrid {
  width: number; height: number; resolution: number;
  origin: RobotPose; frame: string; cells: number[];
}
export interface Snapshot {
  source: "demo" | "live" | "unavailable";
  timestamp: string;
  status: RobotStatus;
  telemetry: Telemetry | null;
  events: RobotEvent[];
  notifications?: NotificationList;
  sensors?: Record<string, SensorHealth>;
  control?: { enabled: boolean; ready: boolean; state: string; reason: string; limits: [number, number, number]; requestedStopId: string | null; outputZeroObserved: boolean; physicalStopConfirmed: boolean };
  bridge?: {
    provider: string; connected: boolean; rosDomainId: string | null; nodes: string[];
    diagnostics: Record<string, string>; error: string | null;
    link?: "LIVE" | "DEGRADED" | "OFFLINE" | null; lastContactAgeMs?: number | null; rttMs?: number | null;
    clockSkewMs?: number | null; bootId?: string | null; sequence?: number | null; profile?: string | null;
    sourceTimestamp?: string | null;
  };
  /** Grid content versions; a listed grid sent as null/absent means "unchanged, reuse your copy". */
  gridVersions?: Record<string, string> | null;
}
export interface StopResult {
  delivered?: boolean;
  acknowledged: boolean;
  simulated: boolean;
  message: string;
}
export interface RobotDataProvider {
  subscribe(
    onData: (data: Snapshot) => void,
    onError: (message: string) => void,
    onLink?: (state: LinkState) => void,
  ): () => void;
  requestStop(): Promise<StopResult>;
}
export interface ChartSample {
  time: string;
  ax: number | null;
  ay: number | null;
  az: number | null;
  wx: number | null;
  wy: number | null;
  wz: number | null;
  FL: number | null;
  FR: number | null;
  RL: number | null;
  RR: number | null;
  cmdVx: number | null;
  fbVx: number | null;
  cmdVy: number | null;
  fbVy: number | null;
  cmdWz: number | null;
  fbWz: number | null;
}
