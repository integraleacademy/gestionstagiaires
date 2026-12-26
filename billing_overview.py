"""Read-only billing projection. All amounts are integer euro cents.

A registration can have several payers and invoice parts. A payment schedule,
a WEDOF reference and a Chorus deposit are not additional invoices.
"""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from time import monotonic
from zoneinfo import ZoneInfo

import msgspec
from flask import abort, jsonify, request, send_file, session


class BillingSource(msgspec.Struct):
    sessions: list
    partners: list = []
    users: list = []
    billing_lines: list = []
    wedof_links: list = []
    qonto_background_sync_status: dict = {}


_decoder = msgspec.json.Decoder(BillingSource)

PARIS = ZoneInfo("Europe/Paris")
CANCELLED = {"cancelled", "canceled", "deleted", "void", "voided"}
CONFIRMED = {"scheduled", "pending", "processing", "in_progress", "on_hold", "active"}
ISSUED = {"sent", "finalized", "paid", "partially_paid", "unpaid", "overdue", "external_generated"}
CHORUS = {"to_deposit": "À déposer", "deposited": "Déposée", "rejected": "Rejetée", "redeposited": "Redéposée"}


def day(value):
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return ""


def invoice_dates(line, invoice):
    for remote, field in (("issue_date", "invoiceIssueDate"), ("due_date", "invoiceDueDate")):
        value = day(invoice.get(remote))
        if value:
            line[field] = value


def old(value, now):
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        stamp = stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
        return now - stamp > timedelta(hours=24)
    except ValueError:
        return True


def registration(line):
    return str(line.get("sessionId") or ""), str(line.get("traineeId") or "")


def qid(line):
    return str(line.get("qontoInvoiceId") or line.get("qontoDraftId") or "").strip()


def number(line):
    return str(line.get("qontoInvoiceNumber") or "").strip()


def pick(obj, fields):
    return {key: obj[key] for key in fields.split() if obj.get(key) is not None}


def debit_lines(host, lines):
    result = []
    for line in lines:
        if not (line.get("directDebitInstallments") or "sepa" in str(line.get("paymentMode") or "")):
            continue
        row = pick(line, """id traineeId sessionId traineeFirstName traineeLastName formationName
            financeurName financingType paymentMode mandateStatus qonto_mandate_status qonto_mandate_signed_at
            qonto_direct_debit_mandate_id qonto_mandate_rum qonto_direct_debit_subscription_id
            qontoInvoiceId qontoDraftId qontoInvoiceNumber invoiceGeneratedAt updatedAt createdAt
            qontoDirectDebitSyncWarning qontoDuplicateDebitWarning debitRejectionReview invoiceStatus
            registrationCancelled paymentStatus qontoPaymentGlobalStatus paidAt sentAt amountTTC amount""")
        row["paymentPlan"] = pick(line.get("paymentPlan") or {}, "installments count installmentsCount")
        row["directDebitInstallments"] = [pick(it, """index schedule_index date due_date amount status
            qonto_direct_debit_subscription_id qonto_direct_debit_collection_id reference created_at updated_at
            excluded_from_schedule_totals tracking_removed_at is_rejection_retry rejection_treated
            rejection_treated_at tracking_pending_qonto qonto_original_due_date qonto_original_amount
            failureReason rejectReason status_reason qonto_collection_status_raw qonto_subscription_status""")
            for it in line.get("directDebitInstallments") or []]
        effective = {id(it) for it in host._effective_sepa_installments(line)}
        returned = host._qonto_returned_collections(line)
        for compact, it in zip(row["directDebitInstallments"], line.get("directDebitInstallments") or []):
            compact["effective"] = id(it) in effective
            if it.get("qonto_direct_debit_collection_id") in returned:
                compact.update(status="returned", qonto_collection_status_raw="returned")
        result.append(row)
    return result


