"""Shared EFP budget: Paris hours, durable count, cooldown and safe automatic resume."""
import datetime as dt

import pytest

from edof_day_session import PARIS, LOGIN_RETRY_SECONDS, allow_login, login_policy
from edof_gmail import Vault, connector_key
from edof_server_test import ServerTestStore


@pytest.mark.parametrize('instant,allowed', [
    ('2026-11-04T05:59:59+00:00',False), ('2026-11-04T06:00:00+00:00',True),
    ('2026-11-04T17:59:59+00:00',True), ('2026-11-04T18:00:00+00:00',False),
    ('2027-07-05T04:59:59+00:00',False), ('2027-07-05T05:00:00+00:00',True),
    ('2027-07-05T17:00:00+00:00',False),
])
def test_automatic_codes_are_limited_to_paris_watch_hours(tmp_path,instant,allowed):
    vault = Vault(tmp_path,connector_key('local-only'*6))
    assert allow_login(vault,now=dt.datetime.fromisoformat(instant)) is allowed
    assert bool(vault.get('efp-login-day')) is allowed


def test_four_shared_attempts_persist_across_restarts_and_cooldown(tmp_path):
    key = connector_key('local-only'*6)
    day = dt.datetime(2026,11,4,8,tzinfo=PARIS)
    for index in range(4):
        vault = Vault(tmp_path,key)
        instant = day+dt.timedelta(seconds=index*LOGIN_RETRY_SECONDS)
        assert allow_login(vault,owner='A' if index%2 else 'B',now=instant)
        assert not allow_login(vault,owner='A',now=instant+dt.timedelta(seconds=1))
        assert vault.get('efp-login-day')['count'] == index+1
    state = login_policy(Vault(tmp_path,key),now=day+dt.timedelta(hours=5))
    assert not state['allowed'] and state['code']=='day_login_used' and state['remaining']==0
    assert allow_login(Vault(tmp_path,key),now=day+dt.timedelta(days=1))
    assert Vault(tmp_path,key).get('efp-login-day')['count']==1


def test_portal_pause_wins_even_with_manual_permit_and_does_not_consume_budget(tmp_path):
    vault = Vault(tmp_path,connector_key('local-only'*6))
    now = dt.datetime(2026,11,4,10,tzinfo=PARIS)
    vault.put('day-login-override:A',now.date().isoformat())
    vault.put('edof-throttled',True)
    assert not allow_login(vault,owner='A',now=now)
    assert login_policy(vault,owner='A',now=now)['code']=='portal_throttled'
    assert vault.get('day-login-override:A') and not vault.get('efp-login-day')


def test_scheduler_resumes_old_pause_and_waits_until_next_allowed_attempt(tmp_path,monkeypatch):
    now = dt.datetime(2026,11,4,14,tzinfo=PARIS)
    clock = [now.timestamp()]
    monkeypatch.setattr('time.time',lambda:clock[0])
    store = ServerTestStore(tmp_path)
    store.connector_key = connector_key('local-only'*6)
    vault = Vault(tmp_path,store.connector_key)
    store.use_directory('A',enable=True)
    vault.put('efp-login-day',{'date':now.date().isoformat(),'count':2,'at':clock[0]-3600})
    vault.put('efp-paused-day',now.date().isoformat())
    with store.connect() as db:
        db.execute("INSERT INTO jobs VALUES ('old','A',?,?,'directory',?)",
                   (clock[0]-120,clock[0]-60,'{"code":"day_login_used","day_session":true}'))
    assert store.day_owners(now)==['A']
    assert allow_login(vault,owner='A',now=now)
    assert vault.get('efp-login-day')['count']==3 and not vault.get('efp-paused-day')
    job=store.reserve('A','directory',day_session=True)
    store.finish(job,{'code':'day_login_wait'})
    assert not store.day_owners(now+dt.timedelta(seconds=899))
    assert store.day_owners(now+dt.timedelta(seconds=900))==['A']
    vault.put('edof-throttled',True)
    assert not store.day_owners(now+dt.timedelta(seconds=900))


