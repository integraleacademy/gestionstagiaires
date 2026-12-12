"""Offline CHORUS workflows. All bank calls use in-memory fixtures."""
from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pymupdf
import pytest
from pypdf import PdfReader, PdfWriter

import app as host
import billing_chorus as chorus

BASE = chorus.BASE
HEADERS = {'X-Chorus': '1'}
TRAINEE = '/api/billing/trainee/T1/session/S1?local=1'


def pdf(text='Facture test', *, hybrid=False):
    with pymupdf.open() as doc:
        doc.new_page().insert_text((60, 90), text)
        if hybrid:
            doc.embfile_add('factur-x.xml', b'<invoice>secret-test-value</invoice>')
            doc.set_xml_metadata('<metadata>urn:factur-x</metadata>')
            doc.xref_set_key(doc.pdf_catalog(), 'AF', '[]')
        return doc.tobytes()


def order(**overrides):
    data = dict(requestId=uuid4().hex, recipient='Ville Test', siret='12345678900010',
                commitment='BC-42', service='RH', street='1 rue Test', postcode='75002', city='Paris',
                issued='2026-09-10', due='2026-10-10', vat='0', amount='1500.00', title='Formation')
    return {**data, **overrides}


def upload(client, content=None, **extra):
    data = dict(pdf=(BytesIO(pdf(hybrid=True) if content is None else content), 'externe.pdf'),
                number='F-100', amount='200,80', issued='2026-09-01', recipient='Ville Test')
    return client.post(BASE+'/import', headers=HEADERS, data={**data, **extra})


def post(c, suffix, **data):
    return c.post(BASE+'/'+suffix, headers=HEADERS, json=data)


def rows(c):
    response = c.get(BASE)
    assert response.status_code == 200
    return response.json['rows']


@pytest.fixture
def env(tmp_path, monkeypatch):
    data = {'sessions':[{'id':'S1', 'training_type':'APS', 'date_start':'2026-09-01',
                         'date_end':'2026-09-30', 'trainees':[{'id':'T1', 'first_name':'Test',
                         'last_name':'Exemple', 'other_amount':1500, 'personal_amount':500}]}]}
    monkeypatch.setattr(host, 'PERSIST_DIR', str(tmp_path))
    monkeypatch.setattr(host, 'load_data', lambda: deepcopy(data))
    monkeypatch.setattr(host, 'save_data', lambda updated:data.update(deepcopy(updated)))
    monkeypatch.setattr(host, '_financing_partner_module_enabled', lambda:True)
    monkeypatch.setattr(host, 'get_qonto_invoice_iban', lambda:'TEST')
    for name in ('send_qonto_invoice','_setup_qonto_direct_debit_for_line','create_qonto_invoice',
                 'finalize_qonto_invoice','_qonto_get_json','_qonto_auth_headers'):
        if hasattr(host, name):
            monkeypatch.setattr(host, name, Mock(side_effect=AssertionError(name)))
    monkeypatch.setattr(host.requests.sessions.Session, 'request', Mock(side_effect=AssertionError('No HTTP')))
    fake = dict(id='q1', number='FV-1', status='unpaid', issue_date='2026-09-10',
                client_id='c1', purchase_order='BC-42', total_amount={'value':'1500.00'})
    bank = Mock(return_value={'client_invoice':fake})
    monkeypatch.setattr(host, '_qonto_request', bank)
    monkeypatch.setattr(host, 'get_qonto_invoice', lambda qid: {'client_invoice':fake})
    monkeypatch.setattr(host, 'find_qonto_invoice_by_number', lambda number: fake)
    monkeypatch.setattr(host, 'fetch_qonto_client_invoice_pdf', lambda qid:(pdf(hybrid=True),'test.pdf'))
    monkeypatch.setattr(chorus, 'company_client', lambda *args:dict(id='c1', name='Ville Test'))
    c = host.app.test_client()
    with c.session_transaction() as auth:
        auth.update(admin_logged_in=True, admin_role='admin')
    line = next(l for l in host._billing_lines(data) if l['financingType']=='AUTRE')
    return SimpleNamespace(c=c, data=data, line=line, bank=bank, fake=fake)


