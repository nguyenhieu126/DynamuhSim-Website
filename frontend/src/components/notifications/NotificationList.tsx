import { AlertTriangle, CheckCircle2, Info, XCircle } from "lucide-react";
import { Button } from "../common/UI";
import { notificationTime, type NotificationItem } from "../../services/notifications";
import { useNotifications } from "../../contexts/NotificationContext";

const severityStyle = {
  SUCCESS: { icon: CheckCircle2, tone: "green" },
  INFO: { icon: Info, tone: "blue" },
  WARNING: { icon: AlertTriangle, tone: "amber" },
  ERROR: { icon: XCircle, tone: "red" },
  CRITICAL: { icon: AlertTriangle, tone: "red" },
};

export function NotificationIcon({ item }: { item: NotificationItem }) {
  const { icon: Icon, tone } = severityStyle[item.severity];
  return <span className={`notification-severity ${tone}`}><Icon size={18} aria-hidden="true" /></span>;
}

// Email state matters only while a message is still on its way or did not arrive.
const emailNote: Record<string, string> = {
  PENDING: "Email: đang gửi", PROCESSING: "Email: đang gửi", SENT: "Đã gửi email",
  FAILED: "Không gửi được email", UNKNOWN: "Chưa xác nhận được email",
};

export function NotificationRows({ items, history = false }: { items: NotificationItem[]; history?: boolean }) {
  const { busy, markRead } = useNotifications();
  return <div className="notification-rows">
    {items.map(item => (
      <article className={`notification-row ${item.is_read ? "" : "unread"}`} key={item.id}>
        <NotificationIcon item={item} />
        <div className="notification-copy">
          <strong>{item.title}</strong>
          <p>{item.message}</p>
          <div className="notification-meta">
            <time dateTime={item.created_at}>{notificationTime(item.created_at)}</time>
            {history && emailNote[item.email_status] && <span>{emailNote[item.email_status]}</span>}
            {!item.is_read && <Button className="notification-read" disabled={busy} onClick={() => void markRead(item.id)}>Đánh dấu đã đọc</Button>}
          </div>
        </div>
      </article>
    ))}
  </div>;
}
