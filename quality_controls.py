"""Read-only quality checks. One candidate per registration, never per instalment."""
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

import attachment_audit
import billing_review
import quality_sepa
from digiforma_duration import duration_seconds

DOMAINS = ("Facturation", "Calculs financiers", "Qonto", "Chorus Pro", "CNAPS", "Documents",
           "Sessions", "CRM", "Automatisations", "Sécurité")
BILL, FIN, BANK, CHORUS, CNAPS, DOC, GROUP, CRM, AUTO, SECURITY = DOMAINS
CANCELLED = {"deleted", "cancelled", "canceled", "void", "annulé", "annulée"}
ISSUED = {"sent", "paid", "finalized", "unpaid", "partially_paid", "overdue", "external_generated"}
REVIEW = {
    "detached": (BILL, "Pièce hors de la liste de facturation", "Retrouver la facture et le financeur avant émission."),
    "amount": (BANK, "Montants différents sur la pièce et la fiche", "Comparer la dernière facture et le montant de la part."),
    "duplicate": (BANK, "Même facture sur plusieurs lignes", "Vérifier l’inscription concernée."),
    "credit": (BILL, "Avoir demandé sans confirmation", "Retrouver le numéro de l’avoir avant de solder."),
    "receipt": (BANK, "Paiement sur pièce annulée", "Retrouver le règlement ou le remboursement."),
    "funding": (FIN, "Financements qui se recoupent", "Comparer les parts historiques et la répartition actuelle."),
}
DATA_ERRORS = (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError)


def string(value):
    return str(value or "").strip()


def day(value):
    if not value:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(string(value)[:10], fmt).date()
        except ValueError:
            pass
    return None


def number(value):
    if value is None:
        return None
    try:
        n = Decimal("".join(str(value).replace("€", "").split()).replace(",", "."))
        return n if n.is_finite() and abs(n) <= 10**10 else None
    except (InvalidOperation, ValueError):
        return None


def money(value):
    n = number(value)
    if n is not None and n >= 0 and n*100 == int(n*100):
        return int(n * 100)
    return None


def raw_cents(value):
    n = number(value)
    return int(n) if n is not None and n >= 0 and n == int(n) else None


def label(cents):
    return ("%.2f" % (cents / 100)).replace(".", ",") + " €"


def objects(seq):
    return [v for v in seq if isinstance(v, dict)] if isinstance(seq, list) else []


def pair(row):
    return string(row.get("sessionId")), string(row.get("traineeId"))


def bank_id(line):
    return string(line.get("qontoInvoiceId") or line.get("qonto_invoice_id") or line.get("qontoDraftId"))


def evidence(p):
    for key in ("realized_training_hours", "realised_training_hours", "certificate_realization_hours"):
        if (number(p.get(key)) or 0) > 0:
            return "Heures déclarées"
    tracking = p.get("aps_elearning_tracking")
    if isinstance(tracking, dict) and any((duration_seconds(tracking.get(k)) or 0) > 0
                                          for k in ("connection_log_total", "effective_duration")):
        return "Activité Digiforma"
    if day(p.get("actual_training_end_date") or p.get("real_training_end_date")):
        return "Fin individuelle saisie"
    return "Calendrier seul"


def _owned(item, tenant):
    return isinstance(item, dict) and str(item.get("partner_id") or tenant) == tenant


def _check_documents(host, lookup, p, course, start, end, today, add):
    if not start or start > today + timedelta(days=30):
        return
    past = bool(end and end < today)
    by_key = {d.get("key"): d for d in objects(p.get("documents"))}
    required = [d for d in host.required_docs_for_training(course, p) if not d.get("optional") and not (
        course.upper() == "A3P" and d.get("key") == "permis" and p.get("no_permis"))]
    missing, waiting = [], []
    for doc in required:
        item = by_key.get(doc["key"]) or {}
        status = string(item.get("status")).upper()
        if status == "CONFORME":
            continue
        provided = item.get("file") or item.get("files") or status in ("A CONTRÔLER", "A CONTROLER", "À CONTRÔLER")
        if doc["key"] == "candidate_info_sheet":
            provided = provided or p.get("candidate_sheet_saved_at") or p.get("candidate_sheet")
        (waiting if provided else missing).append(doc.get("label") or doc["key"])
    if host._professional_experience_sheet_is_required(course, start.isoformat()) and not host._professional_experience_sheet_is_validated(p):
        (waiting if host._professional_experience_sheet_is_submitted(p) else missing).append("Fiche d’expérience professionnelle")
    # CNAPS is already detailed separately. Do not send an identical second warning.
    separate = course.upper().startswith(("APS", "A3P"))
    if separate:
        cnaps_label = next((d.get("label") or d["key"] for d in required if d["key"] == "cnaps_doc"), None)
        missing = [v for v in missing if v != cnaps_label]
        waiting = [v for v in waiting if v != cnaps_label]
    if missing or waiting:
        parts = []
        if missing:
            parts.append("Sans dépôt repéré · " + ", ".join(missing))
        if waiting:
            parts.append("À valider ou à corriger · " + ", ".join(waiting))
        if past:
            parts.append("Session terminée, vérifier aussi les archives")
        add(DOC, "Justificatifs à contrôler" if missing else "Validation des pièces à vérifier",
            ". ".join(parts) + ".", 3 if past or not missing or start > today + timedelta(days=7) else 2)
    if separate:
        proof = string((by_key.get("cnaps_doc") or {}).get("status")).upper() == "CONFORME"
        nub = host._cnaps_trainee_nub(p)
        recent = (lookup(p.get("last_name"), nub).get("result") if nub else None) or {}
        titles = objects(recent.get("active_titles")) if "active_titles" in recent else objects(recent.get("titles"))
        activity = "A3P" if course.upper().startswith("A3P") else "SH"
        relevant = []
        for t in titles:
            code = string(t.get("code") or host._cnaps_activity_code(t.get("label") or t.get("activity"))).upper()
            if " ".join(code.split()[:2]) in ("CP " + activity, "AP " + activity) and string(t.get("status")).upper() in ("", "ACTIF"):
                relevant.append(t)
        limits = [day(t.get("valid_until") or t.get("date_fin_validite")) for t in relevant]
        if day(p.get("cnaps_valid_until")):
            limits.append(day(p["cnaps_valid_until"]))
        priority = 3 if past else (1 if start <= today + timedelta(days=7) else 2)
        when = "Entrée du " + start.strftime("%d/%m/%Y") + ". "
        accepted = host._cnaps_is_accepted(string(p.get("cnaps")))
        if limits and all(limits) and max(limits) < start:
            add(CNAPS, "Validité antérieure à l’entrée", when + "Fin de validité renseignée le " +
                max(limits).strftime("%d/%m/%Y") + ". Vérifier le titre, le renouvellement ou la dispense.", priority)
        elif not accepted or not proof:
            parts = (["statut à confirmer"] if not accepted else []) + (["justificatif à valider"] if not proof else [])
            add(CNAPS, "Autorisation ou justificatif à confirmer", when + " et ".join(parts).capitalize() +
                ". Contrôler l’activité couverte et les dispenses.", priority)
        elif not any(limit and limit >= start for limit in limits):
            add(CNAPS, "Date de validité à documenter", when +
                "Justificatif validé. La date pour cette activité reste à vérifier sur la pièce.", 3)
    sent = day(p.get("attestation_fin_aps_sent_at"))
    if sent and end and sent < end:
        add(DOC, "Attestation envoyée avant la fin prévue", "Comparer la période individuelle, les heures réalisées et la pièce.", 2)


