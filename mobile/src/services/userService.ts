import { api } from "./apiClient";
import type { Role, SystemUser, UserList } from "../types/auth";
export const listUsers = (query: { q: string; role: string; status: string; page: number }, signal?: AbortSignal) => {
  const params = new URLSearchParams({ q: query.q, page: String(query.page), page_size: "10" });
  if (query.role) params.set("role", query.role); if (query.status) params.set("status", query.status);
  return api.request<UserList>(`/api/admin/users?${params}`, { authenticated: true, signal });
};
export const userDetails = (id: string, signal?: AbortSignal) => api.request<SystemUser>(`/api/admin/users/${encodeURIComponent(id)}`, { authenticated: true, signal });
export const createUser = (body: { full_name: string; email: string; password: string; role: Role }) => api.request<{ user: SystemUser; delivery_status: string }>("/api/admin/users", { authenticated: true, body });
export const editUser = (id: string, full_name: string, role: Role) => api.request<SystemUser>(`/api/admin/users/${encodeURIComponent(id)}`, { authenticated: true, body: { full_name, role } });
export const setUserEnabled = (id: string, enabled: boolean) => api.request<SystemUser>(`/api/admin/users/${encodeURIComponent(id)}/status`, { authenticated: true, body: { enabled } });
