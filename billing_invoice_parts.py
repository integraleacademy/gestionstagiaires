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
        if not isinstance(row, dict) or row.get("invoicePartIndex") != 1:
            continue
        if not (row.get("invoicePartCents") or row.get("reservedInvoicePartCents")):
            continue
        key = (str(row.get("sessionId")), str(row.get("traineeId")))
        by_trainee.setdefault(key, []).append({
            "type": row["financingType"], "ref": row["financingRef"],
            "label": row.get("financeurName") or row["financingType"], "amount": 0,
        })
    return by_trainee


def sources(financing, base_id, existing, total_cents):
    remaining = total_cents
    recipient = {}
    index = 1
    while True:
        key = line_id(base_id, index)
        stored = existing.get(key) or {}
        fixed = stored.get("invoicePartCents")
        reserved = stored.get("reservedInvoicePartCents")
        if index == 1 and not (fixed or reserved):
            yield financing, key, stored
            return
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
