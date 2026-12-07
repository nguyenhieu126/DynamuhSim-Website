import asyncio
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field
from app.schemas.robot import Model
from app.api.auth import CurrentUser, require_user, check_origin, digest, session_token
from app.core.permissions import Permission, permits

router=APIRouter(prefix='/api')


def require_operator(request: Request, user: CurrentUser = Depends(require_user)):
    if not permits(user.role, Permission.OPERATE_ROBOT):
        raise HTTPException(403, "This account cannot operate the robot.")
    # CSRF and the short-lived control session remain separate. Bind the
    # short-lived operator session to the authenticated database session.
    cookie = request.cookies.get("pbl6_operator")
    if cookie and request.url.path != "/api/control/session":
        expected = (user.id, request.state.auth_session_id)
        if request.app.state.control.account_sessions.get(cookie) != expected:
            raise HTTPException(401, "Acquire a new operator session for this account.")
        if request.url.path == "/api/control/claim":
            request.app.state.control.authority.remember(cookie, user.id, request.state.auth_session_id,
                digest(session_token(request)), request.state.auth_session_expires_at.timestamp())
    return user


def require_motion_authority(request: Request):
    control = request.app.state.control
    key = control.authorize(request)
    if not control.authority.valid(key, digest(session_token(request))):
        control.revoke_sessions({key})
        raise HTTPException(401, "Control authority expired; acquire control again.")
    return key



class Claim(Model):
    source: Literal['manual','autonomous']


class Heartbeat(Model):
    sequence:int=Field(strict=True,ge=1)
    issuedAtMs:float=Field(strict=True)


class Command(Heartbeat):
    vx:float=Field(strict=True,ge=-.20,le=.20)
    vy:float=Field(strict=True,ge=-.15,le=.15)
    wz:float=Field(strict=True,ge=-.80,le=.80)


class Goal(Model):
    x:float=Field(ge=-100,le=100)
    y:float=Field(ge=-100,le=100)
    yaw:float=Field(ge=-180,le=180)


async def invoke(method,*args):
    try:
        return await asyncio.to_thread(method,*args)
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(503,'Jetson operation unavailable; ownership must be reacquired') from error


@router.post('/control/session', dependencies=[Depends(require_operator)])
def login(request:Request,response:Response, actor:CurrentUser=Depends(require_operator)):
    check_origin(request)
    session,csrf=request.app.state.control.login()
    request.app.state.control.account_sessions[session] = (actor.id, request.state.auth_session_id)
    request.app.state.control.authority.remember(session, actor.id, request.state.auth_session_id,
        digest(session_token(request)), request.state.auth_session_expires_at.timestamp())
    response.set_cookie('pbl6_operator',session,httponly=True,samesite='strict',secure=request.app.state.settings.secure_cookies,max_age=300,path='/api/control')
    return {'authenticated':True,'csrf':csrf,'expiresIn':300}


@router.post('/control/claim', dependencies=[Depends(require_operator)])
async def claim(body:Claim,request:Request):
    c=request.app.state.control
    return await invoke(c.claim,c.authorize(request),body.source)


@router.post('/control/command', dependencies=[Depends(require_motion_authority)])
async def command(body:Command,request:Request):
    c=request.app.state.control
    return await invoke(c.command,c.authorize(request),body)


@router.post('/control/heartbeat', dependencies=[Depends(require_motion_authority)])
async def heartbeat(body:Heartbeat,request:Request):
    c=request.app.state.control
    return await invoke(c.command,c.authorize(request),body,True)


@router.post('/control/release')
async def release(request:Request):
    c=request.app.state.control
    session=c.authorize(request)
    if c.owner==session:
        return await invoke(c.stop)
    return {'released':True}


@router.post('/control/goal', dependencies=[Depends(require_operator)])
async def goal(body:Goal,request:Request):
    c=request.app.state.control
    return await invoke(c.goal,c.authorize(request),body)


@router.post('/control/cancel-goal')
async def cancel(request:Request):
    c=request.app.state.control
    c.authorize(request)
    return await invoke(c.stop)


@router.get('/camera/{channel}', dependencies=[Depends(require_user)])
async def camera(channel:Literal['rgb','depth'],request:Request):
    if request.app.state.settings.robot_provider!='jetson_ros':
        raise HTTPException(503,'Camera unavailable')
    try:
        data=await asyncio.to_thread(request.app.state.robot.bridge.request,'/camera/'+channel,'GET',None,True)
        if not data.startswith(b'\xff\xd8'):
            raise ValueError('Invalid JPEG')
        return Response(data,media_type='image/jpeg',headers={'Cache-Control':'no-store'})
    except Exception as error:
        raise HTTPException(503,'Fresh camera preview unavailable') from error
