"""Mock Nav2 action transport, exercise the real bridge cache and ownership policy."""
import sys
from types import SimpleNamespace as NS

import pytest

from app.schemas.robot import Snapshot
from dynamuhsim_control.arbiter import Arbiter
from jetson_bridge.navigation import NavigationAdapter
from jetson_bridge.telemetry import TelemetryCache


class Future:
    def __init__(self, value=None):
        self.value = value
        self.callbacks = []

    def result(self):
        return self.value

    def add_done_callback(self, callback):
        self.callbacks.append(callback)
        if self.value is not None:
            callback(self)

    def complete(self, value):
        self.value = value
        for callback in self.callbacks:
            callback(self)


class Goal:
    def __init__(self):
        self.pose = NS(header=NS(frame_id="", stamp=None),
                       pose=NS(position=NS(x=0., y=0.), orientation=NS(z=0., w=1.)))


class NavClient:
    def server_is_ready(self):
        return True

    def send_goal_async(self, goal, feedback_callback):
        self.future = Future()
        return self.future


class Handle:
    accepted = True

    def __init__(self, goal_id, immediate=None):
        self.goal_id = NS(uuid=bytes.fromhex(goal_id))
        self.result_future = Future(immediate)

    def get_result_async(self):
        return self.result_future

    def cancel_goal_async(self):
        return Future()


@pytest.fixture
def navigation(monkeypatch):
    monkeypatch.setitem(sys.modules, "nav2_msgs.action", NS(NavigateToPose=NS(Goal=Goal)))
    cache = TelemetryCache()
    policy = Arbiter(enabled=True, clock=lambda: 100.)
    policy.connectivity(True)
    client = NavClient()
    node = NS(nav_client=client, get_clock=lambda: NS(now=lambda: NS(to_msg=lambda: None)))
    adapter = NavigationAdapter(node, cache, policy, enabled=True)

    def submit(goal_id="1234567890abcdef1234567890abcdef", immediate=None, accept=True):
        lease = policy.claim("autonomous")
        with monkeypatch.context() as patch:
            patch.setattr(cache, "snapshot", lambda: NS(
                telemetry=NS(navigation=NS(goalSubmissionEnabled=True))))
            adapter.submit(lease, 1, 2, 90)
        handle = Handle(goal_id, immediate)
        if accept:
            client.future.complete(handle)
        return handle

    return adapter, policy, cache, client, submit


def result(status=4, error=0):
    return NS(status=status, result=NS(error_code=error))


def test_only_owned_success_is_retained_and_serializes(navigation):
    _, policy, cache, _, submit = navigation
    handle = submit()
    assert cache.snapshot().model_dump().get("navigationCompletions", []) == []
    handle.result_future.complete(result())
    parsed = Snapshot.model_validate_json(cache.snapshot().model_dump_json())
    completion, = parsed.navigationCompletions
    assert completion.goalId == "1234567890abcdef1234567890abcdef"
    assert completion.goal.model_dump() == {"x": 1., "y": 2., "yaw": 90.}
    assert completion.startedAt.tzinfo and completion.startedAt <= completion.completedAt
    assert policy.lease is None
    # Repeated callback, subsequent goal submission and repeated snapshot polls
    # must preserve one stable event for this completed goal.
    second = submit("abcdef1234567890abcdef1234567890")
    handle.result_future.complete(result())
    assert policy.lease is not None
    second.result_future.complete(result())
    assert [event.goalId for event in cache.snapshot().navigationCompletions] == [
        completion.goalId, "abcdef1234567890abcdef1234567890"]


def test_aborted_goal_is_reported_as_aborted_never_as_success(navigation):
    _, _, cache, _, submit = navigation
    submit().result_future.complete(result(6, 0))
    completion, = cache.snapshot().navigationCompletions
    assert completion.status == "ABORTED" and completion.reason == "Aborted"


@pytest.mark.parametrize("status,error", [(5, 0), (4, 99), (0, 0)])
def test_non_success_result_does_not_produce_completion(navigation, status, error):
    _, _, cache, _, submit = navigation
    handle = submit()
    handle.result_future.complete(result(status, error))
    assert cache.snapshot().navigationCompletions == []


@pytest.mark.parametrize("stop", ["cancel", "stop", "disconnect", "expired", "before_acceptance"])
def test_success_after_ownership_loss_does_not_produce_completion(navigation, stop):
    adapter, policy, cache, client, submit = navigation
    handle = submit(accept=stop != "before_acceptance")
    if stop == "cancel":
        adapter.cancel()
    elif stop == "disconnect":
        policy.connectivity(False)
    elif stop == "expired":
        policy.clock = lambda: 101.
    else:
        policy.stop("Operator STOP")
        if stop == "before_acceptance":
            client.future.complete(handle)
    handle.result_future.complete(result())
    assert cache.snapshot().navigationCompletions == []


def test_rejected_goal_does_not_produce_completion(navigation):
    adapter, policy, cache, client, submit = navigation
    handle = submit(accept=False)
    handle.accepted = False
    client.future.complete(handle)
    assert cache.snapshot().navigationCompletions == []
    assert adapter.handle is None
    assert policy.lease is None


def test_immediate_result_cannot_restore_motion(navigation):
    adapter, policy, cache, _, submit = navigation
    submit(immediate=result())
    assert len(cache.snapshot().navigationCompletions) == 1
    assert adapter.handle is None
    assert policy.lease is None
    assert not policy.auto_authorized


@pytest.mark.parametrize("status,error,text", [(4, 0, "Succeeded"), (6, 105, "Aborted (Nav2 error 105)")])
def test_heartbeat_after_goal_end_is_a_normal_end_not_http_423(navigation, status, error, text):
    from jetson_bridge.runtime import ControlRuntime
    adapter, policy, cache, _, submit = navigation
    runtime = ControlRuntime(cache)
    runtime.node, runtime.navigation = NS(policy=policy), adapter
    handle = submit()
    lease = policy.lease
    handle.result_future.complete(result(status, error))
    late = NS(lease=lease, sequence=309, expiresAtMonotonicMs=100_500., dropSuperseded=True)
    reply = runtime.command(late, heartbeat=True)
    assert reply["ended"] is True and reply["navigationResult"] == text
    # Only that finished lease's heartbeat qualifies: strangers and motion stay locked.
    with pytest.raises(PermissionError):
        runtime.command(NS(**{**vars(late), "lease": "x" * 43}), heartbeat=True)
    with pytest.raises(PermissionError):
        runtime.command(NS(**vars(late), vx=.1, vy=0., wz=0.))
    assert policy.lease is None


def test_operator_stop_is_not_reported_as_goal_end(navigation):
    adapter, policy, cache, _, submit = navigation
    handle = submit()
    policy.stop("Operator STOP requested")
    handle.result_future.complete(result(5))
    assert adapter.ended_lease is None
