import { AuthError } from "../contexts/AuthContext";
import { API_BASE } from "./providers";
import { apiMessage } from "./vietnamese";

export const roles = ["ADMIN", "OPERATOR", "VIEWER"] as const;
export const statuses = ["ACTIVE", "PENDING", "DISABLED"] as const;
export type SystemUser = {
  id: string; full_name: string; email: string; role: typeof roles[number]; status: typeof statuses[number];
  email_verified_at: string | null; last_login_at: string | null; created_at: string; updated_at: string;
};
export type UserList = {
  items: SystemUser[]; total: number; page: number; page_size: number;
  summary: { total: number; active: number; pending: number; disabled: number };
};
// Apply only a committed server response; the next list request reconciles other changes.
export function patchUserList(list: UserList, saved: SystemUser, previous: SystemUser | null,
  filters: { search: string; role: string; status: string }): UserList {
  const matches = (account: SystemUser) => (!filters.role || account.role === filters.role)
    && (!filters.status || account.status === filters.status)
    && (!filters.search || [account.full_name, account.email].some(value => value.toLowerCase().includes(filters.search.toLowerCase())));
  const index = list.items.findIndex(account => account.id === saved.id);
  const items = list.items.filter(account => account.id !== saved.id);
  if (matches(saved)) {
    if (index >= 0) items.splice(index, 0, saved);
    else if (!previous && list.page === 1) items.unshift(saved);
  }
  const summary = { ...list.summary, total: list.summary.total + (previous ? 0 : 1) };
  for (const status of statuses) {
    const key = status.toLowerCase() as "active" | "pending" | "disabled";
    summary[key] += Number(saved.status === status) - Number(previous?.status === status);
  }
  return { ...list, items: items.slice(0, list.page_size), summary,
    total: Math.max(0, list.total + Number(matches(saved)) - Number(previous !== null && matches(previous))) };
}

export async function usersRequest<T>(path = "", body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`${API_BASE}/api/admin/users${path}`, {
    method: body === undefined ? "GET" : "POST", credentials: "include", cache: "no-store",
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(20000)]) : AbortSignal.timeout(20000),
    ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  if (response.status === 401) window.dispatchEvent(new Event("pbl6:unauthorized"));
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new AuthError(apiMessage(data?.detail, "Không thực hiện được yêu cầu. Hãy thử lại."), response.status);
  return data as T;
}
