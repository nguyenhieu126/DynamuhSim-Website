import { afterEach, expect, it, vi } from 'vitest';
import { ControlError, MANUAL_HEARTBEAT_INTERVAL_MS as BEAT, operatorControl } from './control';

vi.mock('./providers', () => ({ API_BASE: '' }));

afterEach(async () => {
  await operatorControl.release();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('renews immediately after a slow heartbeat without waiting for the next interval', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('window', { setTimeout, clearTimeout });
  const sent: number[] = [];
  const respond = (body: object) => new Response(JSON.stringify(body), {status: 200});
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('/session')) return respond({csrf: 'test'});
    if (path.endsWith('/heartbeat')) {
      sent.push(performance.now());
      await new Promise(resolve => setTimeout(resolve, 120));
    }
    return respond({accepted: true});
  }));

  const onLost = vi.fn();
  await operatorControl.authenticate();
  await operatorControl.claim('manual', onLost);
  await vi.advanceTimersByTimeAsync(150);
  expect(sent).toHaveLength(2);
  expect(sent[1] - sent[0]).toBeLessThan(150);

  await operatorControl.release();
  await vi.advanceTimersByTimeAsync(250);
  expect(sent).toHaveLength(2);
  expect(onLost).not.toHaveBeenCalled();
});

it('sends idle heartbeats at a steady interval well inside the downstream lease', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('window', { setTimeout, clearTimeout });
  const sent: number[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('/heartbeat')) sent.push(performance.now());
    return new Response(JSON.stringify({csrf: 'test', acquired: true}), {status: 200});
  }));

  await operatorControl.authenticate();
  await operatorControl.claim('manual', vi.fn());
  await vi.advanceTimersByTimeAsync(BEAT + 1);
  expect(sent).toHaveLength(2);
  expect(sent[1] - sent[0]).toBeLessThanOrEqual(BEAT);
});

it('waits for an old motion to finish before acquiring again', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('window', { setTimeout, clearTimeout });
  const calls: string[] = [];
  let rejectOldMotion: (reason: Error) => void = () => {};
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    calls.push(path);
    if (path.endsWith('/command')) {
      return new Promise<Response>((_, reject) => { rejectOldMotion = reject; });
    }
    return new Response(JSON.stringify({csrf: 'test', acquired: true}), {status: 200});
  }));

  await operatorControl.authenticate();
  await operatorControl.claim('manual', vi.fn());
  await vi.advanceTimersByTimeAsync(1);
  const oldMotion = operatorControl.move({vx: 0.01, vy: 0, wz: 0}).catch(error => error);
  await operatorControl.release();
  const onLost = vi.fn();
  const acquire = operatorControl.claim('manual', onLost);
  await vi.advanceTimersByTimeAsync(1);
  expect(calls.filter(path => path.endsWith('/claim'))).toHaveLength(1);
  rejectOldMotion(new Error('old motion expired'));
  expect(await oldMotion).toBeUndefined();
  expect(await acquire).toBe(true);
  await vi.advanceTimersByTimeAsync(110);
  expect(calls.filter(path => path.endsWith('/release'))).toHaveLength(1);
  expect(calls.filter(path => path.endsWith('/heartbeat')).length).toBeGreaterThan(1);
  expect(onLost).not.toHaveBeenCalled();
});

it('does not replace ownership while the previous heartbeat is in flight', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('window', { setTimeout, clearTimeout });
  let claimCount = 0;
  let finishHeartbeat: (response: Response) => void = () => {};
  const respond = () => new Response(JSON.stringify({csrf: 'test', acquired: true}), {status: 200});
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('/claim')) claimCount++;
    if (path.endsWith('/heartbeat') && claimCount === 1) {
      return new Promise<Response>(resolve => { finishHeartbeat = resolve; });
    }
    return respond();
  }));

  await operatorControl.authenticate();
  await operatorControl.claim('manual', vi.fn());
  await operatorControl.release();
  const acquire = operatorControl.claim('manual', vi.fn());
  await vi.advanceTimersByTimeAsync(1);
  const countBeforeHeartbeat = claimCount;
  finishHeartbeat(respond());
  expect(await acquire).toBe(true);
  expect(countBeforeHeartbeat).toBe(1);
  expect(claimCount).toBe(2);
});

it('timestamps heartbeats with the backend clock returned by claim', async () => {
  vi.useFakeTimers();
  vi.setSystemTime(2_000_000);
  vi.stubGlobal('window', { setTimeout, clearTimeout });
  const sent: number[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    if (path.endsWith('/heartbeat')) sent.push(JSON.parse(String(options?.body)).issuedAtMs);
    return new Response(JSON.stringify({csrf: 'test', acquired: true, backendTimeMs: 3_000_000}), {status: 200});
  }));

  await operatorControl.authenticate();
  await operatorControl.claim('manual', vi.fn());
  await vi.advanceTimersByTimeAsync(BEAT + 1);
  expect(sent).toEqual([3_000_000, 3_000_000 + BEAT]);
});

