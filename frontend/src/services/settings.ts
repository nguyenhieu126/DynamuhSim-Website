import { API_BASE } from "./providers";
import { apiMessage } from "./vietnamese";
import { validateSettings, type ConsoleSettings } from "../data/settings";

export async function settingsRequest(draft?: ConsoleSettings, signal?: AbortSignal): Promise<ConsoleSettings | null> {
  const response = await fetch(`${API_BASE}/api/settings`, {
    method: draft ? "PUT" : "GET", credentials: "include", cache: "no-store",
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(20000)]) : AbortSignal.timeout(20000),
    ...(draft ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(draft) } : {}),
  });
  if (response.status === 401) window.dispatchEvent(new Event("pbl6:unauthorized"));
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(apiMessage(data?.detail, "Không tải hoặc lưu được cài đặt. Hãy thử lại."));
  if (draft) {
    if (data?.saved !== true) throw new Error("Cài đặt chưa được lưu. Hãy thử lại.");
    return null;
  }
  if (!data || validateSettings(data)) throw new Error("Máy chủ trả về cài đặt không hợp lệ.");
  return data;
}
