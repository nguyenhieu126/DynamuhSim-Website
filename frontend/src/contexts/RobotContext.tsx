import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useAuth } from "./AuthContext";
import { ControlError, operatorControl } from "../services/control";
import { describeControlProblem, navigationFailure } from "../services/controlMessages";
import { liveProvider } from "../services/providers";
import { dismissToast, showToast } from "../services/toasts";
import type {
  ChartSample,
  DataMode,
  LinkState,
  Ownership,
  RobotPose,
  RobotState,
  RobotVelocity,
  Snapshot,
} from "../types/robot";

/** idle -> acquiring -> active; a dropped link goes through recovering back to active or idle. */
export type ControlState = "idle" | "acquiring" | "active" | "recovering";

const mode: DataMode = "live";
const TELEMETRY_STALE_MS = 5000;
/** A robot left in manual mode by a tab nobody looks at is handed back after this long. */
const HIDDEN_RELEASE_MS = 120000;
const RECOVERY_DELAYS_MS = [300, 700, 1500, 3000, 4000];
const wait = (ms: number) => new Promise(resolve => window.setTimeout(resolve, ms));

function useRobotStore() {
  const { user, can } = useAuth();
  const canOperate = can("operate_robot");
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [connection, setConnection] = useState<RobotState>("CONNECTING");
  const [link, setLink] = useState<LinkState>("CONNECTING");
  const [error, setError] = useState("");
  const [owner, setOwnerState] = useState<Ownership>(null);
  const [controlState, setControlState] = useState<ControlState>("idle");
  const [recoveryCause, setRecoveryCause] = useState("");
  const [stopPending, setStopPending] = useState(false);
  const [history, setHistory] = useState<ChartSample[]>([]);
  const ownerRef = useRef<Ownership>(null);
  const claimedAt = useRef(0);
  const mismatch = useRef({ count: 0, frame: "" });
  const lastReceipt = useRef(0);
  /** Changes with every operator decision, so an older attempt can never override a newer one. */
  const intent = useRef(0);
  const loseRef = useRef<(problem: unknown) => void>(() => {});

  const setOwner = useCallback((next: Ownership) => {
    ownerRef.current = next;
    setOwnerState(next);
  }, []);

  /** Give up control now. Any running attempt to take it back ends too. */
  const halt = useCallback(() => {
    intent.current++;
    void operatorControl.release();
    setOwner(null);
    setControlState("idle");
  }, [setOwner]);

  const announceEnd = useCallback((result?: string | null) => {
    const text = (result ?? "").toLowerCase();
    if (text.startsWith("cancel")) showToast({ key: "navigation", tone: "info", title: "Đã hủy hành trình" });
    else if (!text || text.startsWith("succeeded")) showToast({ key: "navigation", tone: "success", title: "Robot đã đến mục tiêu" });
    else showToast({ key: "navigation", tone: "error", title: "Robot không tới được mục tiêu", detail: navigationFailure(result) });
  }, []);

  /** One attempt. Resolves to false when the operator changed their mind meanwhile. */
  const acquire = useCallback(async (source: Exclude<Ownership, null>, token: number, resume = false) => {
    const granted = await operatorControl.claim(source, problem => loseRef.current(problem), end => {
      halt();
      announceEnd(end.navigationResult);
    }, resume);
    if (!granted || token !== intent.current) {
      if (granted) void operatorControl.release();
      return false;
    }
    claimedAt.current = Date.now();
    mismatch.current = { count: 0, frame: "" };
    setOwner(source);
    setControlState("active");
    return true;
  }, [announceEnd, halt, setOwner]);

  /** Take manual control back after a hiccup. Speed stays zero until a drive key is pressed again. */
  const recover = useCallback(async (cause: unknown) => {
    const token = intent.current;
    setControlState("recovering");
    const first = describeControlProblem(cause);
    setRecoveryCause(first.dropped ? "Mất kết nối nên robot đã dừng." : first.detail);
    showToast({ key: "control", tone: "warning", title: first.dropped ? first.title : "Robot đã dừng",
      detail: `${first.dropped ? "" : `${first.detail} `}Đang lấy lại quyền lái…` });
    let problem: unknown;
    for (const delay of RECOVERY_DELAYS_MS) {
      await wait(delay);
      if (token !== intent.current) return;
      try {
        if (await acquire("manual", token, true)) {
          showToast({ key: "control", tone: "success", title: "Đã lấy lại quyền lái", detail: "Bấm lại phím lái để chạy tiếp." });
        }
        return;
      } catch (failure) {
        problem = failure;
        if (!describeControlProblem(failure).retry) break;
      }
    }
    if (token !== intent.current) return;
    halt();
    const { title, detail } = describeControlProblem(problem);
    showToast({ key: "control", tone: "error", title, detail: `${detail} Bạn không còn quyền lái.` });
  }, [acquire, halt]);

  const lose = useCallback((problem: unknown) => {
    const source = ownerRef.current;
    if (!source) return;
    halt();
    const { title, detail, retry } = describeControlProblem(problem);
    console.warn("Control ended:", problem);
    if (source === "manual" && retry) { void recover(problem); return; }
    showToast({
      key: source === "autonomous" ? "navigation" : "control", tone: "warning", title,
      detail: source === "autonomous" && retry ? "Robot đã dừng. Bấm Đi tới để tiếp tục." : detail,
    });
  }, [halt, recover]);
  loseRef.current = lose;

  useEffect(() => { halt(); }, [canOperate, user?.id, halt]);
  // The provider unmounts on sign-out: never leave a run behind.
  useEffect(() => () => { intent.current++; void operatorControl.release(); }, []);

  /** Telemetry is only the second opinion on ownership; heartbeats are the first. A single frame
   *  may predate the claim or repeat an old poll, so two new frames have to agree. */
  const checkOwnership = useCallback((next: Snapshot) => {
    const source = ownerRef.current;
    if (!source) return;
    const wrong = !next.status.controlVerified || next.status.ownership !== source;
    if (!wrong) { mismatch.current = { count: 0, frame: "" }; return; }
    const backendClaim = operatorControl.claimedAt();
    const current = backendClaim !== null ? Date.parse(next.timestamp) > backendClaim + 100 : Date.now() - claimedAt.current > 1500;
    if (!current || next.bridge?.link === "DEGRADED" || next.timestamp === mismatch.current.frame) return;
    mismatch.current = { count: mismatch.current.count + 1, frame: next.timestamp };
    if (mismatch.current.count < 2) return;
    if (source === "autonomous" && next.control?.reason?.startsWith("Navigation finished")) {
      halt();
      announceEnd(next.telemetry?.navigation.result);
      return;
    }
    const blocked = Object.entries(next.sensors ?? {})
      .filter(([name, sensor]) => ["diagnostics", "imu", "encoders"].includes(name) && !sensor.valid)
      .map(([name, sensor]) => `${name}: ${sensor.reason}`).join("; ");
    lose(new ControlError(423, blocked ? `Control not ready: ${blocked}` : next.control?.reason ?? ""));
  }, [announceEnd, halt, lose]);

  const stopMove = useCallback(() => {
    if (ownerRef.current !== "manual") return;
    void operatorControl.stopMotion().catch(problem => loseRef.current(problem));
  }, []);

  useEffect(() => {
    setConnection("CONNECTING");
    const dispose = liveProvider.subscribe(
      (next) => {
        lastReceipt.current = Date.now();
        setSnapshot(next);
        setError(next.bridge?.error || "");
        setConnection(next.status.state);
        checkOwnership(next);
        if (next.source === "unavailable") setHistory([]);
        const t = next.telemetry;
        if (t)
          setHistory((old) =>
            [
              ...old,
              {
                time: new Date(next.timestamp).toLocaleTimeString("en-GB"),
                ax: t.imu?.acceleration[0] ?? null,
                ay: t.imu?.acceleration[1] ?? null,
                az: t.imu?.acceleration[2] ?? null,
                wx: t.imu?.angular[0] ?? null,
                wy: t.imu?.angular[1] ?? null,
                wz: t.imu?.angular[2] ?? null,
                FL: t.wheels.find(w => w.wheel === "FL")?.rpm ?? null,
                FR: t.wheels.find(w => w.wheel === "FR")?.rpm ?? null,
                RL: t.wheels.find(w => w.wheel === "RL")?.rpm ?? null,
                RR: t.wheels.find(w => w.wheel === "RR")?.rpm ?? null,
                cmdVx: t.commanded?.vx ?? null,
                fbVx: t.velocity?.vx ?? null,
                cmdVy: t.commanded?.vy ?? null,
                fbVy: t.velocity?.vy ?? null,
                cmdWz: t.commanded?.wz ?? null,
                fbWz: t.velocity?.wz ?? null,
              },
            ].slice(-300),
          );
      },
      (message) => {
        // The display link and the control link are separate. Stop moving without a picture of the
        // robot, but keep control: heartbeats report on their own when it is really gone.
        stopMove();
        setError(message);
        if (!lastReceipt.current) setConnection("OFFLINE");
      },
      setLink,
    );
    const freshness = window.setInterval(() => {
      if (lastReceipt.current && Date.now() - lastReceipt.current > TELEMETRY_STALE_MS) {
        lastReceipt.current = 0;
        loseRef.current(new ControlError(503));
        setSnapshot(null);
        setHistory([]);
        setConnection("OFFLINE");
        setLink("OFFLINE");
      }
    }, 1000);
    return () => {
      dispose();
      window.clearInterval(freshness);
    };
  }, [checkOwnership, stopMove]);

  useEffect(() => {
    let hiddenTimer: number | undefined;
    // Leaving the window stops the robot; it no longer costs you control.
    const visibility = () => {
      window.clearTimeout(hiddenTimer);
      if (!document.hidden) return;
      stopMove();
      hiddenTimer = window.setTimeout(() => {
        if (ownerRef.current !== "manual") return;
        halt();
        showToast({ key: "control", tone: "info", title: "Đã trả quyền lái", detail: "Trang này chạy nền quá 2 phút." });
      }, HIDDEN_RELEASE_MS);
    };
    window.addEventListener("blur", stopMove);
    window.addEventListener("pagehide", halt);
    document.addEventListener("visibilitychange", visibility);
    return () => {
      window.clearTimeout(hiddenTimer);
      window.removeEventListener("blur", stopMove);
      window.removeEventListener("pagehide", halt);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [halt, stopMove]);

  const move = useCallback((velocity: RobotVelocity) => {
    if (!canOperate || ownerRef.current !== "manual" || document.hidden) return;
    void operatorControl.move(velocity).catch(problem => loseRef.current(problem));
  }, [canOperate]);

  const takeControl = useCallback(async (source: Exclude<Ownership, null>) => {
    if (!canOperate) return false;
    halt();
    const token = intent.current;
    setControlState("acquiring");
    try {
      const granted = await acquire(source, token);
      if (granted) dismissToast("control");
      return granted;
    } catch (problem) {
      if (token !== intent.current) return false;
      halt();
      console.warn("Control refused:", problem);
      const { title, detail, retry, dropped } = describeControlProblem(problem);
      showToast({
        key: "control", tone: "warning",
        title: dropped ? "Chưa nhận được quyền điều khiển" : title,
        detail: dropped ? "Máy chủ hoặc robot chưa trả lời. Hãy thử lại." : detail,
        action: retry ? { label: "Thử lại", run: () => void takeControlRef.current(source) } : undefined,
      });
      return false;
    }
  }, [acquire, canOperate, halt]);
  const takeControlRef = useRef(takeControl);
  takeControlRef.current = takeControl;

  const releaseControl = useCallback(() => {
    halt();
    dismissToast("control");
  }, [halt]);

  /** One action: take autonomous control when needed, then send the goal. */
  const navigateTo = useCallback(async (goal: RobotPose) => {
    if (ownerRef.current !== "autonomous" && !(await takeControlRef.current("autonomous"))) return false;
    const token = intent.current;
    try {
      await operatorControl.goal(goal);
      showToast({ key: "navigation", tone: "info", title: "Đã gửi mục tiêu", detail: `x ${goal.x.toFixed(2)} m, y ${goal.y.toFixed(2)} m` });
      return true;
    } catch (problem) {
      if (token !== intent.current) return false; // Already ended and announced.
      halt();
      const { title, detail, dropped } = describeControlProblem(problem);
      showToast({ key: "navigation", tone: "error", title: dropped ? "Chưa gửi được mục tiêu" : title, detail });
      return false;
    }
  }, [halt]);

  /** Releasing control is a STOP on the robot, so this works even when navigation itself is broken. */
  const cancelNavigation = useCallback(() => {
    if (ownerRef.current !== "autonomous") return;
    halt();
    showToast({ key: "navigation", tone: "info", title: "Đã hủy hành trình" });
  }, [halt]);

  const requestStop = useCallback(async () => {
    halt();
    setStopPending(true);
    try {
      const result = await liveProvider.requestStop();
      if (result.delivered === false) throw new Error(result.message);
      showToast({ key: "stop", tone: "info", title: "Đã gửi STOP tới robot", detail: "Nếu robot vẫn chạy, hãy dùng nút dừng khẩn cấp trên robot." });
    } catch {
      setConnection("FAULT");
      showToast({
        key: "stop", tone: "error", sticky: true, title: "STOP không tới được robot",
        detail: "Hãy dùng ngay nút dừng khẩn cấp trên robot.",
        action: { label: "Gửi lại STOP", run: () => void requestStopRef.current() },
      });
    } finally {
      setStopPending(false);
    }
  }, [halt]);
  const requestStopRef = useRef(requestStop);
  requestStopRef.current = requestStop;

  return {
    canOperate,
    mode: mode as DataMode,
    snapshot,
    telemetry: snapshot?.telemetry ?? null,
    connection,
    /** Data-path health, independent from robot state: DEGRADED shows last data with its age. */
    link,
    dataAgeMs: snapshot?.bridge?.lastContactAgeMs ?? null,
    error,
    owner,
    controlState,
    /** Why control is being taken back right now, in one sentence. */
    recoveryCause,
    takeControl,
    releaseControl,
    navigateTo,
    cancelNavigation,
    move,
    stopMove,
    requestStop,
    stopPending,
    history,
  };
}
type RobotContextValue = ReturnType<typeof useRobotStore>;
const RobotContext = createContext<RobotContextValue | null>(null);
export function RobotProvider({ children }: { children: ReactNode }) {
  const value = useRobotStore();
  return (
    <RobotContext.Provider value={value}>{children}</RobotContext.Provider>
  );
}
export function useRobot() {
  const value = useContext(RobotContext);
  if (!value) throw new Error("RobotProvider missing");
  return value;
}