def _check_tasks(host, s, p, today, end, add):
    sig = p.get("convention_signature") or p.get("convocation_signature") or {}
    if isinstance(sig, dict):
        signed = bool(sig.get("signed_at") or sig.get("signed_pdf_path") or p.get("convention_aps_signed_at")
                      or p.get("convention_legacy_signed_at") or sig.get("status") in ("completed", "done", "signed"))
        recovery = sig.get("signed_pdf_recovery_error") and not sig.get("signed_pdf_path")
        send = sig.get("signature_email_last_error") and not sig.get("signature_email_sent_at")
        ongoing = not signed and sig.get("status") not in ("stopped", "canceled", "cancelled")
        if recovery or (ongoing and (send or sig.get("last_error") or sig.get("last_status_sync_error"))):
            add(AUTO, "Récupération du PDF à vérifier" if recovery else "Erreur de signature à vérifier",
                "Dernière erreur enregistrée. Vérifier le dernier événement Yousign et la présence du PDF avant tout renvoi.", 2)
    due = day(p.get("convocation_auto_scheduled_at"))
    past = end and end < today
    if not p.get("convocation_aps_sent_at"):
        if p.get("convocation_aps_last_error"):
            add(AUTO, "Échec de convocation signalé", "Contrôler le journal. " +
                ("Session terminée, ne pas renvoyer." if past else "Vérifier la dernière tentative."), 3 if past else 2)
        elif due and due < today and not p.get("convocation_auto_disabled") and host._convention_triggers_convocation(s):
            add(AUTO, "Convocation prévue sans envoi enregistré", "Prévue le " + due.strftime("%d/%m/%Y") +
                (". Session terminée, contrôler les archives sans renvoi." if past else ". Vérifier le journal et les prérequis."), 3 if past else 2)
    for code, name in (("entree", "d’entrée"), ("fin", "de fin")):
        prefix = "attestation_" + code + "_aps_"
        if p.get(prefix + "last_error") and not p.get(prefix + "sent_at"):
            add(AUTO, "Erreur d’attestation " + name, "Consulter le journal avant tout nouvel envoi.", 2)


OPEN = {"scheduled", "pending", "planned", "processing", "in_progress", "submitted", "created", "programmé", "upcoming"}


def _local_schedule(host, row, today):
    active = late = 0
    uncertain = False
    seen = set()
    for item in host._effective_sepa_installments(deepcopy(row)):
        if string(item.get("status")).lower() not in OPEN:
            continue
        value = money(item.get("amount"))
        due = day(item.get("due_date") or item.get("date"))
        cid = item.get("qonto_direct_debit_collection_id")
        if not value or (cid and cid in seen):
            uncertain = True
            continue
        if cid:
            seen.add(cid)
        if due and due < today:
            late += value
        else:
            active += value
            uncertain |= not due
    return active, late, uncertain


