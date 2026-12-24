import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { operatorControl } from "../services/control";
import { API_BASE } from "../services/providers";
import { apiMessage } from "../services/vietnamese";

export type Permission = "view_data" | "operate_robot" | "edit_settings" | "manage_users" | "emergency_stop";
export type AuthUser = { id: string; email: string; full_name: string; role: "ADMIN" | "OPERATOR" | "VIEWER"; permissions: Permission[] };
class AuthError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}
async function request(path: string, body?: unknown) {
  const response = await fetch(`${API_BASE}/api/auth/${path}`, {
    method: body === undefined ? "GET" : "POST",
    credentials: "include", cache: "no-store", signal: AbortSignal.timeout(65000),
    ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  const data = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) throw new AuthError(apiMessage(data?.detail, "Dịch vụ đăng nhập chưa sẵn sàng. Hãy thử lại."), response.status);
  return data;
}
function verifiedUser(data: unknown): AuthUser {
  const user = data as AuthUser | null;
  if (!user || typeof user.id !== "string" || typeof user.email !== "string" || typeof user.full_name !== "string" || !["ADMIN", "OPERATOR", "VIEWER"].includes(user.role) || !Array.isArray(user.permissions) || !user.permissions.every(permission => ["view_data", "operate_robot", "edit_settings", "manage_users", "emergency_stop"].includes(permission))) throw new Error("Máy chủ trả về dữ liệu đăng nhập không hợp lệ.");
  return user;
}
function useAuthStore() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [checking, setChecking] = useState(true);
  const [error, setError] = useState("");
  /** Set only when a session ends on its own, so the sign-in page can say why it appeared. */
  const [expired, setExpired] = useState(false);
  const generation = useRef(0);
  const signedIn = useRef(false);
  signedIn.current = user !== null;
  const refresh = useCallback(async () => {
    const version = ++generation.current;
    try {
      const check = () => request("me").then(verifiedUser);
      // Another tab may be replacing the session cookie at this very moment: ask twice before
      // sending a working operator back to the sign-in page.
      const result = await check().catch(async failure => {
        if (!signedIn.current || !(failure instanceof AuthError) || failure.status !== 401) throw failure;
        await new Promise(resolve => window.setTimeout(resolve, 800));
        return check();
      });
      if (version === generation.current) { setUser(result); setError(""); setExpired(false); }
    } catch (failure) {
      if (version === generation.current) {
        // Only a definite 401 ends the session. A slow database, backend restart or Wi-Fi drop
        // keeps the signed-in user; the 60 s poll checks again.
        const signedOut = failure instanceof AuthError && failure.status === 401;
        if (signedOut) { setExpired(signedIn.current); setUser(null); }
        setError(signedOut ? "" : "Chưa kiểm tra được phiên đăng nhập.");
      }
    } finally {
      if (version === generation.current) setChecking(false);
    }
  }, []);
  useEffect(() => { void refresh(); return () => { generation.current++; }; }, [refresh]);
  // Opening the site while the server or database wakes up: keep trying instead of asking to sign in.
  useEffect(() => {
    if (!error || user) return;
    const timer = window.setInterval(() => void refresh(), 3000);
    return () => window.clearInterval(timer);
  }, [error, user, refresh]);
  useEffect(() => {
    const changed = () => { void refresh(); };
    const visible = () => { if (document.visibilityState === "visible") changed(); };
    const storage = (event: StorageEvent) => { if (event.key === "pbl6-auth-change") changed(); };
    window.addEventListener("pbl6:unauthorized", changed);
    window.addEventListener("storage", storage);
    if (user) { window.addEventListener("focus", changed); document.addEventListener("visibilitychange", visible); }
    const timer = user ? window.setInterval(changed, 60000) : undefined;
    return () => { window.removeEventListener("pbl6:unauthorized", changed); window.removeEventListener("storage", storage); window.removeEventListener("focus", changed); document.removeEventListener("visibilitychange", visible); window.clearInterval(timer); };
  }, [refresh, user?.id]);
  async function login(email: string, password: string, remember: boolean) {
    const version = ++generation.current;
    try {
      const result = verifiedUser(await request("login", { email, password, remember }));
      if (version === generation.current) {
        setUser(result); setError(""); setChecking(false); setExpired(false);
        try { localStorage.setItem("pbl6-auth-change", String(Date.now())); } catch { /* Storage is optional. */ }
      }
    } catch (failure) {
      setChecking(false);
      throw failure instanceof Error ? failure : new Error("Không đăng nhập được. Hãy thử lại.");
    }
  }
  async function logout() {
    generation.current++;
    await Promise.race([operatorControl.release(), new Promise(resolve => window.setTimeout(resolve, 1000))]);
    await request("logout", {});
    setUser(null); setError(""); setChecking(false); setExpired(false);
    try { localStorage.setItem("pbl6-auth-change", String(Date.now())); } catch { /* Storage is optional, never an authentication source. */ }
  }
  const can = useCallback((permission: Permission) => Boolean(user?.permissions.includes(permission)), [user]);
  return { user, checking, error, expired, refresh, login, logout, can };
}
const AuthContext = createContext<ReturnType<typeof useAuthStore> | null>(null);
export function AuthProvider({ children }: { children: ReactNode }) {
  const auth = useAuthStore();
  return <AuthContext.Provider value={auth}>{children}</AuthContext.Provider>;
}
export function useAuth() {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error("AuthProvider missing");
  return auth;
}

export { request as authRequest, AuthError };
