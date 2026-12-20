import { AlertTriangle, CheckCircle2, Info, XCircle } from "lucide-react";
import { Badge, Button } from "../common/UI";
import { notificationTime, type NotificationItem } from "../../services/notifications";
import { useNotifications } from "../../contexts/NotificationContext";
import { roomNotificationsByGoal } from "../../services/roomCaptures";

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

export function NotificationRows({ items, history = false }: { items: NotificationItem[]; history?: boolean }) {
  const { busy, markRead } = useNotifications();
  // Show the room recognised at a goal next to that goal's GOAL_REACHED notification.
  const rooms = roomNotificationsByGoal(items);
  return <div className="notification-rows">
    {items.map(item => (
      <article className={`notification-row ${item.is_read ? "" : "unread"}`} key={item.id}>
        <NotificationIcon item={item} />
        <div className="notification-copy">
          <div className="notification-row-title">
            <strong>{item.title}</strong>
            <Badge tone={severityStyle[item.severity].tone}>{item.severity}</Badge>
          </div>
          <p>{item.message}</p>
          {item.type === "GOAL_REACHED" && typeof item.metadata?.goal_id === "string" && rooms.has(item.metadata.goal_id) && (() => {
            const room = rooms.get(item.metadata.goal_id as string)!;
            return <Badge tone={room.type === "ROOM_RECOGNIZED" ? "green" : "amber"}>
              {room.type === "ROOM_RECOGNIZED" ? `Phòng ${String(room.metadata.room_id ?? "")}` : "Phòng chưa xác nhận"}
            </Badge>;
          })()}
          <time dateTime={item.created_at}>{notificationTime(item.created_at)}</time>
          {history && <div className="notification-status">
            <Badge>{item.type}</Badge>
            <Badge>{item.is_read ? "Read" : "Unread"}</Badge>
            <Badge tone={item.email_status === "FAILED" || item.email_status === "UNKNOWN" ? "red" : "neutral"}>
              Email: {item.email_status}
            </Badge>
          </div>}
          {!item.is_read && <Button className="notification-read" disabled={busy} onClick={() => void markRead(item.id)}>
            Mark as read
          </Button>}
        </div>
      </article>
    ))}
  </div>;
}
