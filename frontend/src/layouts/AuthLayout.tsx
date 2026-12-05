import type { ReactNode } from "react";
import { AuthBackground } from "../components/auth/AuthBackground";
import "../styles/login.css";

export function AuthLayout({ title, description, children, footer, compact = false }: { title: string; description: string; children: ReactNode; footer?: ReactNode; compact?: boolean }) {
  return <main className="pbl6-login-page">
    <AuthBackground />
    <div className="auth-artwork"><img src="/assets/auth-robot.png" alt="PBL6 Autonomous Mobile Robot Control & Monitoring System: real-time monitoring, manual control, mapping and navigation, AI monitoring." /></div>
    <section className="pbl6-login-panel" aria-labelledby="login-heading">
      <div className="pbl6-login-mobile-brand"><img src="/assets/pbl6-logo-256.png" width={44} height={44} alt="" /><span>PBL6 <small>Robot Control &amp; Monitoring</small></span></div>
      <div className={`pbl6-login-card${compact ? " auth-card-compact" : ""}`}><header className="pbl6-login-heading"><h1 id="login-heading">{title}</h1><p>{description}</p></header>{children}{footer && <div className="pbl6-login-register">{footer}</div>}</div>
    </section>
  </main>;
}
