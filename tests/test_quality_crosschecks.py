"""Synthetic reconciliation cases only. All amounts and references are fictional."""
from copy import deepcopy
from datetime import datetime, timedelta
from threading import Event
from unittest.mock import Mock

import pytest

import app
import quality_controls as q
import quality_dashboard as dashboard
import quality_sepa as sepa
import quality_sources as sources

NOW = datetime(2026, 12, 13, 9, 0, tzinfo=sources.PARIS)
NEXT = '2027-01-05'


def data(**changes):
    p = dict(id='T', first_name='Test', training_price=1200, personal_amount=1200)
    p.update(changes)
    return dict(sessions=[dict(id='S', training_type='A3P', date_start='2026-09-10',
                               date_end='2026-10-12', trainees=[p])])


def scan(d, bank=None, orders=None, chorus=(), stamp=None):
    original = deepcopy((d, bank, orders))
    report = q.analyze(app, d, NOW, (bank or {}, 'lu'), (chorus, 'lu'), 4,
                       sepa=(orders, 'lu' if orders else 'indisponible'), bank_at=stamp)
    assert (d, bank, orders) == original
    assert all(r['priority'] in (1, 2, 3) for r in report['rows'])
    assert all(r['priority'] == 4 for r in report['explained'])
    return report


def subscription(sid, amount=40000, status='scheduled', **kwargs):
    calendar = dict(schedule_type='one_off', initial_collection_date=NEXT, **kwargs)
    return dict(id=sid, match=('', ''), status=status, date=NEXT, amount_cents=amount, _calendar=calendar)


def collection(cid, sid, status, amount=40000):
    return dict(id=cid, subscription_id=sid, status=status, date='2026-12-01',
                amount_cents=amount, remaining_cents=amount)


def registration(status='returned', extra=None):
    d = data()
    line = app._billing_lines(d)[0]
    rows = [dict(index=1, amount=400, status="completed", qonto_direct_debit_collection_id='A'),
            dict(index=2, amount=400, status=status, qonto_direct_debit_collection_id='B', rejection_treated=True),
            dict(index=2, amount=400, status="scheduled", date=NEXT, is_rejection_retry=True,
                 qonto_direct_debit_subscription_id='new'),
            dict(index=3, amount=400, status="scheduled", date=NEXT, qonto_direct_debit_subscription_id='last')]
    line.update(qontoInvoiceId="I", qontoInvoiceNumber="F-TEST", invoiceStatus="finalized",
                qonto_total_amount_cents=120000, qonto_amount_paid_cents=80000,
                qonto_remaining_amount_cents=40000, directDebitInstallments=rows,
                paymentMode="sepa_direct_debit", qonto_direct_debit_mandate_id="M",
                qontoLastSyncedAt="2026-12-01T10:00:00Z")
    line.update(extra or {})
    app._save_billing_line(d, line)
    return d, {'I': dict(total=120000, paid=80000, state='partially_paid')}, (
        {'new': subscription('new'), 'last': subscription('last')},
        {'A': collection('A', 'old1', 'completed'), 'B': collection('B', 'old2', status)})


def finance(report):
    return [r for r in report['rows'] if r['domain'] in [q.FIN, q.BANK]]


@pytest.mark.parametrize('status', ['returned', 'refunded', 'failed', 'rejected', 'declined'])
def test_exact_rejected_receipt_and_replacement(status):
    d, bank, orders = registration(status)
    r = scan(d, bank, orders)
    assert not finance(r)
    rec, = r['explained']
    assert rec['title'] == 'Échéancier cohérent après rejet'
    assert '400,00 €' in rec['action'] and 'Ordres Qonto 800,00 €' in rec['action']
    assert r['stats']['sepa_checked'] == 1
    assert 'F-TEST' not in str(dashboard.counters(r))
    # Same invoice without active bank confirmation is not cleared or called excess.
    uncertain = scan(d, bank)
    rec, = finance(uncertain)
    assert 'Rejet' in rec['title'] and rec['priority']==2 and rec['amount'] is None
    assert not uncertain['explained']


def test_bank_already_net_does_not_get_second_deduction():
    d, bank, orders = registration()
    bank['I']['paid'] = 40000
    r = scan(d, bank, orders)
    assert not finance(r) and not r['explained']


