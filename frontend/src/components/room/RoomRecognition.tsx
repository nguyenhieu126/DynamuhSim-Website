import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { DoorOpen, History, RefreshCw, Trash2, X } from "lucide-react";
import { Badge, Button, Card, DataTable, Empty, Notice } from "../common/UI";
import { useRobot } from "../../contexts/RobotContext";
import { useAuth } from "../../contexts/AuthContext";
import { useNotifications } from "../../contexts/NotificationContext";
import { notificationTime } from "../../services/notifications";
import {
  deleteRoomCapture, demoRoomCaptures, fetchRoomCapture, fetchRoomCaptures, isPending, percent, reprocessRoomCapture,
  roomBadge, roomImageUrl, shortId, type RoomCapture, type RoomCapturePage,
} from "../../services/roomCaptures";

const DEMO_NOTICE = "DEMO · dữ liệu và ảnh minh họa, không phải kết quả nhận diện từ robot.";

export function RoomBadge({ capture }: { capture: RoomCapture }) {
  const badge = roomBadge(capture);
  return <Badge tone={badge.tone}>{badge.label}</Badge>;
}

function RoomImageDialog({ capture, onClose }: { capture: RoomCapture | null; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [detail, setDetail] = useState<RoomCapture | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (capture && !element.open) element.showModal?.();
    if (!capture && element.open) element.close();
  }, [capture]);
  useEffect(() => {
    setFailed(false);
    setDetail(capture?.demo ? capture : null);
    if (!capture || capture.demo) return;
    const controller = new AbortController();
    void fetchRoomCapture(capture.capture_id, controller.signal).then(setDetail).catch(() => undefined);
    return () => controller.abort();
  }, [capture]);
  const reads = (detail ?? capture)?.reads ?? [];
  return (
    <dialog ref={dialog} className="room-dialog" aria-labelledby="room-dialog-title" onClose={onClose} onCancel={onClose}>
      {capture && <>
        <div className="room-dialog-header">
          <h2 id="room-dialog-title">Ảnh nhận diện · {capture.room_id ?? "không rõ phòng"}</h2>
          <Button aria-label="Đóng" onClick={onClose}><X size={16} /></Button>
        </div>
        {capture.demo && <Notice>{DEMO_NOTICE}</Notice>}
        {failed
          ? <Empty title="Không tải được ảnh" detail="Ảnh có thể đã bị xóa theo chính sách lưu trữ." />
          : <img className="room-dialog-image" src={roomImageUrl(capture, true)} onError={() => setFailed(true)}
                 alt={`Ảnh annotate goal ${shortId(capture.goal_id)}: khung vàng là vùng chữ, nhãn xanh là tên phòng hợp lệ, đỏ là bị loại`} />}
        <p className="muted small">Khung vàng: vùng chữ DBNet · nhãn xanh: tên phòng hợp lệ · nhãn đỏ: bị loại · * đã sửa ký tự.</p>
        {reads.length > 0 && <DataTable columns={["OCR đọc", "Kết quả lọc", "Độ tin cậy"]} rows={reads.map(read => [
          <span className="mono">{read.text || "∅"}</span>,
          read.room_id ? `${read.room_id}${read.corrected ? " (đã sửa)" : ""}` : `loại (${read.reason})`,
          percent(read.confidence),
        ])} />}
      </>}
    </dialog>
  );
}

function CaptureFacts({ capture }: { capture: RoomCapture }) {
  return (
    <dl className="room-facts">
      <div><dt>Phòng nhận diện</dt><dd className="mono room-id">{capture.room_id ?? "—"}</dd></div>
      <div><dt>Kết quả</dt><dd><RoomBadge capture={capture} /></dd></div>
      <div><dt>Độ tin cậy</dt><dd className="mono">{percent(capture.confidence)}</dd></div>
      <div><dt>Phòng kỳ vọng</dt><dd className="mono">
        {capture.expected_room === "GOAL_FAILED" ? <Badge tone="red">Goal FAILED</Badge> : (capture.expected_room ?? "Không có gợi ý")}
      </dd></div>
      <div><dt>Thời gian chụp</dt><dd><time dateTime={capture.captured_at}>{notificationTime(capture.captured_at)}</time></dd></div>
      <div><dt>Goal</dt><dd className="mono" title={capture.goal_id ?? capture.capture_id}>
        {capture.trigger === "manual" ? `manual · ${shortId(capture.capture_id)}` : shortId(capture.goal_id)}</dd></div>
    </dl>
  );
}

