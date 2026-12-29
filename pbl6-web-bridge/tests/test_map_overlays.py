import math
from types import SimpleNamespace
import pytest

from jetson_bridge.telemetry import TelemetryCache


def _grid_msg(width=2, height=2, cells=(0, 100, 0, 50), sec=0):
    return SimpleNamespace(
        header=SimpleNamespace(frame_id="map", stamp=SimpleNamespace(sec=sec, nanosec=0)),
        info=SimpleNamespace(
            width=width,
            height=height,
            resolution=0.05,
            origin=SimpleNamespace(
                position=SimpleNamespace(x=0.0, y=0.0, z=0.0),
                orientation=SimpleNamespace(x=0.0, y=0.0, z=0.0, w=1.0),
            ),
        ),
        data=list(cells),
    )


def test_keepout_costmap_and_social_tracks_odom_to_map():
    now = [100.0]
    wall = [1700000000.0]
    cache = TelemetryCache(clock=lambda: now[0], wall=lambda: wall[0])
    cache.ros_ok = True
    cache.graph_at = now[0]

    # Latched keepout mask (stamp=0) and global costmap
    cache.receive("keepout", _grid_msg(cells=(0, 100, 0, 100), sec=0))
    cache.receive("costmap", _grid_msg(cells=(0, 50, 99, 100), sec=int(wall[0])))

    # map -> odom: translate (+1.0, +2.0) and rotate +90 deg CCW
    cache.set_map_from_odom(1.0, 2.0, math.pi / 2.0)

    def pt(x, y):
        return SimpleNamespace(x=x, y=y, z=0.0)

    def marker(mid, ns, action=0, x=0.0, y=0.0, points=(), text="", frame="odom"):
        return SimpleNamespace(
            header=SimpleNamespace(frame_id=frame),
            id=mid,
            ns=ns,
            action=action,
            pose=SimpleNamespace(position=pt(x, y)),
            points=[pt(px, py) for px, py in points],
            text=text,
        )

    # Person #7 moving along +x in odom -> becomes +y in map (+90 deg heading)
    markers = SimpleNamespace(markers=[
        marker(0, "", action=3),  # DELETEALL ignored
        marker(7, "current", x=1.0, y=0.0),
        marker(7, "history", points=[(0.5, 0.0), (1.0, 0.0)]),
        marker(7, "forecast", points=[(1.0, 0.0), (1.5, 0.0), (2.0, 0.0)]),
        marker(7, "id", text="#7 AI forecast"),
        marker(9, "warming", x=0.0, y=1.0),
    ])
    cache.receive("social_paths", markers)

    snap = cache.snapshot()
    assert snap.telemetry.keepoutMap is not None
    assert snap.telemetry.keepoutMap.cells == [0, 100, 0, 100]
    assert snap.telemetry.costmap is not None
    assert snap.telemetry.costmap.cells == [0, 50, 99, 100]
    assert snap.telemetry.aiAvailable is True
    assert len(snap.telemetry.socialTracks) == 2

    t7 = snap.telemetry.socialTracks[0]
    assert t7.id == 7
    assert t7.warming is False and t7.held is False
    # odom (1, 0) rotated +90 deg -> (0, 1) + (1, 2) = (1.0, 3.0)
    assert t7.position == pytest.approx((1.0, 3.0), abs=1e-2)
    assert t7.predicted[-1] == pytest.approx((1.0, 4.0), abs=1e-2)
    assert t7.heading == pytest.approx(90.0, abs=0.5)

    t9 = snap.telemetry.socialTracks[1]
    assert t9.id == 9
    assert t9.warming is True
    # odom (0, 1) rotated +90 deg -> (-1, 0) + (1, 2) = (0.0, 2.0)
    assert t9.position == pytest.approx((0.0, 2.0), abs=1e-2)


def test_fused_markers_odom_to_map_and_metadata():
    now = [100.0]
    wall = [1700000000.0]
    cache = TelemetryCache(clock=lambda: now[0], wall=lambda: wall[0])
    cache.ros_ok = True
    cache.graph_at = now[0]
    # map -> odom: translate (+1.0, +2.0), rotate +90 deg CCW
    cache.set_map_from_odom(1.0, 2.0, math.pi / 2.0)

    def pt(x, y):
        return SimpleNamespace(x=x, y=y, z=0.0)

    def mk(mid, ns, action=0, x=0.0, y=0.0, sx=0.5, points=(), text="", frame="odom"):
        return SimpleNamespace(
            header=SimpleNamespace(frame_id=frame),
            id=mid,
            ns=ns,
            action=action,
            pose=SimpleNamespace(position=pt(x, y)),
            scale=SimpleNamespace(x=sx, y=sx, z=0.5),
            points=[pt(px, py) for px, py in points],
            text=text,
        )

    msg = SimpleNamespace(markers=[
        mk(0, "", action=3),
        mk(5, "fused_body", x=1.0, y=0.0, sx=0.60),
        mk(5, "fused_velocity", points=[(1.0, 0.0), (1.8, 0.0)]),
        mk(5, "fused_label", text="#5 PERSON DYNAMIC 0.80m/s [L+C 92%]"),
        mk(2, "fused_body", x=0.0, y=1.0, sx=0.40),
        mk(2, "fused_label", text="#2 OBJ STATIC [L]"),
    ])
    cache.receive("fused_markers", msg)
    snap = cache.snapshot()
    assert snap.telemetry.aiAvailable is True
    assert len(snap.telemetry.fusedObjects) == 2

    o2 = snap.telemetry.fusedObjects[0]
    assert o2.id == 2 and o2.label == "object" and o2.motion == "static" and o2.sources == "L"
    assert o2.position == pytest.approx((0.0, 2.0), abs=1e-2)
    assert o2.radius == pytest.approx(0.20, abs=1e-2)

    o5 = snap.telemetry.fusedObjects[1]
    assert o5.id == 5 and o5.label == "person" and o5.motion == "dynamic"
    assert o5.sources == "L+C" and o5.confidence == 92
    assert o5.position == pytest.approx((1.0, 3.0), abs=1e-2)
    assert o5.speed == pytest.approx(0.80, abs=1e-2)
    assert o5.heading == pytest.approx(90.0, abs=0.5)


