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


def invoice_pdf(text, xml=None, scan=False):
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((55, 55), text, fontsize=13)
        if scan:
            pix = page.get_pixmap(matrix=pymupdf.Matrix(2, 2))
            doc.delete_page(0)
            page = doc.new_page()
            page.insert_image(page.rect, pixmap=pix)
        if xml:
            doc.embfile_add('factur-x.xml', xml.encode())
        return doc.tobytes()


def pdf_action(c, content, path='extract', name='facture.pdf', **kw):
    return c.post(BASE+'/'+path, headers=HEADERS, data=dict(pdf=(BytesIO(content),name), **kw))


AUTO_TEXT = """Facture n° FL-2026-541
Date d'émission : 10 septembre 2026
Échéance : 10 octobre 2026
Émetteur
Ecole test
SIRET 111 111 111 11111
Destinataire
Mairie Test
Rue des Lilas
SIRET : 123 456 789 00010
test@example.org
Objet : Formation Test
Code service : EDU-10
N° d'engagement juridique : EJ-124
Total HT 1 250,00 EUR
Total TTC 1 500,00 EUR
Reste à payer 0,00 EUR"""


def test_pdf_selection_auto_fills_without_saving_or_issuing(env, monkeypatch):
    monkeypatch.setattr(host,'_qonto_is_configured',lambda:False)
    content = invoice_pdf(AUTO_TEXT)
    response = pdf_action(env.c,content)
    assert response.status_code == 200 and 'no-store' in response.headers['Cache-Control']
    preview = response.json
    assert preview['fields'] == dict(number='FL-2026-541', issued='2026-09-10', amount='1500.00',
        title='Formation Test', recipient='Mairie Test', siret='12345678900010', contact='test@example.org',
        service='EDU-10', commitment='EJ-124')
    assert not rows(env.c)
    assert pdf_action(env.c,content,'import',**preview['fields'], proof=preview['proof']).status_code==200
    r, = rows(env.c)
    assert r['total']==150000 and r['recipient']=='Mairie Test' and r['commitment']=='EJ-124'
    assert pdf_action(env.c,content,'import').status_code==409
    env.bank.assert_not_called()


def test_pdf_facturx_reads_buyer_not_seller_and_total_not_balance(env):
    xml = """<r:CrossIndustryInvoice xmlns:r="urn:invoice" xmlns:a="urn:invoice:data">
      <r:ExchangedDocument><a:ID>EX-22</a:ID>
      <a:IssueDateTime><a:DateTimeString format="102">20260901</a:DateTimeString></a:IssueDateTime>
      </r:ExchangedDocument><r:SupplyChainTradeTransaction>
      <a:ApplicableHeaderTradeAgreement><a:BuyerReference>RH</a:BuyerReference>
        <a:SellerTradeParty><a:Name>Vendeur</a:Name></a:SellerTradeParty>
        <a:BuyerTradeParty><a:Name>Ville Test</a:Name>
          <a:SpecifiedLegalOrganization><a:ID schemeID="0009">12345678900010</a:ID></a:SpecifiedLegalOrganization>
        </a:BuyerTradeParty><a:BuyerOrderReferencedDocument><a:IssuerAssignedID>BC143</a:IssuerAssignedID></a:BuyerOrderReferencedDocument>
      </a:ApplicableHeaderTradeAgreement>
      <a:ApplicableHeaderTradeSettlement><a:SpecifiedTradeSettlementHeaderMonetarySummation>
        <a:GrandTotalAmount>350.12</a:GrandTotalAmount><a:DuePayableAmount>0.00</a:DuePayableAmount>
      </a:SpecifiedTradeSettlementHeaderMonetarySummation></a:ApplicableHeaderTradeSettlement>
      </r:SupplyChainTradeTransaction></r:CrossIndustryInvoice>"""
    content = invoice_pdf('Facture de formation',xml)
    assert pdf_action(env.c,content,'import').status_code==200
    r, = rows(env.c)
    assert (r['number'],r['issued'],r['total'])==('EX-22','2026-09-01',35012)
    assert (r['recipient'],r['siret'],r['service'],r['commitment'])==('Ville Test','12345678900010','RH','BC143')
    assert not PdfReader(BytesIO(env.c.get(BASE+'/'+r['id']+'/pdf').data)).attachments