def _check_line(host, row, actual, add, today, verified=None, stale=False, ambiguous=False):
    state = string(row.get("invoiceStatus") or row.get("qonto_status")).lower()
    qid = bank_id(row)
    total = raw_cents(row.get("qonto_total_amount_cents"))
    if total is None:
        total = money(row.get("amount"))
    saved = raw_cents(row.get("qonto_amount_paid_cents"))
    ref = string(row.get("qontoInvoiceNumber") or (actual or {}).get("number"))[:70]
    prefix = f"{ref} · " if ref else ""
    planned, late, uncertain = _local_schedule(host, row, today)
    local_plan = planned
    has_credit = bool(row.get("qontoCreditNoteId") or string(row.get("creditNoteStatus")).lower() in {"requested", "created", "issued"})
    sepa = verified and not verified.get("uncertain")
    conflict = False
    if actual and not stale:
        conflict = total is not None and actual["total"] != total
        if conflict:
            add(BANK, "Total de facture différent", prefix + "Fiche " + label(total) + " · facture Qonto " +
                label(actual["total"]) + ". Comparer les pièces et les avoirs.", 1)
        if actual.get("conflict"):
            conflict = True
        if (actual["state"] in CANCELLED) != (state in CANCELLED) or (actual["state"] == "draft") != (state == "draft"):
            add(BANK, "Statuts de facture contradictoires", prefix + "Vérifier la pièce active avant toute relance.", 1)
            conflict = True
        state, total = actual["state"], actual["total"]
    gross = actual["paid"] if actual and not stale else None
    paid = gross if gross is not None else saved
    # The invoice's cumulative receipts are not the net SEPA collections. Do not
    # deduct a rejection twice or infer a new payment from a retry or a mandate.
    working = deepcopy(row)
    items = host._sepa_installments(working)
    returned = host._qonto_returned_collections(working)
    rejects = {cid: raw_cents(it.get("amount_cents")) or 0 for cid, it in returned.items()}
    for n, item in enumerate(items):
        if string(item.get("qonto_collection_status_raw") or item.get("status")).lower() in host.QONTO_REJECTED_COLLECTION_STATUSES:
            rejects[item.get("qonto_direct_debit_collection_id") or ("local", n)] = money(item.get("amount")) or 0
    rejected = sum(rejects.values())
    if sepa:
        rejected = verified["rejected"]
        planned = verified["planned"]
        late = 0
    transfer = host.bank_transfer_paid_cents(row, today=today)
    net = (verified["paid"] + transfer if sepa else
           host._reconciled_qonto_paid_cents(working, saved or 0) if items or returned or transfer else saved)
    inconsistent = actual and not stale and actual.get("conflict")
    if inconsistent:
        details = ["Total " + label(total)]
        if actual.get("reported_paid") is not None:
            details.append("cumul indiqué " + label(actual["reported_paid"]))
        if actual.get("reported_due") is not None:
            details.append("solde indiqué " + label(actual["reported_due"]))
        if actual.get("state") == "paid":
            details.append("statut payé")
        if sepa:
            details.append("règlements rapprochés " + label(net))
            if rejected:
                details.append("rejets ou retours " + label(rejected))
        add(BANK, "Montants ou statut Qonto à rapprocher", prefix + " · ".join(details) +
            ". Vérifier les règlements, rejets et avoirs avant toute relance.", 1)
    uncertain = ((not sepa and (uncertain or late or bool(verified))) or stale or ambiguous or
                 conflict or has_credit or bool(row.get("specificCase")))
    if stale:
        add(BANK, "Fiche plus récente que la lecture Qonto", prefix + "Attendre une lecture bancaire à jour avant toute comparaison.", 3)
    if row.get("qontoBankTransferSyncWarning") or row.get("qontoSyncError"):
        add(BANK, "Synchronisation à contrôler", prefix + "Comparer les virements reçus et la pièce enregistrée.", 2)
        uncertain = True
    if state in CANCELLED:
        if paid or planned or late or net or saved:
            add(BANK, "Opération sur pièce annulée", prefix + "Comparer les paiements, remboursements et ordres ouverts de cette pièce.", 1)
        return 0
    if state == "draft":
        if planned or paid:
            add(BANK, "Brouillon avec opérations", prefix + "Retrouver la pièce définitive et contrôler les rattachements.", 2)
        return 0
    warning = row.get("qontoDirectDebitSyncWarning") or row.get("qontoDuplicateDebitWarning")
    # Keep a duplicate-order warning independent. Fold a generic local sync
    # warning into a more precise warning for this same invoice when possible.
    sync_note = ""
    reversal = (gross is not None and net is not None and rejected and 0 < gross - net <= rejected)
    if warning and not row.get("qontoDuplicateDebitWarning") and reversal:
        sync_note = " La fiche signale aussi une difficulté de synchronisation."
    elif warning:
        add(FIN, "Prélèvements à rapprocher", prefix + ("Plusieurs ordres possibles sur une même échéance. Vérifier leurs identifiants."
            if row.get("qontoDuplicateDebitWarning") else "Le dernier rapprochement local signale une difficulté. Vérifier le mandat et les échéances."),
            1 if row.get("qontoDuplicateDebitWarning") else 2)
    if late:
        add(FIN, "Échéance passée sans résultat", prefix + label(late) +
            " avec date dépassée sur la fiche. Montant exclu des échéances futures. "
            "Ordres non confirmés. Vérifier l’encaissement ou le rejet dans Qonto.", 2)
    if total is not None:
        local_diff = gross is not None and saved is not None and gross != saved
        if net is not None and (sepa or rejected or transfer):
            paid = net
        direct = bool(sepa and gross is not None and not uncertain)
        mismatch = gross is not None and paid is not None and gross != paid
        if paid is not None:
            balance = max(0, total - paid)
            bank_balance = max(0, total - gross) if gross is not None else None
            delta = planned - balance
            # A matching amount alone cannot prove that the order was retried
            # or remains unpaid. Require independent SEPA evidence for clearance.
            if reversal:
                detail = (prefix + "Solde de facture " + label(bank_balance) + ". Rejets ou retours " + label(rejected) +
                          ". Solde après règlements nets identifiés " + label(balance) + ". " +
                          ("Ordres Qonto " if sepa else "Échéances locales ") + label(planned) + ".")
                if (direct and balance > 0 and delta == 0 and not warning
                        and gross-paid == rejected and saved in (net, gross)):
                    add(FIN, "Échéancier cohérent après rejet", detail + " Les ordres couvrent ce solde. Vérifier tout règlement séparé.", 4)
                else:
                    add(FIN, "Rejet et solde à rapprocher", detail + sync_note +
                        " Vérifier les règlements séparés et les ordres actifs.", 2)
            elif mismatch or local_diff:
                text = prefix + "Cumul facture Qonto " + label(gross)
                if saved is not None:
                    text += " · fiche " + label(saved)
                if sepa or transfer:
                    text += " · règlements rapprochés " + label(paid)
                title = "Écart entre Qonto et la fiche" if local_diff else "Règlements différents du cumul de facture"
                add(BANK, title, text + ". Vérifier les règlements et avoirs avant toute relance.", 2)
            if paid > total:
                add(BANK, "Encaissement supérieur au total", prefix + "Contrôler l’affectation des règlements et avoirs.", 1, paid - total)
            if sepa and local_plan != planned and not reversal and not delta and not (warning or local_diff or mismatch) and direct:
                add(FIN, "Ordres cohérents avec le solde", prefix + "Échéances locales " + label(local_plan) +
                    " · ordres Qonto " + label(planned) + " · solde " + label(balance) + ". Décalage de l’échéancier local.", 4)
            elif sepa and local_plan != planned and not reversal:
                title = "Calendrier local différent de Qonto"
                add(FIN, title, prefix + "Échéances locales " + label(local_plan) + " · ordres Qonto " +
                    label(planned) + ". Vérifier les dates, les statuts et les paiements séparés.", 2 if delta else 3)
            if delta > 0:
                if direct and not mismatch and not warning:
                    add(FIN, "Ordres Qonto supérieurs au solde", prefix + "Ordres " + label(planned) +
                        " · solde " + label(balance) + ". Contrôler tout avoir ou règlement distinct avant intervention.", 1, delta)
                else:
                    add(FIN, "Échéancier à confirmer", prefix + ("Ordres Qonto " if sepa else "Échéances locales ") +
                        label(planned) + " · solde estimé " + label(balance) +
                        ". Vérifier les ordres, les rejets et les virements. Excédent non confirmé.",
                        1 if planned > total or not uncertain and not (mismatch or local_diff) else 2)
            elif direct and delta < 0 and local_plan == planned and not (warning or mismatch or reversal) and rejected:
                add(FIN, "Solde à rapprocher après rejet", prefix + "Ordres " + label(planned) +
                    " · solde " + label(balance) + ". Vérifier les autres moyens de paiement avant toute reprise.", 2)
            elif not sepa and not reversal and (rejected or verified) and planned and not (warning or mismatch or local_diff):
                add(FIN, "Lecture des ordres à compléter", prefix + "Historique bancaire ou rattachement incomplet. Vérifier les ordres actifs.", 3)
        elif planned:
            add(FIN, "Solde non vérifiable", prefix + "Échéances présentes sans règlement fiable. Contrôler les encaissements.", 2)
    if state in ISSUED and (qid or ref or state == "external_generated"):
        return total or 0
    return 0


