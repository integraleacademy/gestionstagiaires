from decimal import Decimal
from threading import Event, Thread
from unittest.mock import Mock

import pytest

import app


@pytest.fixture
def billing(tmp_path, monkeypatch):
    for name, value in {'PERSIST_DIR': tmp_path, 'DATA_FILE': tmp_path/'data.json',
                        'BACKUP_DIR': tmp_path/'backups'}.items():
        monkeypatch.setattr(app, name, str(value))
    (tmp_path/'backups').mkdir()
    monkeypatch.setattr(app, '_partner_postgres_active', lambda: False)
    monkeypatch.setattr(app, '_partner_postgres_shadow', lambda: False)
    monkeypatch.setattr(app, '_qonto_is_configured', lambda: True)
    monkeypatch.setattr(app, '_qonto_request', Mock(side_effect=AssertionError('No banking transport in tests')))
    monkeypatch.setattr(app, 'get_qonto_invoice_iban', lambda: 'TEST')
    monkeypatch.setattr(app, 'get_or_create_qonto_billing_client', lambda _: {'id': 'test-client'})
    provider = {}

    def create(payload):
        key = f'test-{len(provider)+1}'
        item = payload['items'][0]
        if len(item['title']) > 120:
            raise app.QontoApiError(422, "`title` can't exceed `120`.")
        gross = Decimal(item['unit_price']['value']) * (1 + Decimal(item['vat_rate']))
        provider[key] = {'id': key, 'status': 'draft', 'number': f'TEST-{len(provider)+1}',
                         'total_amount': {'value': f'{gross:.2f}', 'currency': 'EUR'}}
        return {'client_invoice': provider[key].copy()}

    def finalize(key):
        provider[key]['status'] = 'finalized'
        return {'client_invoice': provider[key].copy()}

    monkeypatch.setattr(app, 'create_qonto_invoice', Mock(side_effect=create))
    monkeypatch.setattr(app, 'get_qonto_invoice', lambda key: {'client_invoice': provider[key].copy()})
    monkeypatch.setattr(app, 'finalize_qonto_invoice', Mock(side_effect=finalize))
    app.save_data({'sessions': [{
        'id': 'S', 'training_type': 'APS', 'date_start': '2027-01-04', 'date_end': '2027-03-15',
        'trainees': [{'id': 'T', 'first_name': 'Camille', 'last_name': 'Test', 'other_amount': 1650,
                      'address': '1 rue Exemple', 'zip_code': '75001', 'city': 'Paris'}],
    }]})
    return admin_client(), provider


def admin_client():
    client = app.app.test_client()
    with client.session_transaction() as session:
        session.update(admin_logged_in=True, admin_role='admin', admin_username='test')
    return client


def rows(client):
    response = client.get('/api/admin/billing-lines')
    assert response.status_code == 200
    return response.json['lines']


def draft(client, line, **choice):
    return client.post('/api/billing/create-draft', json={'lineId': line['id'], **choice})


