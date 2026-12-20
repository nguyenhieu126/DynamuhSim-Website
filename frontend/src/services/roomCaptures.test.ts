import { describe, expect, it } from "vitest";
import { parseNotificationList } from "./notifications";
import {
  demoRoomCaptures, parseRoomCapture, parseRoomCapturePage, roomBadge, roomNotificationsByGoal, shortId,
  type RoomCapture,
} from "./roomCaptures";

const capture = (overrides: Partial<RoomCapture> = {}): RoomCapture => ({
  capture_id: "31293fc4e29b4691972432a4af332254", goal_id: "31293fc4e29b4691972432a4af332254",
  trigger: "nav_goal_succeeded", robot_name: "PBL6-01", captured_at: "2026-12-20T06:39:44.295Z",
  goal_succeeded_at: "2026-12-20T06:39:43.163Z", received_at: "2026-12-20T06:39:45Z",
  robot_pose: { frame_id: "map", x: 2, y: 2.25, yaw: 1.5708 }, map_name: "corridor_new.yaml",
  expected_room: "E2.104", expected_room_distance_m: 0.05, image: { width: 640, height: 480, bytes: 51234 },
  status: "done", result: "recognized", room_id: "E2.104", confidence: 0.93, match: "match",
  model_version: "ppocrv4-det-onnx+trocr-base-str/cpu-fp32", error_message: null,
  processed_at: "2026-12-20T06:39:47Z", timings_ms: { det: 160, rec: 1400, total: 1560 },
  ...overrides,
});

describe("room capture schema", () => {
  it("accepts the backend payload", () => {
    expect(parseRoomCapture(capture())).not.toBeNull();
    expect(parseRoomCapture(capture({ status: "queued", result: null, room_id: null, confidence: null, match: null }))).not.toBeNull();
    expect(parseRoomCapture(capture({ capture_id: "manual-" + "a".repeat(32), goal_id: null, trigger: "manual" }))).not.toBeNull();
  });

  it("rejects malformed or unsafe records", () => {
    for (const bad of [
      capture({ capture_id: "../../etc/passwd" }),
      capture({ goal_id: "XYZ" }),
      capture({ status: "finished" as never }),
      capture({ result: "maybe" as never }),
      capture({ match: "close" as never }),
      capture({ confidence: 1.5 }),
      capture({ confidence: Number.NaN }),
      capture({ captured_at: "yesterday" }),
      capture({ status: "done", result: null }),
      capture({ image: { width: 0, height: 480, bytes: 1 } }),
      capture({ reads: [{ box: [[1, 2]], text: 1 } as never] }),
      { ...capture(), demo: true },
      null,
    ]) expect(parseRoomCapture(bad)).toBeNull();
  });

  it("rejects a page if any item is invalid", () => {
    expect(parseRoomCapturePage({ items: [capture()], next_before: null, as_of: "2026-12-20T06:40:00Z" })?.items).toHaveLength(1);
    expect(parseRoomCapturePage({ items: [capture(), { nope: 1 }], next_before: null, as_of: "2026-12-20T06:40:00Z" })).toBeNull();
    expect(parseRoomCapturePage({ items: [], next_before: 3, as_of: "x" })).toBeNull();
  });
});

describe("room badges", () => {
  it("maps processing, results and match to the operator labels", () => {
    expect(roomBadge(capture())).toEqual({ label: "Khớp", tone: "green" });
    expect(roomBadge(capture({ match: "mismatch" }))).toEqual({ label: "Không khớp", tone: "red" });
    expect(roomBadge(capture({ result: "uncertain" })).label).toBe("Không chắc chắn");
    expect(roomBadge(capture({ result: "not_found", room_id: null, match: null })).label).toBe("Không thấy biển");
    expect(roomBadge(capture({ status: "processing", result: null })).label).toBe("Đang xử lý…");
    expect(roomBadge(capture({ status: "error", result: null })).label).toBe("Lỗi nhận diện");
    expect(roomBadge(capture({ match: "no_expected", expected_room: null })).label).toBe("Đã nhận diện");
  });

  it("shortens goal ids", () => {
    expect(shortId("31293fc4e29b4691972432a4af332254")).toBe("31293fc4");
    expect(shortId("manual-abcdef0123456789abcdef0123456789")).toBe("abcdef01");
    expect(shortId(null)).toBe("—");
  });
});

describe("demo fixtures", () => {
  it("are labeled demo and can never pass the live parser", () => {
    const items = demoRoomCaptures(Date.parse("2026-12-20T07:00:00Z"));
    expect(items.length).toBeGreaterThan(0);
    for (const item of items) {
      expect(item.demo).toBe(true);
      expect(item.robot_name).toContain("demo");
      expect(parseRoomCapture(item)).toBeNull();
    }
    expect(new Set(items.map(item => roomBadge(item).label))).toEqual(new Set(["Khớp", "Không chắc chắn", "Không khớp", "Không thấy biển"]));
  });
});

describe("room notifications", () => {
  const note = (id: string, type: string, goal: string, created_at: string, room_id = "E2.104") => ({
    id, event_id: `ROOM_CAPTURE:${id}`, type, severity: type === "ROOM_RECOGNIZED" ? "SUCCESS" : "WARNING",
    title: "t", message: "m", email_status: "NOT_REQUIRED", is_read: false, created_at, read_at: null,
    metadata: { goal_id: goal, room_id, capture_id: goal },
  });

  it("are accepted by the notification stream parser", () => {
    const list = { user_id: "u", total: 2, unread_count: 2, items: [
      note("a", "ROOM_RECOGNIZED", "g1", "2026-12-20T06:39:50Z"), note("b", "ROOM_UNVERIFIED", "g2", "2026-12-20T06:39:51Z")] };
    expect(parseNotificationList(list)).not.toBeNull();
  });

  it("pair with GOAL_REACHED through goal_id, newest first", () => {
    const items = [
      note("a", "ROOM_UNVERIFIED", "g1", "2026-12-20T06:39:50Z"),
      note("b", "ROOM_RECOGNIZED", "g1", "2026-12-20T06:41:00Z", "E2.105"),
      { ...note("c", "GOAL_REACHED", "g1", "2026-12-20T06:39:49Z"), metadata: { goal_id: "g1" } },
    ];
    const rooms = roomNotificationsByGoal(items);
    expect(rooms.size).toBe(1);
    expect(rooms.get("g1")?.id).toBe("b");
  });
});
