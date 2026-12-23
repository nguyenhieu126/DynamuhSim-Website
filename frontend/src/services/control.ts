import { API_BASE } from './providers';
import type { Ownership, RobotPose, RobotVelocity } from '../types/robot';

const MANUAL_HEARTBEAT_INTERVAL_MS = 120;
const AUTO_HEARTBEAT_INTERVAL_MS = 350;
const FRAME_TIMEOUT_MS = 2500;
const ACTION_TIMEOUT_MS = 5000;
const MAX_PARALLEL_COMMANDS = 2;
// A reply can be delayed after the backend has already received the heartbeat.
const MAX_PENDING_HEARTBEATS = Math.ceil(FRAME_TIMEOUT_MS / MANUAL_HEARTBEAT_INTERVAL_MS);

let csrf = '', active = false, sequence = 0, generation = 0;
let supportsParallelFrames = false;
let controlId: string | undefined;
let heartbeat: number | undefined;
let manualMoving = false;
let scheduleRenew: (() => void) | undefined;
let pendingRelease: Promise<unknown> = Promise.resolve();
const pendingControl = new Set<Promise<unknown>>();
const pendingCommands = new Set<Promise<unknown>>();
let backendClock: { time: number; receivedAt: number } | undefined;

// The server answered and refused. Anything else (timeout, reset) is only a link error.
class ControlRejected extends Error {}

function issuedAtMs() {
  return backendClock ? backendClock.time + (performance.now() - backendClock.receivedAt) : Date.now();
}
async function post(path: string, body: unknown, keepalive = false) {
  const timeoutMs = (path === 'claim' || path === 'goal' || path === 'initialpose' || path === 'cancel-goal')
    ? ACTION_TIMEOUT_MS
    : FRAME_TIMEOUT_MS;
  const response = await fetch(`${API_BASE}/api/control/${path}`, {
    method: 'POST', credentials: 'include', keepalive,
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
    body: JSON.stringify(body), signal: keepalive ? undefined : AbortSignal.timeout(timeoutMs),
  });
  if (!response.ok) {
    const result = await response.json().catch(() => null);
    const detail = typeof result?.detail === 'string' ? `: ${result.detail}` : '';
    throw new ControlRejected(`Control rejected (HTTP ${response.status})${detail}`);
  }
  return response.json();
}
function sendFrame(path: 'heartbeat' | 'command', velocity?: RobotVelocity) {
  const request = post(path, {
    ...velocity, controlId, sequence: ++sequence, issuedAtMs: issuedAtMs(),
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

export const operatorControl = {
  async authenticate() {
    await pendingRelease;
    const response = await fetch(`${API_BASE}/api/control/session`, {
      method:'POST', credentials:'include', headers:{'Content-Type':'application/json'}, body:'{}', signal:AbortSignal.timeout(3000),
    });
    if (!response.ok) throw new Error('Operator authentication failed');
    const result = await response.json();
    csrf = result.csrf;
    supportsParallelFrames = result.parallelFrames === true;
  },
  async claim(source: Exclude<Ownership, null>, onLost: (error: unknown) => void) {
    this.release();
    const attempt = ++generation;
    await Promise.all([pendingRelease, ...pendingControl]);
    if (attempt !== generation) return false;
    const result = await post('claim', supportsParallelFrames ? {source, parallelFrames: true} : {source});
    if (attempt !== generation) { void post('release', {}, true).catch(()=>{}); return false; }
    backendClock = Number.isFinite(result.backendTimeMs)
      ? {time: result.backendTimeMs, receivedAt: performance.now()}
      : undefined;
    controlId = typeof result.controlId === 'string' ? result.controlId : undefined;
    const parallel = !!controlId;
    const hbInterval = source === 'autonomous' ? AUTO_HEARTBEAT_INTERVAL_MS : MANUAL_HEARTBEAT_INTERVAL_MS;
    // Auto keeps driving through a lost heartbeat until the last acknowledged lease ends.
    // The backend and Jetson dead-man timers still stop the robot on a real outage.
    const autoLeaseMs = source === 'autonomous' && Number.isFinite(result.validForMs) ? result.validForMs : 0;
    let confirmedUntil = performance.now() + autoLeaseMs;
    active = true; sequence = 0; manualMoving = false;
    const renew = () => {
      if (attempt !== generation || !active || (source === 'manual' && manualMoving)) return;
      if (parallel) heartbeat = window.setTimeout(renew, hbInterval);
      if (pendingControl.size >= (parallel ? MAX_PENDING_HEARTBEATS : 1)) {
        if (!parallel) heartbeat = window.setTimeout(renew, 25);
        return;
      }
      const sentAt = performance.now();
      void sendFrame('heartbeat').then(reply => {
        if (reply?.accepted === true) confirmedUntil = Math.max(confirmedUntil, sentAt + autoLeaseMs);
      }).catch(error => {
        if (attempt !== generation) return;
        if (autoLeaseMs && !(error instanceof ControlRejected) && performance.now() < confirmedUntil) return;
        this.release();
        onLost(error);
      }).finally(() => {
        if (!parallel && attempt === generation && active && !(source === 'manual' && manualMoving)) {
          heartbeat = window.setTimeout(renew, Math.max(0, hbInterval - (performance.now() - sentAt)));
        }
      });
    };
    scheduleRenew = () => {
      if (attempt !== generation || !active || heartbeat !== undefined) return;
      heartbeat = window.setTimeout(renew, 30);
    };
    renew();
    return true;
  },
  async move(value: RobotVelocity) {
    manualMoving = true;
    window.clearTimeout(heartbeat);
    heartbeat = undefined;
    if (!active || (controlId ? pendingCommands.size >= MAX_PARALLEL_COMMANDS : pendingControl.size >= 1)) return;
    const attempt = generation;
    try { await sendFrame('command', value); }
    catch(error) {
      if (attempt !== generation) return;
      this.release();
      throw error;
    }
  },
  async stopMotion() {
    manualMoving = false;
    if (!active) return;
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
    window.clearTimeout(heartbeat);
    heartbeat = undefined;
    const wasActive = active;
    active = false;
    if (wasActive) pendingRelease = post('release', {}, true).catch(()=>{});
    return pendingRelease;
  },
  goal(value: RobotPose) { return post('goal', value); },
  async initialPose(value: RobotPose) {
    if (!csrf) await this.authenticate();
    try {
      return await post('initialpose', value);
    } catch (error) {
      if (String(error).includes('401')) {
        await this.authenticate();
        return post('initialpose', value);
      }
      throw error;
    }
  },
  cancelGoal() { return post('cancel-goal', {}); },
};
