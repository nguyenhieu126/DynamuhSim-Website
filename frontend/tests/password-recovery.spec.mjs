import { test, expect } from "@playwright/test";

// API contract UI tests; backend tests exercise real hashes and isolated PostgreSQL.
const fragment = "#challenge_id=7c1177ea-c21b-4d29-9139-adf00927a08e&token=" + "a".repeat(43);
test.beforeEach(async ({ page }) => {
  await page.route("**/api/auth/me", route => route.fulfill({ status: 401, json: {} }));
});

test("request recovery calls API and shows a generic message without preview", async ({ page }) => {
  let calls = 0;
  await page.route("**/api/auth/forgot-password", async route => {
    calls++;
    expect(route.request().postDataJSON()).toEqual({ email: "viewer@example.com" });
    await route.fulfill({ json: { message: "If eligible, reset instructions will be emailed." } });
  });
  await page.goto("/login");
  await page.getByRole("link", { name: "Forgot Password?" }).click();
  await expect(page.getByText(/UI preview|Preview reset/)).toHaveCount(0);
  await page.getByRole("button", { name: "Send Reset Link" }).click();
  await expect(page.getByRole("alert")).toHaveText("Enter a valid email address.");
  expect(calls).toBe(0);
  await page.getByLabel("Email", { exact: true }).fill("viewer@example.com");
  await page.getByRole("button", { name: "Send Reset Link" }).click();
  await expect(page.getByRole("status")).toContainText("If your email is registered and verified");
  await expect(page.getByRole("button", { name: /Send Again/ })).toBeDisabled();
  expect(calls).toBe(1);
});

test("invalid and expired links do not change passwords; valid reset returns to Login", async ({ page }) => {
  await page.goto("/reset-password");
  await expect(page.getByRole("alert")).toContainText("The link is invalid.");
  await expect(page.getByLabel("New password", { exact: true })).toHaveCount(0);
  let valid = false; let calls = 0;
  await page.route("**/api/auth/reset-password", async route => {
    calls++;
    expect(route.request().postDataJSON()).toEqual({
      challenge_id: "7c1177ea-c21b-4d29-9139-adf00927a08e", token: "a".repeat(43), password: "Changed-Test-Password-2026!",
    });
    await route.fulfill({ status: valid ? 200 : 400, json: valid ? { reset: true } : { detail: "Expired" } });
  });
  await page.goto("/reset-password" + fragment);
  await page.getByLabel("New password", { exact: true }).fill("Changed-Test-Password-2026!");
  await page.getByLabel("Confirm password", { exact: true }).fill("Mismatch-Password-2026!");
  await page.getByRole("button", { name: "Reset Password", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText("Passwords must match.");
  expect(calls).toBe(0);
  await page.getByLabel("Confirm password", { exact: true }).fill("Changed-Test-Password-2026!");
  await page.getByRole("button", { name: "Reset Password", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("The link is invalid or has expired.");
  await expect(page).toHaveURL(/\/reset-password#/);
  valid = true;
  await page.getByRole("button", { name: "Reset Password", exact: true }).click();
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByRole("status")).toContainText("Password reset successful");
  await expect(page.locator(".sidebar")).toHaveCount(0);
  expect(await page.evaluate(() => JSON.stringify({ ...sessionStorage, ...localStorage }))).not.toContain("a".repeat(43));
});

test("delivery service error is short and recovery layouts fit desktop and mobile", async ({ page }) => {
  await page.route("**/api/auth/forgot-password", route => route.fulfill({ status: 503, json: { detail: "Unavailable" } }));
  await page.goto("/forgot-password");
  await page.getByLabel("Email", { exact: true }).fill("viewer@example.com");
  await page.getByRole("button", { name: "Send Reset Link" }).click();
  await expect(page.getByRole("alert")).toHaveText("Unable to send request. Please try again.");
  for (const route of ["/forgot-password", "/reset-password" + fragment]) {
    await page.goto(route);
    for (const [width, height] of [[1920,1080],[1440,900],[1366,768],[768,1024],[390,844]]) {
      await page.setViewportSize({ width, height });
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      await page.screenshot({ path: `test-results/${route.startsWith("/forgot") ? "forgot" : "reset"}-${width}.png`, fullPage: true });
    }
  }
});