def with_cpf(host, data, lines):
    rows = {line["id"]: dict(line) for line in lines}
    # WEDOF-only documents can only replace an unissued line for the same
    # enrolment. Never rescan other invoices (including their audit logs).
    unissued = defaultdict(list)
    for line in rows.values():
        if line.get("invoiceStatus") == "not_invoiced" and not qid(line) and not number(line):
            unissued[registration(line)].append(line["id"])
    for ref in host._cpf_wedof_invoice_lines(data, lines):
        if ref["id"] in rows:
            rows[ref["id"]].update(ref)
            continue
        candidates = [i for i in unissued.get(registration(ref), ()) if i in rows
                      and not qid(rows[i]) and not number(rows[i]) and host.is_cpf_billing_context(rows[i])]
        if len(candidates) == 1:
            del rows[candidates[0]]
        rows[ref["id"]] = ref
    return list(rows.values())


def attach_chorus(host, lines):
    """The normal Chorus listing binds records on read. Here the join is in memory only."""
    path = Path(host.PERSIST_DIR) / "chorus.sqlite3"
    if not host.billing_chorus.available(host) or not path.is_file():
        return ""
    index = {qid(line): line for line in lines if qid(line)}
    ids = {line["id"]: line for line in lines}
    numbers = defaultdict(list)
    for line in lines:
        if number(line):
            numbers[number(line).casefold()].append(line)
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            records = [(key, lid, bank_id, json.loads(payload))
                       for key, lid, bank_id, payload in db.execute(
                           "SELECT id,line_id,qid,details FROM tracking WHERE enabled=1")]
        for key, lid, bank_id, details in records:
            state, stamp = host.billing_chorus.chorus_status(details)
            line = index.get(bank_id) if bank_id else ids.get(lid)
            ref = str(details.get("number") or "").strip()
            matches = numbers.get(ref.casefold(), [])
            if line is None and not bank_id and len(matches) == 1:
                line = matches[0]
            if line is None:
                # Unattached documents remain visible. Never infer payment from a deposit.
                line = dict(id="chorus-" + key, separate=True, sessionId=details.get("sessionId"),
                            traineeId=details.get("traineeId"), traineeLastName=details.get("trainee"),
                            formationName=details.get("training"), financingType=details.get("financing") or "AUTRE",
                            clientName=details.get("recipient"), qontoInvoiceId=bank_id, qontoInvoiceNumber=ref,
                            invoiceIssueDate=details.get("issued"), invoiceDueDate=details.get("due"),
                            invoiceStatus=details.get("state") or "control", paymentStatus=details.get("payment"),
                            qontoLastSyncedAt=details.get("synced"), qonto_total_amount_cents=details.get("total"),
                            qonto_amount_paid_cents=details.get("paid"))
                lines.append(line)
            line.update(chorus=state, chorusDate=day(stamp), chorusKey=key, chorusSynced=details.get("synced"))
            if details.get("state") == "pending":
                line["pendingChorus"] = True
    except (sqlite3.Error, OSError, TypeError, ValueError, AttributeError):
        return "Lecture Chorus Pro incomplète. Vérifiez le registre avant toute émission."
    return ""


