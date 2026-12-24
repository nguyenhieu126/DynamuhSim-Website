import { DoorOpen, MapPin, Trash2 } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { placesApi, pointProblem, type Spot } from "../../services/places";
import { showToast } from "../../services/toasts";
import type { OccupancyGrid, RobotPose } from "../../types/robot";
import { Button } from "../common/UI";

const FILTER_FROM = 9;
const plain = (text: string) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/gi, "d").toLowerCase();
const reason = (problem: unknown) => problem instanceof TypeError || problem instanceof DOMException
  ? "Máy chủ chưa trả lời. Hãy thử lại." : (problem as Error).message;
const at = ({ x, y }: RobotPose) => `x ${x.toFixed(2)}, y ${y.toFixed(2)}`;

/** Position for a new place: where the robot stands, or a point picked on the map while the form is open. */
export type PlaceDraft = { from: "robot" | "map"; point: RobotPose | null };

function SaveForm({ draft, onDraft, robotPose, map, mapId, keepout, onSaved }: {
  draft: PlaceDraft; onDraft: (draft: PlaceDraft | null) => void; robotPose: RobotPose | null;
  map: OccupancyGrid; mapId: string; keepout?: OccupancyGrid | null; onSaved: () => Promise<void>;
}) {
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const point = draft.from === "robot" ? robotPose : draft.point;
  const problem = !point ? (draft.from === "robot" ? "Robot chưa biết mình đang ở đâu." : "Hãy bấm vào chỗ muốn lưu trên bản đồ.")
    : pointProblem(point, map, keepout);
  // The last refusal says nothing about another point.
  useEffect(() => setError(""), [draft]);
  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (!point || problem || !name.trim() || saving) return;
    setSaving(true);
    setError("");
    try {
      await placesApi.add(name.trim(), point, mapId);
      await onSaved();
      showToast({ key: "place", tone: "success", title: `Đã lưu ${name.trim()}` });
      onDraft(null);
    } catch (failure) {
      setError(reason(failure));
      setSaving(false);
    }
  };
  return (
    <form className="place-form" onSubmit={(event) => void save(event)}>
      <label>Tên điểm
        <input type="text" value={name} maxLength={40} autoFocus placeholder="Ví dụ: Phòng 105, Trạm sạc" onChange={(event) => { setName(event.target.value); setError(""); }} />
      </label>
      <div className="choice" role="group" aria-label="Vị trí cần lưu">
        <button type="button" aria-pressed={draft.from === "robot"} onClick={() => onDraft({ ...draft, from: "robot" })}>Chỗ robot đứng</button>
        <button type="button" aria-pressed={draft.from === "map"} onClick={() => onDraft({ ...draft, from: "map" })}>Chọn trên bản đồ</button>
      </div>
      <p className={error ? "field-error" : "muted small"} role="status">{error || problem || (point && `${at(point)}, hướng ${point.yaw.toFixed(0)}°`)}</p>
      <div className="row-actions">
        <Button variant="primary" type="submit" disabled={!name.trim() || !!problem || saving}>{saving ? "Đang lưu…" : "Lưu điểm"}</Button>
        <Button onClick={() => onDraft(null)}>Đóng</Button>
      </div>
    </form>
  );
}

function EditRow({ spot, mapId, onChanged }: { spot: Spot; mapId: string; onChanged: () => Promise<void> }) {
  const [name, setName] = useState(spot.name);
  const [busy, setBusy] = useState(false);
  const run = async (change: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await change();
    } catch (problem) {
      setName(spot.name);
      showToast({ key: "place", tone: "error", title: "Chưa sửa được điểm", detail: reason(problem) });
    }
    await onChanged();
    setBusy(false);
  };
  const rename = () => {
    const next = name.trim();
    if (!next || next === spot.name) { setName(spot.name); return; }
    void run(async () => {
      await placesApi.rename(spot.key, next);
      showToast({ key: "place", tone: "success", title: `Đã đổi tên thành ${next}` });
    });
  };
  const remove = () => void run(async () => {
    await placesApi.remove(spot.key);
    showToast({ key: "place", tone: "info", title: `Đã xóa ${spot.name}`,
      action: { label: "Hoàn tác", run: () => void run(() => placesApi.add(spot.name, spot, mapId)) } });
  });
  return (
    <li className="editing">
      <input type="text" aria-label={`Tên của ${spot.name}`} value={name} maxLength={40} disabled={busy}
        onChange={(event) => setName(event.target.value)} onBlur={rename}
        onKeyDown={(event) => { if (event.key === "Enter") event.currentTarget.blur(); }} />
      <Button className="icon-button" aria-label={`Xóa ${spot.name}`} disabled={busy} onClick={remove}><Trash2 size={16} aria-hidden="true" /></Button>
    </li>
  );
}

