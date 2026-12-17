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


if __name__ == "__main__":
    unittest.main()
