"""Read-only quality checks. One candidate per registration, never per instalment."""
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

import billing_review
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


def _check_documents(host, data, s, p, course, start, end, today, add):
    if not start or start > today + timedelta(days=30):
        return
    if not host.dossier_is_complete(p, course, start.isoformat()):
        add(DOC, "Dossier administratif incomplet", "Contrôler les justificatifs requis et leur validation.", 3)
    if course.upper().startswith(("APS", "A3P")):
        docs = [d for d in objects(p.get("documents")) if d.get("key") == "cnaps_doc"]
        proof = any(string(d.get("status")).upper() == "CONFORME" for d in docs)
        nub = host._cnaps_trainee_nub(p)
        key = host._cnaps_public_annuaire_status_key(p.get("last_name"), nub)
        status = (data.get("cnaps_public_annuaire_statuses") or {}).get(key) if nub else None
        recent = host._cnaps_saved_result(status) or {}
        titles = objects(recent.get("active_titles")) or objects(recent.get("titles"))
        limits = [day(t.get("valid_until") or t.get("date_fin_validite")) for t in titles]
        if day(p.get("cnaps_valid_until")):
            limits.append(day(p["cnaps_valid_until"]))
        priority = 1 if (not end or end >= today) and start <= today + timedelta(days=7) else 2
        if limits and all(limits) and max(limits) < start:
            add(CNAPS, "Validité antérieure à l’entrée",
                "Dernière échéance connue le " + max(limits).strftime("%d/%m/%Y") + ". Vérifier l’activité, le titre ou la dispense.", priority)
        elif not host._cnaps_is_accepted(string(p.get("cnaps"))) or not proof:
            add(CNAPS, "Autorisation ou justificatif à confirmer",
                "Contrôler la pièce et le statut pour l’activité à la date d’entrée, y compris en cas de report.", priority)
        elif not limits or not all(limits):
            add(CNAPS, "Validité non vérifiable", "Comparer la date du titre à la date d’entrée et vérifier l’activité.", 3)
    sent = day(p.get("attestation_fin_aps_sent_at"))
    if sent and end and sent < end:
        add(DOC, "Attestation envoyée avant la fin prévue", "Comparer la période individuelle, les heures réalisées et la pièce.", 2)


def _check_tasks(p, today, add):
    sig = p.get("convention_signature") or p.get("convocation_signature") or {}
    if isinstance(sig, dict) and any(sig.get(k) for k in ("last_error", "signature_email_last_error",
                                                         "signed_pdf_recovery_error", "last_status_sync_error")):
        add(AUTO, "Erreur de signature ou de récupération", "Vérifier le dernier événement Yousign et la présence du PDF.", 2)
    due = day(p.get("convocation_auto_scheduled_at"))
    if not p.get("convocation_aps_sent_at"):
        if p.get("convocation_aps_last_error"):
            add(AUTO, "Échec de convocation signalé", "Contrôler les envois et l’adresse du destinataire.", 2)
        elif due and due < today and not p.get("convocation_auto_disabled"):
            add(AUTO, "Convocation prévue sans envoi enregistré", "Vérifier si l’envoi était attendu et consulter le journal.", 2)
    for code, name in (("entree", "d’entrée"), ("fin", "de fin")):
        prefix = "attestation_" + code + "_aps_"
        if p.get(prefix + "last_error") and not p.get(prefix + "sent_at"):
            add(AUTO, "Erreur d’attestation " + name, "Consulter le journal avant tout nouvel envoi.", 2)


def _scheduled(host, line):
    schedule = host._effective_sepa_installments(deepcopy(line))
    return sum(money(r.get("amount")) or 0 for r in schedule
               if string(r.get("status")).lower() in {"scheduled", "pending", "planned", "processing",
                                                      "in_progress", "submitted", "created", "programmé", "upcoming"})