/** Named destinations. Choosing one drives there, or adds it to the route being planned. */
export function PlacesPanel({ spots, elsewhere, error, onRetry, canEdit, planning, blocker, onChoose, draft, onDraft, robotPose, map, mapId, keepout, onChanged }: {
  spots: Spot[]; elsewhere: number; error: string; onRetry: () => void; canEdit: boolean; planning: boolean; blocker: string | null;
  onChoose: (spot: Spot) => void; draft: PlaceDraft | null; onDraft: (draft: PlaceDraft | null) => void;
  robotPose: RobotPose | null; map: OccupancyGrid | null | undefined; mapId: string | null; keepout?: OccupancyGrid | null; onChanged: () => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [filter, setFilter] = useState("");
  const own = spots.filter((spot) => spot.kind === "place");
  const filtering = spots.length >= FILTER_FROM;
  const shown = (editing ? own : spots).filter((spot) => !filtering || plain(spot.name).includes(plain(filter)));
  const changing = editing && own.length > 0;
  return (
    <section className="places">
      <div className="section-head">
        <h2>Điểm đã lưu</h2>
        {canEdit && own.length > 0 && !draft && (
          <button type="button" className="text-button" aria-pressed={changing} onClick={() => setEditing(!editing)}>{changing ? "Xong" : "Sửa"}</button>
        )}
      </div>
      {error && <p className="field-error" role="status">{error} <button type="button" className="text-button" onClick={onRetry}>Thử lại</button></p>}
      {filtering && <input className="place-filter" type="search" aria-label="Tìm điểm đã lưu" placeholder="Tìm theo tên" value={filter} onChange={(event) => setFilter(event.target.value)} />}
      {shown.length > 0 ? (
        <ul className="spot-list">
          {shown.map((spot) => changing && mapId ? <EditRow key={spot.key} spot={spot} mapId={mapId} onChanged={onChanged} /> : (
            <li key={spot.key}>
              <button type="button" disabled={!canEdit || (!planning && !!blocker)} onClick={() => onChoose(spot)}
                aria-label={planning ? `Thêm ${spot.name} vào lộ trình` : `Đi tới ${spot.name}`} title={at(spot)}>
                {spot.kind === "room" ? <DoorOpen size={16} aria-hidden="true" /> : <MapPin size={16} aria-hidden="true" />}
                <span>{spot.name}</span>
                <b aria-hidden="true">{planning ? "Thêm" : "Đi"}</b>
              </button>
            </li>
          ))}
        </ul>
      ) : !error && (
        <p className="muted small">{!map ? "Danh sách hiện ra khi robot gửi bản đồ." : filter && filtering ? "Không có điểm nào tên như vậy." : "Chưa có điểm nào trên bản đồ này."}</p>
      )}
      {elsewhere > 0 && map && <p className="muted small">{elsewhere} điểm khác thuộc bản đồ khác nên không hiện ở đây.</p>}
      {canEdit && map && mapId && (draft
        ? <SaveForm draft={draft} onDraft={onDraft} robotPose={robotPose} map={map} mapId={mapId} keepout={keepout} onSaved={onChanged} />
        : !changing && <Button onClick={() => onDraft({ from: robotPose ? "robot" : "map", point: null })}>Lưu điểm mới</Button>)}
    </section>
  );
}
