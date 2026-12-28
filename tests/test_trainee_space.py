"""Exercise the actual dashboard and included forms without connecting to a trainee database."""
import datetime
from pathlib import Path
import unittest

from jinja2 import Environment, FileSystemLoader, select_autoescape
from lxml import html
import vtc_practice

ROOT = Path(__file__).resolve().parents[1]


def frdate(value):
    if not value:
        return ""
    return datetime.date.fromisoformat(str(value)).strftime("%d/%m/%Y")


def route(endpoint, **kwargs):
    if endpoint == "static":
        return "/static/" + kwargs["filename"]
    if endpoint == "public_download_file":
        return f"/espace/{kwargs['token']}/download/{kwargs['file_token']}"
    if endpoint == "public_trainee_invoice_pdf":
        return f"/espace/{kwargs['token']}/factures/{kwargs['line_id']}?download={kwargs['download']}"
    return "/" + endpoint


env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape())
env.filters["frdate"] = frdate
env.globals.update(
    g={}, request={"endpoint": "public_trainee_space", "view_args": {}, "args": {}},
    get_flashed_messages=lambda **kw: [], trainee_document_check_token=lambda: "test",
    trainee_document_upload_accept=lambda key: "image/png",trainee_document_upload_hint=lambda key: "Photo",
    url_for=route, campus_public_url="/campus", campus_link=lambda token, path="": "/campus"+path,
    campus_external_vtc=lambda s,t: "", vtc_exam_notice="La CMA vous enverra une convocation.",
)


def render(training, trainee=None, session=None, **context):
    profile = dict(id="test", first_name="Inès", last_name="Test", public_token="test",
                   documents=[dict(key="photo", label="Photo d’identité")])
    profile.update(trainee or {})
    period = dict(id="test", training_type=training, date_start="2027-01-08", date_end="2027-02-11",
                  exam_date="2027-02-12", name="Session de formation")
    period.update(session or {})
    values = dict(trainee=profile, session=period, token="test", document_upload_error=None,
                  document_upload_max_bytes=8000000, show_vtc=training == "VTC", show_hosting=training=="A3P",
                  show_vae="VAE" in training, is_aps_training=training.startswith("APS"),
                  public_invoices=[], exam_retakes=[], public_qcus=[], a3p_attestations=[], aps_elearning_progress=None,
                  vtc_dates=dict(theory_exam="2027-01-26",practice_training="2027-02-17",
                                 practice_exam=vtc_practice.exam_label(vtc_practice.exam_reference(period, profile))),
                  vtc_appointment={}, ssiap_pathway=None, aps_elearning_available=False,
                  aps_elearning_enabled=False, dossier_ok=False, ssiap_initial_label=training)
    values.update(context)
    return env.get_template("public_trainee.html").render(**values)


