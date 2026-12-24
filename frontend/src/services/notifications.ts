import { API_BASE } from "./providers";

export const notificationTypes = [
  "GOAL_REACHED", "NAVIGATION_FAILED", "ROBOT_DISCONNECTED", "COLLISION_WARNING",
  "LOW_BATTERY", "EMERGENCY_STOP", "SYSTEM_INFO", "ROOM_RECOGNIZED", "ROOM_UNVERIFIED",
] as const;
/** What the system reports today. The list above only keeps older stored rows readable. */
export const notificationLabels = {
  GOAL_REACHED: "Đã đến mục tiêu", NAVIGATION_FAILED: "Không tới được mục tiêu",
} as const;
/** Worth interrupting for; anything else waits quietly behind the bell. */
export const toastTypes: ReadonlySet<string> = new Set([
  "GOAL_REACHED", "NAVIGATION_FAILED", "COLLISION_WARNING", "LOW_BATTERY", "EMERGENCY_STOP",
]);
export const notificationSeverities = ["SUCCESS", "INFO", "WARNING", "ERROR", "CRITICAL"] as const;

export type NotificationItem = {
  id: string;
  event_id: string;
  type: typeof notificationTypes[number];
  severity: typeof notificationSeverities[number];
  title: string;
  message: string;
  email_status: string;
  is_read: boolean;
  created_at: string;
  read_at: string | null;
  metadata: Record<string, unknown>;
};
export type NotificationList = { user_id: string; items: NotificationItem[]; total: number; unread_count: number; as_of?: string };

type Cursor = { latest: number; ids: Set<string> };

// The first snapshot seeds the cursor. A reconnect or a repeated snapshot never
// replays notifications at or before the last observed creation time.
export function collectNewNotifications(cursor: Cursor | null, items: NotificationItem[]) {
  let latest = cursor?.latest ?? -Infinity;
  let ids = new Set(cursor?.ids);
  const newItems: NotificationItem[] = [];
  const seen = new Set<string>();
  for (const item of items) {
    if (seen.has(item.id)) continue;
    seen.add(item.id);
    const time = Date.parse(item.created_at);
    if (!Number.isFinite(time)) continue;
    if (cursor && !item.is_read && (time > cursor.latest || (time === cursor.latest && !cursor.ids.has(item.id)))) {
      newItems.push(item);
    }
    if (time > latest) {
      latest = time;
      ids = new Set([item.id]);
    } else if (time === latest) {
      ids.add(item.id);
    }
  }
  return { cursor: { latest, ids }, newItems };
}

export function parseNotificationList(value: unknown): NotificationList | null {
  const list = value as NotificationList | null;
  if (!list || typeof list.user_id !== "string" || !Number.isInteger(list.unread_count) || list.unread_count < 0
      || !Number.isInteger(list.total) || list.total < 0 || !Array.isArray(list.items)) return null;
  if (list.items.some(item => !item ||
      ![item.id, item.event_id, item.title, item.message, item.email_status, item.created_at].every(v => typeof v === "string")
      || !notificationTypes.includes(item.type) || !notificationSeverities.includes(item.severity)
      || !Number.isFinite(Date.parse(item.created_at)) || typeof item.is_read !== "boolean")) return null;
  return list;
}

export class NotificationAccountMismatch extends Error {
  constructor() { super("Tài khoản đã thay đổi. Đang tải lại phiên."); }
}

async function request(path: string, method: "GET" | "POST", signal?: AbortSignal) {
  const response = await fetch(`${API_BASE}/api/notifications${path}`, {
    method, credentials: "include", cache: "no-store",
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(10000)]) : AbortSignal.timeout(10000),
  });
  if (response.status === 401) window.dispatchEvent(new Event("pbl6:unauthorized"));
  if (response.status === 409) throw new NotificationAccountMismatch();
  if (!response.ok) throw new Error("Chưa tải được thông báo. Hãy thử lại.");
  return response.json();
}

export async function fetchNotifications(query: URLSearchParams, userId: string, signal?: AbortSignal): Promise<NotificationList> {
  const list = parseNotificationList(await request(`?${query}`, "GET", signal));
  if (!list) throw new Error("Máy chủ trả về thông báo không hợp lệ.");
  if (list.user_id !== userId) throw new NotificationAccountMismatch();
  return list;
}

export async function readNotification(userId: string, id?: string): Promise<{ unread_count: number; as_of?: string }> {
  const path = id ? `/${encodeURIComponent(id)}/read` : "/read-all";
  const result = await request(`${path}?expected_user_id=${encodeURIComponent(userId)}`, "POST");
  if (result?.user_id !== userId) throw new NotificationAccountMismatch();
  if (!Number.isInteger(result?.unread_count) || result.unread_count < 0) {
    throw new Error("Máy chủ trả về thông báo không hợp lệ.");
  }
  return result;
}

export function notificationTime(timestamp: string) {
  return new Date(timestamp).toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh" });
}
