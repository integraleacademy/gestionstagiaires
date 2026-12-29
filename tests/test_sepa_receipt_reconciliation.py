"""Existing schedules, read-only projections and local repairs. No bank calls."""
from copy import deepcopy
from datetime import date, datetime
from unittest.mock import Mock

import pytest

import app


def due(day, *, sid="subscription", cid="", status="completed", amount=380, slot=1):
    return dict(date=day, due_date=day, amount=amount, status=status,
                index=slot, schedule_index=slot, reference=f"TEST - échéance {slot}/1",
                qonto_direct_debit_subscription_id=sid, qonto_direct_debit_collection_id=cid)


def dossier(rows, total=380, **trainee_changes):
    trainee = dict(id="T", last_name="Exemple", training_price=total+3620, personal_amount=total, cpf_amount=3620, **trainee_changes)
    session = dict(id="S", training_type="A3P", date_start="2026-11-10",
                   date_end="2027-01-14", trainees=[trainee])
    line = dict(id=app._billing_line_id("S", "T", "PERSONNEL", "legacy"),
                sessionId="S", traineeId="T", financingType="PERSONNEL", financingRef="legacy",
                qontoInvoiceId="invoice", qontoInvoiceNumber="TEST", invoiceStatus="sent",
                paymentMode="sepa_direct_debit", qonto_direct_debit_mandate_id="mandate",
                qonto_mandate_status="active", paymentPlan={"installments": 1},
                initialDebitSchedule=[{"date": "2026-08-13", "amount": total}], initialDebitScheduleVersion=2,
                amountTTC=total, amount=total, qonto_total_amount_cents=total*100, qonto_amount_paid_cents=0,
                sepa_payment_plan={"installments": rows}, directDebitInstallments=deepcopy(rows))
    return trainee, line, dict(sessions=[session], billing_lines=[line])


def test_rebuild_existing_invoice_and_both_aliases_only_once(monkeypatch):
    trainee, original, data = dossier([due("2026-08-13"), due("2026-08-14", cid="collection")])
    before = deepcopy(data)
    saved = Mock()
    monkeypatch.setattr(app, "save_data", saved)
    monkeypatch.setattr(app, "_qonto_request", Mock(side_effect=AssertionError("network")))
    direct = app.calculate_trainee_financial_summary(trainee, [original])
    assert direct["paid_total_cents"] == 38000
    lines = app._billing_lines(data)
    assert data == before
    for _ in range(2):
        app._repair_logged_qonto_rejection_retries(data, lines)
        lines = app._billing_lines(data)
        personal = next(line for line in lines if line["financingType"] == "PERSONNEL")
        inv = personal["qonto_invoice"]
        assert (inv["payment_status"], inv["paid_amount_cents"], inv["remaining_amount_cents"]) == ("paid", 38000, 0)
        assert personal["initialDebitSchedule"] == original["initialDebitSchedule"]
        assert personal["sepa_payment_plan"]["total_paid"] == 380
        assert personal["sepa_payment_plan"]["total_installments"] == 1
        assert personal["qontoCollectedAmountCents"] == 38000
        assert len(app._effective_sepa_installments(personal)) == 1
        assert personal["directDebitInstallments"][0]["qonto_projection_only"]
        summary = app.calculate_trainee_financial_summary(trainee, lines)
        assert (summary["payment_percentage"], summary["remaining_total_cents"]) == (100, 0)
        assert summary["planned_total_cents"] == 38000
    saved.assert_called_once()
    stored = data["billing_lines"][0]
    assert stored["qonto_amount_paid_cents"] == 38000
    assert stored["directDebitInstallments"] == stored["sepa_payment_plan"]["installments"]
    app._qonto_request.assert_not_called()


@pytest.mark.parametrize("state", ["returned", "refunded", "failed", "rejected", "declined"])
def test_failed_or_reversed_collection_never_leaves_a_paid_calendar_copy(state):
    _, line, _ = dossier([due("2026-08-13"), due("2026-08-14", cid="C", status=state)])
    app._sync_sepa_aliases(line)
    assert not app._paid_sepa_collections(line)
    assert app._reconciled_qonto_paid_cents(line, 38000) == 0
    assert line["sepa_payment_plan"]["paid_installments"] == 0
    assert app._effective_sepa_installments(line)[0]["status"] == state


def test_identified_second_debit_replaces_marker_without_hiding_overpayment():
    _, line, _ = dossier([due("2026-08-13"), due("2026-08-14", cid="C")])
    app._sync_sepa_aliases(line)
    first = line["directDebitInstallments"][0]
    first["qonto_direct_debit_collection_id"] = "D"
    app._sync_sepa_aliases(line)
    assert "qonto_projection_only" not in first
    assert app._reconciled_qonto_paid_cents(line, 0) == 76000
    assert app._validate_qonto_paid_cents(38000, 76000) == (0, False)


def test_same_amount_on_other_subscription_or_another_month_is_independent():
    rows = [due("2026-08-14", cid="C"), due("2026-08-13", sid="other"),
            due("2026-09-14", slot=2)]
    _, line, _ = dossier(rows)
    assert app._reconciled_qonto_paid_cents(line, 0) == 114000