def test_unknown_fields_do_not_block_or_add_fictitious_revenue(env):
    c = env.c
    for text in ['Document test','Autre document test']:
        assert pdf_action(c,invoice_pdf(text),'import').status_code==200
    r, other = rows(c)
    assert not r['number'] and not r['issued'] and r['total'] is None and r['payment']=='control'
    assert post(c,r['id'],section='tracking',revision=r['revision'],number='',amount='',issued='',
                paid='0',notes='Note',deposited='2026-09-16').status_code==200
    assert post(c,r['id'],section='tracking',revision=2,number='B-1',amount='120.32',issued='2026-09-12',
                paid='120.32',deposited='2026-09-16').status_code==200
    assert next(item for item in rows(c) if item['id']==r['id'])['payment']=='paid'


def setup_lookup(env,monkeypatch):
    env.fake.update(number='FL-2026-541',status='paid',client={'kind':'company','name':'Mairie Test'},
                    items=[{'title':'Formation Test'}])
    lookup = Mock(return_value={'client_invoices':[env.fake]})
    monkeypatch.setattr(host,'_qonto_is_configured',lambda:True)
    monkeypatch.setattr(host,'list_qonto_invoices',lookup)
    return lookup


def test_pdf_exact_qonto_match_receives_paid_state_with_proof_and_no_issuance(env,monkeypatch):
    lookup = setup_lookup(env,monkeypatch)
    c = env.c
    content = invoice_pdf(AUTO_TEXT)
    preview = pdf_action(c,content).json
    assert preview['linked'] and preview['method']=='PDF + Qonto'
    assert pdf_action(c,pdf(),'import',proof=preview['proof'],**preview['fields']).status_code==409
    assert pdf_action(c,content,'import',proof=preview['proof'],**preview['fields']).status_code==200
    entry, = rows(c)
    assert entry['qontoId']=='q1' and entry['payment']=='paid' and entry['paid']==150000
    assert post(c,entry['id'],section='tracking',revision=1,paid='0',number='B',amount='10').status_code==200
    assert rows(c)[0]['payment']=='paid'
    lookup.assert_called_once()
    env.bank.assert_not_called()


def test_filename_suggests_only_matching_qonto_data_and_never_guesses_payment(env,monkeypatch):
    lookup = setup_lookup(env,monkeypatch)
    name = '2612-FL-2026-541-INTEGRALE-SECURITE-FORMATIONS-INT (2).pdf'
    result = pdf_action(env.c,pdf(),name=name).json
    assert result['fields']['number']=='FL-2026-541' and result['fields']['amount']=='1500.00'
    assert result['fields']['recipient']=='Mairie Test' and not result['linked']
    assert lookup.call_args.args[0]['filter[created_at_from]'].startswith('2026-11')
    mismatch = pdf_action(env.c,invoice_pdf(AUTO_TEXT.replace('1 500,00','2 500,00'))).json
    assert not mismatch['linked'] and mismatch['fields']['amount']=='2500.00'
    env.bank.assert_not_called()


def test_pdf_preview_authorization_and_invalid_content(env):
    assert pdf_action(env.c,b'%PDF-1.6 garbage').status_code==400
    assert pdf_action(env.c,b'bad file').status_code==400
    assert pdf_action(env.c,b'a' * (chorus.MAX_PDF+1)).status_code==413
    with env.c.session_transaction() as auth:
        auth['admin_role']='viewer'
    assert pdf_action(env.c,pdf()).status_code==403


