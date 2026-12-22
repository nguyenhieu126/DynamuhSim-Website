"""Fault-injection soak: real bridge HTTP server + TCP fault proxy + backend JetsonRosProvider.

Isolated on 127.0.0.1 (no tc/netem, no root, never touches the Wi-Fi/SSH interface).
The proxy emulates a weak link at the TCP level: added latency, a shared bandwidth cap,
blackouts (bytes held, like a Wi-Fi outage) and hard resets of every connection.
Packet loss is not emulated directly (TCP hides it as stalls); use tc/netem on a lab
link for that.

    .venv/bin/python pbl6-web-bridge/tools/fault_soak.py                     # current backend
    .venv/bin/python pbl6-web-bridge/tools/fault_soak.py --backend-root DIR  # e.g. an older checkout
    .venv/bin/python pbl6-web-bridge/tools/fault_soak.py --soak-min 60       # long soak

Prints one JSON object with per-scenario measurements; nothing is fabricated or estimated.
"""
import argparse
import asyncio
import json
import os
import random
import socket
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "pbl6-web-bridge"))
sys.path.insert(0, str(HERE.parent))
TOKEN = "s" * 40


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ----------------------------------------------------------------------------- fault proxy
class FaultProxy:
    def __init__(self, upstream_port):
        self.upstream_port = upstream_port
        self.port = free_port()
        self.latency_s = 0.0          # one-way delay added per chunk
        self.bandwidth_bps = None     # shared cap for both directions (None = unlimited)
        self.blackout = False         # hold all bytes (connections stay open)
        self.bytes = {"up": 0, "down": 0}
        self.writers = set()
        self.loop = asyncio.new_event_loop()
        self._bucket_free_at = 0.0
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=.2).close()
                return
            except OSError:
                time.sleep(.05)
        raise RuntimeError("proxy did not start")

    def _run(self):
        asyncio.set_event_loop(self.loop)
        server = self.loop.run_until_complete(asyncio.start_server(self._client, "127.0.0.1", self.port))
        self.server = server
        self.loop.run_forever()

    async def _pace(self, n):
        if self.bandwidth_bps:
            now = self.loop.time()
            start = max(now, self._bucket_free_at)
            self._bucket_free_at = start + n * 8 / self.bandwidth_bps
            await asyncio.sleep(self._bucket_free_at - now)

    async def _pump(self, reader, writer, direction):
        try:
            while True:
                data = await reader.read(16384)
                if not data:
                    break
                while self.blackout:
                    await asyncio.sleep(.02)
                if self.latency_s:
                    await asyncio.sleep(self.latency_s)
                await self._pace(len(data))
                self.bytes[direction] += len(data)
                writer.write(data)
                await writer.drain()
        except (ConnectionError, asyncio.CancelledError, OSError):
            pass
        finally:
            try:
                writer.close()
            except Exception:
                pass

    async def _client(self, reader, writer):
        try:
            up_reader, up_writer = await asyncio.open_connection("127.0.0.1", self.upstream_port)
        except OSError:
            writer.close()
            return
        self.writers.update((writer, up_writer))
        await asyncio.gather(self._pump(reader, up_writer, "up"), self._pump(up_reader, writer, "down"))
        self.writers.discard(writer)
        self.writers.discard(up_writer)

    def reset_all(self):
        def kill():
            for w in list(self.writers):
                try:
                    sock = w.get_extra_info("socket")
                    if sock is not None:
                        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")
                    w.transport.abort()
                except Exception:
                    pass
            self.writers.clear()
        self.loop.call_soon_threadsafe(kill)


# ----------------------------------------------------------------------------- bridge server
class FakeCameras:
    def __init__(self):
        self.jpeg = b"\xff\xd8" + os.urandom(25_000)  # ~25 KB preview frame

    def read(self, key):
        return self.jpeg

    def start(self):
        pass

    def close(self):
        pass


class FakeRuntime:
    node = navigation = None

    def __init__(self):
        self.stops = 0

    def sync(self):
        pass

    def stop(self):
        self.stops += 1
        return {"requested": True, "acknowledged": False, "simulated": False, "stopId": f"s{self.stops}"}