def _check_funding(host, p, entries, rows, end, today, legacy, trace, ambiguous, bank, paid_elsewhere, add, metrics, observations, bank_at):
    """One potential gap per enrolment, regardless of split payers and duplicated copies."""
    remote, bank_state = bank
    price = money(p.get("training_price"))
    if price is None and not string(p.get("training_price")):
        price = money(p.get("montant_formation"))
    sale = money(p.get("sales_tracking_amount"))
    if price is None and sale:
        price = sale
    if price is not None and sale and sale != price:
        add(CRM, "Vente et prix de formation différents", "Prix saisi " + label(price) +
            " · vente suivie " + label(sale) + ". Vérifier la remise et les éventuels frais annexes.", 2)
        ambiguous = True
    cpf = money(host._cpf_invoice_amount(p)) or 0
    funded = sum(money(f.get("amount")) or 0 for f in entries)
    if not entries and price and not cpf:
        add(FIN, "Répartition du prix à renseigner",
            "Prix " + label(price) + ". Aucune part renseignée. Vérifier le financement et les éventuelles pièces externes.", 3)
    elif price is not None and price != cpf + funded:
        wording = "Parts non ventilées" if price > cpf + funded else "Parts au-dessus du prix"
        add(FIN, wording, "Prix " + label(price) + " · CPF " + label(cpf) + " · autres parts " + label(funded) +
            ". Vérifier les parts et les remises. Cet écart ne mesure pas un impayé.", 3 if legacy else 2, abs(price-cpf-funded))
    if billing_review.funding_review(p, entries, host.money_value_to_cents):
        ambiguous = True
    if price is not None and cpf + funded > price:
        ambiguous = True
    intended = max(price - cpf, 0) if price is not None else funded
    issues = set()
    seen = set()
    billed = 0
    cpf_doc = cpf_trace = False
    draft = False
    for row in rows:
        qid = bank_id(row)
        key = qid or string(row.get("qontoInvoiceNumber")) or string(row.get("id"))
        if key and key in seen:
            continue
        seen.add(key)
        actual = remote.get(qid)
        if actual:
            metrics["matched"] += 1
        elif qid:
            metrics["unmatched"] += 1
            if bank_state == "lu" and string(row.get("invoiceStatus")) not in CANCELLED:
                add(BANK, "Référence non retrouvée dans la liste Qonto",
                    "Vérifier la pièce et le dernier statut chez le fournisseur. Ne pas réémettre sans contrôle.", 3)
                issues.add("référence Qonto incertaine")
        stale = bool(actual and quality_sepa._newer(row, bank_at))
        if stale:
            issues.add("lecture Qonto antérieure")
        checked = observations.get(id(row))
        if checked is not None:
            metrics["sepa_incomplete" if checked.get("uncertain") else "sepa_checked"] += 1
        value = _check_line(host, row, actual, add, today, checked, stale,
                            ambiguous or bank_state != "lu" or paid_elsewhere)
        if host.is_cpf_billing_context(row):
            cpf_state = string((actual or {}).get("state") or row.get("invoiceStatus")).lower()
            cpf_doc |= bool(value or (cpf_state in ISSUED and (qid or row.get("qontoInvoiceNumber"))))
            cpf_trace |= bool(qid or row.get("qontoInvoiceNumber") or row.get("cpfWedofBillingState"))
            continue
        if string(row.get("creditNoteStatus")).lower() not in ("", "none", "not_requested", "not_applicable") or row.get("qontoCreditNoteId"):
            issues.add("avoir")
        if row.get("specificCase"):
            issues.add("cas spécifique")
        if row.get("invoiceStatus") == "external_generated":
            issues.add("émission externe")
        if row.get("invoiceStatus") == "draft" or row.get("qontoDraftId"):
            draft = True
        if actual and actual.get("conflict"):
            issues.add("montants Qonto à confirmer")
        if actual and actual["total"] != raw_cents(row.get("qonto_total_amount_cents")) and row.get("qonto_total_amount_cents") is not None:
            issues.add("total à rapprocher")
        if actual and actual["state"] in CANCELLED and row.get("invoiceStatus") not in CANCELLED:
            issues.add("statut bancaire différent")
        if qid and not value and row.get("invoiceStatus") != "draft" and row.get("invoiceStatus") not in CANCELLED:
            issues.add("pièce à qualifier")
        billed += value
    if not end or end >= today:
        return
    if cpf and not cpf_doc:
        add(BILL, "CPF · pièce à qualifier" if cpf_trace else "CPF · pièce non visible dans le suivi local",
            "Part CPF " + label(cpf) + ". L’émission est gérée hors de cet écran. Vérifier le service fait et la facture dans WEDOF. Aucune réémission ici.", 3)
    if paid_elsewhere:
        issues.add("pièce Chorus à rapprocher")
    if p.get("cash_payment_enabled") or p.get("cash_payment_settled"):
        issues.add("espèces")
    if p.get("qonto_invoice") and not rows:
        issues.add("historique à qualifier")
    if price is None and not funded and not cpf:
        add(BILL, "Tarif et financement absents", "Retrouver le contrat, le financeur et les pièces de la session.", 2, kind="unknown")
        return
    if price is not None and billed > intended and "avoir" not in issues:
        add(BILL, "Pièces au-dessus du prix hors CPF", "Comparer les factures, les avoirs et les éventuels frais annexes.", 2, billed-intended)
    gap = intended - billed
    if gap <= 0 and "avoir" in issues:
        add(BILL, "Facture et avoir à rapprocher", "Vérifier le montant net crédité et les pièces de remplacement. Hors cumul.", 2)
    if gap <= 0:
        return
    if legacy:
        issues.add("avant le suivi local")
    if ambiguous:
        issues.add("données à rapprocher")
    if issues:
        add(BILL, "Facturation à reconstituer", "Écart exclu du cumul • " + ", ".join(sorted(issues)) +
            ". Vérifier les justificatifs et le financeur.", 3 if legacy else 2, None, "excluded")
        return
    signal = trace in ("Heures déclarées", "Activité Digiforma")
    name = "Facturation partielle" if billed else "Aucune facture définitive liée"
    if draft:
        name += " · brouillon"
    add(BILL, name, "Attendu hors CPF " + label(intended) + " · pièces liées " + label(billed) +
        ". Vérifier présence, contrat, factures externes et avoirs avant toute action.",
        1 if signal else 2, gap, "activity" if signal else "calendar")


