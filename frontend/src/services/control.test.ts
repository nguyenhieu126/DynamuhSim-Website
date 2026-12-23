import { afterEach, expect, it, vi } from 'vitest';
import { operatorControl } from './control';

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

it('sends idle heartbeats within 75 ms to leave room in the downstream lease', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('window', { setTimeout, clearTimeout });
  const sent: number[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('/heartbeat')) sent.push(performance.now());
    return new Response(JSON.stringify({csrf: 'test', acquired: true}), {status: 200});
  }));

  await operatorControl.authenticate();
  await operatorControl.claim('manual', vi.fn());
  await vi.advanceTimersByTimeAsync(76);
  expect(sent).toHaveLength(2);
  expect(sent[1] - sent[0]).toBeLessThanOrEqual(75);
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
  await vi.advanceTimersByTimeAsync(51);
  expect(sent).toEqual([3_000_000, 3_000_050]);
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
  await vi.advanceTimersByTimeAsync(51);
  expect(sent).toEqual([
    { at: 0, controlId: 'negotiated-test-lease' },
    { at: 50, controlId: 'negotiated-test-lease' },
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
  expect(arrivals.slice(0, 7)).toEqual([0, 50, 100, 150, 200, 250, 300]);
});

function autoLink(outage: (path: string) => Promise<Response> | undefined) {
  vi.useFakeTimers();
  vi.stubGlobal('window', { setTimeout, clearTimeout });
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    calls.push(path);
    if (path.endsWith('/heartbeat')) {
      const failed = outage(path);
      if (failed) return failed;
    }
    const body = path.endsWith('/session') ? {csrf: 'test', parallelFrames: true}
      : path.endsWith('/claim') ? {acquired: true, controlId: 'c'.repeat(32), validForMs: 3000} : {accepted: true};
    return new Response(JSON.stringify(body), {status: 200});
  }));
  return calls;
}

it('keeps an Auto goal through one lost heartbeat but not a refused one', async () => {
  let beats = 0;
  let refuse = false;
  const calls = autoLink(() => {
    beats++;
    if (refuse) return Promise.resolve(new Response('{"detail":"Control dead-man expired"}', {status: 423}));
    return beats === 2 ? Promise.reject(new TypeError('network')) : undefined;
  });
  const onLost = vi.fn();
  await operatorControl.authenticate();
  await operatorControl.claim('autonomous', onLost);
  await vi.advanceTimersByTimeAsync(2000);
  expect(beats).toBeGreaterThan(3);
  expect(onLost).not.toHaveBeenCalled();
  expect(calls.filter(path => path.endsWith('/release'))).toHaveLength(0);
  refuse = true;
  await vi.advanceTimersByTimeAsync(400);
  expect(onLost).toHaveBeenCalledTimes(1);
});

it('gives up Auto when no heartbeat is acknowledged for a whole lease', async () => {
  autoLink(() => Promise.reject(new TypeError('network')));
  const onLost = vi.fn();
  await operatorControl.authenticate();
  await operatorControl.claim('autonomous', onLost);
  await vi.advanceTimersByTimeAsync(2700);
  expect(onLost).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(700);
  expect(onLost).toHaveBeenCalledTimes(1);
});
