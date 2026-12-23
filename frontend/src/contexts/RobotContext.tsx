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
import { operatorControl } from "../services/control";
import { demoProvider, liveProvider } from "../services/providers";
import type {
  ChartSample,
  DataMode,
  LinkState,
  Ownership,
  RobotState,
  RobotVelocity,
  Snapshot,
} from "../types/robot";

const zero: RobotVelocity = { vx: 0, vy: 0, wz: 0 };
function useRobotStore() {
  const { user, can } = useAuth();
  const canOperate = can("operate_robot");
  const [mode, setModeState] = useState<DataMode>("live");
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [connection, setConnection] = useState<RobotState>("CONNECTING");
  const [link, setLink] = useState<LinkState>("CONNECTING");
  const [error, setError] = useState("");
  const [controlError, setControlError] = useState("");
  const [owner, setOwner] = useState<Ownership>(null);
  const [selectedDriveMode, setSelectedDriveMode] = useState<Ownership>(null);
  const [authenticated, setAuthenticated] = useState(false);
  const modeRef = useRef(mode);
  modeRef.current = mode;
  const claimAt = useRef(0);
  const claimGeneration = useRef(0);
  const claimPending = useRef(false);
  const [claimInProgress, setClaimInProgress] = useState(false);
  const ownerRef = useRef(owner);
  ownerRef.current = owner;
  const [command, setCommand] = useState(zero);
  const commandRef = useRef(zero);
  const [stopMessage, setStopMessage] = useState("");
  const [stopPending, setStopPending] = useState(false);
  const [history, setHistory] = useState<ChartSample[]>([]);
  const lastReceipt = useRef(0);
  const lastHeartbeat = useRef(0);
  const halt = useCallback(() => {
    claimGeneration.current++;
    operatorControl.release();
    if (modeRef.current === "live") setOwner(null);
    commandRef.current = zero;
    setCommand(zero);
  }, []);
  const showNavigationEnd = useCallback((result?: string | null) => {
    if (result && !result.toLowerCase().startsWith("succeeded")) {
      setControlError(`Navigation ended: ${result}`);
      return;
    }
    setControlError("");
    setStopMessage(result
      ? "Goal reached. Re-acquire Autonomous to send another goal."
      : "Autonomous run ended; re-acquire Autonomous to send another goal.");
  }, []);
  const stopMove = useCallback(() => {
    commandRef.current = zero;
    setCommand(zero);
    if (modeRef.current === "live" && ownerRef.current === "manual") {
      void operatorControl.stopMotion().catch((e) => {
        halt();
        if (String(e).includes("401")) setAuthenticated(false);
        setControlError(String(e));
      });
    }
  }, []);
  useEffect(() => {
    halt();
    setOwner(null);
    setSelectedDriveMode(null);
    setAuthenticated(false);
    setControlError("");
  }, [canOperate, user?.id, halt]);
  const setMode = useCallback(
    (m: DataMode) => {
      if (m !== "live") return;
      halt();
      setOwner(null);
      setSnapshot(null);
      setHistory([]);
      setConnection("CONNECTING");
      setError("");
      setControlError("");
      setStopMessage("");
      setModeState(m);
    },
    [halt],
  );
  useEffect(() => {
    setConnection("CONNECTING");
    const provider = mode === "demo" ? demoProvider : liveProvider;
    const dispose = provider.subscribe(
      (data) => {
        lastReceipt.current = Date.now();
        let next = data;
        if (mode === "demo" && next.telemetry) {
          const v = commandRef.current;
          // Mecanum inverse kinematics: r=0.048 m, half-length + half-width=0.31 m.
          const { vx, vy, wz } = v;
          const speeds = [
            vx - vy - 0.31 * wz,
            vx + vy + 0.31 * wz,
            vx + vy - 0.31 * wz,
            vx - vy + 0.31 * wz,
          ];
          next = {
            ...next,
            status: { ...next.status, moving: !!(vx || vy || wz) },
            telemetry: {
              ...next.telemetry,
              velocity: v,
              commanded: v,
              wheels: next.telemetry.wheels.map((w, i) => ({
                ...w,
                velocity: speeds[i],
                rpm: ((speeds[i] / 0.048) * 60) / (2 * Math.PI),
              })),
            },
          };
        }
        setSnapshot(next);
        setError(next.bridge?.error || "");
        setConnection(mode === "demo" ? "DEMO" : next.status.state);
        if (mode === "live" && ownerRef.current && (!next.status.controlVerified || (next.status.ownership !== ownerRef.current && Date.now()-claimAt.current > 500))) {
          const failures = Object.entries(next.sensors ?? {})
            .filter(([name, sensor]) => ["diagnostics", "imu", "encoders"].includes(name) && !sensor.valid)
            .map(([name, sensor]) => `${name}: ${sensor.reason}`);
          const reason = failures.join("; ") || next.bridge?.error || next.control?.reason || "Control ownership lost.";
          if (ownerRef.current === "autonomous" && !failures.length && next.control?.reason?.startsWith("Navigation finished")) {
            showNavigationEnd(next.telemetry?.navigation.result);
          } else {
            setControlError(reason);
          }
          halt();
        }
        if (next.source === "unavailable") {
          halt();
          setOwner(null);
          setHistory([]);
        }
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
        halt();
        setOwner(null);
        setError(message);
        setSnapshot(null);
        setHistory([]);
        setConnection("OFFLINE");
      },
      setLink,
    );
    const freshness = window.setInterval(() => {
      if (
        mode === "live" &&
        lastReceipt.current &&
        Date.now() - lastReceipt.current > 5000
      ) {
        halt();
        setOwner(null);
        setSnapshot(null);
        setHistory([]);
        setConnection("OFFLINE");
        setLink("OFFLINE");
        setError("Telemetry stale (>5 s). Live values unavailable.");
      }
    }, 1000);
    return () => {
      dispose();
      window.clearInterval(freshness);
    };
  }, [mode, halt, showNavigationEnd]);
  useEffect(() => {
    const haltManualOnly = () => {
      if (ownerRef.current === "manual") halt();
    };
    const stopOnHidden = () => {
      if (document.hidden && ownerRef.current === "manual") halt();
    };
    window.addEventListener("blur", haltManualOnly);
    window.addEventListener("pagehide", halt);
    document.addEventListener("visibilitychange", stopOnHidden);
    const watchdog = window.setInterval(() => {
      if (modeRef.current === "demo" && Date.now() - lastHeartbeat.current > 500) halt();
    }, 100);
    return () => {
      window.removeEventListener("blur", haltManualOnly);
      window.removeEventListener("pagehide", halt);
      document.removeEventListener("visibilitychange", stopOnHidden);
      window.clearInterval(watchdog);
    };
  }, [halt]);
  const move = (velocity: RobotVelocity) => {
    if (!canOperate) return;
    if (owner !== "manual" || document.hidden) return;
    if (mode === "live") {
      if (!authenticated || !snapshot?.status.controlVerified) return;
      lastHeartbeat.current = Date.now();
      setStopMessage((prev) => (prev ? "" : prev));
      void operatorControl.move(velocity).catch(e => { halt(); if (String(e).includes("401")) setAuthenticated(false); setControlError(String(e)); });
      return;
    }
    lastHeartbeat.current = Date.now();
    setStopMessage((prev) => (prev ? "" : prev));
    commandRef.current = velocity;
    setCommand(velocity);
  };
  const selectDriveMode = (next: Exclude<Ownership, null>) => {
    if (!canOperate || next === selectedDriveMode) return;
    halt();
    setControlError("");
    setStopMessage("");
    setSelectedDriveMode(next);
  };
  const claim = async (next: Ownership) => {
    if (next && next !== selectedDriveMode) return;
    if (claimPending.current) return;
    halt();
    setStopMessage("");
    if (!canOperate) { setOwner(null); return; }
    if (mode === "demo") { setOwner(next); return; }
    if (!next) return;
    const generation = claimGeneration.current;
    claimPending.current = true;
    setClaimInProgress(true);
    try {
      if (!authenticated) await operatorControl.authenticate();
      if (generation !== claimGeneration.current) return;
      setAuthenticated(true);
      setControlError("");
      if (await operatorControl.claim(next, error => {
        halt();
        const msg = String(error);
        if (msg.includes("401")) setAuthenticated(false);
        setControlError(msg);
      }, end => {
        halt();
        showNavigationEnd(end.navigationResult);
      })) {
        if (generation !== claimGeneration.current) { operatorControl.release(); return; }
        claimAt.current=Date.now(); setOwner(next);
      }
    } catch (e) {
      setAuthenticated(false); setControlError(String(e));
    } finally {
      claimPending.current = false;
      setClaimInProgress(false);
    }
  };
  const requestStop = async () => {
    halt();
    setOwner(null);
    setSelectedDriveMode(null);
    setStopPending(true);
    setStopMessage("STOP requested. Awaiting acknowledgment…");
    try {
      const result = await (
        mode === "demo" ? demoProvider : liveProvider
      ).requestStop();
      setStopMessage(result.message);
      if (result.delivered === false) setConnection("FAULT");
    } catch (e) {
      setStopMessage(e instanceof Error ? e.message : "STOP NOT ACKNOWLEDGED");
      setConnection("FAULT");
    } finally {
      setStopPending(false);
    }
  };
  return {
    canOperate,
    mode,
    setMode,
    snapshot,
    telemetry: snapshot?.telemetry ?? null,
    connection,
    /** Data-path health, independent from robot state: DEGRADED shows last data with its age. */
    link: mode === "demo" ? ("CONNECTED" as LinkState) : link,
    dataAgeMs: snapshot?.bridge?.lastContactAgeMs ?? null,
    error: controlError || error,
    owner,
    selectedDriveMode,
    selectDriveMode,
    claim,
    claimInProgress,
    command,
    move,
    stopMove,
    halt,
    requestStop,
    stopMessage,
    stopPending,
    history,
    authenticated,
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
