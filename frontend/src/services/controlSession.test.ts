import { afterEach, expect, it, vi } from 'vitest';
import { operatorControl } from './control';

vi.mock('./providers', () => ({ API_BASE: '' }));

afterEach(async () => {
  await operatorControl.release();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('reports a finished goal as a normal end and stops heartbeats', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('window', { setTimeout, clearTimeout });
  let heartbeats = 0;
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.endsWith('/heartbeat')) {
      heartbeats++;
      return new Response(JSON.stringify({accepted: false, ended: true, navigationResult: 'Succeeded'}), {status: 200});
    }
    return new Response(JSON.stringify({csrf: 'test', acquired: true}), {status: 200});
  }));
  const onLost = vi.fn(), onEnded = vi.fn();
  await operatorControl.authenticate();
  await operatorControl.claim('autonomous', onLost, onEnded);
  await vi.advanceTimersByTimeAsync(2000);
  expect(onEnded).toHaveBeenCalledTimes(1);
  expect(onEnded.mock.calls[0][0].navigationResult).toBe('Succeeded');
  expect(onLost).not.toHaveBeenCalled();
  expect(heartbeats).toBe(1);
});

it.each([[401, true], [423, false]])('renews an idle operator session once on claim (HTTP %i)', async (status, recovers) => {
  vi.useFakeTimers();
  vi.stubGlobal('window', { setTimeout, clearTimeout });
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    calls.push(path.split('/').pop()!);
    if (path.endsWith('/claim') && calls.filter(call => call === 'claim').length === 1) {
      return new Response(JSON.stringify({detail: 'no'}), {status});
    }
    return new Response(JSON.stringify({csrf: 'test', acquired: true}), {status: 200});
  }));
  const claim = operatorControl.claim('manual', vi.fn()).catch(error => String(error));
  await vi.advanceTimersByTimeAsync(1);
  if (recovers) expect(await claim).toBe(true);
  else expect(await claim).toContain('HTTP 423');
  expect(calls.slice(0, 3)).toEqual(recovers ? ['claim', 'session', 'claim'] : ['claim']);
});