def test_pdf_two_columns_and_supplier_tax_id_are_kept_separate(env,monkeypatch):
    monkeypatch.setattr(host,'_qonto_is_configured',lambda:False)
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((32,60),'Facture\nNuméro de facture FL-2026-541\nDate d’émission 10/09/2026\nÉchéance 10/10/2026')
        page.insert_text((32,185),'Émetteur\nÉCOLE TEST\n36 rue Test\nSIRET : 11111111111111')
        page.insert_text((310,185),'Client\nVille de Test\n2 rue Demo\nSIRET : 22222222222222')
        page.insert_text((32,325),'Description              Qté         Prix unitaire\nFormation SSIAP 1        1           1500,00 EUR')
        page.insert_text((310,455),'Total HT       1500,00 EUR\nTVA                0,00 EUR\nTotal TTC       1500,00 EUR')
        fields = pdf_action(env.c,doc.tobytes()).json['fields']
    assert fields['recipient']=='Ville de Test' and fields['siret']=='22222222222222'
    assert fields['title']=='Formation SSIAP 1'
    assert fields['issued']=='2026-09-10' and fields['amount']=='1500.00'


def test_ocr_path_only_for_image_only_pdfs(env,monkeypatch):
    monkeypatch.setattr(host,'_qonto_is_configured',lambda:False)
    read = Mock(return_value=AUTO_TEXT)
    monkeypatch.setattr(chorus.chorus_pdf,'ocr',read)
    response = pdf_action(env.c,invoice_pdf('Test'))
    assert response.status_code==200 and read.call_count==0
    response = pdf_action(env.c,invoice_pdf('Test',scan=True))
    assert response.json['fields']['amount']=='1500.00' and read.call_count==1


def test_manual_assignment_is_independent_for_similar_imported_invoices(env):
    c = env.c
    original = deepcopy(env.data)
    for n in ('541', '542'):
        assert upload(c, pdf('PDF '+n), number='FL-2026-'+n, amount='2302.28',
                      title='BTS MOS', recipient='Ville Test', commitment='EJ-92').status_code == 200
    a, b = rows(c)
    assert post(c, a['id'], section='trainee', revision=1,
                assignment={'trainee':'  Léa   Dupré  '}).status_code == 200
    after = {r['id']:r for r in rows(c)}
    assert after[a['id']]['assignment'] == {'trainee':'Léa Dupré'}
    assert after[b['id']] == b
    assert {**a, 'revision':2, 'assignment':{'trainee':'Léa Dupré'}} == after[a['id']]
    assert post(c, a['id'], section='trainee', revision=1, assignment=None).status_code == 409
    assert post(c, a['id'], section='tracking', revision=2, deposited='2026-09-11', paid='100',
                notes='Dépôt vérifié').status_code == 200
    assert post(c, a['id'], section='trainee', revision=3, assignment={'trainee':'Alex Test'}).status_code == 200
    first = next(r for r in rows(c) if r['id']==a['id'])
    assert first['assignment']['trainee'] == 'Alex Test'
    assert first['paid']==10000 and first['deposited']=='2026-09-11' and first['notes']=='Dépôt vérifié'
    assert post(c, a['id'], section='trainee', revision=4, assignment=None).status_code == 200
    assert all('assignment' not in row for row in rows(c))
    assert env.data == original
    env.bank.assert_not_called()


