"""Bounded, per-process latest-frame relay shared by camera viewers."""
import asyncio
import time

from starlette.concurrency import run_in_threadpool

CAMERA_FPS = 15
FRAME_PERIOD = 1 / CAMERA_FPS


class CameraRelay:
    def __init__(self, bridge):
        self.bridge = bridge
        self.locks = {channel: asyncio.Lock() for channel in ('rgb', 'depth')}
        self.latest = {}

    async def read(self, channel):
        async with self.locks[channel]:
            now = time.monotonic()
            cached = self.latest.get(channel)
            # Include request time in the interval; do not add another full delay.
            if cached and now - cached[0] < FRAME_PERIOD:
                return cached[1]
            try:
                data = await run_in_threadpool(
                    self.bridge.request, '/camera/' + channel, 'GET', None, True,
                )
                if not data.startswith(b'\xff\xd8') or len(data) > 2_000_000:
                    raise ValueError('Invalid JPEG')
            except Exception:
                data = None
            # Cache failure too, so viewers cannot flood an offline bridge.
            self.latest[channel] = (now, data)
            return data
