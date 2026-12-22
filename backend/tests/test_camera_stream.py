from uuid import uuid4

import pytest
from fastapi import WebSocketException
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.auth import CurrentUser, require_user
from app.core.config import Settings
from app.db.models import Role
from app.main import create_app
from app.websocket import telemetry
from app.services.camera import FRAME_PERIOD


@pytest.fixture
def camera_app(monkeypatch):
    app = create_app(Settings(_env_file=None, database_url=None, database_url_direct=None,
                              robot_provider='jetson_ros'))
    calls = []
    def authorized():
        calls.append('auth')
        return CurrentUser(id=uuid4(), email='viewer@example.com', full_name='Viewer', role=Role.VIEWER)
    app.dependency_overrides[require_user] = authorized
    frames = []
    def request(*args):
        frames.append(args)
        return b'\xff\xd8frame'
    monkeypatch.setattr(app.state.robot.bridge, 'request', request)
    return app, calls, frames


def test_viewer_receives_frames_without_auth_for_every_frame(camera_app):
    app, calls, frames = camera_app
    with TestClient(app).websocket_connect('/ws/camera/rgb', headers={'origin':'http://localhost:8080'}) as ws:
        assert ws.receive_bytes() == b'\xff\xd8frame'
        assert len(frames) == 1  # No next fetch until client acknowledges.
        ws.send_text('next')
        assert ws.receive_bytes() == b'\xff\xd8frame'
        assert calls == ['auth']
        assert len(frames) == 2


@pytest.mark.parametrize('path,origin', [('/ws/camera/unknown','http://localhost:8080'),
                                       ('/ws/camera/rgb','https://untrusted.example')])
def test_invalid_channel_or_origin_rejected(camera_app,path,origin):
    app, _, frames = camera_app
    with pytest.raises(WebSocketDisconnect):
        with TestClient(app).websocket_connect(path,headers={'origin':origin}):
            pass
    assert frames == []


def test_anonymous_camera_rejected(camera_app):
    app, _, frames = camera_app
    app.dependency_overrides.clear()
    with pytest.raises(WebSocketDisconnect):
        with TestClient(app).websocket_connect('/ws/camera/rgb',headers={'origin':'http://localhost:8080'}):
            pass
    assert frames == []


def test_session_rechecked_and_revocation_closes_stream(camera_app,monkeypatch):
    app, _, _ = camera_app
    def revoked(connection):
        raise WebSocketException(code=1008)
    monkeypatch.setattr(telemetry,'require_user',revoked)
    monkeypatch.setattr(telemetry,'CAMERA_SESSION_RECHECK_SECONDS',.02)
    with TestClient(app).websocket_connect('/ws/camera/depth',headers={'origin':'http://localhost:8080'}) as ws:
        ws.receive_bytes()
        ws.send_text('next')
        with pytest.raises(WebSocketDisconnect) as error:
            ws.receive_bytes()
        assert error.value.code == 1008


def test_unavailable_frame_never_replays_old_image(camera_app,monkeypatch):
    app, _, _ = camera_app
    def unavailable(*args):
        raise OSError('offline')
    monkeypatch.setattr(app.state.robot.bridge,'request',unavailable)
    with TestClient(app).websocket_connect('/ws/camera/rgb',headers={'origin':'http://localhost:8080'}) as ws:
        assert ws.receive_json() == {'available':False}
        ws.send_text('invalid')
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_slow_auth_revalidation_does_not_block_frames(camera_app,monkeypatch):
    import threading
    import time
    app, _, _ = camera_app
    started, release = threading.Event(), threading.Event()
    def slow_auth(connection):
        started.set()
        release.wait(2)
    monkeypatch.setattr(telemetry,'require_user',slow_auth)
    monkeypatch.setattr(telemetry,'CAMERA_SESSION_RECHECK_SECONDS',.01)
    try:
        with TestClient(app).websocket_connect('/ws/camera/rgb',headers={'origin':'http://localhost:8080'}) as ws:
            ws.receive_bytes()
            assert started.wait(.5)
            began=time.monotonic()
            for _ in range(3):
                ws.send_text('next')
                assert ws.receive_bytes()==b'\xff\xd8frame'
            assert time.monotonic()-began < 3 * FRAME_PERIOD + .35
            assert not release.is_set()
    finally:
        release.set()


def test_switching_preview_only_fetches_selected_bridge_channel(camera_app):
    app, _, frames = camera_app
    client = TestClient(app)
    for channel in ('rgb', 'depth', 'rgb'):
        frames.clear()
        with client.websocket_connect(f'/ws/camera/{channel}', headers={'origin': 'http://localhost:8080'}) as ws:
            assert ws.receive_bytes() == b'\xff\xd8frame'
            ws.send_text('next')
            assert ws.receive_bytes() == b'\xff\xd8frame'
        assert [args[0] for args in frames] == [f'/camera/{channel}'] * 2


def test_http_and_ws_share_the_same_fetch(camera_app):
    app, _, frames = camera_app
    client = TestClient(app)
    with client.websocket_connect('/ws/camera/rgb', headers={'origin': 'http://localhost:8080'}) as ws:
        jpeg = ws.receive_bytes()
        response = client.get('/api/camera/rgb')
        assert response.status_code == 200 and response.content == jpeg
        assert len(frames) == 1