class TraineeSpaceTests(unittest.TestCase):
    def test_training_scenes_and_sections(self):
        for training, scene in [
                ("APS","aps"),("MAC APS","mac"),("A3P","a3p"),("DIRIGEANT initial","desp"),
                ("DIRIGEANT VAE","vae"),("SSIAP 1","ssiap1"),("SSIAP 2","ssiap2"),("SSIAP 3","ssiap3"),
                ("VTC","vtc"),("CHEF DE POSTE","chef"),("SST","sst"),("Autre","autre")]:
            with self.subTest(training=training):
                page = html.fromstring(render(training))
                panels = page.xpath('//*[@id="ia-space"]/*[@data-space-panel]/@id')
                self.assertEqual(panels,["accueil","cours","dossier","documents","agenda","aide"])
                art = page.xpath('//img[@class="ia-scene"]/@src')
                self.assertEqual(len(art),2)
                for url in art:
                    self.assertTrue(url.endswith("-"+scene+".webp"))
                    self.assertTrue((ROOT / url.lstrip("/")).exists())
                self.assertTrue(page.xpath('//*[@id="dossier"]//*[@id="birth_date"]'))
                self.assertEqual(len(page.xpath('//*[@id="doc_photo"]')),int(training!="VTC"))
                self.assertTrue(page.xpath('//*[@id="agenda"]//*[@id="formationTitle"]'))
                self.assertEqual(bool(page.xpath('//*[@id="etapes-vae"]')),training=="DIRIGEANT VAE")

    def test_diploma_celebration_opens_the_current_courses_original_file(self):
        for training, panel, diploma, expected in [
            ("APS", "documents", {"diplome": "deliverables/aps.pdf"}, "deliverables/aps.pdf"),
            ("DIRIGEANT initial", "documents", {"diplome": "desp.pdf"}, "desp.pdf"),
            ("DIRIGEANT VAE", "cours", {"parchemin": "vae.pdf", "diplome": "old.pdf"}, "vae.pdf"),
            ("DIRIGEANT VAE", "cours", {"diplome": "desp.pdf"}, "desp.pdf"),
        ]:
            with self.subTest(training=training, expected=expected):
                trainee = dict(deliverables=dict(diploma, carte_sst="sst.pdf", attestation_fin_formation="fin.pdf"))
                page = html.fromstring(render(training, trainee, token="selected-course"))
                launch, = page.xpath('//a[@data-diploma-launch]')
                self.assertTrue(launch.xpath(f'ancestor::*[@id="{panel}"]'))
                dialog, = page.xpath('//dialog[@id="diploma-celebration" and not(@open)]')
                self.assertIn("Inès", dialog.get_element_by_id("diploma-title").text_content())
                view, = dialog.xpath('.//a[@class="diploma-view"]')
                for link in (launch, view):
                    self.assertEqual(link.get("href"), "/espace/selected-course/download/" + expected)
                    self.assertEqual(link.get("target"), "_blank")
                review, = dialog.xpath('.//a[@class="diploma-review"]')
                self.assertEqual(review.get("href"), "https://g.page/r/CZ0Ug-feyXjHEAE/review")
                self.assertEqual(review.get("target"), "_blank")
                self.assertIn("noreferrer", review.get("rel").split())

    def test_no_diploma_invitation_for_pending_or_other_documents(self):
        for training, files in [("APS", {"carte_sst": "sst.pdf", "attestation_fin_formation": "fin.pdf"}),
                                ("DIRIGEANT VAE", {"attestation_recevabilite": "step3.pdf"}),
                                ("VTC", {"diplome": "hidden.pdf"})]:
            page = html.fromstring(render(training, dict(deliverables=files)))
            self.assertFalse(page.xpath('//*[@data-diploma-launch or @id="diploma-celebration"]'))
            self.assertFalse(page.xpath('//script[contains(@src, "trainee-diploma")]'))

    def test_diploma_greeting_without_a_first_name(self):
        page = html.fromstring(render("A3P", dict(deliverables={"diplome": "a.pdf"}, first_name=" ")))
        self.assertEqual(page.get_element_by_id("diploma-title").text_content().split(), ["Félicitations", "!"])

    def test_reduced_vtc_and_estimated_day(self):
        for offer in ["practice","vehicle"]:
            page = html.fromstring(render("VTC",dict(vtc_offer=offer),
                                         dict(aps_native_course_id="test",exam_practice_date="2027-02-22"),
                                         aps_elearning_enabled=True,aps_elearning_available=True))
            self.assertFalse(page.xpath('//*[@data-course-link or @id="vtcCredentialsForm" or @data-progress-url]'))
            expected = "Date estimée semaine du 22/02/2027"
            self.assertEqual(page.xpath('//*[@id="accueil"]//*[@data-vtc-estimate]//strong/text()'),[expected])
            self.assertNotIn("22/02/2027",page.text_content().replace(expected,""))
            self.assertNotIn("Examen théorique",page.text_content())
            self.assertEqual(bool(page.xpath('//*[@data-vtc-date="practice_training"]')),offer=="practice")
            self.assertEqual(page.xpath('//*[@data-events]/li[last()]/@data-day'),[""])

    def test_personalization_and_native_course_gate(self):
        hidden = dict(public_hide_infos=True,public_hide_docs=True,public_hide_suivi=True,public_hide_welcome_popup=True)
        page = html.fromstring(render("APS",hidden,dict(aps_native_modules=["one"]),aps_elearning_enabled=True))
        self.assertFalse(page.xpath('//*[@id="birth_date" or @id="doc_photo" or @id="welcomeModal" or @id="dossierTrackingStep"]'))
        self.assertFalse(page.xpath('//*[@data-course-link or @data-progress-url]'))
        page = html.fromstring(render("APS",session=dict(aps_native_modules=["one"]),aps_elearning_enabled=True,
                                      aps_elearning_available=True))
        self.assertTrue(page.xpath('//*[@data-progress-url]'))
        self.assertIn("learner_path",page.xpath('//*[@data-course-link]/@href')[0])

    def test_afc_and_maintenance(self):
        page = html.fromstring(render("APS",session=dict(afc_enabled=True,ssiap_exam_date="2027-02-22")))
        self.assertTrue(page.xpath('//*[@data-events]/li[text()="Examen SSIAP 1"]'))
        self.assertTrue(page.xpath('//*[@id="accueil"]//img[contains(@src, "accueil-afc")]'))
        page = html.fromstring(render("SSIAP 1",ssiap_pathway=dict(short=True,dates=["2027-01-15","2027-01-21"],label="Recyclage SSIAP 1")))
        self.assertEqual(page.xpath('//*[@data-events]/li/@data-day'),["15/01/2027","21/01/2027"])


