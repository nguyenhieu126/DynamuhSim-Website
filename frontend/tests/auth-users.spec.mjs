import { test, expect } from "@playwright/test";
import { signIn } from "./auth-helpers.mjs";
const dashboardRoutes = ["/", "/manual-control", "/mapping-navigation", "/ai-monitoring", "/sensors-telemetry", "/manage-users", "/settings"];

test("startup, deep links and reload require login; no DEMO bypass", async ({ page }) => {
  for (const path of dashboardRoutes) {
    await page.goto(path);
    await expect(page).toHaveURL(/\/login$/);
    await expect(page.getByRole("heading", { name: "Chào mừng trở lại" })).toBeVisible();
    await expect(page.locator(".sidebar")).toHaveCount(0);
    await expect(page.getByRole("link", { name: /Open DEMO dashboard/ })).toHaveCount(0);
  }
  for (const [width, height] of [[1920,1080],[1440,900],[1366,768],[768,1024],[390,844]]) {
    await page.setViewportSize({ width, height });
    await page.reload();
    await expect(page.getByRole("heading", { name: "Chào mừng trở lại" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: `test-results/login-required-${width}.png`, fullPage: true });
  }
  await page.getByRole("button", { name: "Đăng nhập", exact: true }).click();
  await expect(page.getByText("Hãy nhập email.")).toBeVisible();
  await expect(page.getByText("Hãy nhập mật khẩu.")).toBeVisible();
});

test("real login, HttpOnly session, remembered reload, real profile and logout", async ({ page, context }) => {
  test.skip(!process.env.PBL6_E2E_EMAIL || !process.env.PBL6_E2E_PASSWORD, "Requires isolated real-auth test user");
  const errors = []; page.on("pageerror", e => errors.push(e.message));
  await page.goto("/login");
  await page.getByLabel("Email", { exact: true }).fill(process.env.PBL6_E2E_EMAIL);
  await page.getByLabel("Mật khẩu", { exact: true }).fill("deliberately-wrong-password");
  await page.getByRole("button", { name: "Đăng nhập", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("Sai email hoặc mật khẩu");
  await expect(page).toHaveURL(/\/login$/);
  await page.getByLabel("Mật khẩu", { exact: true }).fill(process.env.PBL6_E2E_PASSWORD);
  await page.getByLabel("Ghi nhớ đăng nhập").check();
  await page.getByRole("button", { name: "Đăng nhập", exact: true }).click();
  await expect(page.locator(".topbar")).toBeVisible();
  const cookie = (await context.cookies()).find(c => c.name === "pbl6_session");
  expect(cookie?.httpOnly).toBe(true); expect(cookie?.sameSite).toBe("Lax"); expect(cookie?.expires).toBeGreaterThan(Date.now()/1000);
  expect(await page.evaluate(() => document.cookie)).not.toContain("pbl6_session");
  expect(await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }))).not.toContain(process.env.PBL6_E2E_PASSWORD);
  await page.reload(); await expect(page.locator(".sidebar")).toBeVisible();
  await page.getByRole("button", { name: "Thông tin tài khoản", exact: true }).click();
  await expect(page.locator("#account-information")).toContainText(process.env.PBL6_E2E_EMAIL);
  await expect(page.locator("#account-information")).toContainText("Quản trị viên");
  await expect(page.locator("#account-information")).not.toContainText("sample");
  await page.getByRole("button", { name: "Đăng xuất", exact: true }).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.goto("/settings"); await expect(page).toHaveURL(/\/login$/);
  expect(errors).toEqual([]);
});

test("authenticated navigation, shared shell, themes and narrow layouts", async ({ page }) => {
  test.setTimeout(120000);
  await signIn(page);
  for (const route of dashboardRoutes) {
    await page.goto(route);
    await expect(page.locator(".topbar")).toHaveCount(1);
    expect(await page.locator(".sidebar nav a").evaluateAll(nodes => nodes.map(n => n.getAttribute("href")))).toEqual(dashboardRoutes);
    await expect(page.locator(".sidebar nav a.active")).toHaveAttribute("href", route);
  }
  await page.goto("/manage-users");
  for (const [width, height] of [[1920,1080],[1440,900],[1366,768],[768,1024],[390,844]]) {
    await page.setViewportSize({ width, height });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: `test-results/authenticated-manage-users-${width}.png`, fullPage: true });
  }
  await page.getByRole("button", { name: "Chuyển sang giao diện tối" }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);
  await page.getByRole("button", { name: "Thông tin tài khoản", exact: true }).click();
  await expect(page.locator("#account-information")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator("#account-information")).toHaveCount(0);
  // Revoking the server-side session must not be bypassed by a direct URL/reload.
  const response = await page.request.post("/api/auth/logout", { headers: { Origin: new URL(page.url()).origin }, data: {} });
  expect(response.status()).toBe(204);
  await page.reload(); await expect(page).toHaveURL(/\/login$/);
});
