import { API_BASE } from './providers';
import { schedule, sleep } from './ticker';
import type { Ownership, RobotPose, RobotVelocity } from '../types/robot';

export const MANUAL_HEARTBEAT_INTERVAL_MS = 120;
const AUTO_HEARTBEAT_INTERVAL_MS = 350;
const DEFAULT_LEASE_MS = 2000; // older backends do not report the agreed lease
const ACTION_TIMEOUT_MS = 10000;
const RELEASE_WAIT_MS = 2000; // a release on a dead link must not block the next attempt
const MAX_PARALLEL_COMMANDS = 2;
// A reply can be delayed after the backend has already received the heartbeat.
const MAX_PENDING_HEARTBEATS = 20;

export type AutonomousEnd = { reason?: string | null; navigationResult?: string | null };

export class ControlError extends Error {
  constructor(readonly status: number, readonly detail = '') {
    super(`Control rejected (HTTP ${status})${detail ? `: ${detail}` : ''}`);
  }
}
/** No answer, or a server hiccup: the lease may still be alive. Every other rejection is final. */
export const isTransient = (error: unknown) =>
  !(error instanceof ControlError) || error.status === 429 || error.status >= 500;

let csrf = '', active = false, sequence = 0, generation = 0;
let supportsParallelFrames = false;
let controlId: string | undefined;
let cancelHeartbeat: (() => void) | undefined;
let manualMoving = false;
let scheduleRenew: (() => void) | undefined;
let pendingRelease: Promise<unknown> = Promise.resolve();
let leaseMs = DEFAULT_LEASE_MS;
let confirmedAt = 0; // last time the robot confirmed this lease (performance.now)
let claimedAt: number | null = null; // backend clock
const pendingControl = new Set<Promise<unknown>>();
const pendingCommands = new Set<Promise<unknown>>();
let backendClock: { time: number; receivedAt: number; rtt: number } | undefined;

function issuedAtMs() {
  return backendClock ? backendClock.time + (performance.now() - backendClock.receivedAt) : Date.now();
}
/** Follow the backend clock during long sessions; both clocks drift by tens of ms per hour. */
function syncClock(time: unknown, sentAt: number) {
  const receivedAt = performance.now();
  const rtt = receivedAt - sentAt;
  if (typeof time !== 'number' || !Number.isFinite(time)) return;
  if (backendClock && rtt > Math.min(300, backendClock.rtt * 1.5 + 5)) return;
  backendClock = { time, receivedAt, rtt };
}
const stopHeartbeat = () => { cancelHeartbeat?.(); cancelHeartbeat = undefined; };

async function send(path: string, body: unknown, { keepalive = false, timeoutMs = ACTION_TIMEOUT_MS } = {}) {
  const response = await fetch(`${API_BASE}/api/control/${path}`, {
    method: 'POST', credentials: 'include', keepalive,
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
    body: JSON.stringify(body), signal: keepalive ? undefined : AbortSignal.timeout(timeoutMs),
  });
  if (!response.ok) {
    const result = await response.json().catch(() => null);
    throw new ControlError(response.status, typeof result?.detail === 'string' ? result.detail : '');
  }
  return response.json();
}
function sendFrame(path: 'heartbeat' | 'command', velocity?: RobotVelocity) {
  const sentAt = performance.now();
  const attempt = generation;
  const request = send(path, {
    ...velocity, controlId, sequence: ++sequence, issuedAtMs: issuedAtMs(),
  }, { timeoutMs: leaseMs + 500 }).then(reply => {
    if (attempt === generation) {
      syncClock(reply?.backendTimeMs, sentAt);
      if (reply?.accepted !== false) confirmedAt = performance.now();
    }
    return reply;
  });
  const pending = request.catch(() => {});
  pendingControl.add(pending);
  if (path === 'command') pendingCommands.add(pending);
  void pending.then(() => {
    pendingControl.delete(pending);
    pendingCommands.delete(pending);
  });
  return request;
}
/** One lost frame does not end control while others are still being confirmed. */
const survives = (error: unknown) => isTransient(error) && performance.now() - confirmedAt < leaseMs;

