import { test, expect } from "@playwright/test";

// Every API, image and telemetry connection is intercepted: no backend, OCR model or
// robot is involved. Covers the LIVE empty state, processing -> done via a realtime
// notification nudge, the annotated viewer and the paginated history.
const ID = "31293fc4e29b4691972432a4af332254";
const OLDER = "0123456789abcdef0123456789abcdef";
// 1×1 JPEG.
const JPEG = Buffer.from("/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAAAAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q==", "base64");

const admin = { id: "a", full_name: "Test Admin", email: "admin@example.test", role: "ADMIN",
  permissions: ["view_data", "operate_robot", "edit_settings", "manage_users", "emergency_stop"] };

const capture = (id, overrides = {}) => ({
  capture_id: id, goal_id: id, trigger: "nav_goal_succeeded", robot_name: "Test Robot",
  captured_at: "2026-12-20T06:39:44.295Z", goal_succeeded_at: "2026-12-20T06:39:43.163Z",
  received_at: "2026-12-20T06:39:45.000Z", robot_pose: { frame_id: "map", x: 2, y: 2.25, yaw: 1.57 },
  map_name: "corridor_new.yaml", expected_room: "E2.104", expected_room_distance_m: 0.05,
  image: { width: 640, height: 480, bytes: 51234 }, status: "done", result: "recognized", room_id: "E2.104",
  confidence: 0.93, match: "match", model_version: "test", error_message: null,
  processed_at: "2026-12-20T06:39:47.000Z", timings_ms: { det: 160, rec: 1400, total: 1560 }, ...overrides,
});

const telemetry = notifications => ({
  source: "live", timestamp: new Date().toISOString(), events: [], telemetry: null,
  status: { state: "STOPPED", robot: "Test Robot", hardwareConnected: true, rosConnected: true, ownership: null,
    battery: null, voltage: null, temperature: null, moving: false, controlVerified: false },
  ...(notifications ? { notifications: { ...notifications, as_of: new Date().toISOString() } } : {}),
});

test("room recognition panel: empty, processing, realtime result, viewer and history", async ({ page }) => {
  let items = [];
  const notes = { user_id: "a", items: [], total: 0, unread_count: 0, as_of: new Date().toISOString() };
  let socket;
  const requests = [];
  await page.route("**/api/**", async route => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    requests.push(`${route.request().method()} ${path}${url.search}`);
    if (path === "/api/auth/me") return route.fulfill({ json: admin });
    if (path === "/api/robot/telemetry") return route.fulfill({ json: telemetry() });
    if (path === "/api/notifications") return route.fulfill({ json: { ...notes, as_of: new Date().toISOString() } });
    if (path === "/api/robot/room-captures") {
      const limit = Number(url.searchParams.get("limit"));
      const before = url.searchParams.get("before");
      const start = before ? items.findIndex(item => item.capture_id === before) + 1 : 0;
      const page = items.slice(start, start + limit);
      return route.fulfill({ json: { items: page, next_before: start + limit < items.length ? page.at(-1).capture_id : null, as_of: new Date().toISOString() } });
    }
    if (path.endsWith("/image")) return route.fulfill({ body: JPEG, contentType: "image/jpeg", headers: { "Cache-Control": "private" } });
    const detail = items.find(item => path === `/api/robot/room-captures/${item.capture_id}`);
    if (detail) return route.fulfill({ json: { ...detail, reads: [{ box: [[1, 1], [9, 1], [9, 5], [1, 5]], det_score: 0.9,
      text: "E2104", confidence: 0.93, normalized: "E2104", room_id: "E2.104", corrected: false, reason: "dot_inserted" }] } });
    return route.fulfill({ status: 503, json: { detail: "Mock fixture has no matching endpoint" } });
  });
  await page.routeWebSocket("**/ws/telemetry*", ws => { socket = ws; ws.send(JSON.stringify(telemetry(notes))); });

  const panel = page.locator("#room-recognition");
  await page.goto("/mapping-navigation");
  await expect(panel).toContainText("Chưa có ảnh nhận diện phòng");
  await expect(panel).not.toContainText("DEMO");

  // Jetson upload accepted; OCR still running.
  items = [capture(ID, { status: "processing", result: null, room_id: null, confidence: null, match: null, processed_at: null })];
  notes.items = [{ id: "n1", event_id: `GOAL_REACHED:${ID}`, type: "GOAL_REACHED", severity: "SUCCESS", title: "Goal reached",
    message: "Robot đã đến mục tiêu", email_status: "NOT_REQUIRED", is_read: false, created_at: new Date().toISOString(),
    read_at: null, metadata: { goal_id: ID } }];
  notes.total = notes.unread_count = 1;
  socket.send(JSON.stringify(telemetry(notes)));
  await expect(panel).toContainText("Đang xử lý…");
  await expect(panel).toContainText("31293fc4");

  // OCR finished; the ROOM_RECOGNIZED notification nudges the panel.
  items = [capture(ID), capture(OLDER, { result: "not_found", room_id: null, confidence: null, match: null,
    captured_at: "2026-12-20T06:00:00.000Z", received_at: "2026-12-20T06:00:01.000Z" })];
  notes.items = [{ ...notes.items[0], id: "n2", event_id: `ROOM_CAPTURE:${ID}`, type: "ROOM_RECOGNIZED",
    title: "Robot đã tới phòng E2.104", created_at: new Date().toISOString(), metadata: { goal_id: ID, room_id: "E2.104" } }, notes.items[0]];
  notes.total = notes.unread_count = 2;
  socket.send(JSON.stringify(telemetry(notes)));
  await expect(panel.locator(".room-id")).toHaveText("E2.104", { timeout: 6000 });
  await expect(panel).toContainText("Khớp");
  await expect(panel).toContainText("93%");
  await expect(panel.locator(".room-thumb img")).toHaveJSProperty("naturalWidth", 1);

  if (process.env.PBL6_ROOM_SCREENSHOTS) {
    await panel.scrollIntoViewIfNeeded();
    await panel.screenshot({ path: "test-results/room-panel-light.png" });
  }
  await panel.getByRole("button", { name: "Xem ảnh annotate" }).click();
  const dialog = page.locator("dialog.room-dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog.locator("img")).toHaveAttribute("src", /annotated=true/);
  await expect(dialog).toContainText("E2104");
  await dialog.getByRole("button", { name: "Đóng" }).click();
  await expect(dialog).toBeHidden();

  await page.getByRole("link", { name: "Xem lịch sử nhận diện" }).click();
  const history = page.locator("#room-history");
  await expect(history).toBeVisible();
  await expect(history.locator("tbody tr")).toHaveCount(2);
  await expect(history).toContainText("Không thấy biển");
  await expect(history.getByRole("button", { name: /Chạy lại/ }).first()).toBeEnabled();
  if (process.env.PBL6_ROOM_SCREENSHOTS) {
    await history.screenshot({ path: "test-results/room-history.png" });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/mapping-navigation");
    await expect(panel.locator(".room-id")).toHaveText("E2.104");
    await panel.scrollIntoViewIfNeeded();
    await panel.screenshot({ path: "test-results/room-panel-mobile.png" });
  }
  expect(requests.some(line => line.startsWith("POST") || line.startsWith("DELETE"))).toBe(false);
});