def _line_index(host, subset, registrations, note):
    raw = subset["billing_lines"]
    try:
        shown = host._billing_lines(subset)
    except DATA_ERRORS:
        # Keep the other sessions available even if a legacy record is malformed.
        shown = []
        existing = host._billing_existing_map(subset)
        splits = host.billing_invoice_parts.stored_financings(existing)
        cpf = host._existing_cpf_invoices_by_trainee(existing)
        for key, (s, p) in registrations.items():
            try:
                shown.extend(host.buildBillingLinesFromSessions([dict(s, trainees=[p])], existing,
                             cpf_by_trainee=cpf, split_financings=splits))
            except DATA_ERRORS:
                note(key, BILL, "Ligne illisible", "Vérifier les montants et le financement manuellement.", 1)
    index = defaultdict(list)
    line_keys = {l["id"] for l in shown}
    for l in shown:
        index[pair(l)].append(l)
    for l in raw:
        if l.get("id") not in line_keys and (bank_id(l) or l.get("qontoInvoiceNumber") or l.get("invoiceStatus") == "external_generated"):
            index[pair(l)].append(l)
    try:
        cpf_lines = host._cpf_wedof_invoice_lines(subset, shown)
    except DATA_ERRORS:
        note((), BILL, "Lecture CPF incomplète", "Vérifier les associations WEDOF et les références CPF.", 1)
        cpf_lines = []
    for row in cpf_lines:
        if not any(host.is_cpf_billing_context(x) and bank_id(x) and bank_id(x) == bank_id(row) for x in index[pair(row)]):
            index[pair(row)].append(row)
    for key, (_, p) in registrations.items():
        inv = p.get("qonto_invoice")
        if isinstance(inv, dict) and bank_id(inv) and not any(bank_id(x) == bank_id(inv) for x in index[key]):
            index[key].append(dict(inv, qontoInvoiceId=bank_id(inv),
                                   financingType="CPF" if host._legacy_qonto_invoice_is_cpf(inv) else "AUTRE",
                                   invoiceStatus=inv.get("qonto_invoice_status") or inv.get("invoiceStatus") or "",
                                   amount=inv.get("amount_ttc") or inv.get("amountTTC") or inv.get("amount")))
            note(key, BANK, "Ancienne pièce sur la fiche", "Vérifier son affectation au bon financeur.", 2)
    return index, shown