def test_trainee_search_and_assignment_validate_registration_and_visibility(env):
    c = env.c
    course = env.data['sessions'][0]
    course['trainees'][0].update(first_name='Anaïs',last_name='Lévy',email='private@example.test',
                                 public_token='secret-token')
    env.data['sessions'].extend([
        {**deepcopy(course),'id':'S2','training_type':'BTS MOS'},
        {**deepcopy(course),'id':'HIDDEN','partner_id':'OTHER'},
        {**deepcopy(course),'id':'LEAD','training_type':'CPF/EDOF'},
    ])
    assert upload(c).status_code==200
    r, = rows(c)
    assert post(c,'trainees',query='a').json['items']==[]
    result = post(c,'trainees',query='Levy anais')
    assert result.status_code==200 and 'no-store' in result.headers['Cache-Control']
    items = result.json['items']
    assert {i['sessionId'] for i in items}=={'S1','S2'}
    assert all(i['trainee']=='Anaïs Lévy' and i['period'] for i in items)
    assert 'secret-token' not in result.text and 'private@example.test' not in result.text
    for choice in ({'sessionId':'HIDDEN','traineeId':'T1'}, {'sessionId':'S1','traineeId':'OTHER'},
                   {'sessionId':'S1'}, {'trainee':'  '}, {'trainee':'x'*161}, 'invalid'):
        assert post(c,r['id'],section='trainee',revision=1,assignment=choice).status_code in (400,404)
    assert rows(c)==[r]
    assert post(c,r['id'],section='trainee',revision=1,
                assignment={'sessionId':'S2','traineeId':'T1','trainee':'Incorrect'}).status_code==200
    assert rows(c)[0]['assignment'] == next(i for i in items if i['sessionId']=='S2')
    assert post(c,r['id'],section='tracking',revision=2,paid='0',assignment={'trainee':'Autre stagiaire'}).status_code==200
    assert rows(c)[0]['assignment']=={'trainee':'Autre stagiaire'}
    with c.session_transaction() as auth:
        auth['admin_role']='viewer'
    assert post(c,'trainees',query='Anaïs').status_code==403
    assert post(c,r['id'],section='trainee',revision=3,assignment=None).status_code==403
    env.bank.assert_not_called()


def test_assignment_survives_qonto_refresh_and_preserves_original_registration(env):
    c, line = env.c, env.line
    line.update(qontoInvoiceId='q1',qontoInvoiceNumber='FV-1',invoiceStatus='finalized')
    host._save_billing_line(env.data,line)
    key = post(c,'link',lineId=line['id'],enabled=True,qontoId='q1').json['id']
    source, = rows(c)
    assert post(c,key,revision=source['revision'],section='trainee',
                assignment={'trainee':'Nom à afficher'}).status_code==200
    env.fake['status']='paid'
    assert post(c,key+'/sync').status_code==200
    item, = rows(c)
    assert item['payment']=='paid' and item['assignment']['trainee']=='Nom à afficher'
    for field in ('trainee','traineeId','sessionId','lineId','number','qontoId'):
        assert item[field] == source[field]
    assert post(c,key,revision=item['revision'],section='trainee',assignment=None).status_code==200
    assert rows(c)[0]['trainee']==source['trainee'] and 'assignment' not in rows(c)[0]
    env.bank.assert_not_called()


def _move_registration(env, monkeypatch):
    monkeypatch.setattr(host, "_force_backup_snapshot", lambda *a, **k: None)
    monkeypatch.setattr(host.uv_questionnaires, "transfer_state", lambda *a: None)
    env.data["sessions"].append(dict(id="S2", training_type="APS", date_start="2027-01-04",
                                     date_end="2027-02-05", trainees=[]))
    return env.c.post("/admin/sessions/S1/stagiaires/T1/transfer", data={"target_session_id": "S2"})


def test_future_transfer_relinks_only_the_preselected_line(env, monkeypatch):
    c = env.c
    key = post(c, "link", lineId=env.line["id"], enabled=True).json["id"]
    assert _move_registration(env, monkeypatch).status_code == 302
    new_line = next(l for l in host._billing_lines(env.data) if l["financingType"] == "AUTRE")
    record, = rows(c)
    assert record["id"] == key and record["sessionId"] == "S2"
    assert record["lineId"] == new_line["id"] and record["canIssue"]
    assert post(c, "link", lineId=new_line["id"], enabled=True).json["id"] == key
    assert len(rows(c)) == 1 and not env.bank.called


