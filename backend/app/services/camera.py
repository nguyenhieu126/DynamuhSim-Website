"""Bounded, per-process latest-frame relay shared by camera viewers."""
import asyncio
import time

from starlette.concurrency import run_in_threadpool

CAMERA_FPS = 5
FRAME_PERIOD = 1 / CAMERA_FPS


class CameraRelay:
    def __init__(self, bridge, period=None):
        self.bridge = bridge
        # Callable so AUTO network profile can lower the preview rate at runtime.
        self.period = period or (lambda: FRAME_PERIOD)
        self.locks = {channel: asyncio.Lock() for channel in ('rgb', 'depth')}
        self.latest = {}
        self.stats = {'fetched': 0, 'shared': 0, 'failed': 0, 'bytes': 0}

    async def read(self, channel):
        async with self.locks[channel]:
            now = time.monotonic()
            cached = self.latest.get(channel)
            # Include request time in the interval; do not add another full delay.
            if cached and now - cached[0] < self.period():
                self.stats['shared'] += 1
                return cached[1]
            try:
                data = await run_in_threadpool(
                    self.bridge.request, '/camera/' + channel, 'GET', None, True,
                )
                if not data.startswith(b'\xff\xd8') or len(data) > 2_000_000:
                    raise ValueError('Invalid JPEG')
                self.stats['fetched'] += 1
                self.stats['bytes'] += len(data)
            except Exception:
                data = None
                self.stats['failed'] += 1
            # Cache failure too, so viewers cannot flood an offline bridge.
            self.latest[channel] = (now, data)
            return data
