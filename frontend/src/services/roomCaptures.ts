import { API_BASE } from "./providers";

// Server-side room-number recognition of the RGB image the Jetson pushes when a Nav2
// goal is reached. Payloads are validated at the network boundary like LiveProvider.
export const roomCaptureStatuses = ["queued", "processing", "done", "error"] as const;
export const roomCaptureResults = ["recognized", "uncertain", "not_found"] as const;
export const roomCaptureMatches = ["match", "mismatch", "no_expected"] as const;

export type RoomCaptureStatus = typeof roomCaptureStatuses[number];
export type RoomCaptureResult = typeof roomCaptureResults[number];
export type RoomCaptureMatch = typeof roomCaptureMatches[number];

export type RoomRead = {
  box: number[][];
  det_score: number;
  text: string;
  confidence: number;
  normalized: string;
  room_id: string | null;
  corrected: boolean;
  reason: string;
};

export type RoomCapture = {
  capture_id: string;
  goal_id: string | null;
  trigger: "nav_goal_succeeded" | "manual";
  robot_name: string;
  captured_at: string;
  goal_succeeded_at: string | null;
  received_at: string;
  robot_pose: { frame_id: string | null; x: number; y: number; yaw: number } | null;
  map_name: string | null;
  expected_room: string | null;
  expected_room_distance_m: number | null;
  image: { width: number; height: number; bytes: number };
  status: RoomCaptureStatus;
  result: RoomCaptureResult | null;
  room_id: string | null;
  confidence: number | null;
  match: RoomCaptureMatch | null;
  model_version: string | null;
  error_message: string | null;
  processed_at: string | null;
  timings_ms: Record<string, number> | null;
  reads?: RoomRead[];
  /** Present only on local DEMO fixtures; never set by the backend. */
  demo?: true;
};

export type RoomCapturePage = { items: RoomCapture[]; next_before: string | null; as_of: string };

const CAPTURE_ID = /^(manual-)?[0-9a-f]{32}$/;
const GOAL_ID = /^[0-9a-f]{32}$/;
const isTime = (v: unknown) => typeof v === "string" && Number.isFinite(Date.parse(v));
const isNullableTime = (v: unknown) => v === null || isTime(v);
const isNullableString = (v: unknown) => v === null || typeof v === "string";
const isFiniteNumber = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const isNullableNumber = (v: unknown) => v === null || isFiniteNumber(v);

function validRead(r: RoomRead) {
  return !!r && Array.isArray(r.box) && r.box.every(p => Array.isArray(p) && p.length === 2 && p.every(isFiniteNumber))
    && typeof r.text === "string" && isFiniteNumber(r.confidence) && isNullableString(r.room_id)
    && typeof r.corrected === "boolean";
}

// Fail closed: a malformed record is dropped rather than rendered with invented values.
export function parseRoomCapture(value: unknown): RoomCapture | null {
  const c = value as RoomCapture | null;
  if (!c || typeof c !== "object") return null;
  if (typeof c.capture_id !== "string" || !CAPTURE_ID.test(c.capture_id)) return null;
  if (!(c.goal_id === null || (typeof c.goal_id === "string" && GOAL_ID.test(c.goal_id)))) return null;
  if (!["nav_goal_succeeded", "manual"].includes(c.trigger) || typeof c.robot_name !== "string") return null;
  if (!isTime(c.captured_at) || !isTime(c.received_at) || !isNullableTime(c.goal_succeeded_at) || !isNullableTime(c.processed_at)) return null;
  if (!roomCaptureStatuses.includes(c.status)) return null;
  if (!(c.result === null || roomCaptureResults.includes(c.result))) return null;
  if (!(c.match === null || roomCaptureMatches.includes(c.match))) return null;
  if (![c.room_id, c.expected_room, c.map_name, c.model_version, c.error_message].every(isNullableString)) return null;
  if (!isNullableNumber(c.confidence) || (c.confidence !== null && (c.confidence < 0 || c.confidence > 1))) return null;
  if (!isNullableNumber(c.expected_room_distance_m)) return null;
  if (!c.image || ![c.image.width, c.image.height, c.image.bytes].every(n => Number.isInteger(n) && n > 0)) return null;
  if (c.robot_pose !== null && (!c.robot_pose || ![c.robot_pose.x, c.robot_pose.y, c.robot_pose.yaw].every(isFiniteNumber))) return null;
  if (c.status === "done" && c.result === null) return null;
  if (c.reads !== undefined && (!Array.isArray(c.reads) || !c.reads.every(validRead))) return null;
  if ("demo" in c) return null; // the backend never marks data as demo; refuse to blend sources
  return c;
}

