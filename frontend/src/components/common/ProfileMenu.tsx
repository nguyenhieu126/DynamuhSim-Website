import { useEffect, useRef, useState } from "react";
import { ChevronDown, LogOut, Settings, UserRound } from "lucide-react";
import { Link, useLocation } from "react-router-dom";
import "../../styles/profile-menu.css";
import { useAuth } from "../../contexts/AuthContext";

export function ProfileMenu({ onOpen }: { onOpen: () => void }) {
  const { user, logout } = useAuth();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const initials = user?.full_name.split(/\s+/).map(n => n[0]).slice(0, 2).join("").toUpperCase();
  const [open, setOpen] = useState(false);
  const container = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const { pathname } = useLocation();
  useEffect(() => setOpen(false), [pathname, user?.id]);
  useEffect(() => {
    if (!open) return;
    function outside(event: PointerEvent) {
      if (!container.current?.contains(event.target as Node)) setOpen(false);
    }
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
        trigger.current?.focus();
      }
    }
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  return (
    <div className="profile-menu" ref={container} onBlur={event => {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOpen(false);
    }}>
      <button ref={trigger} type="button" className="profile-trigger" aria-label="Account information" aria-expanded={open} aria-controls="account-information" onClick={() => {
        if (!open) onOpen();
        setOpen(!open);
      }}>
        <span className="profile-avatar" aria-hidden="true">{initials || <UserRound size={20} />}</span>
        <span className="profile-copy"><strong>{user?.full_name || "Account"}</strong><span>{user?.role}</span></span>
        <ChevronDown className={`profile-chevron ${open ? "expanded" : ""}`} size={16} aria-hidden="true" />
      </button>
      {open && <section id="account-information" className="profile-popover" aria-labelledby="account-information-title">
        <h2 id="account-information-title">Account information</h2>
        <p className="profile-preview">Signed in</p>
        <dl>
          <div><dt>Name</dt><dd>{user?.full_name}</dd></div>
          <div><dt>Email</dt><dd>{user?.email}</dd></div>
          <div><dt>Role</dt><dd>{user?.role}</dd></div>
          <div><dt>Session</dt><dd>Active</dd></div>
        </dl>
        {error && <p className="profile-note" role="alert">{error}</p>}
        <div className="profile-links">
          <Link to="/settings" onClick={() => setOpen(false)}><Settings size={17} aria-hidden="true" /> Settings</Link>
          <button type="button" disabled={pending} onClick={async () => {
            setPending(true); setError("");
            try { await logout(); setOpen(false); }
            catch { setError("Sign out failed. Please retry."); }
            finally { setPending(false); }
          }}><LogOut size={17} aria-hidden="true" /> {pending ? "Signing out…" : "Sign Out"}</button>
        </div>
      </section>}
    </div>
  );
}