def test_live_budget_does_not_present_legacy_pause_as_exhausted(tmp_path,monkeypatch):
    now=dt.datetime(2026,11,4,14,tzinfo=PARIS)
    class Clock(dt.datetime):
        @classmethod
        def now(cls,tz=None):
            return now.astimezone(tz)
    monkeypatch.setattr('edof_server_test.dt.datetime',Clock)
    monkeypatch.setattr('edof_day_session.datetime',Clock)
    monkeypatch.setattr('time.time',lambda:now.timestamp())
    store=ServerTestStore(tmp_path)
    store.connector_key=connector_key('local-only'*6)
    vault=Vault(tmp_path,store.connector_key)
    store.use_directory('A',enable=True)
    job=store.reserve('A','directory',day_session=True)
    store.finish(job,{'code':'day_login_used'})
    vault.put('efp-login-day',{'date':now.date().isoformat(),'count':2,'at':now.timestamp()-3600})
    view=store.live_connection('A',False)
    assert view['login_budget']['used']==2 and view['login_budget']['remaining']==2
    assert view['login_budget']['limit']==4
    assert not view['paused'] and 'Reconnexion automatique programmée' in view['error']
    assert store.connection_status('A',False)['state']=='reconnect'
    vault.put('efp-login-day',{'date':now.date().isoformat(),'count':4,'at':now.timestamp()-3600})
    assert store.live_connection('A',False)['paused']
    assert store.connection_status('A',False)['state']=='day_paused'


def test_service_restart_restores_one_verified_session_outside_normal_quota(tmp_path, monkeypatch):
    import edof_session_clock as clock

    key = connector_key("restart-fixture" * 4)
    store = ServerTestStore(tmp_path)
    store.connector_key = key
    start = dt.datetime(2026, 11, 6, 7, tzinfo=PARIS)
    now = start
    monkeypatch.setattr("time.time", lambda: now.timestamp())
    store.use_directory("A", enable=True)
    vault = Vault(tmp_path, key)
    for _ in range(4):
        assert allow_login(vault, owner="A", now=now)
        now += dt.timedelta(minutes=15)
    clock.record(vault, "A", "verified", now=now.timestamp())
    assert not allow_login(vault, owner="A", now=now)
    store.recover_directory_reads()
    assert not allow_login(vault, owner="B", now=now)
    assert not allow_login(vault, owner="A", now=now, shared_session=False)
    vault.put("edof-throttled", True)
    assert not allow_login(vault, owner="A", now=now)
    vault.delete("edof-throttled")
    assert allow_login(vault, owner="A", now=now)
    assert vault.get("efp-login-day")["count"] == 4
    assert vault.get("efp-login-day")["restarts"] == 1
    now += dt.timedelta(minutes=16)
    store.recover_directory_reads()  # No new verified session to recover.
    assert not allow_login(vault, owner="A", now=now)
    clock.record(vault, "A", "verified", now=now.timestamp())
    store.recover_directory_reads()
    assert allow_login(vault, owner="A", now=now)
    assert login_policy(vault, owner="A", now=now)["restarts"] == 2
    assert login_policy(vault, owner="A", now=now + dt.timedelta(days=1))["used"] == 0


def test_restored_cookies_clear_credit_and_expiry_counts_as_normal(tmp_path):
    import edof_session_clock as clock

    vault = Vault(tmp_path, connector_key("restart-fixture" * 4))
    now = dt.datetime(2026, 11, 6, 10, tzinfo=PARIS)
    clock.record(vault, "A", "verified", now=now.timestamp())
    clock.record(vault, "A", "server_restart", now=now.timestamp() + 1)
    assert login_policy(vault, owner="A", now=now)["restart_witness"]
    clock.record(vault, "A", "verified", now=now.timestamp() + 2)
    clock.record(vault, "A", "reauth", now=now.timestamp() + 100)
    assert allow_login(vault, owner="A", now=now + dt.timedelta(hours=1))
    policy = login_policy(vault, owner="A", now=now + dt.timedelta(hours=2))
    assert policy["used"] == 1 and policy["restarts"] == 0