def _chorus(host, index, register, note, registrations, links, today):
    invoices, line_map = defaultdict(set), defaultdict(set)
    for k, lines in index.items():
        for line in lines:
            if bank_id(line):
                invoices[bank_id(line)].add(k)
            if line.get("id"):
                line_map[line["id"]].add(k)
    for link in links:
        wid = host.billing_chorus.wedof_key(host, link)
        if wid:
            line_map[wid].add((string(link.get("session_id")), string(link.get("trainee_id"))))
    uncertain = set()
    refs = Counter(string(d.get("number")).casefold() for _, _, d in register if d.get("number")
                   and string(d.get("state")).lower() not in CANCELLED)
    for line_id, qid, details in register:
        assigned = pair(details["assignment"]) if isinstance(details.get("assignment"), dict) else ("", "")
        target = assigned if all(assigned) else pair(details)
        keys = invoices.get(qid, set()) if qid else line_map.get(line_id, set())
        key = next(iter(keys)) if len(keys) == 1 else None
        actual = key or (target if target in registrations else ())
        ref = string(details.get("number"))
        prefix = (ref[:65] + " · ") if ref else ""
        if len(keys) > 1 or (all(target) and key and target != key):
            note(actual, CHORUS, "Affectations contradictoires", prefix + "Comparer les références et le dossier indiqué dans Chorus.", 1)
            uncertain.update(keys)
            uncertain.add(target)
        elif not actual or (qid and not key) or (details.get("document") and not key):
            if details.get("document") and all(assigned) and assigned in registrations and not qid:
                note(actual, CHORUS, "Facture importée et affectée", prefix +
                     "L’affectation manuelle est enregistrée. Pièce hors du calcul automatique.", 4)
            else:
                note(actual, CHORUS, "Pièce à rapprocher", prefix + "Vérifier la référence de la facture et le lien avec la fiche.", 2)
            if actual:
                uncertain.add(actual)
        status = string(details.get("state")).lower()
        if key:
            line = next((r for r in index.get(key, []) if (bank_id(r) == qid if qid else r.get("id") == line_id)), {})
            status = string(line.get("invoiceStatus") or status).lower()
        if status in CANCELLED:
            if details.get("deposited"):
                note(actual, CHORUS, "Dépôt sur pièce annulée", prefix + "Vérifier la suite du dépôt et l’avoir dans Chorus.", 2)
            continue
        if ref and refs[ref.casefold()] > 1:
            note(actual, CHORUS, "Numéro présent plusieurs fois", prefix + "Comparer les références et les dépôts.", 1)
        if details.get("deposited"):
            deposit, issued = day(details["deposited"]), day(details.get("issued"))
            if not deposit or deposit > today or (issued and deposit < issued) or status == "draft":
                note(actual, CHORUS, "Date de dépôt à contrôler", prefix + "Comparer la date de facture et l’accusé de réception.", 2)
            elif not string(details.get("reference")):
                note(actual, CHORUS, "Dépôt sans référence", prefix + "Dépôt renseigné le " +
                     deposit.strftime("%d/%m/%Y") + ". Compléter la référence à partir de l’accusé.", 3)
        elif status == "pending":
            note(actual, CHORUS, "Émission incertaine", prefix + "Retrouver la réponse de Qonto avant toute reprise.", 1)
        elif status != "draft" and (qid or ref or details.get("document") or key):
            note(actual, CHORUS, "Dépôt non renseigné", prefix + "Vérifier le dépôt et les éventuels rejets sur le portail.", 2)
    return uncertain


def _wedof(data, tenant, today, note, metrics):
    runs = [r for r in objects(data.get("wedof_automation_runs"))
            if _owned(r, tenant) and r.get("status") != "skipped_maintenance_window"]
    last = max(runs, key=lambda r: string(r.get("started_at") or r.get("finished_at")), default=None)
    if last:
        when = day(last.get("finished_at"))
        if last.get("status") in {"failed", "partial_success", "error"} or not when:
            note((), AUTO, "Dernier traitement WEDOF incomplet", "Vérifier les dossiers en échec et la fin du traitement.", 1)
        elif when < today - timedelta(days=1):
            note((), AUTO, "Dernière exécution WEDOF ancienne", "Dernier traitement enregistré le " +
                 when.strftime("%d/%m/%Y") + ". Vérifier la planification et le dernier compte rendu.", 2)
    current = {}
    for i, item in enumerate(objects(data.get("wedof_automation_status"))):
        if not _owned(item, tenant):
            continue
        key = string(item.get("external_id")) or i
        if key not in current or string(item.get("last_checked_at")) >= string(current[key].get("last_checked_at")):
            current[key] = item
    if current and not last:
        note((), AUTO, "Historique WEDOF indisponible", "Aucun traitement daté dans le journal local. Vérifier la synchronisation.", 2)
    failures = delays = 0
    for item in current.values():
        actions = {item[name].get("status") for name in ("entry_training", "service_done")
                   if isinstance(item.get(name), dict)}
        if actions & {"anomaly", "failed", "error"}:
            failures += 1
        elif "dry_run_due_late" in actions:
            delays += 1
    metrics["wedof"] = failures + delays
    if failures:
        note((), AUTO, "Entrée ou service fait WEDOF à revoir", f"{failures} dossier(s) avec anomalie enregistrée. Vérifier le dernier état WEDOF.", 2)
    if delays:
        note((), AUTO, "Échéances WEDOF en simulation", f"{delays} dossier(s) signalé(s) en simulation. Vérifier le statut réel avant toute déclaration.", 3)


def _detached_info(row, invoices, at):
    """Make an unlinked piece identifiable without guessing a learner from an amount or name."""
    identifier = bank_id(row)
    remote = invoices.get(identifier) if identifier and not quality_sepa._newer(row, at) else None
    local = string(row.get("invoiceStatus") or row.get("qonto_status")).lower()
    state = string((remote or {}).get("state") or local).lower()
    ref = string((remote or {}).get("number") or row.get("qontoInvoiceNumber") or row.get("invoiceNumber"))
    total = (remote or {}).get("total") or raw_cents(row.get("qonto_total_amount_cents") or row.get("qontoTotalAmountCents"))
    pieces = [ref[:80] or "Numéro non renseigné"]
    if not ref and len(identifier) >= 16 and identifier.replace("-", "").isalnum():
        pieces.append("fin de référence Qonto …" + identifier[-8:])
    elif not ref and string(row.get("id")).startswith("bill_") and len(string(row["id"])) == 29:
        pieces.append("fin de ligne locale …" + string(row["id"])[-8:])
    if total:
        pieces.append("total " + label(total))
    elif money(row.get("amount")):
        pieces.append("part locale " + label(money(row["amount"])))
    issued = day(row.get("qontoInvoiceCreatedAt") or row.get("createdAt"))
    if issued:
        pieces.append("création enregistrée le " + issued.strftime("%d/%m/%Y"))
    if state in CANCELLED:
        title = "Pièce annulée hors liste"
        action = "Vérifier l’annulation, les avoirs et les éventuels règlements."
    elif state == "draft" or (not state and row.get("qontoDraftId") and not row.get("qontoInvoiceId")):
        title = "Brouillon hors liste"
        action = "Rechercher une éventuelle facture définitive avant de reprendre ce brouillon."
    else:
        title = "Pièce hors de la liste de facturation"
        action = "Vérifier le rattachement au dossier et au financeur avant toute émission."
    paid = (remote or {}).get("paid") or raw_cents(row.get("qonto_amount_paid_cents") or row.get("qontoAmountPaidCents"))
    if paid:
        pieces.append("règlement enregistré " + label(paid))
    active = state in ISSUED or local in ISSUED or (ref and state not in CANCELLED and state != "draft")
    priority = 1 if active or paid or (remote or {}).get("conflict") or row.get("directDebitInstallments") else 2
    return title, " · ".join(pieces) + ". " + action, priority


