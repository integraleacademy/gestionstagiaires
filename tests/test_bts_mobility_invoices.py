from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hmac
from io import BytesIO
from types import SimpleNamespace
import threading

from flask import Flask
from pypdf import PdfReader
import pytest
from reportlab.pdfgen.canvas import Canvas

import bts_mobility_invoices as mobility


class ApiError(RuntimeError):
    def __init__(self, status_code):
        self.status_code = status_code


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    key = 'fixture-authorization-key-for-mobility-123'
    monkeypatch.setenv('BTS_IMPORT_API_KEY', key)
    headers = {'Authorization': 'Bearer ' + hmac.digest(key.encode(), mobility.SCOPE, 'sha256').hex()}
    qonto = SimpleNamespace(app=Flask(__name__), PERSIST_DIR=tmp_path, QontoApiError=ApiError,
                            QontoPdfUnavailableError=ApiError, invoices=[], calls=[], attempts=0,
                            client={'id':'client', 'name':'AKTO', 'kind':'company', 'tax_identification_number':'123456789',
                                    'billing_address':{'street_address':'1 rue Test','zip_code':'75001','city':'Paris','country_code':'FR'}})
    def api(method, path, body=None, params=None, idempotency_key=None):
        qonto.calls.append((method, path))
        if path == '/v2/clients':
            return {'clients':[qonto.client] if qonto.client else []}
        assert path == '/v2/client_invoices' and method == 'POST' and idempotency_key
        qonto.attempts += 1
        if getattr(qonto, 'refuse', False):
            raise ApiError(422)
        receipt = dict(body, id='invoice-id', number='FL-TEST', total_amount=body['items'][0]['unit_price'])
        qonto.invoices.append(receipt)
        if getattr(qonto, 'interrupt', False):
            raise RuntimeError('lost response')
        return {'client_invoice': receipt}
    def pdf(invoice_id):
        invoice = next(i for i in qonto.invoices if i['id'] == invoice_id)
        buffer = BytesIO()
        pdf = Canvas(buffer)
        for i, line in enumerate([invoice['items'][0]['title'], *invoice['items'][0]['description'].splitlines()]):
            pdf.drawString(40, 750-i*20, line)
        pdf.save()
        return buffer.getvalue(), 'fixture.pdf'
    qonto._qonto_request = api
    qonto.get_qonto_invoice_iban = lambda: 'fixture-iban'
    qonto.list_qonto_invoices = lambda params: {'client_invoices':qonto.invoices, 'meta':{'next_page':None}}
    qonto.normalize_french_company_tax_id = lambda value: str(value or '')[:9]
    qonto.qonto_client_has_complete_billing_address = lambda client: all(client.get('billing_address', {}).get(k) for k in ('street_address','city','zip_code','country_code'))
    qonto.format_qonto_error_for_front = lambda exc: 'Données refusées par Qonto.'
    qonto.fetch_qonto_client_invoice_pdf = pdf
    mobility.register(qonto)
    return qonto, qonto.app.test_client(), headers


URL = '/api/integrations/bts/candidats/test/london-invoice'
DATA = dict(first_name='Émilie',last_name='Test',deca='00-D123',dossier='000456',amount='723,40',payer='AKTO')


def test_generate_and_download_from_original_invoice(gateway):
    q, web, headers = gateway
    assert web.get(URL).status_code == 401
    assert web.get(URL, headers=headers).json['invoice']['status'] == 'none'
    assert web.post(URL, json=DATA).status_code == 401
    for key in ('first_name','last_name','deca','dossier','payer','amount'):
        assert web.post(URL, json=dict(DATA, **{key:''}), headers=headers).status_code == 422
    assert not q.calls
    issued = web.post(URL,json=DATA,headers=headers)
    assert issued.json['invoice']['number'] == 'FL-TEST'
    inv, = q.invoices
    assert inv['status']=='unpaid' and inv['items'][0]['unit_price']=={'currency':'EUR','value':'723.40'}
    assert q.attempts == 1
    assert web.post(URL, json=dict(DATA, amount='999'), headers=headers).json['invoice']['amount']=='723.40'
    resp = web.get(URL+'/pdf', headers=headers)
    assert resp.mimetype=='application/pdf' and 'attachment' in resp.headers['Content-Disposition']
    text = PdfReader(BytesIO(resp.data)).pages[0].extract_text()
    assert all(value in text for value in ('Frais de mobilité internationale','Émilie Test','Numéro DECA : 00-D123','Numéro de dossier OPCO : 000456'))
    assert web.get(URL.replace('/test/', '/other/')+'/pdf', headers=headers).status_code == 404
    assert q.attempts == 1


def test_response_lost_then_recovered_and_validation_can_be_corrected(gateway):
    q, web, headers = gateway
    q.refuse = True
    assert web.post(URL,json=DATA,headers=headers).status_code==422
    assert web.get(URL,headers=headers).json['invoice']['status']=='none'
    q.refuse, q.interrupt = False, True
    assert web.post(URL,json=DATA,headers=headers).json['invoice']['status']=='pending'
    assert web.post(URL,json=DATA,headers=headers).json['invoice']['status']=='pending'
    with mobility.database(q) as db:
        db.execute('UPDATE invoices SET started=?', ((datetime.now(timezone.utc)-timedelta(days=1)).isoformat(),))
    assert web.get(URL,headers=headers).json['invoice']['status']=='issued'
    assert len(q.invoices)==1 and q.attempts==2


def test_concurrent_clicks_create_one_invoice(gateway):
    q, _, headers = gateway
    lock = threading.Barrier(2)
    def post():
        with q.app.test_client() as web:
            lock.wait()
            return web.post(URL,json=DATA,headers=headers).json['invoice']['status']
    with ThreadPoolExecutor(2) as pool:
        assert set(pool.map(lambda _:post(),range(2))) <= {'issued','pending'}
    assert q.attempts==1


def test_missing_billing_fields_are_requested_and_known_customer_is_completed(gateway):
    q, web, headers = gateway
    q.client.pop('tax_identification_number')
    q.client['billing_address'].pop('street_address')
    assert web.post(URL,json=DATA,headers=headers).json['fields']==['tax']
    with_tax=dict(DATA,tax='123456789')
    assert web.post(URL,json=with_tax,headers=headers).json['fields']==['street']
    updated=[]
    q.update_qonto_client=lambda cid, values:updated.append((cid,values))
    assert web.post(URL,json=dict(with_tax,street='1 rue Test'),headers=headers).json['invoice']['status']=='issued'
    assert updated[0][0]=='client' and updated[0][1]['billing_address']['city']=='Paris'