class BridgeServer:
    def __init__(self, port):
        import uvicorn
        import bench_payload
        from jetson_bridge.service import create_app
        self.runtime = FakeRuntime()
        cache = bench_payload.build_cache()
        app = create_app(cache=cache, token=TOKEN, runtime=self.runtime, cameras=FakeCameras())
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error",
                                                   timeout_keep_alive=30, limit_concurrency=32))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def start(self):
        self.thread.start()
        while not self.server.started:
            time.sleep(.02)

    def stop(self):
        self.server.should_exit = True
        self.thread.join(timeout=5)


# ----------------------------------------------------------------------------- runner
def make_provider(proxy_port):
    from app.core.config import Settings
    from app.services.providers import JetsonRosProvider
    settings = Settings(_env_file=None, robot_provider="jetson_ros", data_mode="live",
                        jetson_bridge_url=f"http://127.0.0.1:{proxy_port}", jetson_bridge_token=TOKEN,
                        bridge_timeout=1.2, bridge_poll_interval=.4)
    return JetsonRosProvider(settings)


def link_of(provider):
    if hasattr(provider, "link_state"):
        return provider.link_state()
    snap = provider.snapshot()  # legacy provider: offline <=> source unavailable
    return "OFFLINE" if snap.source == "unavailable" else "LIVE"


def run_scenario(name, provider, proxy, duration, events, camera=False, stop_at=None, recover_from=None):
    """Poll like the backend (0.4 s) while `events` [(t, fn)] mutate the proxy; sample link state."""
    stop_flag = threading.Event()
    rtts, fails, oks = [], 0, 0
    states = []
    stop_result = {}

    def poller():
        nonlocal fails, oks
        while not stop_flag.is_set():
            t0 = time.monotonic()
            before = getattr(provider, "received", 0)
            provider.poll()
            if getattr(provider, "received", 0) != before:
                oks += 1
                rtts.append((time.monotonic() - t0) * 1000)
            elif provider.error:
                fails += 1
            stop_flag.wait(max(0, .4 - (time.monotonic() - t0)))

    def viewer(channel):
        while not stop_flag.is_set():
            t0 = time.monotonic()
            try:
                provider.request("/camera/" + channel, "GET", None, True)
            except Exception:
                pass
            stop_flag.wait(max(0, .2 - (time.monotonic() - t0)))

    threads = [threading.Thread(target=poller, daemon=True)]
    if camera:
        threads += [threading.Thread(target=viewer, args=(c,), daemon=True) for c in ("rgb", "depth")]
    bytes0 = dict(proxy.bytes)
    start = time.monotonic()
    for t in threads:
        t.start()
    pending = sorted(events, key=lambda e: e[0])
    stop_done = stop_at is None
    while time.monotonic() - start < duration:
        now = time.monotonic() - start
        while pending and pending[0][0] <= now:
            pending.pop(0)[1]()
        if not stop_done and now >= stop_at:
            stop_done = True
            t0 = time.monotonic()
            res = provider.stop()
            stop_result = {"delivered": res.get("delivered"), "latency_ms": round((time.monotonic() - t0) * 1000, 1),
                           "attempts": res.get("attempts")}
        states.append((now, link_of(provider)))
        time.sleep(.05)
    stop_flag.set()
    for t in threads:
        t.join(timeout=5)
    for _, fn in pending:
        fn()
    elapsed = time.monotonic() - start
    # Link-state accounting from samples.
    flips, last = 0, None
    time_in = {}
    for i, (t, s) in enumerate(states):
        dt = (states[i + 1][0] if i + 1 < len(states) else elapsed) - t
        time_in[s] = time_in.get(s, 0) + dt
        if last is not None and s != last and s == "OFFLINE":
            flips += 1
        last = s
    rtts.sort()
    pct = (lambda q: round(rtts[min(len(rtts) - 1, int(q * (len(rtts) - 1) + .5))], 1) if rtts else None)
    down = proxy.bytes["down"] - bytes0["down"]
    up = proxy.bytes["up"] - bytes0["up"]
    out = {"polls_ok": oks, "polls_failed": fails, "rtt_ms": {"p50": pct(.5), "p95": pct(.95), "p99": pct(.99)},
           "offline_flips": flips, "seconds_in_state": {k: round(v, 1) for k, v in sorted(time_in.items())},
           "downlink_kbit_s": round(down * 8 / elapsed / 1000, 1), "uplink_kbit_s": round(up * 8 / elapsed / 1000, 1)}
    if stop_result:
        out["stop"] = stop_result
    if recover_from is not None:
        live = next((t for t, s in states if t >= recover_from and s == "LIVE"), None)
        out["recovery_ms_after_link_restored"] = None if live is None else round((live - recover_from) * 1000)
    return name, out


