import { test, expect } from "@playwright/test";

// English UI contracts; API failures are stubbed so no accounts, sessions or emails are created.
test.beforeEach(async ({ page }) => {
  await page.route("**/api/auth/me", route => route.fulfill({ status: 401, json: {} }));
});

test("login failures and retry limits are in English", async ({ page }) => {
  let status = 401;
  await page.route("**/api/auth/login", route => route.fulfill({ status, json: { detail: "Authentication failed" } }));
  await page.goto("/login");
  await page.getByLabel("Email", { exact: true }).fill("viewer@example.com");
  await page.getByLabel("Password", { exact: true }).fill("Test-Only-Password-2026!");
  for (const [code, text] of [
    [401, "Incorrect email or password, or email not verified."],
    [429, "Please try again in 15 minutes."],
    [503, "Unable to sign in. Please try again."],
  ]) {
    status = code;
    await page.getByRole("button", { name: "Sign In", exact: true }).click();
    await expect(page.getByRole("alert")).toHaveText(text);
  }
});

test("verification service and resend states are in English", async ({ page }) => {
  const pending = { challenge_id: "7c1177ea-c21b-4d29-9139-adf00927a08e", email: "viewer@example.com", resend_after: 0 };
  await page.addInitScript(data => sessionStorage.setItem("pbl6-pending-verification", JSON.stringify(data)), pending);
  await page.route("**/api/auth/verify-email", route => route.fulfill({ status: 503, json: {} }));
  let resendStatus = 503;
  await page.route("**/api/auth/resend-verification", route => route.fulfill({ status: resendStatus, json: resendStatus === 200 ? { ...pending, resend_after: 60 } : {} }));
  await page.goto("/verify-email");
  await page.getByLabel("Verification code", { exact: true }).fill("111111");
  await page.getByRole("button", { name: "Verify Email", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText("Unable to verify email. Please try again.");
  for (const [code, text] of [
    [503, "Unable to send code. Please try again."],
    [429, "Please wait before requesting another email."],
    [200, "Check your inbox for a new code, including spam."],
  ]) {
    resendStatus = code;
    await page.reload();
    await page.getByRole("button", { name: "Resend Code", exact: true }).click();
    await expect(page.getByRole(code === 200 ? "status" : "alert")).toHaveText(text);
  }
});

test("registration and recovery retry/service errors are in English", async ({ page }) => {
  await page.route("**/api/auth/register", route => route.fulfill({ status: 429, json: {} }));
  await page.goto("/register");
  await page.getByLabel("Full name", { exact: true }).fill("Test Viewer");
  await page.getByLabel("Email", { exact: true }).fill("viewer@example.com");
  await page.getByLabel("Password", { exact: true }).fill("Test-Only-Password-2026!");
  await page.getByLabel("Confirm password", { exact: true }).fill("Test-Only-Password-2026!");
  await page.getByRole("button", { name: "Create Account", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText("Please wait before trying again.");
  await page.route("**/api/auth/forgot-password", route => route.fulfill({ status: 429, json: {} }));
  await page.goto("/forgot-password");
  await page.getByLabel("Email", { exact: true }).fill("viewer@example.com");
  await page.getByRole("button", { name: "Send Reset Link", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText("Please wait before requesting another email.");
  await page.route("**/api/auth/reset-password", route => route.fulfill({ status: 503, json: {} }));
  await page.goto("/reset-password#challenge_id=7c1177ea-c21b-4d29-9139-adf00927a08e&token=" + "a".repeat(43));
  await page.getByLabel("New password", { exact: true }).fill("Test-Only-Password-2026!");
  await page.getByLabel("Confirm password", { exact: true }).fill("Test-Only-Password-2026!");
  await page.getByRole("button", { name: "Reset Password", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText("Unable to reset password. Please try again. Request a new link");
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
      await expect(page.getByRole("link", { name: "Back to Sign In", exact: true })).toHaveCount(1);
      await expect(page.locator(".pbl6-login-card").getByRole("link", { name: "Back to Sign In", exact: true })).toBeVisible();
    }
  }
  expect(rasterBackgroundRequests).toEqual([]);
});
