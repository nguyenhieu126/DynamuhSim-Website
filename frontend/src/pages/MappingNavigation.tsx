import { Flag, Layers, LocateFixed, Navigation, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useRobot } from "../contexts/RobotContext";
import { MapViewer } from "../components/mapping/MapViewer";
import type { MapMark } from "../components/mapping/LiveMap";
import { SocialDecisionLine } from "../components/robot/SocialDecisionLine";
import { LidarView } from "../components/mapping/LidarView";
import { PlacesPanel, type PlaceDraft } from "../components/mapping/PlacesPanel";
import { emptyRoute, MAX_STOPS, RoutePlanner, RouteProgress, type RouteDraft } from "../components/mapping/RoutePanel";
import { Button, num } from "../components/common/UI";
import { usePlaces } from "../hooks/usePlaces";
import { operatorControl } from "../services/control";
import { describeControlProblem, driveBlocker } from "../services/controlMessages";
import { mapKey, pointProblem, spotsOn, type Spot } from "../services/places";
import { showToast } from "../services/toasts";
import { CameraViewer } from "../components/camera/CameraViewer";
import type { RouteStop } from "../contexts/RobotContext";
import type { RobotPose } from "../types/robot";

const LAST_POSE_KEY = "pbl6-last-robot-pose";
const round = (pose: RobotPose): RobotPose => ({
  x: Number(pose.x.toFixed(2)), y: Number(pose.y.toFixed(2)), yaw: Number(pose.yaw.toFixed(0)),
});
const isPose = (pose: RobotPose) => [pose.x, pose.y, pose.yaw].every(Number.isFinite)
  && Math.abs(pose.x) <= 100 && Math.abs(pose.y) <= 100 && Math.abs(pose.yaw) <= 180;
const loadSavedPose = (): RobotPose => {
  try {
    const saved = JSON.parse(localStorage.getItem(LAST_POSE_KEY) ?? "null");
    const pose = { x: Number(saved?.x), y: Number(saved?.y), yaw: Number(saved?.yaw) };
    if (isPose(pose)) return round(pose);
  } catch {
    // Storage is optional.
  }
  return { x: 0, y: 0, yaw: 0 };
};
const saveLastPose = (pose: RobotPose) => {
  if (!isPose(pose)) return;
  try {
    localStorage.setItem(LAST_POSE_KEY, JSON.stringify(round(pose)));
  } catch {
    // Storage is optional.
  }
};

/** A planned route belongs to one map and survives a reload; it never starts by itself. */
const routeKey = (map: string) => `pbl6-route:${map}`;
const loadRoute = (map: string): RouteDraft => {
  try {
    const saved = JSON.parse(localStorage.getItem(routeKey(map)) ?? "null");
    if (Array.isArray(saved?.stops) && saved.stops.every((stop: RouteStop) => typeof stop?.name === "string" && isPose(stop))) {
      return { stops: saved.stops.slice(0, MAX_STOPS), loop: saved.loop === true, pauseS: Number.isFinite(saved.pauseS) ? saved.pauseS : emptyRoute.pauseS };
    }
  } catch {
    // Storage is optional.
  }
  return emptyRoute;
};
const samePoint = (a: RobotPose, b: RobotPose) => Math.hypot(a.x - b.x, a.y - b.y) < 0.05;

const startPoseProblem = (problem: unknown) => {
  const { title, detail, dropped } = describeControlProblem(problem);
  if (dropped) return "Robot chưa trả lời. Hãy thử lại.";
  return title === "Chưa thể tự hành" ? "Hủy hành trình đang chạy và kiểm tra bridge chạy ở chế độ --control." : detail;
};

const layerNames = { places: "Điểm đã lưu", keepout: "Vùng cấm", costmap: "Costmap", people: "Người và hướng đi", objects: "Vật thể phát hiện" } as const;
type Layer = keyof typeof layerNames;

