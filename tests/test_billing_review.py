"""Accounting review uses the authorized local payload only."""
from copy import deepcopy
from unittest.mock import Mock
import pytest
import app


def dossier():
    return {'sessions':[dict(id='S', training_type='APS',date_start='2027-01-04',
        trainees=[dict(id='T',first_name='Test',last_name='Exemple',training_price=1700,personal_amount=1700)])]}


def link(data):
    row=app._billing_lines(data)[0]
    row.update(qontoInvoiceId='invoice-A',invoiceStatus='sent',qontoInvoiceNumber='TEST-1',
               qonto_total_amount_cents=170000,qonto_amount_paid_cents=60000)
    app._save_billing_line(data,row)


@pytest.fixture
def client(monkeypatch):
    state=dossier()
    monkeypatch.setattr(app,'load_data',lambda **kw:state)
    monkeypatch.setattr(app,'save_data',Mock(side_effect=AssertionError('no automatic repair')))
    monkeypatch.setattr(app,'_qonto_request',Mock(side_effect=AssertionError('no bank calls')))
    monkeypatch.setattr(app,'_financing_partner_module_enabled',lambda:True)
    c=app.app.test_client()
    with c.session_transaction() as auth:
        auth.update(admin_logged_in=True,admin_role='admin',admin_username='test')
    return c,state


@pytest.mark.parametrize('change',[{'personal_amount':0},{'first_name':'','last_name':''}])
def test_detached_document_is_listed_once_outside_totals(client,change):
    c,data=client
    link(data)
    data['sessions'][0]['trainees'][0].update(change)
    old=deepcopy(data)
    response=c.get('/api/admin/billing-lines').json
    assert response['lines']==[]
    item,=response['billing_review']
    assert item['kind']=='detached' and item['number']=='TEST-1'
    assert item['invoiceCents']==170000 and item['traineeId']=='T'
    assert 'qontoInvoiceId' not in item and data==old


def test_changed_local_amount_keeps_original_evidence(client):
    c,data=client
    link(data)
    data['sessions'][0]['trainees'][0]['personal_amount']=1600
    item,=c.get('/api/admin/billing-lines').json['billing_review']
    assert (item['kind'],item['localCents'],item['invoiceCents'])==('amount',160000,170000)


def test_same_invoice_on_two_people_requires_review(client):
    c,data=client
    link(data)
    data['sessions'][0]['trainees'].append(dict(data['sessions'][0]['trainees'][0],id='B'))
    row=next(l for l in app._billing_lines(data) if l['traineeId']=='B')
    row.update(qontoInvoiceId='invoice-A',invoiceStatus='sent',qontoInvoiceNumber='TEST-1',qonto_total_amount_cents=170000)
    app._save_billing_line(data,row)
    reviews=c.get('/api/admin/billing-lines').json['billing_review']
    assert {r['traineeId'] for r in reviews if r['kind']=='duplicate'}=={'T','B'}


def test_pending_credit_note_is_not_a_confirmed_credit(client):
    c,data=client
    link(data)
    data['billing_lines'][0]['creditNoteStatus']='requested'
    item,=c.get('/api/admin/billing-lines').json['billing_review']
    assert item['kind']=='credit'


def test_paid_receipt_on_cancelled_document_needs_review(client):
    c,data=client
    link(data)
    data['billing_lines'][0]['invoiceStatus']='cancelled'
    reviews=c.get('/api/admin/billing-lines').json['billing_review']
    assert any(r['kind']=='receipt' for r in reviews)


def test_reviews_do_not_publish_detached_details_outside_internal_admin(client):
    c,data=client
    link(data)
    data['sessions'][0]['trainees'][0]['personal_amount']=0
    with c.session_transaction() as s:
        s['admin_role']='viewer'
    assert c.get('/api/admin/billing-lines').json['billing_review']==[]
    with c.session_transaction() as s:
        s['admin_role']='admin'
    data['billing_lines'][0]['partner_id']='another-tenant'
    assert c.get('/api/admin/billing-lines').json['billing_review']==[]


def test_duplicate_legacy_and_structured_over_contract_blocks_both_paths(client):
    c,data=client
    data['sessions'][0]['trainees'][0]['financings']=[{'id':'p','type':'PERSONNEL','amount':1700}]
    result=c.get('/api/admin/billing-lines').json
    assert len(result['lines'])==2
    assert [r['kind'] for r in result['billing_review']]==['funding']
    for line in result['lines']:
        ok,details=app._issue_billing_invoice(data,line,{}, {},170000)
        assert not ok and 'financement' in details['error']
        assert not app.billing_chorus.snapshot(app,line)['canIssue']


def test_equal_legitimate_parts_are_not_automatically_rejected(client):
    c,data=client
    t=data['sessions'][0]['trainees'][0]
    t.update(personal_amount=850,financings=[{'id':'p','type':'AUTRE','amount':850}])
    result=c.get('/api/admin/billing-lines').json
    assert result['billing_review']==[]
    assert all(not line.get('fundingConflict') for line in result['lines'])
    assert app.billing_chorus.snapshot(app,next(l for l in result['lines'] if l['financingType']=='AUTRE'))['canIssue']


def test_regular_invoice_not_flagged_and_no_private_details_returned(client):
    c,data=client
    link(data)
    assert c.get('/api/admin/billing-lines').json['billing_review']==[]


@pytest.mark.parametrize('price,other',[('',1700),(1700,600)])
def test_ambiguous_mixture_warns_without_automatically_rejecting(client,price,other):
    c,data=client
    t=data['sessions'][0]['trainees'][0]
    t.update(training_price=price,financings=[{'id':'p','type':'PERSONNEL','amount':other}])
    result=c.get('/api/admin/billing-lines').json
    assert [r['kind'] for r in result['billing_review']]==['funding']
    assert all(not line.get('fundingConflict') for line in result['lines'])
