/**
 * Timers that keep running in a background tab.
 *
 * Browsers slow page timers down to one per second, and after five minutes to one per minute, once a
 * tab is hidden. Heartbeats on such timers arrive late and the robot drops a running navigation goal.
 * Timers inside a worker are not slowed down.
 */
const SOURCE = `const timers = new Map();
onmessage = ({ data: [id, ms] }) => {
  clearTimeout(timers.get(id));
  timers.delete(id);
  if (ms >= 0) timers.set(id, setTimeout(() => { timers.delete(id); postMessage(id); }, ms));
};`;

let worker: Worker | null | undefined;
let nextId = 1;
const callbacks = new Map<number, () => void>();

function background() {
  if (worker !== undefined) return worker;
  try {
    if (typeof Worker === "undefined") throw new Error("Workers unavailable");
    worker = new Worker(URL.createObjectURL(new Blob([SOURCE], { type: "text/javascript" })));
    worker.onmessage = ({ data }: MessageEvent<number>) => {
      const run = callbacks.get(data);
      callbacks.delete(data);
      run?.();
    };
    worker.onerror = () => {
      worker = null;
      for (const run of callbacks.values()) window.setTimeout(run, 0);
      callbacks.clear();
    };
  } catch {
    worker = null;
  }
  return worker;
}

export const sleep = (ms: number) => new Promise<void>(resolve => { schedule(resolve, ms); });

/** Returns a function that cancels the timer. */
export function schedule(run: () => void, ms: number): () => void {
  const timers = background();
  if (!timers) {
    const id = window.setTimeout(run, ms);
    return () => window.clearTimeout(id);
  }
  const id = nextId++;
  callbacks.set(id, run);
  timers.postMessage([id, ms]);
  return () => {
    if (callbacks.delete(id)) timers.postMessage([id, -1]);
  };
}