def _check_line(host, row, actual, add):
    state = string(row.get("invoiceStatus") or row.get("qonto_status")).lower()
    qid = bank_id(row)
    total = raw_cents(row.get("qonto_total_amount_cents")) or money(row.get("amount"))
    paid = raw_cents(row.get("qonto_amount_paid_cents"))
    number_ref = string(row.get("qontoInvoiceNumber"))[:70]
    prefix = f"{number_ref} · " if number_ref else ""
    if actual:
        if actual["total"] != total or (paid is not None and actual["paid"] is not None and paid != actual["paid"]):
            add(BANK, "Écart entre Qonto et la fiche", prefix + "Comparer les montants et règlements de la facture dans Qonto.", 1)
        if (actual["state"] in CANCELLED | {"draft"}) != (state in CANCELLED | {"draft"}):
            add(BANK, "Statuts de facture contradictoires", prefix + "Vérifier la pièce active avant toute relance.", 1)
        state, total = actual["state"], actual["total"]
        if actual["paid"] is not None:
            paid = actual["paid"]
    if row.get("qontoBankTransferSyncWarning") or row.get("qontoSyncError"):
        add(BANK, "Synchronisation à contrôler", prefix + "Comparer les virements reçus et la pièce enregistrée.", 2)
    if row.get("qontoDirectDebitSyncWarning") or row.get("qontoDuplicateDebitWarning"):
        add(FIN, "Prélèvements à rapprocher", prefix + "Contrôler le mandat et les échéances dans Qonto.", 1)
    planned = _scheduled(host, row)
    if state in CANCELLED:
        if paid or planned:
            add(BANK, "Échéance ou paiement sur pièce annulée", prefix + "Rechercher le remboursement et les ordres actifs.", 1)
        return 0
    if paid is not None and total is not None:
        if paid > total:
            add(BANK, "Encaissement supérieur au total", prefix + "Contrôler l’affectation des règlements.", 1, paid - total)
        if planned > max(0, total - paid):
            add(FIN, "Trop programmé", prefix + "Échéances actives " + label(planned) +
                " pour un solde de " + label(max(0, total - paid)) + ". Vérifier les ordres avant intervention.", 1,
                planned - max(0, total - paid))
    if state in ISSUED and (qid or number_ref or state == "external_generated"):
        return total or 0
    return 0




def _check_funding(host, p, entries, rows, end, today, legacy, trace, ambiguous, bank, paid_elsewhere, add, metrics):
    """One potential gap per enrolment, regardless of split payers and duplicated copies."""
    remote, bank_state = bank
    price = money(p.get("training_price"))
    sale = money(p.get("sales_tracking_amount"))
    if price is None and sale:
        price = sale
    if price is not None and sale and sale != price:
        add(CRM, "Vente et prix de formation différents", "Prix saisi " + label(price) +
            " · vente suivie " + label(sale) + ". Vérifier la remise et les éventuels frais annexes.", 2)
        ambiguous = True
    cpf = money(host._cpf_invoice_amount(p)) or 0
    funded = sum(money(f.get("amount")) or 0 for f in entries)
    if billing_review.funding_review(p, entries, host.money_value_to_cents):
        ambiguous = True
    if price is not None and price != cpf + funded:
        add(FIN, "Prix et financements différents", "Prix " + label(price) + " · financements " +
            label(cpf + funded) + " dont CPF " + label(cpf) + ". Vérifier le contrat et les parts.", 2, abs(price - cpf - funded))
        if cpf + funded > price:
            ambiguous = True
    intended = max(price - cpf, 0) if price is not None else funded
    issues = set()
    seen = set()
    billed = 0
    cpf_doc = False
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
        value = _check_line(host, row, actual, add)
        if host.is_cpf_billing_context(row):
            cpf_doc |= bool(value)
            continue
        if string(row.get("creditNoteStatus")).lower() not in ("", "none", "not_requested", "not_applicable") or row.get("qontoCreditNoteId"):
            issues.add("avoir")
        if row.get("specificCase"):
            issues.add("cas spécifique")
        if row.get("invoiceStatus") == "external_generated":
            issues.add("émission externe")
        if row.get("invoiceStatus") == "draft" or row.get("qontoDraftId"):
            draft = True
        if actual and actual["state"] in CANCELLED and row.get("invoiceStatus") not in CANCELLED:
            issues.add("statut bancaire différent")
        if qid and not value and not draft and row.get("invoiceStatus") not in CANCELLED:
            issues.add("pièce à qualifier")
        billed += value
    if not end or end >= today:
        return
    if cpf and not cpf_doc:
        add(BILL, "CPF sans facture définitive retrouvée", "Vérifier le service fait et la pièce WEDOF. Ne pas réémettre depuis le circuit général.", 2, cpf)
    if paid_elsewhere:
        issues.add("pièce Chorus à rapprocher")
    if p.get("cash_payment_enabled") or p.get("cash_payment_settled"):
        issues.add("espèces")
    if p.get("qonto_invoice") and not rows:
        issues.add("historique à qualifier")
    if price is None and not funded and not cpf:
        add(BILL, "Tarif et financement absents", "Retrouver le contrat, le financeur et les pièces de la session.", 2, kind="unknown")
        return
    if price is not None and billed > intended:
        add(BILL, "Pièces au-dessus du prix hors CPF", "Comparer les factures, les avoirs et les éventuels frais annexes.", 2, billed-intended)
    gap = intended - billed
    if gap <= 0:
        return
    if legacy:
        issues.add("avant le suivi local")
    if ambiguous:
        issues.add("données à rapprocher")
    if issues:
        add(BILL, "Facturation à reconstituer", "Écart exclu du cumul • " + ", ".join(sorted(issues)) +
            ". Vérifier les justificatifs et le financeur.", 2, gap, "excluded")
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


