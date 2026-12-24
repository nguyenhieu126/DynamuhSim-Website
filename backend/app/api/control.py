import logging
from typing import Literal
from urllib.error import HTTPError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field
from app.schemas.robot import Model
from app.api.auth import CurrentUser, require_user, check_origin, digest, native_client, session_token
from app.core.permissions import Permission, permits
from app.services.control import PRIOR_GOAL, upstream_detail
from app.services.network import CONTROL, SAFETY, run_in

router=APIRouter(prefix='/api')


def operator_key(request: Request) -> str:
    if native_client(request):
        return request.headers.get("x-pbl6-control-session", "")
    return request.cookies.get("pbl6_operator", "")


def authorize_control(request: Request):
    control = request.app.state.control
    key = control.authorize(request, operator_key(request))
    if native_client(request) and not control.authority.valid(key, digest(session_token(request))):
        raise HTTPException(401, "Control authority expired; acquire control again.")
    return key


def require_operator(request: Request, user: CurrentUser = Depends(require_user)):
    if not permits(user.role, Permission.OPERATE_ROBOT):
        raise HTTPException(403, "This account cannot operate the robot.")
    # CSRF and the short-lived control session remain separate. Bind the
    # short-lived operator session to the authenticated database session.
    key = operator_key(request)
    if key and request.url.path != "/api/control/session":
        expected = (user.id, request.state.auth_session_id)
        if request.app.state.control.account_sessions.get(key) != expected:
            raise HTTPException(401, "Acquire a new operator session for this account.")
        if request.url.path == "/api/control/claim":
            request.app.state.control.authority.remember(key, user.id, request.state.auth_session_id,
                digest(session_token(request)), request.state.auth_session_expires_at.timestamp())
    return user


def require_motion_authority(request: Request):
    control = request.app.state.control
    key = authorize_control(request)
    if not control.authority.valid(key, digest(session_token(request))):
        control.revoke_sessions({key})
        raise HTTPException(401, "Control authority expired; acquire control again.")
    return key



class Claim(Model):
    source: Literal['manual','autonomous']
    parallelFrames: bool = False
    resume: bool = False  # automatic reconnect of the same run, not a person pressing the button


class Release(Model):
    controlId: str | None = Field(default=None, min_length=32, max_length=64)


class Heartbeat(Model):
    sequence:int=Field(strict=True,ge=1)
    issuedAtMs:float=Field(strict=True)
    controlId: str | None = Field(default=None, min_length=32, max_length=64)


class Command(Heartbeat):
    vx:float=Field(strict=True,ge=-.88,le=.88)
    vy:float=Field(strict=True,ge=-.88,le=.88)
    wz:float=Field(strict=True,ge=-4.40,le=4.40)


class Goal(Model):
    x:float=Field(ge=-100,le=100)
    y:float=Field(ge=-100,le=100)
    yaw:float=Field(ge=-180,le=180)
    waypoint: bool = False  # a stop on a longer route: no notification or email on arrival


class InitialPose(Model):
    x:float=Field(ge=-100,le=100)
    y:float=Field(ge=-100,le=100)
    yaw:float=Field(ge=-180,le=180)


# Fixed texts written by the bridge and the Arbiter; anything else is not forwarded to the browser.
JETSON_REASONS = frozenset({
    'Control dead-man expired', 'Connection changed; acquire new lease', 'Publisher conflict',
    'Control disabled or not ready', 'Manual ownership required', 'Invalid or expired ownership', PRIOR_GOAL,
    'Navigation/localization/safety readiness unverified', 'Stale/future command deadline',
    'Sequence must increase', 'Operator STOP requested', 'STOP requested', 'Mode changed',
    'Navigation cancellation requested', 'Navigation finished; fresh ownership required',
    'Nav2 rejected goal', 'Nav2 goal acceptance fault', 'Nav2 goal transport failed',
    'Invalid Nav2 command', 'Unsupported Nav2 axes', 'Rejected heartbeat', 'Rejected command',
    'Cancel/finish current goal first', 'Fresh autonomous lease required', 'Invalid goal',
    'Navigation disabled', 'Stop active navigation before setting initial pose', 'Bridge shutdown',
})


