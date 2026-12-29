from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Velocity(Model):
    vx: float
    vy: float
    wz: float


class Pose(Model):
    x: float
    y: float
    yaw: float


class Wheel(Model):
    wheel: Literal["FL", "FR", "RL", "RR"]
    rpm: float
    velocity: float
    angularVelocity: float | None = None  # measured rad/s; never PWM
    position: float | None = None  # measured rad


class IMU(Model):
    acceleration: tuple[float, float, float]
    angular: tuple[float, float, float]
    orientation: tuple[float, float, float] | None = None  # degrees, if actually measured


class Lidar(Model):
    ranges: list[float | None] = Field(max_length=20000)
    rate: float | None = None
    min: float
    max: float
    nearest: float | None = None
    angleMin: float = 0
    angleIncrement: float | None = None
    frame: str = ""


class OccupancyGrid(Model):
    width: int = Field(gt=0, le=4096)
    height: int = Field(gt=0, le=4096)
    resolution: float = Field(gt=0)
    origin: Pose
    frame: str
    cells: list[int] = Field(max_length=262144)


class SensorHealth(Model):
    available: bool = False
    valid: bool = False
    updatedAt: str | None = None
    timestampSource: Literal["ros", "receipt"] = "receipt"
    ageMs: float | None = Field(default=None, ge=0)
    state: Literal["LIVE", "STALE", "UNAVAILABLE", "FAULT"] = "UNAVAILABLE"
    reason: str = "No data received"
    topic: str = ""
    type: str = ""


class BridgeInfo(Model):
    provider: str = "demo"
    connected: bool = False
    rosDomainId: str | None = None
    nodes: list[str] = Field(default_factory=list, max_length=256)
    diagnostics: dict[str, str] = Field(default_factory=dict)
    error: str | None = None
    # Link/session metadata (all optional; omitted by legacy peers).
    bootId: str | None = Field(default=None, max_length=64)  # bridge process instance
    sequence: int | None = Field(default=None, ge=0)  # per-boot snapshot counter
    link: Literal["LIVE", "DEGRADED", "OFFLINE"] | None = None  # backend <-> bridge link state
    lastContactAgeMs: float | None = Field(default=None, ge=0)  # backend monotonic age of last good poll
    rttMs: float | None = Field(default=None, ge=0)  # last successful /snapshot round trip
    clockSkewMs: float | None = None  # Jetson wall clock minus backend wall clock (estimate)
    sourceTimestamp: str | None = None  # Jetson wall-clock timestamp of the snapshot
    profile: str | None = Field(default=None, max_length=32)  # effective network profile


class Camera(Model):
    rgb: bool = False
    depth: bool = False
    fps: float | None = None
    rgbUrl: str | None = None
    depthUrl: str | None = None


class TrackedObject(Model):
    id: int
    label: str
    confidence: float = Field(ge=0, le=1)
    distance: float = Field(ge=0)
    velocity: float
    risk: Literal["High", "Medium", "Low"]
    box: tuple[float, float, float, float]
    position: tuple[float, float] | None = None
    predicted: list[tuple[float, float]]


class SocialTrack(Model):
    id: int
    position: tuple[float, float]
    history: list[tuple[float, float]] = Field(default_factory=list, max_length=64)
    predicted: list[tuple[float, float]] = Field(default_factory=list, max_length=64)
    heading: float | None = None  # degrees in map frame
    warming: bool = False
    held: bool = False


class SocialDecision(Model):
    """What the robot's social planner is doing right now (mecanum_social_grid/msg/SocialDecision)."""
    action: str = Field(default="", max_length=24)
    trackId: int | None = Field(default=None, ge=0)
    timeToMeeting: float | None = Field(default=None, ge=0)  # seconds
    conflict: float | None = Field(default=None, ge=0, le=1)  # chance of a meeting if the robot keeps going
    # Only social_profile jmid_risk: harm if it keeps going, and with the chosen way.
    risk: float | None = Field(default=None, ge=0, le=1)
    riskAfter: float | None = Field(default=None, ge=0, le=1)
    group: bool = False
    stuckSeconds: float = Field(default=0.0, ge=0)
    escape: str = Field(default="", max_length=24)