def test_confirmed_extra_order_never_masked_by_same_amount():
    d, bank, orders = registration()
    orders[1]['B']['status'] = 'completed'
    alerts = finance(scan(d, bank, orders))
    assert any(r['amount']==40000 and r['priority']==1 for r in alerts)
    # A previously rejected debit followed by an extra distinct active order.
    bank['I']['paid'] = 40000
    orders[1]['B']['status'] = 'returned'
    orders[0]['more'] = dict(subscription('more'),match=('M','f-test'))
    assert any(r['amount']==40000 and r['priority']==1 for r in finance(scan(d, bank, orders)))


def test_partial_rejection_or_pending_transfer_cannot_clear():
    d, bank, orders = registration()
    orders[1]['B']['amount_cents'] = 20000
    assert not scan(d, bank, orders)['explained']
    d, bank, orders = registration(extra={'qontoBankTransferSyncWarning':'private'})
    r = scan(d, bank, orders)
    assert not r['explained'] and 'private' not in str(r)


@pytest.mark.parametrize('case', ['missing','pending','stale','duplicate','no_date','returned_unlinked'])
def test_ambiguous_orders_never_clear(case):
    d, bank, orders = registration()
    date = NOW
    if case=='missing':
        orders[0].pop('new')
    elif case=='pending':
        orders[0]['new']['status']='pending_mandate_signature'
    elif case=='stale':
        date = NOW-timedelta(days=20)
    elif case=='no_date':
        orders[0]['last']['_calendar']['initial_collection_date']=''
    elif case=='returned_unlinked':
        del orders[1]['B']
    else:
        d['billing_lines'][0]['directDebitInstallments'].append(
            dict(index=2, amount=400, status="scheduled", date=NEXT, qonto_direct_debit_subscription_id="parallel"))
        orders[0]['parallel']=subscription('parallel')
    r = scan(d, bank, orders, stamp=date)
    assert not r['explained'] and finance(r)
    assert not any(a['title']=='Ordres Qonto supérieurs au solde' for a in finance(r))


def test_shared_id_never_reconciles_either_student():
    rows = [dict(id=str(n), qonto_direct_debit_subscription_id='same') for n in (1,2)]
    result = sepa.compare(app, {('s','t'):rows}, ({'same':subscription('same')},{}), NOW.date())
    assert len(result)==2 and all(r.get('uncertain') for r in result.values())


def test_pending_on_one_off_is_not_second_order():
    row = dict(id='r',qonto_direct_debit_subscription_id='s')
    bank = ({'s': subscription('s')},{'k':collection('k','s','processing')})
    result = sepa.compare(app, {('s','t'):[row]}, bank, NOW.date())
    assert result[id(row)]['planned'] == 40000


def test_local_past_due_not_future():
    row = dict(directDebitInstallments=[dict(date='2026-10-01',amount=10,status='scheduled'),
        dict(date=NEXT,amount=9,status='cancelled'),dict(date=NEXT,amount=21,status='processing'),
        dict(date=NEXT,amount=98,status='scheduled',tracking_removed_at=NEXT)])
    assert q._local_schedule(app,row,NOW.date()) == (2100,1000,False)


def test_net_balance_without_order_is_not_overdue_order():
    d, bank, orders = registration()
    orders[0]['new']['status']='cancelled'
    orders[0]['last']['status']='cancelled'
    r = scan(d, bank, orders)
    assert not r['explained']
    assert any('Ordres Qonto 0,00' in a['action'] for a in finance(r))


def test_stale_invoice_and_shared_id_cannot_claim_excess():
    d, bank, orders = registration()
    r = scan(d, bank, orders, stamp=NOW-timedelta(days=23))
    assert any('plus récente' in a['title'] for a in finance(r))
    assert not any(a['priority']==1 for a in finance(r))


def test_fully_settled_active_orders_and_cancelled_orders():
    d, bank, orders = registration()
    bank['I'].update(state='paid',paid=120000)
    orders[1]['A']['amount_cents'] = 120000
    orders[1]['B']['status'] = 'cancelled'
    alerts = finance(scan(d, bank, orders))
    assert any(r['amount']==80000 and r['priority']==1 for r in alerts)
    orders[0]['last']['status']='cancelled'
    orders[0]['new']['status']='cancelled'
    assert not any(r['priority']==1 for r in finance(scan(d,bank,orders)))