def test_reimport_one_off_after_bank_date_shift_is_idempotent(monkeypatch):
    _, line, _ = dossier([due("2026-08-14", cid="C")])
    subscription = dict(id="subscription", direct_debit_mandate_id="mandate", status="completed",
                        amount={"value": "380.00"}, initial_collection_date="2026-08-13",
                        schedule_type="one_off", reference="TEST - échéance 1/1")
    monkeypatch.setattr(app, "list_qonto_direct_debit_subscriptions", lambda *a, **k: {"items": [subscription]})
    for _ in range(3):
        app._recover_qonto_installments_for_mandate(line, "mandate")
        assert app._reconciled_qonto_paid_cents(line, 0) == 38000
        assert line["sepa_payment_plan"]["total_paid"] == 380
        assert len(app._effective_sepa_installments(line)) == 1


def test_finished_series_does_not_make_uncollected_months_paid(monkeypatch):
    _, line, _ = dossier([due("2026-08-14", cid="C")])
    subscription = dict(id="subscription", direct_debit_mandate_id="mandate", status="completed",
                        amount={"value": "380.00"}, initial_collection_date="2026-08-14",
                        schedule_type="monthly", schedule_total_collection_count=3)
    monkeypatch.setattr(app, "list_qonto_direct_debit_subscriptions", lambda *a, **k: {"items": [subscription]})
    app._recover_qonto_installments_for_mandate(line, "mandate")
    assert [r["status"] for r in line["directDebitInstallments"]] == ["completed", "scheduled", "scheduled"]
    assert app._bank_line_paid_cents(line) == 38000


@pytest.fixture
def shifted_series(monkeypatch):
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 29, 12, tzinfo=tz)

    monkeypatch.setattr(app.datetime, "datetime", FixedClock)
    _, line, _ = dossier([], total=980)
    days = ("2026-10-24", "2026-11-24", "2026-12-24", "2027-01-24", "2027-02-24")
    line["initialDebitSchedule"] = [dict(date=day, amount=196) for day in days]
    line["paymentPlan"] = dict(installments=5, schedule=deepcopy(line["initialDebitSchedule"]))
    sub = dict(id="series", direct_debit_mandate_id="mandate", status="completed",
               schedule_type="monthly", initial_collection_date=days[0],
               schedule_total_collection_count=5, reference="TEST - échéance 1/5",
               amount={"value": "196.00", "currency": "EUR"})
    # The first collection is presented ten days after its contractual date.
    bank = [dict(id=cid, direct_debit_subscription_id="series", collection_date=day,
                 amount={"value": "196.00", "currency": "EUR"}, status="completed")
            for cid, day in (("shifted", "2026-11-03"), ("nov", days[1]), ("dec", days[2]))]
    monkeypatch.setattr(app, "_resolve_qonto_direct_debit_mandate_for_line",
                        lambda line: {"status": "active", "id": "mandate"})
    monkeypatch.setattr(app, "list_qonto_direct_debit_subscriptions",
                        lambda *a, **k: {"items": [deepcopy(sub)]})
    monkeypatch.setattr(app, "list_qonto_direct_debit_collections",
                        lambda subscription_id, **k: {"items": deepcopy(bank) if subscription_id == "series" else []})
    for fn in ("_qonto_request", "ensure_qonto_sepa_installments_for_line", "create_qonto_direct_debit_subscription"):
        monkeypatch.setattr(app, fn, Mock(side_effect=AssertionError(fn)))
    yield line, bank
    app._qonto_request.assert_not_called()
    app.ensure_qonto_sepa_installments_for_line.assert_not_called()
    app.create_qonto_direct_debit_subscription.assert_not_called()


def test_shifted_collection_on_completed_series_survives_three_syncs(shifted_series):
    line, bank = shifted_series
    for _ in range(3):
        result = app._sync_qonto_direct_debit_line(line, create_missing_subscriptions=False)
        assert not result["errors"]
        paid = app._paid_sepa_collections(line)
        assert sorted(row["qonto_direct_debit_collection_id"] for row in paid) == ["dec", "nov", "shifted"]
        assert app._bank_line_paid_cents(line) == 58800
        assert line["sepa_payment_plan"]["total_paid"] == 588
        assert app._next_direct_debit_date(line, today=date(2026, 12, 29)) is None
        assert line["initialDebitSchedule"][0]["date"] == "2026-10-24"
        bank.reverse()


def test_two_plausible_shifted_ids_require_review_instead_of_guessing(shifted_series):
    line, bank = shifted_series
    bank.append(dict(bank[0], id="also-shifted"))
    for _ in range(2):
        result = app._sync_qonto_direct_debit_line(line, create_missing_subscriptions=False)
        assert result["warning"] and line["qontoDirectDebitSyncWarning"]
        ids = {row.get("qonto_direct_debit_collection_id") for row in line["directDebitInstallments"]}
        assert ids.isdisjoint({"shifted", "also-shifted"})
        assert app._bank_line_paid_cents(line) == 39200
        assert app._next_direct_debit_date(line, today=date(2026, 12, 29)) is None
        bank.reverse()


