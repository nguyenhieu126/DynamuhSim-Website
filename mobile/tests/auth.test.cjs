const { test } = require("node:test");
const assert = require("node:assert/strict");
const loader = require("./load.cjs");
const token = "t".repeat(43), base = "https://backend.example";
const user = { id: "admin", full_name: "Real Test Admin", email: "admin@example.com", role: "ADMIN", permissions: ["view_data", "operate_robot", "manage_users", "edit_settings", "emergency_stop"] };
const credential = () => ({ token, baseUrl: base, expiresAt: new Date(Date.now() + 60000).toISOString() });
const response = (data, status = 200) => new Response(status === 204 ? null : JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
const loginResponse = () => ({ user, session_token: token, expires_at: credential().expiresAt });
const gate = () => { let release; return { promise: new Promise(resolve => { release = resolve; }), release: value => release(value) }; };
function setup(handler, stored = null) {
  const requests = [], load = loader(async (url, init) => { requests.push({ url, ...init }); return handler(url, init); });
  const { ApiClient } = load("services/apiClient"), { AuthSession } = load("services/authSession");
  const api = new ApiClient(async (url, init) => { requests.push({ url, ...init }); return handler(url, init); }, 1000); api.configure(base);
  const store = { value: stored, saves: [], clears: 0, async load() { return this.value; }, async save(value) { this.value = value; this.saves.push(value); }, async clear() { this.value = null; this.clears++; } };
  return { api, store, requests, load, session: new AuthSession(api, store) };
}

test("native login validates the server response and stores only a scoped credential", async () => {
  const h = setup(() => response(loginResponse())); await h.session.restore();
  await h.session.login(" admin@example.com ", "Not-Persisted-2026!");
  assert.equal(h.session.state.phase, "authenticated");
  assert.deepEqual(h.session.state.user, user);
  assert.deepEqual(JSON.parse(h.requests[0].body), { email: "admin@example.com", password: "Not-Persisted-2026!", remember: true });
  assert.equal(h.requests[0].credentials, "omit");
  assert.equal(h.requests[0].headers["X-PBL6-Client"], "native");
  assert.equal(h.requests[0].headers.Origin, undefined);
  assert.deepEqual(Object.keys(h.store.saves[0]).sort(), ["baseUrl", "expiresAt", "token"]);
  assert.equal(JSON.stringify(h.store.saves).includes("Not-Persisted"), false);
});
test("incorrect credentials and cookie-only responses never authenticate", async () => {
  for (const result of [response({ detail: "Incorrect credentials." }, 401), response(user)]) {
    const h = setup(() => result); await h.session.restore();
    await assert.rejects(h.session.login("admin@example.com", "incorrect"));
    assert.equal(h.session.state.user, null); assert.equal(h.store.saves.length, 0);
  }
});
test("duplicate login submissions issue only one request", async () => {
  const waiting = gate(), h = setup(() => waiting.promise); await h.session.restore();
  const first = h.session.login("admin@example.com", "password");
  await assert.rejects(h.session.login("admin@example.com", "password"), /already in progress/);
  assert.equal(h.requests.length, 1); waiting.release(response(loginResponse())); await first;
});
test("restart restore is single-flight and keeps protected state unavailable until me succeeds", async () => {
  const waiting = gate(), h = setup(() => waiting.promise, credential());
  const first = h.session.restore(), second = h.session.restore();
  assert.equal(first, second); assert.equal(h.session.state.phase, "booting"); assert.equal(h.session.state.user, null);
  await Promise.resolve();
  waiting.release(response(user)); await first;
  assert.equal(h.requests.length, 1); assert.equal(h.requests[0].url, base + "/api/auth/me");
  assert.equal(h.requests[0].headers.Authorization, "Bearer " + token);
  assert.equal(h.session.state.phase, "authenticated");
});
test("expired or other-origin credentials are cleared without a request or invented refresh", async () => {
  for (const stored of [{ ...credential(), expiresAt: "2000-01-01T00:00:00Z" }, { ...credential(), baseUrl: "https://other.example" }]) {
    const h = setup(() => { throw new Error("must not connect"); }, stored); await h.session.restore();
    assert.equal(h.session.state.phase, "signedOut"); assert.equal(h.store.value, null); assert.equal(h.requests.length, 0);
  }
});
test("revoked sessions immediately clear state and credentials; no refresh endpoint is called", async () => {
  const h = setup(() => response({ detail: "Session revoked." }, 401), credential()); await h.session.restore(); await Promise.resolve();
  assert.equal(h.session.state.phase, "signedOut"); assert.equal(h.api.getToken(), null); assert.equal(h.store.value, null);
  assert.deepEqual(h.requests.map(req => new URL(req.url).pathname), ["/api/auth/me"]);
});
test("offline restore fails closed but keeps a credential for an explicit retry", async () => {
  const h = setup(() => { throw new TypeError("offline"); }, credential()); await h.session.restore();
  assert.equal(h.session.state.phase, "unavailable"); assert.equal(h.session.state.user, null); assert.equal(h.api.getToken(), null); assert.ok(h.store.value);
});
test("logout notifies revocation before awaiting the backend and clears credentials", async () => {
  const waiting = gate(), h = setup(url => url.endsWith("/logout") ? waiting.promise : response(loginResponse())); await h.session.restore(); await h.session.login("admin@example.com", "password");
  let revoked = false;
  h.session.subscribeRevocation(() => { revoked = true; });
  const logout = h.session.logout();
  assert.equal(h.session.state.user, null); assert.equal(revoked, true);
  assert.equal(h.api.getToken(), null); assert.equal(h.store.value, null);
  waiting.release(response(null, 204)); await logout;
  assert.equal(h.requests.at(-1).headers.Authorization, "Bearer " + token);
});
test("offline logout never restores local authentication or reports server revocation as successful", async () => {
  const h = setup(url => { if (url.endsWith("/logout")) throw new TypeError("offline"); return response(loginResponse()); });
  await h.session.restore(); await h.session.login("admin@example.com", "password"); await h.session.logout();
  assert.equal(h.session.state.user, null); assert.equal(h.store.value, null); assert.match(h.session.state.error, /locally/);
});
test("a delayed restore response cannot reopen protected content after logout", async () => {
  const waiting = gate(), h = setup(url => url.endsWith("/me") ? waiting.promise : response(null, 204), credential());
  const restoring = h.session.restore(); await Promise.resolve(); await h.session.logout(); waiting.release(response(user)); await restoring;
  assert.equal(h.session.state.phase, "signedOut"); assert.equal(h.session.state.user, null);
});
test("a delayed login after logout is discarded and its newly created session is revoked", async () => {
  const waiting = gate(), h = setup(url => url.endsWith("/login") ? waiting.promise : response(null, 204)); await h.session.restore();
  const login = h.session.login("admin@example.com", "password"); await h.session.logout(); waiting.release(response(loginResponse())); await login;
  assert.equal(h.session.state.user, null); assert.equal(h.store.saves.length, 0);
  assert.equal(h.requests.at(-1).url, base + "/api/auth/logout");
});
test("secure storage failure prevents login and revokes the issued token", async () => {
  const h = setup(url => url.endsWith("/login") ? response(loginResponse()) : response(null, 204)); await h.session.restore();
  h.store.save = async () => { throw new Error("storage failure"); };
  await assert.rejects(h.session.login("admin@example.com", "password"), /securely save/);
  assert.equal(h.session.state.user, null); assert.equal(h.api.getToken(), null); assert.equal(h.requests.at(-1).url, base + "/api/auth/logout");
});
test("403, network and timeout are distinct and 403 does not clear a valid session", async () => {
  const h = setup(() => response({ detail: "Denied" }, 403)); h.api.setToken(token);
  let unauthorized = 0; h.api.onUnauthorized = () => unauthorized++;
  await assert.rejects(h.api.request("/api/admin/users", { authenticated: true }), error => error.status === 403 && /permission/.test(error.message));
  assert.equal(unauthorized, 0); assert.equal(h.api.getToken(), token);
  const { ApiClient } = h.load("services/apiClient");
  const offline = new ApiClient(async () => { throw new TypeError("offline"); }); offline.configure(base);
  await assert.rejects(offline.request("/api/health"), error => error.kind === "network");
  const timeout = new ApiClient((_url, init) => new Promise((_resolve, reject) => init.signal.addEventListener("abort", () => reject(new Error("aborted")))), 5); timeout.configure(base);
  await assert.rejects(timeout.request("/api/health"), error => error.kind === "timeout");
});
test("registration, verification, resend, recovery and reset match the existing API payloads", async () => {
  const requests = [], load = loader(async (url, init) => { requests.push({ path: new URL(url).pathname, body: JSON.parse(init.body) }); return response({ verified: true, reset: true }); });
  const { api } = load("services/apiClient"); api.configure(base);
  const auth = load("services/authService");
  await auth.register(" New Viewer ", " new@example.com ", "Password-2026!");
  await auth.verifyEmail("challenge", "123456"); await auth.resendVerification("challenge"); await auth.forgotPassword(" new@example.com "); await auth.resetPassword("challenge", token, "Changed-2026!");
  assert.deepEqual(requests, [
    { path: "/api/auth/register", body: { full_name: "New Viewer", email: "new@example.com", password: "Password-2026!" } },
    { path: "/api/auth/verify-email", body: { challenge_id: "challenge", code: "123456" } },
    { path: "/api/auth/resend-verification", body: { challenge_id: "challenge" } },
    { path: "/api/auth/forgot-password", body: { email: "new@example.com" } },
    { path: "/api/auth/reset-password", body: { challenge_id: "challenge", token, password: "Changed-2026!" } },
  ]);
});
test("user search/pagination and updates use authenticated existing admin endpoints", async () => {
  const requests = [], load = loader(async (url, init) => { requests.push({ url, ...init }); return response({ items: [], total: 0 }); });
  const { api } = load("services/apiClient"); api.configure(base); api.setToken(token);
  const service = load("services/userService");
  await service.listUsers({ q: "Hieu & team", role: "OPERATOR", status: "ACTIVE", page: 2 });
  await service.editUser("user-id", "Updated", "VIEWER"); await service.setUserEnabled("user-id", false);
  const params = new URL(requests[0].url).searchParams;
  assert.equal(params.get("q"), "Hieu & team"); assert.equal(params.get("page"), "2"); assert.equal(params.get("page_size"), "10");
  assert.equal(requests.every(request => request.headers.Authorization === "Bearer " + token), true);
  assert.equal(requests[1].url, base + "/api/admin/users/user-id"); assert.deepEqual(JSON.parse(requests[1].body), { full_name: "Updated", role: "VIEWER" });
  assert.deepEqual(JSON.parse(requests[2].body), { enabled: false });
});
test("role affordances require server permissions; Viewer cannot edit settings", () => {
  const load = loader(), { can, mayManageUsers } = load("types/auth");
  assert.equal(mayManageUsers(null), false); assert.equal(mayManageUsers(user), true);
  for (const role of ["OPERATOR", "VIEWER"]) assert.equal(mayManageUsers({ ...user, role }), false);
  assert.equal(mayManageUsers({ ...user, permissions: [] }), false);
  assert.equal(can({ ...user, role: "VIEWER", permissions: ["view_data", "emergency_stop"] }, "edit_settings"), false);
});
test("password rules and reset deep links preserve fragments only in ephemeral memory", () => {
  const load = loader(), rules = load("services/authValidation"), links = load("services/authLinks");
  assert.equal(rules.validPassword("Abc-12345"), true);
  for (const password of ["short", "password1234", "PASSWORD1234", "Abcdefgh!", "a".repeat(129)]) assert.equal(rules.validPassword(password), false);
  assert.equal(rules.normalizeBaseUrl("http://10.0.2.2:8000/", true), "http://10.0.2.2:8000");
  assert.throws(() => rules.normalizeBaseUrl("http://10.0.2.2:8000", false));
  assert.throws(() => rules.normalizeBaseUrl("https://user:password@example.com", true));
  const challenge = "11111111-1111-4111-8111-111111111111";
  const url = `pbl6://reset-password#challenge_id=${challenge}&token=${token}`;
  assert.equal(links.nativeIntent(url, "https://web.example"), "/reset-password");
  assert.equal(links.getPendingLink().token, token); links.clearPendingLink(); assert.equal(links.getPendingLink(), null);
  assert.equal(links.parseAuthLink(`https://evil.example/reset-password#challenge_id=${challenge}&token=${token}`, "https://web.example"), null);
  assert.equal(links.nativeIntent(`https://evil.example/reset-password#token=${token}`, "https://web.example"), "/reset-password");
});
test("SecureStore holds credentials; AsyncStorage holds only a sign-out tombstone and connection preferences", async () => {
  const secure = new Map(), local = new Map();
  const storage = { async getItem(key) { return local.get(key) || null; }, async setItem(key, value) { local.set(key, value); }, async removeItem(key) { local.delete(key); } };
  const load = loader(fetch, {
    "expo-constants": { expoConfig: {} },
    "expo-secure-store": { WHEN_UNLOCKED_THIS_DEVICE_ONLY: "device", async getItemAsync(key) { return secure.get(key) || null; }, async setItemAsync(key, value) { secure.set(key, value); }, async deleteItemAsync(key) { secure.delete(key); } },
    "@react-native-async-storage/async-storage": storage,
  });
  const { secureSession } = load("services/secureSession");
  await secureSession.save(credential()); assert.equal((await secureSession.load()).token, token);
  assert.equal([...local.values()].some(value => value.includes(token)), false);
  await secureSession.clear(); assert.equal(await secureSession.load(), null); assert.equal(secure.size, 0);
  assert.equal([...local.values()].includes("true"), true);
});

test("an old unauthorized response cannot clear a newly established credential", async () => {
  const waiting = gate(), h = setup(() => waiting.promise); h.api.setToken(token);
  let expired = 0; h.api.onUnauthorized = () => expired++;
  const request = h.api.request("/api/admin/users", { authenticated: true });
  h.api.setToken("n".repeat(43)); waiting.release(response({ detail: "Expired" }, 401));
  await assert.rejects(request); assert.equal(expired, 0); assert.equal(h.api.getToken(), "n".repeat(43));
});

test("logout after an unavailable session check still attempts remote revocation", async () => {
  let unavailable = false;
  const h = setup(url => {
    if (url.endsWith("/logout")) return response(null, 204);
    if (unavailable) throw new TypeError("offline");
    return response(user);
  }, credential());
  await h.session.restore(); unavailable = true; await h.session.check();
  assert.equal(h.session.state.phase, "unavailable"); assert.equal(h.api.getToken(), null);
  unavailable = false; await h.session.logout();
  assert.equal(h.requests.at(-1).url, base + "/api/auth/logout");
  assert.equal(h.requests.at(-1).headers.Authorization, "Bearer " + token);
  assert.equal(h.store.value, null);
});

test("service origin supports the LAN proxy, USB fallback and explicit deployment configuration", () => {
  const {serviceOrigin}=loader()("services/serviceConfig");
  assert.equal(serviceOrigin(undefined,true),"http://127.0.0.1:8000");
  assert.equal(serviceOrigin(undefined,true,"192.168.1.7:8081"),"http://192.168.1.7:8080");
  assert.equal(serviceOrigin(undefined,true,"exp://10.0.0.2:8081","8090"),"http://10.0.0.2:8090");
  assert.equal(serviceOrigin(undefined,true,"127.0.0.1:8082"),"http://127.0.0.1:8000");
  assert.equal(serviceOrigin(undefined,true,"public.example:8081"),"http://127.0.0.1:8000");
  assert.equal(serviceOrigin(undefined,false,"192.168.1.7:8081"),"");
  assert.equal(serviceOrigin("http://192.168.1.20:8000",true,"192.168.1.7:8081"),"http://192.168.1.20:8000");
  assert.equal(serviceOrigin(undefined,false),"");
  assert.equal(serviceOrigin("https://api.example/",false),"https://api.example");
  assert.throws(()=>serviceOrigin("http://192.168.1.11:8000",false));
  assert.throws(()=>serviceOrigin("https://user:password@api.example",true));
});