def test_signed_document_and_delivered_invitation():
    r = scan(data(convention_signature={'last_error':'old','signed_pdf_path':'example.pdf','status':'completed',
                   'signature_email_last_error':'old','signed_pdf_recovery_error':'old'},
                   convocation_auto_scheduled_at='2026-09-01',convocation_aps_sent_at='2026-09-02'))
    assert not any(a['domain']==q.AUTO for a in r['rows'])
    r = scan(data(convention_signature={'status':'completed','signed_pdf_recovery_error':'private'}))
    assert any('Récupération du PDF' in a['title'] for a in r['rows']) and 'private' not in str(r)


def test_missing_document_vs_waiting_and_no_duplicate_cnaps():
    p = data()['sessions'][0]['trainees'][0]
    docs = [dict(v,status='CONFORME') for v in app.required_docs_for_training('A3P',p) if v.get('key')!='cnaps_doc']
    d = data(documents=docs,professional_experience_sheet=dict(status="VALIDATED"))
    r = scan(d)
    assert sum(a['domain']==q.CNAPS for a in r['rows'])==1
    assert not any(a['domain']==q.DOC for a in r['rows'])
    target = next(x for x in docs if not x.get('optional') and x.get('key')!='permis')
    target.update(status='A CONTRÔLER',file='PRIVATE')
    r=scan(d)
    assert any(a['title']=='Validation des pièces à vérifier' for a in r['rows'])
    assert 'PRIVATE' not in str(r)


def test_other_activity_does_not_cover_training():
    d=data(cnaps='ACCEPTE',documents=[dict(key='cnaps_doc',status='CONFORME')])
    emit=[]
    lookup=lambda *args:dict(result=dict(active_titles=[dict(code='AP SH',valid_until='2030-01-01')]))
    p=d['sessions'][0]['trainees'][0]
    with pytest.MonkeyPatch.context() as m:
        m.setattr(app,'_cnaps_trainee_nub',lambda p:'test')
        q._check_documents(app,lookup,p,'A3P',NOW.date(),NOW.date(),NOW.date(),lambda *args:emit.append(args))
    assert any('validité à documenter' in a[1] for a in emit)


def test_zero_local_adjustment_is_not_a_crm_sale():
    r = scan(data(sales_tracking_amount="0,00", crm_source=''))
    assert not any(a['domain']==q.CRM for a in r['rows'])


def test_wedof_newest_per_folder_and_simulation():
    d=data()
    d.update(wedof_automation_runs=[dict(status="success",finished_at="2026-12-13"),dict(status="success",finished_at="2025-01-01")],
             wedof_automation_status=[dict(external_id="a",last_checked_at="2026-09-01",entry_training=dict(status="anomaly")),
                                      dict(external_id="a",last_checked_at="2026-09-02",entry_training=dict(status="success")),
                                      dict(external_id="b",entry_training=dict(status="dry_run_due_late")),
                                      dict(external_id="c",partner_id='other',entry_training=dict(status="anomaly"))])
    r=scan(d)
    assert r['stats']['wedof']==1
    assert [a['title'] for a in r['rows'] if a['domain']==q.AUTO]==['Échéances WEDOF en simulation']


def test_chorus_reference_manual_link_and_date():
    row=dict(number='D',document=True,assignment=dict(sessionId='S',traineeId='T'),deposited='2026-10-15',reference='ok')
    r=scan(data(),chorus=[('',None,row)])
    assert not any(a['domain']==q.CHORUS or a['kind']=='calendar' for a in r['rows'])
    r=scan(data(),chorus=[('',None,dict(row,deposited='2026-09-03',issued='2026-09-05'))])
    assert any('Date de dépôt' in a['title'] for a in r['rows'])


