import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { useAuth } from "../../contexts/AuthContext";
import { NotificationProvider } from "../../contexts/NotificationContext";
import { RobotProvider } from "../../contexts/RobotContext";
import { AppLayout } from "../../layouts/AppLayout";
import { Button, Empty } from "../common/UI";

export function ProtectedApp() {
  const { user, checking, error, refresh } = useAuth();
  const { pathname } = useLocation();
  if (checking) return <Empty loading title="Đang mở trang điều khiển" detail="Đang kiểm tra phiên đăng nhập…" />;
  if (error && !user) return <div className="auth-access-state"><Empty loading title="Máy chủ chưa trả lời" detail="Trang tự thử lại sau vài giây." /><Button onClick={() => void refresh()}>Thử lại ngay</Button></div>;
  if (!user) return <Navigate to="/login" replace state={{ from: pathname }} />;
  return <RobotProvider key={user.id}><NotificationProvider><AppLayout /></NotificationProvider></RobotProvider>;
}
export function RequireAdmin({ children }: { children: ReactNode }) {
  const { can } = useAuth();
  return can("manage_users") ? <>{children}</> : <Empty title="Không có quyền truy cập" detail="Trang này chỉ dành cho quản trị viên." />;
}