def schedule(host, line, today, issues):
    items = host._sepa_installments(line)
    active = {id(it) for it in host._effective_sepa_installments(line)}
    paid = {id(it) for it in host._paid_sepa_collections(line)}
    returned = host._qonto_returned_collections(line)
    plan = []
    late = total = 0
    future = []
    seen = set()
    for it in items:
        pending = it.get("tracking_pending_qonto")
        stamp = day(it.get("qonto_original_due_date") if pending else it.get("date") or it.get("due_date"))
        cents = host.money_value_to_cents((it.get("qonto_original_amount") if pending else it.get("amount")) or 0)
        cid = it.get("qonto_direct_debit_collection_id")
        sub = it.get("qonto_direct_debit_subscription_id")
        state = str(it.get("status") or "").lower()
        raw = str(it.get("qonto_collection_status_raw") or state or "scheduled").lower()
        rejected = (cid in returned or host._installment_is_rejected(it)
                    or raw in host.QONTO_REJECTED_COLLECTION_STATUSES)
        bank = bool(cid or (sub and it.get("qonto_subscription_status") not in
                            CANCELLED | {"suspended", "expired", "pending_signature", "pending_mandate_signature"}))
        if pending or (it.get("tracking_removed_at") and bank and raw in CONFIRMED):
            issues["edit"] = "Modification locale à vérifier dans Qonto"
        if id(it) not in active:
            label = "Rejet traité" if host._installment_rejection_is_treated(it) else "Hors décompte"
        elif state in CANCELLED or raw in CANCELLED:
            label = "Annulé"
        elif cid and cid in seen:
            label = "Doublon"
            issues["plan"] = "Prélèvement présent plusieurs fois"
        else:
            if cid:
                seen.add(cid)
            total += cents
            if rejected:
                label = "Rejeté"
                issues["reject"] = "Rejet à traiter"
                if stamp and stamp < today and bank:
                    late += cents
            elif id(it) in paid:
                label = "Encaissé"
            elif not bank or not stamp or raw not in CONFIRMED:
                label = "Non confirmé"
                issues["unconfirmed"] = "Programmation à confirmer"
            elif stamp < today:
                label = "Retour attendu"
                issues["pending"] = "Échéance passée sans retour bancaire"
            else:
                label = "Nouvelle tentative" if it.get("is_rejection_retry") else "Programmé"
                future.append((stamp, cents))
        plan.append(dict(date=stamp, cents=cents, label=label))
    expected = host._mandate_schedule_cents(line)
    partial_external = (host._external_invoice_with_bank_schedule(line) and
                        (line.get("paymentPlan") or {}).get("debitAmount") is None and
                        0 < total < expected and total + host.bank_transfer_paid_cents(line) <= expected)
    if line.get("qontoDirectDebitSyncWarning") or line.get("qontoDuplicateDebitWarning") or (
            items and not partial_external and expected and abs(expected - total) > 1):
        issues["plan"] = "Échéancier SEPA à rapprocher"
    next_day = host._next_direct_debit_date(line, today=date.fromisoformat(today)) if items else None
    next_amount = sum(amount for stamp, amount in future if stamp == next_day)
    if next_day and not next_amount:
        issues["edit"] = "Ordre bancaire à vérifier"
    return dict(plan=plan, expected=expected, scheduled=total, next=next_day or "", nextAmount=next_amount,
                late=late, sepa=bool(items or "sepa" in str(line.get("paymentMode") or "")))


def kind(host, line):
    if host.is_cpf_billing_context(line):
        return "CPF"
    return "AUTRE" if "AUTRE" in str(line.get("financingType") or "").upper() else "PERSONNEL"


