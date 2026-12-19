import { demoSnapshot } from "../data/demo";
import type { RobotDataProvider, Snapshot } from "../types/robot";

export const API_BASE = (import.meta.env.VITE_API_BASE_URL || "").replace(
  /\/$/,
  "",
);
export const demoProvider: RobotDataProvider = {
  subscribe(onData) {
    onData(demoSnapshot());
    const timer = window.setInterval(() => onData(demoSnapshot()), 500);
    return () => window.clearInterval(timer);
  },
  async requestStop() {
    return {
      acknowledged: false,
      simulated: true,
      message:
        "DEMO stopped locally. No physical stop was sent or acknowledged.",
    };
  },
};

// Fail closed at the network boundary. Invalid or incomplete live frames never reach a visualizer.
export function parseSnapshot(value: unknown): Snapshot {
  if (!value || typeof value !== "object")
    throw new Error("Invalid telemetry frame");
  const v = value as Snapshot;
  if (
    !["demo", "live", "unavailable"].includes(v.source) ||
    !Number.isFinite(Date.parse(v.timestamp)) ||
    !v.status ||
    !Array.isArray(v.events)
  )
    throw new Error("Invalid telemetry envelope");
  const s = v.status;
  if (v.source === "live" && s.state === "DEMO")
    throw new Error("Demo status cannot be presented as live telemetry");
  if (
    ![
      "DEMO",
      "OFFLINE",
      "CONNECTING",
      "STOPPED",
      "MANUAL",
      "AUTONOMOUS",
      "FAULT",
    ].includes(s.state) ||
    typeof s.robot !== "string" ||
    ![null, "manual", "autonomous"].includes(s.ownership) ||
    typeof s.hardwareConnected !== "boolean" ||
    typeof s.rosConnected !== "boolean" ||
    typeof s.controlVerified !== "boolean" ||
    ![true, false, null].includes(s.moving) ||
    ![s.battery, s.voltage, s.temperature].every(
      (n) => n === null || (typeof n === "number" && Number.isFinite(n)),
    )
  )
    throw new Error("Invalid robot status");
  if (
    v.events.some(
      (e) =>
        !e ||
        !["info", "warning", "critical"].includes(e.level) ||
        ![e.id, e.time, e.title, e.detail].every((x) => typeof x === "string"),
    )
  )
    throw new Error("Invalid event frame");
  if (v.sensors) for (const h of Object.values(v.sensors)) {
    if (!h || typeof h.valid !== "boolean" || typeof h.available !== "boolean" ||
      typeof h.reason !== "string" || (h.ageMs !== null && (typeof h.ageMs !== "number" || !Number.isFinite(h.ageMs) || h.ageMs < 0)))
      throw new Error("Invalid sensor health");
  }
  if (v.control && (
    ![v.control.enabled,v.control.ready,v.control.outputZeroObserved,v.control.physicalStopConfirmed].every(x=>typeof x === "boolean") ||
    !["OFFLINE","STOPPED","MANUAL","AUTONOMOUS","FAULT"].includes(v.control.state) ||
    !Array.isArray(v.control.limits) || v.control.limits.length !== 3 || v.control.limits.some(x=>!Number.isFinite(x) || x<=0)))
    throw new Error("Invalid control readiness");
  const t = v.telemetry;
  if (t) {
    const finite = (ns: unknown[]) =>
      ns.every((n) => typeof n === "number" && Number.isFinite(n));
    if (
      !t.camera ||
      !t.navigation ||
      !Array.isArray(t.wheels) ||
      !Array.isArray(t.tracks)
    )
      throw new Error("Incomplete telemetry frame");
    const vector = (a: unknown) => Array.isArray(a) && a.length === 3 && finite(a);
    for (const velocity of [t.velocity, t.commanded])
      if (velocity != null && !finite([velocity.vx, velocity.vy, velocity.wz]))
        throw new Error("Invalid velocity");
    for (const pose of [t.pose, t.odomPose, t.navigation.goal])
      if (pose != null && !finite([pose.x, pose.y, pose.yaw]))
        throw new Error("Invalid pose");
    if (t.imu && (!vector(t.imu.acceleration) || !vector(t.imu.angular) ||
      (t.imu.orientation != null && !vector(t.imu.orientation))))
      throw new Error("Invalid IMU data");
    if (t.lidar && (!Array.isArray(t.lidar.ranges) || t.lidar.ranges.length > 20000 ||
      !t.lidar.ranges.every(r => r === null || finite([r])) ||
      !finite([t.lidar.min, t.lidar.max]) ||
      ![t.lidar.rate, t.lidar.nearest, t.lidar.angleMin, t.lidar.angleIncrement].every(n => n == null || finite([n]))))
      throw new Error("Invalid LiDAR data");
    if ((t.wheels.length !== 0 && t.wheels.length !== 4) ||
      new Set(t.wheels.map(w => w.wheel)).size !== t.wheels.length ||
      t.wheels.some(w => !["FL", "FR", "RL", "RR"].includes(w.wheel) || !finite([w.rpm, w.velocity])))
      throw new Error("Invalid wheel data");
    if (t.navigation.plannedPath && (!Array.isArray(t.navigation.plannedPath) || t.navigation.plannedPath.length > 2000 ||
      t.navigation.plannedPath.some(p=>!finite([p.x,p.y,p.yaw])))) throw new Error("Invalid planned path");
    if (t.map && (!Number.isInteger(t.map.width) || !Number.isInteger(t.map.height) ||
      t.map.width <= 0 || t.map.height <= 0 || t.map.frame !== "map" ||
      !finite([t.map.resolution, t.map.origin?.x, t.map.origin?.y, t.map.origin?.yaw]) || t.map.resolution <= 0 ||
      !Array.isArray(t.map.cells) || t.map.cells.length > 262144 || t.map.cells.length !== t.map.width*t.map.height ||
      t.map.cells.some(c => !Number.isInteger(c) || c < -1 || c > 100)))
      throw new Error("Invalid occupancy grid");
    if (
      typeof t.camera.rgb !== "boolean" ||
      typeof t.camera.depth !== "boolean" ||
      ![t.camera.rgbUrl, t.camera.depthUrl].every(
        (url) =>
          url === null ||
          (typeof url === "string" && /^(https?:\/\/|\/[^/])/.test(url)),
      ) ||
      (t.camera.fps !== null && !finite([t.camera.fps]))
    )
      throw new Error("Invalid camera data");
    if (
      t.tracks.some(
        (o) =>
          !finite([o.id, o.confidence, o.distance, o.velocity]) ||
          typeof o.label !== "string" ||
          !["High", "Medium", "Low"].includes(o.risk) ||
          !Array.isArray(o.box) ||
          o.box.length !== 4 ||
          !finite(o.box) ||
          o.box.some((n) => n < 0 || n > 100) ||
          (o.position != null &&
            (!Array.isArray(o.position) ||
              o.position.length !== 2 ||
              !finite(o.position))) ||
          o.confidence < 0 ||
          o.confidence > 1 ||
          o.distance < 0 ||
          !Array.isArray(o.predicted) ||
          o.predicted.some(
            (p) => !Array.isArray(p) || p.length !== 2 || !finite(p),
          ),
      )
    )
      throw new Error("Invalid detection data");
    if (
      ![t.navigation.mapping, t.navigation.localized, t.navigation.nav2].every(
        (x) => typeof x === "boolean",
      ) ||
      typeof t.navigation.status !== "string"
    )
      throw new Error("Invalid navigation status");
  }
  return v;
}

