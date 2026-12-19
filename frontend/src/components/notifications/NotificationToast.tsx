import { X } from "lucide-react";
import { useLocation, useNavigate } from "react-router-dom";
import { useCallback, useLayoutEffect, useRef } from "react";
import { useNotifications } from "../../contexts/NotificationContext";
import { Button } from "../common/UI";
import { NotificationIcon } from "./NotificationList";
import { notificationTime } from "../../services/notifications";

export function NotificationToast() {
  const { toasts, dismiss, markRead, busy } = useNotifications();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const container = useRef<HTMLElement>(null);
  const controlPage = pathname === "/manual-control" || pathname === "/mapping-navigation";
  const place = useCallback(() => {
    const node = container.current;
    if (!node) return;
    if (!controlPage) {
      node.style.removeProperty("top");
      node.style.removeProperty("left");
      node.style.removeProperty("right");
      node.style.removeProperty("bottom");
      node.style.removeProperty("visibility");
      return;
    }
    const { width, height } = node.getBoundingClientRect();
    if (!height) return;
    const margin = 12;
    const top = (document.querySelector(".topbar")?.getBoundingClientRect().bottom ?? 0) + margin;
    const bottom = window.innerHeight - margin - height;
    const right = window.innerWidth - margin - width;
    const obstacles = Array.from(document.querySelectorAll("main button, main input, main select, main a, main [role=button], main .map-viewer, .sidebar nav a"))
      .map(element => element.getBoundingClientRect())
      .filter(rect => rect.width > 0 && rect.height > 0 && rect.bottom > top && rect.top < window.innerHeight);
    // Prefer the right corner, then nearby free space. Keep the map surface
    // and every control button exposed, including the secondary STOP button.
    const columns = [right, ...obstacles.flatMap(rect => [rect.left - width - margin, rect.right + margin]), margin]
      .filter(x => x >= margin && x <= right).sort((a, b) => b - a);
    const rows = [bottom, ...obstacles.flatMap(rect => [rect.top - height - margin, rect.bottom + margin]), top]
      .filter(y => y >= top && y <= bottom).sort((a, b) => b - a);
    const fits = (x: number, y: number) => obstacles.every(rect =>
      x + width + margin <= rect.left || x - margin >= rect.right ||
      y + height + margin <= rect.top || y - margin >= rect.bottom);
    for (const x of columns) {
      const y = rows.find(row => fits(x, row));
      if (y !== undefined) {
        node.style.left = `${x}px`;
        node.style.top = `${y}px`;
        node.style.right = "auto";
        node.style.bottom = "auto";
        node.style.visibility = "visible";
        return;
      }
    }
    // A tiny viewport may have no free rectangle while controls are on screen.
    // Keep critical toasts queued until scrolling/resizing exposes safe space.
    node.style.visibility = "hidden";
  }, [controlPage]);
  useLayoutEffect(place);
  useLayoutEffect(() => {
    if (!controlPage) return;
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    const observer = new ResizeObserver(place);
    if (container.current) observer.observe(container.current);
    const main = document.querySelector("main");
    if (main) observer.observe(main);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
      observer.disconnect();
    };
  }, [controlPage, place]);
  return <section ref={container} className={`notification-toasts${controlPage ? " control-page-toasts" : ""}`} aria-label="New notifications">
    {toasts.map(item => (
      <article className="notification-toast" key={item.id} role={["ERROR", "CRITICAL"].includes(item.severity) ? "alert" : "status"}>
        <NotificationIcon item={item} />
        <div className="notification-copy">
          <strong>{item.title}</strong>
          <p>{item.message}</p>
          <time dateTime={item.created_at}>{notificationTime(item.created_at)}</time>
          <button className="text-button" disabled={busy} onClick={async () => {
            if (await markRead(item.id)) {
              dismiss(item.id);
              navigate("/ai-monitoring#notification-history");
            }
          }}>View notification</button>
        </div>
        <Button className="icon-button notification-dismiss" aria-label="Close notification" onClick={() => dismiss(item.id)}>
          <X size={16} />
        </Button>
      </article>
    ))}
  </section>;
}