@pytest.mark.parametrize("state,start,end", [
    ("accepted", "30/11/2026", "04/12/2026"),
    ("En formation", "23/11/2026", "30/11/2026"),
])
def test_evening_declaration_keeps_last_login_until_preparation(tmp_path, monkeypatch, state, start, end):
    import edof_directory as directory
    from edof_schedule import evening_priority

    now = dt.datetime(2026, 11, 30, 16, 5, tzinfo=PARIS)
    # Keep the fixture job inside the store's 24-hour retention period.
    monkeypatch.setattr("time.time", now.timestamp)
    store = ServerTestStore(tmp_path)
    store.connector_key = connector_key("evening-fixture" * 4)
    vault = Vault(tmp_path, store.connector_key)
    store.use_directory("A", enable=True)
    for hour, minute in [(7, 1), (11, 3), (13, 24)]:
        assert allow_login(vault, owner="A", now=now.replace(hour=hour, minute=minute))
    row = dict(folder_id="123456789", state=state, session_start_date=start, session_end_date=end)
    # A dossier may only have appeared on the accepted tab since the last full export.
    key = directory.accepted_key("A") if state == "accepted" else directory.record_key("A")
    vault.put(key, {"checked":now.timestamp(), "rows":{row["folder_id"]:row}})
    window = now.replace(hour=17, minute=45)
    for when in (now, now.replace(minute=50), window-dt.timedelta(seconds=1)):
        assert not allow_login(vault, owner="A", now=when)
        policy = login_policy(vault, owner="A", now=when)
        assert policy["code"] == "day_login_reserved" and policy["remaining"] == 1
        assert policy["retry_at"] == window.timestamp()
        assert not allow_login(vault, owner="B", now=when)
    with store.connect() as db:
        db.execute("INSERT INTO jobs VALUES ('reserved','A',?,?,'directory',?)",
                   (now.timestamp(),now.timestamp()+10,'{"code":"day_login_reserved","day_session":true}'))
    assert store.day_owners(window - dt.timedelta(seconds=1)) == []
    assert store.day_owners(window) == ["A"] and evening_priority(window)
    assert allow_login(Vault(tmp_path, store.connector_key), owner="A", now=window)
    assert login_policy(vault, owner="A", now=window)["used"] == 4
    assert not allow_login(vault, owner="A", now=window + dt.timedelta(minutes=15))


@pytest.mark.parametrize("event", ["interrupted", "reauth"])
def test_watch_recovers_once_without_consuming_evening_login(tmp_path, monkeypatch, event):
    import edof_session_clock as clock

    now = dt.datetime(2026, 12, 15, 14, tzinfo=PARIS)
    monkeypatch.setattr("time.time", now.timestamp)
    store = ServerTestStore(tmp_path)
    store.connector_key = connector_key("watch-fixture" * 4)
    store.use_directory("A", enable=True)
    vault = Vault(tmp_path, store.connector_key)
    today = now.date().isoformat()
    vault.put("edof-evening-deadline", today)
    vault.put("efp-login-day", {"date": today, "count": 3, "at": now.timestamp()-3600})
    with store.connect() as db:
        db.execute("INSERT INTO jobs VALUES ('reserved','A',?,?,'directory',?)",
                   (now.timestamp()-120, now.timestamp()-60, '{"code":"day_login_reserved"}'))
    watch = dict(owner="A", operation="directory")
    assert not store.day_owners(now)
    clock.record(vault, "A", "verified", now=now.timestamp()-3500)
    clock.record(vault, "A", event, now=now.timestamp()-3300)
    assert not allow_login(vault, now=now-dt.timedelta(minutes=50), **watch)
    assert not allow_login(vault, now=now, owner="A")
    assert not allow_login(vault, now=now, shared_session=False, **watch)
    assert not allow_login(vault, now=now.replace(hour=17, minute=31), **watch)
    vault.put("edof-throttled", True)
    assert not allow_login(vault, now=now, **watch)
    vault.delete("edof-throttled")
    assert store.day_owners(now) == ["A"]
    assert allow_login(vault, now=now, **watch)
    vault = Vault(tmp_path, store.connector_key)
    assert vault.get("efp-login-day")["count"] == 3
    assert vault.get("efp-login-day")["watch_recovery_at"] == now.timestamp()
    for owner in ("A", "B"):
        clock.record(vault, owner, "verified", now=now.timestamp()+60)
        clock.record(vault, owner, "reauth", now=now.timestamp()+120)
        assert not allow_login(vault, now=now+dt.timedelta(hours=1), owner=owner, operation="directory")
    assert allow_login(vault, now=now.replace(hour=17, minute=45), **watch)
    assert vault.get("efp-login-day")["count"] == 4


