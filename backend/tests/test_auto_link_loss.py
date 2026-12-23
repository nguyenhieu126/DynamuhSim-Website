"""A lost Auto heartbeat must not cancel the goal while the Jetson still holds the lease."""
from io import BytesIO
from urllib.error import HTTPError

import pytest
from app.api.control import Command, Heartbeat
from app.core.config import Settings
from app.services.control import OperatorControl
from test_control_api import Bridge


class Link(Bridge):
    error = None

    def snapshot(self):
        from app.schemas.robot import Navigation, Telemetry
        snap = super().snapshot()
        snap.telemetry = Telemetry(navigation=Navigation(acquireEnabled=True, goalSubmissionEnabled=True))
        return snap

    def request(self, path, method='GET', body=None):
        if path != '/control/claim' and self.error:
            raise self.error
        return super().request(path, method, body)


@pytest.fixture
def setup():
    now = [100.]
    bridge = Link()
    control = OperatorControl(Settings(robot_provider='jetson_ros', enable_live_control=True, enable_navigation=True),
                              bridge, clock=lambda: now[0], wall=lambda: now[0])
    seq = [0]

    def beat(after=.35, body=Heartbeat, **extra):
        now[0] += after
        seq[0] += 1
        return control.command('me', body(sequence=seq[0], issuedAtMs=now[0] * 1000, **extra), body is Heartbeat)
    return control, bridge, beat


def stops(bridge):
    return [path for path, _ in bridge.calls].count('/control/stop')


@pytest.mark.parametrize('error', [ConnectionResetError(), TimeoutError()])
def test_single_link_error_keeps_auto_ownership(setup, error):
    control, bridge, beat = setup
    control.claim('me', 'autonomous')
    assert beat()['accepted']
    bridge.error = error
    assert beat() == {'accepted': False, 'linkError': True}
    bridge.error = None
    assert beat()['accepted'] and control.owner == 'me' and stops(bridge) == 0


def test_outage_longer_than_the_acknowledged_lease_still_stops(setup):
    control, bridge, beat = setup
    control.claim('me', 'autonomous')
    beat()
    bridge.error = TimeoutError()
    survived = 0
    with pytest.raises(TimeoutError):
        for _ in range(20):
            beat()
            survived += 1
    assert survived == 8  # 8 * 0.35 s < 3 s lease
    assert control.owner is None and stops(bridge) == 1


def test_jetson_rejection_and_manual_frames_stay_strict(setup):
    control, bridge, beat = setup
    control.claim('me', 'autonomous')
    beat()
    bridge.error = HTTPError('/control/heartbeat', 423, 'Locked', {}, BytesIO(b'{}'))
    with pytest.raises(HTTPError):
        beat()
    assert control.owner is None and stops(bridge) == 1
    for body, extra in ((Heartbeat, {}), (Command, dict(vx=.1, vy=0., wz=0.))):
        bridge.error = None
        control.claim('me', 'manual')
        bridge.error = ConnectionResetError()
        with pytest.raises(ConnectionResetError):
            beat(.05, body, **extra)
        assert control.owner is None
    assert stops(bridge) == 3
