import asyncio
from types import SimpleNamespace as NS

import pytest

from app.services.camera import CameraRelay, FRAME_PERIOD
from jetson_bridge import camera


def test_concurrent_viewers_share_channel_fetches_and_failures():
    calls=[]
    def request(path,*args):
        calls.append(path)
        if path.endswith('depth'):
            raise OSError('offline')
        return b'\xff\xd8frame'
    async def check():
        relay=CameraRelay(NS(request=request))
        assert await asyncio.gather(*(relay.read('rgb') for _ in range(10))) == [b'\xff\xd8frame']*10
        assert await asyncio.gather(*(relay.read('depth') for _ in range(10))) == [None]*10
        assert calls==['/camera/rgb','/camera/depth']
        await asyncio.sleep(FRAME_PERIOD+.01)
        assert await relay.read('rgb')==b'\xff\xd8frame'
        assert calls.count('/camera/rgb')==2
    asyncio.run(check())


@pytest.mark.parametrize("fps,expected", [(None,5), (2,2), (5,5), (15,5), (30,5)])
def test_encoder_uses_remaining_preview_budget(monkeypatch, fps, expected):
    monkeypatch.delenv("PBL6_CAMERA_FPS", raising=False)
    clock=[0.]
    waits=[]
    monkeypatch.setattr(camera,'time',NS(monotonic=lambda:clock[0]))
    cache=NS(store=lambda *a:None,lock=__import__('threading').Lock(),discovery={},invalidate=lambda *a:None)
    frame=NS(header=NS(stamp=None),width=1,height=1,data=b'x')
    def encode(*args):
        clock[0]+=.02
        return b'\xff\xd8frame'
    worker=camera.CameraFrames(cache,encoder=encode,fps=fps)
    class Stop:
        def is_set(self): return len(waits)>=3
        def wait(self,delay):
            waits.append(delay)
            clock[0]+=delay
            worker.submit('rgb',frame)
    worker.stopped=Stop()
    worker.submit('rgb',frame)
    worker.run()
    assert waits==pytest.approx([1/expected-.02]*3)
    assert clock[0]==pytest.approx(3/expected)


@pytest.mark.parametrize('fps',[0,31,float('nan')])
def test_invalid_encode_rate_rejected(fps):
    with pytest.raises(ValueError):
        camera.CameraFrames(None,fps=fps)


@pytest.mark.parametrize('channel', ['rgb', 'depth'])
def test_camera_freshness_does_not_build_full_snapshot(monkeypatch, channel):
    from jetson_bridge.telemetry import TelemetryCache

    now = 1.
    cache = TelemetryCache(clock=lambda: now, wall=lambda: 1000.)
    cache.ros_ok = True
    cache.store(channel, True, require_stamp=False)
    fetch = camera.CameraFrames(cache)
    fetch.frames[channel] = (b'\xff\xd8jpeg', camera.time.monotonic())

    def unexpected_snapshot():
        raise AssertionError("A JPEG request rebuilt map and navigation telemetry")

    monkeypatch.setattr(cache, 'snapshot', unexpected_snapshot)
    assert fetch.read(channel) == b'\xff\xd8jpeg'
    now += 1.01
    assert fetch.read(channel) is None


def test_preview_rates_and_channel_cache(monkeypatch):
    from app.services import camera as relay_module
    now = [0.0]
    calls = []
    monkeypatch.setattr(relay_module, "time", NS(monotonic=lambda: now[0]))

    def request(path, *args):
        calls.append(path)
        return b'\xff\xd8frame'

    async def check():
        relay = CameraRelay(NS(request=request))
        for t in [0, .1, .201, .3, .402, .5, .603, .7, .804, .99]:
            now[0] = t
            await asyncio.gather(relay.read('rgb'), relay.read('rgb'), relay.read('depth'))

    asyncio.run(check())
    assert calls.count('/camera/rgb') == 5
    assert calls.count('/camera/depth') == 5


@pytest.mark.parametrize("channel,encoding,channels,width,height", [
    ("rgb", "rgb8", 3, 416, 312), ("depth", "16UC1", 2, 320, 240),
])
def test_preview_is_bounded_without_mutating_ros_image(channel, encoding, channels, width, height):
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    data = bytes(640 * 480 * channels)
    msg = NS(width=640, height=480, step=640*channels, data=data, encoding=encoding, is_bigendian=False)
    jpeg = camera.encode_image(msg, channel)
    assert cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR).shape[:2] == (height, width)
    assert msg.data is data and (msg.width, msg.height) == (640, 480)
