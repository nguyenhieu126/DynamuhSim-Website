import { test, expect } from "@playwright/test";

// This fixture intercepts every API and telemetry connection. No database,
// email service or robot receives requests during these browser tests.
test("notification badge, realtime toast, account isolation and history are synchronized", async ({ page }) => {
  const users = {
    a: { id: "a", full_name: "Test Admin", email: "admin@example.test", role: "ADMIN", permissions: ["view_data", "operate_robot", "edit_settings", "manage_users", "emergency_stop"] },
    b: { id: "b", full_name: "Test Viewer", email: "viewer@example.test", role: "VIEWER", permissions: ["view_data", "emergency_stop"] },
  };
  const records = { a: [], b: [] };
  let account = "a";
  let connection;
  let connectedAccount;
  let optIn;
  let timestamp = Date.now();
  const now = () => new Date(++timestamp).toISOString();
  const newItem = (id, severity = "SUCCESS") => ({
    id, event_id: id, type: "GOAL_REACHED", severity, title: "Goal " + id,
    message: "Robot has reached its destination", created_at: now(),
    read_at: null, is_read: false, email_status: "PENDING", metadata: {},
  });
  const recent = (id, params = new URLSearchParams()) => {
    const rows = records[id].filter(row =>
      (!params.get("type") || row.type === params.get("type")) &&
      (!params.get("severity") || row.severity === params.get("severity")) &&
      (!params.get("is_read") || String(row.is_read) === params.get("is_read")));
    const offset = Number(params.get("offset") || 0);
    const limit = Number(params.get("limit") || 10);
    return {
      user_id: id, total: rows.length, items: rows.slice(offset, offset + limit),
      unread_count: records[id].filter(row => !row.is_read).length, as_of: now(),
    };
  };
  const telemetry = () => ({
    source: "live", timestamp: new Date().toISOString(), events: [], telemetry: null,
    status: {
      state: "STOPPED", robot: "Test Robot", hardwareConnected: true, rosConnected: true,
      ownership: null, battery: null, voltage: null, temperature: null,
      moving: false, controlVerified: false,
    },
  });
  let reads = 0;
  await page.route("**/api/**", async route => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path === "/api/auth/me") return route.fulfill({ json: users[account] });
    if (path === "/api/robot/telemetry") return route.fulfill({ json: telemetry() });
    if (path === "/api/notifications") return route.fulfill({ json: recent(account, url.searchParams) });
    if (path.startsWith("/api/notifications/") && route.request().method() === "POST") {
      if (url.searchParams.get("expected_user_id") !== account) return route.fulfill({ status: 409, json: { detail: "Account changed" } });
      reads += 1;
      for (const row of records[account]) {
        if (path === "/api/notifications/read-all" || path.endsWith(`/${row.id}/read`)) {
          row.is_read = true;
          row.read_at = now();
        }
      }
      return route.fulfill({ json: { user_id: account, unread_count: recent(account).unread_count, as_of: now() } });
    }
    return route.fulfill({ status: 503, json: { detail: "Mock fixture has no matching endpoint" } });
  });
  await page.routeWebSocket("**/ws/telemetry*", socket => {
    connection = socket;
    connectedAccount = account;
    optIn = new URL(socket.url()).searchParams.get("notifications");
    socket.send(JSON.stringify({ ...telemetry(), notifications: recent(account) }));
  });
  const push = (notifications = recent(connectedAccount)) => connection.send(JSON.stringify({ ...telemetry(), notifications }));
  const badge = page.locator(".notification-count");
  const bell = page.getByRole("button", { name: "Notifications", exact: true });
  const toast = page.locator(".notification-toast");
  await page.goto("/");
  await expect(page.locator(".topbar")).toBeVisible();
  await expect.poll(() => optIn).toBe("1");
  await expect(badge).toHaveCount(0);
  await expect(toast).toHaveCount(0);

  records.a.unshift(newItem("one"));
  push();
  await expect(badge).toHaveText("1");
  await expect(toast).toContainText("Goal one");
  await toast.getByRole("button", { name: "Close notification" }).click();
  expect(reads).toBe(0);
  await expect(badge).toHaveText("1");
  push();
  await expect(toast).toHaveCount(0);
  records.a.unshift(newItem("two", "CRITICAL"));
  push();
  await expect(badge).toHaveText("2");
  await expect(toast).toContainText("Goal two");
  await expect(page.getByRole("button", { name: "STOP", exact: true })).toBeVisible();
  for (const label of ["Manual Control", "Mapping & Navigation"]) {
    await page.getByRole("link", { name: label, exact: true }).click();
    await expect(toast).toBeVisible();
    await expect.poll(() => page.evaluate(() => {
      const toastRect = document.querySelector(".notification-toasts").getBoundingClientRect();
      return Array.from(document.querySelectorAll("main button, main input, main select, main .map-viewer, .topbar button"))
        .map(element => element.getBoundingClientRect())
        .filter(rect => rect.width && rect.height)
        .every(rect => toastRect.right <= rect.left || toastRect.left >= rect.right ||
          toastRect.bottom <= rect.top || toastRect.top >= rect.bottom);
    })).toBe(true);
  }
  await page.getByRole("link", { name: "Dashboard", exact: true }).click();

  await bell.click();
  const dropdown = page.locator(".notification-popover");
  await expect(dropdown).toContainText("Live control is locked");
  await expect(dropdown).toContainText("Goal one");
  await expect(badge).toHaveText("2");
  await page.screenshot({ path: "test-results/notification-light.png" });
  const stale = recent(account);
  await dropdown.locator(".notification-row").filter({ hasText: "Goal one" }).getByRole("button", { name: "Mark as read" }).click();
  await expect(badge).toHaveText("1");
  push(stale);
  await page.waitForTimeout(300);
  await expect(badge).toHaveText("1");
  await dropdown.getByRole("link", { name: "View event timeline" }).click();
  const history = page.locator("#notification-history");
  await expect(history).toContainText("Read");
  await expect(history).toContainText("Email: PENDING");
  await history.getByLabel("Severity").selectOption("CRITICAL");
  await expect(history).not.toContainText("Goal one");
  await history.getByRole("button", { name: "Mark all as read" }).click();
  await expect(badge).toHaveCount(0);
  await expect(history.getByRole("button", { name: "Mark as read", exact: true })).toHaveCount(0);
  const previousConnection = connection;
  connection.close();
  await expect.poll(() => connection !== previousConnection).toBe(true);
  await expect(badge).toHaveCount(0);
  await expect(toast).toHaveCount(1); // Critical notification still requires explicit dismissal.
  await toast.getByRole("button", { name: "Close notification" }).click();

  await page.reload();
  await expect(page.locator(".topbar")).toBeVisible();
  await expect(history).toContainText("Goal two");
  await expect(badge).toHaveCount(0);
  await expect(toast).toHaveCount(0);
  await page.getByRole("button", { name: "Switch to dark theme" }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);
  await bell.click();
  await expect(dropdown).toBeVisible();
  await page.screenshot({ path: "test-results/notification-dark.png" });

  account = "b";
  // An account change that occurs before the auth refresh must discard the
  // mismatched payload and reverify the session without showing the new user's history.
  records.b.unshift(newItem("other-account"));
  push(recent("b"));
  await expect.poll(() => connectedAccount).toBe("b");
  await expect(history).not.toContainText("Goal one");
  await expect(history).not.toContainText("Goal two");
  await expect(history).toContainText("Goal other-account");
  await expect(badge).toHaveText("1");
  await expect(toast).toHaveCount(0);
});