@pytest.mark.parametrize("reason", ["manual", "pending", "different_total", "disabled", "existing_target"])
def test_transfer_leaves_ambiguous_tracking_untouched(env, monkeypatch, reason):
    import json
    key = post(env.c, "link", lineId=env.line["id"], enabled=True).json["id"]
    with chorus.database(host) as db:
        row = chorus.current(db, key)
        details = json.loads(row["details"])
        if reason == "manual":
            details["assignment"] = dict(trainee="Autre personne")
        if reason == "pending":
            details["state"] = "pending"
        if reason == "different_total":
            details["total"] += 1
        if reason == "existing_target":
            other = dict(env.line, sessionId="S2", id=host._billing_line_id("S2", "T1", "AUTRE", "legacy"))
            chorus.register_line(host, db, other, True)
        chorus.save(db, row, details, enabled=int(reason != "disabled"))
        snapshot = dict(chorus.current(db, key, enabled=False))
    assert _move_registration(env, monkeypatch).status_code == 302
    with chorus.database(host) as db:
        assert dict(chorus.current(db, key, enabled=False)) == snapshot
    assert not env.bank.called


def test_transfer_write_failure_keeps_original_chorus_identity(env, monkeypatch):
    key = post(env.c, "link", lineId=env.line["id"], enabled=True).json["id"]
    monkeypatch.setattr(host, "save_data", Mock(side_effect=RuntimeError("test storage failure")))
    try:
        response = _move_registration(env, monkeypatch)
        assert response.status_code == 500
    except RuntimeError as error:
        assert "test storage failure" in str(error)
    with chorus.database(host) as db:
        assert chorus.current(db, key)["line_id"] == env.line["id"]


def history(c, key):
    response = c.get(f'{BASE}/{key}/history')
    assert response.status_code == 200 and 'no-store' in response.headers['Cache-Control']
    return response.json['items']


def test_repeated_rejections_redeposits_and_comments_are_per_invoice(env):
    c = env.c
    with c.session_transaction() as auth:
        auth['admin_username'] = 'Alice'
    key = upload(c, notes='Import initial').json['id']
    other = upload(c, pdf('Autre document'), number='F-200').json['id']
    assert history(c, other) == []
    assert history(c, key)[0]['author'] == 'Alice'
    stages = [
        ('deposited', '2026-09-10', 'A', 'Dépôt'),
        ('rejected', '2026-09-11', 'A', 'Service manquant'),
        ('redeposited', '2026-09-12', 'B', 'Service RH'),
        ('rejected', '2026-09-12', 'B', 'Engagement erroné'),
        ('redeposited', '2026-09-13', 'C', ''),
    ]
    for revision, (stage, when, ref, comment) in enumerate(stages, 1):
        assert post(c, key, revision=revision, section='tracking', chorusStatus=stage,
                    statusDate=when, reference=ref, comment=comment, paid='20.50',
                    paidOn='2026-09-10').status_code == 200
        row = next(r for r in rows(c) if r['id'] == key)
        assert (row['chorusStatus'], row['statusDate']) == (stage, when)
        assert row['deposited'] == (stages[revision-2][1] if stage == 'rejected' else when)
    with c.session_transaction() as auth:
        auth['admin_username'] = 'Bob'
    for revision in (6, 7):
        assert post(c, key, section='comment', revision=revision, comment=' Relance\n<test> ',
                    author='Imposteur', paid='0', chorusStatus='rejected', reference='X').status_code == 200
    events = history(c, key)
    assert len(events) == 8
    assert [(e['status'], e['date'], e['reference'], e['comment']) for e in events[2:-1][::-1]] == stages
    assert all(e['comment'] == 'Relance\n<test>' and e['author'] == 'Bob' and e['at'] for e in events[:2])
    assert events[-2]['payment'] == 'partially_paid' and events[-2]['paid'] == 2050
    assert events[-1]['comment'] == 'Import initial'
    row = next(r for r in rows(c) if r['id'] == key)
    assert (row['chorusStatus'], row['deposited'], row['reference']) == ('redeposited', '2026-09-13', 'C')
    assert (row['payment'], row['paid'], row['paidOn']) == ('partially_paid', 2050, '2026-09-10')
    assert history(c, other) == []
    env.bank.assert_not_called()


