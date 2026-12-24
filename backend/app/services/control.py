"""Authenticated browser sessions and independent backend dead-man.

Only the backend holds the Jetson token and downstream lease. Browser sessions
are HttpOnly cookies plus an in-memory CSRF token; they are never persisted.
"""
import json
import logging
import math
import secrets
import time
from collections import deque
from threading import RLock
from http.client import HTTPException as HTTPProtocolError
from urllib.error import HTTPError
from fastapi import HTTPException
from app.services.control_authority import ControlAuthority

# Nav2 needs a moment to confirm a cancelled goal; the Jetson refuses new claims until then.
PRIOR_GOAL = 'Prior navigation goal must finish/cancel first'
STOPPED = 'Operator STOP requested'


def steady_wall_clock():
    """Epoch time that never jumps. A Jetson syncing its clock over NTP used to make every
    browser frame look stale or from the future, which ended control with HTTP 422."""
    offset = time.time() - time.monotonic()
    return lambda: time.monotonic() + offset


def upstream_detail(error):
    """Reason sent by the Jetson bridge. The body can be read once, so keep it on the error."""
    if not hasattr(error, 'pbl6_detail'):
        try:
            payload = json.loads(error.read(1024))
            detail = payload.get('detail') if isinstance(payload, dict) else None
        except (OSError, ValueError, AttributeError):
            detail = None
        error.pbl6_detail = detail if isinstance(detail, str) else None
    return error.pbl6_detail


