from types import SimpleNamespace
import pytest

from dynamuhsim_control.arbiter import Arbiter
from jetson_bridge.runtime import ControlRuntime


class _FakeCache:
    def __init__(self, clock):
        self.clock = clock
        self.wall = lambda: 1700000000.0
        self.samples = {}
        self.lock = None

    def snapshot(self):
        return SimpleNamespace(
            telemetry=SimpleNamespace(navigation=SimpleNamespace(acquireEnabled=True))
        )


def test_autonomous_lease_tolerates_wifi_stall_while_manual_stays_strict(monkeypatch):
    monkeypatch.setenv("PBL6_MAX_LEASE_MS", "1000")
    monkeypatch.setenv("PBL6_AUTO_LEASE_MS", "3000")

    now = [100.0]
    clock = lambda: now[0]
    policy = Arbiter(enabled=True, limits=(0.5, 0.5, 1.5), timeout=0.5, clock=clock)
    policy.connectivity(True)

    runtime = ControlRuntime(_FakeCache(clock))
    runtime.node = SimpleNamespace(policy=policy)

    claimed = runtime.claim("autonomous")
    lease = claimed["lease"]

    # 1.5 s Wi-Fi stall (exceeds 0.5 s policy timeout & 1.0 s manual lease, within 3.0 s auto grace)
    now[0] += 1.5
    assert policy.status()["state"] == "AUTONOMOUS"

    # Delayed heartbeat from the start of the stall is dropped without aborting autonomous control
    stale_hb = SimpleNamespace(
        lease=lease, sequence=1, dropSuperseded=True,
        expiresAtMonotonicMs=(now[0] - 0.2) * 1000.0,
    )
    assert runtime.command(stale_hb, heartbeat=True) == {"accepted": False, "superseded": True}
    assert policy.status()["state"] == "AUTONOMOUS"

    # Fresh heartbeat right behind it renews the 3.0 s autonomous grace window
    fresh_hb = SimpleNamespace(
        lease=lease, sequence=2, dropSuperseded=True,
        expiresAtMonotonicMs=(now[0] + 0.9) * 1000.0,
    )
    res = runtime.command(fresh_hb, heartbeat=True)
    assert res["accepted"] is True
    assert policy.deadline == pytest.approx(now[0] + 3.0)

    # True >3.0 s network loss still expires safely
    now[0] += 3.1
    assert policy.status()["state"] == "STOPPED"
    assert policy.reason == "Control dead-man expired"

    # Manual mode still uses strict short dead-man (0.5 s policy timeout)
    m_claimed = runtime.claim("manual")
    assert m_claimed["source"] == "manual"
    now[0] += 0.6
    assert policy.status()["state"] == "STOPPED"
    assert policy.reason == "Control dead-man expired"