def recovery_after(provider, proxy_events_end, states_fn=None):
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend-root", default=str(ROOT / "backend"))
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--soak-min", type=float, default=0)
    args = parser.parse_args()
    sys.path.insert(0, args.backend_root)

    bridge_port = free_port()
    bridge = BridgeServer(bridge_port)
    bridge.start()
    proxy = FaultProxy(bridge_port)
    proxy.start()
    provider = make_provider(proxy.port)
    results = {"backend_root": args.backend_root}

    def setp(**kw):
        return lambda: [setattr(proxy, k, v) for k, v in kw.items()]

    scenarios = [
        ("01_normal", 8, [], False, 4),
        ("02_rtt_300ms", 8, [(0, setp(latency_s=.15)), (8, setp(latency_s=0.))], False, 4),
        ("02b_rtt_500ms", 8, [(0, setp(latency_s=.25)), (8, setp(latency_s=0.))], False, 4),
        ("04_bw_1mbps_with_2_cameras", 10, [(0, setp(bandwidth_bps=1_000_000)), (10, setp(bandwidth_bps=None))], True, 6),
        ("04b_bw_3mbps_with_2_cameras", 10, [(0, setp(bandwidth_bps=3_000_000)), (10, setp(bandwidth_bps=None))], True, 6),
        ("05a_blackout_2s", 10, [(3, setp(blackout=True)), (5, setp(blackout=False))], False, None),
        ("05b_blackout_5s", 14, [(3, setp(blackout=True)), (8, setp(blackout=False))], False, 5),
        ("05c_blackout_30s", 40, [(3, setp(blackout=True)), (33, setp(blackout=False))], False, 10),
        ("05d_blackout_60s", 72, [(3, setp(blackout=True)), (63, setp(blackout=False))], False, None),
        ("06_reset_every_2s", 10, [(t, proxy.reset_all) for t in (1, 3, 5, 7, 9)], False, 5.05),
    ]
    restored = {"05a_blackout_2s": 5, "05b_blackout_5s": 8, "05c_blackout_30s": 33, "05d_blackout_60s": 63}
    for name, duration, events, camera, stop_at in scenarios:
        if args.only and name not in args.only:
            continue
        key, row = run_scenario(name, provider, proxy, duration, events, camera, stop_at, restored.get(name))
        results[key] = row
        time.sleep(1.5)  # settle (recover) between scenarios

    if not args.only or "07_bridge_restart" in args.only:
        # Bridge restart: process replaced on the same port; provider must reconnect and notice.
        def restart():
            bridge.stop()
            new = BridgeServer(bridge_port)
            new.start()
            results["_restarted_bridge"] = True
        _, row = run_scenario("07_bridge_restart", provider, proxy, 10, [(3, restart)], False, None)
        if hasattr(provider, "metrics"):
            row["bridge_restarts_detected"] = provider.metrics.summary()["counters"].get("bridge_restarts")
        results["07_bridge_restart"] = row

    if args.soak_min:
        def chaos():
            proxy.latency_s = random.choice([0, .05, .15, .25])
            proxy.bandwidth_bps = random.choice([None, 3_000_000, 1_000_000])
        events = [(t, chaos) for t in range(0, int(args.soak_min * 60), 20)]
        events += [(t, setp(blackout=True)) for t in range(30, int(args.soak_min * 60), 300)]
        events += [(t + 4, setp(blackout=False)) for t in range(30, int(args.soak_min * 60), 300)]
        _, row = run_scenario("20_soak", provider, proxy, args.soak_min * 60, events, True, None)
        import resource
        row["max_rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
        results["20_soak"] = row

    if hasattr(provider, "metrics"):
        results["provider_counters"] = provider.metrics.summary()["counters"]
    print(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