class JustificatifsTests(unittest.TestCase):
    def test_grouping_keeps_reused_files_and_prioritises_corrections(self):
        docs = [
            dict(key="id", label="Identité", file="a.pdf", files=["a.pdf", "b.pdf"],
                 status="A CONTRÔLER", reused=True,
                 auto_check_summary=dict(files=["a.pdf", "b.pdf"], status="warning", message="Reflet")),
            dict(key="carte_vitale_doc", label="Carte vitale", status="CONFORME", file="v.pdf"),
            dict(key="assurance_rc", label="Assurance responsabilité civile"),
            dict(key="photo", label="Photo", file="p.png", status="NON CONFORME", comment="Visage coupé"),
            dict(key="autre", label="Justificatif supplémentaire", optional=True),
        ]
        page = html.fromstring(render("A3P", dict(documents=docs), show_professional_experience_sheet=True))
        self.assertEqual(page.xpath('//*[@id="pj-actions"]/details/@id'),
                         ["doc_photo", "doc_assurance_rc", "doc_professional_experience_sheet"])
        self.assertEqual(page.xpath('//*[@id="pj-actions"]/details[@open]/@id'), ["doc_photo"])
        self.assertEqual(page.get_element_by_id("documentsAlert").text_content(), "3 actions restantes")
        self.assertIn("Visage coupé", page.get_element_by_id("doc_photo").text_content())
        self.assertFalse(page.xpath('//*[@id="pj-sent"][@open]'))
        self.assertEqual(page.xpath('//*[@id="pj-receipts"]/details/@id'), ["doc_id", "doc_carte_vitale_doc"])
        receipt = page.get_element_by_id("doc_id")
        self.assertIn("Pièce reprise", receipt.text_content())
        self.assertIn("Reflet", receipt.text_content())
        self.assertEqual(receipt.xpath('.//a[@target="_blank"]/@href'),
                         ["/espace/test/download/a.pdf", "/espace/test/download/b.pdf"])
        self.assertFalse(receipt.xpath(".//form"))
        self.assertEqual(page.xpath('//*[@id="pj-sent"]/following-sibling::details/@id'), ["doc_autre"])
        self.assertNotIn("obligatoire", page.get_element_by_id("doc_autre").text_content().lower())

    def test_ssiap_dates_optional_first_aid_and_real_upload_controls(self):
        docs = [
            dict(key="certificat_medical_ssiap", label="Certificat médical"),
            dict(key="attestation_secourisme_ssiap", label="PSC1 ou SST de moins de 2 ans", optional=True),
            dict(key="id", label="Identité"),
        ]
        for short in (True, False):
            page = html.fromstring(render("SSIAP 1", dict(documents=docs), ssiap_exam_date="2027-03-01",
                                          ssiap_medical_from_date="2026-12-01",
                                          ssiap_pathway=dict(short=True, dates=[], label="Recyclage") if short else None))
            medical = page.get_element_by_id("doc_certificat_medical_ssiap")
            self.assertEqual("à l’entrée en stage" in medical.text_content(), short)
            for date in ("01/03/2027", "01/12/2026"):
                self.assertEqual(date in medical.text_content(), not short)
            self.assertTrue(medical.xpath('.//a[@href="/public_ssiap_medical_certificate_template"]'))
            self.assertTrue(medical.xpath('.//form[@data-document-check-url]/input[@name="document_check_token"]'))
            self.assertIn("OpenAI", medical.text_content())
            self.assertIn("5 Mo", medical.text_content())
            self.assertIn("PSC1 ou SST", page.get_element_by_id("doc_attestation_secourisme_ssiap").text_content())
            self.assertTrue(page.xpath('//*[@id="upload_id" and @data-max-files="2"]/input[@multiple and @name="files"]'))

    def test_desp_forms_and_already_submitted_experience(self):
        docs = [dict(key="desp_exam_sworn_statement", label="Examen DESP"),
                dict(key="candidate_info_sheet", label="Fiche", status="NON CONFORME", comment="Date manquante")]
        trainee = dict(documents=docs, candidate_sheet_saved_at="2026-11-01",
                       professional_experience_sheet=dict(status="CONFORME"))
        page = html.fromstring(render("DIRIGEANT INITIAL", trainee, show_professional_experience_sheet=True))
        self.assertTrue(page.xpath('//*[@id="pj-receipts"]//*[@id="doc_professional_experience_sheet"]'))
        self.assertFalse(page.xpath('//*[@data-pro-sheet-open]'))
        self.assertIn("Date manquante", page.get_element_by_id("doc_candidate_info_sheet").text_content())
        self.assertTrue(page.xpath('//form[@action="/public_candidate_sheet_validate"]'))
        self.assertTrue(page.xpath('//a[@href="/public_dirigeant_initial_attestation_template"]'))
        trainee["professional_experience_sheet"] = dict(status="NON CONFORME", comment="Vérifier le poste")
        page = html.fromstring(render("DIRIGEANT INITIAL", trainee, show_professional_experience_sheet=True))
        sheet = page.get_element_by_id("doc_professional_experience_sheet")
        self.assertIn("Vérifier le poste", sheet.text_content())
        self.assertTrue(sheet.xpath('.//a[@href="#aide"]'))
        self.assertFalse(page.xpath('//*[@data-pro-sheet-open]'))

    def test_vae_experience_uses_the_same_row_as_the_cv_and_shows_its_review_status(self):
        docs = [dict(key="cv", label="CV", status="CONFORME", file="cv.pdf")]
        for status, expected in [("A CONTRÔLER", "En vérification"), ("CONFORME", "Conforme"),
                                 (" validated ", "Conforme")]:
            with self.subTest(status=status):
                trainee = dict(documents=docs, professional_experience_sheet=dict(status=status))
                page = html.fromstring(render("DIRIGEANT VAE", trainee, show_professional_experience_sheet=True))
                receipts = page.get_element_by_id("pj-receipts")
                self.assertEqual(receipts.xpath('./details/@id'), ["doc_cv", "doc_professional_experience_sheet"])
                cv, sheet = receipts.xpath('./details')
                self.assertEqual(sheet.xpath('./summary/*/@class'), cv.xpath('./summary/*/@class'))
                self.assertNotIn("open", sheet.attrib)
                self.assertEqual(sheet.xpath('normalize-space(summary/*[@class="docrow-summary-status"])'), expected)
                self.assertIn("Elle ne peut plus être modifiée.", sheet.text_content())
                self.assertFalse(page.xpath('//*[@data-pro-sheet-open or @class="pro-sheet-launch-icon"]'))

    def test_standalone_experience_keeps_hidden_documents_private(self):
        trainee = dict(public_hide_docs=True, documents=[dict(key="cv", label="CV", file="hidden.pdf")])
        page = html.fromstring(render("A3P", trainee, show_professional_experience_sheet=True))
        self.assertEqual(page.xpath('//*[@data-doc-required]/@id'), ["doc_professional_experience_sheet"])
        self.assertFalse(page.xpath('//*[@id="doc_cv" or contains(@href, "hidden.pdf")]'))
        self.assertEqual(len(page.xpath('//details[@id="doc_professional_experience_sheet"]//button[@data-pro-sheet-open]')), 1)
        self.assertFalse(page.xpath('//*[@id="pj-sent" or @class="pro-sheet-launch-icon"]'))

    def test_vae_supplements_do_not_hide_old_files_or_duplicate_the_livret(self):
        trainee = dict(scotia_complementary_documents_review_status="complement_documents_new_expected",
                       documents=[dict(key="complementary_documents", label="Compléments", file="old.pdf"),
                                  dict(key="livret_2", label="Livret 2"),
                                  dict(key="prerequis_interview_sheet", label="Entretien")])
        page = html.fromstring(render("DIRIGEANT VAE", trainee))
        actions = page.get_element_by_id("pj-actions")
        self.assertEqual(actions.xpath('./details/@id'), ["doc_complementary_documents"])
        self.assertIn("Nouveaux compléments attendus", actions.text_content())
        self.assertTrue(actions.xpath('.//form[@data-max-files="0"]/input[@multiple]'))
        self.assertIn("/espace/test/download/old.pdf", actions.xpath(".//a/@href"))
        self.assertFalse(page.xpath('//*[@id="doc_livret_2" or @id="doc_prerequis_interview_sheet"]'))


class TraineePortalTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from flask import Flask
        import trainee_space

        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        server = Flask(__name__)
        server.config.update(SECRET_KEY="test-only", TESTING=True)
        self.sender = Mock(return_value={"ok": True})
        self.host = SimpleNamespace(
            app=server, PERSIST_DIR=self.directory.name, brevo_send_email=self.sender,
            load_data=Mock(return_value={}), _public_is_authed=Mock(return_value=True),
            find_session_and_trainee_by_token=Mock(return_value=(
                {"training_type":"APS", "name":"Test"}, {"first_name":"Marie", "last_name":"Test"})),
            _is_alternance_convention=lambda s,t: "alternance" in s["name"] and t.get("aps_pathway") != "standard")
        trainee_space.register(self.host)
        self.details = server.jinja_env.globals["trainee_portal_details"]
        self.client = server.test_client()
        self.context = server.test_request_context("/")
        self.context.push()
        self.addCleanup(self.context.pop)
        self.override = patch.dict(env.globals, trainee_portal_details=self.details)
        self.override.start()
        self.addCleanup(self.override.stop)

    def test_locations_intervals_and_notifications(self):
        page = html.fromstring(render("APS",session=dict(crm_center="Puget-sur-Argens",aps_remote_end="2027-01-22",
                                                        aps_in_person_start="2027-01-25")))
        self.assertIn("Puget-sur-Argens",page.get_element_by_id("accueil").text_content())
        self.assertIn("parking-puget.svg",page.xpath('//*[@id="acces-formation"]//img/@src')[0])
        self.assertTrue(page.xpath('//*[@id="ia-bell"]//summary[@aria-label="Notifications"]'))
        self.assertTrue(page.xpath('//*[@data-completion]'))
        self.assertFalse(page.xpath('//*[@data-welcome or @id="welcomeModal"]'))
        self.assertEqual([(i.get("data-kind"),i.get("data-day"),i.get("data-end")) for i in
                          page.xpath('//*[@data-events]/li')], [
            ("onsite","08/01/2027",""),
            ("remote","08/01/2027","22/01/2027"), ("onsite","25/01/2027","11/02/2027"), ("exam","12/02/2027","")])
        first, = page.xpath('//*[@data-events]/li[@data-kickoff]')
        self.assertIn("APS en présentiel", first.text_content())
        self.assertEqual(first.get("data-note"), "8 h 30 – 10 h 30 · Puget-sur-Argens")
        self.assertIn(first.text_content(), page.get_element_by_id("accueil").text_content())
        page = html.fromstring(render("DIRIGEANT initial",session=dict(crm_center="Paris",name="Puget"),
                                      desp_paris_access=dict(map_file="images/desp-paris-acces.png",street="34 rue Poissonnière")))
        self.assertIn("Paris",page.get_element_by_id("accueil").text_content())
        self.assertNotIn("parking-puget.svg",page.xpath('//*[@id="acces-formation"]//img/@src')[0])
        for info in (dict(partner_id="other"),dict(training_location="Lyon"),dict(individual_aps_access=True)):
            self.assertNotIn("parking-puget.svg",render("APS",session=info))

    def test_kickoff_precedes_slide_release_and_keeps_both_events_on_day_one(self):
        for city in ("Paris", "Puget-sur-Argens"):
            training = dict(crm_center=city, dirigeant_remote_start="2027-01-04", dirigeant_remote_end="2027-02-05",
                            dirigeant_in_person_start="2027-02-08", dirigeant_in_person_end="2027-02-18",
                            exam_date="2027-02-19", convocation_time="09h15")
            page = html.fromstring(render("DIRIGEANT initial", session=training,
                                         desp_kickoff=dict(city=city, available=False)))
            meeting, remote, onsite, exam = page.xpath('//*[@data-events]/li')
            self.assertEqual(meeting.get("data-kind"), "remote")
            self.assertEqual(meeting.get("data-day"), "04/01/2027")
            self.assertEqual(remote.get("data-day"), meeting.get("data-day"))
            self.assertEqual(meeting.get("data-end"), "")
            self.assertEqual(meeting.get("data-note"), "09h15")
            self.assertEqual(onsite.get("data-day"), "08/02/2027")
            self.assertEqual(exam.get("data-day"), "19/02/2027")
            for panel in ("accueil", "cours", "agenda"):
                self.assertIn("Réunion de démarrage DESP sur Zoom", page.get_element_by_id(panel).text_content())
            self.assertNotIn("public_desp_kickoff_pdf", html.tostring(page, encoding="unicode"))

    def test_kickoff_uses_the_enrolment_and_never_invents_a_day(self):
        from trainee_space import kickoff
        training = dict(training_type="APS", date_start="2027-01-20", aps_remote_start="2027-01-08")
        self.assertEqual(kickoff(training, {})["day"], "2027-01-08")
        self.assertEqual(kickoff(dict(training_type="DESP", date_debut="04/01/2027"), {})["day"], "2027-01-04")
        desp = dict(training_type="DIRIGEANT initial", date_start="2027-01-04", crm_center="Paris")
        self.assertEqual(kickoff(desp, {})["hours"], "9 h")
        self.assertEqual(kickoff(dict(desp, heure_convocation="09h45"), {})["hours"], "09h45")
        self.assertEqual(kickoff(dict(desp, crm_center="Puget"), {})["hours"], "8 h 30 – 10 h 30")
        self.assertIsNone(kickoff(training, dict(registration_cancelled=True)))
        for changes in (dict(afc_enabled=True), dict(individual_aps_access=True), dict(partner_id="other"),
                        dict(date_start="", aps_remote_start=""), dict(training_type="MAC APS"),
                        dict(training_type="A3P"), dict(training_type="DIRIGEANT VAE"), dict(training_type="VTC")):
            self.assertIsNone(kickoff({**training, **changes}, {}))

    def test_paris_entry_code_only_in_eligible_private_view(self):
        import os
        from unittest.mock import patch
        import desp_paris_venue as venue
        training = dict(training_type="DIRIGEANT initial", crm_center="Paris", date_start="2027-01-04")
        with patch.dict(os.environ, DESP_PARIS_STREET_DOOR_CODE="DEMO-ENTRY"):
            access = venue.trainee_access(training, dict(id="test"))
            page = html.fromstring(render("DIRIGEANT initial", session=training, desp_paris_access=access))
            entry = page.get_element_by_id("acces-formation").text_content()
            self.assertIn("1er étage", entry)
            self.assertIn("DEMO-ENTRY", entry)
            self.assertIn("Plan et code d’entrée", page.get_element_by_id("accueil").text_content())
            self.assertNotIn("DEMO-ENTRY", str(venue.access_details()))
            self.assertNotIn("DEMO-ENTRY", str(venue.trainee_access(training, dict(registration_cancelled=True))))
            for changes in (dict(crm_center="Puget"), dict(training_type="DIRIGEANT VAE"),
                            dict(partner_id="other"), dict(date_start="2026-12-01")):
                self.assertIsNone(venue.trainee_access({**training, **changes}, dict(id="test")))
        with patch.dict(os.environ, DESP_PARIS_STREET_DOOR_CODE=""):
            page = html.fromstring(render("DIRIGEANT initial", session=training,
                                         desp_paris_access=venue.trainee_access(training, dict(id="test"))))
            self.assertFalse(page.xpath('//*[@class="ia-door-code"]'))
            self.assertIn("1er étage", page.get_element_by_id("acces-formation").text_content())

    def test_green_available_documents_and_individual_invoice_downloads(self):
        person = dict(convention_signature=dict(unsigned_pdf_token="convention.pdf"),
                      attestation_entree_aps_pdf_token="entry.pdf", attestation_fin_aps_pdf_token="end.pdf")
        bills = [dict(id=str(n), number=f"F-{n}", status_label="Facture envoyée", amount_label="100 €")
                 for n in (1, 2)]
        page = html.fromstring(render("APS", person, public_convocation_available=True, public_invoices=bills))
        self.assertEqual(len(page.xpath('//*[@class="ia-pill ia-green" and text()="Disponible"]')), 2)
        self.assertEqual(len(page.xpath('//*[@class="pill green" and text()="Disponible"]')), 4)
        self.assertNotIn("Facture envoyée", page.text_content())
        links = page.xpath('//*[@class="invoice-row"]/a[@download and text()="Télécharger ma facture"]')
        self.assertEqual([link.get("href") for link in links],
                         ["/espace/test/factures/1?download=1", "/espace/test/factures/2?download=1"])
        person["convention_signature"]["signature_link"] = "https://example.invalid"
        pending = html.fromstring(render("APS", person))
        self.assertFalse(pending.xpath('//*[contains(@class,"green") and text()="À signer"]'))

    def test_vtc_agenda_uses_the_estimated_week_without_booking_a_day(self):
        for offer, personal, monday in [
                ("full", "", "22/02/2027"),
                ("practice", "01/04/2027", "29/03/2027"),
                ("vehicle", "2027-03-03", "01/03/2027")]:
            with self.subTest(offer=offer):
                page = html.fromstring(render("VTC", dict(vtc_offer=offer, vtc_practice_exam_date=personal),
                                              dict(exam_practice_date="2027-02-22")))
                agenda = page.get_element_by_id("agenda")
                card, = agenda.xpath('./*[@data-vtc-date="practice_exam"]')
                self.assertEqual(card.get("data-week"), monday)
                self.assertEqual(card.xpath('.//strong/text()'), ["Date estimée semaine du " + monday])
                self.assertTrue(card.xpath('.//button[@data-show-week]'))
                self.assertTrue(card.xpath('following-sibling::*[@id="ia-calendar"]'))
                self.assertEqual(agenda.xpath('.//*[@data-events]/li[@data-pinned]/@data-day'), [""])
        agenda = html.fromstring(render("VTC")).get_element_by_id("agenda")
        self.assertIn("Date à confirmer par la CMA", agenda.text_content())
        self.assertFalse(agenda.xpath('.//*[@data-show-week]'))
        self.assertFalse(html.fromstring(render("APS")).xpath('//*[@data-vtc-date="practice_exam"]'))

    def test_alternance_survives_individual_title(self):
        import ssiap_pathways
        for kind in ("APS", "A3P", "SSIAP 1"):
            s = dict(training_type=kind, name=kind+" Parcours alternance",date_start="2027-01-08",date_end="2027-01-22")
            t = dict(financement_status="in_review")
            if kind == "SSIAP 1":
                s["ssiap_pathways"] = {}
                s = ssiap_pathways.effective_session(ssiap_pathways.effective_session(s,t),t)
                self.assertNotIn("alternance",s["name"])
            page = html.fromstring(render(kind,t,s))
            self.assertTrue(page.xpath('//*[text()="Financement"]/../..//span[text()="Validé"]'))
            self.assertEqual(t["financement_status"],"in_review")
        page = html.fromstring(render("APS",{"aps_pathway":"standard"},dict(name="APS Parcours alternance")))
        self.assertFalse(page.xpath('//*[text()="Financement"]/../..//span[text()="Validé"]'))

    def _send(self, **changes):
        import flask
        key = self.details({"name":"test"}, {}, "fake-token")["contact_key"]
        with self.client.session_transaction() as browser:
            browser["_trainee_contact"] = flask.session["_trainee_contact"]
        data = {"contact_key":key,"email":"test@example.org","message":"Bonjour\n<script>alert()</script>"}
        return self.client.post("/espace/fake-token/message", data={**data,**changes})

    def test_only_school_receives_escaped_message_and_duplicate_is_limited(self):
        self.assertIn('id="ia-contact"',render("APS"))
        self.assertNotIn('id="ia-contact"',render("APS",is_read_only=True))
        result = self._send(to_email="somewhere@example.com")
        self.assertTrue(result.json["ok"])
        self.assertEqual(self._send().status_code,429)
        self.sender.assert_called_once()
        args, kwargs = self.sender.call_args
        self.assertEqual(args[0],"ecole@integraleacademy.com")
        self.assertNotIn("<script>",args[2])
        self.assertIn("&lt;script&gt;",args[2])
        self.assertNotIn("fake-token",str(self.sender.call_args))
        self.assertEqual(kwargs["reply_to"]["email"],"test@example.org")

    def test_contact_access_and_failure(self):
        self.host._public_is_authed.return_value=False
        self.assertEqual(self._send().status_code,403)
        self.host._public_is_authed.return_value=True
        self.assertEqual(self._send(contact_key="wrong").status_code,403)
        for data in (dict(email="a@example.net\nBcc: other@example.net"),dict(message="  "),dict(message="a"*2001)):
            self.assertEqual(self._send(**data).status_code,400)
        self.sender.assert_not_called()
        self.sender.return_value={"ok":False,"error":"private error"}
        result = self._send()
        self.assertEqual(result.status_code,502)
        self.assertFalse(result.json["ok"])
        self.assertNotIn("private error",result.json["message"])


if __name__ == "__main__":
    unittest.main()
