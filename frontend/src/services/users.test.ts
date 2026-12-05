import { describe, expect, it } from "vitest";
import { patchUserList, type SystemUser, type UserList } from "./users";

const account: SystemUser = { id: "viewer", full_name: "Real Viewer", email: "viewer@example.com", role: "VIEWER", status: "ACTIVE", email_verified_at: "2026-11-27T00:00:00Z", last_login_at: null, created_at: "2026-11-27T00:00:00Z", updated_at: "2026-11-27T00:00:00Z" };
const filters = { search: "", role: "", status: "" };
const list = (): UserList => ({ items: [account], total: 1, page: 1, page_size: 10, summary: { total: 1, active: 1, pending: 0, disabled: 0 } });

describe("committed user updates before background list refresh", () => {
  it("updates a role immediately without mutating the previous list", () => {
    const before = list();
    const saved = { ...account, role: "OPERATOR" as const };
    const result = patchUserList(before, saved, account, filters);
    expect(result.items[0]).toEqual(saved);
    expect(result.total).toBe(1);
    expect(result.summary).toEqual(before.summary);
    expect(before.items[0].role).toBe("VIEWER");
  });
  it("removes an account that no longer matches the role filter", () => {
    const result = patchUserList(list(), { ...account, role: "OPERATOR" }, account, { ...filters, role: "VIEWER" });
    expect(result.items).toEqual([]);
    expect(result.total).toBe(0);
    expect(result.summary.total).toBe(1);
  });
  it("updates global counters and filtered totals after disabling an account", () => {
    const result = patchUserList(list(), { ...account, status: "DISABLED" }, account, { ...filters, status: "ACTIVE" });
    expect(result.items).toEqual([]);
    expect(result.total).toBe(0);
    expect(result.summary).toEqual({ total: 1, active: 0, pending: 0, disabled: 1 });
  });
  it("applies case-insensitive search after a name change", () => {
    const result = patchUserList(list(), { ...account, full_name: "Renamed" }, account, { ...filters, search: "REAL" });
    expect(result.total).toBe(0);
    expect(result.items).toEqual([]);
  });
  it("adds a created account once and preserves page size", () => {
    const before = { ...list(), page_size: 1 };
    const result = patchUserList(before, { ...account, id: "created", status: "PENDING", email_verified_at: null }, null, filters);
    expect(result.items.map(user => user.id)).toEqual(["created"]);
    expect(result.total).toBe(2);
    expect(result.summary).toEqual({ total: 2, active: 1, pending: 1, disabled: 0 });
  });
  it("does not insert a new account into a later page or a mismatched search", () => {
    const created = { ...account, id: "created", full_name: "New Account", email: "new@example.com" };
    const later = patchUserList({ ...list(), page: 2 }, created, null, filters);
    expect(later.items).toEqual([account]);
    expect(later.total).toBe(2);
    const filtered = patchUserList(list(), created, null, { ...filters, search: "viewer" });
    expect(filtered.items).toEqual([account]);
    expect(filtered.total).toBe(1);
    expect(filtered.summary.total).toBe(2);
  });
});