def test_existing_chorus_record_and_legacy_note_survive_first_change(env):
    c = env.c
    key = upload(c).json['id']
    with chorus.database(host) as db:
        db.execute("""UPDATE tracking SET details=json_set(details,'$.deposited','2026-09-10',
                      '$.reference','A','$.notes','Ancienne note') WHERE id=?""", (key,))
    row, = rows(c)
    assert row['chorusStatus'] == 'deposited' and row['statusDate'] == '2026-09-10'
    legacy, = history(c, key)
    assert legacy == dict(legacy=True, status='deposited', date='2026-09-10', reference='A', comment='Ancienne note')
    assert post(c, key, section='tracking', revision=1, chorusStatus='rejected',
                statusDate='2026-09-20').status_code == 200
    assert post(c, key, section='tracking', revision=2, deposited='2026-09-10').status_code == 409
    assert post(c, key, section='comment', revision=2, comment='En attente').status_code == 200
    assert post(c, key, section='tracking', revision=3, chorusStatus='to_deposit', statusDate='').status_code == 200
    events = history(c, key)
    assert len(events) == 4 and events[-1] == legacy
    assert events[2]['status'] == 'rejected' and events[2]['reference'] == 'A'
    assert not rows(c)[0]['deposited']


def test_invalid_or_stale_edits_never_append_or_overwrite_chorus_history(env):
    c = env.c
    key = upload(c).json['id']
    assert post(c, key, revision=1, section='tracking', chorusStatus='deposited',
                statusDate='2026-10-12', comment='Enregistré').status_code == 200
    original = history(c, key)
    for status, when in [('paid','2026-10-13'), ('rejected',''), ('rejected','2026-10-11'),
                         ('redeposited','2099-01-01'), ('to_deposit','2026-11-02'),
                         ('deposited','2026-08-29'), ('redeposited','2026-02-31')]:
        assert post(c, key, revision=2, section='tracking', chorusStatus=status, statusDate=when,
                    comment='Invalide').status_code == 400
    for comment in ('  ', 'a'*3001, ['invalide']):
        assert post(c, key, revision=2, section='comment', comment=comment).status_code == 400
    assert post(c, key, revision=1, section='comment', comment='Périmé').status_code == 409
    assert history(c, key) == original and rows(c)[0]['revision'] == 2
    assert post(c, key, revision=2, section='tracking', chorusStatus='deposited',
                statusDate='2026-10-12', comment='', paid='0').status_code == 200
    assert history(c, key) == original and rows(c)[0]['notes'] == 'Enregistré'


def test_history_access_and_payment_sync_are_independent(env):
    c, line = env.c, env.line
    line.update(qontoInvoiceId='q1', qontoInvoiceNumber='FV-1', invoiceStatus='sent')
    host._save_billing_line(env.data, line)
    def toggle(enabled):
        return post(c, 'link', lineId=line['id'], qontoId='q1', enabled=enabled).json['id']
    key = toggle(True)
    assert post(c, key, revision=1, section='tracking', chorusStatus='rejected',
                statusDate='2026-10-12', comment='À corriger').status_code == 200
    events = history(c, key)
    env.fake['status'] = 'paid'
    assert post(c, key + '/sync').status_code == 200
    row, = rows(c)
    assert row['payment'] == 'paid' and row['chorusStatus'] == 'rejected' and not row['deposited']
    toggle(False)
    url = f'{BASE}/{key}/history'
    assert c.get(url).status_code == 404
    assert toggle(True) == key and history(c, key) == events
    with c.session_transaction() as auth:
        auth['admin_role'] = 'viewer'
    assert history(c, key) == events
    assert post(c, key, section='comment', revision=rows(c)[0]['revision'], comment='Interdit').status_code == 403
    with c.session_transaction() as auth:
        auth.update(admin_role='admin', assist_partner_id='outside')
    assert c.get(url).status_code == 403
    with c.session_transaction() as auth:
        auth.clear()
    assert c.get(url).status_code == 401
    env.bank.assert_not_called()


