import copy
import io
import unittest
import zipfile
from unittest.mock import patch

from pypdf import PdfReader
import app as gestion_app


class ExamConvocationDownloadTests(unittest.TestCase):
    def setUp(self):
        self.client = gestion_app.app.test_client()
        with self.client.session_transaction() as session:
            session['admin_logged_in'] = True
            session['admin_role'] = 'admin'
        self.training = {
            'id': 'S1', 'name': 'APS', 'training_type': 'APS',
            'date_start': '2027-01-08', 'date_end': '2027-02-11', 'exam_date': '2027-02-12',
            'trainees': [
                {'id': 'T1', 'first_name': 'Élodie', 'last_name': 'Martin'},
                {'id': 'T2', 'first_name': 'Élodie', 'last_name': 'Martin'},
                {'id': 'T3', 'first_name': 'Alice', 'last_name': 'Durand'},
                {'id': 'CANCELLED', 'first_name': 'Annulé', 'last_name': 'Exclu', 'registration_cancelled': True},
            ],
        }
        self.data = {'sessions': [self.training]}
        self.read = patch.object(gestion_app, 'load_data', return_value=self.data).start()
        self.addCleanup(patch.stopall)

    def config(self, training='aps'):
        self.base = f'/api/admin/sessions/S1/{training}-exam-dossiers'
        config = self.client.get(self.base).get_json()
        self.payload = {key: config[key] for key in ('csrf', 'revision', 'exam_date')}
        self.payload.update(format='pdf', selected_trainee_ids=['T2', 'T1', 'T3'])

    def download(self, **overrides):
        return self.client.post(self.base + '/convocations/download', json={**self.payload, **overrides})

    def test_pdf_only_contains_selected_exam_invitations_in_alphabetical_order(self):
        for training in ('APS', 'A3P'):
            with self.subTest(training=training):
                self.training['training_type'] = self.training['name'] = training
                self.config(training.lower())
                before = copy.deepcopy(self.data)
                with patch.object(gestion_app, 'save_data') as save, \
                     patch.object(gestion_app, '_atomic_update_data') as atomic, \
                     patch.object(gestion_app, 'admin_send_aps_convocation') as send:
                    response = self.download(selected_trainee_ids=['T1', 'T3', 'T1'])
                self.assertEqual(response.status_code, 200, response.data[:100])
                self.assertEqual(response.mimetype, 'application/pdf')
                self.assertTrue(response.headers['Content-Disposition'].startswith('attachment'))
                self.assertIn('no-store', response.headers['Cache-Control'])
                self.assertEqual(response.headers['X-Convocation-Count'], '2')
                pages = PdfReader(io.BytesIO(response.data)).pages
                self.assertEqual(len(pages), 2)
                self.assertIn('Alice DURAND', pages[0].extract_text())
                self.assertIn('Élodie MARTIN', pages[1].extract_text())
                for page in pages:
                    text = page.extract_text()
                    self.assertIn('À L’EXAMEN', text)
                    self.assertIn('12/02/2027 à 08h00', text)
                    self.assertNotIn('EN FORMATION', text)
                    self.assertNotIn('BROUILLON', text)
                    self.assertNotIn('DOSSIER EXAMEN', text)
                    self.assertNotIn('Annulé', text)
                save.assert_not_called()
                atomic.assert_not_called()
                send.assert_not_called()
                self.assertEqual(self.data, before)
                self.read.assert_called_with(run_background_tasks=False)
                response.close()

    def test_zip_keeps_namesakes_in_separate_single_page_pdfs(self):
        self.config()
        response = self.download(format='zip', selected_trainee_ids=['T1', 'T2'])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, 'application/zip')
        with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
            self.assertEqual(len(archive.namelist()), 2)
            self.assertEqual(len(set(archive.namelist())), 2)
            for name in archive.namelist():
                self.assertTrue(name.endswith('.pdf'))
                pages = PdfReader(io.BytesIO(archive.read(name))).pages
                self.assertEqual(len(pages), 1)
                self.assertIn('Élodie MARTIN', pages[0].extract_text())
        response.close()

    def test_invalid_or_cancelled_selection_does_not_generate_partial_download(self):
        self.config()
        for ids, status in [([], 400), ('T1', 400), ([{}], 400), (['T1', 'UNKNOWN'], 409),
                            (['T1', 'CANCELLED'], 409), (['T1'] * 501, 400)]:
            with self.subTest(ids=ids[:3]), patch.object(gestion_app.security_exam_pdf, 'exam_invitation') as render:
                response = self.download(selected_trainee_ids=ids)
                self.assertEqual(response.status_code, status)
                render.assert_not_called()
        for format in ('docx', [], {}):
            self.assertEqual(self.download(format=format).status_code, 400)

    def test_current_calendar_is_required_but_epi_date_is_not(self):
        self.config()
        self.training['exam_date'] = '2027-02-15'
        self.assertEqual(self.download().status_code, 409)
        self.config()
        response = self.download(selected_trainee_ids=['T1'])
        self.assertEqual(response.status_code, 200)
        self.assertIn('15/02/2027', PdfReader(io.BytesIO(response.data)).pages[0].extract_text())
        for key in ('date_start', 'date_end', 'exam_date'):
            with self.subTest(key=key):
                original = self.training[key]
                self.training[key] = ''
                self.config()
                self.assertEqual(self.download().status_code, 400)
                self.training[key] = original
        self.training['date_start'] = '2027-02-30'
        self.config()
        self.assertEqual(self.download().status_code, 400)

    def test_access_csrf_and_session_boundaries(self):
        self.config()
        self.assertEqual(self.download(csrf='wrong').status_code, 403)
        self.assertEqual(self.download(revision=99).status_code, 409)
        for path in (self.base.replace('/S1/', '/S2/'), self.base.replace('/aps-', '/a3p-'),
                     self.base.replace('/aps-', '/other-')):
            self.assertEqual(self.client.post(path + '/convocations/download', json=self.payload).status_code, 404)
        with self.client.session_transaction() as session:
            session['admin_role'] = 'viewer'
        self.assertEqual(self.download().status_code, 403)
        with self.client.session_transaction() as session:
            session.clear()
        self.assertEqual(self.download().status_code, 401)

    def test_failed_render_returns_an_error_without_saving(self):
        self.config()
        with patch.object(gestion_app.security_exam_pdf, 'exam_invitation', side_effect=RuntimeError('test')), \
             patch.object(gestion_app, 'save_data') as save:
            response = self.download()
        self.assertEqual(response.status_code, 422)
        self.assertFalse(response.json['ok'])
        save.assert_not_called()


if __name__ == '__main__':
    unittest.main()
