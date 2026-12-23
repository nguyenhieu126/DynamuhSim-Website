import type { ReactNode } from "react";
import { Link, Navigate } from "react-router-dom";
import { useAuth } from "../../contexts/AuthContext";
import { NotificationProvider } from "../../contexts/NotificationContext";
import { RobotProvider } from "../../contexts/RobotContext";
import { AppLayout } from "../../layouts/AppLayout";
import { Button, Empty } from "../common/UI";

export function ProtectedApp() {
  const { user, checking, error, refresh } = useAuth();
  if (checking) return <Empty loading title="Checking your session" detail="Please wait…" />;
  if (error && !user) return <div className="auth-access-state"><Empty title="Session could not be verified" detail={error} /><Button onClick={() => void refresh()}>Retry</Button> <Link to="/login">Sign In</Link></div>;
  if (!user) return <Navigate to="/login" replace />;
  return <RobotProvider key={user.id}><NotificationProvider><AppLayout /></NotificationProvider></RobotProvider>;
}
export function RequireAdmin({ children }: { children: ReactNode }) {
  const { can } = useAuth();
  return can("manage_users") ? <>{children}</> : <Empty title="Access denied" detail="This page requires an Administrator account." />;
}
