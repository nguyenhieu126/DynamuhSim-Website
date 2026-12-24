import { Flag, Layers, LocateFixed, Navigation, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useRobot } from "../contexts/RobotContext";
import { MapViewer } from "../components/mapping/MapViewer";
import { LidarView } from "../components/mapping/LidarView";
import { Button, num } from "../components/common/UI";
import { operatorControl } from "../services/control";
import { describeControlProblem, driveBlocker } from "../services/controlMessages";
import { showToast } from "../services/toasts";
import { CameraViewer } from "../components/camera/CameraViewer";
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

const startPoseProblem = (problem: unknown) => {
  const { title, detail, dropped } = describeControlProblem(problem);
  if (dropped) return "Robot chưa trả lời. Hãy thử lại.";
  return title === "Chưa thể tự hành" ? "Hủy hành trình đang chạy và kiểm tra bridge chạy ở chế độ --control." : detail;
};

const layerNames = { keepout: "Vùng cấm", costmap: "Costmap", people: "Người và hướng đi", objects: "Vật thể phát hiện" } as const;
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
  const { telemetry: t, owner, controlState, snapshot, canOperate, navigateTo, cancelNavigation } = useRobot();
  const nav = t?.navigation;
  const [view, setView] = useState<"map" | "lidar">("map");
  const [clickTarget, setClickTarget] = useState<"goal" | "start">("goal");
  const [layers, setLayers] = useState<Record<Layer, boolean>>({ keepout: true, costmap: false, people: true, objects: true });
  const [showCamera, setShowCamera] = useState(false);
  const [goal, setGoal] = useState<RobotPose | null>(null);
  const [startPose, setStartPose] = useState<RobotPose>(loadSavedPose);
  const [editingStart, setEditingStart] = useState(false);
  const [sending, setSending] = useState(false);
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

  const remoteOwner = snapshot?.status.ownership ?? null;
  const running = owner === "autonomous" || remoteOwner === "autonomous";
  const busy = sending || controlState === "acquiring" || controlState === "recovering";
  const blocker = !canOperate ? "Chỉ tài khoản Quản trị viên và Người vận hành được gửi mục tiêu."
    : !snapshot || snapshot.source === "unavailable" ? "Robot không trả lời."
    : !t?.map ? "Chưa nhận được bản đồ từ robot."
    : !nav?.nav2 ? "Nav2 chưa chạy trên robot."
    : !nav.localized || nav.poseAvailable === false ? "Robot chưa biết mình ở đâu. Hãy đặt vị trí bắt đầu trên bản đồ."
    : !snapshot.status.controlVerified ? driveBlocker(snapshot)
    : !owner && remoteOwner ? "Người khác đang điều khiển."
    : null;

  const go = async () => {
    if (!goal || !isPose(goal) || blocker || busy) return;
    setSending(true);
    try { await navigateTo(goal); } finally { setSending(false); }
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
    const travel = t?.pose && Math.hypot(picked.x - t.pose.x, picked.y - t.pose.y) > 0.05
      ? Math.round((Math.atan2(picked.y - t.pose.y, picked.x - t.pose.x) * 180) / Math.PI) : goal?.yaw ?? 0;
    setGoal({ x: picked.x, y: picked.y, yaw: picked.yaw ?? travel });
  };

  return (
    <div className="map-layout">
      <div className="map-main">
        <div className="map-toolbar">
          {view === "map" && (
            <div className="choice" role="group" aria-label="Bấm lên bản đồ để">
              <button type="button" aria-pressed={clickTarget === "goal"} onClick={() => setClickTarget("goal")}>
                <Flag size={15} aria-hidden="true" /> Đặt mục tiêu
              </button>
              <button type="button" aria-pressed={clickTarget === "start"} disabled={!canOperate || running} onClick={() => setClickTarget("start")}>
                <LocateFixed size={15} aria-hidden="true" /> Đặt vị trí bắt đầu
              </button>
            </div>
          )}
          <span className="map-tip">
            {view === "lidar" ? "Khoảng cách LiDAR đo quanh robot."
              : clickTarget === "start" ? "Bấm vào chỗ robot đang đứng, kéo để chỉnh hướng."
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
          <MapViewer goal={goal} showKeepout={layers.keepout} showCostmap={layers.costmap}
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
          <h2>{running ? "Đang di chuyển" : "Đi tới một điểm"}</h2>
          {running ? (
            <>
              <p className="map-distance">{nav?.distanceRemaining != null ? <><strong>{nav.distanceRemaining.toFixed(1)}</strong> m nữa tới nơi</> : "Đang tìm đường…"}</p>
              <Button disabled={owner !== "autonomous"} onClick={cancelNavigation}><X size={16} aria-hidden="true" /> Hủy hành trình</Button>
              {owner !== "autonomous" && <p className="muted small">Do người khác khởi động. Ai cũng bấm STOP được.</p>}
            </>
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