def project(host, line, person, bank, today, duplicate, cash_count, linked_ids, details, *, compact=False):
    issues = {}
    sid, tid = registration(line)
    funding = kind(host, line)
    name = " ".join(str(line.get(k) or "").strip() for k in ("traineeLastName", "traineeFirstName")).strip()
    payer = (name if funding == "PERSONNEL" else ("CPF" if funding == "CPF" else
             line.get("companyName") or line.get("clientName") or line.get("financeurName") or "Autre financeur"))
    state = host._normalize_billing_invoice_status(line.get("invoiceStatus"))
    paid_state = str(line.get("paymentStatus") or "").lower()
    cancelled = state in CANCELLED or str(line.get("qonto_status") or "").lower() in CANCELLED
    inactive = bool(line.get("registrationCancelled"))
    external = state == "external_generated"
    issued = state in ISSUED and not cancelled
    draft = state == "draft" and not cancelled
    pending = state == "not_invoiced" and not (qid(line) or number(line)) and not cancelled
    total_local = host.money_value_to_cents(line.get("amountTTC") or line.get("amount") or 0)
    total = int(line.get("qonto_total_amount_cents") or line.get("total_amount_cents") or total_local)
    paid = int(line.get("qonto_amount_paid_cents") or line.get("paid_amount_cents") or 0)
    if not (line.get("separate") or line.get("cpfWedofReferenceOnly") or cancelled):
        target = {"id": tid}
        if funding == "PERSONNEL" and person.get("cash_payment_enabled") and cash_count == 1:
            target = person
        source = line
        if not qid(line) and line.get("manualPaymentInvoiceId") in linked_ids:
            source = dict(line, amountPaid=0, amount_paid=0)
        summary = host.calculate_trainee_financial_summary(target, [source], include_cancelled=True, log_summary=False)
        paid = summary["by_financer"][funding]["paid_amount_cents"]
    if funding == "PERSONNEL" and person.get("cash_payment_enabled") and cash_count > 1:
        issues["cash"] = "Espèces à affecter entre les factures"
    if duplicate:
        issues["duplicate"] = "Référence de facture en double"
    if line.get("fundingReview") or line.get("fundingConflict"):
        issues["funding"] = "Répartition du financement à vérifier"
    if line.get("specificCase"):
        issues["specific"] = "Cas spécifique"
    if line.get("creditNoteStatus") in {"requested", "issued", "created", "pending"} or line.get("qontoCreditNoteId"):
        issues["credit"] = ("Demande d’avoir sans confirmation" if not line.get("qontoCreditNoteId")
                            else "Avoir à rapprocher du montant de la facture")
    if draft and not qid(line):
        issues["state"] = "Brouillon sans référence bancaire"
    if line.get("generationInProgress") or line.get("pendingChorus"):
        issues["processing"] = "Création à confirmer avant réémission"
    if line.get("chorus") == "rejected":
        issues["chorus"] = "Rejet Chorus Pro"
    if line.get("qontoBankTransferSyncWarning") or line.get("syncWarning") or line.get("qontoSyncError"):
        issues["sync"] = "Synchronisation à contrôler"
    if not (issued or pending or draft or cancelled):
        issues["state"] = "État de la facture inconnu"
    if cancelled and paid:
        issues["cancelled"] = "Encaissement sur facture annulée"
    if inactive and (issued or draft or paid):
        issues["inactive"] = "Inscription annulée avec opération financière"
    if issued and line.get("qonto_status") in {"control", "missing", "error"}:
        issues["state"] = "Lien Qonto à vérifier"
    if issued and not (qid(line) or external or number(line)):
        issues["state"] = "Justificatif de facturation manquant"
    if line.get("cpfPaymentUnknown") or (issued and (paid_state in {"control", "unknown", "not_found"}
            or (not paid and (external or (line.get("separate") and not line.get("qontoLastSyncedAt")))))):
        issues["unknown"] = "Règlement à confirmer"
    # An overpayment can be real (e.g. cash and transfer) or an inconsistent
    # bank snapshot. Do not apply it to a different invoice or count it as cash.
    excess = max(0, paid - total, line.get("reportedExcess", 0), (bank.get("reported_paid") or 0) - total)
    if excess:
        issues["excess"] = "Trop-perçu possible à vérifier"
    if (excess or paid < 0 or total <= 0 or line.get("invalidReceipt") or (bank and (bank.get("conflict")
            or bank.get("total") != total or (bank.get("state") in CANCELLED and not cancelled)))):
        if not excess:
            issues["amount"] = "Montants ou états contradictoires"
    if (issued and bank and bank.get("paid") is not None and bank["paid"] != paid
            and not line.get("directDebitInstallments") and not line.get("qontoBankTransfers")
            and not person.get("cash_payment_enabled")):
        issues["sync"] = "Montant différent au dernier contrôle Qonto"
    if total_local and total_local != total and not line.get("separate"):
        issues["local"] = "Montant du financement différent de la facture"
    if line.get("separate") and not (qid(line) and line.get("qontoLastSyncedAt") and issued):
        issues["unlinked"] = "Pièce Chorus à rapprocher"
    if not cancelled and not inactive and (pending or draft) and paid:
        issues["advance"] = "Paiement reçu avant émission"
    if line.get("fundingConflict"):
        issues["block"] = "Facturation bloquée"
    sepa = schedule(host, line, today, issues)
    excluded = bool(issues.keys() & {"duplicate", "state", "unknown", "cash", "credit", "amount", "excess", "block",
                                    "unlinked", "processing"}) or inactive or cancelled
    due = host._payment_due_cents(total - paid) if issued and not excluded else 0
    to_bill = total if (draft or pending) and not excluded and funding != "CPF" else 0
    due_day = day(line.get("invoiceDueDate") or bank.get("due_date")) if issued else ""
    issue = day(line.get("invoiceIssueDate") or bank.get("issue_date") or line.get("finalizedAt")) if issued or draft else ""
    late = 0
    if due:
        if sepa["sepa"]:
            # The invoice's single due date must not age a whole multi-instalment plan.
            if not sepa["plan"]:
                issues["plan"] = "Échéancier SEPA manquant"
            elif not issues.keys() & {"plan", "edit"}:
                late = min(due, sepa["late"])
        elif due_day and due_day < today:
            late = due
        elif not due_day:
            issues["date"] = "Échéance inconnue"
    if due and sepa["nextAmount"] > due:
        issues["plan"] = "Prélèvement prévu supérieur au solde"
        late = 0
    if issued and not due and sepa["next"] and not excluded:
        issues["pending"] = "Prélèvement prévu sur facture soldée"
    if state == "sent" and not line.get("sentAt") and line.get("qonto_status") != "sent":
        state = "finalized"
    if state in {"paid", "unpaid", "partially_paid", "overdue"}:
        state = "sent" if line.get("sentAt") else "finalized"
    if cancelled:
        state = "cancelled"
    if (pending or draft) and funding == "CPF":
        issues["cpf"] = "Suivi de l’émission dans WEDOF"
    row = dict(id=line["id"], sid=sid, tid=tid, name=name, payer=payer, funding=funding, state=state,
               formation=line.get("formationName") or "", session=line.get("sessionName") or "",
               start=day(line.get("dateStart")), issued=issue, deadline=due_day, number=number(line),
               ref=line.get("cpfWedofExternalId") or "", chorus=line.get("chorus") or "",
               total=total, paid=paid, due=due, late=late, bill=to_bill, excluded=excluded,
               invoiced=issued, inactive=inactive, sepa=sepa["sepa"], next=sepa["next"],
               nextAmount=sepa["nextAmount"], flags=issues, pdf=bool(qid(line)) and not line.get("separate"),
               generate=bool(pending and to_bill and not issues and not line.get("separate")
                             and not sepa["sepa"] and not line.get("chorus")))
    if excess:
        row["excess"] = excess
    if details:
        row.update(creditReference=line.get("qontoCreditNoteId"), chorusSynced=line.get("chorusSynced"),
                   wedofSynced=line.get("cpfWedofSyncedAt"), transferSync=line.get("qontoBankTransferSyncedAt"),
                   plan=sepa["plan"], planned=sepa["expected"], scheduled=sepa["scheduled"],
                   reason=line.get("specificCaseReason"), note=line.get("externalInvoiceNote"),
                   mandate=line.get("mandateStatus") or line.get("qonto_mandate_status"),
                   bankId=qid(line), chorusDate=line.get("chorusDate"), wedof=line.get("cpfWedofUrl"),
                   wedofState=line.get("cpfWedofBillingState"), synced=line.get("qontoLastSyncedAt"),
                   debitSync=line.get("qontoDirectDebitLastSyncedAt"), paidAt=day(line.get("paidAt")),
                   sent=day(line.get("sentAt")), local=total_local,
                   transfers=[dict(date=day(t.get("paid_at")), cents=t.get("amount_cents"), status=t.get("status"))
                              for t in line.get("qontoBankTransfers") or [] if isinstance(t, dict)],
                   historyCount=sum(isinstance(e, dict) for e in line.get("logs") or []))
        if not compact:
            row["history"] = [pick(event, "at action result message") for event in line.get("logs") or []
                              if isinstance(event, dict)][::-1]
        if not (line.get("cpfWedofReferenceOnly") or line.get("separate")):
            row["source"] = pick(line, """id traineeId sessionId traineeFirstName traineeLastName formationName sessionName
                financingType financeurName financingLabel amount amountTTC vatRate fundingTotalCents invoicePartIndex
                invoicePartCents supplementOf invoiceStatus paymentStatus qontoInvoiceId qontoDraftId qontoInvoiceNumber
                dateLabel dateStart dateEnd examDate clientName paymentMode mandateAvailableCents registrationCancelled
                specificCase specificCaseReason fundingConflict generationInProgress qontoCollectedAmountCents reservedInvoicePartCents""")
            if sepa["sepa"] and line.get("qonto_direct_debit_mandate_id"):
                row["source"].update(qonto_direct_debit_mandate_id=True,
                                     paymentPlan=pick(line.get("paymentPlan") or {}, "installments debitAmount"),
                                     directDebitInstallments=sepa["plan"])
        if compact:
            if "source" in row and not to_bill:
                row["source"] = pick(line, "id qontoInvoiceId specificCase")
            # Keep the summary fields intact, omit empty optional details.
            for field in ("creditReference", "chorusSynced", "wedofSynced", "transferSync", "reason",
                          "note", "mandate", "bankId", "chorusDate", "wedof", "wedofState", "synced",
                          "debitSync", "paidAt", "sent", "transfers", "plan", "planned", "scheduled"):
                if not row[field] and not (row["sepa"] and field in ("scheduled", "planned")):
                    del row[field]
            if "local" not in issues:
                del row["local"]
    return row


