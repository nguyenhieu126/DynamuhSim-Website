import { describe, expect, it } from "vitest";
import { demoSnapshot } from "../data/demo";
import { liveProvider, mergeGrids, parseSnapshot, reconnectDelay } from "./providers";
describe("telemetry trust boundary", () => {
  it("keeps demo hardware and camera capabilities unavailable", () => {
    const s = parseSnapshot(demoSnapshot());
    expect(s.source).toBe("demo");
    expect(s.status.hardwareConnected).toBe(false);
    expect(s.telemetry?.camera.rgb).toBe(false);
    expect(s.telemetry?.navigation.nav2).toBe(false);
  });
  it("rejects malformed nested sensor frames", () => {
    const s = demoSnapshot();
    s.telemetry!.imu!.acceleration = [NaN, 0, 0];
    expect(() => parseSnapshot(s)).toThrow();
    expect(() => parseSnapshot({})).toThrow();
  });
  it("rejects invalid wheel and detection payloads", () => {
    const s = demoSnapshot();
    s.telemetry!.wheels[0].wheel = "FR";
    expect(() => parseSnapshot(s)).toThrow();
    const t = demoSnapshot();
    t.telemetry!.tracks[0].box = [-1, 0, 0, 0];
    expect(() => parseSnapshot(t)).toThrow();
    const invalidPosition = demoSnapshot();
    invalidPosition.telemetry!.tracks[0].position = [NaN, 1];
    expect(() => parseSnapshot(invalidPosition)).toThrow();
    expect(() => parseSnapshot({ ...demoSnapshot(), source: "live" })).toThrow(
      /Demo status/,
    );
  });
  it("never acknowledges a physical stop without a verified endpoint", async () => {
    await expect(liveProvider.requestStop()).rejects.toThrow(
      "STOP NOT ACKNOWLEDGED",
    );
  });
});

describe("partial ROS telemetry", () => {
  it("accepts measured partial data without inventing orientation, battery, or RPM", () => {
    const s = demoSnapshot();
    s.source = "live";
    s.status.state = "STOPPED";
    s.status.battery = null;
    const t = s.telemetry!;
    t.commanded = t.velocity = t.pose = null;
    t.lidar = null;
    t.wheels = [];
    t.tracks = [];
    t.imu!.orientation = null;
    expect(parseSnapshot(s).telemetry?.imu?.orientation).toBeNull();
    expect(parseSnapshot(s).telemetry?.wheels).toEqual([]);
  });
  it("rejects malformed occupancy grids and sensor health", () => {
    const s = demoSnapshot();
    s.telemetry!.map = { width: 2, height: 2, resolution: .05, frame: "map", origin: { x: 0, y: 0, yaw: 0 }, cells: [0] };
    expect(() => parseSnapshot(s)).toThrow(/occupancy/);
    const health = { ...demoSnapshot(), sensors: { imu: { valid: true, available: true, ageMs: NaN, updatedAt: null, reason: "OK", topic: "", type: "" } } };
    expect(() => parseSnapshot(health)).toThrow(/health/);
  });
});

describe("network reliability", () => {
  const grid = (fill: number) => ({ width: 2, height: 1, resolution: 0.05, frame: "map",
    origin: { x: 0, y: 0, yaw: 0 }, cells: [fill, fill] });
  const frame = (map: unknown, versions: Record<string, string> | null) => {
    const s = demoSnapshot();
    (s.telemetry as unknown as Record<string, unknown>).map = map;
    s.gridVersions = versions;
    return s;
  };
  it("reuses a grid only for the exact announced version", () => {
    const cache = {};
    expect(mergeGrids(frame(grid(0), { map: "v1" }), cache).telemetry?.map?.cells).toEqual([0, 0]);
    expect(mergeGrids(frame(undefined, { map: "v1" }), cache).telemetry?.map?.cells).toEqual([0, 0]);
    // Unknown version (missed full frame): show nothing rather than a wrong map.
    expect(mergeGrids(frame(undefined, { map: "v2" }), cache).telemetry?.map).toBeNull();
    // Version withdrawn (stale at backend): cached copy is dropped.
    mergeGrids(frame(grid(100), { map: "v3" }), cache);
    expect(mergeGrids(frame(null, {}), cache).telemetry?.map).toBeNull();
    expect(mergeGrids(frame(undefined, { map: "v3" }), cache).telemetry?.map).toBeNull();
  });
  it("backs off exponentially with jitter and a cap", () => {
    expect(reconnectDelay(1, () => 0.5)).toBe(1000);
    expect(reconnectDelay(4, () => 0.5)).toBe(8000);
    expect(reconnectDelay(40, () => 0.999)).toBeLessThanOrEqual(12000);
    expect(reconnectDelay(40, () => 0)).toBe(4000);
  });
});
