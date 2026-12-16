"""Reproduce the midday list outage locally. No external portal or mail requests."""
import datetime as dt
import json
import os
from unittest.mock import Mock

import pytest

import edof_directory as directory
import edof_server_browser as runner
import edof_server_test as server
from edof_day_session import LOGIN_RETRY_SECONDS, PARIS, POLL_SECONDS
from edof_gmail import Vault, connector_key


def test_retry_schedule_and_dashboard_during_a_list_outage(tmp_path, monkeypatch):
    now = dt.datetime(2026, 12, 16, 12, 13, tzinfo=PARIS)
    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)
    monkeypatch.setattr(server.dt, "datetime", Clock)
    monkeypatch.setattr("time.time", lambda: now.timestamp())
    store = server.ServerTestStore(tmp_path)
    store.connector_key = connector_key("local-only-retry-fixture" * 2)
    store.use_directory("A", enable=True)
    vault = Vault(tmp_path, store.connector_key)
    vault.put("gmail", {"fixture":True})
    active = {"provider":"integrale", "revision":1, "pending":False}

    def finish(code, **fields):
        job = store.reserve("A", "directory", day_session=True)
        store.finish(job, {"code":code, "day_session":True, **fields})
        return store.live_connection("A", True)

    good = finish("requests_ready", session_saved=True)
    assert good["active"] and good["hide_activation"]
    now += dt.timedelta(seconds=POLL_SECONDS)
    failed = finish("pending_unavailable", diagnostics={"directory":{"http":500, "retry_soon":True}})
    assert not failed["active"] and failed["hide_activation"]
    assert failed["connection_state"] == "waiting" and "programmé" in failed["connection_label"]
    assert "500" in failed["error"] and "automatiquement" in failed["recovery"]["message"]
    assert failed["sync"] == good["sync"] and not failed["clock"]["tick_for"]
    assert server.recovery.next_job(store, active, now) is None
    assert not store.day_owners(now + dt.timedelta(seconds=59))
    now += dt.timedelta(seconds=60)
    assert store.day_owners(now) == ["A"]
    ongoing = finish("pending_unavailable", diagnostics={"directory":{"http":503}})
    assert not ongoing["active"] and ongoing["sync"] == good["sync"]
    assert not store.day_owners(now + dt.timedelta(seconds=60))
    now += dt.timedelta(seconds=POLL_SECONDS)
    assert store.day_owners(now) == ["A"]
    job = store.reserve("A", "directory", day_session=True)
    assert "en cours" in store.live_connection("A", True)["connection_label"]
    store.finish(job, {"code":"requests_ready","session_saved":True,"day_session":True})
    assert store.live_connection("A", True)["active"]
    assert server.recovery.next_job(store, active, now)["mode"] == "directory"
    now = now.replace(hour=19)
    assert not store.day_owners(now) and not store.live_connection("A", True)["hide_activation"]


def test_reopening_is_bounded_even_if_the_list_stays_down():
    live = {}
    assert runner.pending_failure_action(live, 0) == "retry"
    assert runner.pending_failure_action(live, 60) == "reopen"
    for delay in (1, 120, 240, LOGIN_RETRY_SECONDS-1):
        assert runner.pending_failure_action(live, 60+delay) == "wait"
    assert runner.pending_failure_action(live, 60+LOGIN_RETRY_SECONDS) == "reopen"


@pytest.mark.parametrize("after_refresh", [200, 503])
def test_repeated_500_reopens_in_same_browser_without_blind_login(tmp_path, monkeypatch, after_refresh):
    from playwright.sync_api import APIRequestContext, Route, sync_playwright

    key = connector_key("local-only-watch-recovery" * 2)
    vault = Vault(tmp_path, key)
    monkeypatch.setenv("EDOF_CONNECTOR_KEY", key)
    monkeypatch.setenv("EDOF_CONNECTOR_DIRECTORY", str(tmp_path))
    monkeypatch.setenv("EDOF_EFP_USERNAME", "fixture@example.invalid")
    monkeypatch.setenv("EDOF_EFP_PASSWORD", "fixture-only")
    monkeypatch.setenv("RENDER_SERVICE_ID", runner.TEST_SERVICE_ID)
    monkeypatch.setattr("edof_traffic.MIN_GAP", 0)
    monkeypatch.setattr(runner, "read_official_pending", lambda *_: None)
    vault.put("browser", {"cookies":[], "origins":[]})
    url = "https://" + runner.EDOF_HOST + runner.API_PREFIX + "pad"
    statuses = iter([200, 500, 200, 500, 500, after_refresh, 504, 200])
    visits = []

    def local(route, **kw):
        assert route.request.method == "GET"
        if route.request.url == url:
            return route.fulfill(json={"items":[], "numberOfItems":0})
        assert route.request.url.startswith("https://" + runner.EDOF_HOST + "/espace-prive/html/")
        visits.append(route.request.url)
        route.fulfill(content_type="text/html", body="<script>fetch(" + json.dumps(url) + ")</script>")

    def read(_ctx, target, *, params, **kw):
        assert target == url and params["state"] == "notProcessed"
        reply = Mock(url=url, status=next(statuses))
        reply.body.return_value = b'{"items":[], "numberOfItems":0}'
        return reply

    monkeypatch.setattr(Route, "continue_", local)
    monkeypatch.setattr(APIRequestContext, "get", read)
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(executable_path=os.environ.get("EDOF_TEST_CHROMIUM"), headless=True)
        except Exception as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Chromium absent")
            raise
        live = {"pw":pw, "browser":browser}
        def poll():
            return runner.run_browser({"mode":"directory","owner":"A","provider":"integrale",
                                       "day_session":True,"shared_job":True}, live=live)

        assert poll()["code"] == "requests_ready"
        initial = len(visits)
        witness = live["pending_witness"]
        assert poll()["diagnostics"]["directory"]["retry_soon"]
        assert poll()["code"] == "requests_ready"
        snapshot = vault.get(directory.pending_key("A"))
        clock = runner.session_clock.read_clock(vault, "A")
        assert poll()["diagnostics"]["directory"]["retry_soon"]
        assert len(visits) == initial and live["pending_witness"] is witness
        second = poll()
        assert len(visits) > initial and live["pending_witness"] is not witness
        reopened = len(visits)
        if after_refresh == 503:
            assert second["code"] == "pending_unavailable" and not second.get("session_saved")
            assert second["diagnostics"]["directory"]["http"] == 503
            assert vault.get(directory.pending_key("A")) == snapshot
            assert runner.session_clock.read_clock(vault, "A") == clock
        else:
            assert second["code"] == "requests_ready" and not second["fresh_session"]
        assert poll()["code"] == "pending_unavailable"
        assert poll()["code"] == "requests_ready"
        assert len(visits) == reopened and len(browser.contexts) == 1
        assert not vault.get("efp-login-day")
        browser.close()