def _chorus(index, register, note, registrations):
    invoices = {bank_id(l): (k, l) for k, lines in index.items() for l in lines if bank_id(l)}
    line_map = {l["id"]: (k, l) for k, lines in index.items() for l in lines if l.get("id")}
    uncertain = set()
    refs = Counter(string(d.get("number")).casefold() for _, _, d in register if d.get("number"))
    for line_id, qid, details in register:
        if not isinstance(details, dict):
            continue
        assignment = details.get("assignment") or {}
        assigned = pair(assignment) if isinstance(assignment, dict) else ("", "")
        origin = pair(details)
        target = assigned if all(assigned) else origin
        ref = string(details.get("number"))
        key, line = invoices.get(qid, (None, {})) if qid else line_map.get(line_id, (None, {}))
        actual = key or target
        if actual not in registrations:
            actual = ()
        prefix = (ref[:65] + " · ") if ref else ""
        if all(target) and key and target != key:
            note(actual, CHORUS, "Affectations contradictoires", prefix + "Comparer la pièce et le dossier indiqué dans Chorus.", 1)
            uncertain.update((target, key))
        if not actual or (qid and not key) or (details.get("document") and not key):
            note(actual, CHORUS, "Pièce à rapprocher", prefix + "Confirmer le stagiaire, la session et la correspondance avec la facture.", 2)
            if actual:
                uncertain.add(actual)
        status = string(line.get("invoiceStatus") if line else details.get("state")).lower()
        if ref and refs[ref.casefold()] > 1:
            note(actual, CHORUS, "Numéro présent plusieurs fois", prefix + "Comparer les références et les dépôts.", 1)
        if status in CANCELLED:
            continue
        if details.get("deposited"):
            if not details.get("reference"):
                note(actual, CHORUS, "Dépôt sans référence", prefix + "Retrouver l’accusé de réception et le statut du portail.", 3)
        elif status == "pending":
            note(actual, CHORUS, "Émission incertaine", prefix + "Retrouver la réponse de Qonto avant toute reprise.", 1)
        elif status != "draft" and (qid or ref or bank_id(line) or details.get("document")):
            note(actual, CHORUS, "Dépôt non renseigné", prefix + "Contrôler le dépôt et les éventuels rejets dans Chorus Pro.", 2)
    return uncertain