def test_mixed_cash_does_not_change_qonto_or_get_added_twice():
    trainee, _, data = dossier([due("2026-10-17", cid="D", amount=300)], total=902,
                               cash_payment_enabled=True, cash_payment_amount=602,
                               cash_payment_installments=[{"amount": 300}, {"amount": 302}])
    lines = app._billing_lines(data)
    line = next(row for row in lines if row["financingType"] == "PERSONNEL")
    assert line["cashAppliedCents"] == 60200
    assert line["qonto_invoice"]["paid_amount_cents"] == 30000
    summary = app.calculate_trainee_financial_summary(trainee, lines)
    assert summary["paid_total_cents"] == 90200
    report = app._session_financial_report(data, data["sessions"][0], session_lines=lines, include_cpf=False)
    assert report["totals"]["paid"] == 902
    for changed in ({"invoiceStatus": "cancelled"}, {"invoicePartIndex": 2}, {"fundingConflict": True},
                    {"registrationCancelled": True}, {"amount": 902, "financingType": "AUTRE"}):
        candidate = line.copy() | changed
        del candidate["cashAppliedCents"]
        app._annotate_cash_display(trainee, [candidate])
        assert "cashAppliedCents" not in candidate


def test_rebuild_old_recurring_import_needs_individual_payment_evidence(monkeypatch):
    rows = [dict(due(day, slot=n, cid="paid" if n == 1 else ""), qonto_subscription_occurrence=n,
                 qonto_subscription_status="completed")
            for n, day in enumerate(["2026-10-24", "2026-11-24", "2026-12-24"], 1)]
    _, original, data = dossier(rows, total=1140)
    saved = Mock()
    monkeypatch.setattr(app, "save_data", saved)
    assert app._reconciled_qonto_paid_cents(original, 114000) == 38000
    for _ in range(2):
        lines = app._billing_lines(data)
        app._repair_logged_qonto_rejection_retries(data, lines)
        stored = data["billing_lines"][0]
        assert stored["qonto_amount_paid_cents"] == 38000
        assert [row["status"] for row in stored["directDebitInstallments"]] == ["completed", "scheduled", "scheduled"]
    saved.assert_called_once()


def test_rebased_installments_after_cancellations_keep_five_slots_and_one_return(monkeypatch):
    def item(index, day, sid, cid, status, slot):
        return dict(due(day, sid=sid, cid=cid, status=status, amount=196, slot=index),
                    reference=f"TEST - échéance {slot}/5", schedule_total=8,
                    qonto_subscription_occurrence=1)
    rows = [item(1, "2026-10-24", "A", "", "completed", 1),
            item(2, "2026-10-24", "B", "", "completed", 1),
            item(3, "2026-11-03", "B", "ret", "returned", 1),
            item(4, "2026-11-03", "A", "ok", "completed", 1),
            item(5, "2026-11-24", "C", "nov", "completed", 2),
            item(6, "2026-12-24", "D", "dec", "completed", 3),
            item(7, "2027-01-24", "E", "", "scheduled", 4),
            item(8, "2027-02-24", "F", "", "scheduled", 5)]
    _, original, data = dossier(rows, total=980)
    original.update(paymentPlan={"installments": 8}, qonto_amount_paid_cents=98000, invoiceStatus="paid")
    saved = Mock()
    monkeypatch.setattr(app, "save_data", saved)
    for _ in range(3):
        lines = app._billing_lines(data)
        app._repair_logged_qonto_rejection_retries(data, lines)
        stored = data["billing_lines"][0]
        assert stored["qonto_amount_paid_cents"] == 58800
        assert stored["qonto_remaining_amount_cents"] == 39200
        assert stored["invoiceStatus"] != "paid"
        plan = stored["sepa_payment_plan"]
        assert (plan["total_installments"], plan["paid_installments"], plan["total_due"]) == (5, 3, 980)
        assert [x["index"] for x in plan["installments"]] == list(range(1,9))
        assert plan["installments"][2]["status"] == "returned"
        assert app._next_direct_debit_date(stored, today=date(2026, 12, 29)) == "2027-01-24"
    saved.assert_called_once()


def test_reference_does_not_override_distinct_recurring_occurrences():
    rows = [dict(due("2026-08-13"), qonto_subscription_occurrence=1),
            dict(due("2026-08-14", cid="C"), qonto_subscription_occurrence=2)]
    assert not app._sepa_projection_ids(rows)


def test_off_list_schedule_recalculated_without_reactivating_archived_record(monkeypatch):
    _, original, data = dossier([due("2026-08-13"), due("2026-08-14", cid="collection")])
    old = deepcopy(original)
    old.update(id="archived", traineeId="prior", sessionId="older", registrationCancelled=True)
    data["billing_lines"].append(old)
    before = deepcopy(data)
    monkeypatch.setattr(app, "_qonto_request", Mock(side_effect=AssertionError("network")))
    assert app._sepa_recalculation_counts(data, app._billing_lines(data)) == (1, 1, 1, 1, 1, 0)
    assert data == before
    app._qonto_request.assert_not_called()
