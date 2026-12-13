"""Offline regression checks for local accounting actions."""
from pathlib import Path
import pytest
import app


@pytest.fixture
def invoice(tmp_path, monkeypatch):
    (tmp_path/'backups').mkdir()
    for name, folder in [('PERSIST_DIR', tmp_path), ('DATA_FILE', tmp_path/'data.json'),
                         ('BACKUP_DIR', tmp_path/'backups')]:
        monkeypatch.setattr(app, name, str(folder))
    monkeypatch.setattr(app, '_partner_postgres_active', lambda: False)
    monkeypatch.setattr(app, '_partner_postgres_shadow', lambda: False)
    c = app.app.test_client()
    with c.session_transaction() as auth:
        auth.update(admin_logged_in=True, admin_role='admin', admin_username='test')

    def make(status, **extra):
        data = {'sessions':[{'id':'S', 'training_type':'APS', 'date_start':'2027-01-04',
            'trainees':[{'id':'T', 'last_name':'Exemple', 'personal_amount':1700}]}]}
        line = app._billing_lines(data)[0]
        line.update(invoiceStatus=status, qontoInvoiceId='fixture', **extra)
        app._save_billing_line(data, line)
        app.save_data(data)
        return c, line['id']
    return make


@pytest.mark.parametrize('status,extra', [
    ('sent', {}), ('finalized', {}), ('paid', {'qonto_amount_paid_cents':170000}),
    ('draft', {'directDebitInstallments':[{'amount':100, 'status':'scheduled'}]}),
    ('draft', {'qonto_amount_paid_cents':60000}),
    ('draft', {'generationInProgress':True}),
    ('control', {'qonto_status':'finalized'}),
])
def test_reset_preserves_accounting_evidence(invoice, status, extra):
    c, key = invoice(status, **extra)
    r = c.post('/api/billing/cancel-or-reset', json={'lineId':key})
    assert r.status_code == 409 and not r.json['ok']
    assert app._billing_existing_map(app.load_data())[key]['qontoInvoiceId'] == 'fixture'


def test_local_draft_reset_keeps_reference_in_log(invoice):
    c, key = invoice('draft')
    r = c.post('/api/billing/cancel-or-reset', json={'lineId':key})
    assert r.status_code == 200 and r.json['line']['invoiceStatus'] == 'not_invoiced'
    log = app._billing_existing_map(app.load_data())[key]['logs'][-1]
    assert log['qonto_id'] == 'fixture' and 'local' in log['action'].lower()
    assert 'Qonto' in r.json['message']


def test_credit_note_request_does_not_claim_issuance(invoice):
    c, key = invoice('sent')
    r = c.post(f'/api/admin/billing-lines/{key}/create-credit-note')
    assert r.status_code == 200 and r.json['line']['creditNoteStatus'] == 'requested'
    assert not r.json['line']['qontoCreditNoteId']
    log = app._billing_existing_map(app.load_data())[key]['logs'][-1]
    assert 'demande' in log['action'].lower() and log['result'] == 'pending'
    assert r.json['issued'] is False


def test_reset_is_explicit_about_scope_on_both_screens():
    root = Path(__file__).resolve().parents[1]
    for path in ['static/js/trainee-sheet.js','templates/admin_sessions_billing.html']:
        content = (root/path).read_text(encoding='utf-8')
        assert 'Aucune annulation dans Qonto' in content
        assert 'Brouillon Qonto annulé' not in content


def test_credit_note_request_cannot_replace_existing_credit(invoice):
    c, key = invoice('sent', qontoCreditNoteId='existing', creditNoteStatus='issued')
    r = c.post(f'/api/admin/billing-lines/{key}/create-credit-note')
    assert r.status_code == 409
    assert app._billing_existing_map(app.load_data())[key]['creditNoteStatus'] == 'issued'


def test_repeated_credit_note_request_keeps_one_history_entry(invoice):
    c, key = invoice('sent')
    for _ in range(2):
        r = c.post(f'/api/admin/billing-lines/{key}/create-credit-note')
        assert r.status_code == 200 and r.json['issued'] is False
    logs = app._billing_existing_map(app.load_data())[key]['logs']
    assert len([item for item in logs if item['result'] == 'pending']) == 1