/** Latest capture, beside the goal controls on /mapping-navigation. */
export function RoomRecognitionPanel() {
  const { mode } = useRobot();
  const { revision } = useNotifications();
  const demo = mode === "demo";
  const [capture, setCapture] = useState<RoomCapture | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [viewer, setViewer] = useState<RoomCapture | null>(null);
  const [thumbFailed, setThumbFailed] = useState(false);

  useEffect(() => {
    if (demo) {
      setCapture(demoRoomCaptures()[0]);
      setLoading(false);
      setError("");
      return;
    }
    const controller = new AbortController();
    let timer: number | undefined;
    const tick = async () => {
      let latest: RoomCapture | null = null;
      try {
        latest = (await fetchRoomCaptures({ limit: 1 }, controller.signal)).items[0] ?? null;
        if (controller.signal.aborted) return;
        setCapture(old => (old?.capture_id === latest?.capture_id && old?.status === latest?.status ? old : latest));
        setError("");
      } catch (failure) {
        if (controller.signal.aborted) return;
        setError(failure instanceof Error ? failure.message : String(failure));
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
          // Realtime nudges arrive through the notification stream; poll faster while OCR runs.
          timer = window.setTimeout(tick, isPending(latest) ? 2500 : 10000);
        }
      }
    };
    void tick();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [demo, revision]);

  useEffect(() => setThumbFailed(false), [capture?.capture_id]);

  return (
    <Card title="Nhận diện phòng" icon={DoorOpen} className="room-panel" id="room-recognition"
          action={capture ? <RoomBadge capture={capture} /> : undefined}>
      {demo && <Notice>{DEMO_NOTICE}</Notice>}
      {error && <Notice critical>{error}</Notice>}
      {loading ? <Empty loading title="Đang tải ảnh nhận diện…" detail="Đọc kết quả mới nhất từ backend." />
        : !capture ? <Empty title="Chưa có ảnh nhận diện phòng"
                            detail="Jetson gửi một ảnh RGB khi robot tới goal Nav2; kết quả sẽ hiện ở đây." />
        : <div className="room-latest">
            <button type="button" className="room-thumb" onClick={() => setViewer(capture)}
                    aria-label="Xem ảnh annotate" disabled={thumbFailed}>
              {thumbFailed ? <span className="muted small">Ảnh không còn</span>
                : <img src={roomImageUrl(capture)} alt={`Ảnh chụp tại goal ${shortId(capture.goal_id)}`}
                       loading="lazy" onError={() => setThumbFailed(true)} />}
            </button>
            <div>
              <CaptureFacts capture={capture} />
              {isPending(capture) && <p className="muted small room-pending">Đang xử lý… kết quả OCR sẽ tự cập nhật.</p>}
              {capture.status === "error" && <p className="small red-text">{capture.error_message ?? "Nhận diện thất bại."}</p>}
              <Link className="small" to="/ai-monitoring#room-history">Xem lịch sử nhận diện</Link>
            </div>
          </div>}
      <RoomImageDialog capture={viewer} onClose={() => setViewer(null)} />
    </Card>
  );
}

const PAGE_SIZE = 10;

