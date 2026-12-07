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


def test_encoder_uses_remaining_15fps_budget(monkeypatch):
    clock=[0.]
    waits=[]
    monkeypatch.setattr(camera,'time',NS(monotonic=lambda:clock[0]))
    cache=NS(store=lambda *a:None,lock=__import__('threading').Lock(),discovery={},invalidate=lambda *a:None)
    frame=NS(header=NS(stamp=None),width=1,height=1,data=b'x')
    def encode(*args):
        clock[0]+=.02
        return b'\xff\xd8frame'
    worker=camera.CameraFrames(cache,encoder=encode,fps=15)
    class Stop:
        def is_set(self): return len(waits)>=3
        def wait(self,delay):
            waits.append(delay)
            clock[0]+=delay
            worker.submit('rgb',frame)
    worker.stopped=Stop()
    worker.submit('rgb',frame)
    worker.run()
    assert waits==pytest.approx([1/15-.02]*3)
    assert clock[0]==pytest.approx(.2)


@pytest.mark.parametrize('fps',[0,31,float('nan')])
def test_invalid_encode_rate_rejected(fps):
    with pytest.raises(ValueError):
        camera.CameraFrames(None,fps=fps)
