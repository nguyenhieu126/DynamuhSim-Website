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