def internal(host):
    return not (session.get("assist_partner_id") or host._is_partner_data_scope_session()
                or host._is_external_partner_session() or host._current_partner_id() not in ("", host.INTEGRALE_PARTNER_ID))


def read_source(host):
    """Read one committed version. Never share it between requests or save this projection."""
    if internal(host):
        try:
            with open(host.DATA_FILE, "rb") as source:
                data = msgspec.structs.asdict(_decoder.decode(source.read()))
        except (OSError, msgspec.DecodeError):
            pass
        else:
            host.collapse_registration_copies(data, lambda *_: None)
            data = host._overlay_partner_postgres_for_platform(data)
            host.normalize_sessions_schema(data, archive_duplicates=False)
            host._ensure_multi_partner_payload(data)
            return data
    # Keep the canonical isolated store for partners, including assisted access.
    return host.load_data(persist_normalization=False)


def account(host, person, lines):
    summary = host.calculate_trainee_financial_summary(person, lines, include_cancelled=True, log_summary=False)
    return dict(training=pick(summary, """planned_total_cents invoiced_total_cents paid_total_cents
                remaining_total_cents cash_paid_total_cents registration_cancelled"""),
                cash=[dict(date=day(c.get("date") or c.get("paid_at") or c.get("created_at")),
                           cents=host.money_value_to_cents(c.get("amount") or 0))
                      for c in person.get("cash_payment_installments") or [] if isinstance(c, dict)])


