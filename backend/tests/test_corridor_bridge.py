from concurrent.futures import Future
from types import SimpleNamespace as NS

import pytest

from backend.app.schemas.robot import Pose
from dynamuhsim_control.arbiter import Arbiter
from jetson_bridge.navigation import NavigationAdapter
from jetson_bridge.runtime import ControlRuntime
from jetson_bridge.telemetry import TelemetryCache


def test_school_map_and_amcl_survive_idle_but_require_live_scan_and_tf():
    now = [10_000.0]
    cache = TelemetryCache(clock=lambda: now[0], wall=lambda: now[0])
    cache.ros_ok = cache.latched_map = True
    stamp = NS(sec=int(now[0]), nanosec=0)
    origin = NS(position=NS(x=-6.047, y=-7.155), orientation=NS(x=0, y=0, z=0, w=1))
    cache.receive('map', NS(
        header=NS(frame_id='map', stamp=stamp),
        info=NS(width=1077, height=355, resolution=0.03, origin=origin),
        data=[0] * (1077 * 355),
    ))
    cache.store('localization', True, stamp)

    now[0] += 86_401
    cache.graph_at = now[0]
    fresh = NS(sec=int(now[0]), nanosec=0)
    cache.store('tf', Pose(x=0, y=0, yaw=0), fresh)
    cache.store('lidar', None, fresh)
    snapshot = cache.snapshot()
    assert snapshot.telemetry.navigation.localized
    assert len(snapshot.telemetry.map.cells) == 382_335

    now[0] += 1.1
    cache.graph_at = now[0]
    assert not cache.snapshot().telemetry.navigation.localized
    cache.invalidate('map', 'Publisher unavailable')
    assert cache.snapshot().telemetry.map is None


def test_late_nav_reply_cannot_interrupt_manual_after_timeout(monkeypatch):
    import sys

    class Goal:
        def __init__(self):
            self.pose = NS(header=NS(frame_id='', stamp=None),
                           pose=NS(position=NS(x=0., y=0.), orientation=NS(z=0., w=1.)))

    monkeypatch.setitem(sys.modules, 'nav2_msgs.action', NS(NavigateToPose=NS(Goal=Goal)))
    now = [100.0]
    acceptance = Future()
    client = NS(server_is_ready=lambda: True, send_goal_async=lambda *args, **kwargs: acceptance)
    node = NS(nav_client=client, get_clock=lambda: NS(now=lambda: NS(to_msg=lambda: None)))
    cache = NS(snapshot=lambda: NS(telemetry=NS(navigation=NS(goalSubmissionEnabled=True))),
               navigation_result=None)
    policy = Arbiter(enabled=True, clock=lambda: now[0])
    policy.connectivity(True)
    lease = policy.claim('autonomous')
    adapter = NavigationAdapter(node, cache, policy, enabled=True, clock=lambda: now[0])
    runtime = ControlRuntime(cache)
    runtime.node = NS(policy=policy)
    runtime.navigation = adapter
    adapter.submit(lease, 1, 2, 0)

    with pytest.raises(PermissionError):
        runtime.claim('manual')
    now[0] += adapter.ACK_TIMEOUT_S
    adapter.check_pending_timeout()
    assert policy.output() == (0., 0., 0.)
    assert 'did not acknowledge' in cache.navigation_result
    with pytest.raises(PermissionError):
        runtime.claim('autonomous')

    manual = runtime.claim('manual')['lease']
    policy.submit(manual, 1, (.08, 0., 0.))
    canceled = Future()
    result = Future()
    cancels = []

    def request_cancel():
        cancels.append(True)
        return canceled

    acceptance.set_result(NS(accepted=True, get_result_async=lambda: result, cancel_goal_async=request_cancel))
    assert cancels == [True] and not policy.auto_authorized
    result.set_result(NS(status=5))
    canceled.set_result(NS(goals_canceling=[object()]))
    assert adapter.handle is None and cache.navigation_result == 'Canceled'
    assert policy.output() == (.08, 0., 0.)
