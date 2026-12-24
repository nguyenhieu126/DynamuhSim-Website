import { useRef, useState, type FormEvent } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { Eye, EyeOff, LoaderCircle, LockKeyhole, LogIn, Mail } from "lucide-react";
import { Button } from "../components/common/UI";
import { AuthLayout } from "../layouts/AuthLayout";

import { AuthError, useAuth } from "../contexts/AuthContext";

type FieldErrors = { email?: string; password?: string };

export default function Login() {
  const { user, login, expired } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [visible, setVisible] = useState(false);
  const [remember, setRemember] = useState(false);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "error" | "info"; text: string } | null>(location.state?.passwordReset ? { kind: "info", text: "Đã đổi mật khẩu. Hãy đăng nhập lại." }
    : expired ? { kind: "info", text: "Phiên đăng nhập đã hết hạn. Đăng nhập để tiếp tục trang đang xem." } : null);
  // Internal paths only.
  const from = typeof location.state?.from === "string" && /^\/(?!\/)/.test(location.state.from) ? location.state.from as string : "/";
  const emailInput = useRef<HTMLInputElement>(null);
  const passwordInput = useRef<HTMLInputElement>(null);
  const pending = useRef(false);

  function edit(field: keyof FieldErrors, value: string) {
    if (field === "email") setEmail(value);
    else setPassword(value);
    setErrors((current) => ({ ...current, [field]: undefined }));
    setFeedback(null);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current) return;
    const next: FieldErrors = {};
    if (!email.trim()) next.email = "Hãy nhập email.";
    else if (emailInput.current?.validity.typeMismatch) next.email = "Email không hợp lệ.";
    if (!password) next.password = "Hãy nhập mật khẩu.";
    setErrors(next);
    setFeedback(null);
    if (next.email || next.password) {
      (next.email ? emailInput : passwordInput).current?.focus();
      return;
    }
    pending.current = true;
    setSubmitting(true);
    try {
      await login(email.trim(), password, remember);
      setPassword("");
      navigate(from, { replace: true });
    } catch (failure) {
      setFeedback({ kind: "error", text: failure instanceof AuthError && failure.status === 401 ? "Sai email hoặc mật khẩu, hoặc email chưa xác minh." : failure instanceof AuthError && failure.status === 429 ? "Hãy thử lại sau 15 phút." : "Không đăng nhập được. Hãy thử lại." });
    } finally {
      setSubmitting(false);
      pending.current = false;
    }
  }

  if (user) return <Navigate to={from} replace />;

  return (
    <AuthLayout title="Chào mừng trở lại" description="Đăng nhập tài khoản PBL6 để tiếp tục" footer={<>Chưa có tài khoản? <Link to="/register">Tạo tài khoản</Link></>}>
          <form noValidate onSubmit={submit} aria-busy={submitting} >
            <div className="pbl6-login-field">
              <label htmlFor="login-email"><Mail size={16} aria-hidden="true" /> Email</label>
              <input
                ref={emailInput}
                className="pbl6-login-input"
                id="login-email"
                name="email"
                type="email"
                inputMode="email"
                autoComplete="username"
                autoCapitalize="none"
                spellCheck={false}
                required
                placeholder="ban@example.com"
                value={email}
                disabled={submitting}
                onChange={(event) => edit("email", event.target.value)}
                aria-invalid={Boolean(errors.email)}
                aria-describedby={errors.email ? "login-email-error" : undefined}
              />
              {errors.email && <p className="pbl6-login-field-error" id="login-email-error" role="alert">{errors.email}</p>}
            </div>
            <div className="pbl6-login-field">
              <label htmlFor="login-password"><LockKeyhole size={16} aria-hidden="true" /> Mật khẩu</label>
              <div className="pbl6-login-password">
                <input
                  ref={passwordInput}
                  className="pbl6-login-input"
                  id="login-password"
                  name="password"
                  type={visible ? "text" : "password"}
                  autoComplete="current-password"
                  required
                  placeholder="Nhập mật khẩu"
                  value={password}
                  disabled={submitting}
                  onChange={(event) => edit("password", event.target.value)}
                  aria-invalid={Boolean(errors.password)}
                  aria-describedby={errors.password ? "login-password-error" : undefined}
                />
                <button className="pbl6-login-reveal" type="button" disabled={submitting} onClick={() => setVisible(!visible)} aria-label={visible ? "Ẩn mật khẩu" : "Hiện mật khẩu"} aria-pressed={visible} aria-controls="login-password">
                  {visible ? <EyeOff size={20} aria-hidden="true" /> : <Eye size={20} aria-hidden="true" />}
                </button>
              </div>
              {errors.password && <p className="pbl6-login-field-error" id="login-password-error" role="alert">{errors.password}</p>}
            </div>
            <div className="pbl6-login-options">
              <label className="pbl6-login-remember" htmlFor="login-remember">
                <input id="login-remember" type="checkbox" checked={remember} disabled={submitting} onChange={(event) => setRemember(event.target.checked)} />
                Ghi nhớ đăng nhập
              </label>
              <Link to="/forgot-password">Quên mật khẩu?</Link>
            </div>
            <Button className="pbl6-login-submit" type="submit" disabled={submitting}>
              {submitting ? <LoaderCircle size={18} className="spin" aria-hidden="true" /> : <LogIn size={18} aria-hidden="true" />}
              {submitting ? "Đang đăng nhập…" : "Đăng nhập"}
            </Button>
            {feedback && <p id="login-feedback" className={`pbl6-login-feedback ${feedback.kind}`} role={feedback.kind === "error" ? "alert" : "status"}>{feedback.text}</p>}
          </form>
    </AuthLayout>
  );
}
