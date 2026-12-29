"""Existing schedules, read-only projections and local repairs. No bank calls."""
from copy import deepcopy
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