class OperatorControl:
    CLOCK_SLACK_MS = 250.  # browser clocks drift; 50 ppm is already 30 ms after ten minutes
    NAVIGATION_WAIT_S = 2.
    CLAIM_WAIT_S = 4.  # longest wait for a previous STOP or navigation goal to finish

    def __init__(self, settings, bridge, clock=time.monotonic, wall=None):
        wall = wall or steady_wall_clock()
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
        self.lease_ms = settings.control_lease_ms  # agreed with the Jetson on every claim
        self.acked_at = 0.  # last time the Jetson confirmed a frame of the current lease
        self.waypoints = deque(maxlen=64)  # goals that are only a stop on the way of a longer route
        self.stopped = None  # (session, controlId) of the run an operator ended with STOP
        self.resumable = None  # session whose own last run may still be resumed automatically
        self.ended = None  # (session, controlId, reply) of the last autonomous run that ended by itself
        self.sequence=-1
        self.generation=0
        self.login_attempts=[]
        self.inflight = 0  # backend -> Jetson heartbeat/command requests currently in transit
        self.congested = 0

    def login(self, binding=None, current=None):
        """Open a control session, or return the browser's own one while it is still valid.

        Two tabs share one cookie. Replacing the session on every acquire invalidated the other
        tab's CSRF token and ended its control with HTTP 401."""
        with self.lock:
            now=self.clock()
            info = self.sessions.get(current)
            if binding is not None and info and info[1] > now and self.account_sessions.get(current) == binding:
                self.sessions[current] = (info[0], now + 300)
                return current, info[0]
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
            if binding is not None:
                self.account_sessions[session] = binding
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

    def claim(self,session,source,parallel_frames=False,resume=False):
        # An automatic reconnect must never undo a STOP or take over after somebody else drove.
        if resume and self.resumable != session:
            raise HTTPException(409, STOPPED)
        self.gate()
        waited = time.monotonic() + self.CLAIM_WAIT_S
        while self.stopping and time.monotonic() < waited:
            time.sleep(.05)  # The STOP of the previous run is still being delivered.
        snap = self.gate()
        if source == 'autonomous' and self.settings.enable_navigation:
            snap = self.await_navigation(snap, 'acquireEnabled', lambda: True)
        with self.lock:
            if self.owner and self.owner != session:
                raise HTTPException(409, 'Another operator is controlling the robot')
            if self.claiming or self.stopping or (self.owner and self.source != source):
                raise HTTPException(409, 'Control is already held or changing')
            if source == 'autonomous' and not (self.settings.enable_navigation and snap.telemetry
                                                and snap.telemetry.navigation.acquireEnabled):
                raise HTTPException(423, 'Navigation is not ready')
            if resume and self.resumable != session:  # STOP arrived while waiting above
                raise HTTPException(409, STOPPED)
            self.revoke_local()
            self.ended = self.stopped = None
            self.resumable = session
            generation = self.generation
            self.claiming = session
        try:
            result = self.claim_from_jetson(source, generation)
            with self.lock:
                if generation != self.generation:
                    raise HTTPException(409, 'Ownership changed during claim')
                self.owner, self.lease, self.source = session, result['lease'], source
                received = self.clock()
                lease_ms = self.settings.auto_lease_ms if source == 'autonomous' else self.settings.control_lease_ms
                granted = result.get('validForMs')
                if type(granted) in (int, float) and granted > 0:
                    # Never ask for more than the Jetson allows: it rejects such frames (HTTP 422)
                    # and drops the lease, so two different .env files used to end every run.
                    lease_ms = min(lease_ms, int(granted))
                self.lease_ms, self.acked_at = lease_ms, received
                self.deadline = received + lease_ms / 1000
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

    def await_navigation(self, snap, flag, wanted):
        """Readiness flags come from the telemetry poll, which lags a claim or STOP by up to a second.
        Reading them at once answered HTTP 423 to an operator who simply acted quickly."""
        deadline = time.monotonic() + self.NAVIGATION_WAIT_S
        while (time.monotonic() < deadline and wanted() and snap.telemetry
               and not getattr(snap.telemetry.navigation, flag)):
            time.sleep(.1)
            snap = self.gate()
        return snap

    def claim_from_jetson(self, source, generation):
        deadline = time.monotonic() + self.CLAIM_WAIT_S
        while True:
            try:
                return self.bridge.request('/control/claim', method='POST', body={'source': source})
            except HTTPError as error:
                if error.code != 423 or upstream_detail(error) != PRIOR_GOAL or time.monotonic() >= deadline:
                    raise
            time.sleep(.25)
            with self.lock:
                if generation != self.generation:  # STOP or sign-out while waiting
                    raise HTTPException(409, 'Ownership changed during claim')

    def revoke_local(self):
        self.owner=self.lease=self.source=None
        self.sequence=-1
        self.deadline=0.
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

    def command(self,session,body,heartbeat=False):
        self.gate(control_only=True)
        with self.lock:
            now = self.wall() * 1000
            steady = self.clock()
            if heartbeat and self.ended and self.ended[:2] == (session, getattr(body, 'controlId', None)):
                return self.ended[2]  # A parallel heartbeat that left before the browser heard the run ended.
            if self.stopped and self.stopped == (session, getattr(body, 'controlId', None)):
                raise HTTPException(409, STOPPED)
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
            lease_ms = self.lease_ms
            if -self.CLOCK_SLACK_MS <= age_ms < 0:
                age_ms = 0.  # Never grants more than one full lease from now.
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
                payload['expiresAtMs'] = min(body.issuedAtMs, now) + lease_ms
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
                if heartbeat and result.get('ended') is True:
                    # Nav2 finished and the Jetson already released the lease: a normal end.
                    reply = {'accepted': False, 'ended': True, 'reason': result.get('reason'),
                             'navigationResult': result.get('navigationResult')}
                    if generation == self.generation:
                        self.ended = (session, self.control_id, reply)
                        self.revoke_local()
                    return reply
                if generation != self.generation:
                    raise HTTPException(409, 'Ownership changed during command')
                self.record_jetson_clock(result, received)
                if result.get('accepted') is not False:
                    self.acked_at = max(self.acked_at, received)
            reply = {key: value for key, value in result.items() if key != 'jetsonMonotonicMs'}
            return {**reply, 'backendTimeMs': self.wall() * 1000}
        except Exception as error:
            if not zero and self.transient(error, generation, lease_ms):
                return {'accepted': False, 'superseded': True, 'transient': True}
            logging.getLogger(__name__).warning(
                "Jetson %s sequence %d failed after %.1f ms; age at backend %.1f ms",
                'heartbeat' if heartbeat else 'command', body.sequence, (self.clock() - sent) * 1000, age_ms,
            )
            self.stop(generation=generation)
            raise
        finally:
            with self.lock:
                self.inflight -= 1

    def transient(self, error, generation, lease_ms):
        """One lost frame is not a lost lease while the Jetson keeps confirming others.

        Safe to ignore: the Jetson dead-man still zeroes the motors when frames stop arriving, and a
        rejection by the Jetson (HTTP 422/423) is never treated as transient. Zero-velocity commands
        do not come here: an undelivered stop always escalates to STOP."""
        if isinstance(error, HTTPError):
            if error.code != 429 and error.code < 500:
                return False
        elif not isinstance(error, (OSError, HTTPProtocolError)):
            return False
        with self.lock:
            return (generation == self.generation and bool(self.lease)
                    and self.clock() - self.acked_at < lease_ms / 1000)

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

    def operator_stop(self):
        """STOP pressed by any person. Unlike a lost link, control must be taken again by hand."""
        with self.lock:
            if self.owner:
                self.stopped = (self.owner, self.control_id)
            self.resumable = None
        return self.stop()

    def release(self, session, control_id=None):
        with self.lock:
            # A late release from a closed tab must not end the run another tab just started.
            stale = control_id is not None and control_id != self.control_id
            generation = self.generation if self.owner == session and not stale else None
        return self.stop(generation=generation) if generation is not None else {'released': True}

    def cancel(self, session):
        # No readiness gate: cancelling must work exactly when sensors or localization have failed.
        with self.lock:
            if self.owner != session or self.source != 'autonomous' or self.clock() >= self.deadline:
                raise HTTPException(409, 'Fresh autonomous ownership required')
            generation = self.generation
        return self.stop(generation=generation)

    def goal(self,session,body):
        if not self.settings.enable_navigation:
            raise HTTPException(423,'Navigation disabled by backend gate')
        snap = self.gate()
        snap = self.await_navigation(snap, 'goalSubmissionEnabled',
                                     lambda: self.owner == session and self.source == 'autonomous')
        with self.lock:
            if self.owner!=session or self.source != 'autonomous' or not self.lease or self.clock()>=self.deadline:
                raise HTTPException(409,'Fresh autonomous ownership required')
            if not (snap.telemetry and snap.telemetry.navigation.goalSubmissionEnabled):
                raise HTTPException(423, 'Navigation or localization unavailable')
            payload = {'x': body.x, 'y': body.y, 'yaw': body.yaw, 'lease': self.lease}
        reply = self.bridge.request('/navigation/goal',method='POST',body=payload)
        if getattr(body, 'waypoint', False):
            with self.lock:
                self.waypoints.append((body.x, body.y, body.yaw))
        return reply

    def take_waypoint(self, goal):
        """True once for a finished goal that was only an intermediate stop."""
        with self.lock:
            for target in self.waypoints:
                if all(abs(a - b) < .01 for a, b in zip(target, (goal.x, goal.y, goal.yaw))):
                    self.waypoints.remove(target)
                    return True
        return False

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