def test_pdf_copy_keeps_pages_and_text_but_removes_embedded_xml():
    original = pdf(hybrid=True)
    copy = chorus.plain_pdf(original)
    assert PdfReader(BytesIO(original)).attachments
    result = PdfReader(BytesIO(copy))
    assert not result.attachments and len(result.pages)==1
    assert 'Facture test' in result.pages[0].extract_text()
    assert not {'/AF','/Names','/Metadata'} & set(result.root_object)
    assert b'factur-x' not in copy and b'secret-test-value' not in copy
    with pymupdf.open(stream=original) as src, pymupdf.open(stream=copy) as dst:
        assert src[0].get_pixmap().samples == dst[0].get_pixmap().samples


def test_import_edit_payment_dates_recipient_and_conflict(env):
    c = env.c
    assert upload(c).status_code == 200
    entry, = rows(c)
    assert entry['total']==20080 and entry['document'] and entry['payment']=='unpaid'
    key = entry['id']
    assert post(c,key,revision=1,section='recipient',recipient='Mairie',siret='123').status_code==400
    assert post(c,key,revision=1,section='recipient',recipient='Mairie',siret='12345678900010',
                service='Formation',commitment='E1',contact='Appeler le service RH').status_code==200
    assert post(c,key,revision=1,section='tracking',paid='0').status_code==409
    for date in ('2026-01-01','2999-01-01','2026-02-31'):
        assert post(c,key,revision=2,section='tracking',deposited=date,paid='0').status_code==400
    assert post(c,key,revision=2,section='tracking',paid='201').status_code==400
    assert post(c,key,revision=2,section='tracking',reference='C001',deposited='2026-09-12',
                notes='<test>',paid='100.45',paidOn='2026-10-12').status_code==200
    entry, = rows(c)
    assert (entry['recipient'],entry['service'],entry['commitment'])==('Mairie','Formation','E1')
    assert entry['deposited']=='2026-09-12' and entry['reference']=='C001' and entry['notes']=='<test>'
    assert entry['payment']=='partially_paid' and entry['paid']==10045
    assert post(c,key,revision=3,section='tracking',paid='200.80',deposited='').status_code==200
    entry, = rows(c)
    assert entry['payment']=='paid' and entry['deposited']==''
    result = c.get(BASE+'/'+key+'/pdf')
    assert result.mimetype=='application/pdf' and result.headers['Content-Disposition'].startswith('attachment;')
    assert not PdfReader(BytesIO(result.data)).attachments
    assert 'billing_lines' not in env.data
    env.bank.assert_not_called()


def test_import_validation_and_duplicate_files(env):
    c = env.c
    encrypted = PdfWriter()
    encrypted.add_blank_page(10,10)
    encrypted.encrypt('test')
    content = BytesIO()
    encrypted.write(content)
    for invalid in (b'not a PDF', b'%PDF-1.6 garbage', content.getvalue()):
        assert upload(c,invalid).status_code==400
    assert upload(c,b'a' * (chorus.MAX_PDF+1)).status_code==413
    for amount in ('NaN','0','-9','1.235'):
        assert upload(c,amount=amount).status_code==400
    original = pdf()
    assert upload(c, original).status_code==200
    assert upload(c, original, number='F-123').status_code==409
    assert upload(c, pdf('Another document'), number='f-100').status_code==409
    assert len(rows(c))==1


