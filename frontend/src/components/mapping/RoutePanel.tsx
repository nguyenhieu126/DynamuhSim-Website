import { ArrowDown, ArrowUp, Check, Pause, Play, X } from "lucide-react";
import type { Route, RouteStop } from "../../contexts/RobotContext";
import { Button } from "../common/UI";
import { SocialDecisionLine } from "../robot/SocialDecisionLine";

export type RouteDraft = { stops: RouteStop[]; loop: boolean; pauseS: number };
export const emptyRoute: RouteDraft = { stops: [], loop: false, pauseS: 3 };
export const MAX_STOPS = 50;
export const MAX_PAUSE_S = 600;

/** The route being planned. Nothing moves until it is started. */
export function RoutePlanner({ draft, onChange, onStart, blocker, busy, canOperate }: {
  draft: RouteDraft; onChange: (draft: RouteDraft) => void; onStart: () => void; blocker: string | null; busy: boolean; canOperate: boolean;
}) {
  const { stops, loop, pauseS } = draft;
  const move = (from: number, to: number) => {
    const next = [...stops];
    next.splice(to, 0, ...next.splice(from, 1));
    onChange({ ...draft, stops: next });
  };
  const pauseOk = Number.isFinite(pauseS) && pauseS >= 0 && pauseS <= MAX_PAUSE_S;
  return (
    <>
      {stops.length > 0 && (
        <ol className="stop-list">
          {stops.map((stop, i) => (
            <li key={i}>
              <i aria-hidden="true">{i + 1}</i>
              <span>{stop.name}</span>
              <button type="button" aria-label={`Đưa điểm ${i + 1} lên trước`} disabled={i === 0} onClick={() => move(i, i - 1)}><ArrowUp size={15} aria-hidden="true" /></button>
              <button type="button" aria-label={`Đưa điểm ${i + 1} ra sau`} disabled={i === stops.length - 1} onClick={() => move(i, i + 1)}><ArrowDown size={15} aria-hidden="true" /></button>
              <button type="button" aria-label={`Bỏ điểm ${i + 1}`} onClick={() => onChange({ ...draft, stops: stops.filter((_, at) => at !== i) })}><X size={15} aria-hidden="true" /></button>
            </li>
          ))}
        </ol>
      )}
      <div className="route-options">
        <label>Nghỉ ở mỗi điểm
          <input type="number" min={0} max={MAX_PAUSE_S} step={1} value={Number.isNaN(pauseS) ? "" : pauseS} disabled={!canOperate}
            onChange={(event) => onChange({ ...draft, pauseS: event.target.valueAsNumber })} /> giây
        </label>
        <label><input type="checkbox" checked={loop} disabled={!canOperate} onChange={() => onChange({ ...draft, loop: !loop })} /> Lặp lại đến khi tôi dừng</label>
      </div>
      <Button variant="primary" disabled={stops.length < 2 || !pauseOk || !!blocker || busy} onClick={onStart}>
        <Play size={16} aria-hidden="true" /> {busy ? "Đang bắt đầu…" : stops.length >= 2 ? `Chạy ${stops.length} điểm` : "Chạy lộ trình"}
      </Button>
      <p className="muted small" role="status">
        {!canOperate || (stops.length >= 2 && blocker) ? blocker
          : stops.length < 2 ? "Bấm lên bản đồ hoặc chọn điểm đã lưu để thêm. Cần ít nhất 2 điểm."
          : !pauseOk ? `Thời gian nghỉ từ 0 đến ${MAX_PAUSE_S} giây.`
          : "Giữ trang này mở khi robot chạy. Đóng trang là robot dừng."}
      </p>
      {stops.length > 0 && <button type="button" className="text-button" onClick={() => onChange({ ...draft, stops: [] })}>Xóa hết điểm</button>}
    </>
  );
}

/** A route that was started: where it is, and the ways to pause, continue or leave it. */
export function RouteProgress({ route, distance, blocker, onPause, onContinue, onDrop }: {
  route: Route; distance: number | null | undefined; blocker: string | null; onPause: () => void; onContinue: () => void; onDrop: () => void;
}) {
  const { stops, index, phase, loop, rounds, reason } = route;
  const paused = phase === "paused";
  return (
    <>
      <p className="map-distance">
        {paused ? <>Dừng ở điểm {index + 1}/{stops.length}. {reason}</>
          : phase === "waiting" ? <>Đang nghỉ, sắp đi tới <b>{stops[index].name}</b></>
          : distance != null ? <><strong>{distance.toFixed(1)}</strong> m nữa tới {stops[index].name}</>
          : <>Đang tìm đường tới {stops[index].name}…</>}
      </p>
      {!paused && <SocialDecisionLine />}
      <ol className="stop-list progress">
        {stops.map((stop, i) => (
          <li key={i} className={i < index ? "done" : i === index ? "current" : ""} aria-current={i === index ? "step" : undefined}>
            <i aria-hidden="true">{i < index ? <Check size={13} /> : i + 1}</i>
            <span>{stop.name}</span>
          </li>
        ))}
      </ol>
      {loop && <p className="muted small">Lặp lại, đang ở vòng {rounds + 1}.</p>}
      {paused ? (
        <div className="row-actions">
          <Button variant="primary" disabled={!!blocker} onClick={onContinue}><Play size={16} aria-hidden="true" /> Đi tiếp</Button>
          <Button onClick={onDrop}>Bỏ lộ trình</Button>
        </div>
      ) : <Button onClick={onPause}><Pause size={16} aria-hidden="true" /> Tạm dừng</Button>}
      {paused && blocker ? <p className="muted small" role="status">{blocker}</p>
        : !paused && <p className="muted small">Giữ trang này mở. Đóng trang là robot dừng.</p>}
    </>
  );
}
