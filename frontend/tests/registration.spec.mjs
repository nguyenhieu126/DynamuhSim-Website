import { test, expect } from "@playwright/test";

// UI contract tests stub only API responses; PostgreSQL/OTP behavior is tested by backend tests.
test("registration is compact and verification redirects only after server confirmation", async ({ page }) => {
  await page.route("**/api/auth/me", route => route.fulfill({ status: 401, json: { detail: "Sign in required" } }));
  const pending = { challenge_id: "7c1177ea-c21b-4d29-9139-adf00927a08e", email: "viewer@example.com", resend_after: 60 };
  await page.route("**/api/auth/register", async route => {
    const payload = route.request().postDataJSON();
    expect(payload.full_name).toBe("New Viewer");
    expect(payload.role).toBeUndefined();
    await route.fulfill({ status: 201, json: pending });
  });
  let valid = false;
  await page.route("**/api/auth/verify-email", route => route.fulfill({
    status: valid ? 200 : 400, json: valid ? { verified: true } : { detail: "Code invalid" },
  }));
  await page.goto("/register");
  await expect(page.getByText(/UI preview/)).toHaveCount(0);
  for (const [width, height] of [[1920,1080],[1440,900],[1366,768],[768,1024],[390,844]]) {
    await page.setViewportSize({ width, height });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: `test-results/register-${width}.png`, fullPage: true });
  }
  await page.getByLabel("Họ tên", { exact: true }).fill("New Viewer");
  await page.getByLabel("Email", { exact: true }).fill(pending.email);
  await page.getByLabel("Mật khẩu", { exact: true }).fill("Test-Viewer-2026!");
  await page.getByLabel("Nhập lại mật khẩu", { exact: true }).fill("Test-Viewer-2026!");
  await page.getByRole("button", { name: "Tạo tài khoản", exact: true }).click();
  await expect(page).toHaveURL(/\/verify-email$/);
  await page.getByLabel("Mã xác minh", { exact: true }).fill("111111");
  await page.getByRole("button", { name: "Xác minh email", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("Mã không đúng hoặc đã hết hạn.");
  await expect(page).toHaveURL(/\/verify-email$/);
  valid = true;
  await page.getByLabel("Mã xác minh", { exact: true }).fill("222222");
  await page.getByRole("button", { name: "Xác minh email", exact: true }).click();
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByRole("heading", { name: "Chào mừng trở lại" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Xác minh email" })).toHaveCount(0);
  await expect(page.getByText(/Email đã xác minh|Email verified|Email has been verified/)).toHaveCount(0);
  expect(await page.evaluate(() => sessionStorage.getItem("pbl6-pending-verification"))).toBeNull();
  await page.goBack();
  await expect(page).not.toHaveURL(/\/verify-email$/);
  await expect(page.locator(".sidebar")).toHaveCount(0);
});

test("failed registration shows a short error and never claims email sent", async ({ page }) => {
  await page.route("**/api/auth/me", route => route.fulfill({ status: 401, json: {} }));
  await page.route("**/api/auth/register", route => route.fulfill({ status: 503, json: { detail: "Unable to send verification code" } }));
  await page.goto("/register");
  await page.getByLabel("Họ tên", { exact: true }).fill("New Viewer");
  await page.getByLabel("Email", { exact: true }).fill("viewer@example.com");
  await page.getByLabel("Mật khẩu", { exact: true }).fill("Test-Viewer-2026!");
  await page.getByLabel("Nhập lại mật khẩu", { exact: true }).fill("Test-Viewer-2026!");
  await page.getByRole("button", { name: "Tạo tài khoản", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText("Không tạo được tài khoản. Hãy thử lại.");
  await expect(page).toHaveURL(/\/register$/);
});
