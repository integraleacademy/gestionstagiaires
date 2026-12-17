"""Allocate one financing to independently addressable Qonto invoices."""
from decimal import Decimal, ROUND_HALF_UP


# Only the billing recipient is shared. Invoices, payments and schedules belong
# to their own part, even when two invoices have exactly the same amount.
RECIPIENT_FIELDS = (
    "financeurName", "clientName", "companyName", "clientEmail", "clientAddress",
    "clientZipCode", "clientCity", "siret", "invoiceNotes",
)


def line_id(base_id, index):
    return base_id if index == 1 else f"{base_id}_p{index}"


def stored_financings(existing):
    """Keep issued parts visible if the financing on the trainee is later removed."""
    by_trainee = {}
    for row in existing.values():
        # A complement can be the first numbered part stored for a financing.
        # The original whole invoice keeps its original record and ID.
        if not isinstance(row, dict) or row.get("invoicePartIndex") not in (1, 2):
            continue
        if not (row.get("invoicePartCents") or row.get("reservedInvoicePartCents")):
            continue
        key = (str(row.get("sessionId")), str(row.get("traineeId")))
        source = (row["financingType"], str(row["financingRef"]))
        by_trainee.setdefault(key, {}).setdefault(source, {
            "type": row["financingType"], "ref": row["financingRef"],
            "label": row.get("financeurName") or row["financingType"], "amount": 0,
        })
    return {key: list(entries.values()) for key, entries in by_trainee.items()}


def _personal_invoice_cents(row):
    """Use only the linked document's gross total, never receipts or the edited amount."""
    cents = row.get("qonto_total_amount_cents")
    if cents is None:
        cents = row.get("qontoTotalAmountCents")
    if isinstance(cents, str) and cents.isdecimal():
        cents = int(cents)
    if not row.get("qontoInvoiceId") or type(cents) is not int or cents <= 0:
        return 0
    return cents


def _can_supplement(financing, row):
    status = str(row.get("invoiceStatus") or "").strip().lower()
    remote = str(row.get("qonto_status") or row.get("qontoStatus") or "").strip().lower()
    issued = {"finalized", "generated", "sent", "unpaid", "partially_paid", "paid"}
    return (
        status in issued and remote not in {"canceled", "cancelled", "deleted", "control", "voided"}
        and (remote != "draft" or row.get("finalizedAt"))
        and not financing.get("fundingReview") and not row.get("generationInProgress")
        and not row.get("creditNoteStatus") and not row.get("qontoCreditNoteId")
        and not row.get("cancelledAt") and row.get("paymentStatus") != "control"
    )


def sources(financing, base_id, existing, total_cents):
    remaining = total_cents
    recipient = {}
    index = 1
    first = existing.get(base_id) or {}
    if not (first.get("invoicePartCents") or first.get("reservedInvoicePartCents")):
        issued = _personal_invoice_cents(first) if financing.get("type") == "PERSONNEL" else 0
        second = existing.get(line_id(base_id, 2)) or {}
        has_parts = second.get("invoicePartCents") or second.get("reservedInvoicePartCents")
        eligible = issued and _can_supplement(financing, first)
        if not issued or (not has_parts and (not eligible or issued >= total_cents)):
            yield financing, base_id, first
            return
        # An invoice for the former full share was never marked as a partial
        # invoice. Project its actual amount without converting the original.
        yield {**financing, "amount": issued / 100, "fundingTotalCents": total_cents}, base_id, first
        remaining = total_cents - issued if eligible else 0
        recipient = {k: first[k] for k in RECIPIENT_FIELDS if first.get(k)}
        financing = {**financing, "supplementOf": first.get("qontoInvoiceNumber") or ""}
        index = 2
    while True:
        key = line_id(base_id, index)
        stored = existing.get(key) or {}
        fixed = stored.get("invoicePartCents")
        reserved = stored.get("reservedInvoicePartCents")
        amount = fixed or reserved or remaining
        if amount <= 0:
            return
        yield {
            **financing, "amount": amount / 100, "invoicePartIndex": index,
            "fundingTotalCents": total_cents,
        }, key, {**recipient, **stored}
        if not fixed:
            return
        remaining -= fixed
        recipient.update({k: stored[k] for k in RECIPIENT_FIELDS if stored.get(k)})
        index += 1


def selected_cents(choice, available, fixed):
    expected = choice.get("expectedAmountCents", available)
    if type(expected) is not int or expected != available:
        raise ValueError("Le montant disponible a changé. Rechargez la facturation avant de poursuivre.")
    amount = choice.get("invoiceAmountCents", available)
    if type(amount) is not int or amount <= 0 or amount > available:
        raise ValueError("Le montant de la facture doit être positif, au centime près, et inférieur ou égal au solde à facturer.")
    if fixed and amount != fixed:
        raise ValueError("Cette part a déjà été réservée pour une facture de ce montant.")
    return amount


def net_amount(gross_cents, vat_rate):
    value = Decimal(gross_cents) / (Decimal(100) + Decimal(str(vat_rate or 0)))
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def unit_price(gross_cents, vat_rate):
    """Use additional unit-price precision only when rounding HT would change TTC."""
    net = net_amount(gross_cents, vat_rate)
    factor = Decimal(100) + Decimal(str(vat_rate or 0))
    if (net * factor).quantize(Decimal(1), rounding=ROUND_HALF_UP) != gross_cents:
        net = (Decimal(gross_cents) / factor).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    return format(net, "f")
