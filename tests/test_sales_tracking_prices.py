import datetime
import unittest
from unittest import mock

import app


class SalesTrackingPriceTests(unittest.TestCase):
    def test_recorded_prices_override_catalogue_prices_for_each_course(self):
        for training_type, recorded_price in (
            ("DIRIGEANT initial", 600),
            ("APS", 950),
            ("A3P", 4250),
            ("CHAUFFEUR VTC", 1200),
            ("DIRIGEANT VAE", 3850),
            ("SSIAP 1", 1230),
        ):
            with self.subTest(training_type=training_type):
                self.assertEqual(
                    app._sales_trainee_price(
                        {"training_price": recorded_price},
                        training_type,
                        app._sales_training_label(training_type),
                    ),
                    recorded_price,
                )

    def test_zero_recorded_price_is_not_replaced_by_the_catalogue_price(self):
        for value in (0, "0", "0.00"):
            with self.subTest(value=value):
                self.assertEqual(app._sales_trainee_price({"training_price": value}, "APS", "APS"), 0)

    def test_missing_or_invalid_price_keeps_the_legacy_catalogue_fallback(self):
        for value in (None, "", "  ", "invalid", "NaN", "Infinity", -10):
            with self.subTest(value=value):
                self.assertEqual(app._sales_trainee_price({"training_price": value}, "APS", "APS"), 1650)

    def test_explicit_sales_adjustment_is_preserved(self):
        self.assertEqual(
            app._sales_trainee_price({"training_price": 600, "sales_tracking_amount": "500,50"}, "DIRIGEANT initial", "DIRIGEANT INITIAL"),
            500.5,
        )
        self.assertEqual(
            app._sales_trainee_price({"training_price": 600, "sales_tracking_amount": "0"}, "DIRIGEANT initial", "DIRIGEANT INITIAL"),
            600,
        )

    def test_decimal_and_formatted_prices_are_not_multiplied_by_one_hundred(self):
        for value in (600.5, "600.50", "600,50", "600,50 €", " 600,50 "):
            with self.subTest(value=value):
                self.assertEqual(app._sales_trainee_price({"training_price": value}, "APS", "APS"), 600.5)
        self.assertEqual(app._sales_trainee_price({"training_price": "1\u202f230,50 €"}, "SSIAP 1", "SSIAP 1"), 1230.5)

    def test_dashboard_and_daily_recap_use_the_same_recorded_prices(self):
        day = datetime.date(2026, 10, 21)
        data = {
            "sessions": [
                {"id": "S1", "training_type": "DIRIGEANT initial", "trainees": [{"id": "T1", "created_at": day.isoformat(), "training_price": "600"}]},
                {"id": "S2", "training_type": "SSIAP 1", "trainees": [{"id": "T2", "created_at": day.isoformat(), "training_price": "1230"}]},
                {"id": "S3", "training_type": "CHAUFFEUR VTC", "trainees": [{"id": "T3", "created_at": day.isoformat(), "training_price": "1500"}]},
            ],
            "sales_tracking": {"objectives": {"2026": {"annual": 720000, "months": {"10": 60000}}}},
            "billing_lines": [],
        }
        metrics = app._build_sales_tracking_metrics(data, day.year, today=day, include_trainee_details=False)
        for key in ("today_revenue", "week_revenue", "current_month_revenue", "annual_revenue"):
            with self.subTest(key=key):
                self.assertEqual(metrics[key], 3330)
        self.assertEqual(metrics["current_month_remaining"], 56670)
        self.assertEqual(metrics["today_inscriptions"], 3)
        self.assertEqual(metrics["monthly_rows"][9]["revenue"], 3330)
        with mock.patch.object(app, "fetch_cnapsv3_tracking_requests", return_value=([], None)):
            report = app.build_daily_recap_data(data, day)
        self.assertEqual(report["sales"]["revenue"], 3330)
        self.assertEqual(report["month_kpi"]["revenue"], 3330)

        data["sessions"][0]["trainees"][0]["training_price"] = "600,50"
        metrics = app._build_sales_tracking_metrics(data, day.year, today=day, include_trainee_details=False)
        self.assertEqual(metrics["today_revenue"], 3330.5)
        self.assertEqual(metrics["current_month_revenue"], 3330.5)
        self.assertEqual(metrics["current_month_remaining"], 56669.5)


if __name__ == "__main__":
    unittest.main()


def test_tarifs_publics_par_session_et_frais_deja_convenus():
    for course, current, previous in [
        ("A3P", 4250, 4200), ("APS", 1700, 1650), ("DIRIGEANT initial", 4350, 4300),
        ("DIRIGEANT VAE", 3850, 3800), ("VTC", 1500, 1500),
    ]:
        legacy = {"type_formation": course, "date_debut": "09/11/2026", "date_fin": "19/01/2027"}
        training = {"training_type": course, "date_start": "2027-01-19"}
        assert app._session_training_price(legacy) == previous
        assert app._session_training_price(training) == current
        assert app._sales_trainee_price({}, course, course, training) == current
        assert app._sales_trainee_price({"training_price": previous}, course, course, training) == previous
        assert app._session_training_price(dict(training, training_price="0")) == 0
    assert app._session_fee_label({"training_type":"A3P","date_start":"2027-01-19"}) == "4 250 € TTC"


def test_invoice_preview_keeps_the_quoted_ttc_even_at_a_nonzero_vat_rate():
    session = {"training_type": "A3P", "date_start": "2027-01-19"}
    for person, expected, ht in [
        ({"qonto_vat_rate": 20}, 4250, 3541.67),
        ({"qonto_vat_rate": 0}, 4250, 4250),
        ({"training_price": "4200", "qonto_vat_rate": 20}, 4200, 3500),
    ]:
        invoice = app._build_qonto_invoice_preview(session, person)["invoice"]
        assert invoice["amount_ttc"] == expected
        assert invoice["unit_price_ht"] == ht


def test_ssiap_selection_and_individual_vae_session_are_priced_separately():
    session = {"training_type": "SSIAP 1", "date_start": "2027-02-15", "date_end": "2027-02-26",
               "ssiap_pathways": {"sst_dates": ["2027-02-27"]}}
    assert app._session_training_price(session, {"ssiap_pathway": "ssiap_sst"}) == 1230
    assert "980 € TTC sans SST · 1 230 € TTC avec SST" == app._session_fee_label(session)
    assert app._session_training_price({"training_type": "DIRIGEANT VAE", "date_start": "2026-01-01"},
                                       {"edof_registration": {"session_start_date": "2027-02-01"}}) == 3850


def test_admin_sessions_renders_2027_public_price():
    client = app.app.test_client()
    with client.session_transaction() as browser:
        browser["admin_logged_in"], browser["admin_role"] = True, "admin"
    data = {"sessions": [{"id":"session-a3p", "partner_id":app.INTEGRALE_PARTNER_ID, "name":"A3P janvier",
                          "training_type":"A3P", "date_start":"2027-01-19", "date_end":"2027-03-16", "trainees":[]}]}
    with mock.patch.object(app, "load_data", return_value=data), mock.patch.object(app, "_load_wedof_webhooks", return_value=[]):
        response = client.get("/admin/sessions")
    assert response.status_code == 200
    assert "4 250 € TTC" in response.get_data(as_text=True)
