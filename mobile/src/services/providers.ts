import type { Snapshot } from "../types/robot";
export function liveSnapshot(payload: Snapshot | null): Snapshot | null {
  return payload?.source === "live" && payload.status ? payload : null;
}