def analyze(host, data, now, bank, chorus, backup_hours):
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
                elif p.get("crm_source") or p.get("sales_tracking_amount"):
                    note(key, CRM, "Vente locale sans référence CRM", "Vérifier la piste commerciale et son origine.", 3)
                _check_tasks(p, today, lambda *args, **kw: note(key, *args, **kw))
                _check_documents(host, data, s, p, course, begin, finish, today, lambda *args, **kw: note(key, *args, **kw))
            except DATA_ERRORS:
                metrics["unreadable"] += 1
                ambiguous.add(key)
                note(key, DOC, "Contrôle administratif incomplet", "Examiner la fiche et ses champs historiques.", 2)
        capacity = raw_cents(s.get("capacity"))
        if capacity and count > capacity:
            note((sid,), GROUP, "Capacité dépassée", f"{count} inscriptions pour {capacity} places. Vérifier les changements de session.", 1)
        subset["sessions"].append(dict(s, trainees=people, stagiaires=[]))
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
    for check in billing_review.collect(subset, shown, tenant, host.money_value_to_cents):
        domain, title, action = REVIEW[check["kind"]]
        key = pair(check)
        note(key, domain, title, (check["number"] + " · " if check["number"] else "") + action, 1)
        ambiguous.add(key)
    affected = _chorus(index, register, note, registrations)
    bank_keys = defaultdict(set)
    for key, rows in index.items():
        for row in rows:
            if bank_id(row):
                bank_keys[bank_id(row)].add(key)
    for keys in bank_keys.values():
        if len(keys) > 1:
            ambiguous.update(keys)
    for key in sorted(excluded):
        if any(bank_id(r) and string(r.get("invoiceStatus")).lower() not in CANCELLED for r in index[key]):
            note(key, BANK, "Pièce active après sortie ou annulation", "Vérifier l’avoir et les échéances. Hors cumul.", 2)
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
                           lambda *args, **kw: note(key, *args, **kw), metrics)
        except DATA_ERRORS:
            metrics["unreadable"] += 1
            note(key, FIN, "Montants non vérifiables", "Vérifier les données de financement et les références. Hors cumul.", 1)
    if metrics["unreadable"]:
        note((), SECURITY, "Couverture partielle", "Contrôler les enregistrements incomplets ou non interprétables.", 1)
    if not metrics["enrolled"]:
        note((), SECURITY, "Aucune inscription active lue", "Vérifier la disponibilité de la source avant de conclure.", 1)
    if backup_hours is None or backup_hours > 48:
        note((), SECURITY, "Copie locale récente non retrouvée", "Vérifier les sauvegardes des dernières 48 h et tester la restauration sur copie.", 1)
    if bank_state != "lu":
        note((), BANK, "Lecture Qonto " + bank_state, "Les montants de la dernière synchronisation locale peuvent être anciens.", 2)
    if chorus_state != "lu":
        note((), CHORUS, "Registre local " + chorus_state, "Vérifier la disponibilité du registre et les reçus du portail.", 2)
    runs = objects(data.get("wedof_automation_runs"))
    if runs:
        last = runs[-1]
        if last.get("status") in {"failed", "partial_success", "error"} or not last.get("finished_at"):
            note((), AUTO, "Dernier traitement WEDOF incomplet", "Vérifier les dossiers en échec et la fin du traitement.", 1)
        elif (day(last.get("finished_at")) or date.min) < today - timedelta(days=1):
            note((), AUTO, "Dernière exécution WEDOF ancienne", "Contrôler la planification et le dernier compte rendu.", 2)
    for item in objects(data.get("wedof_automation_status")):
        if any((item.get(name) or {}).get("status") in ("anomaly", "dry_run_due_late", "failed", "error")
               for name in ("entry_training", "service_done") if isinstance(item.get(name), dict)):
            metrics["wedof"] += 1
    if metrics["wedof"]:
        note((), AUTO, "Entrée ou service fait WEDOF à revoir", f"{metrics['wedof']} dossier(s) signalé(s). Consulter le suivi WEDOF avant action.", 2)
    warnings.sort(key=lambda r: (r["priority"], 0 if r["kind"] == "activity" else 1,
                                 -(r["amount"] or 0), r.get("end", ""), r.get("name", ""), r["title"]))
    return dict(rows=warnings, stats=dict(metrics), domains=DOMAINS, crm=crm, bank=bank_state,
                bank_size=len(invoices), chorus=chorus_state, chorus_size=len(register),
                generated=now.isoformat(timespec="seconds"), backup=backup_hours, start=host.BILLING_START_DATE.isoformat())
