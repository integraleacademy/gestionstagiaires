import datetime
import json
import unittest
from unittest.mock import patch

import app


class AdminBillingSpecificCasesTests(unittest.TestCase):
    def _session(self, *, cash=False):
        return {
            "id": "session-specific",
            "name": "Session APS",
            "training_type": "APS",
            "date_start": max(app.BILLING_START_DATE, datetime.date.today()).isoformat(),
            "date_end": max(app.BILLING_START_DATE, datetime.date.today()).isoformat(),
            "trainees": [{
                "id": "trainee-specific",
                "first_name": "Jean",
                "last_name": "Test",
                "personal_amount": 500,
                "cash_payment_enabled": cash,
            }],
        }

    def test_cash_payment_automatically_marks_billing_line_specific(self):
        line = app.buildBillingLinesFromSessions([self._session(cash=True)])[0]
        self.assertTrue(line["specificCase"])
        self.assertTrue(line["specificCaseAutomatic"])
        self.assertIn("espèces", line["specificCaseReason"])

    def test_cash_payment_does_not_block_other_financing_invoice(self):
        session = self._session(cash=True)
        trainee = session["trainees"][0]
        trainee["other_amount"] = 900

        lines = app.buildBillingLinesFromSessions([session])
        other_line = next(line for line in lines if line["financingType"] == "AUTRE")

        self.assertFalse(other_line["specificCase"])
        self.assertFalse(other_line["specificCaseAutomatic"])
        self.assertEqual(other_line["specificCaseReason"], "")

    def test_old_automatic_cash_flag_no_longer_blocks_other_financing(self):
        session = self._session(cash=True)
        trainee = session["trainees"][0]
        trainee["other_amount"] = 900
        initial_lines = app.buildBillingLinesFromSessions([session])
        other_line = next(line for line in initial_lines if line["financingType"] == "AUTRE")

        rebuilt = app.buildBillingLinesFromSessions([session], {
            other_line["id"]: {
                "id": other_line["id"],
                "specificCase": True,
                "specificCaseAutomatic": True,
                "specificCaseReason": "Paiement en espèces indiqué dans la fiche stagiaire.",
            }
        })
        rebuilt_other = next(line for line in rebuilt if line["financingType"] == "AUTRE")

        self.assertFalse(rebuilt_other["specificCase"])
        self.assertFalse(rebuilt_other["specificCaseAutomatic"])

    def test_manual_specific_case_is_restored_from_persisted_line(self):
        base = app.buildBillingLinesFromSessions([self._session()])[0]
        lines = app.buildBillingLinesFromSessions([self._session()], {
            base["id"]: {"id": base["id"], "specificCase": True, "specificCaseReason": "Dossier à vérifier"}
        })
        self.assertTrue(lines[0]["specificCase"])
        self.assertEqual(lines[0]["specificCaseReason"], "Dossier à vérifier")
        self.assertFalse(lines[0]["specificCaseAutomatic"])

    def test_cash_specific_case_can_be_explicitly_dismissed(self):
        base = app.buildBillingLinesFromSessions([self._session(cash=True)])[0]
        lines = app.buildBillingLinesFromSessions([self._session(cash=True)], {
            base["id"]: {
                "id": base["id"],
                "specificCase": False,
                "specificCaseCashDismissed": True,
            }
        })
        self.assertFalse(lines[0]["specificCase"])
        self.assertFalse(lines[0]["specificCaseAutomatic"])
        self.assertTrue(lines[0]["specificCaseCashDismissed"])

    def test_dismissing_cash_case_survives_post_and_reload(self):
        data = {"sessions": [self._session(cash=True)]}
        initial = app._billing_lines(data)[0]
        self.assertTrue(initial["specificCaseAutomatic"])
        client = app.app.test_client()
        with client.session_transaction() as session:
            session["admin_logged_in"] = True
            session["admin_role"] = "admin"

        with patch.object(app, "load_data", return_value=data), \
                patch.object(app, "save_data") as save, \
                patch.object(app, "_qonto_request", side_effect=AssertionError("Unexpected Qonto call")):
            response = client.post(
                f"/api/admin/billing-lines/{initial['id']}/specific-case",
                json={"enabled": False},
            )

        self.assertEqual(response.status_code, 200)
        save.assert_called_once()
        reloaded = json.loads(json.dumps(save.call_args.args[0]))
        for line in (response.get_json()["line"], app._billing_lines(reloaded)[0]):
            self.assertTrue(line["specificCaseCashDismissed"])
            self.assertFalse(line["specificCase"])
            self.assertFalse(line["specificCaseAutomatic"])
            self.assertEqual(line["specificCaseReason"], "")
        self.assertTrue(reloaded["sessions"][0]["trainees"][0]["cash_payment_enabled"])

    def test_billing_page_contains_specific_case_controls(self):
        template = open("templates/admin_sessions_billing.html", encoding="utf-8").read()
        self.assertIn("Cas spécifique", template)
        self.assertIn("Pourquoi est-ce un cas spécifique ?", template)
        self.assertIn("specific-case-row", template)
        self.assertNotIn("Génération désactivée", template)
        self.assertNotIn("selected.has(l.id)&&!l.specificCase", template)
        self.assertNotIn("filtered.filter(l=>!l.specificCase)", template)
        self.assertIn('data-external="${id}">Générée ailleurs</button>', template)
        self.assertIn('id="specificFilter"', template)
        self.assertIn('<option value="yes">Cas spécifiques</option>', template)
        self.assertIn('<option value="no">Hors cas spécifiques</option>', template)
        self.assertIn("data-specific-case", template)
        self.assertNotIn("['draft','Factures en brouillon'", template)
        self.assertIn('l.specificCase&&has&&!isExternalInvoice(l)', template)
        self.assertIn('data-reset-external="${id}">Générée ailleurs</button>', template)
        self.assertNotIn('disabled title="Activé automatiquement par le paiement en espèces"', template)

    def test_specific_case_reaches_invoice_generation_checks(self):
        data = {"sessions": [self._session()]}
        line = app.buildBillingLinesFromSessions(data["sessions"])[0]
        line["specificCase"] = True
        line["specificCaseReason"] = "Dossier à vérifier"
        data["billing_lines"] = [line]

        with patch.object(app, "_qonto_is_configured", return_value=False), \
                patch.object(app, "save_data"):
            ok, result = app._create_invoice_for_billing_line(data, line)

        self.assertFalse(ok)
        self.assertEqual(result["error"], "Qonto n’est pas connecté")
        self.assertNotIn("cas spécifique", result["message"])
