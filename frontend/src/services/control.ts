import { API_BASE } from './providers';
import type { Ownership, RobotPose, RobotVelocity } from '../types/robot';

const HEARTBEAT_INTERVAL_MS = 75;

let csrf = '', active = false, sequence = 0, generation = 0, busy = false;
let heartbeat: number | undefined;
let manualMoving = false;
let pendingRelease: Promise<unknown> = Promise.resolve();
let pendingControl: Promise<unknown> = Promise.resolve();
let backendClock: { time: number; receivedAt: number } | undefined;

function issuedAtMs() {
  return backendClock ? backendClock.time + (performance.now() - backendClock.receivedAt) : Date.now();
}
async function post(path: string, body: unknown, keepalive = false) {
  const response = await fetch(`${API_BASE}/api/control/${path}`, {
    method: 'POST', credentials: 'include', keepalive,
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
    body: JSON.stringify(body), signal: keepalive ? undefined : AbortSignal.timeout(path === 'claim' ? 5000 : 800),
  });
  if (!response.ok) {
    const result = await response.json().catch(() => null);
    const detail = typeof result?.detail === 'string' ? `: ${result.detail}` : '';
    throw new Error(`Control rejected (HTTP ${response.status})${detail}`);
  }
  return response.json();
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
  },
  async claim(source: Exclude<Ownership, null>, onLost: (error: unknown) => void) {
    this.release();
    const attempt = ++generation;
    await Promise.all([pendingRelease, pendingControl]);
    if (attempt !== generation) return false;
    const result = await post('claim', {source});
    if (attempt !== generation) { void post('release', {}, true).catch(()=>{}); return false; }
    backendClock = Number.isFinite(result.backendTimeMs)
      ? {time: result.backendTimeMs, receivedAt: performance.now()}
      : undefined;
    active = true; sequence = 0; manualMoving = false;
    const renew = () => {
      if (attempt !== generation || !active || (source === 'manual' && manualMoving)) return;
      if (busy) {
        heartbeat = window.setTimeout(renew, 25);
        return;
      }
      busy = true;
      const sentAt = performance.now();
      const request = post('heartbeat', {sequence:++sequence, issuedAtMs:issuedAtMs()});
      pendingControl = request.catch(() => {});
      void request.catch(error => {
          if (attempt !== generation) return;
          this.release();
          onLost(error);
        }).finally(() => {
          busy = false;
          if (attempt === generation && active) {
            heartbeat = window.setTimeout(renew, Math.max(0, HEARTBEAT_INTERVAL_MS - (performance.now() - sentAt)));
          }
        });
    };
    renew();
    return true;
  },
  async move(value: RobotVelocity) {
    manualMoving = true;
    if (!active || busy) return;
    busy = true;
    const attempt = generation;
    const request = post('command', {...value, sequence:++sequence, issuedAtMs:issuedAtMs()});
    pendingControl = request.catch(() => {});
    try { await request; }
    catch(error) {
      if (attempt !== generation) return;
      this.release();
      throw error;
    } finally { busy = false; }
  },
  release() {
    generation++;
    window.clearTimeout(heartbeat);
    heartbeat = undefined;
    const wasActive = active;
    active = false;
    if (wasActive) pendingRelease = post('release', {}, true).catch(()=>{});
    return pendingRelease;
  },
  goal(value: RobotPose) { return post('goal', value); },
  cancelGoal() { return post('cancel-goal', {}); },
};
