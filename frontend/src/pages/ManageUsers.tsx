import { useEffect, useRef, useState, type FormEvent } from "react";
import { Eye, Pencil, Plus, RefreshCw, Shield, UserCheck, UserMinus, Users } from "lucide-react";
import { Badge, Button, Card, DataTable, Empty, Metric, Notice } from "../components/common/UI";
import { AuthError, useAuth } from "../contexts/AuthContext";
import { validEmail, validPassword } from "../data/authPreview";
import { accountStatusLabel, errorText, roleLabel } from "../services/vietnamese";
import { showToast } from "../services/toasts";
import { patchUserList, roles, statuses, usersRequest, type SystemUser, type UserList } from "../services/users";
import "../styles/manage-users.css";

type DialogState = { kind: "create" } | { kind: "details" | "edit" | "status"; user: SystemUser };
const date = (value: string | null) => value ? new Date(value).toLocaleString("vi-VN") : "Chưa có";
const message = (error: unknown) => errorText(error, "Không thực hiện được yêu cầu. Hãy thử lại.");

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
  const title = state.kind === "create" ? "Tạo người dùng" : state.kind === "edit" ? "Sửa người dùng" : state.kind === "details" ? "Chi tiết người dùng" : `${disabled ? "Mở khóa" : "Khóa"} tài khoản`;
  async function save(event?: FormEvent) {
    event?.preventDefault();
    if (pending.current) return;
    setError("");
    if (state.kind !== "status") {
      if (!name.trim() || name.trim().length > 255 || !validEmail(email)) { setError("Hãy nhập họ tên và email hợp lệ."); return; }
      if (state.kind === "create" && (!validPassword(password) || password.length > 128)) { setError("Dùng 8–128 ký tự, có chữ hoa, chữ thường, số và ký hiệu."); return; }
    }
    pending.current = true; setBusy(true);
    try {
      if (state.kind === "create") {
        const result = await usersRequest<{ user: SystemUser }>("", { full_name: name.trim(), email: email.trim(), role, password });
        setPassword("");
        onSaved("Đã tạo tài khoản, đang gửi email xác minh.", result.user);
      } else if (state.kind === "status") {
        const result = await usersRequest<SystemUser>(`/${state.user.id}/status`, { enabled: disabled });
        onSaved(disabled ? "Đã mở khóa. Người dùng chưa xác minh phải xác minh email." : "Đã khóa tài khoản và đăng xuất mọi phiên.", result);
      } else if (existing) {
        const result = await usersRequest<SystemUser>(`/${existing.id}`, { full_name: name.trim(), role });
        onSaved(role !== existing.role ? "Đã đổi vai trò. Người dùng phải đăng nhập lại." : "Đã cập nhật người dùng.", result);
      }
    } catch (failure) { setError(message(failure)); }
    finally { pending.current = false; setBusy(false); }
  }
  return <dialog ref={dialog} className="users-dialog" aria-labelledby="user-dialog-title" aria-busy={busy || loading} onCancel={event => { if (pending.current) event.preventDefault(); else onClose(); }}>
    <h2 id="user-dialog-title">{title}</h2>
    {state.kind === "details" ? <>
      {loading ? <Empty loading title="Đang tải người dùng" detail="Đang lấy thông tin tài khoản…" /> : !error && record && <dl className="users-details">{Object.entries({ "Họ tên": record.full_name, Email: record.email, "Vai trò": roleLabel[record.role], "Trạng thái": accountStatusLabel[record.status], "Xác minh email": record.email_verified_at ? `Đã xác minh · ${date(record.email_verified_at)}` : "Chưa xác minh", "Đăng nhập gần nhất": date(record.last_login_at), "Ngày tạo": date(record.created_at), "Cập nhật": date(record.updated_at) }).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>}
      {error && <p role="alert">{error}</p>}<Button onClick={onClose}>Đóng</Button>
    </> : state.kind === "status" && existing ? <>
      <p className="users-dialog-description">{disabled ? "Mở khóa" : "Khóa"} tài khoản <strong>{existing.full_name}</strong>? {disabled ? "Người dùng vẫn phải xác minh email trước khi đăng nhập." : "Người dùng sẽ bị đăng xuất khỏi mọi thiết bị."}</p>
      {error && <p role="alert">{error}</p>}
      <div className="users-dialog-actions"><Button disabled={busy} onClick={onClose}>Hủy</Button><Button disabled={busy} variant={disabled ? "primary" : "danger"} onClick={() => void save()}>{busy ? "Đang lưu…" : `${disabled ? "Mở khóa" : "Khóa"} tài khoản`}</Button></div>
    </> : <form onSubmit={event => void save(event)}>
      <label>Họ tên<input autoFocus required maxLength={255} disabled={busy} autoComplete="name" value={name} onChange={event => setName(event.target.value)} /></label>
      <label>Email<input type="email" required maxLength={254} disabled={busy} readOnly={state.kind !== "create"} autoComplete="email" value={email} onChange={event => setEmail(event.target.value)} /></label>
      {state.kind === "edit" && <p className="muted">Email gắn với việc xác minh tài khoản nên không đổi được ở đây.</p>}
      <label>Vai trò<select aria-label="Vai trò" disabled={busy || existing?.id === ownId} value={role} onChange={event => setRole(event.target.value as SystemUser["role"])}>{roles.map(value => <option key={value} value={value}>{roleLabel[value]}</option>)}</select></label>
      {state.kind === "create" && <><label>Mật khẩu ban đầu<input type="password" required minLength={8} maxLength={128} autoComplete="new-password" disabled={busy} value={password} onChange={event => setPassword(event.target.value)} /></label><p className="muted">Dùng chữ hoa, chữ thường, số và ký hiệu. Người dùng sẽ nhận email xác minh trước khi đăng nhập được.</p></>}
      {error && <p role="alert">{error}</p>}<div className="users-dialog-actions"><Button disabled={busy} onClick={onClose}>Hủy</Button><Button disabled={busy} variant="primary" type="submit">{busy ? "Đang lưu…" : state.kind === "create" ? "Tạo người dùng" : "Lưu thay đổi"}</Button></div>
    </form>}
  </dialog>;
}

