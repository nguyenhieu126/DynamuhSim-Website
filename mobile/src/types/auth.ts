export const roles = ["ADMIN", "OPERATOR", "VIEWER"] as const;
export const statuses = ["ACTIVE", "PENDING", "DISABLED"] as const;
export const permissions = ["view_data", "operate_robot", "edit_settings", "manage_users", "emergency_stop"] as const;
export type Role = typeof roles[number];
export type Permission = typeof permissions[number];
export type AuthUser = { id: string; full_name: string; email: string; role: Role; permissions: Permission[] };
export type SessionCredential = { baseUrl: string; token: string; expiresAt: string };
export type NativeLogin = { user: AuthUser; session_token: string; expires_at: string };
export type Verification = { challenge_id: string; email: string; resend_after: number; delivery_status: string };
export type SystemUser = Omit<AuthUser, "permissions"> & { status: typeof statuses[number]; email_verified_at: string | null; last_login_at: string | null; created_at: string; updated_at: string };
export type UserList = { items: SystemUser[]; total: number; page: number; page_size: number; summary: { total: number; active: number; pending: number; disabled: number } };
export function authUser(value: unknown): AuthUser {
  const user = value as AuthUser | null;
  if (!user || typeof user.id !== "string" || typeof user.full_name !== "string" || typeof user.email !== "string" || !roles.includes(user.role) || !Array.isArray(user.permissions) || !user.permissions.every(p => permissions.includes(p))) throw new Error("Invalid authentication response.");
  return user;
}
export const can = (user: AuthUser | null, permission: Permission) => Boolean(user?.permissions.includes(permission));
export const mayManageUsers = (user: AuthUser | null) => user?.role === "ADMIN" && can(user, "manage_users");
