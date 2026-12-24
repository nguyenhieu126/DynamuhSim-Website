import { useSyncExternalStore } from "react";

export type ToastTone = "success" | "info" | "warning" | "error";
export type Toast = {
  /** One subject, one toast: a newer message with the same key replaces the older one. */
  key: string;
  tone: ToastTone;
  title: string;
  detail?: string;
  /** Only for messages that need a physical reaction; everything else hides by itself. */
  sticky?: boolean;
  action?: { label: string; run: () => void };
};
export type ToastItem = Toast & { id: number };

export const TOAST_DURATION_MS: Record<ToastTone, number> = { success: 4000, info: 4000, warning: 6000, error: 8000 };
const MAX_VISIBLE = 3;
/** The robot and the server report the same event a few seconds apart; show it once. */
const REPEAT_WINDOW_MS = 20000;

let items: ToastItem[] = [];
let nextId = 1;
const shownAt = new Map<string, number>();
const listeners = new Set<() => void>();
function update(next: ToastItem[]) {
  items = next;
  for (const listener of listeners) listener();
}

export function showToast(toast: Toast) {
  shownAt.set(toast.key, Date.now());
  update([{ ...toast, id: nextId++ }, ...items.filter(item => item.key !== toast.key)].slice(0, MAX_VISIBLE));
}
/** For server events that this page may already have announced on its own. */
export function showToastOnce(toast: Toast) {
  if (Date.now() - (shownAt.get(toast.key) ?? -Infinity) >= REPEAT_WINDOW_MS) showToast(toast);
}
export function dismissToast(idOrKey: number | string) {
  if (items.some(item => item.id === idOrKey || item.key === idOrKey)) {
    update(items.filter(item => item.id !== idOrKey && item.key !== idOrKey));
  }
}
export function clearToasts() {
  shownAt.clear();
  if (items.length) update([]);
}
const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
};
export const currentToasts = () => items;
export const useToasts = () => useSyncExternalStore(subscribe, currentToasts, currentToasts);
