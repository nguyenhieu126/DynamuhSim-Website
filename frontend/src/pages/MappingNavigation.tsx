import {
  Compass,
  Flag,
  Layers,
  LocateFixed,
  Map,
  Play,
  Save,
  Upload,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { useRobot } from "../contexts/RobotContext";
import { MapViewer } from "../components/mapping/MapViewer";
import { LidarView } from "../components/mapping/LidarView";
import { Badge, Button, Card, Notice, num } from "../components/common/UI";
import { operatorControl } from "../services/control";
import { CameraViewer } from "../components/camera/CameraViewer";
import { RoomRecognitionPanel } from "../components/room/RoomRecognition";
import type { RobotPose } from "../types/robot";
const LAST_POSE_KEY = "pbl6-last-robot-pose";
const loadSavedPose = (): RobotPose => {
  try {
    const raw = localStorage.getItem(LAST_POSE_KEY);
    if (!raw) return { x: 0.0, y: 0.0, yaw: 0 };
    const v = JSON.parse(raw);
    if ([v?.x, v?.y, v?.yaw].every(Number.isFinite)) {
      return {
        x: Number(Number(v.x).toFixed(2)),
        y: Number(Number(v.y).toFixed(2)),
        yaw: Number(Number(v.yaw).toFixed(0)),
      };
    }
  } catch {
    // ignore storage failures
  }
  return { x: 0.0, y: 0.0, yaw: 0 };
};
const saveLastPose = (p: RobotPose) => {
  if (![p.x, p.y, p.yaw].every(Number.isFinite)) return;
  try {
    localStorage.setItem(
      LAST_POSE_KEY,
      JSON.stringify({
        x: Number(p.x.toFixed(2)),
        y: Number(p.y.toFixed(2)),
        yaw: Number(p.yaw.toFixed(0)),
      }),
    );
  } catch {
    // ignore storage failures
  }
};

export default function MappingNavigation() {
  const { mode, telemetry: t, owner, selectedDriveMode, claim, snapshot, canOperate } = useRobot();
  const [view, setView] = useState("map");
  const [clickTarget, setClickTarget] = useState<"goal" | "initialpose">("goal");
  const [showKeepout, setShowKeepout] = useState(true);
  const [showCostmap, setShowCostmap] = useState(false);
  const [showAiHumans, setShowAiHumans] = useState(true);
  const [showFusedObjects, setShowFusedObjects] = useState(true);
  const [showCamera, setShowCamera] = useState(false);
  const [dismissedResult, setDismissedResult] = useState<string | null>(null);
  const navResult = mode === "live" ? (t?.navigation.result ?? null) : null;
  const navResultTone = navResult
    ? navResult.toLowerCase().startsWith("succeeded")
      ? "ok"
      : navResult.toLowerCase().startsWith("canceled")
        ? "warn"
        : "fail"
    : null;
  useEffect(() => {
    if (navResult && navResult !== dismissedResult) {
      setDismissedResult(null);
    }
  }, [navResult]);
  const [goal, setGoal] = useState<RobotPose>({ x: 1.0, y: 0.0, yaw: 0 });
  const [initialPose, setInitialPose] = useState<RobotPose>(loadSavedPose);
  const [editingInit, setEditingInit] = useState(false);
  const [staged, setStaged] = useState<RobotPose | null>(null);
  const [feedback, setFeedback] = useState("");
  useEffect(() => {
    if (mode !== "live" || !t?.pose || !t.navigation.localized) return;
    const live: RobotPose = {
      x: Number(t.pose.x.toFixed(2)),
      y: Number(t.pose.y.toFixed(2)),
      yaw: Number(t.pose.yaw.toFixed(0)),
    };
    saveLastPose(live);
    if (!editingInit) setInitialPose(live);
  }, [mode, t?.pose?.x, t?.pose?.y, t?.pose?.yaw, t?.navigation.localized, editingInit]);
  useEffect(() => {
    if (!canOperate || mode !== "demo" || owner !== "autonomous") setStaged(null);
  }, [mode, owner, canOperate]);
  const canEditGoal = canOperate && selectedDriveMode === "autonomous" && owner === "autonomous" &&
    (mode === "demo" || (snapshot?.status.ownership === "autonomous" && t?.navigation.goalSubmissionEnabled === true));
  const start = () => {
    if (!canOperate) return;
    if (mode === "live") {
      if (!canEditGoal) return;
      void operatorControl.goal(goal).then(result=>setFeedback(result.message)).catch(e=>setFeedback(String(e)));
      return;
    }
    if (owner === "manual") return;
    if (
      ![goal.x, goal.y, goal.yaw].every(Number.isFinite) ||
      Math.abs(goal.x) > 20 ||
      Math.abs(goal.y) > 20 ||
      Math.abs(goal.yaw) > 180
    ) {
      setFeedback("Goal must be within ±20 m and yaw within ±180°.");
      return;
    }
    claim("autonomous");
    setStaged({ ...goal });
    setFeedback(
      "DEMO goal staged locally. The map shows an illustrative path; no Nav2 goal was sent.",
    );
  };
  const cancel = () => {
    if (!canOperate) return;
    if (mode === "live" && !canEditGoal) return;
    if (mode === "live") { void operatorControl.cancelGoal().then(r=>setFeedback(r.message)).catch(e=>setFeedback(String(e))); setStaged(null); void claim(null); return; }
    setStaged(null);
    claim(null);
    setFeedback("Demo goal canceled. No hardware command sent.");
  };
  const save = () => {
    if (!canOperate || mode !== "demo") return;
    try {
      localStorage.setItem(
        "pbl6-demo-map",
        JSON.stringify({ version: 1, name: "lab_map.demo", goal }),
      );
      setFeedback(
        "Demo map selection and goal saved in this browser. No ROS map was saved.",
      );
    } catch {
      setFeedback("Unable to save: browser storage unavailable.");
    }
  };
  const load = () => {
    if (!canOperate || mode !== "demo") return;
    try {
      const raw = localStorage.getItem("pbl6-demo-map");
      if (!raw) throw new Error("No saved demo map in this browser.");
      const v = JSON.parse(raw);
      if (
        v.version !== 1 ||
        ![v.goal?.x, v.goal?.y, v.goal?.yaw].every(Number.isFinite) ||
        Math.abs(v.goal.x) > 20 ||
        Math.abs(v.goal.y) > 20 ||
        Math.abs(v.goal.yaw) > 180
      )
        throw new Error("Invalid demo map settings.");
      setGoal(v.goal);
      setFeedback("Demo map selection loaded locally.");
    } catch (e) {
      setFeedback(e instanceof Error ? e.message : "Unable to load map.");
    }
  };
  return (
    <div className="page-stack">
      <div className="page-heading">
        <Map />
        <div>
          <h1>Mapping & Navigation</h1>
          <p>
            2D SLAM map, robot localization and autonomous navigation (ROS 2
            Nav2)
          </p>
        </div>
        <Badge tone="neutral">
          Nav2 {t?.navigation.nav2 ? "confirmed" : "unavailable"}
        </Badge>
      </div>
      {!canOperate && <Notice>An Admin or Operator role is required to change maps or navigation goals.</Notice>}
      <div className="grid mapping-grid">
        <div className="page-stack">
          <Card
            title="2D Map (SLAM)"
            icon={Map}
            action={
              <>
                <div className="segmented">
                  <button
                    className={view === "map" ? "active" : ""}
                    onClick={() => setView("map")}
                  >
                    2D Map
                  </button>
                  <button
                    className={view === "lidar" ? "active" : ""}
                    onClick={() => setView("lidar")}
                  >
                    LiDAR View
                  </button>
                </div>
                {mode === "live" && view === "map" && (
                  <div className="segmented">
                    <button
                      className={clickTarget === "goal" ? "active" : ""}
                      onClick={() => setClickTarget("goal")}
                    >
                      Click: Goal
                    </button>
                    <button
                      className={clickTarget === "initialpose" ? "active" : ""}
                      onClick={() => setClickTarget("initialpose")}
                    >
                      Click: Initial Pose
                    </button>
                  </div>
                )}
                {mode === "live" && view === "map" && (
                  <div className="segmented">
                    <button
                      className={showKeepout ? "active" : ""}
                      onClick={() => setShowKeepout((v) => !v)}
                      title="Toggle Keepout Mask overlay"
                    >
                      Keepout
                    </button>
                    <button
                      className={showCostmap ? "active" : ""}
                      onClick={() => setShowCostmap((v) => !v)}
                      title="Toggle Nav2 Global Costmap overlay"
                    >
                      Costmap
                    </button>
                    <button
                      className={showAiHumans ? "active" : ""}
                      onClick={() => setShowAiHumans((v) => !v)}
                      title="Toggle AI Human Detection & Social-STGCNN trajectory"
                    >
                      AI Humans{t?.socialTracks?.length ? ` (${t.socialTracks.length})` : ""}
                    </button>
                    <button
                      className={showFusedObjects ? "active" : ""}
                      onClick={() => setShowFusedObjects((v) => !v)}
                      title="Toggle E09.4 LiDAR + RGB-D Fused Static/Dynamic Objects"
                    >
                      Fused{t?.fusedObjects?.length ? ` (${t.fusedObjects.length})` : ""}
                    </button>
                    <button
                      className={showCamera ? "active" : ""}
                      onClick={() => setShowCamera((v) => !v)}
                      title="Toggle Live Camera (with YOLO bounding boxes) in this tab"
                    >
                      Camera
                    </button>
                  </div>
                )}
                <Badge>{mode === "demo" ? "lab_map.demo" : t?.map ? "ROS map" : "No map"}</Badge>
              </>
            }
          >
            {navResult && navResult !== dismissedResult && navResultTone && (
              <div className={`nav-result-banner nav-result-banner--${navResultTone}`} role="status">
                <span>
                  {navResultTone === "ok"
                    ? `Navigation SUCCEEDED · ${navResult} — Final camera snapshot sent to server.`
                    : navResultTone === "warn"
                      ? `Navigation CANCELED · ${navResult}`
                      : `Navigation FAILED · ${navResult} — Final camera snapshot sent to server.`}
                </span>
                <button
                  type="button"
                  onClick={() => setDismissedResult(navResult)}
                  style={{ background: "transparent", border: "none", color: "inherit", cursor: "pointer", fontWeight: 700 }}
                  aria-label="Dismiss result banner"
                >
                  ✕
                </button>
              </div>
            )}
            {view === "map" ? (
              <MapViewer
                goal={mode === "live" ? goal : null}
                initialPose={null}
                showKeepout={showKeepout}
                showCostmap={showCostmap}
                showAiHumans={showAiHumans}
                showFusedObjects={showFusedObjects}
                onSelectPose={
                  mode === "live"
                    ? (picked) => {
                        if (clickTarget === "initialpose") {
                          const next = { x: picked.x, y: picked.y, yaw: picked.yaw ?? initialPose.yaw };
                          setInitialPose(next);
                          saveLastPose(next);
                          setEditingInit(false);
                          if (canOperate && owner !== "autonomous") {
                            setFeedback(`Sending Initial Pose (${next.x}, ${next.y}, ${next.yaw}°)...`);
                            void operatorControl
                              .initialPose(next)
                              .then((r) => setFeedback(r.message))
                              .catch((e) => setFeedback(String(e)));
                          } else {
                            setFeedback(`Initial pose selected: (${next.x}, ${next.y}, ${next.yaw}°).`);
                          }
                        } else {
                          const autoYaw = t?.pose && Math.hypot(picked.x - t.pose.x, picked.y - t.pose.y) > 0.05
                            ? Number(((Math.atan2(picked.y - t.pose.y, picked.x - t.pose.x) * 180) / Math.PI).toFixed(0))
                            : goal.yaw;
                          const next = { x: picked.x, y: picked.y, yaw: picked.yaw ?? autoYaw };
                          setGoal(next);
                          setFeedback(`Goal selected: (${next.x}, ${next.y}, ${next.yaw}°). Click "Send verified goal" after acquiring Autonomous.`);
                        }
                      }
                    : undefined
                }
              />
            ) : <LidarView />}
            <div className="map-legend">
              <span>□ Free space</span>
              <span>■ Occupied wall</span>
              <span>▧ Unknown</span>
              <span className="red-text">• LiDAR points</span>
              <span className="blue-text">▲ Robot pose</span>
              {mode === "live" && showKeepout && <span style={{ color: "#dc2626" }}>▧ Keepout</span>}
              {mode === "live" && showCostmap && <span style={{ color: "#0891b2" }}>■ Inscribed</span>}
              {mode === "live" && showCostmap && <span style={{ color: "#c026d3" }}>■ Lethal</span>}
              {mode === "live" && showAiHumans && (
                <span style={{ color: "#059669" }}>
                  ● AI {t?.aiAvailable ? `LIVE (${t.socialTracks?.length ?? 0} in FOV)` : "OFF"}
                </span>
              )}
              {mode === "live" && showAiHumans && <span style={{ color: "#ea580c" }}>➔ AI Forecast</span>}
              {mode === "live" && showFusedObjects && <span style={{ color: "#0284c7" }}>◌ Static Obj</span>}
              {mode === "live" && showFusedObjects && <span style={{ color: "#e11d48" }}>● Dynamic Obj</span>}
              {mode === "live" && <span>➔ Purple: Goal · Scroll to zoom · Right-drag or Hand to pan</span>}
              {mode === "demo" && <span className="green-text">━ Trajectory</span>}
              {mode === "demo" && <span className="blue-text">┄ Planned path · ◉ Goal</span>}
            </div>
            {feedback && <Notice>{feedback}</Notice>}
          </Card>
          {showCamera && <CameraViewer variant="ai" />}
          <div className="card map-status">
            <div>
              <Layers />{" "}
              <span>
                Map Info
                <b>
                  {mode === "demo"
                    ? "384 × 384 @ 0.05 m/cell · demo"
                    : t?.map ? `${t.map.width} × ${t.map.height} @ ${t.map.resolution} m/cell · ${t.map.frame}` : "N/A · no occupancy grid received"}
                </b>
              </span>
            </div>
            {[
              ["Mapping (SLAM)", t?.navigation.mapping],
              ["Localization", t?.navigation.localized],
              ["Navigation (Nav2)", t?.navigation.nav2],
            ].map(([name, on]) => (
              <div key={String(name)}>
                <Compass />
                <span>
                  {name}
                  <b>{on ? "Backend confirmed" : "Unavailable"}</b>
                </span>
              </div>
            ))}
          </div>
        </div>
        <div className="page-stack">
          <Card title="Robot Pose (map frame)" icon={LocateFixed}>
            <div className="grid grid-three pose-tiles">
              {(["x", "y", "yaw"] as const).map((k, i) => (
                <div key={k}>
                  <span>{["X (m)", "Y (m)", "Yaw (°)"][i]}</span>
                  <strong className="mono">
                    {num(t?.pose?.[k], i === 2 ? 1 : 3)}
                  </strong>
                </div>
              ))}
            </div>
          </Card>
          <Card
            title="Navigation Status"
            icon={Compass}
            action={
              <Badge tone={staged ? "purple" : "neutral"}>
                {staged ? "Demo goal staged" : mode === "demo" ? "Idle / unavailable" : t?.navigation.status ?? "Unavailable"}
              </Badge>
            }
          >
            <ol className="nav-steps">
              <li className={staged ? "done" : ""}>
                Goal {staged ? "staged locally" : "not requested"}
              </li>
              <li>Path planner · {t?.navigation.plannedPath?.length ? "observed path" : "unavailable"}</li>
              <li>Nav2 execution · {mode === "live" ? t?.navigation.status ?? "unavailable" : "unavailable"}</li>
              <li>Goal reached · not confirmed</li>
            </ol>
            {mode === "live" && <p className="small muted">Map TF pose: {t?.navigation.poseAvailable ? "available" : "N/A"} · Localization: {t?.navigation.localized ? "AMCL covariance accepted" : "unverified"} · Active goal: {t?.navigation.activeGoalId ?? "N/A"} · Cancellation: {t?.navigation.cancellation ?? "N/A"}. Distance remaining: {num(t?.navigation.distanceRemaining, 2, "m")} · Result: {t?.navigation.result ?? "N/A"}. {t?.navigation.goalSubmissionEnabled ? "Operator goal gate ready" : "Goal submission locked"}.</p>}
            {staged && (
              <p className="mono small">
                Demo goal: ({staged.x}, {staged.y}, {staged.yaw}°)
              </p>
            )}
          </Card>
          {mode === "live" && (
            <Card title="Initial Pose (AMCL 2D Estimate)" icon={LocateFixed}>
              <div className="grid grid-three">
                {(["x", "y", "yaw"] as const).map((k, i) => (
                  <label key={k} className="field">
                    {["X (m)", "Y (m)", "Yaw (°)"][i]}
                    <input
                      type="number"
                      step="0.1"
                      min={i === 2 ? -180 : -20}
                      max={i === 2 ? 180 : 20}
                      value={initialPose[k]}
                      onFocus={() => setEditingInit(true)}
                      onBlur={() => setEditingInit(false)}
                      onChange={(e) => {
                        setEditingInit(true);
                        setInitialPose({ ...initialPose, [k]: e.target.valueAsNumber });
                      }}
                      disabled={!canOperate || owner === "autonomous"}
                    />
                  </label>
                ))}
              </div>
              <div className="button-row">
                <Button
                  disabled={!canOperate || owner === "autonomous" || !t?.navigation.nav2}
                  onClick={() => {
                    saveLastPose(initialPose);
                    setEditingInit(false);
                    void operatorControl
                      .initialPose(initialPose)
                      .then((r) => setFeedback(r.message))
                      .catch((e) => setFeedback(String(e)));
                  }}
                >
                  <LocateFixed size={16} />
                  Set Initial Pose
                </Button>
              </div>
            </Card>
          )}
          <Card title="Goal (NavigateToPose)" icon={Flag}>
            <div className="grid grid-three">
              {(["x", "y", "yaw"] as const).map((k, i) => (
                <label key={k} className="field">
                  {["X (m)", "Y (m)", "Yaw (°)"][i]}
                  <input
                    type="number"
                    step="0.1"
                    min={i === 2 ? -180 : -20}
                    max={i === 2 ? 180 : 20}
                    value={goal[k]}
                    onChange={(e) =>
                      setGoal({ ...goal, [k]: e.target.valueAsNumber })
                    }
                    disabled={!canEditGoal}
                  />
                </label>
              ))}
            </div>
            {mode === "live" && <Button disabled={!canOperate || selectedDriveMode !== "autonomous" || owner !== null || snapshot?.status.ownership === "manual"} onClick={()=>void claim("autonomous")}>Acquire autonomous control</Button>}
            <div className="button-row">
              <Button
                variant="primary"
                disabled={!canEditGoal}
                onClick={start}
              >
                <Play size={16} />
                {mode === "demo" ? "Preview Goal" : "Send verified goal"}
              </Button>
              <Button disabled={!canOperate || (mode === "demo" ? !staged : !canEditGoal)} onClick={cancel}>
                <X size={16} />
                Cancel Goal
              </Button>
            </div>
            {owner === "manual" && (
              <Notice>
                Release manual ownership before staging an autonomous demo goal.
              </Notice>
            )}
          </Card>
          <RoomRecognitionPanel />
          <Card title="Map Management" icon={Layers}>
            <div className="button-row">
              <Button
                variant="primary"
                disabled={!canOperate || mode !== "demo"}
                onClick={save}
              >
                <Save size={16} />
                Save Map
              </Button>
              <Button disabled={!canOperate || mode !== "demo"} onClick={load}>
                <Upload size={16} />
                Load Map
              </Button>
            </div>
            <p className="muted small">
              Demo map settings are stored in this browser. ROS map export and
              import await a verified adapter.
            </p>
          </Card>
          {feedback && <Notice>{feedback}</Notice>}
        </div>
      </div>
    </div>
  );
}
