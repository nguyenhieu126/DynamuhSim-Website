import { useEffect, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { authRequest, AuthError, useAuth } from "../contexts/AuthContext";
import { AuthLayout } from "../layouts/AuthLayout";
import { AuthField, AuthFeedback } from "../components/auth/AuthFields";
import { Button } from "../components/common/UI";
import { validEmail, validOtp, validPassword } from "../data/authPreview";

function validateFocus(event: FormEvent<HTMLFormElement>) {
  const form = event.currentTarget;
  requestAnimationFrame(() => form.querySelector<HTMLInputElement>('[aria-invalid="true"]')?.focus());
}
const back = <Link to="/login">Quay lại đăng nhập</Link>;

type PendingVerification = { challenge_id: string; email: string; resend_after: number; delivery_status?: "queued" };
const verificationKey = "pbl6-pending-verification";
function saveVerification(data: PendingVerification) {
  try { sessionStorage.setItem(verificationKey, JSON.stringify(data)); } catch { /* Router state also supports private browsing. */ }
}
function readVerification(): PendingVerification | null {
  try {
    const data = JSON.parse(sessionStorage.getItem(verificationKey) || "null");
    return data && typeof data.challenge_id === "string" && typeof data.email === "string" ? data : null;
  } catch { return null; }
}

export function Register() {
  const navigate = useNavigate();
  const [values, setValues] = useState({ name: "", email: "", password: "", confirm: "" });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy) return;
    const next: Record<string, string> = {};
    if (!values.name.trim() || values.name.trim().length > 255) next.name = "Hãy nhập họ tên.";
    if (!validEmail(values.email) || values.email.trim().length > 254) next.email = "Email không hợp lệ.";
    if (!validPassword(values.password) || values.password.length > 128) next.password = "Dùng 8–128 ký tự, có chữ hoa, chữ thường, số và ký hiệu.";
    if (!values.confirm || values.confirm !== values.password) next.confirm = "Hai mật khẩu phải giống nhau.";
    setErrors(next); setNotice("");
    if (Object.keys(next).length) { validateFocus(e); return; }
    setBusy(true);
    try {
      const data: PendingVerification = await authRequest("register", { full_name: values.name.trim(), email: values.email.trim(), password: values.password });
      saveVerification(data);
      setValues({ name: "", email: "", password: "", confirm: "" });
      navigate("/verify-email", { state: data });
    } catch (failure) {
      setNotice(failure instanceof AuthError && failure.status === 429 ? "Hãy chờ một chút rồi thử lại." : "Không tạo được tài khoản. Hãy thử lại.");
    } finally { setBusy(false); }
  }
  return <AuthLayout compact title="Tạo tài khoản" description="Tạo tài khoản rồi xác minh email." footer={<>Đã có tài khoản? <Link to="/login">Đăng nhập</Link></>}>
    <form noValidate onSubmit={submit} aria-busy={busy}>
      <fieldset disabled={busy} className="auth-fields">
        {([['name', 'Họ tên', 'text', 'name'], ['email', 'Email', 'email', 'email'], ['password', 'Mật khẩu', 'password', 'new-password'], ['confirm', 'Nhập lại mật khẩu', 'password', 'new-password']] as const).map(([key, label, type, autoComplete]) => <AuthField key={key} id={`register-${key}`} label={label} type={type} autoComplete={autoComplete} required maxLength={key === "name" ? 255 : key === "email" ? 254 : 128} value={values[key]} error={errors[key]} onChange={e => { setValues({ ...values, [key]: e.target.value }); setErrors({ ...errors, [key]: "" }); setNotice(""); }} />)}
        <p className="auth-password-hint">Ít nhất 8 ký tự, có chữ hoa, chữ thường, số và ký hiệu.</p>
        <Button type="submit" className="pbl6-login-submit">{busy ? "Đang tạo tài khoản…" : "Tạo tài khoản"}</Button>
      </fieldset>
      {notice && <AuthFeedback error>{notice}</AuthFeedback>}
    </form>
  </AuthLayout>;
}