def test_strict_read_only_requests_and_expiry(monkeypatch):
    for name in ('_qonto_request','_qonto_oauth_bearer_token','load_data','save_data'):
        monkeypatch.setattr(app,name,Mock(side_effect=AssertionError(name)))
    monkeypatch.setattr(app,'_qonto_base_url',lambda:app.QONTO_API_BASE_URL_DEFAULT)
    monkeypatch.setattr(app,'_qonto_oauth_connected',lambda data:True)
    now = int(sepa.time.time())
    d=dict(qonto_oauth=dict(scope='sepa_direct_debit.read', expires_at=now-10,access_token='synthetic'))
    get=Mock(side_effect=[Mock(status_code=200,json=lambda:dict(subscriptions=[
        dict(id='s',status='scheduled',amount={'value':'42.30','currency':'EUR'},customer='private')])),
        Mock(status_code=200,json=lambda:dict(collections=[])),Mock(status_code=403)])
    monkeypatch.setattr(sepa.requests,'get',get)
    assert sepa.snapshot(app,d,Event())[0] is None
    get.assert_not_called()
    d['qonto_oauth']['expires_at']=now+3600
    snap,status=sepa.snapshot(app,d,Event())
    assert status=='lu' and snap[0]['s']['amount_cents']==4230 and 'private' not in str(snap)
    assert all(c.kwargs['allow_redirects'] is False for c in get.call_args_list)
    assert sepa.snapshot(app,d,Event())==(None,'lecture incomplète')
    d['qonto_oauth']['scope']='other'
    assert sepa.snapshot(app,d,Event())[0] is None and get.call_count==3


def test_conflicting_invoice_numbers_are_not_cash_or_receipt_proof():
    remote=sources._invoice(app,dict(number='F',status='paid',total_amount_cents=50000,amount_paid_cents=90000))
    assert remote['conflict'] and remote['paid'] is None
    remote=sources._invoice(app,dict(number='F',status='partially_paid',total_amount_cents=50000,
                                     amount_paid_cents=20000,remaining_amount_cents=40000))
    assert remote['conflict'] and remote['paid'] is None
    remote=sources._invoice(app,dict(number='F',status='partially_paid',total_amount_cents=50000,
                                     remaining_amount={'value':'300.01','currency':'EUR'}))
    assert not remote['conflict'] and remote['paid']==19999


def test_repeated_old_reference_does_not_authorize_another_invoice():
    d,bank,orders=registration()
    d['sessions'][0]['trainees'].append(dict(id='X',first_name='Test2',training_price=1200,
        qonto_invoice=dict(qonto_invoice_id='I',qonto_invoice_status='finalized',amount=1200)))
    r=scan(d,bank,orders)
    assert any('partagée' in a['title'] or 'plusieurs lignes' in a['title'] for a in r['rows'])
    assert not r['explained']


def test_active_manual_deposit_with_known_number_not_linked_to_another_invoice():
    d,bank,orders=registration()
    tracking=[('', 'unknown', dict(assignment=dict(sessionId='S',traineeId='T'),number='F-TEST', deposited='2026-10-30'))]
    r=scan(d,bank,orders,tracking)
    assert not r['explained']
    assert {'Pièce à rapprocher','Dépôt sans référence'} <= {a['title'] for a in r['rows']}


def test_quarterly_recurrence_includes_pending_exactly_once():
    row = dict(id='r',qonto_direct_debit_subscription_id='s')
    sub=subscription('s')
    sub['_calendar']=dict(schedule_type='quarterly',initial_collection_date='2026-12-15',
                         schedule_next_collection_date='2027-03-15',schedule_total_collection_count=3)
    p=collection('k','s','processing')
    p['date']='2026-12-15'
    obs=sepa.compare(app,{('s','t'):[row]},({'s':sub},{'k':p}),NOW.date())
    assert obs[id(row)]['planned']==120000


def test_cancelled_and_archived_docs_do_not_create_false_live_dues():
    d=data(registration_cancelled=True)
    assert not any(a['domain'] in [q.CNAPS,q.DOC,q.FIN,q.BILL] for a in scan(d)['rows'])
    d=data(credit=False)
    d['sessions'][0].update(date_start='2026-01-01',date_end='2026-02-01',archived=True)
    r=scan(d)
    assert not any(a['kind'] in ('calendar','activity') for a in r['rows'])
    assert all(a['priority']==3 for a in r['rows'])


def test_same_rejection_after_successful_transfer_is_not_a_free_retry(monkeypatch):
    d, bank,orders=registration()
    monkeypatch.setattr(app,'bank_transfer_paid_cents',lambda *args,**kw:40000)
    r=scan(d,bank,orders)
    assert not r['explained']
    assert any(a['priority']==1 and a['amount']==40000 for a in finance(r))


