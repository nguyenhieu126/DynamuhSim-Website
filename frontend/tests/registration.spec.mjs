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
  await page.getByLabel("Full name", { exact: true }).fill("New Viewer");
  await page.getByLabel("Email", { exact: true }).fill(pending.email);
  await page.getByLabel("Password", { exact: true }).fill("Test-Viewer-2026!");
  await page.getByLabel("Confirm password", { exact: true }).fill("Test-Viewer-2026!");
  await page.getByRole("button", { name: "Create Account", exact: true }).click();
  await expect(page).toHaveURL(/\/verify-email$/);
  await page.getByLabel("Verification code", { exact: true }).fill("111111");
  await page.getByRole("button", { name: "Verify Email", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("The code is invalid or has expired.");
  await expect(page).toHaveURL(/\/verify-email$/);
  valid = true;
  await page.getByLabel("Verification code", { exact: true }).fill("222222");
  await page.getByRole("button", { name: "Verify Email", exact: true }).click();
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByRole("heading", { name: "Welcome Back" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Verify Your Email" })).toHaveCount(0);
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
  await page.getByLabel("Full name", { exact: true }).fill("New Viewer");
  await page.getByLabel("Email", { exact: true }).fill("viewer@example.com");
  await page.getByLabel("Password", { exact: true }).fill("Test-Viewer-2026!");
  await page.getByLabel("Confirm password", { exact: true }).fill("Test-Viewer-2026!");
  await page.getByRole("button", { name: "Create Account", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText("Unable to create account. Please try again.");
  await expect(page).toHaveURL(/\/register$/);
});