export function ForgotPassword() {
  const [email, setEmail] = useState(""); const [error, setError] = useState(""); const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false); const [cooldown, setCooldown] = useState(0);
  useEffect(() => { if (!cooldown) return; const timer = window.setTimeout(() => setCooldown(n => Math.max(0, n - 1)), 1000); return () => clearTimeout(timer); }, [cooldown]);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy || cooldown) return;
    if (!validEmail(email) || email.trim().length > 254) { setError("Email không hợp lệ."); validateFocus(e); return; }
    setBusy(true); setError(""); setNotice("");
    try {
      await authRequest("forgot-password", { email: email.trim() });
      setCooldown(60);
      setNotice("Nếu email đã đăng ký và xác minh, bạn sẽ nhận được liên kết đặt lại mật khẩu. Hãy xem cả thư rác.");
    } catch (failure) {
      if (failure instanceof AuthError && failure.status === 429) setCooldown(60);
      setError(failure instanceof AuthError && failure.status === 429 ? "Hãy chờ một chút trước khi yêu cầu email mới." : "Không gửi được yêu cầu. Hãy thử lại.");
    } finally { setBusy(false); }
  }
  return <AuthLayout compact title="Quên mật khẩu" description="Nhận liên kết đặt lại mật khẩu qua email." footer={back}>
    <form noValidate aria-busy={busy} onSubmit={submit}>
      <AuthField id="recovery-email" label="Email" type="email" autoComplete="email" maxLength={254} required disabled={busy} value={email} error={error} onChange={e => { setEmail(e.target.value); setError(""); setNotice(""); }} />
      <Button type="submit" className="pbl6-login-submit" disabled={busy || cooldown > 0}>{busy ? "Đang gửi…" : cooldown ? `Gửi lại (${cooldown}s)` : "Gửi liên kết"}</Button>
      {notice && <AuthFeedback>{notice}</AuthFeedback>}
    </form>
  </AuthLayout>;
}

function verificationLink(hash: string): PendingVerification | null {
  const params = new URLSearchParams(hash.slice(1));
  const challenge_id = params.get("challenge_id") || "";
  const email = params.get("email") || "";
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(challenge_id) && email.length <= 254 && validEmail(email)
    ? { challenge_id, email, resend_after: 60 } : null;
}

export function VerifyEmail() {
  const navigate = useNavigate();
  const location = useLocation();
  const [pending, setPending] = useState<PendingVerification | null>(() => verificationLink(location.hash) || (location.state?.challenge_id ? location.state as PendingVerification : null) || readVerification());
  useEffect(() => {
    const invitation = verificationLink(location.hash);
    if (invitation) { saveVerification(invitation); navigate("/verify-email", { replace: true, state: invitation }); }
  }, [location.hash, navigate]);
  const [code, setCode] = useState(""); const [error, setError] = useState(""); const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [cooldown, setCooldown] = useState(pending?.resend_after || 0);
  useEffect(() => { if (!cooldown) return; const timer = window.setTimeout(() => setCooldown(n => Math.max(0, n - 1)), 1000); return () => clearTimeout(timer); }, [cooldown]);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy || !pending) return;
    if (!validOtp(code)) { setError("Hãy nhập đủ 6 chữ số."); validateFocus(e); return; }
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await authRequest("verify-email", { challenge_id: pending.challenge_id, code });
      if (result?.verified !== true) throw new Error("Verification failed");
      try { sessionStorage.removeItem(verificationKey); } catch { /* Optional storage. */ }
      setCode("");
      navigate("/login", { replace: true, flushSync: true });
    } catch (failure) {
      setError(failure instanceof AuthError && failure.status === 400 ? "Mã không đúng hoặc đã hết hạn." : "Không xác minh được email. Hãy thử lại.");
    } finally { setBusy(false); }
  }
  async function resend() {
    if (busy || cooldown || !pending) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const data: PendingVerification = await authRequest("resend-verification", { challenge_id: pending.challenge_id });
      saveVerification(data); setPending(data); setCooldown(data.resend_after); setCode(""); setNotice("Đã gửi mã mới. Hãy xem hộp thư, cả thư rác.");
    } catch (failure) {
      if (failure instanceof AuthError && failure.status === 429) setCooldown(60);
      setError(failure instanceof AuthError && failure.status === 429 ? "Hãy chờ một chút trước khi yêu cầu email mới." : "Không gửi được mã. Hãy thử lại.");
    } finally { setBusy(false); }
  }
  return <AuthLayout compact title="Xác minh email" description="Nhập mã 6 chữ số. Mã hết hạn sau 5 phút." footer={back}>
    {!pending ? <AuthFeedback><Link to="/register">Tạo tài khoản</Link> để nhận mã xác minh.</AuthFeedback> : <>
      <p className="auth-info">Hãy xem hộp thư <strong>{pending.email}</strong>, cả thư rác.</p>
      <form noValidate aria-busy={busy} onSubmit={submit}>
        <AuthField id="verify-code" label="Mã xác minh" type="text" inputMode="numeric" autoComplete="one-time-code" maxLength={6} pattern="[0-9]{6}" required value={code} error={error} disabled={busy} onChange={e => { setCode(e.target.value.replace(/\D/g, "").slice(0, 6)); setError(""); setNotice(""); }} />
        <Button type="submit" className="pbl6-login-submit" disabled={busy}>{busy ? "Đang kiểm tra…" : "Xác minh email"}</Button>
        <Button type="button" className="auth-resend" disabled={cooldown > 0 || busy} onClick={() => void resend()}>{cooldown ? `Gửi lại mã (${cooldown}s)` : "Gửi lại mã"}</Button>
        {notice && <AuthFeedback>{notice}</AuthFeedback>}
      </form>
    </>}
  </AuthLayout>;
}

