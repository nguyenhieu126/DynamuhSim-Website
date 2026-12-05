import { ApiClient, ApiError } from "./apiClient";
import { authUser, type AuthUser, type NativeLogin, type SessionCredential } from "../types/auth";
import { validToken } from "./authValidation";
export type SessionState = { phase: "booting" | "signedOut" | "authenticated" | "unavailable"; user: AuthUser | null; error: string };
type Storage = { load(): Promise<SessionCredential | null>; save(value: SessionCredential): Promise<void>; clear(): Promise<void> };
export class AuthSession {
  state: SessionState = { phase: "booting", user: null, error: "" };
  private listeners = new Set<() => void>();
  private revokers = new Set<() => void>();
  private version = 0;
  private restoring: Promise<void> | null = null;
  private signingIn = false;
  private credential: SessionCredential | null = null;
  constructor(readonly client: ApiClient, private store: Storage) {
    client.onUnauthorized = () => { void this.expire(); };
  }
  subscribe = (listener: () => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener); }; };
  subscribeRevocation = (listener: () => void) => { this.revokers.add(listener); return () => { this.revokers.delete(listener); }; };
  private publish(state: SessionState) { this.state = state; for (const listener of this.listeners) listener(); }
  private revoke() { for (const reset of this.revokers) reset(); }
  private async expire() {
    const version = ++this.version; this.revoke(); this.client.setToken(null); this.credential = null;
    this.publish({ phase: "signedOut", user: null, error: "Your session expired or was revoked. Please sign in again." });
    try { await this.store.clear(); } catch { if (version === this.version) this.publish({ ...this.state, error: "Session ended. Secure storage could not be cleared; sign in again to replace it." }); }
  }
  restore() {
    if (this.restoring) return this.restoring;
    const version = ++this.version;
    this.revoke(); this.publish({ phase: "booting", user: null, error: "" });
    this.restoring = (async () => {
      try {
        const credential = await this.store.load();
        if (version !== this.version) return;
        if (!credential || !validToken(credential.token || "") || credential.baseUrl !== this.client.baseUrl || !(Date.parse(credential.expiresAt) > Date.now())) {
          this.client.setToken(null); this.credential = null;
          if (credential) await this.store.clear();
          if (version === this.version) this.publish({ phase: "signedOut", user: null, error: "" });
          return;
        }
        this.credential = credential;
        this.client.setToken(credential.token);
        const user = authUser(await this.client.request("/api/auth/me", { authenticated: true }));
        if (version === this.version) this.publish({ phase: "authenticated", user, error: "" });
      } catch (error) {
        if (version !== this.version) return;
        this.client.setToken(null);
        this.publish({ phase: "unavailable", user: null, error: error instanceof Error ? error.message : "Unable to verify your session." });
      } finally { this.restoring = null; }
    })();
    return this.restoring;
  }
  async login(email: string, password: string) {
    if (this.signingIn) throw new Error("A sign-in request is already in progress.");
    this.signingIn = true;
    const version = ++this.version;
    try {
      const result = await this.client.request<NativeLogin>("/api/auth/login", { body: { email: email.trim(), password, remember: true }, credential: this.client.getToken() || (this.credential?.baseUrl === this.client.baseUrl ? this.credential.token : undefined) });
      const user = authUser(result.user);
      if (!validToken(result.session_token || "") || !(Date.parse(result.expires_at) > Date.now())) throw new Error("The backend did not return a native session. Update the backend before using mobile sign-in.");
      if (version !== this.version) {
        await this.client.request("/api/auth/logout", { body: {}, credential: result.session_token }).catch(() => {});
        return;
      }
      this.client.setToken(result.session_token);
      const credential = { baseUrl: this.client.baseUrl, token: result.session_token, expiresAt: result.expires_at };
      try { await this.store.save(credential); }
      catch {
        await this.client.request("/api/auth/logout", { body: {}, credential: result.session_token }).catch(() => {});
        this.client.setToken(null);
        throw new Error("Could not securely save the session. Sign-in was not completed.");
      }
      if (version === this.version) { this.credential = credential; this.revoke(); this.publish({ phase: "authenticated", user, error: "" }); }
      else {
        await this.client.request("/api/auth/logout", { body: {}, credential: result.session_token }).catch(() => {});
        await this.store.clear();
      }
    } finally { this.signingIn = false; }
  }
  async logout() {
    const credential = this.client.getToken() || (this.credential?.baseUrl === this.client.baseUrl ? this.credential.token : null);
    this.credential = null;
    const version = ++this.version; this.revoke(); this.client.setToken(null);
    this.publish({ phase: "signedOut", user: null, error: "" });
    const results = await Promise.allSettled([
      this.store.clear(),
      credential ? this.client.request("/api/auth/logout", { body: {}, credential }) : Promise.resolve(),
    ]);
    if (version === this.version && results.some(result => result.status === "rejected")) this.publish({ ...this.state, error: "Signed out locally. The server session or secure storage could not be cleared. Retry when connected." });
  }
  async check() {
    if (this.restoring || !this.state.user) return;
    const version = this.version;
    try {
      const user = authUser(await this.client.request("/api/auth/me", { authenticated: true }));
      if (version === this.version) {
        if (JSON.stringify(user) !== JSON.stringify(this.state.user)) this.revoke();
        this.publish({ phase: "authenticated", user, error: "" });
      }
    } catch (error) {
      if (version !== this.version || error instanceof ApiError && error.status === 401) return;
      this.revoke(); this.client.setToken(null);
      this.publish({ phase: "unavailable", user: null, error: error instanceof Error ? error.message : "Session check failed." });
    }
  }
}
