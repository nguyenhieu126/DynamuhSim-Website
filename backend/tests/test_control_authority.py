import time
from types import SimpleNamespace as NS
from uuid import uuid4

from app.services.control_authority import ControlAuthority
from test_control_api import client, auth


def grant():
    authority=ControlAuthority()
    user,session=uuid4(),uuid4()
    authority.remember('control',user,session,'hash-a',time.time()+300)
    return authority,user,session


def test_grants_are_per_account_and_expire_without_db():
    authority,_,_=grant()
    assert authority.valid('control','hash-a')
    assert not authority.valid('control','hash-b')
    assert not authority.valid('other','hash-a')
    authority.grants['control'].fresh_until=time.monotonic()-1
    assert not authority.valid('control','hash-a')


def test_account_expiry_and_revocation_win():
    authority,user,session=grant()
    authority.grants['control'].expires=time.time()-1
    assert not authority.valid('control','hash-a')
    assert authority.remove(user_id=user)=={'control'}
    assert not authority.valid('control','hash-a')
    authority.remember('control',user,session,'hash-a',time.time()+300)
    assert authority.remove(auth_id=session)=={'control'}


def test_database_outage_keeps_a_confirmed_grant_only_until_its_own_deadline():
    authority,_,_=grant()
    def unavailable():raise OSError('DB unavailable')
    deadline=authority.grants['control'].fresh_until
    # One dropped connection used to revoke at once, which STOPped the robot with HTTP 401.
    assert authority.refresh(NS(session=unavailable),{'control'})==set()
    assert authority.valid('control','hash-a')
    assert authority.grants['control'].fresh_until==deadline  # An outage never extends authority.
    authority.grants['control'].fresh_until=time.monotonic()-1
    assert authority.refresh(NS(session=unavailable),{'control'})=={'control'}
    assert not authority.valid('control','hash-a')


def test_logout_during_refresh_cannot_resurrect_grant():
    authority,user,session_id=grant()
    from datetime import datetime,timezone,timedelta
    row=NS(id=session_id,user_id=user,token_hash='hash-a',expires_at=datetime.now(timezone.utc)+timedelta(hours=1))
    class Session:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def execute(self,*args):
            authority.remove(auth_id=session_id)
            return NS(all=lambda:[row])
    assert authority.refresh(NS(session=Session),{'control'})==set()
    assert not authority.valid('control','hash-a')


def test_motion_packets_do_not_query_database(client,monkeypatch):
    browser,bridge=client
    headers=auth(browser)
    assert browser.post('/api/control/claim',headers=headers,json={'source':'manual'}).status_code==200
    def forbidden():raise AssertionError('Database queried on motion path')
    monkeypatch.setattr(browser.app.state.database,'session',forbidden)
    body={'sequence':1,'issuedAtMs':time.time()*1000,'vx':.02,'vy':0.,'wz':0.}
    assert browser.post('/api/control/command',headers=headers,json=body).status_code==200
    browser.cookies.set('pbl6_session','b'*43)
    assert browser.post('/api/control/heartbeat',headers=headers,json={'sequence':2,'issuedAtMs':time.time()*1000}).status_code==401
    assert browser.app.state.control.lease is None


def test_expired_motion_grant_stops_owner(client):
    browser,bridge=client
    headers=auth(browser)
    assert browser.post('/api/control/claim',headers=headers,json={'source':'manual'}).status_code==200
    control=browser.app.state.control
    control.authority.grants[browser.cookies.get('pbl6_operator')].fresh_until=time.monotonic()-1
    assert browser.post('/api/control/heartbeat',headers=headers,json={'sequence':1,'issuedAtMs':time.time()*1000}).status_code==401
    assert control.lease is None and bridge.calls[-1][0]=='/control/stop'
