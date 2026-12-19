import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { useRobot } from "./RobotContext";
import { useAuth } from "./AuthContext";
import {
  collectNewNotifications, fetchNotifications, parseNotificationList, readNotification, NotificationAccountMismatch,
  type NotificationItem, type NotificationList,
} from "../services/notifications";

const emptyList: NotificationList = { user_id: "", items: [], total: 0, unread_count: 0 };

function useNotificationStore() {
  const { snapshot } = useRobot();
  const { user } = useAuth();
  const userId = user?.id ?? "";
  const [latest, setLatest] = useState(emptyList);
  const [toasts, setToasts] = useState<NotificationItem[]>([]);
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [streamAlive, setStreamAlive] = useState(false);
  const [accountMismatch, setAccountMismatch] = useState(false);
  const mismatched = useRef(false);
  const streamTimeout = useRef<number>();
  const lastAsOf = useRef(-Infinity);
  const latestRef = useRef(emptyList);
  const signature = useRef("");
  const cursor = useRef<ReturnType<typeof collectNewNotifications>["cursor"] | null>(null);
  const mutation = useRef(false);
  const mounted = useRef(false);
  const timers = useRef(new Map<string, number>());
  const dismiss = useCallback((id: string) => {
    window.clearTimeout(timers.current.get(id));
    timers.current.delete(id);
    setToasts(old => old.filter(item => item.id !== id));
  }, []);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      window.clearTimeout(streamTimeout.current);
      for (const timer of timers.current.values()) window.clearTimeout(timer);
      timers.current.clear();
    };
  }, []);

  const invalidateAccount = useCallback(() => {
    if (!mounted.current || mismatched.current) return;
    mismatched.current = true;
    setAccountMismatch(true);
    latestRef.current = emptyList;
    setLatest(emptyList);
    setToasts([]);
    for (const timer of timers.current.values()) window.clearTimeout(timer);
    timers.current.clear();
    setLoading(true);
    setError("The notification account changed. Refreshing your session.");
    window.dispatchEvent(new Event("pbl6:unauthorized"));
  }, []);

  const accept = useCallback((list: NotificationList, committedMutation = false) => {
    if (!mounted.current || mismatched.current) return;
    if (list.user_id !== userId) {
      invalidateAccount();
      return;
    }
    const asOf = Date.parse(list.as_of ?? "");
    // A query begun before a committed mutation cannot overwrite that mutation.
    if (Number.isFinite(asOf)) {
      if (!committedMutation && asOf <= lastAsOf.current) return;
      lastAsOf.current = Math.max(lastAsOf.current, asOf);
    }
    setLoading(false);
    setError("");
    const serialized = JSON.stringify([list.items, list.total, list.unread_count]);
    if (serialized === signature.current) return;
    const result = collectNewNotifications(cursor.current, list.items);
    cursor.current = result.cursor;
    if (result.newItems.length) {
      setToasts(old => [...result.newItems, ...old]);
      for (const item of result.newItems) {
        if (item.severity !== "ERROR" && item.severity !== "CRITICAL") {
          timers.current.set(item.id, window.setTimeout(() => dismiss(item.id), 5000));
        }
      }
    }
    signature.current = serialized;
    latestRef.current = list;
    setLatest(list);
    setRevision(old => old + 1);
  }, [dismiss, invalidateAccount, userId]);

  const stream = snapshot?.notifications;
  useEffect(() => {
    const list = parseNotificationList(stream);
    if (!list) return;
    if (list.user_id !== userId) {
      invalidateAccount();
      return;
    }
    setStreamAlive(true);
    window.clearTimeout(streamTimeout.current);
    streamTimeout.current = window.setTimeout(() => setStreamAlive(false), 5000);
    if (!mutation.current) accept(list);
  }, [stream, accept, invalidateAccount, userId]);

  // Use the existing telemetry stream. A REST fallback covers unavailable or
  // older websocket deployments and prevents email/network failures from hiding history.
  useEffect(() => {
    if (streamAlive || accountMismatch) return;
    const controller = new AbortController();
    let inFlight = false;
    const refresh = async () => {
      if (inFlight || mutation.current || mismatched.current) return;
      inFlight = true;
      try {
        const list = await fetchNotifications(new URLSearchParams({ limit: "20" }), userId, controller.signal);
        if (!controller.signal.aborted && !mutation.current) accept(list);
      } catch (failure) {
        if (!controller.signal.aborted) {
          if (failure instanceof NotificationAccountMismatch) {
            invalidateAccount();
            return;
          }
          setLoading(false);
          setError(String(failure instanceof Error ? failure.message : failure));
        }
      } finally {
        inFlight = false;
      }
    };
    void refresh();
    const timer = window.setInterval(refresh, 5000);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [streamAlive, accountMismatch, accept, invalidateAccount, userId]);

  const markRead = useCallback(async (id?: string) => {
    if (mutation.current || mismatched.current) return false;
    mutation.current = true;
    setBusy(true);
    try {
      const result = await readNotification(userId, id);
      if (!mounted.current || mismatched.current) return false;
      const list = latestRef.current;
      const updated: NotificationList = {
        ...list, user_id: userId, unread_count: result.unread_count, as_of: result.as_of,
        items: list.items.map(item => (!id || item.id === id) ? { ...item, is_read: true } : item),
      };
      accept(updated, true);
      // Also refresh the paginated history when the selected item was outside
      // the recent snapshot and its count was already zero.
      setRevision(old => old + 1);
      return true;
    } catch (failure) {
      if (failure instanceof NotificationAccountMismatch) invalidateAccount();
      else if (mounted.current) setError(failure instanceof Error ? failure.message : String(failure));
      return false;
    } finally {
      mutation.current = false;
      if (mounted.current) setBusy(false);
    }
  }, [accept, invalidateAccount, userId]);

  return { latest, toasts, dismiss, revision, error, loading, busy, markRead, accountMismatch, invalidateAccount };
}

const NotificationContext = createContext<ReturnType<typeof useNotificationStore> | null>(null);
export function NotificationProvider({ children }: { children: ReactNode }) {
  return <NotificationContext.Provider value={useNotificationStore()}>{children}</NotificationContext.Provider>;
}
export function useNotifications() {
  const context = useContext(NotificationContext);
  if (!context) throw new Error("NotificationProvider missing");
  return context;
}