export function ResetPassword() {
  const location = useLocation(); const navigate = useNavigate(); const { refresh } = useAuth();
  const params = new URLSearchParams(location.hash.slice(1));
  const challengeId = params.get("challenge_id") || ""; const token = params.get("token") || "";
  const validLink = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(challengeId) && /^[A-Za-z0-9_-]{43}$/.test(token);
  const [password, setPassword] = useState(""); const [confirm, setConfirm] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({}); const [notice, setNotice] = useState(""); const [busy, setBusy] = useState(false);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy || !validLink) return;
    const next: Record<string, string> = {};
    if (!validPassword(password) || password.length > 128) next.password = "Dùng 8–128 ký tự, có chữ hoa, chữ thường, số và ký hiệu.";
    if (!confirm || password !== confirm) next.confirm = "Hai mật khẩu phải giống nhau.";
    setErrors(next); setNotice("");
    if (Object.keys(next).length) { validateFocus(e); return; }
    setBusy(true);
    try {
      const result = await authRequest("reset-password", { challenge_id: challengeId, token, password });
      if (result?.reset !== true) throw new Error("Reset failed");
      setPassword(""); setConfirm("");
      await refresh();
      navigate("/login", { replace: true, state: { passwordReset: true } });
    } catch (failure) {
      setNotice(failure instanceof AuthError && failure.status === 400 ? "Liên kết không đúng hoặc đã hết hạn." : "Không đổi được mật khẩu. Hãy thử lại.");
    } finally { setBusy(false); }
  }
  return <AuthLayout compact title="Đặt lại mật khẩu" description="Chọn mật khẩu mới cho tài khoản PBL6." footer={back}>
    {!validLink ? <AuthFeedback error>Liên kết không hợp lệ. <Link to="/forgot-password">Yêu cầu liên kết mới</Link></AuthFeedback> : <form noValidate aria-busy={busy} onSubmit={submit}>
      <fieldset disabled={busy} className="auth-fields">
        <AuthField id="reset-password" label="Mật khẩu mới" type="password" autoComplete="new-password" maxLength={128} required value={password} error={errors.password} onChange={e => { setPassword(e.target.value); setErrors({ ...errors, password: "" }); setNotice(""); }} />
        <AuthField id="reset-confirm" label="Nhập lại mật khẩu" type="password" autoComplete="new-password" maxLength={128} required value={confirm} error={errors.confirm} onChange={e => { setConfirm(e.target.value); setErrors({ ...errors, confirm: "" }); setNotice(""); }} />
        <p className="auth-password-hint">Ít nhất 8 ký tự, có chữ hoa, chữ thường, số và ký hiệu.</p>
        <Button type="submit" className="pbl6-login-submit">{busy ? "Đang lưu…" : "Đặt lại mật khẩu"}</Button>
      </fieldset>
      {notice && <AuthFeedback error>{notice} <Link to="/forgot-password">Yêu cầu liên kết mới</Link></AuthFeedback>}
    </form>}
  </AuthLayout>;
}