export default function ManageUsers() {
  const { user, refresh } = useAuth();
  const [data, setData] = useState<UserList | null>(null);
  const [query, setQuery] = useState(""); const [search, setSearch] = useState("");
  const [role, setRole] = useState(""); const [status, setStatus] = useState(""); const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true); const [error, setError] = useState("");
  const [reload, setReload] = useState(0); const [dialog, setDialog] = useState<DialogState | null>(null);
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
    setDialog(null); showToast({ key: "users", tone: "success", title: text }); setReload(value => value + 1);
    if (editedSelf) void refresh();
  };
  return <div className="page-stack manage-users">
    <div className="page-heading"><Users /><div><h1>Quản lý người dùng</h1><p>Quản lý tài khoản và quyền truy cập.</p></div><Button variant="primary" className="users-add" onClick={() => setDialog({ kind: "create" })}><Plus size={18} /> Thêm người dùng</Button></div>
    <div className="grid grid-four users-summary"><Metric label="Tổng số" value={data?.summary.total ?? "—"} detail="Tài khoản đã đăng ký" icon={Users} /><Metric label="Đang hoạt động" value={data?.summary.active ?? "—"} detail="Đã xác minh" icon={UserCheck} /><Metric label="Chờ xác minh" value={data?.summary.pending ?? "—"} detail="Chưa xác minh email" icon={Shield} /><Metric label="Đã khóa" value={data?.summary.disabled ?? "—"} detail="Không đăng nhập được" icon={UserMinus} /></div>
    <Card title="Danh sách người dùng" icon={Users} action={<Button aria-label="Tải lại danh sách" disabled={loading} onClick={() => setReload(value => value + 1)}><RefreshCw size={16} /> Tải lại</Button>}>
      <div className="users-filters"><label>Tìm người dùng<input type="search" maxLength={254} placeholder="Tên hoặc email" value={query} onChange={event => setQuery(event.target.value)} /></label><label>Vai trò<select aria-label="Vai trò" value={role} onChange={event => { setRole(event.target.value); setPage(1); }}><option value="">Tất cả vai trò</option>{roles.map(value => <option key={value} value={value}>{roleLabel[value]}</option>)}</select></label><label>Trạng thái<select aria-label="Trạng thái" value={status} onChange={event => { setStatus(event.target.value); setPage(1); }}><option value="">Tất cả trạng thái</option>{statuses.map(value => <option key={value} value={value}>{accountStatusLabel[value]}</option>)}</select></label></div>
      {loading && data && <p role="status" aria-live="polite">Đang cập nhật…</p>}
      {error && <><Notice critical>{error}</Notice><Button onClick={() => setReload(value => value + 1)}>Thử lại</Button></>}
      <div aria-busy={loading}>
      {!data ? loading && <Empty loading title="Đang tải danh sách" detail="Đang lấy danh sách tài khoản…" /> : !data.items.length ? <Empty title={search || role || status ? "Không có người dùng phù hợp" : "Chưa có người dùng"} detail="Đổi bộ lọc hoặc thêm người dùng." /> : <>
        <DataTable caption="Tài khoản trong hệ thống" columns={["Họ tên", "Email", "Vai trò", "Trạng thái", "Xác minh email", "Đăng nhập gần nhất", "Thao tác"]} rows={data.items.map(account => [<span className="users-name"><span className="users-avatar" aria-hidden="true">{account.full_name.split(/\s+/).map(part => part[0]).slice(0, 2).join("")}</span><strong>{account.full_name}</strong></span>, <span className="users-email">{account.email}</span>, <Badge tone={account.role === "ADMIN" ? "purple" : account.role === "OPERATOR" ? "blue" : "neutral"}>{roleLabel[account.role]}</Badge>, <Badge tone={account.status === "ACTIVE" ? "green" : account.status === "DISABLED" ? "red" : "purple"}>{accountStatusLabel[account.status]}</Badge>, <Badge tone={account.email_verified_at ? "green" : "neutral"}>{account.email_verified_at ? "Đã xác minh" : "Chưa xác minh"}</Badge>, date(account.last_login_at), <div className="users-actions"><Button aria-label={`Xem chi tiết ${account.full_name}`} onClick={() => setDialog({ kind: "details", user: account })}><Eye size={17} /></Button><Button aria-label={`Sửa người dùng ${account.full_name}`} onClick={() => setDialog({ kind: "edit", user: account })}><Pencil size={17} /></Button><Button disabled={account.id === user?.id} title={account.id === user?.id ? "Không thể khóa tài khoản của chính bạn" : undefined} aria-label={`${account.status === "DISABLED" ? "Mở khóa" : "Khóa"} tài khoản ${account.full_name}`} onClick={() => setDialog({ kind: "status", user: account })}>{account.status === "DISABLED" ? <UserCheck size={17} /> : <UserMinus size={17} />}</Button></div>])} />
        <div className="users-pagination"><span>Hiển thị {(page - 1) * data.page_size + 1}–{Math.min(page * data.page_size, data.total)} / {data.total} người dùng</span><div><Button disabled={page === 1} onClick={() => setPage(page - 1)}>Trước</Button><span aria-live="polite">Trang {page} / {pages}</span><Button disabled={page === pages} onClick={() => setPage(page + 1)}>Sau</Button></div></div>
      </>}
      </div>
    </Card>
    {dialog && <UserDialog state={dialog} ownId={user?.id} onSaved={saved} onClose={() => setDialog(null)} />}
  </div>;
}
