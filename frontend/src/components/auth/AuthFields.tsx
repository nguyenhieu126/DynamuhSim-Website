import { useState, type InputHTMLAttributes } from "react";
import { Eye, EyeOff } from "lucide-react";
import { passwordRules } from "../../data/authPreview";

export function AuthField({ label, error, ...props }: InputHTMLAttributes<HTMLInputElement> & { id: string; label: string; error?: string }) {
  const [visible, setVisible] = useState(false);
  const password = props.type === "password";
  return <div className="pbl6-login-field"><label htmlFor={props.id}>{label}</label><div className={password ? "pbl6-login-password" : undefined}>
    <input {...props} type={password && visible ? "text" : props.type} className="pbl6-login-input" aria-invalid={Boolean(error)} aria-describedby={error ? `${props.id}-error` : props['aria-describedby']} />
    {password && <button className="pbl6-login-reveal" type="button" aria-controls={props.id} aria-pressed={visible} aria-label={`${visible ? "Hide" : "Show"} ${label.toLowerCase()}`} onClick={() => setVisible(!visible)}>{visible ? <EyeOff size={20} /> : <Eye size={20} />}</button>}
  </div>{error && <p className="pbl6-login-field-error" id={`${props.id}-error`} role="alert">{error}</p>}</div>;
}
export function PasswordRequirements({ password }: { password: string }) {
  return <ul className="auth-requirements" aria-label="Password requirements">{passwordRules.map(([label, rule]) => <li key={label} className={rule.test(password) ? "met" : ""}>{rule.test(password) ? "✓" : "○"} {label}</li>)}</ul>;
}
export function AuthFeedback({ children, error = false }: { children: React.ReactNode; error?: boolean }) {
  return <p className={`pbl6-login-feedback ${error ? "error" : "info"}`} role={error ? "alert" : "status"}>{children}</p>;
}