def test_trainee_select_one_existing_invoice_preserve_deposit_after_recheck(env):
    c, line = env.c, env.line
    line.update(qontoInvoiceId='q1', qontoInvoiceNumber='FV-1', invoiceStatus='sent',
                companyName='Mairie', siret='12345678900010')
    host._save_billing_line(env.data,line)
    def toggle(enabled):
        return post(c,'link',lineId=line['id'],qontoId='q1',enabled=enabled)
    assert toggle(True).status_code==200
    assert toggle(True).status_code==200
    entry, = rows(c)
    assert entry['recipient']=='Mairie' and entry['qontoId']=='q1'
    assert post(c,entry['id'],section='tracking',revision=1,deposited='2026-09-20',notes='Test').status_code==200
    assert toggle(False).status_code == 200 and rows(c)==[]
    assert toggle(True).status_code == 200
    checked = [l['id'] for l in c.get(TRAINEE).json['lines'] if l['chorusId']]
    assert checked == [line['id']]
    env.fake['amount_paid']={'value':'123.40'}
    assert post(c,entry['id']+'/sync').status_code==200
    updated, = rows(c)
    assert updated['payment']=='partially_paid' and updated['paid']==12340
    assert updated['deposited']=='2026-09-20' and updated['notes']=='Test'
    assert c.get(BASE+'/'+entry['id']+'/pdf').data.startswith(b'%PDF')
    env.bank.assert_not_called()


def test_trainee_preselect_and_create_linked_invoice(env):
    c, line = env.c, env.line
    key = post(c,'link',lineId=line['id'],enabled=True).json['id']
    assert rows(c)[0]['canIssue']
    assert post(c,'qonto',**order(id=key,amount='1600')).status_code==409
    response = post(c,'qonto',**order(id=key))
    assert response.status_code==200, response.json
    linked, = rows(c)
    assert linked['id']==key and linked['number']=='FV-1' and linked['recipient']=='Ville Test'
    assert host._find_billing_line(env.data,line['id'])['qontoInvoiceId']=='q1'
    assert post(c,'qonto',**order(id=key)).status_code==409
    assert env.bank.call_count==1


def test_line_selected_before_creation_binds_only_once(env):
    c, line = env.c, env.line
    key = post(c,'link',lineId=line['id'],enabled=True).json['id']
    line.update(qontoInvoiceId='q1',qontoInvoiceNumber='FV-1',invoiceStatus='finalized')
    host._save_billing_line(env.data,line)
    entry, = rows(c)
    assert entry['id']==key and entry['qontoId']=='q1'
    assert post(c,key,revision=entry['revision'],section='tracking',deposited='2026-09-20').status_code==200
    line.update(qontoInvoiceId='q2',qontoInvoiceNumber='FV-2')
    host._save_billing_line(env.data,line)
    assert post(c,'link',lineId=line['id'],enabled=True,qontoId='q1').status_code==409
    assert post(c,'link',lineId=line['id'],enabled=True,qontoId='q2').status_code==200
    changed = {r['qontoId']:r for r in rows(c)}
    assert changed['q1']['deposited']=='2026-09-20' and not changed['q2'].get('deposited')


def test_standalone_qonto_payment_and_idempotence(env):
    c = env.c
    data = order()
    response = post(c,'qonto',**data)
    assert response.status_code==200, response.json
    key = response.json['id']
    assert post(c,'qonto',**data).json['id']==key
    assert env.bank.call_count == 1
    method,path,body = env.bank.call_args.args
    assert (method,path)==('POST','/v2/client_invoices')
    assert body['status']=='unpaid' and body['purchase_order']=='BC-42'
    assert body['payment_methods']=={'iban':'TEST'} and body['items'][0]['unit_price']['value']=='1500.00'
    assert env.bank.call_args.kwargs['idempotency_key']
    entry, = rows(c)
    assert entry['payment']=='unpaid' and not entry.get('deposited')
    assert not PdfReader(BytesIO(c.get(BASE+'/'+key+'/pdf').data)).attachments
    env.fake['status']='paid'
    assert post(c,key+'/sync').status_code==200
    entry, = rows(c)
    assert entry['payment']=='paid' and entry['paid']==150000
    assert 'billing_lines' not in env.data


def test_lost_response_reconciles_instead_of_reissuing(env):
    c=env.c
    env.bank.side_effect = RuntimeError('lost response')
    assert post(c,'qonto',**order()).status_code==502
    assert post(c,'qonto',**order()).status_code==409
    entry, = rows(c)
    assert entry['state']=='pending'
    assert post(c,entry['id']+'/sync',number='FV-1').status_code==200
    assert rows(c)[0]['qontoId']=='q1' and env.bank.call_count==1


