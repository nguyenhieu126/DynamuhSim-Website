import { validChallenge, validEmail, validToken } from "./authValidation";
export type AuthLink = { kind: "reset"; challenge_id: string; token: string } | { kind: "verify"; challenge_id: string; email: string };
let pending: AuthLink | null = null;
const listeners = new Set<() => void>();
export const subscribePendingLink = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };
function publish(link: AuthLink | null) { pending = link; for (const listener of listeners) listener(); }
export const getPendingLink = () => pending;
export const clearPendingLink = () => { publish(null); };
export function parseAuthLink(value: string, website: string): AuthLink | null {
  try {
    const url = new URL(value);
    if (url.username || url.password) return null;
    const native = url.protocol === "pbl6:";
    if (!native && (!website || url.origin !== new URL(website).origin)) return null;
    const path = native ? (url.hostname + url.pathname).replace(/^\/+|\/+$/g, "") : url.pathname.replace(/^\//, "");
    const params = new URLSearchParams(url.hash.slice(1));
    const challenge_id = params.get("challenge_id") || "";
    if (!validChallenge(challenge_id)) return null;
    const token = params.get("token") || "", email = params.get("email") || "";
    if (path === "reset-password" && validToken(token)) return { kind: "reset", challenge_id, token };
    if (path === "verify-email" && validEmail(email)) return { kind: "verify", challenge_id, email };
  } catch { /* Never log secret-bearing URLs. */ }
  return null;
}
export function nativeIntent(path: string, website: string) {
  const link = parseAuthLink(path, website);
  if (link) { publish(link); return link.kind === "reset" ? "/reset-password" : "/verify-email"; }
  // Strip all fragments/queries from invalid auth links before Router can retain them.
  if (/reset-password|verify-email/.test(path)) { publish(null); return path.includes("reset-password") ? "/reset-password" : "/verify-email"; }
  return path;
}