def test_same_invoice_and_local_amount_but_other_collections():
    d, bank, orders = registration()
    # Local invoice amounts are recalculated from one settled collection.
    bank['I']['paid'] = 40000
    orders[1]['A']['amount_cents'] = 92000
    orders[1]['B']['status'] = 'cancelled'
    alerts = finance(scan(d, bank, orders))
    assert not any(a["title"] == "Écart entre Qonto et la fiche" for a in alerts)
    detail = next(a["action"] for a in alerts if a["title"] == "Règlements différents du cumul de facture")
    assert detail.count("400,00 €") == 2 and "920,00 €" in detail


def test_inconsistent_invoice_keeps_figures_for_display_only():
    d, bank, orders = registration()
    bank["I"] = sources._invoice(app, dict(number='F-TEST', status='paid', total_amount_cents=120000,
                                          amount_paid_cents=140000, remaining_amount_cents=0))
    assert bank["I"]["paid"] is None
    r = scan(d, bank, orders)
    issue = next(a for a in finance(r) if a["title"] == "Montants ou statut Qonto à rapprocher")
    assert issue["priority"] == 1 and issue["amount"] is None and not r['explained']
    assert all(v in issue["action"] for v in ("1200,00 €", "1400,00 €", "400,00 €", "solde indiqué 0,00 €"))
    assert "1400,00" not in str(dashboard.counters(r))


def test_same_warning_and_reversal_once_but_keep_duplicate():
    d, bank, orders = registration(extra={'qontoDirectDebitSyncWarning':'PRIVATE'})
    r=scan(d,bank,orders)
    row, = finance(r)
    assert 'synchronisation' in row['action'] and 'PRIVATE' not in row['action']
    assert row['title']=='Rejet et solde à rapprocher' and not r['explained']
    d['billing_lines'][0]['directDebitInstallments'].append(
        dict(index=3, amount=400, status="scheduled", date=NEXT, qonto_direct_debit_subscription_id="other"))
    orders[0]['other'] = subscription('other')
    assert any(a['title']=='Prélèvements à rapprocher' and a['priority']==1 for a in finance(scan(d,bank,orders)))


def test_late_and_unverified_only_one_notice_for_past_dates():
    rows=[]
    line=dict(amount=120,invoiceStatus='paid',qonto_amount_paid_cents=12000,
              directDebitInstallments=[dict(date="2026-10-31",amount=120,status="scheduled")])
    q._check_line(app,line,None,lambda *a:rows.append(a),NOW.date(),verified={'uncertain':True})
    assert len(rows)==1 and rows[0][1]=='Échéance passée sans résultat'
    assert 'Ordres non confirmés' in rows[0][2]


def test_detached_draft_has_searchable_details_and_no_payment_claim():
    d=data()
    d['billing_lines']=[dict(id='orphan', qontoDraftId='00000000-0000-0000-0000-00000000abcd',
                             invoiceStatus='draft',amount='352.51',createdAt='2026-10-12',
                             traineeFirstName='PRIVATE')]
    review, = app.billing_review.collect(d,[],app.INTEGRALE_PARTNER_ID,app.money_value_to_cents)
    assert 'details' not in review
    r=scan(d)
    row, = [a for a in r['rows'] if a['title']=='Brouillon hors liste']
    assert row['amount'] is None and row['priority']==2 and 'PRIVATE' not in str(r)
    assert all(s in row['action'] for s in ('352,51 €','0000abcd','12/10/2026'))
    assert d['billing_lines'][0]['qontoDraftId'] not in str(r)


def test_detached_remote_active_cannot_be_cleared_as_old_draft():
    d=data()
    d['billing_lines']=[dict(id='extra',qontoDraftId='D',invoiceStatus='draft',amount=300)]
    r=scan(d,{'D':dict(number='INV-TEST',state='finalized',paid=0,total=30000)})
    row, = [a for a in r['rows'] if 'hors de la liste de facturation' in a['title']]
    assert row['priority']==1 and 'INV-TEST' in row['action'] and '300,00 €' in row['action']
    assert row['amount'] is None and not row.get('tid')


def test_detached_cancelled_with_payment_stays_high():
    d=data()
    d['billing_lines']=[dict(id='extra',qontoInvoiceId='D',invoiceStatus='canceled',qontoAmountPaidCents=52500)]
    r=scan(d)
    row, = [a for a in r['rows'] if a['title']=='Pièce annulée hors liste']
    assert row['priority']==1 and '525,00 €' in row['action']
