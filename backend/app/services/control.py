"""Authenticated browser sessions and independent backend dead-man.

Only the backend holds the Jetson token and downstream lease. Browser sessions
are HttpOnly cookies plus an in-memory CSRF token; they are never persisted.
"""
import secrets
import time
from threading import RLock
from fastapi import HTTPException
from app.services.control_authority import ControlAuthority


class OperatorControl:
    def __init__(self, settings, bridge, clock=time.monotonic, wall=time.time):
        self.settings,self.bridge,self.clock,self.wall=settings,bridge,clock,wall
        self.lock=RLock()
        self.sessions={}
        self.account_sessions={}
        self.authority=ControlAuthority()
        self.owner=self.lease=None
        self.deadline=0.
        self.sequence=-1
        self.generation=0
        self.login_attempts=[]

    def login(self):
        with self.lock:
            now=self.clock()
            self.login_attempts=[t for t in self.login_attempts if now-t < 60]
            if len(self.login_attempts)>=10:
                raise HTTPException(429,'Operator login rate limit')
            self.login_attempts.append(now)
            self.sessions={s:v for s,v in self.sessions.items() if v[1]>now}
            self.account_sessions={s:v for s,v in self.account_sessions.items() if s in self.sessions}
            self.authority.prune(self.sessions)
            if len(self.sessions)>=32:
                raise HTTPException(429,'Too many operator sessions')
            session,csrf=secrets.token_urlsafe(32),secrets.token_urlsafe(32)
            self.sessions[session]=(csrf,now+300)
            return session,csrf

    def authorize(self,request,session=None):
        if session is None:
            session=request.cookies.get('pbl6_operator','')
        csrf=request.headers.get('x-csrf-token','')
        origin=request.headers.get('origin')
        with self.lock:
            info=self.sessions.get(session)
            if origin and origin not in self.settings.cors_origins:
                raise HTTPException(403,'Untrusted origin')
            if not info or info[1]<=self.clock() or not secrets.compare_digest(csrf,info[0]):
                raise HTTPException(401,'Operator authentication required')
        return session

    def gate(self):
        if not self.settings.enable_live_control or self.settings.robot_provider!='jetson_ros':
            raise HTTPException(423,'Live control disabled by backend operator gate')
        snap=self.bridge.snapshot()
        if not snap.status.hardwareConnected or not snap.control.ready:
            blockers = [
                f"{name}: {sensor.reason}"
                for name in ('diagnostics', 'imu', 'encoders')
                if (sensor := snap.sensors.get(name)) is not None and not sensor.valid
            ]
            reason = '; '.join(blockers) or snap.bridge.error or snap.control.reason
            raise HTTPException(423, f"Control not ready: {reason}")

    def claim(self,session,source):
        self.gate()
        with self.lock:
            self.revoke_local()
            generation=self.generation
        result=self.bridge.request('/control/claim',method='POST',body={'source':source})
        with self.lock:
            if generation!=self.generation:
                raise HTTPException(409,'Ownership changed during claim')
            self.owner,self.lease,self.sequence=session,result['lease'],-1
            self.deadline=self.clock()+.20
        return {'acquired':True,'source':source,'validForMs':200}

    def revoke_local(self):
        self.owner=self.lease=None
        self.sequence=-1
        self.deadline=0.
        self.generation+=1

    def command(self,session,body,heartbeat=False):
        self.gate()
        now=self.wall()*1000
        if not 0 <= now-body.issuedAtMs <= 200:
            self.stop()
            raise HTTPException(422,'Stale/future browser command timestamp')
        with self.lock:
            if self.owner!=session or not self.lease or self.clock()>=self.deadline:
                raise HTTPException(409,'Lease expired; acquire fresh ownership')
            if body.sequence<=self.sequence:
                self.revoke_local()
                raise HTTPException(409,'Reordered command; ownership revoked')
            self.sequence=body.sequence
            lease=self.lease
            self.deadline=self.clock()+max(0.,(body.issuedAtMs+200-now)/1000)
        payload={'lease':lease,'sequence':body.sequence,'expiresAtMs':body.issuedAtMs+200}
        if not heartbeat:
            payload.update(vx=body.vx,vy=body.vy,wz=body.wz)
        try:
            return self.bridge.request('/control/heartbeat' if heartbeat else '/control/command',method='POST',body=payload)
        except Exception:
            self.stop()
            raise

    def expire(self):
        with self.lock:
            expired=bool(self.lease and self.clock()>=self.deadline)
        if expired:
            self.stop()

    def stop(self):
        with self.lock:
            self.revoke_local()
        return self.bridge.stop()

    def goal(self,session,body):
        self.gate()
        if not self.settings.enable_navigation:
            raise HTTPException(423,'Navigation disabled by backend gate')
        with self.lock:
            if self.owner!=session or not self.lease or self.clock()>=self.deadline:
                raise HTTPException(409,'Fresh autonomous ownership required')
            payload=body.model_dump()
            payload['lease']=self.lease
        return self.bridge.request('/navigation/goal',method='POST',body=payload)


    def revoke_sessions(self, keys):
        with self.lock:
            owned = self.owner in keys
            self.authority.remove(keys=keys)
            for key in keys:
                self.sessions.pop(key, None)
                self.account_sessions.pop(key, None)
            if owned:
                self.revoke_local()
        if owned:
            self.bridge.stop()

    def release_auth_session(self, auth_session_id):
        with self.lock:
            keys = {key for key, binding in self.account_sessions.items() if binding[1] == auth_session_id}
        self.revoke_sessions(keys | self.authority.remove(auth_id=auth_session_id))

    def release_user(self, user_id):
        with self.lock:
            keys = {key for key, binding in self.account_sessions.items() if binding[0] == user_id}
        self.revoke_sessions(keys | self.authority.remove(user_id=user_id))

    def refresh_authority(self, database):
        with self.lock:
            keys = {self.owner} if self.owner else set()
        self.revoke_sessions(self.authority.refresh(database, keys))
