import { useEffect, useRef, useState, type FormEvent } from "react";
import { Eye, Pencil, Plus, RefreshCw, Shield, UserCheck, UserMinus, Users } from "lucide-react";
import { Badge, Button, Card, DataTable, Empty, Metric, Notice } from "../components/common/UI";
import { AuthError, useAuth } from "../contexts/AuthContext";
import { validEmail, validPassword } from "../data/authPreview";
import { patchUserList, roles, statuses, usersRequest, type SystemUser, type UserList } from "../services/users";
import "../styles/manage-users.css";

type DialogState = { kind: "create" } | { kind: "details" | "edit" | "status"; user: SystemUser };
const date = (value: string | null) => value ? new Date(value).toLocaleString("en-GB") : "Never";
const message = (error: unknown) => error instanceof Error && error.name !== "TypeError" ? error.message : "Unable to complete request. Please retry.";

function UserDialog({ state, ownId, onSaved, onClose }: {
  state: DialogState; ownId?: string; onSaved: (notice: string, saved: SystemUser) => void; onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const existing = state.kind === "create" ? undefined : state.user;
  const [record, setRecord] = useState(existing);
  const [name, setName] = useState(existing?.full_name || "");
  const [email, setEmail] = useState(existing?.email || "");
  const [role, setRole] = useState<SystemUser["role"]>(existing?.role || "VIEWER");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(state.kind === "details");
  const pending = useRef(false);
  useEffect(() => { const el = dialog.current!; el.showModal(); return () => el.close(); }, []);
  useEffect(() => {
    if (state.kind !== "details") return;
    const abort = new AbortController();
    usersRequest<SystemUser>(`/${state.user.id}`, undefined, abort.signal).then(setRecord).catch(failure => {
      if (!abort.signal.aborted) setError(message(failure));
    }).finally(() => { if (!abort.signal.aborted) setLoading(false); });
    return () => abort.abort();
  }, [state]);
  const disabled = existing?.status === "DISABLED";
  const title = state.kind === "create" ? "Create User" : state.kind === "edit" ? "Edit User / Change Role" : state.kind === "details" ? "User Details" : `${disabled ? "Enable" : "Disable"} Account`;
  async function save(event?: FormEvent) {
    event?.preventDefault();
    if (pending.current) return;
    setError("");
    if (state.kind !== "status") {
      if (!name.trim() || name.trim().length > 255 || !validEmail(email)) { setError("Enter a full name and valid email address."); return; }
      if (state.kind === "create" && (!validPassword(password) || password.length > 128)) { setError("Use 8–128 characters, mixed case, a number and symbol."); return; }
    }
    pending.current = true; setBusy(true);
    try {
      if (state.kind === "create") {
        const result = await usersRequest<{ user: SystemUser }>("", { full_name: name.trim(), email: email.trim(), role, password });
        setPassword("");
        onSaved("Account created. Verification email queued.", result.user);
      } else if (state.kind === "status") {
        const result = await usersRequest<SystemUser>(`/${state.user.id}/status`, { enabled: disabled });
        onSaved(disabled ? "Account enabled. Unverified users must verify their email." : "Account disabled. Existing sessions revoked.", result);
      } else if (existing) {
        const result = await usersRequest<SystemUser>(`/${existing.id}`, { full_name: name.trim(), role });
        onSaved(role !== existing.role ? "User updated. Existing sessions revoked after the role change." : "User updated.", result);
      }
    } catch (failure) { setError(message(failure)); }
    finally { pending.current = false; setBusy(false); }
  }
  return <dialog ref={dialog} className="users-dialog" aria-labelledby="user-dialog-title" aria-busy={busy || loading} onCancel={event => { if (pending.current) event.preventDefault(); else onClose(); }}>
    <h2 id="user-dialog-title">{title}</h2>
    {state.kind === "details" ? <>
      {loading ? <Empty loading title="Loading user" detail="Fetching account details…" /> : !error && record && <dl className="users-details">{Object.entries({ Name: record.full_name, Email: record.email, Role: record.role, Status: record.status, "Email verification": record.email_verified_at ? `Verified · ${date(record.email_verified_at)}` : "Unverified", "Last login": date(record.last_login_at), Created: date(record.created_at), Updated: date(record.updated_at) }).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>}
      {error && <p role="alert">{error}</p>}<Button onClick={onClose}>Close</Button>
    </> : state.kind === "status" && existing ? <>
      <p className="users-dialog-description">{disabled ? "Enable" : "Disable"} <strong>{existing.full_name}</strong>? {disabled ? "Email verification is still required before sign-in." : "This will revoke all of their sessions."}</p>
      {error && <p role="alert">{error}</p>}
      <div className="users-dialog-actions"><Button disabled={busy} onClick={onClose}>Cancel</Button><Button disabled={busy} variant={disabled ? "primary" : "danger"} onClick={() => void save()}>{busy ? "Saving…" : `${disabled ? "Enable" : "Disable"} Account`}</Button></div>
    </> : <form onSubmit={event => void save(event)}>
      <label>Full name<input autoFocus required maxLength={255} disabled={busy} autoComplete="name" value={name} onChange={event => setName(event.target.value)} /></label>
      <label>Email<input type="email" required maxLength={254} disabled={busy} readOnly={state.kind !== "create"} autoComplete="email" value={email} onChange={event => setEmail(event.target.value)} /></label>
      {state.kind === "edit" && <p className="muted">Email is tied to this account's verification and cannot be changed here.</p>}
      <label>Role<select aria-label="Role" disabled={busy || existing?.id === ownId} value={role} onChange={event => setRole(event.target.value as SystemUser["role"])}>{roles.map(value => <option key={value}>{value}</option>)}</select></label>
      {state.kind === "create" && <><label>Initial password<input type="password" required minLength={8} maxLength={128} autoComplete="new-password" disabled={busy} value={password} onChange={event => setPassword(event.target.value)} /></label><p className="muted">Use mixed case, a number and symbol. The user will receive an email verification link before they can sign in.</p></>}
      {error && <p role="alert">{error}</p>}<div className="users-dialog-actions"><Button disabled={busy} onClick={onClose}>Cancel</Button><Button disabled={busy} variant="primary" type="submit">{busy ? "Saving…" : state.kind === "create" ? "Create User" : "Save Changes"}</Button></div>
    </form>}
  </dialog>;
}

export default function ManageUsers() {
  const { user, refresh } = useAuth();
  const [data, setData] = useState<UserList | null>(null);
  const [query, setQuery] = useState(""); const [search, setSearch] = useState("");
  const [role, setRole] = useState(""); const [status, setStatus] = useState(""); const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true); const [error, setError] = useState("");
  const [reload, setReload] = useState(0); const [dialog, setDialog] = useState<DialogState | null>(null); const [notice, setNotice] = useState("");
  const request = useRef<AbortController | null>(null);
  const loadedFilters = useRef({ search: "", role: "", status: "" });
  useEffect(() => { const timer = window.setTimeout(() => { setSearch(query.trim()); setPage(1); }, 200); return () => clearTimeout(timer); }, [query]);
  useEffect(() => {
    const abort = new AbortController();
    request.current = abort;
    setLoading(true); setError("");
    const params = new URLSearchParams({ q: search, role, status, page: String(page), page_size: "10" });
    if (!role) params.delete("role"); if (!status) params.delete("status");
    usersRequest<UserList>(`?${params}`, undefined, abort.signal).then(result => {
      if (abort.signal.aborted) return;
      const last = Math.max(1, Math.ceil(result.total / result.page_size));
      if (page > last) setPage(last); else { loadedFilters.current = { search, role, status }; setData(result); }
    }).catch(failure => {
      if (!abort.signal.aborted) {
        if (failure instanceof AuthError && [401, 403].includes(failure.status)) setData(null);
        setError(message(failure));
      }
    })
      .finally(() => { if (!abort.signal.aborted) setLoading(false); });
    return () => abort.abort();
  }, [search, role, status, page, reload]);
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  const saved = (text: string, record: SystemUser) => {
    const previous = dialog && dialog.kind !== "create" ? dialog.user : null;
    const editedSelf = previous?.id === user?.id;
    request.current?.abort(); // A list fetched before this commit must not overwrite it.
    setData(current => current ? patchUserList(current, record, previous, loadedFilters.current) : current);
    setDialog(null); setNotice(text); setReload(value => value + 1);
    if (editedSelf) void refresh();
  };
  return <div className="page-stack manage-users">
    <div className="page-heading"><Users /><div><h1>Manage Users</h1><p>Manage system users and their permissions.</p></div><Button variant="primary" className="users-add" onClick={() => setDialog({ kind: "create" })}><Plus size={18} /> Add User</Button></div>
    {notice && <Notice>{notice}</Notice>}
    <div className="grid grid-four users-summary"><Metric label="Total Users" value={data?.summary.total ?? "—"} detail="Registered accounts" icon={Users} /><Metric label="Active Users" value={data?.summary.active ?? "—"} detail="Verified and enabled" icon={UserCheck} /><Metric label="Pending Verification" value={data?.summary.pending ?? "—"} detail="Awaiting email verification" icon={Shield} /><Metric label="Disabled Users" value={data?.summary.disabled ?? "—"} detail="Sign-in blocked" icon={UserMinus} /></div>
    <Card title="Users List" icon={Users} action={<Button aria-label="Refresh users" disabled={loading} onClick={() => setReload(value => value + 1)}><RefreshCw size={16} /> Refresh</Button>}>
      <div className="users-filters"><label>Search users<input type="search" maxLength={254} placeholder="Name or email" value={query} onChange={event => setQuery(event.target.value)} /></label><label>Role<select aria-label="Role" value={role} onChange={event => { setRole(event.target.value); setPage(1); }}><option value="">All roles</option>{roles.map(value => <option key={value}>{value}</option>)}</select></label><label>Account status<select aria-label="Account status" value={status} onChange={event => { setStatus(event.target.value); setPage(1); }}><option value="">All statuses</option>{statuses.map(value => <option key={value}>{value}</option>)}</select></label></div>
      {loading && data && <p role="status" aria-live="polite">Updating users…</p>}
      {error && <><Notice critical>{error}</Notice><Button onClick={() => setReload(value => value + 1)}>Retry</Button></>}
      <div aria-busy={loading}>
      {!data ? loading && <Empty loading title="Loading users" detail="Fetching accounts…" /> : !data.items.length ? <Empty title={search || role || status ? "No matching users" : "No users yet"} detail="Adjust filters or add a user." /> : <>
        <DataTable caption="System user accounts" columns={["User / Full name", "Email", "Role", "Status", "Email verification", "Last login", "Actions"]} rows={data.items.map(account => [<span className="users-name"><span className="users-avatar" aria-hidden="true">{account.full_name.split(/\s+/).map(part => part[0]).slice(0, 2).join("")}</span><strong>{account.full_name}</strong></span>, <span className="users-email">{account.email}</span>, <Badge tone={account.role === "ADMIN" ? "purple" : account.role === "OPERATOR" ? "blue" : "neutral"}>{account.role}</Badge>, <Badge tone={account.status === "ACTIVE" ? "green" : account.status === "DISABLED" ? "red" : "purple"}>{account.status}</Badge>, <Badge tone={account.email_verified_at ? "green" : "neutral"}>{account.email_verified_at ? "Verified" : "Unverified"}</Badge>, date(account.last_login_at), <div className="users-actions"><Button aria-label={`View details for ${account.full_name}`} onClick={() => setDialog({ kind: "details", user: account })}><Eye size={17} /></Button><Button aria-label={`Edit user ${account.full_name}`} onClick={() => setDialog({ kind: "edit", user: account })}><Pencil size={17} /></Button><Button disabled={account.id === user?.id} title={account.id === user?.id ? "You cannot disable your own account" : undefined} aria-label={`${account.status === "DISABLED" ? "Enable" : "Disable"} account for ${account.full_name}`} onClick={() => setDialog({ kind: "status", user: account })}>{account.status === "DISABLED" ? <UserCheck size={17} /> : <UserMinus size={17} />}</Button></div>])} />
        <div className="users-pagination"><span>Showing {(page - 1) * data.page_size + 1}–{Math.min(page * data.page_size, data.total)} of {data.total} users</span><div><Button disabled={page === 1} onClick={() => setPage(page - 1)}>Previous</Button><span aria-live="polite">Page {page} of {pages}</span><Button disabled={page === pages} onClick={() => setPage(page + 1)}>Next</Button></div></div>
      </>}
      </div>
    </Card>
    {dialog && <UserDialog state={dialog} ownId={user?.id} onSaved={saved} onClose={() => setDialog(null)} />}
  </div>;
}
