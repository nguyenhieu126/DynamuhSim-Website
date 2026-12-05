const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const loader = require("./load.cjs");
const isolated = process.env.PBL6_MOBILE_E2E === "isolated-local"
  && process.env.PBL6_MOBILE_TEST_URL === "http://127.0.0.1:8001";

test("mobile API and website share real accounts, roles and revocation on isolated PostgreSQL", { skip: !isolated, timeout: 30000 }, async () => {
  const base = process.env.PBL6_MOBILE_TEST_URL, load = loader();
  const { api, ApiClient } = load("services/apiClient"), { AuthSession } = load("services/authSession");
  const auth = load("services/authService"), users = load("services/userService");
  const { mayManageUsers } = load("types/auth");
  const storage = () => ({ value: null, async load() { return this.value; }, async save(value) { this.value = value; }, async clear() { this.value = null; } });
  api.configure(base);
  const admin = new AuthSession(api, storage()); await admin.restore();
  await admin.login("admin@example.com", "Test-Only-Admin-2026!");
  assert.equal(mayManageUsers(admin.state.user), true);
  assert.ok((await users.listUsers({ q: "", role: "", status: "", page: 1 })).items.length >= 3);
  const browserLogin = await fetch(base + "/api/auth/login", { method: "POST", headers: { Origin: "http://localhost:8080", "Content-Type": "application/json" }, body: JSON.stringify({ email: "admin@example.com", password: "Test-Only-Admin-2026!" }) });
  assert.equal(browserLogin.status, 200); assert.equal((await browserLogin.json()).session_token, undefined);
  const cookie = browserLogin.headers.get("set-cookie").split(";")[0];
  const email = `mobile-${Date.now()}@example.com`, password = "Mobile-Test-2026!";
  const challenge = await auth.register("Created from Mobile", email, password);
  let invitation;
  for (let attempt = 0; attempt < 50; attempt++) {
    invitation = JSON.parse(await fs.readFile(process.env.PBL6_E2E_MAIL_FILE, "utf8")).find(mail => mail.email === email);
    if (invitation) break;
    await new Promise(resolve => setTimeout(resolve, 50));
  }
  assert.ok(invitation?.code);
  assert.deepEqual(await auth.verifyEmail(challenge.challenge_id, invitation.code), { verified: true });
  const viewerApi = new ApiClient(); viewerApi.configure(base);
  const viewerStore = storage(), viewer = new AuthSession(viewerApi, viewerStore); await viewer.restore();
  await viewer.login(email, password);
  assert.equal(viewer.state.user.role, "VIEWER"); assert.equal(mayManageUsers(viewer.state.user), false);
  await assert.rejects(viewerApi.request("/api/admin/users", { authenticated: true }), error => error.status === 403);
  const browserList = await fetch(base + "/api/admin/users?q=" + encodeURIComponent(email), { headers: { Cookie: cookie } });
  assert.equal(browserList.status, 200);
  const target = (await browserList.json()).items[0]; assert.equal(target.email, email); assert.equal(target.role, "VIEWER");
  const changed = await fetch(base + "/api/admin/users/" + target.id, { method: "POST", headers: { Origin: "http://localhost:8080", Cookie: cookie, "Content-Type": "application/json" }, body: JSON.stringify({ full_name: target.full_name, role: "OPERATOR" }) });
  assert.equal(changed.status, 200);
  await assert.rejects(viewerApi.request("/api/auth/me", { authenticated: true }), error => error.status === 401);
  assert.equal(viewer.state.user, null); assert.equal(viewerStore.value, null);
  await viewer.login(email, password); assert.equal(viewer.state.user.role, "OPERATOR");
  await users.setUserEnabled(target.id, false);
  await assert.rejects(viewerApi.request("/api/auth/me", { authenticated: true }), error => error.status === 401);
  await admin.logout(); assert.equal(admin.state.user, null);
});