def test_auth_scope_read_only_and_csrf(env):
    c=env.c
    assert c.post(BASE+'/qonto',json=order()).status_code==403
    assert c.post(BASE+'/qonto',headers={**HEADERS,'Sec-Fetch-Site':'cross-site'},json=order()).status_code==403
    assert 'CHORUS' in c.get('/admin/sessions/facturation').text
    assert 'Créer une facture Qonto' in c.get('/admin/sessions/facturation?view=chorus').text
    with c.session_transaction() as a:
        a['admin_role']='viewer'
    assert c.get(BASE).status_code==200 and upload(c).status_code==403
    assert 'id="ch-create"' not in c.get('/admin/sessions/facturation?view=chorus').text
    with c.session_transaction() as a:
        a.update(admin_role='admin',assist_partner_id='outside')
    assert c.get(BASE).status_code==403
    assert post(c,'qonto',**order()).status_code==403
    with c.session_transaction() as a:
        a.clear()
    assert c.get(BASE).status_code==401
    env.bank.assert_not_called()


def test_external_registration_import_and_correction(env):
    c,line = env.c,env.line
    line.update(invoiceStatus='external_generated')
    host._save_billing_line(env.data,line)
    key = post(c,'link',lineId=line['id'],enabled=True).json['id']
    assert not rows(c)[0]['recipient']  # A trainee name is not a public-sector buyer.
    assert upload(c,id=key).status_code==200
    entry, = rows(c)
    assert entry['document'] and entry['lineId']==line['id'] and entry['number']=='F-100'
    response = post(c,key,revision=entry['revision'],section='tracking',number='F-101',amount='230.25',
                    title='Acompte',issued='2026-09-10',paid='230.25',deposited='2026-09-12')
    assert response.status_code==200
    entry, = rows(c)
    assert entry['number']=='F-101' and entry['total']==23025 and entry['payment']=='paid'
    assert host._find_billing_line(env.data,line['id'])['invoiceStatus']=='external_generated'
    env.bank.assert_not_called()


def test_draft_becomes_downloadable_after_existing_finalization(env):
    c,line = env.c,env.line
    line.update(qontoInvoiceId='q1',invoiceStatus='draft')
    host._save_billing_line(env.data,line)
    key = post(c,'link',lineId=line['id'],qontoId='q1',enabled=True).json['id']
    assert c.get(BASE+'/'+key+'/pdf').status_code==409
    line.update(invoiceStatus='finalized',qontoInvoiceNumber='FV-1')
    host._save_billing_line(env.data,line)
    entry, = rows(c)
    assert c.get(BASE+'/'+key+'/pdf').status_code==200
    assert post(c,key,section='tracking',revision=entry['revision'],deposited='2026-10-01').status_code==200


def test_lost_linked_receipt_and_reconciliation(env):
    c,line = env.c,env.line
    key=post(c,'link',lineId=line['id'],enabled=True).json['id']
    env.bank.side_effect=RuntimeError('connection lost')
    assert post(c,'qonto',**order(id=key)).status_code==502
    entry, = rows(c)
    assert entry['state']=='pending' and not entry['canIssue']
    assert post(c,'link',lineId=line['id'],enabled=False).status_code==409
    assert post(c,key+'/sync',number='FV-other').status_code==409
    assert post(c,key+'/sync',number='FV-1').status_code==200
    assert host._find_billing_line(env.data,line['id'])['qontoInvoiceId']=='q1'
    assert env.bank.call_count==1


def test_invoice_refused_and_mismatched_qonto_customer(env,monkeypatch):
    c=env.c
    env.bank.side_effect=host.QontoApiError(422,'Invalid invoice')
    assert post(c,'qonto',**order()).status_code==502
    assert rows(c)==[]
    monkeypatch.setattr(chorus,'company_client',lambda *args:{'id':'c2','name':'Autre client'})
    assert post(c,'qonto',**order()).status_code==400
    assert env.bank.call_count==1


