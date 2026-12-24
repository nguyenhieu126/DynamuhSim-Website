import { test, expect } from "@playwright/test";

// Use credentials for a dedicated disposable test database, never a production account.
export async function signIn(page) {
  test.skip(!process.env.PBL6_E2E_EMAIL || !process.env.PBL6_E2E_PASSWORD,
    "Authenticated E2E tests require a real test backend and isolated test-user credentials.");
  await page.goto("/login");
  await page.getByLabel("Email", { exact: true }).fill(process.env.PBL6_E2E_EMAIL);
  await page.getByLabel("Mật khẩu", { exact: true }).fill(process.env.PBL6_E2E_PASSWORD);
  await page.getByRole("button", { name: "Đăng nhập", exact: true }).click();
  await expect(page.locator(".topbar")).toBeVisible();
}