def test_oversized_school_map_downsamples_to_fit_schema():
    now = [100.0]
    wall = [1700000000.0]
    cache = TelemetryCache(clock=lambda: now[0], wall=lambda: wall[0])
    cache.ros_ok = True
    cache.graph_at = now[0]
    # Simulate e2_tang1_01.pgm dimensions (2120 x 697 = 1,477,640 > 262,144)
    w, h = 2120, 697
    cells = [-1] * (w * h)
    cells[10 * w + 10] = 100  # wall pixel must be preserved by max-pooling
    cells[20 * w + 20] = 0    # free pixel must be preserved over unknown
    msg = SimpleNamespace(
        header=SimpleNamespace(frame_id="map", stamp=SimpleNamespace(sec=int(wall[0]), nanosec=0)),
        info=SimpleNamespace(
            width=w, height=h, resolution=0.03,
            origin=SimpleNamespace(
                position=SimpleNamespace(x=-4.244, y=-7.514, z=0.0),
                orientation=SimpleNamespace(x=0.0, y=0.0, z=0.0, w=1.0),
            ),
        ),
        data=cells,
    )
    cache.receive("map", msg)
    cache.receive("keepout", msg)
    cache.receive("costmap", msg)
    snap = cache.snapshot()
    assert snap.telemetry.map is not None
    assert snap.telemetry.keepoutMap is not None
    assert snap.telemetry.costmap is not None
    g = snap.telemetry.map
    assert g.width * g.height <= 65536
    assert g.resolution == pytest.approx(0.15, abs=1e-4)
    assert g.cells[(10 // 5) * g.width + (10 // 5)] == 100
    assert g.cells[(20 // 5) * g.width + (20 // 5)] == 0
    raw = snap.model_dump_json().encode()
    assert len(raw) < 1_000_000, f"Snapshot too big: {len(raw)} bytes"


def test_missing_optional_overlays_do_not_emit_warning_events():
    cache = TelemetryCache()
    snap = cache.snapshot()
    event_ids = {ev.id for ev in snap.events}
    assert not ({"keepout", "costmap", "social_paths", "fused_markers"} & event_ids)


def _decision(**changes):
    fields = {"header": SimpleNamespace(frame_id="odom", stamp=SimpleNamespace(sec=1700000000, nanosec=0)), "action": "SIDE_LEFT", "track_id": 3,
              "ttc_s": 1.84, "conflict_probability": 0.6, "risk": 0.42, "risk_after": 0.05, "group": True, "stuck_s": 4.25, "escape": "SIDE_LEFT"}
    return SimpleNamespace(**{**fields, **changes})


def _cache():
    cache = TelemetryCache(clock=lambda: 100.0, wall=lambda: 1700000000.0)
    cache.ros_ok, cache.graph_at = True, 100.0
    return cache


def test_social_decision_reaches_the_snapshot():
    cache = _cache()
    assert cache.snapshot().telemetry.socialDecision is None
    cache.receive("social_decision", _decision())
    snap = cache.snapshot()
    d = snap.telemetry.socialDecision
    assert (d.action, d.trackId, d.timeToMeeting, d.conflict, d.risk, d.riskAfter, d.group, d.stuckSeconds, d.escape) == (
        "SIDE_LEFT", 3, 1.84, 0.6, 0.42, 0.05, True, 4.25, "SIDE_LEFT")
    assert not any(event.id == "social_decision" for event in snap.events)  # optional: no warning when it is missing


def test_social_decision_of_an_older_workspace_and_unknown_values():
    cache, old = _cache(), _decision(track_id=0, ttc_s=-1.0, conflict_probability=float("nan"))
    for name in ("risk", "risk_after", "group", "stuck_s", "escape"):
        delattr(old, name)
    cache.receive("social_decision", old)
    d = cache.snapshot().telemetry.socialDecision
    assert (d.trackId, d.timeToMeeting, d.conflict, d.risk, d.riskAfter, d.group, d.stuckSeconds, d.escape) == (None,) * 5 + (False, 0.0, "")


def test_social_decision_only_goes_to_a_backend_that_knows_it():
    import json
    from jetson_bridge.service import serialize_snapshot

    cache = _cache()
    cache.receive("social_decision", _decision())
    assert "socialDecision" not in json.loads(serialize_snapshot(cache))["telemetry"]
    assert json.loads(serialize_snapshot(cache, features={"social"}))["telemetry"]["socialDecision"]["escape"] == "SIDE_LEFT"
