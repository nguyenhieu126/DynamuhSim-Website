import { test, expect } from "@playwright/test";

// Vietnamese UI contracts; API failures are stubbed so no accounts, sessions or emails are created.
test.beforeEach(async ({ page }) => {
  await page.route("**/api/auth/me", route => route.fulfill({ status: 401, json: {} }));
});

test("login failures and retry limits are in Vietnamese", async ({ page }) => {
  let status = 401;
  await page.route("**/api/auth/login", route => route.fulfill({ status, json: { detail: "Authentication failed" } }));
  await page.goto("/login");
  await page.getByLabel("Email", { exact: true }).fill("viewer@example.com");
  await page.getByLabel("Mật khẩu", { exact: true }).fill("Test-Only-Password-2026!");
  for (const [code, text] of [
    [401, "Sai email hoặc mật khẩu, hoặc email chưa xác minh."],
    [429, "Hãy thử lại sau 15 phút."],
    [503, "Không đăng nhập được. Hãy thử lại."],
  ]) {
    status = code;
    await page.getByRole("button", { name: "Đăng nhập", exact: true }).click();
    await expect(page.getByRole("alert")).toHaveText(text);
  }
});

test("verification service and resend states are in Vietnamese", async ({ page }) => {
  const pending = { challenge_id: "7c1177ea-c21b-4d29-9139-adf00927a08e", email: "viewer@example.com", resend_after: 0 };
  await page.addInitScript(data => sessionStorage.setItem("pbl6-pending-verification", JSON.stringify(data)), pending);
  await page.route("**/api/auth/verify-email", route => route.fulfill({ status: 503, json: {} }));
  let resendStatus = 503;
  await page.route("**/api/auth/resend-verification", route => route.fulfill({ status: resendStatus, json: resendStatus === 200 ? { ...pending, resend_after: 60 } : {} }));
  await page.goto("/verify-email");
  await page.getByLabel("Mã xác minh", { exact: true }).fill("111111");
  await page.getByRole("button", { name: "Xác minh email", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText("Không xác minh được email. Hãy thử lại.");
  for (const [code, text] of [
    [503, "Không gửi được mã. Hãy thử lại."],
    [429, "Hãy chờ một chút trước khi yêu cầu email mới."],
    [200, "Đã gửi mã mới. Hãy xem hộp thư, cả thư rác."],
  ]) {
    resendStatus = code;
    await page.reload();
    await page.getByRole("button", { name: "Gửi lại mã", exact: true }).click();
    await expect(page.getByRole(code === 200 ? "status" : "alert")).toHaveText(text);
  }
});

test("registration and recovery retry/service errors are in Vietnamese", async ({ page }) => {
  await page.route("**/api/auth/register", route => route.fulfill({ status: 429, json: {} }));
  await page.goto("/register");
  await page.getByLabel("Họ tên", { exact: true }).fill("Test Viewer");
  await page.getByLabel("Email", { exact: true }).fill("viewer@example.com");
  await page.getByLabel("Mật khẩu", { exact: true }).fill("Test-Only-Password-2026!");
  await page.getByLabel("Nhập lại mật khẩu", { exact: true }).fill("Test-Only-Password-2026!");
  await page.getByRole("button", { name: "Tạo tài khoản", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText("Hãy chờ một chút rồi thử lại.");
  await page.route("**/api/auth/forgot-password", route => route.fulfill({ status: 429, json: {} }));
  await page.goto("/forgot-password");
  await page.getByLabel("Email", { exact: true }).fill("viewer@example.com");
  await page.getByRole("button", { name: "Gửi liên kết", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText("Hãy chờ một chút trước khi yêu cầu email mới.");
  await page.route("**/api/auth/reset-password", route => route.fulfill({ status: 503, json: {} }));
  await page.goto("/reset-password#challenge_id=7c1177ea-c21b-4d29-9139-adf00927a08e&token=" + "a".repeat(43));
  await page.getByLabel("Mật khẩu mới", { exact: true }).fill("Test-Only-Password-2026!");
  await page.getByLabel("Nhập lại mật khẩu", { exact: true }).fill("Test-Only-Password-2026!");
  await page.getByRole("button", { name: "Đặt lại mật khẩu", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText("Không đổi được mật khẩu. Hãy thử lại. Yêu cầu liên kết mới");
});


test("auth pages contain no demo notes or duplicate links outside the card", async ({ page }) => {
  const rasterBackgroundRequests = [];
  page.on("request", request => {
    if (/\/(?:auth-background|background_login)\.png(?:\?|$)/.test(request.url())) rasterBackgroundRequests.push(request.url());
  });
  for (const path of ["/login", "/register", "/verify-email", "/forgot-password", "/reset-password"]) {
    await page.goto(path);
    await expect(page.locator(".pbl6-login-card")).toHaveCount(1);
    await expect(page.locator(".auth-background")).toHaveAttribute("aria-hidden", "true");
    await expect(page.locator(".auth-background-lines")).toBeVisible();
    await expect(page.locator(".pbl6-login-page")).toHaveCSS("background-image", "none");
    await expect(page.getByText(/UI preview|Preview .*screen|No reset email/)).toHaveCount(0);
    await expect(page.locator(".pbl6-login-panel > :not(.pbl6-login-card):not(.pbl6-login-mobile-brand)")).toHaveCount(0);
    if (["/verify-email", "/forgot-password", "/reset-password"].includes(path)) {
      await expect(page.getByRole("link", { name: "Quay lại đăng nhập", exact: true })).toHaveCount(1);
      await expect(page.locator(".pbl6-login-card").getByRole("link", { name: "Quay lại đăng nhập", exact: true })).toBeVisible();
    }
  }
  expect(rasterBackgroundRequests).toEqual([]);
});
