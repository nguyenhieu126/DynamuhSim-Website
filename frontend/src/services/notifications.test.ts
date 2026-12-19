import { describe, expect, it } from "vitest";
import { collectNewNotifications, type NotificationItem } from "./notifications";

const item = (id: string, created_at: string, is_read = false): NotificationItem => ({
  id, event_id: id, type: "GOAL_REACHED", severity: "SUCCESS",
  title: "Goal reached", message: "Robot has reached its goal",
  created_at, is_read, read_at: null, email_status: "PENDING", metadata: {},
});

describe("notification stream", () => {
  it("seeds history without replaying old notifications", () => {
    const initial = collectNewNotifications(null, [item("a", "2026-12-19T10:00:00Z")]);
    expect(initial.newItems).toEqual([]);
  });

  it("identifies newly created unread records once, including equal timestamps", () => {
    const a = item("a", "2026-12-19T10:00:00Z");
    const b = item("b", "2026-12-19T10:00:00Z");
    const c = item("c", "2026-12-19T10:00:01Z");
    const initial = collectNewNotifications(null, [a]);
    const next = collectNewNotifications(initial.cursor, [c, b, a]);
    expect(next.newItems.map(row => row.id)).toEqual(["c", "b"]);
    expect(collectNewNotifications(next.cursor, [c, b, a]).newItems).toEqual([]);
  });

  it("does not replay older rows or already read notifications", () => {
    const initial = collectNewNotifications(null, [item("a", "2026-12-19T10:00:00Z")]);
    const next = collectNewNotifications(initial.cursor, [
      item("b", "2026-12-19T10:01:00Z", true),
      item("old", "2026-12-19T09:00:00Z"),
    ]);
    expect(next.newItems).toEqual([]);
  });

  it("accepts the first new notification after an empty baseline", () => {
    const initial = collectNewNotifications(null, []);
    const next = collectNewNotifications(initial.cursor, [item("a", "2026-12-19T10:00:00Z")]);
    expect(next.newItems.map(row => row.id)).toEqual(["a"]);
  });
});
