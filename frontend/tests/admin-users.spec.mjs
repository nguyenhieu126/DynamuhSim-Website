import { test, expect } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { signIn } from "./auth-helpers.mjs";

// Writes accounts: explicitly require the disposable local PostgreSQL/SMTP-stub app.
const isolated = process.env.PBL6_E2E_ADMIN_USERS === "isolated-local"
  && /^http:\/\/127\.0\.0\.1:5174\/?$/.test(process.env.PBL6_TEST_URL || "");
test.skip(!isolated, "Requires isolated backend on localhost:5174");

test("Admin manages persisted accounts; invitation verification and Viewer access remain real", async ({ page, browser }) => {
  test.setTimeout(120000);
  await signIn(page);
  await page.goto("/manage-users");
  await expect(page.getByRole("table")).toBeVisible();
  await expect(page.locator(".environment-bar")).toHaveCount(0);
  await expect(page.getByText(/UI PREVIEW|Fictional users|local preview|sample users/)).toHaveCount(0);
  await expect(page.getByLabel("Khóa tài khoản Real Test Admin")).toBeDisabled();
  await page.getByLabel("Tìm người dùng").fill("real test viewer");
  await expect(page.getByRole("table").locator("tbody tr")).toHaveCount(1);
  await expect(page.getByRole("table")).toContainText("viewer@example.com");
  await page.getByLabel("Tìm người dùng").fill("");
  await page.getByLabel("Vai trò", { exact: true }).selectOption("OPERATOR");
  await expect(page.getByRole("table")).toContainText("operator@example.com");
  await page.getByLabel("Vai trò", { exact: true }).selectOption("");
  const name = `Managed User ${Date.now()}`;
  const email = `managed-${Date.now()}@example.com`;
  await page.getByRole("button", { name: "Thêm người dùng" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Họ tên").fill(name);
  await dialog.getByLabel("Email", { exact: true }).fill(email);
  await dialog.getByLabel("Vai trò", { exact: true }).selectOption("OPERATOR");
  await dialog.getByLabel("Mật khẩu ban đầu").fill("Test-Only-Admin-2026!");
  await dialog.getByRole("button", { name: "Tạo người dùng", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByText("Đã tạo tài khoản, đang gửi email xác minh.", { exact: true })).toBeVisible();
  await page.getByLabel("Tìm người dùng").fill(email);
  const row = page.getByRole("table").locator("tbody tr").filter({ hasText: email });
  await expect(row).toContainText("Chờ xác minh");
  await page.reload();
  await expect(page.getByRole("table")).toContainText(email);
  await page.getByLabel(`Xem chi tiết ${name}`).click();
  await expect(dialog.getByText(email, { exact: true })).toBeVisible();
  await expect(dialog.getByText("Chưa xác minh", { exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await page.getByLabel(`Sửa người dùng ${name}`).click();
  await expect(dialog.getByLabel("Email", { exact: true })).toHaveAttribute("readonly", "");
  await dialog.getByLabel("Vai trò", { exact: true }).selectOption("VIEWER");
  await dialog.getByRole("button", { name: "Lưu thay đổi" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(row).toContainText("Người xem");
  await page.getByLabel(`Khóa tài khoản ${name}`).click();
  await dialog.getByRole("button", { name: "Khóa tài khoản", exact: true }).click();
  await expect(row).toContainText("Đã khóa");
  await page.getByLabel(`Mở khóa tài khoản ${name}`).click();
  await dialog.getByRole("button", { name: "Mở khóa tài khoản", exact: true }).click();
  await expect(row).toContainText("Chờ xác minh");
  let invitation;
  await expect.poll(async () => {
    invitation = JSON.parse(await readFile(process.env.PBL6_E2E_MAIL_FILE, "utf8")).find(mail => mail.email === email);
    return Boolean(invitation?.link);
  }).toBe(true);
  const recipientContext = await browser.newContext();
  try {
    const recipient = await recipientContext.newPage();
    await recipient.goto(invitation.link);
    await expect(recipient.getByRole("heading", { name: "Xác minh email" })).toBeVisible();
    await expect(recipient).toHaveURL(/\/verify-email$/);
    await recipient.reload();
    await recipient.getByLabel("Mã xác minh").fill(invitation.code);
    await recipient.getByRole("button", { name: "Xác minh email", exact: true }).click();
    await expect(recipient).toHaveURL(/\/login$/);
    await recipient.getByLabel("Email", { exact: true }).fill(email);
    await recipient.getByLabel("Mật khẩu", { exact: true }).fill("Test-Only-Admin-2026!");
    await recipient.getByRole("button", { name: "Đăng nhập", exact: true }).click();
    await expect(recipient.locator(".sidebar")).toBeVisible();
    await expect(recipient.getByRole("link", { name: "Quản lý người dùng", exact: true })).toHaveCount(0);
    await recipient.goto("/manage-users");
    await expect(recipient.getByText("Không có quyền truy cập", { exact: true })).toBeVisible();
    expect((await recipient.request.get("/api/admin/users")).status()).toBe(403);
  } finally { await recipientContext.close(); }
  await page.reload();
  await expect(row).toContainText("Hoạt động");
  for (const [width, height] of [[1920,1080],[1440,900],[1366,768],[768,1024],[390,844]]) {
    await page.setViewportSize({ width, height });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: `test-results/real-manage-users-${width}.png`, fullPage: true });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.getByRole("button", { name: "Chuyển sang giao diện tối" }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);
  await page.screenshot({ path: "test-results/real-manage-users-dark.png", fullPage: true });
});

test("failed list request shows an error, never sample fallback; Retry loads real data", async ({ page }) => {
  await signIn(page);
  await page.route("**/api/admin/users?*", route => route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ detail: "User management is unavailable. Please retry." }) }));
  await page.goto("/manage-users");
  await expect(page.getByRole("alert")).toContainText("Chưa tải được danh sách người dùng");
  await expect(page.getByRole("table")).toHaveCount(0);
  await page.unroute("**/api/admin/users?*");
  await page.getByRole("button", { name: "Thử lại", exact: true }).click();
  await expect(page.getByRole("table")).toContainText("admin@example.com");
});

function gate() {
  let release;
  const promise = new Promise(resolve => { release = resolve; });
  return { promise, release };
}

test("search keeps the table visible and ignores an older delayed result", async ({ page }) => {
  await signIn(page);
  await page.goto("/manage-users");
  await expect(page.getByRole("table")).toBeVisible();
  const delayed = gate();
  let held = false, delivered = false;
  await page.route("**/api/admin/users?*", async route => {
    if (new URL(route.request().url()).searchParams.get("q") !== "real test viewer") return route.continue();
    const response = await route.fetch();
    held = true;
    await delayed.promise;
    await route.fulfill({ response }).catch(() => {}); // The superseded fetch may already be aborted.
    delivered = true;
  });
  try {
    await page.getByLabel("Tìm người dùng").fill("real test viewer");
    await expect.poll(() => held).toBe(true);
    await expect(page.getByRole("table")).toBeVisible();
    await expect(page.getByRole("status").filter({ hasText: "Đang cập nhật…" })).toBeVisible();
    await page.getByLabel("Tìm người dùng").fill("real test operator");
    await expect(page.getByRole("table").locator("tbody tr")).toHaveCount(1);
    await expect(page.getByRole("table")).toContainText("operator@example.com");
    delayed.release();
    await expect.poll(() => delivered).toBe(true);
    await expect(page.getByRole("table")).not.toContainText("viewer@example.com");
  } finally { delayed.release(); }
});

test("committed role appears immediately while the background refresh is still pending", async ({ page }) => {
  await signIn(page);
  await page.goto("/manage-users");
  const row = page.getByRole("table").locator("tbody tr").filter({ hasText: "viewer@example.com" });
  await expect(row).toContainText("Người xem");
  await page.getByLabel("Sửa người dùng Real Test Viewer", { exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Vai trò", { exact: true }).selectOption("OPERATOR");
  const post = gate(), list = gate();
  let target, refreshHeld = false;
  await page.route("**/api/admin/users/*", async route => {
    if (route.request().method() !== "POST") return route.continue();
    target = route.request().url();
    await post.promise;
    await route.continue();
  });
  await page.route("**/api/admin/users?*", async route => {
    refreshHeld = true;
    await list.promise;
    await route.continue();
  });
  try {
    await dialog.getByRole("button", { name: "Lưu thay đổi", exact: true }).click();
    await expect(dialog.getByRole("button", { name: "Đang lưu…", exact: true })).toBeDisabled();
    await expect(row).toContainText("Người xem"); // No success before the server commits.
    post.release();
    await expect(dialog).toHaveCount(0);
    await expect.poll(() => refreshHeld).toBe(true);
    await expect(row).toContainText("Người vận hành");
    await expect(page.getByRole("table")).toBeVisible();
  } finally {
    post.release(); list.release();
    await page.unroute("**/api/admin/users/*");
    await page.unroute("**/api/admin/users?*");
    if (target) {
      const response = await page.request.post(target, { headers: { Origin: "http://127.0.0.1:5174" }, data: { full_name: "Real Test Viewer", role: "VIEWER" } });
      expect(response.status()).toBe(200);
    }
  }
});

test("a failed role save preserves the previous role and keeps the dialog open", async ({ page }) => {
  await signIn(page);
  await page.goto("/manage-users");
  const row = page.getByRole("table").locator("tbody tr").filter({ hasText: "viewer@example.com" });
  await expect(row).toContainText("Người xem");
  await page.getByLabel("Sửa người dùng Real Test Viewer", { exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Vai trò", { exact: true }).selectOption("OPERATOR");
  await page.route("**/api/admin/users/*", route => route.request().method() === "POST"
    ? route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ detail: "User management is unavailable. Please retry." }) })
    : route.continue());
  await dialog.getByRole("button", { name: "Lưu thay đổi", exact: true }).click();
  await expect(dialog.getByRole("alert")).toContainText("Chưa tải được danh sách người dùng");
  await expect(row).toContainText("Người xem");
  await expect(dialog).toBeVisible();
});

for (const status of [403, 503]) {
  test(`refresh ${status}: preserve data only for a temporary outage, clear it when access is denied`, async ({ page }) => {
    await signIn(page);
    await page.goto("/manage-users");
    await expect(page.getByRole("table")).toContainText("admin@example.com");
    await page.route("**/api/admin/users?*", route => route.fulfill({ status, contentType: "application/json", body: JSON.stringify({ detail: status === 403 ? "Administrator access is required." : "User management is unavailable. Please retry." }) }));
    await page.getByRole("button", { name: "Tải lại danh sách", exact: true }).click();
    await expect(page.getByRole("alert")).toContainText(status === 403 ? "Cần quyền quản trị viên" : "Chưa tải được danh sách người dùng");
    if (status === 403) await expect(page.getByRole("table")).toHaveCount(0);
    else await expect(page.getByRole("table")).toContainText("admin@example.com");
  });
}
