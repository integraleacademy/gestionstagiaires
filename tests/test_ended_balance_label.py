"""Financial labels must explain the scope of the existing collection rule."""
import datetime
import re
from unittest.mock import Mock

import pytest

import app


@pytest.mark.parametrize('person,external,expected,review', [
    ({'training_price':1700}, False, ['Hors CPF', 'À vérifier'], True),
    ({'training_price':1700, 'cpf_amount':1700}, False, ['Hors CPF', '0,00 €'], False),
    ({'training_price':5, 'personal_amount':5}, False, ['Hors CPF', '5,00 €'], False),
    ({'training_price':5.01, 'personal_amount':5.01}, False, ['Hors CPF', '5,01 €'], False),
    ({'training_price':980, 'other_amount':980}, True, ['Hors CPF', '980,00 € à vérifier'], True),
])
def test_ended_card_explains_scope_and_review(monkeypatch, person, external, expected, review):
    today = datetime.date.today()
    course = dict(id='S', training_type='APS', name='Session de test', partner_id=app.INTEGRALE_PARTNER_ID,
                  date_start=(today-datetime.timedelta(days=45)).isoformat(),
                  date_end=(today-datetime.timedelta(days=2)).isoformat(),
                  trainees=[dict(id='T', last_name='Exemple', **person)])
    lines = []
    if external:
        lines.append(dict(id=app._billing_line_id('S', 'T', 'AUTRE', 'legacy'), sessionId='S',
                          traineeId='T', financingType='AUTRE', financingRef='legacy',
                          invoiceStatus='external_generated', amount=980))
    monkeypatch.setattr(app, 'load_data', lambda **kw: {'sessions':[course], 'billing_lines':lines})
    monkeypatch.setattr(app, '_load_wedof_webhooks', lambda: [])
    remote = Mock(side_effect=AssertionError('The label never requires a live bank call'))
    monkeypatch.setattr(app, '_qonto_request', remote)
    client = app.app.test_client()
    with client.session_transaction() as auth:
        auth.update(admin_logged_in=True, admin_role='admin')
    html = client.get('/admin/sessions/ended-cards').text
    badge = re.search(r'<a class="pill pill-financial-[^"]*" href="([^"]+)"[^>]*>(.*?)</a>', html, re.S)
    assert badge and badge.group(1) == '/admin/sessions/S/trainees/financial'
    label = ' '.join(badge.group(2).split())
    assert 'clôturée' not in label.lower()
    assert all(text in label for text in expected), label
    assert ('session-card--financial-review' in html) == review
    remote.assert_not_called()