it('sends a new heartbeat before a slow reply on a negotiated lease', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('window', { setTimeout, clearTimeout });
  const sent: Array<{ at: number; controlId: string }> = [];
  const respond = (data: object) => new Response(JSON.stringify(data), { status: 200 });
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    if (path.endsWith('/heartbeat')) {
      sent.push({ at: performance.now(), controlId: JSON.parse(String(options?.body)).controlId });
      await new Promise(resolve => setTimeout(resolve, 156));
    }
    return respond({ csrf: 'test', acquired: true, parallelFrames: true, controlId: 'negotiated-test-lease' });
  }));
  await operatorControl.authenticate();
  await operatorControl.claim('manual', vi.fn());
  await vi.advanceTimersByTimeAsync(BEAT + 1);
  expect(sent).toEqual([
    { at: 0, controlId: 'negotiated-test-lease' },
    { at: BEAT, controlId: 'negotiated-test-lease' },
  ]);
  await operatorControl.release();
  await vi.advanceTimersByTimeAsync(200);
  expect(sent).toHaveLength(2);
});

it('keeps the lease when heartbeats arrive on time but their replies take 420 ms', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('window', { setTimeout, clearTimeout });
  const respond = (body: object, status = 200) => new Response(JSON.stringify(body), { status });
  let deadline = 200;
  const arrivals: number[] = [];
  const onLost = vi.fn();

  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (!path.endsWith('/heartbeat')) {
      return respond({ csrf: 'test', parallelFrames: true, acquired: true, controlId: 'negotiated-test-lease' });
    }
    const now = performance.now();
    arrivals.push(now);
    const expired = now >= deadline;
    if (!expired) deadline = now + 200;
    await new Promise(resolve => setTimeout(resolve, 420));
    return expired ? respond({ detail: 'Lease expired; acquire fresh ownership' }, 409) : respond({ accepted: true });
  }));

  await operatorControl.authenticate();
  await operatorControl.claim('manual', onLost);
  await vi.advanceTimersByTimeAsync(1150);

  expect(onLost).not.toHaveBeenCalled();
  expect(arrivals.slice(0, 7)).toEqual([0, 1, 2, 3, 4, 5, 6].map(n => n * BEAT));
});

async function claimWith(heartbeat: (n: number) => Response | Promise<Response>, claim: object = {}) {
  vi.useFakeTimers();
  vi.stubGlobal('window', { setTimeout, clearTimeout });
  let beats = 0;
  const calls: Array<{ path: string; body: Record<string, unknown> }> = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
    calls.push({ path: path.split('/').pop()!, body: JSON.parse(String(options?.body)) });
    if (path.endsWith('/heartbeat')) return heartbeat(++beats);
    return new Response(JSON.stringify({ csrf: 'test', parallelFrames: true, acquired: true,
      controlId: 'negotiated-test-lease', validForMs: 1000, ...claim }), { status: 200 });
  }));
  const onLost = vi.fn();
  await operatorControl.authenticate();
  await operatorControl.claim('manual', onLost);
  return { onLost, calls };
}
const accepted = (data: object = {}) => new Response(JSON.stringify({ accepted: true, ...data }), { status: 200 });

it('survives lost frames while others are confirmed, and reports a link silent for one lease', async () => {
  let down = false;
  const { onLost } = await claimWith(n => {
    if (down || n % 3 === 0) throw new TypeError('Failed to fetch');
    return accepted();
  });
  await vi.advanceTimersByTimeAsync(3000);
  expect(onLost).not.toHaveBeenCalled();
  down = true;
  await vi.advanceTimersByTimeAsync(1500);
  expect(onLost).toHaveBeenCalledTimes(1);
});

it('treats a rejection as final at once and names the run it releases', async () => {
  const { onLost, calls } = await claimWith(n => n < 3 ? accepted()
    : new Response(JSON.stringify({ detail: 'Control dead-man expired' }), { status: 423 }));
  await vi.advanceTimersByTimeAsync(3 * BEAT);
  expect(onLost).toHaveBeenCalledTimes(1);
  expect(onLost.mock.calls[0][0]).toBeInstanceOf(ControlError);
  expect(calls.at(-1)).toEqual({ path: 'release', body: { controlId: 'negotiated-test-lease' } });
});

it('follows the backend clock so a long session never stamps frames in the future', async () => {
  const drift = 1.0002; // Browser clock runs 200 ppm fast: 120 ms after ten minutes.
  const { calls } = await claimWith(() => accepted({ backendTimeMs: 5_000_000 + performance.now() / drift }), { backendTimeMs: 5_000_000 });
  await vi.advanceTimersByTimeAsync(600_000);
  const last = calls.filter(call => call.path === 'heartbeat').at(-1)!;
  expect(Number(last.body.issuedAtMs) - (5_000_000 + performance.now() / drift)).toBeLessThan(1);
});
