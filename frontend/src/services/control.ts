import { API_BASE } from './providers';
import type { Ownership, RobotPose, RobotVelocity } from '../types/robot';

let csrf = '', active = false, sequence = 0, generation = 0, busy = false;
let heartbeat: number | undefined;
let manualMoving = false;
let pendingRelease: Promise<unknown> = Promise.resolve();
async function post(path: string, body: unknown, keepalive = false) {
  const response = await fetch(`${API_BASE}/api/control/${path}`, {
    method: 'POST', credentials: 'include', keepalive,
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
    body: JSON.stringify(body), signal: keepalive ? undefined : AbortSignal.timeout(800),
  });
  if (!response.ok) throw new Error(`Control rejected (HTTP ${response.status}); acquire fresh ownership.`);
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
  async claim(source: Exclude<Ownership, null>) {
    this.release();
    const attempt = ++generation;
    await pendingRelease;
    if (attempt !== generation) return false;
    await post('claim', {source});
    if (attempt !== generation) { void post('release', {}, true).catch(()=>{}); return false; }
    active = true; sequence = 0; manualMoving = false;
    heartbeat = window.setInterval(() => {
      if (busy || !active || (source === 'manual' && manualMoving)) return;
      busy = true;
      void post('heartbeat', {sequence:++sequence, issuedAtMs:Date.now()})
        .catch(()=>this.release()).finally(()=>{busy=false;});
    }, 100);
    return true;
  },
  async move(value: RobotVelocity) {
    manualMoving = true;
    if (!active || busy) return;
    busy = true;
    try { await post('command', {...value, sequence:++sequence, issuedAtMs:Date.now()}); }
    catch(error) { this.release(); throw error; }
    finally { busy = false; }
  },
  release() {
    generation++;
    window.clearInterval(heartbeat);
    heartbeat = undefined;
    const wasActive = active;
    active = false;
    if (wasActive) pendingRelease = post('release', {}, true).catch(()=>{});
    return pendingRelease;
  },
  goal(value: RobotPose) { return post('goal', value); },
  cancelGoal() { return post('cancel-goal', {}); },
};