export const liveProvider: RobotDataProvider = {
  subscribe(onData, onError) {
    let closed = false;
    let failures = 0;
    let socket: WebSocket | undefined;
    let retry: number | undefined;
    let abort: AbortController | undefined;
    const accept = (data: unknown) => {
      const snapshot = parseSnapshot(data);
      if (snapshot.source === "demo")
        throw new Error("Backend is in DEMO mode. Select jetson_ros explicitly on the backend.");
      const age = Date.now() - Date.parse(snapshot.timestamp);
      if (age > 5000 || age < -5000)
        throw new Error(
          "Telemetry is stale or backend clock differs by more than 5 seconds.",
        );
      if (snapshot.telemetry?.camera && API_BASE) {
        const camera = snapshot.telemetry.camera;
        if (camera.rgbUrl?.startsWith("/")) camera.rgbUrl = API_BASE + camera.rgbUrl;
        if (camera.depthUrl?.startsWith("/")) camera.depthUrl = API_BASE + camera.depthUrl;
      }
      if (!closed) { failures = 0; onData(snapshot); }
    };
    const connect = async () => {
      abort = new AbortController();
      const timeout = window.setTimeout(() => abort?.abort(), 4000);
      try {
        const response = await fetch(`${API_BASE}/api/robot/telemetry`, {
          signal: abort.signal,
          credentials: "include",
        });
        if (response.status === 401) window.dispatchEvent(new Event("pbl6:unauthorized"));
        if (!response.ok)
          throw new Error(`Backend returned HTTP ${response.status}`);
        accept(await response.json());
        if (closed) return;
        const url = new URL(
          import.meta.env.VITE_WS_URL ||
            `${API_BASE || window.location.origin}/ws/telemetry`,
          window.location.origin,
        );
        url.protocol =
          url.protocol === "https:" || url.protocol === "wss:" ? "wss:" : "ws:";
        url.searchParams.set("notifications", "1");
        socket = new WebSocket(url);
        socket.onmessage = (e) => {
          try {
            accept(JSON.parse(e.data));
          } catch (error) {
            onError(String(error));
            socket?.close();
          }
        };
        socket.onerror = () => {
          if (!closed)
            onError("WebSocket unavailable. Live control remains disabled.");
        };
        socket.onclose = () => {
          if (!closed) {
            onError("Telemetry disconnected. No motion will resume.");
            retry = window.setTimeout(connect, Math.min(8000, 500 * 2 ** Math.min(++failures, 4)));
          }
        };
      } catch (error) {
        if (!closed) {
          onError(
            error instanceof Error ? error.message : "Backend unavailable",
          );
          retry = window.setTimeout(connect, Math.min(8000, 500 * 2 ** Math.min(++failures, 4)));
        }
      } finally {
        window.clearTimeout(timeout);
      }
    };
    void connect();
    return () => {
      closed = true;
      abort?.abort();
      socket?.close();
      window.clearTimeout(retry);
    };
  },
  async requestStop() {
    try {
      const response = await fetch(`${API_BASE}/api/control/stop`, { method: "POST", signal: AbortSignal.timeout(3000) });
      if (!response.ok) throw new Error("Unavailable");
      const result = await response.json();
      return { acknowledged: false, simulated: false,
        delivered: result.delivered === true,
        message: typeof result.message === "string" ? result.message : "Physical STOP unconfirmed." };
    } catch {
      throw new Error("STOP NOT ACKNOWLEDGED: backend unavailable; use physical emergency stop.");
    }
  },
};