def test_redeposit_date_correction_respects_rejection_and_history_save_is_atomic(env, monkeypatch):
    c = env.c
    key = upload(c).json['id']
    assert post(c, key, revision=1, section='tracking', chorusStatus='rejected',
                statusDate='2026-10-12').status_code == 200
    assert post(c, key, revision=2, section='tracking', chorusStatus='redeposited',
                statusDate='2026-10-14').status_code == 200
    assert post(c, key, revision=3, section='tracking', chorusStatus='redeposited',
                statusDate='2026-10-11').status_code == 400
    assert post(c, key, revision=3, section='tracking', chorusStatus='redeposited',
                statusDate='2026-10-13').status_code == 200
    before, events = rows(c), history(c, key)
    monkeypatch.setattr(chorus, 'record_event', Mock(side_effect=chorus.sqlite3.OperationalError('test')))
    assert post(c, key, revision=4, section='tracking', chorusStatus='rejected',
                statusDate='2026-10-15', comment='Échec de stockage').status_code == 503
    assert rows(c) == before and history(c, key) == events


def recipients(c):
    response = c.get(BASE)
    assert response.status_code == 200 and 'no-store' in response.headers['Cache-Control']
    return response.json['recipients']


def test_directory_imports_previous_invoices_once_without_modifying_them(env):
    c = env.c
    original = [
        dict(recipient='Ville Test', document=True, commitment='Commande A', notes='Confidentiel'),
        dict(recipient='Ville Test', document=True, commitment='Commande B', siret='123 456 789 00010'),
        dict(recipient='VILLE test', document=True, commitment='Commande C', siret='12345678900010'),
        dict(recipient='Organisme', document=True, siret='123456789'),
        dict(recipient='En attente', state='pending'),
        dict(recipient='Retiré'),
    ]
    with chorus.database(host) as db:
        for i, d in enumerate(original):
            db.execute('INSERT INTO tracking(id,details,created,enabled) VALUES(?,?,?,?)',
                       (str(i), chorus.json.dumps(d), str(len(original)-i), int(i!=5)))
    profiles = recipients(c)
    assert len(profiles) == 2 and profiles == recipients(c)
    assert {p['siret'] for p in profiles} == {'', '12345678900010'}
    assert all(set(p) == {'recipient','siret','service','contact','street','postcode','city','id','revision'} for p in profiles)
    assert all(r['revision'] == 1 for r in rows(c))
    match = next(p for p in profiles if p['siret'])
    assert post(c, 'recipients', **{**match, 'recipient':'Nouvelle mairie', 'siret':'12345678900020',
                                     'street':'1 rue Test','postcode':'75002','city':'Paris'}).status_code == 200
    updated = recipients(c)
    assert len(updated) == 2 and all(r['siret'] != '12345678900010' for r in updated)
    assert next(p for p in updated if p['id']==match['id'])['city'] == 'Paris'
    with chorus.database(host) as db:
        assert [chorus.json.loads(r[0]) for r in db.execute('SELECT details FROM tracking ORDER BY id')] == original
        db.execute('UPDATE tracking SET enabled=0')
    assert not rows(c) and recipients(c) == updated
    env.bank.assert_not_called()


