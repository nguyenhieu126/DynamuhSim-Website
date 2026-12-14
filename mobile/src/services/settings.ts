export function validBackendUrl(value: string, allowLoopback = false) {
  try {
    const u = new URL(value);
    return (
      /^https?:$/.test(u.protocol) &&
      !u.username &&
      !u.password &&
      !!u.hostname &&
      (allowLoopback || !["localhost", "127.0.0.1", "[::1]"].includes(u.hostname))
    );
  } catch {
    return false;
  }
}
export function validateSettings(
  s: import("../data/settings").LocalSettings,
  development = false,
): string | null {
  if (!s.robotName.trim() || s.robotName.trim().length > 48)
    return "Robot name must contain 1–48 characters.";
  if (s.backendUrl && !validBackendUrl(s.backendUrl, development))
    return "Use an HTTP(S) device-accessible URL, without credentials or localhost.";
  const fields: [number, number, number][] = [
    [s.maxSpeed, 0.01, 2],
    [s.maxAcceleration, 0.01, 5],
    [s.wheelRadius, 0.01, 0.3],
    [s.robotLength, 0.1, 2],
    [s.robotWidth, 0.1, 2],
    [s.confidence, 0.1, 1],
    [s.commandTimeout, 0.1, 2],
    [s.watchdogTimeout, 0.2, 5],
  ];
  if (fields.some(([v, min, max]) => !Number.isFinite(v) || v < min || v > max))
    return "A numeric setting is outside its supported range.";
  if (s.commandTimeout >= s.watchdogTimeout)
    return "Watchdog timeout must exceed command timeout.";
  return null;
}