@pytest.mark.parametrize("state,action,start,end", [
    ("accepted", "entry_training", "2026-12-01", "2026-12-04"),
    ("inTraining", "service_done", "2026-11-25", "2026-12-01"),
])
def test_due_declaration_can_request_a_fresh_code_after_four_logins(tmp_path, monkeypatch, state, action, start, end):
    from types import SimpleNamespace
    import edof_declarations as declarations
    import edof_directory as directory
    import edof_session_clock as clock
    from cpf_provider import ProviderStore
    from edof_day_session import priority_operation

    now = dt.datetime(2026, 12, 1, 18, tzinfo=PARIS)
    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)
    monkeypatch.setattr("edof_server_test.dt.datetime", Clock)
    fixed_time = SimpleNamespace(time=now.timestamp)
    monkeypatch.setattr("edof_server_test.time", fixed_time)
    monkeypatch.setattr(declarations, "time", fixed_time)
    store = ServerTestStore(tmp_path)
    store.connector_key = connector_key("evening-fixture" * 4)
    vault = Vault(tmp_path, store.connector_key)
    store.use_directory("A", enable=True)
    providers = ProviderStore(tmp_path)
    providers.switch("integrale", 0, "test")
    row = dict(folder_id="123456789", first_name="Camille", last_name="Exemple", state=state,
               session_start_date=start, session_end_date=end)
    vault.put(directory.record_key("A"), {"checked":now.timestamp()-120, "rows":{row["folder_id"]:row}})
    vault.put("efp-login-day", {"date":"2026-12-01", "count":4, "at":now.timestamp()-300})
    vault.put("efp-paused-day", "2026-12-01")
    with store.connect() as db:
        db.execute("DELETE FROM directory_requested WHERE owner='A'")
        db.execute("INSERT INTO jobs VALUES ('paused','A',?,?,'directory',?)",
                   (now.timestamp()-55, now.timestamp()-30, '{"code":"day_login_used","day_session":true}'))
    watch = dict(owner="A", operation="directory")
    assert not allow_login(vault, now=now-dt.timedelta(seconds=1), **watch)
    assert not store.day_owners(now-dt.timedelta(seconds=1))
    assert store.day_owners(now) == ["A"] and not store.live_connection("A",False)["paused"]
    # A proposal, a manual sync or another account cannot claim this priority.
    for mode in ("directory", "proposal_send", "invoice_send", "read"):
        spec = {"mode":mode, "provider":"integrale", "sync_scope":"all"}
        assert not allow_login(vault, owner="A", now=now, operation=priority_operation(spec))
    assert not allow_login(vault, owner="B", now=now, operation="directory")
    declarations.hold_folder(tmp_path, row["folder_id"], True)
    assert not allow_login(vault, now=now, **watch)
    declarations.hold_folder(tmp_path, row["folder_id"], False)
    vault.put("edof-throttled", True)
    assert login_policy(vault, now=now, **watch)["code"] == "portal_throttled"
    vault.delete("edof-throttled")
    assert allow_login(vault, now=now, **watch)
    assert not vault.get("efp-paused-day")
    policy = login_policy(Vault(tmp_path, store.connector_key), now=now, **watch)
    assert policy["used"] == 4 and policy["priority_count"] == 1
    assert policy["code"] == "day_login_wait" and policy["retry_at"] == now.timestamp()+900

    draft = declarations.scheduled_draft(row, action)
    assert declarations.enqueue(tmp_path, "A", 1, row, draft, "Gestion Stagiaires", automatic=True) == "queued"
    job = declarations.next_job(store, 1)
    assert job and job["mode"] == "declare"
    operation = priority_operation({**job, "provider":"integrale"})
    # A recent unrelated browser job must not apply its five-minute delay to this dossier.
    store.finish(store.reserve("A", "read"), {"code":"read_success"})
    reservation = store.reserve("A", "declare", operation=operation)
    with pytest.raises(ValueError, match="en cours"):
        store.reserve("A", "declare", operation=operation)
    store.finish(reservation, {"code":"day_login_wait"})
    assert not allow_login(vault, owner="A", now=now, operation=operation)
    assert not allow_login(vault, owner="A", now=now+dt.timedelta(minutes=16), operation="unknown-token")
    # A private read proves the new session worked before EFP asks again.
    clock.record(vault, "A", "verified", now=now.timestamp()+60)
    clock.record(vault, "A", "reauth", now=now.timestamp()+90)
    assert allow_login(vault, owner="A", now=now+dt.timedelta(seconds=90), operation=operation)
    assert not allow_login(vault, owner="A", now=now+dt.timedelta(seconds=91), operation=operation)
    assert not allow_login(vault, owner="A", now=now.replace(hour=19), operation=operation)
    assert allow_login(vault, owner="A", now=now.replace(minute=50), operation=operation)
    declarations.complete(tmp_path, job, "declaration_confirmed", "inTraining" if action=="entry_training" else "serviceDoneDeclared")
    assert not allow_login(vault, now=now.replace(minute=55), **watch)
    assert not allow_login(vault, owner="A", now=now.replace(minute=55), operation=operation)
    assert not login_policy(vault, now=now+dt.timedelta(days=1), **watch)["priority"]
