from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from app.api.auth import require_user, require_settings_writer
from app.schemas.robot import RobotStatus, Snapshot
from app.schemas.settings import DemoSettings

router = APIRouter(prefix="/api")


@router.get("/health")
def health(request: Request):
    snap = request.app.state.robot.snapshot()
    config = request.app.state.settings
    return {"status": "ok", "mode": "live" if config.robot_provider != "demo" else config.data_mode,
            "hardware_connected": snap.status.hardwareConnected, "ros_connected": snap.status.rosConnected, "physical_control_enabled": snap.control.enabled}


@router.get("/health/database")
def database_health(request: Request):
    status = request.app.state.database.health()
    return JSONResponse({"status": status}, status_code=200 if status == "ok" else 503)


@router.get("/robot/status", response_model=RobotStatus, dependencies=[Depends(require_user)])
def status(request: Request):
    return request.app.state.robot.snapshot().status


@router.get("/robot/telemetry", response_model=Snapshot, dependencies=[Depends(require_user)])
def telemetry(request: Request):
    return request.app.state.robot.snapshot()


@router.get("/robot/diagnostics", dependencies=[Depends(require_user)])
def diagnostics(request: Request):
    snap = request.app.state.robot.snapshot()
    return {"provider": request.app.state.settings.robot_provider, "bridge": snap.bridge,
            "sensors": snap.sensors, "navigation": snap.telemetry.navigation if snap.telemetry else None,
            "physical_control_enabled": snap.control.enabled}


@router.post("/control/stop")
async def stop(request: Request):
    from app.services.network import SAFETY, run_in
    # STOP cannot grant ownership. Always allow it to override either source. It runs on the
    # SAFETY pool so it never queues behind heartbeats/commands stuck on a slow Wi-Fi link.
    return await run_in(SAFETY, request.app.state.control.operator_stop)


@router.get("/robot/link", dependencies=[Depends(require_user)])
def link(request: Request):
    """Backend <-> Jetson link diagnostics (no secrets): state, RTT percentiles, errors, profile."""
    bridge = request.app.state.robot.bridge
    control = request.app.state.control
    return {"link": bridge.link_state(), "profile": request.app.state.network.describe(),
            "metrics": bridge.metrics.summary(), "camera": dict(request.app.state.camera_relay.stats),
            "control": {"inflight": control.inflight, "congestedFramesShed": control.congested,
                        "leaseHeld": bool(control.lease), "source": control.source},
            "bootId": bridge.boot_id, "sequence": bridge.sequence}


@router.get("/navigation/status", dependencies=[Depends(require_user)])
def navigation_status(request: Request):
    from app.schemas.robot import Navigation
    snap = request.app.state.robot.snapshot()
    return snap.telemetry.navigation if snap.telemetry else Navigation()


@router.post("/navigation/{operation:path}")
def navigation_locked(operation: str):
    raise HTTPException(423, "Goal submission/cancellation disabled; localization, ownership and safety verification pending")


@router.get("/settings", response_model=DemoSettings, dependencies=[Depends(require_user)])
def get_settings(request: Request):
    try:
        return request.app.state.store.read()
    except (ValueError, OSError) as error:
        raise HTTPException(503, "Stored demo settings are invalid or unreadable; file preserved") from error


@router.put("/settings", dependencies=[Depends(require_settings_writer)])
def save_settings(settings: DemoSettings, request: Request):
    if request.app.state.settings.data_mode != "demo" or request.app.state.settings.robot_provider != "demo":
        raise HTTPException(423, "Live settings locked: no verified hardware settings adapter")
    if request.app.state.robot.snapshot().status.moving is not False:
        raise HTTPException(423, "Settings locked while motion state is moving or unknown")
    try:
        request.app.state.store.save(settings)
    except OSError as error:
        raise HTTPException(503, "Unable to persist demo settings") from error
    return {"saved": True, "scope": "demo_only", "hardware_changed": False}