def test_separate_invoices_then_balance_after_reload(billing):
    client, provider = billing
    first, = rows(client)
    chosen = dict(invoiceAmountCents=125400, expectedAmountCents=165000)
    first_draft = draft(client, first, **chosen)
    assert first_draft.status_code == 200, first_draft.json
    assert client.post('/api/billing/finalize', json={'lineId': first['id']}).status_code == 200
    assert not draft(client, first, **chosen).json['ok']
    issued, balance = rows(client)
    assert [(row['amount'], row['qontoInvoiceId']) for row in (issued, balance)] == [(1254, 'test-1'), (396, None)]
    assert len(provider) == 1
    assert balance['invoicePartIndex'] == 2 and balance['mandateAvailableCents'] == 39600
    trainee = app.load_data()['sessions'][0]['trainees'][0]
    assert app.calculate_trainee_financial_summary(trainee, [issued, balance])['invoiced_total_cents'] == 125400
    assert not draft(client, balance, invoiceAmountCents=39601).json['ok']
    assert draft(client, balance, expectedAmountCents=39600, invoiceAmountCents=39600).status_code == 200
    assert client.post('/api/billing/finalize', json={'lineId': balance['id']}).status_code == 200
    final = rows(client)
    assert [(row['qontoInvoiceNumber'], row['amount']) for row in final] == [('TEST-1', 1254), ('TEST-2', 396)]
    assert [row['total_amount']['value'] for row in provider.values()] == ['1254.00', '396.00']
    assert app.calculate_trainee_financial_summary(trainee, final)['invoiced_total_cents'] == 165000
    assert app.calculate_trainee_financial_summary(trainee, final)['paid_total_cents'] == 0
    data = app.load_data()
    assert app._transfer_trainee_billing_lines(data, 'T', 'S', 'S2') == 2
    data['sessions'][0]['id'] = 'S2'
    assert [row['qontoInvoiceId'] for row in app._billing_lines(data)] == ['test-1', 'test-2']


def test_partial_company_invoices_keep_the_full_description_and_multiline_notes(billing):
    client, provider = billing
    line, = rows(client)
    notes = ("Bénéficiaire : Camille Test\nRéférence du dossier : TEST-42\n"
             "Formation : Agent de prévention et de sécurité (APS)\nPériode : du 4 janvier au 15 mars 2027")
    recipient = {'companyName': 'Entreprise Exemple', 'address': '2 rue Exemple', 'zipCode': '75001',
                 'city': 'Paris', 'siret': '12345678901234', 'invoiceNotes': notes}

    for index, cents in enumerate((125400, 39600), 1):
        description = app.qonto_invoice_item_label({**line, 'invoicePartIndex': index})
        assert len(description) > 120
        result = draft(client, line, invoiceAmountCents=cents, invoiceRecipient=recipient)
        assert result.status_code == 200, result.json
        payload = app.create_qonto_invoice.call_args.args[0]
        item, = payload['items']
        assert item['title'] == f'Facture partielle n° {index} · APS'
        assert len(item['title']) <= 40
        assert item['description'] == description
        assert payload['footer'] == notes
        assert client.post('/api/billing/finalize', json={'lineId': line['id']}).status_code == 200
        line = rows(client)[-1]

    assert [invoice['total_amount']['value'] for invoice in provider.values()] == ['1254.00', '396.00']


def test_qonto_item_title_boundary_preserves_full_text_and_long_training_names():
    exact = 'É' * 40
    assert app._qonto_invoice_item_text(exact, 'APS') == {'title': exact, 'description': exact}
    longer = exact + 'é'
    assert app._qonto_invoice_item_text(longer, 'APS') == {
        'title': 'Agent de Prévention et de Sécurité (APS)', 'description': longer,
    }
    formation = 'Sécurité événementielle ' * 10
    description = f'{formation} - Session du 04/01/2027 au 15/03/2027'
    for index in (None, 12):
        item = app._qonto_invoice_item_text(description, formation, index)
        assert len(item['title']) <= 40 and item['title'].endswith('…')
        assert item['title'].startswith('Facture partielle n° 12 · ' if index else 'Sécurité événementielle')
        assert item['description'] == description


def test_repeated_parts_and_fractional_cent_validation(billing):
    client, provider = billing
    row, = rows(client)
    for value in (0, -1, True, 2.3, None, '1254', 165001):
        assert draft(client, row, invoiceAmountCents=value).status_code == 400
    assert draft(client, row, invoiceAmountCents=10, expectedAmountCents=10).status_code == 400
    assert not provider
    for value in (20001, 20001, 124997, 1):
        row = rows(client)[-1]
        result = draft(client, row, invoiceAmountCents=value)
        assert result.status_code == 200, result.json
    assert [row['amount'] for row in rows(client)] == [200.01, 200.01, 1249.97, 0.01]


