"""Bank series, including a replacement that covers only part of the balance."""
from copy import deepcopy
from datetime import datetime
from unittest.mock import Mock

import pytest

import app as gestion


def series(sid="current", date="2027-02-10", amount="1000.00", **extra):
    return dict(id=sid, direct_debit_mandate_id="mandate", schedule_type="monthly",
                initial_collection_date=date, status="scheduled",
                amount={"value": amount, "currency": "EUR"}, reference="Solde formation") | extra


@pytest.mark.parametrize("calendar,expected", [
    ({"schedule_total_collection_count": "2"}, ["2027-02-10", "2027-03-10"]),
    ({"schedule_end_date": "2027-03-10"}, ["2027-02-10", "2027-03-10"]),
    ({"schedule_end_date": "2027-03-09", "schedule_total_collection_count": 2}, ["2027-02-10"]),
    ({"schedule_total_collection_count": 1, "schedule_end_date": "2027-05-10"}, ["2027-02-10"]),
    ({"schedule_total_collection_count": 1}, ["2027-02-10"]),
    ({"schedule_end_date": "2027-02-10"}, ["2027-02-10"]),
    ({"schedule_total_collection_count": 2, "number_of_collections": 4}, ["2027-02-10", "2027-03-10"]),
    ({"schedule_type": "one_off", "schedule_total_collection_count": 3}, ["2027-02-10"]),
    ({"initial_collection_date": "2028-01-31", "schedule_end_date": "2028-03-31"},
     ["2028-01-31", "2028-02-29", "2028-03-31"]),
    ({"schedule_type": "weekly", "schedule_total_collection_count": 2}, ["2027-02-10", "2027-02-17"]),
    ({"schedule_type": "custom", "schedule_custom_unit": "months", "schedule_custom_interval": 2,
      "schedule_end_date": "2027-04-10"}, ["2027-02-10", "2027-04-10"]),
    ({}, ["2027-02-10"]),  # 3800 / 1000 is not a valid instalment count
])
def test_bank_limits_override_the_invoice(monkeypatch, calendar, expected):
    line = {"amountTTC": 3800}
    monkeypatch.setattr(gestion, "list_qonto_direct_debit_subscriptions",
                        lambda *a, **k: {"items": [series() | calendar]})
    gestion._recover_qonto_installments_for_mandate(line, "mandate")
    assert [row["date"] for row in line["directDebitInstallments"]] == expected


@pytest.fixture
def mixed(monkeypatch):
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 17, 12, tzinfo=tz)

    monkeypatch.setattr(gestion.datetime, "datetime", FixedClock)
    subscriptions = [
        series("previous", "2026-05-10", "475.00", status="canceled", schedule_total_collection_count=8),
        series("january", "2027-01-09", status="canceled", schedule_end_date="2027-02-09"),
        series(schedule_total_collection_count=2, schedule_end_date="2027-03-10",
               schedule_next_collection_date="2027-02-10"),
    ]
    paid = ["2026-05-10", "2026-06-10", "2026-07-10"]
    def collection(sid, date, status, value):
        return dict(id=sid + date, direct_debit_subscription_id=sid, collection_date=date,
                    status=status, amount={"value": value, "currency": "EUR"})
    bank = {"previous": [collection("previous", day, "completed", "475.00") for day in paid],
            "january": [collection("january", "2027-01-09", "canceled", "1000.00")],
            "current": [collection("current", "2027-02-10", "pending", "1000.00")]}
    monkeypatch.setattr(gestion, "_resolve_qonto_direct_debit_mandate_for_line",
                        lambda line: {"status": "active", "id": "mandate"})
    monkeypatch.setattr(gestion, "list_qonto_direct_debit_subscriptions",
                        lambda *a, **k: {"items": deepcopy(subscriptions)})
    monkeypatch.setattr(gestion, "list_qonto_direct_debit_collections",
                        lambda subscription_id, **k: {"items": deepcopy(bank[subscription_id])})
    monkeypatch.setattr(gestion, "_read_debit_statement_dates", lambda *a: None)
    for fn in ("create_qonto_direct_debit_subscription", "ensure_qonto_sepa_installments_for_line",
               "create_qonto_direct_debit_mandate", "_qonto_request"):
        monkeypatch.setattr(gestion, fn, Mock(side_effect=AssertionError(fn)))
    line = dict(id="line", traineeId="trainee", paymentMode="sepa_direct_debit", invoiceStatus="external_generated",
                financingType="PERSONNEL", amountTTC=3800, amount=3800, qonto_mandate_status="active",
                qonto_direct_debit_mandate_id="mandate", paymentPlan={"installments": 7},
                initialDebitSchedule=[{"date": date, "amount": 475} for date in paid],
                initialDebitScheduleVersion=2)
    return line, paid, bank, subscriptions