def test_directory_keeps_establishments_and_services_separate(env):
    c = env.c
    for i, (siret, service) in enumerate([('12345678900010','RH'), ('12345678900010','rh'),
                                         ('12345678900010','RH-2'), ('12345678900020','RH')]):
        assert upload(c, pdf(str(i)), number=f'T-{i}', siret=siret, service=service, contact=f'Contact {i}',
                      commitment='Commande privée', notes='Commentaire privé').status_code == 200
    profiles = recipients(c)
    assert len(profiles) == 3
    assert {(p['siret'],p['service'],p['contact']) for p in profiles} == {
        ('12345678900010','RH','Contact 0'), ('12345678900010','RH-2','Contact 2'),
        ('12345678900020','RH','Contact 3')}
    assert 'privé' not in str(profiles)
    saved = post(c, 'recipients', recipient='Test', siret='123 456 789 00010', service='Rh')
    assert saved.status_code == 409
    env.bank.assert_not_called()


def test_directory_does_not_replace_a_manual_contact_on_name_only(env):
    c = env.c
    assert post(c, 'recipients', recipient='Association test', contact='Bureau A', city='Paris').status_code == 200
    original, = recipients(c)
    assert upload(c, pdf('Association'), number='T-1', recipient='Association test',
                  siret='12345678900010', contact='Bureau B').status_code == 200
    profiles = recipients(c)
    assert len(profiles) == 2 and original in profiles
    other = next(p for p in profiles if p['siret'])
    assert other['contact'] == 'Bureau B' and not other['city']


def test_directory_uses_manual_routing_without_copying_another_billing_address(env):
    c = env.c
    key = post(c, 'qonto', **order()).json['id']
    client, = recipients(c)
    assert (client['street'], client['city'], client['postcode']) == ('1 rue Test', 'Paris', '75002')
    invoice, = rows(c)
    assert post(c, key, revision=invoice['revision'], section='recipient', recipient='Autre établissement',
                siret='12345678900020', contact='Bureau B', service='B', commitment='EJ-02').status_code == 200
    alternate = next(p for p in recipients(c) if p['siret'] == '12345678900020')
    assert alternate['contact']=='Bureau B' and not any(alternate[k] for k in chorus.ADDRESS_FIELDS)
    assert rows(c)[0]['commitment'] == 'EJ-02' and 'commitment' not in alternate
    assert env.bank.call_count == 1


def test_directory_validation_conflicts_and_permissions(env):
    c = env.c
    for update in (dict(recipient=' '), dict(siret='123'), dict(contact='A'*251), dict(city='Z'*101)):
        assert post(c, 'recipients', **{'recipient':'Ville Test', **update}).status_code == 400
    assert c.post(BASE+'/recipients', json={'recipient':'Ville'}).status_code == 403
    result = post(c, 'recipients', recipient='École', siret='123 456 789 00010', service='DIR',
                  commitment='Ne pas reprendre', notes='Privé', traineeId='T1', street='1 rue Test')
    assert result.status_code == 200
    item, = recipients(c)
    assert item['id'] == result.json['recipientId'] and item['siret']=='12345678900010'
    assert not {'traineeId', 'commitment', 'notes'} & item.keys()
    assert post(c, 'recipients', **{**item, 'city':'Test'}).status_code == 200
    assert post(c, 'recipients', **item).status_code == 409
    assert recipients(c)[0]['city']=='Test' and rows(c) == []
    with c.session_transaction() as auth:
        auth['admin_role']='viewer'
    assert len(recipients(c)) == 1 and post(c,'recipients',recipient='Autre').status_code == 403
    with c.session_transaction() as auth:
        auth.update(admin_role='admin', assist_partner_id='outside')
    assert c.get(BASE).status_code == 403 and post(c,'recipients',recipient='Autre').status_code == 403
    with c.session_transaction() as auth:
        auth.clear()
    assert post(c,'recipients',recipient='Autre').status_code == 401
    env.bank.assert_not_called()
