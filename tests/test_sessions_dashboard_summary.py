import json
from unittest.mock import Mock

import pytest
from flask import template_rendered

import app as host


def sign_in(client, **fields):
    with client.session_transaction() as user:
        user.clear()
        user.update(admin_logged_in=True, admin_role="admin", partner_id=host.INTEGRALE_PARTNER_ID)
        user.update(fields)


@pytest.fixture
def store(monkeypatch, tmp_path):
    path = tmp_path / "data.json"
    monkeypatch.setattr(host, "DATA_FILE", str(path))
    monkeypatch.setattr(host, "PERSIST_DIR", str(tmp_path))
    monkeypatch.setattr(host, "_sessions_dashboard_cache", host.OrderedDict())
    monkeypatch.setenv("PARTNER_POSTGRES_MODE", "off")
    def write(name, count=1):
        # The older "stagiaires" roster and missing partner ID must still work.
        payload = {"sessions": [
            {"id": "local", "name": name, "training_type": "APS", "date_start": "2099-12-01",
             "stagiaires": [{"id": str(i), "first_name": "Test", "last_name": "Inscrit"} for i in range(count)]},
            {"id": "external", "name": "Autre organisme", "partner_id": "external", "trainees": []},
        ], "partners": [{"id": "external", "name": "Partenaire"}], "unrelated_history": ["large" * 1000]}
        replacement = tmp_path / "next.json"
        replacement.write_text(json.dumps(payload))
        replacement.replace(path)
        return payload
    write("Session initiale")
    return write


def test_normal_get_reuses_summary_and_observes_committed_changes(store, monkeypatch):
    client = host.app.test_client()
    assert client.get("/admin/sessions").status_code == 302
    sign_in(client)
    read = Mock(wraps=host.sessions_dashboard.read)
    monkeypatch.setattr(host.sessions_dashboard, "read", read)
    monkeypatch.setattr(host, "load_data", Mock(side_effect=AssertionError("full store read")))
    first = client.get("/admin/sessions")
    assert first.status_code == 200 and "Session initiale" in first.text
    assert "Autre organisme" not in first.text
    second = client.get("/admin/sessions")
    assert 'summary;desc="hit"' in second.headers["Server-Timing"]
    assert first.data == second.data and read.call_count == 1
    store("Session mise à jour")
    changed = client.get("/admin/sessions")
    assert "Session mise à jour" in changed.text and "Session initiale" not in changed.text
    assert read.call_count == 2


@pytest.mark.parametrize("count,capacity,expected,detail,tone", [
    (0, 12, "0 / 12", "12 libres · 0 %", "low"),
    (7, 12, "7 / 12", "5 libres · 58 %", "low"),
    (7, 10, "7 / 10", "3 libres · 70 %", "partial"),
    (7, 8, "7 / 8", "1 libre · 88 %", "partial"),
    (12, 12, "12 / 12", "0 libres · 100 %", "full"),
    (13, None, "13 / 12", "0 libres · 108 %", "full"),
])
def test_session_occupancy(store, count, capacity, expected, detail, tone):
    payload = store("Formation", count)
    if capacity:
        payload["sessions"][0]["platform_catalogue"] = {"id":"p", "source":{"capacity":capacity}}
    with open(host.DATA_FILE, "w") as stream:
        json.dump(payload, stream)
    client = host.app.test_client()
    sign_in(client)
    html = client.get("/admin/sessions").text.split('class="session-occupancy">', 1)[1].split('</div>', 1)[0]
    assert expected in html and detail in html and f'data-fill="{tone}"' in html
    assert ('title="Capacité par défaut du catalogue"' in html) == (capacity is None)
    if count >= (capacity or 12):
        assert "width:100%" in html


def test_partner_and_crm_requests_do_not_reuse_the_internal_summary(store):
    client = host.app.test_client()
    sign_in(client)
    client.get("/admin/sessions")
    prefill = client.get("/admin/sessions?crm_prefill=inconnu")
    assert prefill.status_code == 200 and 'summary;desc="built"' in prefill.headers["Server-Timing"]
    sign_in(client, partner_id="external", admin_role="partner_admin")
    scoped = client.get("/admin/sessions")
    assert scoped.status_code == 200 and "Autre organisme" in scoped.text and "Session initiale" not in scoped.text
    assert "Session initiale" not in client.get("/admin/sessions").text


def test_write_during_cold_build_does_not_publish_stale_data(store, monkeypatch):
    client = host.app.test_client()
    sign_in(client)
    read = host.sessions_dashboard.read
    def racing_read(path):
        old = read(path)
        store("Après modification")
        return old
    monkeypatch.setattr(host.sessions_dashboard, "read", racing_read)
    assert "Session initiale" in client.get("/admin/sessions").text
    assert not host._sessions_dashboard_cache
    monkeypatch.setattr(host.sessions_dashboard, "read", read)
    assert "Après modification" in client.get("/admin/sessions").text


def test_legacy_and_projected_cards_match_and_new_enrolment_updates_total(store, monkeypatch):
    client = host.app.test_client()
    sign_in(client)
    rendered = []
    def record(sender, template, context, **extra):
        rendered.append((context["sessions"], context["yearly_training_counts"], context["initial_navigation_counts"]))
    with template_rendered.connected_to(record, host.app):
        # The CRM route uses the original complete loader. Compare the same
        # legacy roster, then change the source after a cached normal visit.
        assert client.get("/admin/sessions?crm_prefill=missing").status_code == 200
        assert client.get("/admin/sessions").status_code == 200
        assert rendered[-2] == rendered[-1]
        assert rendered[-1][0][0]["total"] == 1
        store("Session initiale", count=2)
        assert client.get("/admin/sessions").status_code == 200
        assert rendered[-1][0][0]["total"] == 2
