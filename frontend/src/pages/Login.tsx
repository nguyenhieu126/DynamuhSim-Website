import { useRef, useState, type FormEvent } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { Eye, EyeOff, LoaderCircle, LockKeyhole, LogIn, Mail } from "lucide-react";
import { Button } from "../components/common/UI";
import { AuthLayout } from "../layouts/AuthLayout";

import { AuthError, useAuth } from "../contexts/AuthContext";

type FieldErrors = { email?: string; password?: string };

export default function Login() {
  const { user, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [visible, setVisible] = useState(false);
  const [remember, setRemember] = useState(false);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "error" | "info"; text: string } | null>(location.state?.passwordReset ? { kind: "info", text: "Password reset successful. Please sign in." } : null);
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
    if (!email.trim()) next.email = "Enter your email address.";
    else if (emailInput.current?.validity.typeMismatch) next.email = "Enter a valid email address.";
    if (!password) next.password = "Enter your password.";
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
      navigate("/", { replace: true });
    } catch (failure) {
      setFeedback({ kind: "error", text: failure instanceof AuthError && failure.status === 401 ? "Incorrect email or password, or email not verified." : failure instanceof AuthError && failure.status === 429 ? "Please try again in 15 minutes." : "Unable to sign in. Please try again." });
    } finally {
      setSubmitting(false);
      pending.current = false;
    }
  }

  if (user) return <Navigate to="/" replace />;

  return (
    <AuthLayout title="Welcome Back" description="Sign in to your PBL6 account to continue" footer={<>Don't have an account? <Link to="/register">Create Account</Link></>}>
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
                placeholder="you@example.com"
                value={email}
                disabled={submitting}
                onChange={(event) => edit("email", event.target.value)}
                aria-invalid={Boolean(errors.email)}
                aria-describedby={errors.email ? "login-email-error" : undefined}
              />
              {errors.email && <p className="pbl6-login-field-error" id="login-email-error" role="alert">{errors.email}</p>}
            </div>
            <div className="pbl6-login-field">
              <label htmlFor="login-password"><LockKeyhole size={16} aria-hidden="true" /> Password</label>
              <div className="pbl6-login-password">
                <input
                  ref={passwordInput}
                  className="pbl6-login-input"
                  id="login-password"
                  name="password"
                  type={visible ? "text" : "password"}
                  autoComplete="current-password"
                  required
                  placeholder="Enter your password"
                  value={password}
                  disabled={submitting}
                  onChange={(event) => edit("password", event.target.value)}
                  aria-invalid={Boolean(errors.password)}
                  aria-describedby={errors.password ? "login-password-error" : undefined}
                />
                <button className="pbl6-login-reveal" type="button" disabled={submitting} onClick={() => setVisible(!visible)} aria-label={visible ? "Hide password" : "Show password"} aria-pressed={visible} aria-controls="login-password">
                  {visible ? <EyeOff size={20} aria-hidden="true" /> : <Eye size={20} aria-hidden="true" />}
                </button>
              </div>
              {errors.password && <p className="pbl6-login-field-error" id="login-password-error" role="alert">{errors.password}</p>}
            </div>
            <div className="pbl6-login-options">
              <label className="pbl6-login-remember" htmlFor="login-remember">
                <input id="login-remember" type="checkbox" checked={remember} disabled={submitting} onChange={(event) => setRemember(event.target.checked)} />
                Remember Me
              </label>
              <Link to="/forgot-password">Forgot Password?</Link>
            </div>
            <Button className="pbl6-login-submit" type="submit" disabled={submitting}>
              {submitting ? <LoaderCircle size={18} className="spin" aria-hidden="true" /> : <LogIn size={18} aria-hidden="true" />}
              {submitting ? "Signing in…" : "Sign In"}
            </Button>
            {feedback && <p id="login-feedback" className={`pbl6-login-feedback ${feedback.kind}`} role={feedback.kind === "error" ? "alert" : "status"}>{feedback.text}</p>}
          </form>
    </AuthLayout>
  );
}