export function parseRoomCapturePage(value: unknown): RoomCapturePage | null {
  const page = value as RoomCapturePage | null;
  if (!page || !Array.isArray(page.items) || !isNullableString(page.next_before) || !isTime(page.as_of)) return null;
  const items = page.items.map(parseRoomCapture);
  if (items.some(item => item === null)) return null;
  return { items: items as RoomCapture[], next_before: page.next_before, as_of: page.as_of };
}

async function request(path: string, init: RequestInit = {}, signal?: AbortSignal) {
  const response = await fetch(`${API_BASE}/api/robot/room-captures${path}`, {
    credentials: "include", cache: "no-store", ...init,
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(10000)]) : AbortSignal.timeout(10000),
  });
  if (response.status === 401) window.dispatchEvent(new Event("pbl6:unauthorized"));
  if (response.status === 403) throw new Error("Tài khoản không có quyền thực hiện thao tác này.");
  if (response.status === 404) throw new Error("Không tìm thấy ảnh nhận diện.");
  if (!response.ok) throw new Error("Dịch vụ nhận diện phòng tạm thời không khả dụng.");
  return response.status === 204 ? null : response.json();
}

export async function fetchRoomCaptures(options: { limit?: number; before?: string | null; goalId?: string } = {}, signal?: AbortSignal) {
  const query = new URLSearchParams({ limit: String(options.limit ?? 10) });
  if (options.before) query.set("before", options.before);
  if (options.goalId) query.set("goal_id", options.goalId);
  const page = parseRoomCapturePage(await request(`?${query}`, {}, signal));
  if (!page) throw new Error("Dữ liệu nhận diện phòng không hợp lệ.");
  return page;
}

export async function fetchRoomCapture(captureId: string, signal?: AbortSignal) {
  if (!CAPTURE_ID.test(captureId)) throw new Error("Mã ảnh không hợp lệ.");
  const capture = parseRoomCapture(await request(`/${captureId}`, {}, signal));
  if (!capture) throw new Error("Dữ liệu nhận diện phòng không hợp lệ.");
  return capture;
}

export async function reprocessRoomCapture(captureId: string) {
  if (!CAPTURE_ID.test(captureId)) throw new Error("Mã ảnh không hợp lệ.");
  await request(`/${captureId}/reprocess`, { method: "POST" });
}

export async function deleteRoomCapture(captureId: string) {
  if (!CAPTURE_ID.test(captureId)) throw new Error("Mã ảnh không hợp lệ.");
  await request(`/${captureId}`, { method: "DELETE" });
}

export function roomImageUrl(capture: RoomCapture, annotated = false) {
  if (capture.demo) return annotated ? demoImage(capture, true) : demoImage(capture, false);
  return `${API_BASE}/api/robot/room-captures/${capture.capture_id}/image${annotated ? "?annotated=true" : ""}`;
}

export type RoomBadge = { label: string; tone: "green" | "red" | "amber" | "blue" | "neutral" };

export function roomBadge(capture: RoomCapture): RoomBadge {
  if (capture.status === "queued" || capture.status === "processing") return { label: "Đang xử lý…", tone: "blue" };
  if (capture.status === "error") return { label: "Lỗi nhận diện", tone: "red" };
  if (capture.result === "not_found") return { label: "Không thấy biển", tone: "amber" };
  if (capture.result === "uncertain") return { label: "Không chắc chắn", tone: "amber" };
  if (capture.match === "mismatch") return { label: "Không khớp", tone: "red" };
  if (capture.match === "match") return { label: "Khớp", tone: "green" };
  return { label: "Đã nhận diện", tone: "blue" };
}

export const shortId = (id: string | null) => (id ? id.replace(/^manual-/, "").slice(0, 8) : "—");
export const percent = (value: number | null) => (value === null ? "N/A" : `${Math.round(value * 100)}%`);
export const isPending = (capture: RoomCapture | null | undefined) =>
  !!capture && (capture.status === "queued" || capture.status === "processing");