def build(host, data, detail=None, now=None, *, cards=False):
    now = now or datetime.now(PARIS)
    today = now.date().isoformat()
    raw = host._billing_lines(data)
    lines = with_cpf(host, data, raw)
    private = internal(host)
    notices = []
    monitor = host.app.extensions.get("quality_monitor", {}).get("monitor") if private else None
    bank = {}
    if private:
        chorus_warning = attach_chorus(host, lines)
        if chorus_warning:
            notices.append(chorus_warning)
    if monitor and monitor.bank_at:
        bank, bank_status = monitor.bank
        if monitor.stale() or bank_status != "lu" or old(monitor.bank_at, now):
            notices.append("Contrôle des factures Qonto ancien ou incomplet.")
        if monitor.sepa[1] != "lu":
            notices.append("Lecture des prélèvements Qonto incomplète.")
    elif private:
        notices.append("Contrôle bancaire complet indisponible.")
    sync = (data.get("qonto_background_sync_status") or {}) if private else {}
    if sync.get("status") == "partial" or sync.get("failed_count") or sync.get("bank_transfer_errors"):
        notices.append("La dernière synchronisation Qonto a rencontré des erreurs.")
    if sync.get("remaining_count"):
        notices.append("Des opérations restent à synchroniser.")
    people = {(str(s.get("id")), str(p.get("id"))): p for s in data.get("sessions") or []
              if isinstance(s, dict) for p in host._session_trainees_list(s) if isinstance(p, dict)}
    stored = host._billing_existing_map(data)
    for line in lines:
        prior = stored.get(line["id"], {})
        if qid(line) and qid(prior) == qid(line):
            # Reject inconsistent amounts even if a legacy normalizer has replaced them with zero.
            amount = prior.get("qonto_amount_paid_cents")
            try:
                line["invalidReceipt"] = amount is not None and not (
                    0 <= int(amount) <= int(line.get("qonto_total_amount_cents") or 0))
                line["reportedExcess"] = max(0, int(amount or 0) - int(line.get("qonto_total_amount_cents") or 0))
            except (TypeError, ValueError):
                line["invalidReceipt"] = True
            if prior.get("qontoSyncError"):
                line["qontoSyncError"] = True
    all_ids = {qid(line) for line in lines if qid(line)}
    ids = Counter(qid(line) for line in lines)
    refs = Counter(number(line).casefold() for line in lines if number(line))
    cash = Counter(registration(line) for line in lines if kind(host, line) == "PERSONNEL"
                   and host._financial_status(line) not in CANCELLED)
    reviews = []
    if private and session.get("admin_role") in ("admin", "super_admin"):
        reviews = host.billing_review.collect(
            data, raw, host.INTEGRALE_PARTNER_ID, host.money_value_to_cents,
            describe_detached=lambda source: source.get("id"), include_debit_warnings=True)
    for i, review in enumerate(reviews):
        if review["kind"] != "detached":
            continue
        prior = stored.get(review.get("details"), {})
        unlinked = dict(id=f"detached-{i}", separate=True, detached=True,
                        sessionId=review.get("sessionId"), traineeId=review.get("traineeId"),
                        traineeLastName=review.get("person"), financingType="AUTRE",
                        clientName="Pièce non rattachée", qontoInvoiceNumber=review.get("number"),
                        qonto_total_amount_cents=review.get("invoiceCents"), invoiceStatus="control")
        if prior.get("qontoDirectDebitSyncWarning"):
            # Never infer a debt or attach a mandate by name. An unmatched
            # historical alert stays visible even if the registration is gone.
            unlinked.update(clientName="Ancien échéancier SEPA", paymentMode="sepa_direct_debit",
                            qontoDirectDebitSyncWarning=True, detachedPlan=True,
                            qontoDirectDebitLastSyncedAt=prior.get("qontoDirectDebitLastSyncedAt"),
                            externalInvoiceNote="Référence de suivi " + str(prior["id"])[-8:].upper())
            if review.get("traineeId"):
                unlinked.update(pick(prior, """paymentPlan amountTTC amount directDebitInstallments
                    sepa_payment_plan qontoReturnedCollections financial_tracking_override mandateStatus"""))
        lines.append(unlinked)
    focus = None
    if detail is not None:
        focus = next((line for line in lines if line["id"] == detail), None)
        if focus is None:
            abort(404)
    grouped = defaultdict(list)
    if cards or focus is not None:
        for line in raw:
            grouped[registration(line)].append(line)
    accounts = []
    account_index = {}
    rows = []
    stale = 0
    for line in lines:
        key = registration(line)
        if focus is not None and line is not focus and (not all(key) or key != registration(focus)):
            continue
        duplicate = bool((qid(line) and ids[qid(line)] > 1) or refs[number(line).casefold()] > 1)
        row = project(host, line, people.get(key, {}), bank.get(qid(line), {}), today,
                      duplicate, cash[key], all_ids, focus is not None or cards, compact=cards)
        if cards and all(key) and key in people:
            if key not in account_index:
                account_index[key] = len(accounts)
                accounts.append(account(host, people[key], grouped[key]))
            row["account"] = account_index[key]
        if line.get("detached"):
            row.update(funding="AUTRE", flags={"orphan": "Facture sans rattachement actif"},
                       due=0, late=0, bill=0, excluded=True, generate=False, invoiced=False)
            if line.get("detachedPlan"):
                row["flags"] = {"orphan": "Ancien financement sans ligne active",
                                "plan": "Alerte SEPA à rapprocher du dossier"}
                row["orphanPlan"] = True
        if (row["invoiced"] and qid(line) and old(line.get("qontoLastSyncedAt"), now)
                or row["sepa"] and old(line.get("qontoDirectDebitLastSyncedAt"), now)):
            stale += 1
            row["stale"] = True
        rows.append(row)
    if stale:
        notices.append(f"Lecture Qonto absente ou antérieure à 24 h pour {stale} ligne" + ("s." if stale > 1 else "."))
    alerts = sum(bool(set(row["flags"]) & {"sync", "plan", "edit"}) for row in rows)
    if alerts:
        notices.append(f"{alerts} ligne" + ("s" if alerts > 1 else "") + " à rapprocher.")
    result = dict(ok=True, rows=rows, notices=notices, today=today, updated=sync.get("finished_at") or "",
                  start=host.BILLING_START_DATE.isoformat(), checked=monitor.bank_at.isoformat()
                  if monitor and monitor.bank_at else "")
    if cards:
        result["accounts"] = accounts
    if focus is not None:
        key = registration(focus)
        if all(key) and key in people:
            result.update(account(host, people[key], grouped[key]))
    return result


