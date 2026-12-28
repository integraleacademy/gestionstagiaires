import copy
import datetime
import unittest

import app


def sale(key, stamp, price, **fields):
    return {"id": key, "created_at": stamp, "training_price": price, **fields}


def metrics(data, today, year=None):
    day = datetime.date.fromisoformat(today)
    return app._build_sales_tracking_metrics(
        data, year or day.year, today=day, include_trainee_details=False,
    )


class SalesYearComparisonTests(unittest.TestCase):
    def setUp(self):
        self.people = []
        self.data = {
            "sessions": [{"id": "session", "training_type": "APS", "trainees": self.people}],
            "sales_tracking": {"objectives": {
                "2026": {"annual": 720000, "months": {"12": 60000}},
                "2027": {"annual": 900000, "months": {str(i): 75000 for i in range(1, 13)}},
            }},
        }

    def test_january_first_starts_empty_even_if_friday_and_yesterday_has_sales(self):
        self.people.append(sale("dec", "2026-12-31T22:59:59Z", 1650))
        original = copy.deepcopy(self.data)
        report = metrics(self.data, "2027-01-01")
        for period in ("annual", "current_month", "week", "today"):
            self.assertEqual(report[period + "_revenue"], 0)
            self.assertEqual(report[period + "_inscriptions"], 0)
        self.assertEqual(report["week_start_iso"], "2027-01-01")
        self.assertEqual(report["yesterday_revenue"], 1650)
        self.assertEqual(report["annual_comparison"]["full_revenue"], 1650)
        self.assertIsNone(report["annual_comparison"]["percent"])
        self.assertEqual(report["annual_objective"], 900000)
        self.assertEqual([row["objective"] for row in report["monthly_rows"]], [75000] * 12)
        self.assertEqual(report["current_month_remaining"], 75000)
        self.assertEqual(report["sales_count"], 0)
        self.assertEqual(self.data, original)

    def test_midnight_in_paris_and_history(self):
        self.people.extend([
            sale("dec", "2026-12-31T22:59:59Z", 1650),
            sale("jan", "2026-12-31T23:00:00Z", 1700),
        ])
        report = metrics(self.data, "2027-01-01")
        for period in ("annual", "current_month", "week", "today"):
            self.assertEqual(report[period + "_revenue"], 1700)
        self.assertEqual(report["sales_count"], 1)
        self.assertNotIn("|dec|", report["sales_signature"])
        archive = metrics(self.data, "2027-01-01", 2026)
        self.assertEqual(archive["annual_revenue"], 1650)
        self.assertEqual(archive["annual_objective"], 720000)

    def test_same_day_cutoff_and_full_prior_year_use_the_same_sales_rules(self):
        prior = sale("feb", "2026-02-15", 200, sales_tracking_amount="210,50")
        self.people.extend([
            sale("jan", "2026-01-10", 100), prior, dict(prior),
            sale("later", "2026-02-16", 350), sale("mar", "2026-03-01", 200),
            sale("cancel", "2026-02-09", 2000, registration_cancelled=True),
            sale("excluded", "2026-02-10", 2000, exclude_from_sales_tracking=True),
            sale("current", "2027-02-15", 421),
            sale("future", "2027-02-16", 300),
        ])
        report = metrics(self.data, "2027-02-15")
        annual = report["annual_comparison"]
        self.assertEqual(annual["through"], "2026-02-15")
        self.assertEqual((annual["revenue"], annual["inscriptions"]), (310.5, 2))
        self.assertEqual((annual["full_revenue"], annual["full_inscriptions"]), (860.5, 4))
        self.assertEqual(annual["delta"], 110.5)
        jan, feb, mar = [row["comparison"] for row in report["monthly_rows"][:3]]
        self.assertEqual(jan["percent"], -100)
        self.assertEqual(feb["revenue"], 210.5)
        self.assertEqual(feb["full_revenue"], 560.5)
        self.assertEqual(feb["percent"], 100)
        self.assertEqual(mar["revenue"], 200)
        self.assertIsNone(mar["delta"])
        self.assertIsNone(mar["percent"])

    def test_next_year_preview_shows_only_existing_reference_sales(self):
        self.people.extend([sale("existing", "2026-02-12", 200), sale("next", "2027-01-03", 150)])
        report = metrics(self.data, "2026-12-28", 2027)
        self.assertEqual(report["annual_revenue"], 0)
        self.assertEqual(report["annual_comparison"]["revenue"], 200)
        self.assertIsNone(report["annual_comparison"]["delta"])
        self.assertTrue(all(row["comparison"]["delta"] is None for row in report["monthly_rows"]))

    def test_leap_day_and_vae_diploma_date(self):
        self.data["sessions"].append({
            "id": "vae", "training_type": "DIRIGEANT VAE",
            "trainees": [sale("vae1", "2026-10-10", 3800, vae_status="certified",
                              vae_action_dates={"diplome_obtenu": "28/02/2027"})],
        })
        self.people.append(sale("march", "2027-03-01", 450))
        report = metrics(self.data, "2028-02-29")
        self.assertEqual(report["annual_comparison"]["through"], "2027-02-28")
        self.assertEqual(report["annual_comparison"]["revenue"], 3800)
        self.assertEqual(report["annual_comparison"]["full_revenue"], 4250)
