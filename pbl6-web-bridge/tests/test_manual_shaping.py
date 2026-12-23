"""Manual speed cap/ramp and the default Auto lease, on the real Hardware arbiter."""
from types import SimpleNamespace as NS
import pytest

from dynamuhsim_control.arbiter import Arbiter
from jetson_bridge.runtime import ControlRuntime

LIMITS = (.88, .88, 4.4)  # Hardware control_owner.yaml


@pytest.fixture
def drive(monkeypatch):
    for name in ('PBL6_AUTO_LEASE_MS', 'PBL6_MANUAL_MAX_VX', 'PBL6_MANUAL_ACCEL_XY'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('PBL6_MAX_LEASE_MS', '1000')
    now = [50.]
    policy = Arbiter(enabled=True, limits=LIMITS, timeout=1., clock=lambda: now[0])
    policy.connectivity(True)
    cache = NS(snapshot=lambda: NS(telemetry=NS(navigation=NS(acquireEnabled=True))))
    runtime = ControlRuntime(cache)
    runtime.node = NS(policy=policy)
    state = NS(seq=0, lease=None)

    def claim(source='manual'):
        state.lease, state.seq = runtime.claim(source)['lease'], 0

    def send(vx=0., vy=0., wz=0., dt=.1, heartbeat=False, ahead=.8):
        now[0] += dt
        state.seq += 1
        runtime.command(NS(lease=state.lease, sequence=state.seq, vx=vx, vy=vy, wz=wz,
                           expiresAtMonotonicMs=(now[0] + ahead) * 1000), heartbeat)
        return policy.output()
    return NS(policy=policy, runtime=runtime, claim=claim, send=send)


def test_manual_ramps_up_to_the_cap_and_stops_at_once(drive):
    drive.claim()
    speeds = [drive.send(vx=.88)[0] for _ in range(6)]
    assert speeds == pytest.approx([.1, .2, .3, .4, .48, .48])
    assert drive.send() == (0., 0., 0.)
    assert drive.send(vx=.88)[0] == pytest.approx(.1)


def test_changing_direction_is_gradual_and_small_requests_are_exact(drive):
    drive.claim()
    for _ in range(6):
        drive.send(vx=.48)
    assert drive.send(vx=-.48)[0] == pytest.approx(.28)
    drive.send()
    assert drive.send(vx=.08) == pytest.approx((.08, 0., 0.))
    # A long gap between frames is not a licence to jump.
    assert drive.send(vx=.48, dt=.6)[0] == pytest.approx(.23)


def test_invalid_manual_velocity_still_stops(drive):
    drive.claim()
    for bad in (2., float('nan')):
        with pytest.raises(ValueError):
            drive.send(vx=bad)
        assert drive.policy.lease is None
        drive.claim()


def test_nav2_speed_is_not_capped_by_manual_limits(drive):
    drive.claim('autonomous')
    drive.policy.authorize_autonomous(drive.policy.lease)
    assert drive.policy.autonomous((.88, .88, 4.4)) and drive.policy.output() == LIMITS
    assert drive.runtime.manual_limits(drive.policy) == (.48, .35, 1.45)


def test_backend_auto_lease_is_accepted_without_extra_configuration(drive, monkeypatch):
    drive.claim('autonomous')
    drive.send(heartbeat=True, ahead=2.99)
    assert drive.policy.status()['state'] == 'AUTONOMOUS'
    monkeypatch.setenv('PBL6_AUTO_LEASE_MS', '0')
    with pytest.raises(ValueError, match='deadline'):
        drive.send(heartbeat=True, ahead=2.99)


def test_bad_manual_setting_fails_at_startup(monkeypatch):
    monkeypatch.setenv('PBL6_MANUAL_MAX_VX', '-1')
    with pytest.raises(ValueError, match='PBL6_MANUAL_MAX_VX'):
        ControlRuntime(None)