class FusedObject(Model):
    id: int = Field(ge=0)
    label: Literal["person", "object"] = "object"
    motion: Literal["static", "dynamic", "unknown"] = "unknown"
    sources: str = Field(default="", max_length=16)
    position: tuple[float, float]
    radius: float = Field(ge=0.0, le=5.0, default=0.25)
    speed: float = Field(ge=0.0, le=20.0, default=0.0)
    heading: float | None = None  # degrees in map frame
    confidence: int | None = Field(default=None, ge=0, le=100)


class Navigation(Model):
    mapping: bool = False
    localized: bool = False
    nav2: bool = False
    status: str = "Unavailable"
    goal: Pose | None = None
    poseAvailable: bool = False
    activeGoalId: str | None = None
    cancellation: str = "Not requested"
    acquireEnabled: bool = False
    goalSubmissionEnabled: bool = False
    plannedPath: list[Pose] = Field(default_factory=list, max_length=2000)
    pathFrame: str | None = None
    distanceRemaining: float | None = None
    navigationTime: float | None = None
    result: str | None = None


class ControlStatus(Model):
    enabled: bool = False
    ready: bool = False
    state: str = "OFFLINE"
    reason: str = "Physical control disabled"
    limits: tuple[float, float, float] = (.20, .15, .80)
    requestedStopId: str | None = None
    outputZeroObserved: bool = False
    physicalStopConfirmed: bool = False


class RobotStatus(Model):
    state: Literal["DEMO", "OFFLINE", "CONNECTING", "STOPPED", "MANUAL", "AUTONOMOUS", "FAULT"]
    robot: str
    hardwareConnected: bool = False
    rosConnected: bool = False
    ownership: Literal["manual", "autonomous"] | None = None
    battery: float | None = None
    voltage: float | None = None
    temperature: float | None = None
    moving: bool | None = None
    controlVerified: bool = False
    dataState: Literal["DEMO", "LIVE", "OFFLINE", "STALE", "UNAVAILABLE", "FAULT"] = "UNAVAILABLE"


class Room(Model):
    """Room marked on the robot (semantic_map in the Hardware repository), map frame, degrees."""
    name: str = Field(min_length=1, max_length=32)
    x: float
    y: float
    yaw: float


class Telemetry(Model):
    velocity: Velocity | None = None
    commanded: Velocity | None = None
    pose: Pose | None = None  # map frame only; odometry is separate
    odomPose: Pose | None = None
    wheels: list[Wheel] = Field(default_factory=list)
    imu: IMU | None = None
    lidar: Lidar | None = None
    map: OccupancyGrid | None = None
    keepoutMap: OccupancyGrid | None = None
    costmap: OccupancyGrid | None = None
    camera: Camera = Field(default_factory=Camera)
    tracks: list[TrackedObject] = Field(default_factory=list)
    socialTracks: list[SocialTrack] = Field(default_factory=list, max_length=64)
    socialDecision: SocialDecision | None = None
    fusedObjects: list[FusedObject] = Field(default_factory=list, max_length=128)
    aiAvailable: bool = False
    rooms: list[Room] = Field(default_factory=list, max_length=300)
    navigation: Navigation = Field(default_factory=Navigation)


class RobotEvent(Model):
    id: str
    time: str
    level: Literal["info", "warning", "critical"]
    title: str
    detail: str


class NavigationCompletion(Model):
    """Confirmed terminal result from an owned NavigateToPose action."""
    goalId: str = Field(pattern=r"^[0-9a-f]{32}$")
    startedAt: AwareDatetime
    completedAt: AwareDatetime
    goal: Pose  # map frame, metres and yaw in degrees
    status: Literal["SUCCEEDED", "ABORTED", "CANCELED"] = "SUCCEEDED"
    reason: str | None = Field(default=None, max_length=256)


class Snapshot(Model):
    source: Literal["demo", "live", "unavailable"]
    timestamp: str
    status: RobotStatus
    telemetry: Telemetry | None = None
    events: list[RobotEvent] = Field(default_factory=list)
    navigationCompletions: list[NavigationCompletion] = Field(default_factory=list, max_length=64)
    sensors: dict[str, SensorHealth] = Field(default_factory=dict)
    bridge: BridgeInfo = Field(default_factory=BridgeInfo)
    control: ControlStatus = Field(default_factory=ControlStatus)
    # Content hash of each static grid in `telemetry` (keys: map, keepoutMap, costmap).
    # A grid may be omitted (null) when the receiver already holds that exact version.
    gridVersions: dict[str, str] | None = None
