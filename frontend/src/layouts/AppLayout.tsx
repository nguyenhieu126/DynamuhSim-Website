import {
  Activity,
  Bell,
  Camera,
  Gamepad2,
  LayoutDashboard,
  Map,
  Menu,
  Moon,
  Settings,
  Sun,
  X,
  Users,
} from "lucide-react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { useEffect, useRef, useState } from "react";
import { useRobot } from "../contexts/RobotContext";
import { useTheme } from "../contexts/ThemeContext";
import { Button } from "../components/common/UI";
import { ProfileMenu } from "../components/common/ProfileMenu";
import { Toaster } from "../components/common/Toaster";
import { ControlChip, RobotChip } from "../components/robot/ControlStatus";
import { useAuth } from "../contexts/AuthContext";
import { useNotifications } from "../contexts/NotificationContext";
import { NotificationRows } from "../components/notifications/NotificationList";
const routes = [
  ["/", "Tổng quan", LayoutDashboard],
  ["/manual-control", "Điều khiển tay", Gamepad2],
  ["/mapping-navigation", "Bản đồ & Điều hướng", Map],
  ["/ai-monitoring", "Giám sát AI", Camera],
  ["/sensors-telemetry", "Cảm biến", Activity],
  ["/manage-users", "Quản lý người dùng", Users],
  ["/settings", "Cài đặt", Settings],
] as const;

function NotificationBell({ open, setOpen }: { open: boolean; setOpen: (open: boolean) => void }) {
  const { latest, loading, busy, error, markRead } = useNotifications();
  const container = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (!container.current?.contains(event.target as Node)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open, setOpen]);
  return (
    <div className="notification-wrap" ref={container}>
      <Button className="icon-button" aria-label="Thông báo" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Bell size={18} />
        {latest.unread_count > 0 && <span className="notification-count">{latest.unread_count}</span>}
      </Button>
      {open && (
        <div className="notification-popover">
          <div className="notification-toolbar">
            <strong>Thông báo</strong>
            <button type="button" className="text-button" disabled={busy || !latest.unread_count} onClick={() => void markRead()}>
              Đánh dấu đã đọc tất cả
            </button>
          </div>
          {latest.items.length > 0 ? <NotificationRows items={latest.items.slice(0, 8)} /> :
            <p className="muted">{loading ? "Đang tải…" : error || "Chưa có gì. Kết quả di chuyển sẽ hiện ở đây."}</p>}
          <NavLink to="/ai-monitoring#notification-history" onClick={() => setOpen(false)}>Xem tất cả thông báo</NavLink>
        </div>
      )}
    </div>
  );
}

export function AppLayout() {
  const { snapshot, requestStop, stopPending } = useRobot();
  const { can } = useAuth();
  const { theme, setTheme } = useTheme();
  const [menu, setMenu] = useState(false);
  const [notifications, setNotifications] = useState(false);
  const { pathname } = useLocation();
  const navigation = routes.filter(([path]) => path !== "/manage-users" || can("manage_users"));
  const title = routes.find((r) => r[0] === pathname)?.[1] || "PBL6";
  const devices = [
    ["Jetson Orin Nano", snapshot?.bridge?.connected],
    ["ESP32-S3", snapshot?.status.hardwareConnected],
    ["ROS 2 Jazzy", snapshot?.status.rosConnected],
  ] as const;
  return (
    <div className="app-shell">
      {menu && (
        <button className="sidebar-scrim" aria-label="Đóng menu" onClick={() => setMenu(false)} />
      )}
      <aside className={`sidebar ${menu ? "open" : ""}`}>
        <div className="brand">
          <img className="brand-icon object-contain" src="/assets/pbl6-logo-256.png" width={36} height={36} alt="" />
          <div>
            <strong>PBL6</strong>
            <span>Bảng điều khiển robot</span>
          </div>
          <button className="mobile-close" onClick={() => setMenu(false)} aria-label="Đóng menu">
            <X />
          </button>
        </div>
        <nav aria-label="Menu chính">
          {navigation.map(([path, label, Icon]) => (
            <NavLink key={path} to={path} end={path === "/"} onClick={() => setMenu(false)} title={label}>
              <Icon size={18} />
              <span>{label}</span>
            </NavLink>
          ))}
        </nav>
        <dl className="device-list" aria-label="Kết nối thiết bị">
          {devices.map(([name, on]) => (
            <div key={name}>
              <dt><i className={on ? "on" : ""} aria-hidden="true" />{name}</dt>
              <dd>{on ? "Kết nối" : "Mất"}</dd>
            </div>
          ))}
        </dl>
      </aside>
      <div className="workspace">
        <header className="topbar">
          <div className="header-title">
            <Button className="mobile-menu icon-button" onClick={() => setMenu(!menu)} aria-label="Mở menu">
              <Menu size={20} />
            </Button>
            <strong>{title}</strong>
            <RobotChip />
          </div>
          <div className="header-controls">
            <ControlChip />
            <Button variant="danger" onClick={() => void requestStop()} disabled={stopPending}>
              {stopPending ? "STOP…" : "STOP"}
            </Button>
            <Button
              className="icon-button theme-toggle"
              aria-label={`Chuyển sang giao diện ${theme === "dark" ? "sáng" : "tối"}`}
              onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
            >
              {theme === "dark" ? <Sun size={18} /> : <Moon size={18} />}
            </Button>
            <NotificationBell open={notifications} setOpen={setNotifications} />
            <ProfileMenu onOpen={() => setNotifications(false)} />
          </div>
        </header>
        <main>
          <Outlet />
        </main>
      </div>
      <Toaster />
    </div>
  );
}
