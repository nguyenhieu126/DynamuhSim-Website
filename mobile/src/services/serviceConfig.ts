import { normalizeBaseUrl } from "./authValidation";

// Deployment configuration, never an end-user login preference.
export function serviceOrigin(
  configured: string | undefined,
  development: boolean,
  metroHost?: string,
  webPort = "8080",
): string {
  if (configured?.trim()) return normalizeBaseUrl(configured, development);
  if (!development) return "";
  if (metroHost && /^\d{1,5}$/.test(webPort) && Number(webPort) > 0 && Number(webPort) <= 65535) {
    try {
      const { hostname } = new URL(metroHost.includes("://") ? metroHost : "http://" + metroHost);
      const [first, second] = hostname.split(".").map(Number);
      const privateAddress = /^\d+\.\d+\.\d+\.\d+$/.test(hostname) &&
        (first === 10 || (first === 172 && second >= 16 && second <= 31) || (first === 192 && second === 168));
      if (privateAddress) return `http://${hostname}:${webPort}`;
    } catch {
      // A bundle without a usable LAN address can still use adb reverse.
    }
  }
  return "http://127.0.0.1:8000";
}