def test_full_amount_is_still_one_invoice(billing):
    client, provider = billing
    line, = rows(client)
    assert draft(client, line).status_code == 200
    issued, = rows(client)
    assert issued['id'] == line['id'] and not issued.get('invoicePartIndex')
    assert provider['test-1']['total_amount']['value'] == '1650.00'


def test_rejection_releases_amount_and_timeout_keeps_it_reserved(billing, monkeypatch):
    client, _ = billing
    line, = rows(client)
    create = Mock(side_effect=app.QontoApiError(422, 'Invalid invoice'))
    monkeypatch.setattr(app, 'create_qonto_invoice', create)
    assert draft(client, line, invoiceAmountCents=125400).status_code == 400
    open_line, = rows(client)
    assert open_line['amount'] == 1650 and not open_line['generationInProgress']
    create.side_effect = TimeoutError('No confirmation')
    assert draft(client, line, invoiceAmountCents=125400).status_code == 400
    held, = rows(client)
    assert held['generationInProgress'] and held['amount'] == 1254
    assert draft(client, held).json['ignored'] and create.call_count == 2


def test_concurrent_click_cannot_issue_second_invoice(billing, monkeypatch):
    client, provider = billing
    line, = rows(client)
    entered, finish = Event(), Event()
    original = app.create_qonto_invoice
    result = []

    def delayed(payload):
        entered.set()
        assert finish.wait(10)
        return original(payload)

    monkeypatch.setattr(app, 'create_qonto_invoice', delayed)
    worker = Thread(target=lambda: result.append(draft(admin_client(), line, invoiceAmountCents=125400).status_code))
    worker.start()
    try:
        assert entered.wait(10)
        assert draft(client, line, invoiceAmountCents=125400).status_code == 400
    finally:
        finish.set()
        worker.join(10)
    assert result == [200] and len(provider) == 1


def test_split_keeps_recipient_and_bounds_each_payment_plan(billing, monkeypatch):
    client, _ = billing
    line, = rows(client)
    plan = {'paymentMode': 'sepa', 'schedule': [{'date': '2027-01-20', 'amount': 1650}]}
    recipient = {'companyName': 'Entreprise Exemple', 'address': '2 rue Exemple', 'zipCode': '75001',
                 'city': 'Paris', 'siret': '12345678901234'}
    assert draft(client, line, invoiceAmountCents=125400, paymentPlan=plan).status_code == 400
    app.create_qonto_invoice.assert_not_called()
    monkeypatch.setattr(app, '_setup_qonto_direct_debit_for_line', Mock())
    plan['schedule'][0]['amount'] = 1254
    assert draft(client, line, invoiceAmountCents=125400, paymentPlan=plan,
                 invoiceRecipient=recipient).status_code == 200
    issued, balance = rows(client)
    assert issued['companyName'] == balance['companyName'] == recipient['companyName']
    assert balance['clientAddress'] == recipient['address']
    assert balance['directDebitInstallments'] == []
    data = app.load_data()
    trainee = data['sessions'][0]['trainees'][0]
    trainee['other_amount'] = 1454
    assert [r['amount'] for r in app._billing_lines(data)] == [1254, 200]
    trainee['other_amount'] = 0
    retained, = app._billing_lines(data)
    assert retained['amount'] == 1254 and retained['qontoInvoiceId'] == 'test-1'


def test_split_draft_with_wrong_remote_total_cannot_be_finalized(billing):
    client, provider = billing
    line, = rows(client)
    assert draft(client, line, invoiceAmountCents=125400).status_code == 200
    provider['test-1']['total_amount']['value'] = '1650.00'
    assert client.post('/api/billing/finalize', json={'lineId': line['id']}).status_code == 400
    app.finalize_qonto_invoice.assert_not_called()
    provider['test-1']['total_amount']['value'] = '1254.00'
    assert client.post('/api/billing/finalize', json={'lineId': line['id']}).status_code == 200
    assert len(provider) == 1