def test_mixed_payments_survive_repeated_automatic_and_manual_sync(mixed):
    line, paid, _, _ = mixed
    data = {"billing_lines": []}
    for manual in (False, True, False):
        result = gestion._sync_qonto_direct_debit_line(line, create_missing_subscriptions=manual)
        gestion._save_billing_line(data, line)
        line = deepcopy(data["billing_lines"][0])
        rows = line["directDebitInstallments"]
        assert result["recovered_installments"] == 5
        assert [row["date"] for row in rows] == paid + ["2027-02-10", "2027-03-10"]
        assert [row["status"] for row in rows] == ["completed"] * 3 + ["scheduled"] * 2
        assert [row["qonto_direct_debit_collection_id"] for row in rows[:3]] == ["previous"+day for day in paid]
        assert [r["date"] for r in gestion._initial_debit_schedule(line)] == paid
        plan = line["sepa_payment_plan"]
        assert (plan["paid_installments"], plan["total_installments"]) == (3, 5)
        assert (plan["total_paid"], plan["total_remaining"], plan["total_due"]) == (1425, 2000, 3425)
        assert line["paymentStatus"] == "partial"
        assert not result["warning"] and not result["errors"] and not result["schedule_mismatch"]
        assert gestion._mandate_available_cents(line) == 237500
        assert not line["qontoDirectDebitSyncWarning"]
        assert not gestion.ensure_qonto_sepa_installments_for_line.called
        summary = gestion.calculate_trainee_financial_summary(
            {"id": "trainee", "personal_amount": 3800, "cpf_amount": 500}, [line])
        assert (summary["paid_total_cents"], summary["remaining_total_cents"]) == (142500, 237500)
    upcoming, _, _ = gestion._trainee_bank_schedule([line])
    assert [(row["id"], row["remaining_count"], row["remaining_cents"]) for row in upcoming] == [
        ("current", 2, 200000)]


def test_finished_sepa_does_not_settle_the_unpaid_balance(mixed):
    line, _, bank, subscriptions = mixed
    subscriptions[-1]["status"] = "completed"
    bank["current"][0]["status"] = "completed"
    bank["current"].append(dict(bank["current"][0], id="march", collection_date="2027-03-10"))
    gestion._sync_qonto_direct_debit_line(line)
    assert line["paymentStatus"] == "partial"
    assert gestion._mandate_available_cents(line) == 37500
    line["qontoBankTransfers"] = [dict(id="transfer", status="completed", side="credit",
                                      amount_cents=37500, currency="EUR", operation_type="transfer",
                                      paid_at="2026-12-01")]
    gestion._sync_qonto_direct_debit_line(line)
    assert line["paymentStatus"] == "paid"
    assert gestion._mandate_available_cents(line) == 0


def test_shortened_series_discards_projections_but_keeps_historical_collections(mixed):
    line, paid, bank, subscriptions = mixed
    gestion._sync_qonto_direct_debit_line(line)
    subscriptions[0].pop("schedule_total_collection_count")
    bank["previous"] = []
    for day in ("2027-04-10", "2027-05-10"):
        line["directDebitInstallments"].append(dict(line["directDebitInstallments"][-1], date=day, due_date=day))
    gestion._sync_qonto_direct_debit_line(line)
    assert [row["date"] for row in line["directDebitInstallments"]] == paid + ["2027-02-10", "2027-03-10"]
    assert gestion._mandate_available_cents(line) == 237500


def test_bank_count_overrides_stale_local_count_without_cancellations(mixed):
    line, _, _, subscriptions = mixed
    del subscriptions[:2]
    subscriptions[0]["reference"] = "échéance 1/2"
    line["amount"] = line["amountTTC"] = 2000
    result = gestion._sync_qonto_direct_debit_line(line)
    assert line["sepa_payment_plan"]["total_installments"] == 2
    assert not result["warning"]
    assert not gestion.ensure_qonto_sepa_installments_for_line.called


def test_shortfall_against_an_explicit_debit_target_still_warns(mixed):
    line, _, _, _ = mixed
    line["paymentPlan"]["debitAmount"] = 3800
    assert gestion._sync_qonto_direct_debit_line(line)["schedule_mismatch"]


def test_real_overcommitment_remains_a_warning(mixed):
    line, _, _, _ = mixed
    line["qontoBankTransfers"] = [dict(id="wire", status="completed", side="credit",
                                      amount_cents=50000, currency="EUR", operation_type="transfer",
                                      paid_at="2026-12-01")]
    assert gestion._sync_qonto_direct_debit_line(line)["schedule_mismatch"]
    line["qontoBankTransfers"] = []
    line["amount"] = line["amountTTC"] = 3000
    result = gestion._sync_qonto_direct_debit_line(line)
    assert result["schedule_mismatch"] and result["warning"]
    assert not gestion.ensure_qonto_sepa_installments_for_line.called
