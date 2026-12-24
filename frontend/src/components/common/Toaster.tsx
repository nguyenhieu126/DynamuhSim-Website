import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { dismissToast, TOAST_DURATION_MS, useToasts, type ToastItem } from "../../services/toasts";

function ToastCard({ toast }: { toast: ToastItem }) {
  const [held, setHeld] = useState(false);
  useEffect(() => {
    if (toast.sticky || held) return;
    const timer = window.setTimeout(() => dismissToast(toast.id), TOAST_DURATION_MS[toast.tone]);
    return () => window.clearTimeout(timer);
  }, [toast, held]);
  return (
    <article
      className={`toast ${toast.tone}`}
      role={toast.tone === "error" ? "alert" : "status"}
      onPointerEnter={() => setHeld(true)}
      onPointerLeave={() => setHeld(false)}
      onFocus={() => setHeld(true)}
      onBlur={() => setHeld(false)}
    >
      <div className="toast-copy">
        <strong>{toast.title}</strong>
        {toast.detail && <p>{toast.detail}</p>}
        {toast.action && (
          <button type="button" className="toast-action" onClick={() => { dismissToast(toast.id); toast.action!.run(); }}>
            {toast.action.label}
          </button>
        )}
      </div>
      <button type="button" className="toast-close" aria-label="Đóng thông báo" onClick={() => dismissToast(toast.id)}>
        <X size={16} />
      </button>
    </article>
  );
}

/** The only place transient messages appear. It never moves page content or covers a control. */
export function Toaster() {
  const toasts = useToasts();
  return (
    <section className="toaster" aria-label="Tin nhắn">
      {toasts.map(toast => <ToastCard key={toast.key} toast={toast} />)}
    </section>
  );
}
