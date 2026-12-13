"""Concurrent writes on disposable data only."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import pytest
import app


@pytest.fixture
def store(monkeypatch, tmp_path):
    for k, v in [('DATA_FILE', tmp_path / 'data.json'), ('PERSIST_DIR', tmp_path), ('BACKUP_DIR', tmp_path / 'backups')]:
        monkeypatch.setattr(app, k, str(v))
    (tmp_path/'backups').mkdir()
    monkeypatch.setattr(app, '_partner_postgres_active', lambda: False)
    monkeypatch.setattr(app, '_partner_postgres_shadow', lambda: False)
    app.save_data({'sessions':[{'id':'S', 'training_type':'APS', 'date_start':'2027-01-04',
        'trainees':[{'id':'T', 'first_name':'Essai', 'last_name':'Exemple', 'city':'A', 'personal_amount':1700}]},
        {'id':'S2', 'trainees':[]}]})
    app.load_data()
    return tmp_path/'data.json'


def person(doc):
    return app.find_session(doc, 'S')['trainees'][0]


def test_two_writers_different_fields_preserve_both_and_can_save_again(store):
    left, right = app.load_data(), app.load_data()
    person(left)['city'] = 'B'
    app.save_data(left)
    local = person(right)
    local['first_name'] = 'Autre'
    app.save_data(right)
    assert person(app.load_data())['city']=='B'
    assert local is person(right) and local['city']=='B'
    local['city']='C'
    app.save_data(right)
    assert person(app.load_data())['city']=='C'
    assert person(app.load_data())['first_name']=='Autre'
    assert '_roster_baseline' not in store.read_text()


def test_concurrent_conflict_returns_a_clear_409_and_keeps_first_edit(store,monkeypatch):
    save = app.save_data
    def before(data, **kw):
        if person(data).get('city')=='PARIS':
            app._invalidate_request_data_cache()
            latest=app.load_data()
            person(latest)['city']='LYON'
            save(latest)
        save(data, **kw)
    monkeypatch.setattr(app, 'save_data', before)
    c=app.app.test_client()
    with c.session_transaction() as a:
        a.update(admin_logged_in=True, admin_role='admin', admin_username='test')
    r=c.post('/api/sessions/S/stagiaires/T/update',json={'city':'PARIS'})
    assert r.status_code==409 and not r.json['ok'] and 'Rechargez' in r.json['message']
    assert person(app.load_data())['city']=='LYON'


@pytest.mark.parametrize('which',['session','trainee'])
def test_unrelated_save_does_not_restore_removed_records(store,which):
    first, later=app.load_data(), app.load_data()
    if which=='trainee':
        first['sessions'][0]['trainees'].clear()
    else:
        first['sessions'].pop(0)
    app.save_data(first)
    app.find_session(later,'S2')['name']='Après'
    app.save_data(later)
    saved=app.load_data()
    assert app.find_session(saved,'S2')['name']=='Après'
    assert not app.find_session(saved,'S') or not app.find_session(saved,'S')['trainees']


def test_conflicting_transfer_cannot_overwrite_a_new_edit(store):
    a,b=app.load_data(),app.load_data()
    person(a)['city']='LYON'
    app.save_data(a)
    app.find_session(b,'S2')['trainees'].append(app.find_session(b,'S')['trainees'].pop())
    with pytest.raises(app.roster_persistence.Conflict):
        app.save_data(b)
    assert person(app.load_data())['city']=='LYON'
    assert not app.find_session(app.load_data(),'S2')['trainees']


def test_parallel_additions_are_preserved(store):
    barrier=Barrier(5)
    def add(n):
        data=app.load_data()
        app.find_session(data,'S2')['trainees'].append({'id':'P'+str(n), 'last_name':'Essai'+str(n)})
        barrier.wait(8)
        app.save_data(data)
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(add, range(5)))
    assert {x['id'] for x in app.find_session(app.load_data(),'S2')['trainees']}=={'P0','P1','P2','P3','P4'}
    assert json.loads(store.read_text())['sessions']


def test_price_and_financing_fields_require_joint_review(store):
    a,b=app.load_data(),app.load_data()
    person(a)['personal_amount']=600
    person(b)['other_amount']=1100
    app.save_data(a)
    with pytest.raises(app.roster_persistence.Conflict):
        app.save_data(b)
    assert person(app.load_data())['personal_amount']==600
    assert not person(app.load_data()).get('other_amount')


def test_stale_snapshot_keeps_addition_and_new_financial_link(store):
    a,b=app.load_data(),app.load_data()
    a['sessions'].append({'id':'NEW','trainees':[]})
    a['billing_lines']=[{'id':'L','qontoInvoiceId':'test-invoice','traineeId':'T','sessionId':'S'}]
    app.save_data(a)
    person(b)['city']='C'
    app.save_data(b)
    saved=app.load_data()
    assert person(saved)['city']=='C' and app.find_session(saved,'NEW')
    assert saved['billing_lines'][0]['qontoInvoiceId']=='test-invoice'


def test_stale_tab_submitting_changed_field_is_refused_even_on_later_request(store):
    client=app.app.test_client()
    with client.session_transaction() as auth:
        auth.update(admin_logged_in=True,admin_role='admin',admin_username='test')
    data=app.load_data()
    original=app.roster_persistence.revisions(person(data))
    assert original['last_name'] != original['first_name']
    assert original['email'] != original['phone']
    person(data)['first_name']='Changé'
    app.save_data(data)
    def submit(field,value,version):
        return client.post('/api/sessions/S/stagiaires/T/update',json={field:value},
                           headers={'X-Trainee-Revision':version})
    refused=submit('first_name','Nouveau',original['first_name'])
    assert refused.status_code==409 and refused.json['code']=='roster_conflict'
    valid=submit('city','LYON',original['city'])
    assert valid.status_code==200
    updated=valid.json['field_revisions']['city']
    assert updated!=original['city']
    assert submit('city','PARIS',updated).status_code==200
    latest=person(app.load_data())
    assert latest['first_name']=='Changé' and latest['city']=='PARIS'


def test_two_funding_fields_have_one_revision(store):
    record=person(app.load_data())
    stamps=app.roster_persistence.revisions(record)
    assert stamps['training_price']==stamps['personal_amount']
    record['personal_amount']=600
    with pytest.raises(app.roster_persistence.Conflict):
        app.roster_persistence.check_revision(record, {'training_price':600}, stamps['training_price'])


def test_scoped_json_preserves_other_tenant_and_separate_edits(store):
    data=app.load_data()
    data['sessions'].append({'partner_id':'other-tenant','id':'P','trainees':[{'id':'T','partner_id':'other-tenant','city':'Z'}]})
    app.save_data(data)
    with app.app.test_request_context('/admin/sessions'):
        from flask import session
        session.update(admin_logged_in=True,admin_role='viewer',partner_id='other-tenant')
        a=app.load_data()
        app._invalidate_request_data_cache()
        b=app.load_data()
        assert len(a['sessions'])==1 and a['sessions'][0]['id']=='P'
        a['sessions'][0]['trainees'][0]['city']='Ville'
        app.save_data(a)
        b['sessions'][0]['trainees'][0]['first_name']='Autre'
        app.save_data(b)
    data=app.load_data()
    assert person(data)['city']=='A'
    assert app.find_session(data,'P')['trainees'][0]['city']=='Ville'


def test_finance_labels_do_not_leak_internal_state(store):
    a=app.load_data()
    assert '_roster_baseline' not in json.dumps(a)
    assert '_roster_baseline' not in store.read_text()
    assert set(app.roster_persistence.revisions(person(a))).isdisjoint({'password','token','public_token'})


def test_latest_digiforma_report_invalidates_stale_signature_and_keeps_both_events(store):
    base = app.load_data()
    person(base)['aps_elearning_tracking'] = {'file': 'old', 'uploaded_at': '2026-03-01T10:00:00Z'}
    app.append_trainee_history_event(person(base), 'Création')
    app.save_data(base)
    update, comment = app.load_data(), app.load_data()
    person(update)['aps_elearning_tracking'] = {'file': 'new', 'uploaded_at': '2026-03-02T10:00:00Z'}
    person(update)['aps_elearning_signature'] = {}
    app.append_trainee_history_event(person(update), 'Attestation d’assiduité Digiforma remplacée')
    app.save_data(update)
    person(comment)['comment'] = 'À revoir'
    person(comment)['aps_elearning_signature'] = {'status': 'done', 'signature_request_id': 'OLD'}
    app.append_trainee_history_event(person(comment), 'Commentaire ajouté')
    app.save_data(comment)
    live = person(app.load_data())
    assert live['aps_elearning_tracking']['file'] == 'new' and live['aps_elearning_signature'] == {}
    assert live['comment'] == 'À revoir'
    assert [e['label'] for e in live['activity_history']] == [
        'Commentaire ajouté', 'Attestation d’assiduité Digiforma remplacée', 'Création']


def test_history_edit_cannot_replace_newer_event(store):
    base = app.load_data()
    app.append_trainee_history_event(person(base), 'Création')
    app.save_data(base)
    update, remove = app.load_data(), app.load_data()
    app.append_trainee_history_event(person(update), 'Mise à jour')
    app.save_data(update)
    person(remove)['activity_history'] = []
    with pytest.raises(app.roster_persistence.Conflict):
        app.save_data(remove)
    assert len(person(app.load_data())['activity_history']) == 2
