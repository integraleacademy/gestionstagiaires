import unittest
from unittest.mock import patch

import app as gestion_app
from lxml import html


class PublicTraineeTrainingPeriodsTests(unittest.TestCase):
    def setUp(self):
        self.client = gestion_app.app.test_client()
        with self.client.session_transaction() as browser_session:
            browser_session["admin_logged_in"] = True

    def _render_session(self, session_data, trainee_data=None):
        session = {
            "id": "S1",
            "name": "Session septembre",
            "date_start": "2026-09-08",
            "date_end": "2026-10-12",
            "exam_date": "2026-10-13",
            "trainees": [
                {
                    "id": "T1",
                    "last_name": "DUPONT",
                    "first_name": "Alice",
                    "birth_date": "1990-01-01",
                    "public_token": "PUBLIC-PERIODS",
                    **(trainee_data or {}),
                }
            ],
            **session_data,
        }
        data = {"sessions": [session]}
        with patch.object(gestion_app, "load_data", return_value=data), patch.object(
            gestion_app, "_atomic_update_data", side_effect=lambda mutate: mutate(data)
        ):
            return self.client.get("/espace/PUBLIC-PERIODS")

    def test_aps_page_displays_training_remote_and_in_person_periods(self):
        response = self._render_session(
            {
                "training_type": "APS",
                "aps_remote_start": "2026-09-08",
                "aps_remote_end": "2026-09-18",
                "aps_in_person_start": "2026-09-21",
                "aps_in_person_end": "2026-10-12",
            }
        )

        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn('class="info-label">Dates de formation</div>', body)
        self.assertIn('class="info-label">Distanciel</div>', body)
        self.assertIn('class="info-label">Présentiel</div>', body)
        self.assertIn("Du 08/09/2026 au 12/10/2026", body)
        self.assertIn("Du 08/09/2026 au 18/09/2026", body)
        self.assertIn("Du 21/09/2026 au 12/10/2026", body)

    def test_desp_initial_page_displays_its_own_split_periods(self):
        response = self._render_session(
            {
                "training_type": "DIRIGEANT INITIAL",
                "dirigeant_remote_start": "2026-09-08",
                "dirigeant_remote_end": "2026-10-02",
                "dirigeant_in_person_start": "2026-10-05",
                "dirigeant_in_person_end": "2026-10-12",
            }
        )

        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn('class="info-label">Dates de formation</div>', body)
        self.assertIn('class="info-label">Distanciel</div>', body)
        self.assertIn('class="info-label">Présentiel</div>', body)
        self.assertIn("Du 08/09/2026 au 02/10/2026", body)
        self.assertIn("Du 05/10/2026 au 12/10/2026", body)

    def test_other_training_keeps_existing_start_and_end_display(self):
        response = self._render_session({"training_type": "VTC"})

        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('class="info-label">Distanciel</div>', body)
        self.assertNotIn('class="info-label">Présentiel</div>', body)
        self.assertIn('class="info-label">Début</div>', body)
        self.assertIn('class="info-label">Fin</div>', body)

    def test_desp_vae_does_not_display_initial_training_periods(self):
        response = self._render_session(
            {
                "training_type": "DIRIGEANT VAE",
                "dirigeant_remote_start": "2026-09-08",
                "dirigeant_remote_end": "2026-10-02",
                "dirigeant_in_person_start": "2026-10-05",
                "dirigeant_in_person_end": "2026-10-12",
            }
        )

        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('class="info-label">Dates de formation</div>', body)
        self.assertNotIn('class="info-label">Distanciel</div>', body)
        self.assertNotIn('class="info-label">Présentiel</div>', body)

    def test_vtc_displays_three_separate_dates_with_change_notice(self):
        response = self._render_session({
            "training_type": "CHAUFFEUR VTC", "exam_theory_date": "2026-10-27",
            "practice_training_date": "2026-11-09", "exam_practice_date": "2026-11-23",
        })
        page = html.fromstring(response.data)
        for key, label, date in (
            ("theory_exam", "Examen théorique", "27/10/2026"),
            ("practice_training", "Formation pratique", "09/11/2026"),
        ):
            card = page.xpath(f'//*[@data-vtc-date="{key}"]')[0]
            self.assertIn(label, card.text_content())
            self.assertIn(date, card.text_content())
            self.assertIn("Sous réserve de modifications", card.text_content())
        exam = page.xpath('//*[@data-vtc-date="practice_exam"]')[0].text_content()
        for value in ("Examen pratique", "Date estimée semaine du 23/11/2026", "Chambre de métiers et de l’artisanat", "convocation"):
            self.assertIn(value, exam)
        self.assertNotIn("23/11/2026", page.text_content().replace("Date estimée semaine du 23/11/2026", ""))
        self.assertNotIn("Fiche expérience professionnelle", page.text_content())
        chamber = page.xpath('//section[@aria-labelledby="vtcChamberTitle"]')[0]
        assistance = page.xpath('//section[@aria-labelledby="vtcAssistanceTitle"]')[0]
        self.assertIs(chamber.getparent(), assistance.getparent())
        self.assertEqual(page.xpath('//a[@href="tel:0492125338"]')[0].get("class"),
                         page.xpath('//a[@href="tel:0494619925"]')[0].get("class"))

    def test_vtc_public_home_and_agenda_show_the_same_estimated_week(self):
        for offer in ("full", "practice", "vehicle"):
            for individual, week in (("", "22/02/2027"), ("2027-03-04", "01/03/2027")):
                with self.subTest(offer=offer, individual=individual):
                    response = self._render_session(
                        {"training_type": "CHAUFFEUR VTC", "exam_practice_date": "2027-02-22",
                         "practice_training_date": "2027-02-17", "exam_theory_date": "2027-01-26"},
                        {"vtc_offer": offer, "vtc_practice_exam_date": individual},
                    )
                    self.assertEqual(response.status_code, 200)
                    page = html.fromstring(response.get_data(as_text=True))
                    label = f"Date estimée semaine du {week}"
                    home = page.xpath('//*[@id="accueil"]//*[@data-vtc-estimate]')[0]
                    self.assertEqual(home.xpath('.//strong/text()'), [label])
                    self.assertIn("vous enverra une convocation", home.text_content())
                    self.assertIn(label, page.xpath('//*[@id="agenda"]//*[@data-vtc-date="practice_exam"]')[0].text_content())
                    self.assertEqual(page.xpath('//*[@data-events]/li[@data-pinned and @data-day=""]/@data-note'), [label])
                    self.assertFalse(page.xpath('//*[@data-events]/li[@data-day="22/02/2027" or @data-day="04/03/2027"]'))
                    self.assertNotIn("Convocation à la formation", page.text_content())
                    self.assertNotIn("22/02/2027", page.text_content().replace(label, ""))

    def test_vtc_missing_practical_dates_do_not_reuse_the_theory_date(self):
        response = self._render_session({"training_type": "VTC"})
        page = html.fromstring(response.data)
        self.assertIn("13/10/2026", page.xpath('//*[@data-vtc-date="theory_exam"]')[0].text_content())
        self.assertIn("Date à venir", page.xpath('//*[@data-vtc-date="practice_training"]')[0].text_content())
        self.assertIn("Date à confirmer par la CMA", page.xpath('//*[@data-vtc-date="practice_exam"]')[0].text_content())
        self.assertEqual(page.xpath('//*[@data-vtc-estimate]//strong/text()'), ["Date à confirmer par la CMA"])

    def test_vtc_supports_legacy_exam_dates(self):
        response = self._render_session({"training_type": "VTC", "exam_date": "",
            "date_examen_theorique": "2026-10-27", "date_examen_pratique": "2026-11-23"})
        page = html.fromstring(response.data)
        self.assertIn("27/10/2026", page.xpath('//*[@data-vtc-date="theory_exam"]')[0].text_content())
        self.assertIn("Date estimée semaine du 23/11/2026", page.xpath('//*[@data-vtc-date="practice_exam"]')[0].text_content())


if __name__ == "__main__":
    unittest.main()