// Room notifications carry metadata.goal_id; pair them with GOAL_REACHED of the same goal.
export function roomNotificationsByGoal<T extends { type: string; metadata: Record<string, unknown>; created_at: string }>(items: T[]) {
  const byGoal = new Map<string, T>();
  for (const item of items) {
    const goal = item.metadata?.goal_id;
    if ((item.type === "ROOM_RECOGNIZED" || item.type === "ROOM_UNVERIFIED") && typeof goal === "string") {
      const known = byGoal.get(goal);
      if (!known || Date.parse(item.created_at) > Date.parse(known.created_at)) byGoal.set(goal, item);
    }
  }
  return byGoal;
}

// ---------------------------------------------------------------------------
// DEMO fixtures: illustrative only, clearly labeled, never sent to or read from the API.
// ---------------------------------------------------------------------------
function demoImage(capture: RoomCapture, annotated: boolean) {
  const room = capture.reads?.[0]?.text ?? "E2.104";
  const box = annotated
    ? `<polygon points="198,188 442,188 442,252 198,252" fill="none" stroke="#facc15" stroke-width="3"/>
       <rect x="198" y="160" width="190" height="24" fill="${capture.room_id ? "#16a34a" : "#dc2626"}"/>
       <text x="204" y="178" font-family="monospace" font-size="15" fill="#fff">${room} -&gt; ${capture.room_id ?? "?"} ${percent(capture.confidence)}</text>`
    : "";
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="480" viewBox="0 0 640 480">
    <rect width="640" height="480" fill="#c4beb2"/><rect y="380" width="640" height="100" fill="#8d8579"/>
    <rect x="210" y="170" width="220" height="100" rx="6" fill="#14469f"/>
    <text x="320" y="236" text-anchor="middle" font-family="Arial,sans-serif" font-weight="700" font-size="50" fill="#fff">${room}</text>
    ${box}
    <text x="16" y="464" font-family="Arial,sans-serif" font-size="18" fill="#fff" opacity=".85">DEMO · ảnh minh họa, không phải camera robot</text>
  </svg>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

export function demoRoomCaptures(now = Date.now()): RoomCapture[] {
  const at = (minutes: number) => new Date(now - minutes * 60000).toISOString();
  const base = {
    trigger: "nav_goal_succeeded" as const, robot_name: "PBL6-01 (demo)", map_name: "lab_map.demo",
    image: { width: 640, height: 480, bytes: 48213 }, status: "done" as const, model_version: "demo",
    error_message: null, timings_ms: null, demo: true as const,
  };
  const make = (n: number, minutes: number, text: string, extra: Partial<RoomCapture>): RoomCapture => {
    const id = `d${String(n).padStart(31, "0")}`;
    const room = "room_id" in extra ? extra.room_id ?? null : "E2.104";
    const confidence = "confidence" in extra ? extra.confidence ?? null : 0.91;
    return {
      ...base, capture_id: id, goal_id: id, captured_at: at(minutes), goal_succeeded_at: at(minutes),
      received_at: at(minutes), processed_at: at(minutes), robot_pose: { frame_id: "map", x: 2, y: 2.25, yaw: 1.57 },
      expected_room: "E2.104", expected_room_distance_m: 0.05, result: "recognized", room_id: "E2.104",
      confidence: 0.91, match: "match",
      reads: [{ box: [[198, 188], [442, 188], [442, 252], [198, 252]], det_score: 0.9, text,
        confidence: confidence ?? 0.95, normalized: text, room_id: room, corrected: text.includes("O"),
        reason: room ? "demo" : "shape" }],
      ...extra,
    };
  };
  return [
    make(1, 2, "E2104", {}),
    make(2, 9, "E2.1O5", { expected_room: "E2.105", room_id: "E2.105", result: "uncertain", confidence: 0.64 }),
    make(3, 15, "E2.103", { expected_room: "E2.102", room_id: "E2.103", match: "mismatch", confidence: 0.88 }),
    make(4, 26, "EXIT", { expected_room: "E2.101", room_id: null, result: "not_found", match: null, confidence: null }),
  ];
}
