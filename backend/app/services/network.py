"""Dedicated thread pools and the network profile (NORMAL / LOW_BANDWIDTH / AUTO).

Thread pools are split by priority so a slow Jetson link cannot starve safety work:
  SAFETY  - STOP, release and the backend dead-man watchdog (never shares threads)
  CONTROL - heartbeat / command / claim / goal requests to the Jetson bridge
  POLL    - the single /snapshot poller
Everything else (camera relay, auth, database) keeps the default pools.
"""
import asyncio
import functools
import time
from concurrent.futures import ThreadPoolExecutor

SAFETY = ThreadPoolExecutor(max_workers=3, thread_name_prefix="pbl6-safety")
CONTROL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="pbl6-control")
POLL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pbl6-poll")


async def run_in(executor, fn, *args, **kwargs):
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(executor, functools.partial(fn, *args, **kwargs))


# Starting values for benchmarking (see docs/NETWORK_RELIABILITY_REPORT.md), not hard limits.
PROFILES = {
    "NORMAL": {"ws_hz": 2.0, "camera_fps": 5.0, "min_poll_s": .2},
    "LOW_BANDWIDTH": {"ws_hz": 1.0, "camera_fps": 2.0, "min_poll_s": .5},
}


class NetworkProfile:
    """Resolve effective rates. AUTO degrades on measured loss/latency and recovers with hysteresis."""

    DEGRADE_FAILURE_RATIO = .10
    DEGRADE_RTT_P95_MS = 400.
    RECOVER_RTT_P95_MS = 200.
    HOLD_S = 15.

    def __init__(self, settings, metrics=None, clock=time.monotonic):
        self.settings, self.metrics, self.clock = settings, metrics, clock
        self.configured = getattr(settings, "network_profile", "NORMAL")
        self.auto_state = "NORMAL"
        self.changed_at = clock()

    def name(self):
        if self.configured != "AUTO":
            return self.configured
        if self.metrics is None:
            return self.auto_state
        now = self.clock()
        if now - self.changed_at < self.HOLD_S:
            return self.auto_state
        failures, p95 = self.metrics.failure_ratio(), self.metrics.rtt_p95()
        if self.auto_state == "NORMAL" and (failures >= self.DEGRADE_FAILURE_RATIO
                                            or (p95 is not None and p95 >= self.DEGRADE_RTT_P95_MS)):
            self.auto_state, self.changed_at = "LOW_BANDWIDTH", now
        elif self.auto_state == "LOW_BANDWIDTH" and failures == 0 and p95 is not None and p95 < self.RECOVER_RTT_P95_MS:
            self.auto_state, self.changed_at = "NORMAL", now
        return self.auto_state

    def values(self):
        return PROFILES[self.name()]

    def ws_period(self):
        hz = getattr(self.settings, "telemetry_ws_hz", None) or self.values()["ws_hz"]
        return 1. / hz

    def camera_period(self):
        fps = getattr(self.settings, "camera_relay_fps", None) or self.values()["camera_fps"]
        return 1. / fps

    def poll_interval(self):
        return max(self.settings.bridge_poll_interval, self.values()["min_poll_s"])

    def describe(self):
        return {"configured": self.configured, "effective": self.name(), "wsPeriodS": round(self.ws_period(), 3),
                "cameraPeriodS": round(self.camera_period(), 3), "pollIntervalS": round(self.poll_interval(), 3)}
