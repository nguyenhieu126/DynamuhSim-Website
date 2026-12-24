import { useEffect, useState } from "react";
import { Bell } from "lucide-react";
import { useLocation } from "react-router-dom";
import { useAuth } from "../../contexts/AuthContext";
import { useNotifications } from "../../contexts/NotificationContext";
import { fetchNotifications, notificationLabels, notificationSeverities, NotificationAccountMismatch, type NotificationList } from "../../services/notifications";
import { errorText, severityLabel } from "../../services/vietnamese";
import { Button, Card, Empty } from "../common/UI";
import { NotificationRows } from "./NotificationList";

const pageSize = 15;
export function NotificationHistory() {
  const { latest, revision, busy, error: mutationError, markRead, accountMismatch, invalidateAccount } = useNotifications();
  const userId = useAuth().user?.id ?? "";
  const [type, setType] = useState("");
  const [severity, setSeverity] = useState("");
  const [read, setRead] = useState("");
  const [offset, setOffset] = useState(0);
  const [list, setList] = useState<NotificationList | null>(null);
  const [error, setError] = useState("");
  const { hash } = useLocation();

  useEffect(() => {
    if (hash === "#notification-history") document.getElementById("notification-history")?.scrollIntoView({ block: "start" });
  }, [hash]);

  useEffect(() => {
    if (accountMismatch) {
      setList(null);
      return;
    }
    const controller = new AbortController();
    const query = new URLSearchParams({ limit: String(pageSize), offset: String(offset) });
    if (type) query.set("type", type);
    if (severity) query.set("severity", severity);
    if (read) query.set("is_read", read);
    void fetchNotifications(query, userId, controller.signal).then(result => {
      if (!controller.signal.aborted) {
        if (offset > 0 && offset >= result.total) {
          setOffset(Math.max(0, Math.floor((result.total - 1) / pageSize) * pageSize));
          return;
        }
        setList(result);
        setError("");
      }
    }).catch(failure => {
      if (!controller.signal.aborted) {
        if (failure instanceof NotificationAccountMismatch) invalidateAccount();
        else setError(errorText(failure, "Chưa tải được thông báo. Hãy thử lại."));
      }
    });
    return () => controller.abort();
  }, [type, severity, read, offset, revision, accountMismatch, userId, invalidateAccount]);

  return <Card id="notification-history" title="Lịch sử thông báo" icon={Bell}
    action={<Button disabled={busy || !latest.unread_count} onClick={() => void markRead()}>Đánh dấu đã đọc tất cả</Button>}>
    <div className="notification-filters">
      <label>Loại
        <select value={type} onChange={e => { setType(e.target.value); setOffset(0); }}>
          <option value="">Tất cả các loại</option>
          {Object.entries(notificationLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      <label>Mức độ
        <select value={severity} onChange={e => { setSeverity(e.target.value); setOffset(0); }}>
          <option value="">Tất cả mức độ</option>
          {notificationSeverities.map(value => <option key={value} value={value}>{severityLabel[value]}</option>)}
        </select>
      </label>
      <label>Trạng thái đọc
        <select value={read} onChange={e => { setRead(e.target.value); setOffset(0); }}>
          <option value="">Tất cả</option>
          <option value="true">Đã đọc</option>
          <option value="false">Chưa đọc</option>
        </select>
      </label>
    </div>
    {(error || mutationError) && <p className="muted" role="alert">{error || mutationError}</p>}
    {!accountMismatch && list?.items.length ? <NotificationRows items={list.items} history /> :
      <Empty loading={!list && !error} title={error ? "Chưa tải được thông báo" : list ? "Không có thông báo" : "Đang tải thông báo"} detail={list ? "Không có thông báo nào khớp bộ lọc." : ""} />}
    {!accountMismatch && list && <div className="notification-pagination">
      <Button disabled={!offset} onClick={() => setOffset(value => Math.max(0, value - pageSize))}>Trước</Button>
      <span>{list.total ? offset + 1 : 0}–{Math.min(offset + pageSize, list.total)} / {list.total}</span>
      <Button disabled={offset + pageSize >= list.total} onClick={() => setOffset(value => value + pageSize)}>Sau</Button>
    </div>}
  </Card>;
}