export const operatorControl = {
  /** Backend time of the current claim; telemetry older than this shows the previous owner. */
  claimedAt: () => claimedAt,
  async authenticate() {
    await Promise.race([pendingRelease, sleep(RELEASE_WAIT_MS)]);
    const result = await send('session', {});
    csrf = result.csrf;
    supportsParallelFrames = result.parallelFrames === true;
  },
  async claim(source: Exclude<Ownership, null>, onLost: (error: unknown) => void, onEnded?: (end: AutonomousEnd) => void, resume = false) {
    this.release();
    const attempt = ++generation;
    // The run id already separates old frames from the new run. Only a legacy backend without one
    // needs every old frame settled first; waiting for them on a bad link delayed taking control.
    if (controlId) { pendingControl.clear(); pendingCommands.clear(); }
    await Promise.all([Promise.race([pendingRelease, sleep(RELEASE_WAIT_MS)]), ...pendingControl]);
    if (attempt !== generation) return false;
    if (!csrf) await this.authenticate();
    if (attempt !== generation) return false;
    const requestClaim = () => send('claim', { source, ...(supportsParallelFrames ? { parallelFrames: true } : {}), ...(resume ? { resume: true } : {}) });
    let sentAt = performance.now();
    let result;
    try {
      result = await requestClaim();
    } catch (error) {
      // The operator session idles out after 5 minutes while the account stays signed in: renew it once.
      if (!(error instanceof ControlError) || error.status !== 401) throw error;
      await this.authenticate();
      if (attempt !== generation) return false;
      sentAt = performance.now();
      result = await requestClaim();
    }
    const granted = typeof result.controlId === 'string' ? result.controlId as string : undefined;
    if (attempt !== generation) {
      void send('release', granted ? {controlId: granted} : {}, {keepalive: true}).catch(()=>{});
      return false;
    }
    backendClock = undefined;
    syncClock(result.backendTimeMs, sentAt);
    claimedAt = Number.isFinite(result.backendTimeMs) ? result.backendTimeMs : null;
    leaseMs = result.validForMs > 0 ? result.validForMs : DEFAULT_LEASE_MS;
    confirmedAt = performance.now();
    controlId = granted;
    const parallel = !!controlId;
    const hbInterval = source === 'autonomous' ? AUTO_HEARTBEAT_INTERVAL_MS : MANUAL_HEARTBEAT_INTERVAL_MS;
    active = true; sequence = 0; manualMoving = false;
    const renew = () => {
      cancelHeartbeat = undefined;
      if (attempt !== generation || !active || (source === 'manual' && manualMoving)) return;
      if (parallel) cancelHeartbeat = schedule(renew, hbInterval);
      if (pendingControl.size >= (parallel ? MAX_PENDING_HEARTBEATS : 1)) {
        if (!parallel) cancelHeartbeat = schedule(renew, 25);
        return;
      }
      const beatAt = performance.now();
      void sendFrame('heartbeat').then(reply => {
        if (attempt !== generation || reply?.ended !== true) return;
        this.release();
        onEnded?.(reply);
      }).catch(error => {
        if (attempt !== generation || survives(error)) return;
        this.release();
        onLost(error);
      }).finally(() => {
        if (!parallel && attempt === generation && active && !(source === 'manual' && manualMoving)) {
          cancelHeartbeat = schedule(renew, Math.max(0, hbInterval - (performance.now() - beatAt)));
        }
      });
    };
    scheduleRenew = () => {
      if (attempt !== generation || !active || cancelHeartbeat) return;
      cancelHeartbeat = schedule(renew, 30);
    };
    renew();
    return true;
  },
  async move(value: RobotVelocity) {
    manualMoving = true;
    stopHeartbeat();
    if (!active || (controlId ? pendingCommands.size >= MAX_PARALLEL_COMMANDS : pendingControl.size >= 1)) return;
    const attempt = generation;
    try { await sendFrame('command', value); }
    catch(error) {
      if (attempt !== generation || survives(error)) return;
      this.release();
      throw error;
    }
  },
  async stopMotion() {
    const wasMoving = manualMoving || pendingCommands.size > 0;
    manualMoving = false;
    if (!active || !wasMoving) return;
    const attempt = generation;
    try {
      await sendFrame('command', { vx: 0, vy: 0, wz: 0 });
    } catch (error) {
      if (attempt !== generation) return;
      this.release();
      throw error;
    }
    if (attempt === generation && active && !manualMoving) {
      scheduleRenew?.();
    }
  },
  release() {
    generation++;
    scheduleRenew = undefined;
    manualMoving = false;
    stopHeartbeat();
    const wasActive = active;
    active = false;
    // Naming the run keeps a late release from ending one that another tab just started.
    if (wasActive) pendingRelease = send('release', controlId ? { controlId } : {}, { keepalive: true }).catch(()=>{});
    return pendingRelease;
  },
  /** A waypoint is a stop on a longer route: the server sends no notification for it. */
  goal({ x, y, yaw }: RobotPose, waypoint = false) { return send('goal', { x, y, yaw, ...(waypoint ? { waypoint } : {}) }); },
  async initialPose(value: RobotPose) {
    if (!csrf) await this.authenticate();
    try {
      return await send('initialpose', value);
    } catch (error) {
      if (!(error instanceof ControlError) || error.status !== 401) throw error;
      await this.authenticate();
      return send('initialpose', value);
    }
  },
  cancelGoal() { return send('cancel-goal', {}); },
};
