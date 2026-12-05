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
const back = <Link to="/login">Back to Sign In</Link>;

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
    if (!values.name.trim() || values.name.trim().length > 255) next.name = "Enter your full name.";
    if (!validEmail(values.email) || values.email.trim().length > 254) next.email = "Enter a valid email address.";
    if (!validPassword(values.password) || values.password.length > 128) next.password = "Use 8–128 characters, mixed case, a number and symbol.";
    if (!values.confirm || values.confirm !== values.password) next.confirm = "Passwords must match.";
    setErrors(next); setNotice("");
    if (Object.keys(next).length) { validateFocus(e); return; }
    setBusy(true);
    try {
      const data: PendingVerification = await authRequest("register", { full_name: values.name.trim(), email: values.email.trim(), password: values.password });
      saveVerification(data);
      setValues({ name: "", email: "", password: "", confirm: "" });
      navigate("/verify-email", { state: data });
    } catch (failure) {
      setNotice(failure instanceof AuthError && failure.status === 429 ? "Please wait before trying again." : "Unable to create account. Please try again.");
    } finally { setBusy(false); }
  }
  return <AuthLayout compact title="Create Account" description="Create an account and verify your email." footer={<>Already have an account? <Link to="/login">Sign In</Link></>}>
    <form noValidate onSubmit={submit} aria-busy={busy}>
      <fieldset disabled={busy} className="auth-fields">
        {([['name', 'Full name', 'text', 'name'], ['email', 'Email', 'email', 'email'], ['password', 'Password', 'password', 'new-password'], ['confirm', 'Confirm password', 'password', 'new-password']] as const).map(([key, label, type, autoComplete]) => <AuthField key={key} id={`register-${key}`} label={label} type={type} autoComplete={autoComplete} required maxLength={key === "name" ? 255 : key === "email" ? 254 : 128} value={values[key]} error={errors[key]} onChange={e => { setValues({ ...values, [key]: e.target.value }); setErrors({ ...errors, [key]: "" }); setNotice(""); }} />)}
        <p className="auth-password-hint">8+ characters, upper &amp; lower case, number and symbol.</p>
        <Button type="submit" className="pbl6-login-submit">{busy ? "Creating account…" : "Create Account"}</Button>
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
    if (!validEmail(email) || email.trim().length > 254) { setError("Enter a valid email address."); validateFocus(e); return; }
    setBusy(true); setError(""); setNotice("");
    try {
      await authRequest("forgot-password", { email: email.trim() });
      setCooldown(60);
      setNotice("If your email is registered and verified, you will receive a password reset link. Check your spam folder too.");
    } catch (failure) {
      if (failure instanceof AuthError && failure.status === 429) setCooldown(60);
      setError(failure instanceof AuthError && failure.status === 429 ? "Please wait before requesting another email." : "Unable to send request. Please try again.");
    } finally { setBusy(false); }
  }
  return <AuthLayout compact title="Forgot Password" description="Receive a password reset link by email." footer={back}>
    <form noValidate aria-busy={busy} onSubmit={submit}>
      <AuthField id="recovery-email" label="Email" type="email" autoComplete="email" maxLength={254} required disabled={busy} value={email} error={error} onChange={e => { setEmail(e.target.value); setError(""); setNotice(""); }} />
      <Button type="submit" className="pbl6-login-submit" disabled={busy || cooldown > 0}>{busy ? "Sending…" : cooldown ? `Send Again (${cooldown}s)` : "Send Reset Link"}</Button>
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
    if (!validOtp(code)) { setError("Enter exactly six digits."); validateFocus(e); return; }
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await authRequest("verify-email", { challenge_id: pending.challenge_id, code });
      if (result?.verified !== true) throw new Error("Verification failed");
      try { sessionStorage.removeItem(verificationKey); } catch { /* Optional storage. */ }
      setCode("");
      navigate("/login", { replace: true, flushSync: true });
    } catch (failure) {
      setError(failure instanceof AuthError && failure.status === 400 ? "The code is invalid or has expired." : "Unable to verify email. Please try again.");
    } finally { setBusy(false); }
  }
  async function resend() {
    if (busy || cooldown || !pending) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const data: PendingVerification = await authRequest("resend-verification", { challenge_id: pending.challenge_id });
      saveVerification(data); setPending(data); setCooldown(data.resend_after); setCode(""); setNotice("Check your inbox for a new code, including spam.");
    } catch (failure) {
      if (failure instanceof AuthError && failure.status === 429) setCooldown(60);
      setError(failure instanceof AuthError && failure.status === 429 ? "Please wait before requesting another email." : "Unable to send code. Please try again.");
    } finally { setBusy(false); }
  }
  return <AuthLayout compact title="Verify Your Email" description="Enter the six-digit code. It expires in 5 minutes." footer={back}>
    {!pending ? <AuthFeedback><Link to="/register">Create an account</Link> to receive a verification code.</AuthFeedback> : <>
      <p className="auth-info">Check <strong>{pending.email}</strong>, including spam.</p>
      <form noValidate aria-busy={busy} onSubmit={submit}>
        <AuthField id="verify-code" label="Verification code" type="text" inputMode="numeric" autoComplete="one-time-code" maxLength={6} pattern="[0-9]{6}" required value={code} error={error} disabled={busy} onChange={e => { setCode(e.target.value.replace(/\D/g, "").slice(0, 6)); setError(""); setNotice(""); }} />
        <Button type="submit" className="pbl6-login-submit" disabled={busy}>{busy ? "Please wait…" : "Verify Email"}</Button>
        <Button type="button" className="auth-resend" disabled={cooldown > 0 || busy} onClick={() => void resend()}>{cooldown ? `Resend Code (${cooldown}s)` : "Resend Code"}</Button>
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
    if (!validPassword(password) || password.length > 128) next.password = "Use 8–128 characters, mixed case, a number and symbol.";
    if (!confirm || password !== confirm) next.confirm = "Passwords must match.";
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
      setNotice(failure instanceof AuthError && failure.status === 400 ? "The link is invalid or has expired." : "Unable to reset password. Please try again.");
    } finally { setBusy(false); }
  }
  return <AuthLayout compact title="Reset Password" description="Choose a new password for your PBL6 account." footer={back}>
    {!validLink ? <AuthFeedback error>The link is invalid. <Link to="/forgot-password">Request a new link</Link></AuthFeedback> : <form noValidate aria-busy={busy} onSubmit={submit}>
      <fieldset disabled={busy} className="auth-fields">
        <AuthField id="reset-password" label="New password" type="password" autoComplete="new-password" maxLength={128} required value={password} error={errors.password} onChange={e => { setPassword(e.target.value); setErrors({ ...errors, password: "" }); setNotice(""); }} />
        <AuthField id="reset-confirm" label="Confirm password" type="password" autoComplete="new-password" maxLength={128} required value={confirm} error={errors.confirm} onChange={e => { setConfirm(e.target.value); setErrors({ ...errors, confirm: "" }); setNotice(""); }} />
        <p className="auth-password-hint">8+ characters, upper &amp; lower case, number and symbol.</p>
        <Button type="submit" className="pbl6-login-submit">{busy ? "Saving…" : "Reset Password"}</Button>
      </fieldset>
      {notice && <AuthFeedback error>{notice} <Link to="/forgot-password">Request a new link</Link></AuthFeedback>}
    </form>}
  </AuthLayout>;
}