def wedof_fixture(env):
    trainee = env.data['sessions'][0]['trainees'][0]
    trainee.update(cpf_amount=1500, cpf_validated=True, other_amount=0, personal_amount=0)
    snapshot = dict(invoice_number='FL-TEST-02', billing_state='paid', synced_at='2026-10-12')
    env.data['wedof_links'] = [dict(active=True, session_id='S1', trainee_id='T1',
                                     external_id='EXT42', cpf_snapshot=snapshot)]
    return snapshot


def test_track_existing_paid_wedof_invoice_without_creating_a_billing_line(env):
    snapshot = wedof_fixture(env)
    before = deepcopy(env.data)
    c = env.c
    def switch():
        return c.get(TRAINEE).json['cpf_wedof_invoice']['chorusLine']
    line = switch()
    assert not line['chorusId'] and not line['qontoInvoiceId']
    linked = post(c, 'link', lineId=line['id'], enabled=True).json['id']
    assert linked == switch()['chorusId']
    r, = rows(c)
    assert r['wedof'] and not r['canIssue'] and not r['qontoId']
    assert r['recipient'] == host.CPF_QONTO_CLIENT_NAME and r['siret'] == host.CPF_QONTO_CLIENT_TAX_ID
    assert r['number'] == snapshot['invoice_number'] and r['paid'] == r['total'] == 150000
    assert r['payment'] == 'paid' and not r['issued']
    assert post(c, 'qonto', **order(id=linked)).status_code == 409
    assert post(c, linked, section='tracking', revision=r['revision'], deposited='2026-09-11',
                notes='Test', paid='0').status_code == 200
    assert upload(c, id=linked).status_code == 200
    assert c.get(BASE+'/'+linked+'/pdf').data.startswith(b'%PDF')
    r, = rows(c)
    assert r['pdfAttached'] and r['notes'] == 'Test' and r['payment'] == 'paid'
    assert r['number'] == 'FL-TEST-02' and r['deposited'] == '2026-09-11'
    assert post(c, 'link', lineId=line['id'], enabled=False).status_code == 200
    assert not rows(c) and not switch()['chorusId']
    assert post(c, 'link', lineId=line['id'], enabled=True).json['id'] == linked
    assert rows(c)[0]['notes'] == 'Test'
    assert before == env.data
    env.bank.assert_not_called()


def test_wedof_reference_change_never_inherits_a_deposit(env):
    snapshot = wedof_fixture(env)
    c = env.c
    snapshot['billing_state'] = 'billed'
    def switch():
        return c.get(TRAINEE).json['cpf_wedof_invoice'].get('chorusLine')
    key = switch()['id']
    assert post(c, 'link', lineId=key, enabled=True).status_code == 200
    r, = rows(c)
    assert r['payment'] == 'control'
    snapshot['billing_state'] = 'paid'
    assert rows(c)[0]['payment'] == 'paid'
    snapshot['invoice_number'] = 'FL-TEST-03'
    assert switch()['id'] != key and not switch()['chorusId']
    assert post(c, 'link', lineId=key, enabled=True).status_code == 404
    assert rows(c)[0]['number'] == 'FL-TEST-02'
    del snapshot['invoice_number']
    assert not switch()


def test_recipient_prefills_only_matching_company_siret(env):
    details = dict(total=150000, issued='2026-09-10', recipient='Ville Test')
    env.fake['client'] = dict(kind='company', name='Ville Test', tax_identification_number='123456789')
    assert not chorus.provider_details(host, env.fake, details).get('siret')
    env.fake['client'].update(name='Ville B', tax_identification_number='123 456 789 00010')
    assert not chorus.provider_details(host, env.fake, details).get('siret')
    env.fake['client']['name'] = 'Ville Test'
    assert chorus.provider_details(host, env.fake, details)['siret'] == '12345678900010'
    details['siret'] = '12345678900020'
    assert chorus.provider_details(host, env.fake, details)['siret'] == '12345678900020'
