import asyncio
from typing import Literal
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field
from app.schemas.robot import Model

router=APIRouter(prefix='/api')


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


@router.post('/control/session')
def login(request:Request,response:Response):
    origin=request.headers.get('origin')
    if origin and origin not in request.app.state.settings.cors_origins:
        raise HTTPException(403,'Untrusted origin')
    authorization=request.headers.get('authorization','')
    key=authorization[7:] if authorization.startswith('Bearer ') else ''
    session,csrf=request.app.state.control.login(key)
    response.set_cookie('pbl6_operator',session,httponly=True,samesite='strict',secure=request.app.state.settings.secure_cookies,max_age=300,path='/api/control')
    return {'authenticated':True,'csrf':csrf,'expiresIn':300}


@router.post('/control/claim')
async def claim(body:Claim,request:Request):
    c=request.app.state.control
    return await invoke(c.claim,c.authorize(request),body.source)


@router.post('/control/command')
async def command(body:Command,request:Request):
    c=request.app.state.control
    return await invoke(c.command,c.authorize(request),body)


@router.post('/control/heartbeat')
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


@router.post('/control/goal')
async def goal(body:Goal,request:Request):
    c=request.app.state.control
    return await invoke(c.goal,c.authorize(request),body)


@router.post('/control/cancel-goal')
async def cancel(request:Request):
    c=request.app.state.control
    c.authorize(request)
    return await invoke(c.stop)


@router.get('/camera/{channel}')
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