async def invoke(method, *args, operation=None, executor=CONTROL):
    operation = operation or method.__name__
    try:
        # Dedicated pools: a stalled Jetson link can block CONTROL threads, never STOP/release.
        return await run_in(executor, method, *args)
    except HTTPException as error:
        if error.status_code == 423:
            logging.getLogger(__name__).warning("Control %s locked: %s", operation, error.detail)
        raise
    except HTTPError as error:
        detail = {
            422: 'Jetson rejected the command deadline or sequence',
            423: 'Jetson reports control locked or ownership expired',
            429: 'Jetson bridge request limit reached',
        }.get(error.code)
        if error.code in (422, 423):
            reason = upstream_detail(error)
            if reason in JETSON_REASONS or (reason or '').startswith('Navigation stopped: '):
                detail = reason
        logging.getLogger(__name__).warning(
            "Jetson rejected control %s (HTTP %s): %s", operation, error.code, detail or "upstream unavailable",
        )
        if detail:
            raise HTTPException(error.code, detail) from error
        raise HTTPException(503, f'Jetson operation unavailable (upstream HTTP {error.code})') from error
    except Exception as error:
        logging.getLogger(__name__).warning("Jetson control %s failed (%s)", operation, type(error).__name__)
        raise HTTPException(503,'Jetson operation unavailable; ownership must be reacquired') from error


@router.post('/control/session', dependencies=[Depends(require_operator)])
def login(request:Request,response:Response, actor:CurrentUser=Depends(require_operator)):
    check_origin(request)
    session,csrf=request.app.state.control.login((actor.id, request.state.auth_session_id), operator_key(request))
    request.app.state.control.authority.remember(session, actor.id, request.state.auth_session_id,
        digest(session_token(request)), request.state.auth_session_expires_at.timestamp())
    if native_client(request):
        return {'authenticated':True,'csrf':csrf,'expiresIn':300,'controlSession':session,'parallelFrames':True}
    # No Max-Age: the server slides the 5-minute idle limit on use. A fixed 300 s cookie made the
    # browser drop it mid-run, so control died with HTTP 401 five minutes after acquiring.
    response.set_cookie('pbl6_operator',session,httponly=True,samesite='strict',secure=request.app.state.settings.secure_cookies,path='/api/control')
    return {'authenticated':True,'csrf':csrf,'expiresIn':300,'parallelFrames':True}


@router.post('/control/claim', dependencies=[Depends(require_operator)])
async def claim(body:Claim,request:Request):
    c=request.app.state.control
    return await invoke(c.claim,authorize_control(request),body.source,body.parallelFrames,body.resume)


@router.post('/control/command')
async def command(body:Command,request:Request, session: str = Depends(require_motion_authority)):
    c=request.app.state.control
    return await invoke(c.command,session,body)


@router.post('/control/heartbeat')
async def heartbeat(body:Heartbeat,request:Request, session: str = Depends(require_motion_authority)):
    c=request.app.state.control
    return await invoke(c.command, session, body, True, operation="heartbeat")


@router.post('/control/release')
async def release(request:Request, body:Release|None=None):
    c=request.app.state.control
    return await invoke(c.release, authorize_control(request), body.controlId if body else None, executor=SAFETY)


@router.post('/control/goal', dependencies=[Depends(require_operator)])
async def goal(body:Goal,request:Request):
    c=request.app.state.control
    return await invoke(c.goal,authorize_control(request),body)


@router.post('/control/initialpose', dependencies=[Depends(require_operator)])
async def initial_pose(body:InitialPose,request:Request):
    c=request.app.state.control
    return await invoke(c.initial_pose,authorize_control(request),body)


@router.post('/control/cancel-goal', dependencies=[Depends(require_operator)])
async def cancel(request:Request):
    c=request.app.state.control
    return await invoke(c.cancel, authorize_control(request))


@router.get('/camera/{channel}', dependencies=[Depends(require_user)])
async def camera(channel:Literal['rgb','depth'],request:Request):
    if request.app.state.settings.robot_provider!='jetson_ros':
        raise HTTPException(503,'Camera unavailable')
    try:
        data=await request.app.state.camera_relay.read(channel)
        if data is None:
            raise ValueError('Unavailable')
        if not data.startswith(b'\xff\xd8'):
            raise ValueError('Invalid JPEG')
        return Response(data,media_type='image/jpeg',headers={'Cache-Control':'no-store'})
    except Exception as error:
        raise HTTPException(503,'Fresh camera preview unavailable') from error
