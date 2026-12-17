"""Reconciliation only. All deposits and tracking rows here are synthetic."""
import sqlite3
import unittest

import chorus_portal as portal


def deposit(n=1, **values):
    day = '2026-03-%02d' % n
    result = dict(id=str(n), number='EX-07' if n == 1 else 'EX-07_V%d' % n,
                  issued='2026-02-20', total=420000, siret='12345678900010',
                  commitment='BC-10', status='Rejetée', deposited=day,
                  statusDate=day, message='Justificatif à compléter')
    result.update(values)
    result['category'] = portal.category(result['status'])
    return result


def local(**values):
    result = dict(id='line', number='EX-07', issued='2026-02-20', total=420000,
                  siret='12345678900010', qontoId='invoice', state='unpaid',
                  payment='unpaid', paid=0, notes='Commentaire interne')
    result.update(values)
    return result


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(portal.SCHEMA)
        self.counter = 0

    def publish(self, *items):
        self.counter += 1
        portal.publish(self.db, (items, 0), str(self.counter), 'portal')

    def test_reference_overrides_original_and_all_inferred_versions(self):
        self.publish(deposit(), deposit(3, status='Déposée'), deposit(2))
        row = local(reference=' ex-07_v2 ')
        items = portal.annotate(self.db, [row])
        self.assertEqual(row['portal']['id'], '2')
        self.assertEqual(row['portal']['category'], 'rejected')
        self.assertEqual([i['id'] for i in items if i.get('trackingId')], ['2'])
        self.assertEqual([i['id'] for i in row['portalPrevious']], ['1'])
        self.assertEqual(row['reference'], ' ex-07_v2 ')
        row['reference'] = ''
        portal.annotate(self.db, [row])
        self.assertEqual(row['portal']['id'], '3')
        self.assertEqual([i['id'] for i in row['portalPrevious']], ['2', '1'])

    def test_reference_not_in_export_never_shows_old_rejection_as_current(self):
        self.publish(deposit())
        row = local(reference='CORR-009')
        items = portal.annotate(self.db, [row])
        self.assertTrue(row['portalPending'])
        self.assertNotIn('portal', row)
        self.assertNotIn('trackingId', items[0])
        self.assertEqual(items[0]['previousTrackingId'], 'line')
        self.publish(deposit(2, number='CORR-009', status='Déposée'))
        portal.annotate(self.db, [row])
        self.assertEqual(row['portal']['id'], '2')
        self.assertNotIn('portalPending', row)
        self.assertEqual(row['portalPrevious'][0]['id'], '1')
        self.assertEqual(portal.history(self.db, '1')[0]['status'], 'Rejetée')

    def test_automatic_numeric_order_one_link_and_payment_unchanged(self):
        self.publish(deposit(10, status='Mise en paiement'), deposit(2), deposit())
        row = local()
        items = portal.annotate(self.db, [row])
        self.assertEqual(row['portal']['number'], 'EX-07_V10')
        self.assertEqual(row['portal']['category'], 'payment')
        self.assertEqual([i['id'] for i in items if i.get('trackingId')], ['10'])
        self.assertEqual([i['id'] for i in items if i.get('previousTrackingId')], ['2', '1'])
        self.assertEqual({k: row[k] for k in local()}, local())
        self.publish(deposit(10, status='Rejetée', statusDate='2026-03-11'))
        portal.annotate(self.db, [row])
        self.assertEqual(row['portal']['category'], 'rejected')
        self.assertEqual(len(portal.history(self.db, '10')), 2)

    def test_no_inference_without_verified_rejection_or_for_similar_numbers(self):
        self.publish(deposit(2, status='Déposée'))
        row = local()
        self.assertNotIn('trackingId', portal.annotate(self.db, [row])[0])
        self.publish(deposit(status='Déposée'), deposit(2, status='Déposée'))
        portal.annotate(self.db, [row])
        self.assertEqual(row['portal']['id'], '1')
        self.publish(deposit(), deposit(3, number='EX-07_V03'), deposit(4, number='EX-07_V4-A'))
        portal.annotate(self.db, [row])
        self.assertEqual(row['portal']['id'], '1')

    def test_conflicts_never_fall_back_to_old_number(self):
        for edit in (dict(total=420001), dict(siret='12345678900011'), dict(commitment='OTHER'),
                     dict(issued='2026-02-21'), dict(deposited='2026-02-28')):
            with self.subTest(edit=edit):
                self.publish(deposit(), deposit(2, **edit))
                row = local(reference='EX-07_V2')
                items = portal.annotate(self.db, [row])
                self.assertTrue(row['portalConflict'])
                self.assertNotIn('portal', row)
                self.assertFalse(any(i.get('trackingId') for i in items))

    def test_redeposit_date_cannot_replace_the_invoice_date(self):
        self.publish(deposit(), deposit(2, issued='2026-03-02', status='Déposée'))
        row = local()
        portal.annotate(self.db, [row])
        self.assertEqual(row['portal']['id'], '1')
        self.assertIn('Date de facture', row['portalConflict'])
        row['reference'] = 'EX-07_V2'
        portal.annotate(self.db, [row])
        self.assertNotIn('portal', row)
        self.assertIn('Date de facture', row['portalConflict'])

    def test_reference_still_requires_final_invoice_and_recipient(self):
        self.publish(deposit(), deposit(2, status='Déposée'))
        for other in (local(siret=''), local(state='draft'), local(qontoId=None)):
            other['reference'] = 'EX-07_V2'
            portal.annotate(self.db, [other])
            self.assertNotIn('portal', other)

    def test_collisions_never_link_two_tracking_rows_or_choose_a_duplicate(self):
        self.publish(deposit(), deposit(2))
        a = local(reference='EX-07_V2')
        b = local(id='other', number='EX-07_V2')
        items = portal.annotate(self.db, [a, b])
        self.assertFalse(any(i.get('trackingId') for i in items))
        self.assertTrue(a['portalConflict'] and b['portalConflict'])
        a['reference'] = ''
        portal.annotate(self.db, [a, b])
        self.assertEqual((a['portal']['id'], b['portal']['id']), ('1', '2'))
        self.publish(deposit(), deposit(2), deposit(2, id='222'))
        a['reference'] = 'EX-07_V2'
        portal.annotate(self.db, [a])
        self.assertTrue(a['portalConflict'])
        self.assertNotIn('portal', a)
