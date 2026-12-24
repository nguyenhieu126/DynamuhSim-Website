import { demoSnapshot } from "../data/demo";
import type { LinkState, OccupancyGrid, RobotDataProvider, Snapshot } from "../types/robot";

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
    if (t.rooms && (!Array.isArray(t.rooms) || t.rooms.some(room => typeof room?.name !== "string" || !finite([room.x, room.y, room.yaw]))))
      throw new Error("Invalid room list");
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

const GRID_FIELDS = ["map", "keepoutMap", "costmap"] as const;
type GridField = (typeof GRID_FIELDS)[number];
type GridCache = Partial<Record<GridField, { version: string; grid: OccupancyGrid }>>;

/** Reattach grids the backend omitted because this socket already holds that exact version. */
export function mergeGrids(snapshot: Snapshot, cache: GridCache) {
  const t = snapshot.telemetry;
  const versions = snapshot.gridVersions ?? {};
  for (const field of GRID_FIELDS) {
    const version = versions[field];
    if (!t) continue; // No telemetry in this frame; a held grid is reused only for the same version.
    if (!version) { delete cache[field]; if (t[field] === undefined) t[field] = null; continue; }
    const grid = t[field];
    if (grid) cache[field] = { version, grid };
    else if (cache[field]?.version === version) t[field] = cache[field]!.grid;
    else { delete cache[field]; t[field] = null; } // never show a grid of another version
  }
  return snapshot;
}

/** Exponential backoff with jitter: 0.5 s, 1 s, 2 s, 4 s, then capped at 8 s (+/-50 %). */
export function reconnectDelay(failures: number, random = Math.random) {
  return Math.round(Math.min(8000, 500 * 2 ** Math.min(failures, 4)) * (0.5 + random()));
}
// A healthy socket delivers a frame every 0.5-1 s; silence beyond this means a dead path.
export const SOCKET_SILENCE_MS = 6000;

export const liveProvider: RobotDataProvider = {
  subscribe(onData, onError, onLink) {
    let closed = false;
    let failures = 0;
    let socket: WebSocket | undefined;
    let retry: number | undefined;
    let abort: AbortController | undefined;
    let lastMessage = 0;
    let grids: GridCache = {};
    const link = (state: LinkState) => { if (!closed) onLink?.(state); };
    const accept = (data: unknown) => {
      const snapshot = mergeGrids(parseSnapshot(data), grids);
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
      if (!closed) {
        failures = 0;
        link(snapshot.source === "unavailable" || snapshot.bridge?.link === "OFFLINE" ? "OFFLINE"
          : snapshot.bridge?.link === "DEGRADED" ? "DEGRADED" : "CONNECTED");
        onData(snapshot);
      }
    };
    const scheduleReconnect = (message: string) => {
      if (closed) return;
      onError(message);
      link(failures >= 3 ? "OFFLINE" : "RECONNECTING");
      window.clearTimeout(retry);
      retry = window.setTimeout(connect, reconnectDelay(++failures));
    };
    const watchdog = window.setInterval(() => {
      if (socket?.readyState === WebSocket.OPEN && Date.now() - lastMessage > SOCKET_SILENCE_MS) {
        socket.close(4000, "silent"); // open but not delivering: force a clean reconnect
      }
    }, 1000);
    const connect = async () => {
      if (closed) return;
      link(failures ? "RECONNECTING" : "CONNECTING");
      abort = new AbortController();
      const timeout = window.setTimeout(() => abort?.abort(), 4000);
      try {
        // Full snapshot first: state is resynchronised after every reconnect.
        grids = {};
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
        url.searchParams.set("grids", "delta");
        const current = new WebSocket(url);
        socket = current;
        grids = {}; // the server tracks sent grid versions per socket: a new socket starts empty
        lastMessage = Date.now();
        current.onmessage = (e) => {
          if (socket !== current) return;
          lastMessage = Date.now();
          try {
            accept(JSON.parse(e.data));
          } catch (error) {
            onError(String(error));
            current.close();
          }
        };
        current.onerror = () => {
          if (!closed && socket === current)
            onError("WebSocket unavailable. Live control remains disabled.");
        };
        current.onclose = (event) => {
          if (socket !== current) return;
          socket = undefined;
          // 1008 = policy (session/origin). The reconnect starts with an HTTP fetch, which
          // reports a real 401 distinctly; transient database errors must not log users out.
          scheduleReconnect(event.code === 1008
            ? "Telemetry rejected by backend policy (session or origin); retrying."
            : "Telemetry disconnected. No motion will resume.");
        };
      } catch (error) {
        scheduleReconnect(error instanceof Error ? error.message : "Backend unavailable");
      } finally {
        window.clearTimeout(timeout);
      }
    };
    void connect();
    return () => {
      closed = true;
      abort?.abort();
      window.clearInterval(watchdog);
      window.clearTimeout(retry);
      if (socket) {
        socket.onmessage = socket.onerror = socket.onclose = null;
        socket.close();
        socket = undefined;
      }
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