/** Paginated history on /ai-monitoring. */
export function RoomCaptureHistory() {
  const { mode } = useRobot();
  const { can } = useAuth();
  const { revision } = useNotifications();
  const demo = mode === "demo";
  const [cursors, setCursors] = useState<(string | null)[]>([null]);
  const [page, setPage] = useState<RoomCapturePage | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [feedback, setFeedback] = useState("");
  const [busy, setBusy] = useState(false);
  const [reload, setReload] = useState(0);
  const [viewer, setViewer] = useState<RoomCapture | null>(null);
  const cursor = cursors[cursors.length - 1];
  const { hash } = useLocation();
  useEffect(() => {
    if (hash === "#room-history") document.getElementById("room-history")?.scrollIntoView({ block: "start" });
  }, [hash]);

  useEffect(() => {
    if (demo) {
      setPage({ items: demoRoomCaptures(), next_before: null, as_of: new Date().toISOString() });
      setLoading(false);
      setError("");
      return;
    }
    const controller = new AbortController();
    let timer: number | undefined;
    const load = async () => {
      let pending = false;
      try {
        const result = await fetchRoomCaptures({ limit: PAGE_SIZE, before: cursor }, controller.signal);
        if (controller.signal.aborted) return;
        setPage(result);
        setError("");
        pending = result.items.some(isPending);
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : String(failure));
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
          if (pending) timer = window.setTimeout(load, 3000);
        }
      }
    };
    void load();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [demo, cursor, revision, reload]);

  const act = useCallback(async (operation: () => Promise<void>, done: string) => {
    setBusy(true);
    setFeedback("");
    try {
      await operation();
      setFeedback(done);
      setReload(value => value + 1);
    } catch (failure) {
      setFeedback(failure instanceof Error ? failure.message : String(failure));
    } finally {
      setBusy(false);
    }
  }, []);

  const rows = (page?.items ?? []).map(capture => [
    <button type="button" className="room-thumb small" onClick={() => setViewer(capture)} aria-label={`Xem ảnh ${shortId(capture.capture_id)}`}>
      <img src={roomImageUrl(capture)} alt="" loading="lazy" />
    </button>,
    <time dateTime={capture.captured_at}>{notificationTime(capture.captured_at)}</time>,
    <span className="mono" title={capture.goal_id ?? capture.capture_id}>{capture.trigger === "manual" ? "manual" : shortId(capture.goal_id)}</span>,
    <span className="mono">{capture.room_id ?? "—"}</span>,
    <span className="mono">{capture.expected_room ?? "—"}</span>,
    percent(capture.confidence),
    <span title={capture.error_message ?? undefined}><RoomBadge capture={capture} /></span>,
    <div className="button-row compact">
      {can("operate_robot") && <Button disabled={demo || busy || isPending(capture)} title="Chạy lại nhận diện (sau khi đổi pattern/whitelist)"
        onClick={() => void act(() => reprocessRoomCapture(capture.capture_id), "Đã đưa ảnh vào hàng đợi nhận diện lại.")}>
        <RefreshCw size={14} /> Chạy lại</Button>}
      {can("manage_users") && <Button disabled={demo || busy} title="Xóa ảnh và kết quả"
        onClick={() => { if (window.confirm("Xóa vĩnh viễn ảnh và kết quả nhận diện này?")) void act(() => deleteRoomCapture(capture.capture_id), "Đã xóa ảnh nhận diện."); }}>
        <Trash2 size={14} /> Xóa</Button>}
    </div>,
  ]);

  return (
    <Card title="Lịch sử nhận diện phòng" icon={History} id="room-history" className="room-history">
      {demo && <Notice>{DEMO_NOTICE}</Notice>}
      {error && <Notice critical>{error}</Notice>}
      {feedback && <Notice>{feedback}</Notice>}
      {loading ? <Empty loading title="Đang tải lịch sử…" />
        : <DataTable columns={["Ảnh", "Thời gian chụp", "Goal", "Phòng", "Kỳ vọng", "Tin cậy", "Kết quả", ""]} rows={rows} />}
      <div className="button-row pager">
        <Button disabled={cursors.length <= 1 || loading} onClick={() => setCursors(old => old.slice(0, -1))}>Trang trước</Button>
        <span className="muted small">Trang {cursors.length}</span>
        <Button disabled={!page?.next_before || loading} onClick={() => page?.next_before && setCursors(old => [...old, page.next_before])}>Trang sau</Button>
      </div>
      <RoomImageDialog capture={viewer} onClose={() => setViewer(null)} />
    </Card>
  );
}
