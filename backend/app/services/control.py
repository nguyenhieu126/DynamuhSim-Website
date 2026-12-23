"""Authenticated browser sessions and independent backend dead-man.

Only the backend holds the Jetson token and downstream lease. Browser sessions
are HttpOnly cookies plus an in-memory CSRF token; they are never persisted.
"""
import logging
import math
import secrets
import time
from http.client import HTTPException as TransportError
from threading import RLock
from urllib.error import HTTPError
from fastapi import HTTPException
from app.services.control_authority import ControlAuthority


class OperatorControl:
    def __init__(self, settings, bridge, clock=time.monotonic, wall=time.time):
        self.settings,self.bridge,self.clock,self.wall=settings,bridge,clock,wall
        self.lock=RLock()
        self.sessions={}
        self.account_sessions={}
        self.authority=ControlAuthority()
        self.owner=self.lease=self.source=None
        self.claiming = None
        self.stopping = 0
        self.deadline=0.
        self.jetson_clock = None
        self.control_id = None
        self.sequence=-1
        self.generation=0
        self.login_attempts=[]
        self.inflight = 0  # backend -> Jetson heartbeat/command requests currently in transit
        self.congested = 0
        self.confirmed_until = 0.  # end of the last autonomous lease the Jetson acknowledged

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
            now = self.clock()
            info=self.sessions.get(session)
            if origin and origin not in self.settings.cors_origins:
                raise HTTPException(403,'Untrusted origin')
            if not info or info[1]<=now or not secrets.compare_digest(csrf,info[0]):
                raise HTTPException(401,'Operator authentication required')
            # Sliding idle timeout: active control sessions do not expire mid-run.
            self.sessions[session] = (info[0], now + 300)
        return session

    def gate(self, control_only=False):
        if not self.settings.enable_live_control or self.settings.robot_provider!='jetson_ros':
            raise HTTPException(423,'Live control disabled by backend operator gate')
        snap = self.bridge.control_snapshot() if control_only else self.bridge.snapshot()
        if not snap.status.hardwareConnected or not snap.control.ready:
            blockers = [
                f"{name}: {sensor.reason}"
                for name in ('diagnostics', 'imu', 'encoders')
                if (sensor := snap.sensors.get(name)) is not None and not sensor.valid
            ]
            reason = '; '.join(blockers) or snap.bridge.error or snap.control.reason
            raise HTTPException(423, f"Control not ready: {reason}")
        return snap

    def claim(self,session,source,parallel_frames=False):
        snap = self.gate()
        with self.lock:
            if self.claiming or self.stopping or (self.owner and (self.owner != session or self.source != source)):
                raise HTTPException(409, 'Control is already held or changing')
            if source == 'autonomous' and not (self.settings.enable_navigation and snap.telemetry
                                                and snap.telemetry.navigation.acquireEnabled):
                raise HTTPException(423, 'Navigation is not ready')
            self.revoke_local()
            generation = self.generation
            self.claiming = session
        try:
            result = self.bridge.request('/control/claim', method='POST', body={'source': source})
            with self.lock:
                if generation != self.generation:
                    raise HTTPException(409, 'Ownership changed during claim')
                self.owner, self.lease, self.source = session, result['lease'], source
                received = self.clock()
                lease_ms = self.settings.auto_lease_ms if source == 'autonomous' else self.settings.control_lease_ms
                self.deadline = self.confirmed_until = received + lease_ms / 1000
                self.record_jetson_clock(result, received)
                reply = {'acquired': True, 'source': source, 'validForMs': lease_ms,
                         'backendTimeMs': self.wall() * 1000}
                if parallel_frames and result.get('orderedFrames') is True and self.jetson_clock is not None:
                    self.control_id = secrets.token_urlsafe(24)
                    reply['controlId'] = self.control_id
            return reply
        finally:
            with self.lock:
                self.claiming = None

    def revoke_local(self):
        self.owner=self.lease=self.source=None
        self.sequence=-1
        self.deadline=self.confirmed_until=0.
        self.jetson_clock = None
        self.control_id = None
        self.generation+=1

    def jetson_time_lower_bound(self, steady):
        sample, received = self.jetson_clock
        # Allow for small relative drift between the hosts' monotonic clocks.
        return sample + (steady - received) * 998

    def record_jetson_clock(self, result, received):
        sample = result.get('jetsonMonotonicMs')
        if type(sample) not in (int, float) or not math.isfinite(sample) or sample < 0:
            return
        # A reply samples Jetson time before arriving here. A slow reply can
        # give a worse lower bound than extrapolating a previous, faster one.
        if self.jetson_clock is None or sample >= self.jetson_time_lower_bound(received):
            self.jetson_clock = sample, received

    def survives_link_error(self, error, heartbeat, generation):
        """A dropped Auto heartbeat is harmless while the Jetson still holds an acknowledged lease.

        Nav2 drives locally and the Jetson dead-man stops it when that lease ends. A Jetson
        rejection (HTTPError) and every manual frame stay fatal.
        """
        link_error = isinstance(error, (OSError, TransportError)) and not isinstance(error, HTTPError)
        with self.lock:
            return (heartbeat and link_error and generation == self.generation
                    and self.source == 'autonomous' and self.clock() < self.confirmed_until)

    def command(self,session,body,heartbeat=False):
        self.gate(control_only=True)
        with self.lock:
            now = self.wall() * 1000
            steady = self.clock()
            if self.owner!=session or not self.lease or self.clock()>=self.deadline:
                raise HTTPException(409,'Lease expired; acquire fresh ownership')
            if getattr(body, 'controlId', None) != self.control_id:
                raise HTTPException(409, 'Control lease changed; acquire fresh ownership')
            if not heartbeat and self.source != 'manual':
                raise HTTPException(409, 'Manual ownership required')
            if self.control_id and body.sequence <= self.sequence:
                return {'accepted': False, 'superseded': True}
            zero = not heartbeat and body.vx == 0 and body.vy == 0 and body.wz == 0
            if not zero and self.inflight >= getattr(self.settings, 'max_inflight_control', 4):
                # Link is backed up: shed this frame instead of queueing it. No lease state
                # changes, so the backend dead-man still expires if nothing gets through.
                # Zero-velocity (stop-motion) commands are never shed.
                self.congested += 1
                return {'accepted': False, 'superseded': True, 'congested': True}
            generation = self.generation
            age_ms = now - body.issuedAtMs
            lease_ms = self.settings.auto_lease_ms if self.source == 'autonomous' else self.settings.control_lease_ms
            if not 0 <= age_ms < lease_ms:
                self.deadline = self.clock()
                raise HTTPException(422,'Stale/future browser command timestamp')
            if body.sequence<=self.sequence:
                self.revoke_local()
                raise HTTPException(409,'Reordered command; ownership revoked')
            self.sequence=body.sequence
            lease=self.lease
            remaining_ms = lease_ms - age_ms
            self.deadline = steady + remaining_ms / 1000
            payload = {'lease': lease, 'sequence': body.sequence}
            if self.control_id:
                payload['dropSuperseded'] = True
            if self.jetson_clock is None:
                payload['expiresAtMs'] = body.issuedAtMs + lease_ms
            else:
                payload['expiresAtMonotonicMs'] = self.jetson_time_lower_bound(steady) + remaining_ms
        if not heartbeat:
            payload.update(vx=body.vx,vy=body.vy,wz=body.wz)
        sent = self.clock()
        with self.lock:
            self.inflight += 1
        try:
            result = self.bridge.request('/control/heartbeat' if heartbeat else '/control/command',
                                         method='POST', body=payload)
            received = self.clock()
            with self.lock:
                if generation != self.generation:
                    raise HTTPException(409, 'Ownership changed during command')
                self.record_jetson_clock(result, received)
                if self.source == 'autonomous' and result.get('accepted') is True:
                    # Counted from sending, so never later than the lease on the Jetson.
                    self.confirmed_until = max(self.confirmed_until, sent + remaining_ms / 1000)
            return {key: value for key, value in result.items() if key != 'jetsonMonotonicMs'}
        except Exception as error:
            logging.getLogger(__name__).warning(
                "Jetson %s sequence %d failed after %.1f ms; age at backend %.1f ms",
                'heartbeat' if heartbeat else 'command', body.sequence, (self.clock() - sent) * 1000, age_ms,
            )
            if self.survives_link_error(error, heartbeat, generation):
                return {'accepted': False, 'linkError': True}
            self.stop(generation=generation)
            raise
        finally:
            with self.lock:
                self.inflight -= 1

    def expire(self):
        with self.lock:
            generation = self.generation if self.lease and self.clock() >= self.deadline else None
        if generation is not None:
            self.stop(generation=generation)

    def stop(self, *, generation=None):
        with self.lock:
            if generation is not None and generation != self.generation:
                return {'released': True}
            self.revoke_local()
            self.stopping += 1
        try:
            return self.bridge.stop()
        finally:
            with self.lock:
                self.stopping -= 1

    def release(self, session):
        with self.lock:
            generation = self.generation if self.owner == session else None
        return self.stop(generation=generation) if generation is not None else {'released': True}

    def cancel(self, session):
        snap = self.gate()
        with self.lock:
            if self.owner != session or self.source != 'autonomous' or self.clock() >= self.deadline:
                raise HTTPException(409, 'Fresh autonomous ownership required')
            if not (snap.telemetry and snap.telemetry.navigation.goalSubmissionEnabled):
                raise HTTPException(423, 'Navigation or localization unavailable')
            generation = self.generation
        return self.stop(generation=generation)

    def goal(self,session,body):
        snap = self.gate()
        if not self.settings.enable_navigation:
            raise HTTPException(423,'Navigation disabled by backend gate')
        with self.lock:
            if self.owner!=session or self.source != 'autonomous' or not self.lease or self.clock()>=self.deadline:
                raise HTTPException(409,'Fresh autonomous ownership required')
            if not (snap.telemetry and snap.telemetry.navigation.goalSubmissionEnabled):
                raise HTTPException(423, 'Navigation or localization unavailable')
            payload=body.model_dump()
            payload['lease']=self.lease
        return self.bridge.request('/navigation/goal',method='POST',body=payload)

    def initial_pose(self, session, body):
        self.gate()
        if not self.settings.enable_navigation:
            raise HTTPException(423, 'Navigation disabled by backend gate')
        with self.lock:
            if self.source == 'autonomous':
                raise HTTPException(409, 'Release autonomous control before setting initial pose')
        return self.bridge.request('/navigation/initialpose', method='POST', body=body.model_dump())


    def revoke_sessions(self, keys):
        with self.lock:
            owned = self.owner in keys or self.claiming in keys
            self.authority.remove(keys=keys)
            for key in keys:
                self.sessions.pop(key, None)
                self.account_sessions.pop(key, None)
            if owned:
                self.revoke_local()
                self.stopping += 1
        if owned:
            try:
                self.bridge.stop()
            finally:
                with self.lock:
                    self.stopping -= 1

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
