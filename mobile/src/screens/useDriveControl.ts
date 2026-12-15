import { useCallback, useEffect, useRef, useState } from "react";
import { AppState } from "react-native";
import { useFocusEffect } from "expo-router";
import { useAuth } from "../contexts/AuthContext";
import { useRobot } from "../contexts/RobotContext";
import { api } from "../services/apiClient";
import type { Ownership, RobotPose, RobotVelocity } from "../types/robot";

const HEARTBEAT_INTERVAL_MS = 80;
const FRAME_TIMEOUT_MS = 800;
const MAX_PARALLEL_COMMANDS = 3;
// A reply can be delayed after the backend has already received the heartbeat.
const MAX_PENDING_HEARTBEATS = Math.ceil(FRAME_TIMEOUT_MS / HEARTBEAT_INTERVAL_MS);

type Source = Exclude<Ownership, null>;
type Grant = {
  baseUrl: string;
  credential: string;
  control: { session: string; csrf: string };
  source: Source;
  sequence: number;
  inFlight: number;
  commandsInFlight: number;
  controlId?: string;
  acquiredAt: number;
  backendClock?: { time: number; receivedAt: number };
};

function post<T>(grant: Grant, path: string, body: unknown, timeout = FRAME_TIMEOUT_MS) {
  if (grant.baseUrl !== api.baseUrl) return Promise.reject(new Error("Robot backend changed."));
  return api.request<T>(`/api/control/${path}`, { credential: grant.credential, control: grant.control, body, timeout });
}

export function useDriveControl() {
  const auth = useAuth();
  const { snapshot, stop } = useRobot();
  const canOperate = auth.can("operate_robot");
  const [selected, setSelected] = useState<Ownership>(null);
  const [owner, setOwner] = useState<Ownership>(null);
  const [acquiring, setAcquiring] = useState(false);
  const [message, setMessage] = useState("");
  const grant = useRef<Grant | null>(null);
  const held = useRef<RobotVelocity | null>(null);
  const generation = useRef(0);
  const ready = canOperate && snapshot?.status.controlVerified === true;
  const nav = snapshot?.telemetry?.navigation;
  const canDrive = ready && owner === "manual" && selected === "manual";
  const canGoal = ready && owner === "autonomous" && selected === "autonomous" &&
    snapshot?.status.ownership === "autonomous" && nav?.goalSubmissionEnabled === true;
  const release = useCallback(() => {
    generation.current++;
    const current = grant.current;
    grant.current = null;
    held.current = null;
    setOwner(null);
    if (current) void post(current, "release", {}).catch(() => {});
  }, []);

  useFocusEffect(useCallback(() => {
    const listener = AppState.addEventListener("change", state => {
      if (state !== "active") release();
    });
    const blur = AppState.addEventListener("blur", release);
    return () => { listener.remove(); blur.remove(); release(); };
  }, [release, auth.user?.id, auth.baseUrl]));

  useEffect(() => {
    const current = grant.current;
    if (!ready || (current && Date.now() - current.acquiredAt > 2000 && snapshot?.status.ownership !== current.source)) {
      release();
    }
  }, [ready, snapshot, release]);

  useEffect(() => {
    if (!owner) return;
    const tick = () => {
      const current = grant.current;
      if (!current || AppState.currentState !== "active") return;
      const direction = current.source === "manual" ? held.current : null;
      if (!current.controlId && current.inFlight) return;
      if (direction && current.commandsInFlight >= MAX_PARALLEL_COMMANDS) return;
      if (!direction && current.inFlight >= MAX_PENDING_HEARTBEATS) return;
      current.inFlight++;
      if (direction) current.commandsInFlight++;
      const clock = current.backendClock;
      const issuedAtMs = clock ? clock.time + (performance.now() - clock.receivedAt) : Date.now();
      const body = { sequence: ++current.sequence, issuedAtMs, controlId: current.controlId, ...direction };
      void post(current, direction ? "command" : "heartbeat", body)
        .catch(error => {
          if (grant.current === current) {
            release();
            setMessage(String(error));
          }
        })
        .finally(() => {
          current.inFlight--;
          if (direction) current.commandsInFlight--;
        });
    };
    tick();
    const timer = setInterval(tick, HEARTBEAT_INTERVAL_MS);
    return () => clearInterval(timer);
  }, [owner, release]);

  const canAcquire = ready && !acquiring && owner === null && snapshot?.status.ownership == null &&
    (selected === "manual" || (selected === "autonomous" && nav?.acquireEnabled === true));

  async function acquire() {
    const credential = api.getToken();
    if (!canAcquire || !selected || !credential || AppState.currentState !== "active") return;
    const attempt = ++generation.current;
    const baseUrl = api.baseUrl;
    setAcquiring(true);
    setMessage("");
    try {
      const session = await api.request<{ controlSession: string; csrf: string; parallelFrames?: boolean }>("/api/control/session",
        { authenticated: true, body: {}, timeout: 3000 });
      if (generation.current !== attempt) return;
      const current: Grant = {
        baseUrl, credential, control: { session: session.controlSession, csrf: session.csrf },
        source: selected, sequence: 0, inFlight: 0, commandsInFlight: 0, acquiredAt: 0,
      };
      const result = await post<{ backendTimeMs?: number; controlId?: string }>(
        current, "claim", session.parallelFrames ? { source: selected, parallelFrames: true } : { source: selected }, 3000,
      );
      current.controlId = result.controlId;
      if (typeof result.backendTimeMs === "number" && Number.isFinite(result.backendTimeMs)) {
        current.backendClock = { time: result.backendTimeMs, receivedAt: performance.now() };
      }
      if (generation.current !== attempt) {
        void post(current, "release", {}).catch(() => {});
        return;
      }
      current.acquiredAt = Date.now();
      grant.current = current;
      setOwner(selected);
    } catch (error) {
      if (generation.current === attempt) setMessage(String(error));
    } finally {
      setAcquiring(false);
    }
  }

  function select(source: Source) {
    if (!canOperate || selected === source) return;
    release();
    setSelected(source);
    setMessage("");
  }

  function press(direction: RobotVelocity) {
    if (!canDrive || !grant.current || AppState.currentState !== "active") return;
    const [vx, vy, wz] = snapshot?.control?.limits ?? [0, 0, 0];
    held.current = {
      vx: direction.vx * Math.min(vx, 0.20) * 0.6,
      vy: direction.vy * Math.min(vy, 0.15) * 0.6,
      wz: direction.wz * Math.min(wz, 0.80) * 0.6,
    };
  }

  function unpress() {
    if (held.current) release();
  }

  async function goal(value: RobotPose | null) {
    const current = grant.current;
    if (!canGoal || !current || current.source !== "autonomous") return;
    try {
      const result = await post<{ message: string }>(current, value ? "goal" : "cancel-goal", value ?? {});
      if (grant.current === current) setMessage(result.message);
    } catch (error) {
      if (grant.current === current) setMessage(String(error));
    } finally {
      if (!value && grant.current === current) release();
    }
  }

  return { canOperate, selected, owner, canAcquire, canDrive, canGoal, select, acquire,
    release, press, unpress, goal, stop: () => { release(); void stop(); },
    message: message || nav?.result || snapshot?.control?.reason || "" };
}