function PoseFields({ value, onChange, disabled, onFocus, onBlur }: {
  value: RobotPose; onChange: (pose: RobotPose) => void; disabled?: boolean; onFocus?: () => void; onBlur?: () => void;
}) {
  return (
    <div className="pose-fields">
      {(["x", "y", "yaw"] as const).map((axis, i) => (
        <label key={axis}>
          {["X (m)", "Y (m)", "Hướng (°)"][i]}
          <input type="number" step={i === 2 ? 5 : 0.1} min={i === 2 ? -180 : -100} max={i === 2 ? 180 : 100}
            value={Number.isNaN(value[axis]) ? "" : value[axis]} disabled={disabled} onFocus={onFocus} onBlur={onBlur}
            onChange={(e) => onChange({ ...value, [axis]: e.target.valueAsNumber })} />
        </label>
      ))}
    </div>
  );
}

export default function MappingNavigation() {
  const { telemetry: t, owner, otherOwner, controlState, snapshot, canOperate, navigateTo, cancelNavigation, route, startRoute, continueRoute, dropRoute } = useRobot();
  const { places, error: placesError, reload: reloadPlaces } = usePlaces();
  const nav = t?.navigation;
  const [view, setView] = useState<"map" | "lidar">("map");
  const [clickTarget, setClickTarget] = useState<"goal" | "start">("goal");
  const [layers, setLayers] = useState<Record<Layer, boolean>>({ places: true, keepout: true, costmap: false, people: true, objects: true });
  const [showCamera, setShowCamera] = useState(false);
  const [goal, setGoal] = useState<RobotPose | null>(null);
  const [startPose, setStartPose] = useState<RobotPose>(loadSavedPose);
  const [editingStart, setEditingStart] = useState(false);
  const [sending, setSending] = useState(false);
  const [planning, setPlanning] = useState(route !== null);
  const [plan, setPlan] = useState<RouteDraft>(emptyRoute);
  const [placeDraft, setPlaceDraft] = useState<PlaceDraft | null>(null);
  const layerMenu = useRef<HTMLDetailsElement>(null);

  useEffect(() => {
    if (!t?.pose || !nav?.localized) return;
    saveLastPose(t.pose);
    if (!editingStart) setStartPose(round(t.pose));
  }, [t?.pose?.x, t?.pose?.y, t?.pose?.yaw, nav?.localized, editingStart]);
  useEffect(() => {
    const outside = (event: PointerEvent) => {
      if (layerMenu.current?.open && !layerMenu.current.contains(event.target as Node)) layerMenu.current.open = false;
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, []);

  const mapId = mapKey(t?.map);
  const spots = useMemo(() => spotsOn(mapId, places, t?.rooms), [mapId, places, t?.rooms]);
  useEffect(() => { setPlan(mapId ? loadRoute(mapId) : emptyRoute); setPlaceDraft(null); }, [mapId]);
  const changePlan = (next: RouteDraft) => {
    setPlan(next);
    if (!mapId) return;
    try {
      localStorage.setItem(routeKey(mapId), JSON.stringify(next));
    } catch {
      // Storage is optional.
    }
  };

  const onRoute = route !== null && route.phase !== "paused";
  /** Points go into the plan only while the plan is on screen. */
  const adding = planning && !route;
  const running = onRoute || owner === "autonomous" || otherOwner === "autonomous";
  const busy = sending || controlState === "acquiring" || controlState === "recovering";
  const blocker = !canOperate ? "Chỉ tài khoản Quản trị viên và Người vận hành được gửi mục tiêu."
    : !snapshot || snapshot.source === "unavailable" ? "Robot không trả lời."
    : !t?.map ? "Chưa nhận được bản đồ từ robot."
    : !nav?.nav2 ? "Nav2 chưa chạy trên robot."
    : !nav.localized || nav.poseAvailable === false ? "Robot chưa biết mình ở đâu. Hãy đặt vị trí bắt đầu trên bản đồ."
    : !snapshot.status.controlVerified ? driveBlocker(snapshot)
    : otherOwner ? "Người khác đang điều khiển."
    : null;

  const go = async () => {
    if (!goal || !isPose(goal) || blocker || busy) return;
    await drive(goal);
  };
  const drive = async (target: RobotPose, name?: string) => {
    setSending(true);
    try { await navigateTo(target, name); } finally { setSending(false); }
  };
  const addStop = (stop: RouteStop) => {
    const { stops } = plan;
    if (stops.length >= MAX_STOPS) {
      showToast({ key: "route", tone: "warning", title: `Lộ trình có tối đa ${MAX_STOPS} điểm` });
      return;
    }
    const problem = t?.map ? pointProblem(stop, t.map, t.keepoutMap) : null;
    if (problem) {
      showToast({ key: "route", tone: "warning", title: `Chưa thêm ${stop.name}`, detail: problem });
      return;
    }
    if (stops.length && samePoint(stops[stops.length - 1], stop)) return; // Double click.
    changePlan({ ...plan, stops: [...stops, stop] });
  };
  const choose = ({ name, x, y, yaw }: Spot) => {
    if (adding) { addStop({ name, x, y, yaw }); return; }
    if (blocker || busy || running) return;
    setGoal({ x, y, yaw });
    void drive({ x, y, yaw }, name);
  };
  const sendStart = (pose: RobotPose) => {
    if (!canOperate || running || !isPose(pose)) return;
    saveLastPose(pose);
    setStartPose(pose);
    setEditingStart(false);
    void operatorControl.initialPose(pose).then(
      () => showToast({ key: "start-pose", tone: "success", title: "Đã gửi vị trí bắt đầu", detail: "Kiểm tra các điểm LiDAR đã khớp với tường chưa." }),
      (problem) => showToast({ key: "start-pose", tone: "error", title: "Chưa đặt được vị trí bắt đầu", detail: startPoseProblem(problem) }),
    );
  };
  const pick = (picked: { x: number; y: number; yaw?: number }) => {
    if (clickTarget === "start") {
      sendStart({ x: picked.x, y: picked.y, yaw: picked.yaw ?? startPose.yaw });
      setClickTarget("goal");
      return;
    }
    // Without a drag, face the way the robot will arrive.
    const from = adding && !placeDraft && plan.stops.length ? plan.stops[plan.stops.length - 1] : t?.pose;
    const travel = from && Math.hypot(picked.x - from.x, picked.y - from.y) > 0.05
      ? Math.round((Math.atan2(picked.y - from.y, picked.x - from.x) * 180) / Math.PI) : goal?.yaw ?? 0;
    const point = { x: picked.x, y: picked.y, yaw: picked.yaw ?? travel };
    if (placeDraft) setPlaceDraft({ from: "map", point });
    else if (route) return; // The route on screen is the one being driven, not a plan.
    else if (adding) addStop({ ...point, name: `x ${point.x.toFixed(1)}, y ${point.y.toFixed(1)}` });
    else setGoal(point);
  };

  const shownStops = route?.stops ?? (planning ? plan.stops : null);
  const marks = useMemo(() => {
    const stops: MapMark[] = [];
    shownStops?.forEach((stop, i) => {
      const same = stops.find((mark) => mark.x === stop.x && mark.y === stop.y);
      if (same) same.order += `,${i + 1}`;
      else stops.push({ x: stop.x, y: stop.y, name: stop.name, order: `${i + 1}` });
    });
    const named = layers.places ? spots.filter((spot) => !stops.some((stop) => stop.x === spot.x && stop.y === spot.y)) : [];
    return [...named.map(({ x, y, name }): MapMark => ({ x, y, name })), ...stops];
  }, [shownStops, spots, layers.places]);
  const shownGoal = placeDraft?.from === "map" ? placeDraft.point : onRoute ? route.stops[route.index] : planning ? null : goal;

  return (
    <div className="map-layout">
      <div className="map-main">
        <div className="map-toolbar">
          {view === "map" && (
            <div className="choice" role="group" aria-label="Bấm lên bản đồ để">
              <button type="button" aria-pressed={clickTarget === "goal"} disabled={!!route && !placeDraft} onClick={() => setClickTarget("goal")}>
                <Flag size={15} aria-hidden="true" /> {placeDraft ? "Điểm cần lưu" : adding ? "Thêm điểm" : "Đặt mục tiêu"}
              </button>
              <button type="button" aria-pressed={clickTarget === "start"} disabled={!canOperate || running} onClick={() => setClickTarget("start")}>
                <LocateFixed size={15} aria-hidden="true" /> Đặt vị trí bắt đầu
              </button>
            </div>
          )}
          <span className="map-tip">
            {view === "lidar" ? "Khoảng cách LiDAR đo quanh robot."
              : clickTarget === "start" ? "Bấm vào chỗ robot đang đứng, kéo để chỉnh hướng."
              : placeDraft ? "Bấm vào chỗ muốn lưu, kéo để chỉnh hướng."
              : route ? "Các điểm được đánh số theo thứ tự robot đi."
              : adding ? "Bấm vào từng điểm theo thứ tự robot sẽ đi, kéo để chỉnh hướng."
              : "Bấm vào điểm đến, kéo để chỉnh hướng khi tới nơi."}
          </span>
          <div className="map-options">
            {view === "map" && (
              <details className="layer-menu" ref={layerMenu}>
                <summary><Layers size={15} aria-hidden="true" /> Lớp hiển thị</summary>
                <div>
                  {(Object.keys(layerNames) as Layer[]).map((layer) => (
                    <label key={layer}>
                      <input type="checkbox" checked={layers[layer]} onChange={() => setLayers({ ...layers, [layer]: !layers[layer] })} />
                      {layerNames[layer]}
                    </label>
                  ))}
                </div>
              </details>
            )}
            <Button aria-pressed={view === "lidar"} onClick={() => setView(view === "map" ? "lidar" : "map")}>{view === "map" ? "Xem LiDAR" : "Xem bản đồ"}</Button>
            <Button aria-pressed={showCamera} onClick={() => setShowCamera(!showCamera)}>{showCamera ? "Ẩn camera" : "Hiện camera"}</Button>
          </div>
        </div>
        {view === "map" ? (
          <MapViewer goal={shownGoal} marks={marks} showKeepout={layers.keepout} showCostmap={layers.costmap}
            showAiHumans={layers.people} showFusedObjects={layers.objects} onSelectPose={canOperate ? pick : undefined} />
        ) : <LidarView />}
        {view === "map" && (
          <div className="map-key">
            <span><i style={{ background: "#1769e0" }} /> Robot</span>
            <span><i style={{ background: "#9333ea" }} /> Mục tiêu</span>
            <span><i style={{ background: "#ef4444" }} /> LiDAR</span>
            {layers.keepout && <span><i className="hatched" /> Vùng cấm</span>}
            {layers.costmap && <span><i style={{ background: "#0891b2" }} /> Costmap</span>}
            {layers.people && <span><i style={{ background: "#10b981" }} /> Người{t?.aiAvailable ? ` (${t.socialTracks?.length ?? 0})` : " (AI chưa chạy)"}</span>}
            {layers.objects && <span><i style={{ background: "#e11d48" }} /> Vật thể ({t?.fusedObjects?.length ?? 0})</span>}
            {t?.map && <span className="map-size">{(t.map.width * t.map.resolution).toFixed(1)} × {(t.map.height * t.map.resolution).toFixed(1)} m</span>}
          </div>
        )}
        {showCamera && <CameraViewer variant="ai" />}
      </div>
      <aside className="map-panel" aria-label="Điều hướng">
        <section className={running ? "running" : ""}>
          <h2>{route ? (onRoute ? `Đang chạy lộ trình, điểm ${route.index + 1}/${route.stops.length}` : running ? "Đang di chuyển" : "Lộ trình đang tạm dừng") : running ? "Đang di chuyển" : "Điều hướng"}</h2>
          {!running && !route && (
            <div className="choice even" role="group" aria-label="Kiểu điều hướng">
              <button type="button" aria-pressed={!planning} onClick={() => setPlanning(false)}>Một điểm</button>
              <button type="button" aria-pressed={planning} onClick={() => setPlanning(true)}>Nhiều điểm</button>
            </div>
          )}
          {route && (onRoute || !running) ? (
            <RouteProgress route={route} distance={owner === "autonomous" ? nav?.distanceRemaining : null} blocker={blocker}
              onPause={cancelNavigation} onContinue={continueRoute} onDrop={dropRoute} />
          ) : running ? (
            <>
              <p className="map-distance">{nav?.distanceRemaining != null ? <><strong>{nav.distanceRemaining.toFixed(1)}</strong> m nữa tới nơi</> : "Đang tìm đường…"}</p>
              <SocialDecisionLine />
              <Button disabled={owner !== "autonomous"} onClick={cancelNavigation}><X size={16} aria-hidden="true" /> Hủy hành trình</Button>
              {owner !== "autonomous" && <p className="muted small">Do người khác khởi động. Ai cũng bấm STOP được.</p>}
            </>
          ) : planning ? (
            <RoutePlanner draft={plan} onChange={changePlan} blocker={blocker} busy={busy} canOperate={canOperate}
              onStart={() => startRoute(plan.stops, { loop: plan.loop, pauseS: plan.pauseS })} />
          ) : (
            <>
              <PoseFields value={goal ?? { x: NaN, y: NaN, yaw: NaN }} disabled={!canOperate} onChange={setGoal} />
              <Button variant="primary" disabled={!goal || !isPose(goal) || !!blocker || busy} onClick={() => void go()}>
                <Navigation size={16} aria-hidden="true" /> {busy ? "Đang bắt đầu…" : "Đi tới"}
              </Button>
              <p className="muted small" role="status">
                {blocker ?? (!goal ? "Hãy bấm chọn điểm đến trên bản đồ." : owner === "manual" ? "Robot sẽ chuyển từ lái tay sang tự hành." : "Robot bắt đầu chạy khi bạn bấm Đi tới.")}
              </p>
            </>
          )}
        </section>
        <PlacesPanel spots={spots} elsewhere={mapId ? places.filter((place) => place.map !== mapId).length : 0} error={placesError} onRetry={() => void reloadPlaces()}
          canEdit={canOperate} planning={adding} blocker={blocker ?? (busy ? "Đang bắt đầu…" : running ? "Robot đang di chuyển." : null)} onChoose={choose}
          draft={placeDraft} onDraft={(next) => { setPlaceDraft(next); if (next) { setView("map"); setClickTarget("goal"); } }}
          robotPose={nav?.localized && t?.pose ? t.pose : null} map={t?.map} mapId={mapId} keepout={t?.keepoutMap} onChanged={reloadPlaces} />
        <section>
          <h2>Vị trí robot</h2>
          <dl className="position">
            <div><dt>X</dt><dd>{num(t?.pose?.x, 2, "m")}</dd></div>
            <div><dt>Y</dt><dd>{num(t?.pose?.y, 2, "m")}</dd></div>
            <div><dt>Hướng</dt><dd>{num(t?.pose?.yaw, 0, "°")}</dd></div>
          </dl>
          <ul className="checks">
            {([["Đã định vị trên bản đồ", nav?.localized], ["Có bản đồ", !!t?.map], ["Nav2", nav?.nav2]] as const).map(([name, on]) =>
              <li key={name} className={on ? "on" : ""}><i aria-hidden="true" />{name}<span>{on ? "Có" : "Chưa"}</span></li>)}
          </ul>
          <details className="start-pose">
            <summary>Nhập vị trí bắt đầu bằng số</summary>
            <PoseFields value={startPose} disabled={!canOperate || running} onFocus={() => setEditingStart(true)} onBlur={() => setEditingStart(false)}
              onChange={(pose) => { setEditingStart(true); setStartPose(pose); }} />
            <Button disabled={!canOperate || running || !nav?.nav2 || !isPose(startPose)} onClick={() => sendStart(startPose)}>Đặt vị trí bắt đầu</Button>
          </details>
        </section>
      </aside>
    </div>
  );
}