def analyze(host, data, now, bank, chorus, backup_hours, *, sepa=None, bank_at=None):
    today = now.date()
    invoices, bank_state = bank
    register, chorus_state = chorus
    tenant = host.INTEGRALE_PARTNER_ID
    metrics = Counter(dict.fromkeys(("enrolled", "ended", "cancelled", "withdrawn", "sessions", "archived", "legacy",
                                     "matched", "unmatched", "linked", "duplicates", "unreadable"), 0))
    registrations, cards, warnings, crm = {}, {}, [], []
    active_keys, ambiguous, excluded = set(), set(), set()
    seen_sessions, seen_contacts = set(), defaultdict(list)
    subset = {"sessions": [], "billing_lines": [], "wedof_links": []}

    def note(key, area, title, action, priority=2, amount=None, kind=""):
        card = cards.get(key, {})
        warnings.append(dict(**card, domain=area, title=title, action=action, priority=priority,
                             amount=amount, kind=kind))

    lookup = host._cnaps_annuaire_snapshots(data)
    for s in data["sessions"]:
        if not isinstance(s, dict):
            metrics["unreadable"] += 1
            continue
        if not _owned(s, tenant) or host._is_wedof_leads_session(s):
            continue
        sid = string(s.get("id"))
        course = string(host._session_get(s, "training_type") or host._session_get(s, "name"))[:92]
        if not sid or sid in seen_sessions:
            note((), GROUP, "Session sans référence unique", course + " · vérifier l’identifiant et les reports.", 1)
            ambiguous.update(k for k in registrations if k[0] == sid)
            metrics["unreadable"] += 1
            continue
        seen_sessions.add(sid)
        metrics["sessions"] += 1
        people = []
        session_card = dict(sid=sid, course=course, archived=bool(s.get("archived")),
                            center=string(s.get("location") or s.get("centre") or s.get("city"))[:64])
        cards[(sid,)] = session_card
        session_start = day(host._session_get(s, "date_start"))
        session_end = day(host._session_get(s, "date_end"))
        if not session_start or not session_end or session_start > session_end:
            note((sid,), GROUP, "Période manquante ou inversée", "Vérifier les dates de cette session.", 2)
        cancelled = string(s.get("status")).lower() in CANCELLED or s.get("cancelled") is True
        count = 0
        for p in host._session_trainees_list(s):
            if not isinstance(p, dict):
                metrics["unreadable"] += 1
                continue
            if not _owned(p, tenant):
                continue
            key = sid, string(p.get("id"))
            if not key[1]:
                note((sid,), GROUP, "Inscription sans référence", "Identifier la fiche avant le rapprochement.", 1)
                metrics["unreadable"] += 1
                continue
            if key in registrations:
                note(key, GROUP, "Inscription répétée", "Même session et même référence. Comparer les fiches et les transferts.", 1)
                ambiguous.add(key)
                metrics["duplicates"] += 1
                continue
            people.append(p)
            registrations[key] = (s, p)
            card = dict(**session_card, tid=key[1], name=" ".join(string(p.get(k)) for k in ("first_name", "last_name")).strip()[:140])
            cards[key] = card
            if cancelled or host._trainee_registration_is_cancelled(p):
                metrics["cancelled"] += 1
                excluded.add(key)
                continue
            if host.afc_schedule.has_withdrawn(p):
                metrics["withdrawn"] += 1
                note(key, BILL, "Interruption de formation", "Comparer les heures réalisées, la prise en charge et les avoirs. Hors cumul.", 3, kind="excluded")
                excluded.add(key)
                continue
            active_keys.add(key)
            count += 1
            metrics["enrolled"] += 1
            metrics["archived"] += int(card["archived"])
            try:
                begin, finish = (day(v) for v in host._certificate_realization_dates(s, p))
                if not begin or not finish or finish < begin:
                    begin = finish = None
                    note(key, DOC, "Période individuelle à vérifier", "Contrôler les dates avant de produire un certificat.", 2)
                    ambiguous.add(key)
                card.update(start=begin.isoformat() if begin else "", end=finish.isoformat() if finish else "",
                            trace=evidence(p))
                if finish and finish < today:
                    metrics["ended"] += 1
                    if session_start and session_start < host.BILLING_START_DATE:
                        metrics["legacy"] += 1
                contact = string(p.get("crm_contact_id"))
                if contact:
                    seen_contacts[contact].append(key)
                    metrics["linked"] += 1
                    sale = money(p.get("sales_tracking_amount")) or money(p.get("training_price"))
                    crm.append(dict(ref=contact, sid=sid, tid=key[1], sale=sale))
                elif string(p.get("crm_source")) or money(p.get("sales_tracking_amount")):
                    note(key, CRM, "Référence CRM non renseignée",
                         "Une origine ou un montant commercial est enregistré. Vérifier le lien uniquement si la vente vient du CRM.", 3)
                _check_tasks(host, s, p, today, finish, lambda *args, **kw: note(key, *args, **kw))
                _check_documents(host, lookup, p, course, begin, finish, today, lambda *args, **kw: note(key, *args, **kw))
            except DATA_ERRORS:
                metrics["unreadable"] += 1
                ambiguous.add(key)
                note(key, DOC, "Contrôle administratif incomplet", "Examiner la fiche et ses champs historiques.", 2)
        capacity = raw_cents(s.get("capacity"))
        if capacity and count > capacity:
            note((sid,), GROUP, "Capacité dépassée", f"{count} inscriptions pour {capacity} places. Vérifier les changements de session.", 1)
        subset["sessions"].append(dict(s, trainees=people, stagiaires=[]))
    if getattr(host, "PERSIST_DIR", None):
        try:
            attachment_audit.audit(host.PERSIST_DIR, tenant, registrations, active_keys - ambiguous, note, metrics)
        except (OSError, RuntimeError, *DATA_ERRORS):
            metrics["unreadable"] += 1
            note((), DOC, "Contrôle des pièces incomplet", "Vérifier la lecture des fichiers.", 1, kind="attachment")

    for keys in seen_contacts.values():
        if len(keys) > 1:
            for key in keys:
                note(key, CRM, "Piste liée à plusieurs inscriptions", "Vérifier le parcours multiple ou le transfert. Hors cumul.", 2)
                ambiguous.add(key)
    subset["billing_lines"] = [deepcopy(l) for l in objects(data.get("billing_lines")) if _owned(l, tenant)]
    subset["wedof_links"] = [l for l in objects(data.get("wedof_links")) if _owned(l, tenant)
                             and (string(l.get("session_id")), string(l.get("trainee_id"))) in registrations]
    raw_counts = Counter(l.get("id") for l in subset["billing_lines"] if l.get("id"))
    for l in subset["billing_lines"]:
        if raw_counts[l.get("id")] > 1:
            ambiguous.add(pair(l))
            note(pair(l), BILL, "Référence de ligne répétée", "Rapprocher les versions avant toute nouvelle émission.", 1)
    index, shown = _line_index(host, subset, registrations, note)
    observations = quality_sepa.compare(host, index, (sepa or (None,))[0], today, bank_at)
    reviews = billing_review.collect(subset, shown, tenant, host.money_value_to_cents,
                                     describe_detached=lambda row: _detached_info(row, invoices, bank_at))
    for check in reviews:
        if check["kind"] == "receipt" and pair(check) in active_keys:
            continue  # Covered with the invoice status, receipts and schedule in _check_line.
        domain, title, action = REVIEW[check["kind"]]
        key = pair(check)
        if check["kind"] == "detached":
            note(key, domain, *check["details"])
        else:
            note(key, domain, title, (check["number"] + " · " if check["number"] else "") + action, 1)
        ambiguous.add(key)
    affected = _chorus(host, index, register, note, registrations, subset["wedof_links"], today)
    bank_keys = defaultdict(set)
    for key, rows in index.items():
        for row in rows:
            if bank_id(row):
                bank_keys[bank_id(row)].add(key)
    for keys in bank_keys.values():
        if len(keys) > 1:
            for k in keys:
                if k in registrations and not any(pair(c) == k and c["kind"] == "duplicate" for c in reviews):
                    note(k, BANK, "Référence de facture partagée",
                         "Plusieurs inscriptions portent cette référence. Vérifier les prises en charge groupées.", 2)
            ambiguous.update(keys)
    for key in sorted(excluded):
        for row in index[key]:
            qid = bank_id(row)
            remote = invoices.get(qid) or {}
            state = string(remote.get("state") or row.get("invoiceStatus")).lower()
            if not qid or state in CANCELLED or state == "draft":
                continue
            has_credit = bool(row.get("qontoCreditNoteId"))
            note(key, BANK, "Pièce à contrôler après sortie ou annulation",
                 string(row.get("qontoInvoiceNumber"))[:70] + " · " +
                 ("Avoir enregistré. Vérifier son montant." if has_credit else "Vérifier les heures réalisées, l’avoir et les échéances.") +
                 " Hors cumul.", 3 if has_credit else 2)
    for key in sorted(active_keys):
        s, p = registrations[key]
        card = cards[key]
        start = day(host._session_get(s, "date_start"))
        historic = not start or (start < host.BILLING_START_DATE and "VAE" not in card["course"].upper())
        try:
            if p.get("training_price") not in (None, "") and money(p["training_price"]) is None:
                raise ValueError
            _check_funding(host, p, host._financing_entries(p), index[key], day(card.get("end")), today,
                           historic, card.get("trace"), key in ambiguous, bank, key in affected,
                           lambda *args, **kw: note(key, *args, **kw), metrics, observations, bank_at)
        except DATA_ERRORS:
            metrics["unreadable"] += 1
            note(key, FIN, "Montants non vérifiables", "Vérifier les données de financement et les références. Hors cumul.", 1)
    if metrics["unreadable"]:
        note((), SECURITY, "Couverture partielle", "Contrôler les enregistrements incomplets ou non interprétables.", 1)
    if not metrics["enrolled"]:
        note((), SECURITY, "Aucune inscription active lue", "Vérifier la disponibilité de la source avant de conclure.", 1)
    if backup_hours is None or backup_hours < 0 or backup_hours > 48:
        note((), SECURITY, "Copie locale récente non retrouvée", "Vérifier les sauvegardes des dernières 48 h et tester la restauration sur copie.", 1)
    if bank_state != "lu":
        note((), BANK, "Factures Qonto à vérifier", "État de la lecture · " + bank_state +
             ". Les montants de la dernière synchronisation locale peuvent être anciens.", 2)
    if chorus_state != "lu":
        note((), CHORUS, "Registre local " + chorus_state, "Vérifier la disponibilité du registre et les reçus du portail.", 2)
    _wedof(data, tenant, today, note, metrics)
    warnings.sort(key=lambda r: (r["priority"], 0 if r["kind"] == "activity" else 1,
                                 -(r["amount"] or 0), r.get("end", ""), r.get("name", ""), r["title"]))
    explained = [r for r in warnings if r["priority"] == 4]
    return dict(rows=[r for r in warnings if r["priority"] != 4], explained=explained,
                sepa=sepa[1] if sepa else "non lue", stats=dict(metrics), domains=DOMAINS, crm=crm, bank=bank_state,
                bank_size=len(invoices), chorus=chorus_state, chorus_size=len(register),
                generated=now.isoformat(timespec="seconds"), backup=backup_hours, start=host.BILLING_START_DATE.isoformat())
