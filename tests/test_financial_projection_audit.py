"""Accounting projections only. All invoice identifiers are synthetic."""
from copy import deepcopy

import pytest

import app

PERSON = dict(id="T", personal_amount=1700, training_price=1700)
SESSION = dict(id="S", trainees=[PERSON])


def invoice(**extra):
    return {**dict(traineeId="T", financingType="PERSONNEL", qontoInvoiceId="invoice-A",
                   invoiceStatus="sent", qontoTotalAmountCents=170000, qontoAmountPaidCents=60000,
                   amount=1700), **extra}


def amounts(lines):
    before = deepcopy(lines)
    summary = app.calculate_trainee_financial_summary(PERSON, lines)
    report = app._session_financial_report({}, SESSION, session_lines=lines, include_cpf=False)
    assert before == lines
    assert report["totals"]["paid"] == summary["paid_total_cents"] / 100
    return summary


@pytest.mark.parametrize("extra", [
    {"invoiceStatus": "draft"},
    {"invoiceStatus": "", "qontoInvoiceId": "", "qontoDraftId": "draft-B"},
    {"invoiceStatus": "", "qonto_status": "draft"},
])
def test_unissued_drafts_never_complete_invoicing(extra):
    s = amounts([invoice(qontoAmountPaidCents=0, **extra)])
    assert s["invoiced_total_cents"] == s["invoicing_percentage"] == 0
    assert s["by_financer"]["PERSONNEL"]["invoiced_amount_cents"] == 0
    assert s["remaining_total_cents"] == 170000


def test_a_separate_receipt_does_not_finalize_a_draft():
    s = amounts([invoice(invoiceStatus="draft")])
    assert (s["invoiced_total_cents"], s["paid_total_cents"]) == (0, 60000)


def test_identical_bank_invoice_is_only_counted_once():
    s = amounts([invoice(id="one"), invoice(id="two")])
    assert (s["invoiced_total_cents"], s["paid_total_cents"], s["remaining_total_cents"]) == (170000, 60000, 110000)


def test_distinct_equal_parts_and_finalized_draft_keep_their_own_amounts():
    parts = [invoice(amount=850, qontoTotalAmountCents=85000, qontoInvoiceId=key,
                     qontoDraftId=key, invoiceStatus="finalized") for key in ("A", "B")]
    s = amounts(parts)
    assert (s["invoiced_total_cents"], s["paid_total_cents"]) == (170000, 120000)


@pytest.mark.parametrize("status", ["canceled", "cancelled", "deleted"])
def test_removed_invoice_never_adds_old_receipts_to_session_totals(status):
    s = amounts([invoice(invoiceStatus=status)])
    assert (s["invoiced_total_cents"], s["paid_total_cents"]) == (0, 0)


def test_local_cash_and_external_invoices_are_not_deduplicated_by_amount():
    row = dict(traineeId="T", amount=850, invoiceStatus="external_generated", amountPaid=100)
    s = amounts([row.copy(), row.copy()])
    assert (s["invoiced_total_cents"], s["paid_total_cents"]) == (170000, 20000)


@pytest.mark.parametrize("price,expected", [(0, "0"), ("0", "0"), ("", "1700"), (None, "1700")])
def test_free_course_and_missing_price_are_distinct(monkeypatch, price, expected):
    import re
    trainee = dict(PERSON, last_name="Exemple", training_price=price)
    course = dict(SESSION, training_type="APS", date_start="2027-01-04", date_end="2027-02-05",
                  trainees=[trainee])
    monkeypatch.setattr(app, "load_data", lambda *args, **kwargs: {"sessions": [course]})
    client = app.app.test_client()
    with client.session_transaction() as auth:
        auth.update(admin_logged_in=True, admin_role="admin")
    r = client.get("/admin/sessions/S/stagiaires/T")
    assert r.status_code == 200
    field = re.search('id="trainingPrice"[^>]*value="([^"]*)"', r.get_data(as_text=True))
    assert field and float(field[1]) == float(expected)