def workbook(rows, overview):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.utils import get_column_letter
    book = Workbook()
    sheet = book.active
    sheet.title = "À encaisser"
    headers = ["Payeur", "Stagiaire", "Formation", "Financeur", "N° facture", "Émission", "Échéance",
               "Facturé TTC", "Encaissé", "Reste dû", "Dont en retard", "Prochain prélèvement", "Montant prévu",
               "Chorus Pro", "Contrôles", "Référence CPF"]
    sheet.append(headers)
    for row in rows:
        def as_date(key):
            return date.fromisoformat(row[key]) if row[key] else None
        values = [row["payer"], row["name"], row["formation"], row["funding"], row["number"],
                  as_date("issued"), as_date("deadline"), row["total"]/100, row["paid"]/100, row["due"]/100,
                  row["late"]/100, as_date("next"), row["nextAmount"]/100 if row["nextAmount"] else None,
                  CHORUS.get(row["chorus"], ""), " · ".join(row["flags"].values()), row["ref"]]
        sheet.append([ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v for v in values])
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
            if cell.is_date:
                cell.number_format = "dd/mm/yyyy"
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.append(["TOTAL"] + [None]*6 + [sum(r[key] for r in rows)/100 for key in ("total", "paid", "due", "late")])
    for i, width in enumerate((34, 28, 32, 16, 20, 15, 15, 18, 18, 18, 18, 26, 19, 19, 52, 23), 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    for pos, cells in enumerate(sheet.iter_rows(), 1):
        for cell in cells:
            if pos in (1, len(rows)+2):
                cell.fill = PatternFill("solid", fgColor="122F50")
                cell.font = Font(bold=True, color="FFFFFF")
            if pos > 1 and cell.column in (8, 9, 10, 11, 13):
                cell.number_format = '#,##0.00 "€"'
    notes = book.create_sheet("Périmètre")
    notes.column_dimensions["A"].width = 95
    for label in [f"Suivi du {overview['today']} • {len(rows)} facture(s) avec solde positif dans la sélection.",
                  "Les échéances en retard sont comprises dans le reste dû. Les prélèvements prévus ne sont pas déduits.",
                  "Les montants incertains, brouillons, inscriptions annulées et avoirs en attente sont exclus.",
                  "Les écarts de moins de 0,10 € sont considérés soldés. Une date vide est inconnue.",
                  *overview["notices"]]:
        notes.append([label])
        notes.cell(notes.max_row, 1).alignment = Alignment(wrap_text=True)
        notes.row_dimensions[notes.max_row].height = 32
    output = BytesIO()
    book.save(output)
    output.seek(0)
    return send_file(output, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                     as_attachment=True, download_name=f"Reste-a-encaisser-{overview['today']}.xlsx")


def register(host):
    def read(detail=None, *, cards=False):
        if not host.partner_has_module("billing") or not host._financing_partner_module_enabled():
            abort(403)
        start = monotonic()
        data = read_source(host)
        loaded = monotonic()
        result = build(host, data, detail=detail, cards=cards and detail is None)
        host.app.logger.info("BILLING_READ source_ms=%d overview_ms=%d",
                             (loaded - start) * 1000, (monotonic() - loaded) * 1000)
        return result

    @host.app.get("/api/admin/billing-lines/overview")
    @host.admin_login_required
    def api_admin_billing_overview():
        response = jsonify(read(request.args.get("detail"), cards=request.args.get("cards") == "1"))
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @host.app.post("/api/admin/billing-lines/overview/export")
    @host.admin_login_required
    def api_admin_billing_export():
        payload = request.get_json(silent=True)
        items = payload.get("items") if isinstance(payload, dict) else None
        if not isinstance(items, list) or not items or request.headers.get("Sec-Fetch-Site") == "cross-site":
            abort(400)
        overview = read()
        by_id = {row["id"]: row for row in overview["rows"] if row["due"]}
        rows = []
        for item in items:
            if not isinstance(item, list) or len(item) != 5 or not isinstance(item[0], str):
                abort(400)
            row = by_id.pop(item[0], None)
            if not row or item[1:] != [row[key] for key in ("total", "paid", "due", "late")]:
                return jsonify(ok=False, error="Les soldes ont changé. Actualisez la liste avant l’export."), 409
            rows.append(row)
        response = workbook(rows, overview)
        response.headers["Cache-Control"] = "private, no-store"
        return response
