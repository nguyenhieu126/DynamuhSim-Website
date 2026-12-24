import { API_BASE } from "./providers";
import { apiMessage } from "./vietnamese";
import type { OccupancyGrid, RobotPose, Room } from "../types/robot";

/** A position with a name: saved on the website, or a room marked on the robot. */
export type Spot = RobotPose & { key: string; name: string; kind: "place" | "room" };
export type StoredPlace = RobotPose & { id: string; name: string; map: string };

/** Identifies the map itself, so a place is never offered on a map it was not saved on. */
export const mapKey = (map: OccupancyGrid | null | undefined) => map
  ? `${map.width}x${map.height}@${map.resolution.toFixed(3)}|${map.origin.x.toFixed(2)},${map.origin.y.toFixed(2)},${map.origin.yaw.toFixed(1)}`
  : null;

const byName = (a: Spot, b: Spot) => a.name.localeCompare(b.name, "vi", { numeric: true });
/** Rooms first, then saved places; only those of the map on screen. */
export function spotsOn(map: string | null, places: StoredPlace[], rooms: Room[] | undefined): Spot[] {
  if (!map) return [];
  return [
    ...(rooms ?? []).map((room): Spot => ({ ...room, key: `room:${room.name}`, name: /^\d/.test(room.name) ? `Phòng ${room.name}` : room.name, kind: "room" })).sort(byName),
    ...places.filter(place => place.map === map).map(({ id, name, x, y, yaw }): Spot => ({ key: id, name, x, y, yaw, kind: "place" })).sort(byName),
  ];
}

/** Why a robot cannot stand at this point, or null. Checked before saving, when it is easy to correct. */
export function pointProblem(point: RobotPose, map: OccupancyGrid, keepout?: OccupancyGrid | null): string | null {
  const cell = (grid: OccupancyGrid) => {
    const angle = (grid.origin.yaw * Math.PI) / 180;
    const dx = point.x - grid.origin.x, dy = point.y - grid.origin.y;
    const column = Math.floor((Math.cos(angle) * dx + Math.sin(angle) * dy) / grid.resolution);
    const row = Math.floor((-Math.sin(angle) * dx + Math.cos(angle) * dy) / grid.resolution);
    return column < 0 || row < 0 || column >= grid.width || row >= grid.height ? undefined : grid.cells[row * grid.width + column];
  };
  const value = cell(map);
  if (value === undefined || value < 0) return "Điểm này nằm ngoài vùng đã quét của bản đồ.";
  if (value >= 65) return "Điểm này nằm trong tường.";
  if (keepout && (cell(keepout) ?? 0) >= 50) return "Điểm này nằm trong vùng cấm.";
  return null;
}

async function request(path = "", method = "GET", body?: unknown) {
  const response = await fetch(`${API_BASE}/api/places${path}`, {
    method, credentials: "include", cache: "no-store", signal: AbortSignal.timeout(10000),
    ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  if (response.status === 401) window.dispatchEvent(new Event("pbl6:unauthorized"));
  const data = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) throw new Error(response.status === 422 ? "Tên phải có từ 1 đến 40 ký tự." : apiMessage(data?.detail, "Máy chủ chưa lưu được điểm. Hãy thử lại."));
  return data;
}
const isPlace = (value: StoredPlace) => !!value && [value.id, value.name, value.map].every(item => typeof item === "string")
  && [value.x, value.y, value.yaw].every(Number.isFinite);

export const placesApi = {
  async list(): Promise<StoredPlace[]> {
    const data = await request();
    if (!Array.isArray(data) || !data.every(isPlace)) throw new Error("Máy chủ trả về danh sách điểm không hợp lệ.");
    return data;
  },
  add: (name: string, { x, y, yaw }: RobotPose, map: string): Promise<StoredPlace> => request("", "POST", { name, x, y, yaw, map }),
  rename: (id: string, name: string): Promise<StoredPlace> => request(`/${encodeURIComponent(id)}`, "PUT", { name }),
  remove: (id: string): Promise<null> => request(`/${encodeURIComponent(id)}`, "DELETE"),
};
