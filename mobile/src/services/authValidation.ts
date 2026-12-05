export const validEmail = (value: string) => value.trim().length <= 254 && /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim());
export const validPassword = (value: string) => value.length >= 8 && value.length <= 128 && [/[a-z]/, /[A-Z]/, /[0-9]/, /[^a-zA-Z0-9\s]/].every(rule => rule.test(value));
export const validOtp = (value: string) => /^\d{6}$/.test(value);
export const validChallenge = (value: string) => /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
export const validToken = (value: string) => /^[A-Za-z0-9_-]{43}$/.test(value);
export function normalizeBaseUrl(value: string, development: boolean): string {
  try {
    const url = new URL(value.trim());
    if (!url.hostname || url.username || url.password || url.search || url.hash || !["", "/"].includes(url.pathname) || (url.protocol !== "https:" && !(development && url.protocol === "http:"))) throw new Error();
    return url.origin;
  } catch { throw new Error("Enter an HTTPS backend origin. HTTP is allowed only in development builds."); }
}
