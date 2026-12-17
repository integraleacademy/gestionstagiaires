"""One funding pathway per enrolment, independent of the SSIAP/SST schedule."""
from copy import deepcopy
import re
import unicodedata

import afc_schedule
import alternance_conventions
from campus import INTEGRALE_PARTNER_ID
import ssiap_pathways
import ssiap_qualifications


def course(training):
    """Only initial security courses can be mixed. Never infer APS from MAC APS."""
    if training.get("partner_id") not in (None, "", INTEGRALE_PARTNER_ID) or afc_schedule.enabled(training):
        return ""
    kind = str(training.get("training_type") or training.get("type_formation") or training.get("type") or "").upper().strip()
    title = training.get("_ssiap_group_name") or training.get("name") or training.get("nom") or ""
    text = unicodedata.normalize("NFKD", f"{kind} {title}").encode("ascii", "ignore").decode().upper()
    if re.search(r"\b(?:MAC|AFC|VAE|PACK|RAN|RECYCLAGE|REMISE A NIVEAU|DESP|VTC)\b", text):
        return ""
    if len(set(re.findall(r"\b(APS|A3P|SSIAP)(?=\b|[123]\b)", text))) != 1:
        return ""
    if kind in {"APS", "A3P"}:
        return kind
    if (ssiap_pathways.level_one(training) and ssiap_qualifications.level(training) == 1
            and not ssiap_qualifications.maintenance(training)):
        return "SSIAP 1"
    return ""


def group_default(training):
    if training.get("_ssiap_group_name"):
        training = {**training, "name": training["_ssiap_group_name"]}
    return "alternance" if not afc_schedule.enabled(training) and alternance_conventions.enabled(training) else "standard"


def field(kind):
    # Keep one authoritative field, including for APS clients predating mixed groups.
    return "aps_pathway" if kind == "APS" else "enrolment_pathway"


def selected(training, person=None):
    if person:
        kind = course(training)
        if kind:
            value = person.get(field(kind))
            if value in ("standard", "alternance"):
                return value
    return group_default(training)


def options(training, *, cpf=False):
    kind = course(training)
    if not kind:
        return {}
    return {"standard": f"{kind} classique (hors alternance)", "alternance": "Parcours alternance",
            "default": "standard" if cpf else group_default(training), "field": field(kind)}


def creation(training, payload):
    """Old APS-only forms and new enrolment forms can coexist during deployment."""
    kind = course(training)
    requested = payload.get("enrolment_pathway")
    if payload.get("aps_pathway") is not None:
        if requested is not None or kind != "APS" or group_default(training) != "alternance":
            raise ValueError("Le choix du parcours APS est indisponible pour cette session.")
        requested = payload["aps_pathway"]
    if requested is not None and (not kind or requested not in ("standard", "alternance")):
        raise ValueError("Choisissez un parcours disponible pour cette formation.")
    if not kind:
        return {}
    if payload.get("edof_folder"):
        if requested == "alternance":
            raise ValueError("Un dossier CPF importé depuis EDOF doit rester en parcours classique.")
        requested = "standard"
    return {field(kind): requested or group_default(training)}


# Never zero the course fee, an employer contribution, a payment or an invoice.
PERSONAL = ("personal_amount", "cpf_amount", "personal_financing_amount",
            "montant_financement_personnel", "montant_personnel", "montant_cpf")
FUNDING = (*PERSONAL, "cpf_validated", "financement_status", "financing_validation_manual_mode",
           "financing_validation_manual_status")


def funded(person):
    for key in PERSONAL:
        if key in person or key in ("personal_amount", "cpf_amount"):
            person[key] = "0"
    person.pop("cpf_validated", None)
    person.update(financement_status="validated")
    person.pop("financing_validation_manual_mode", None)
    person.pop("financing_validation_manual_status", None)


def check_funding(host, data, training, person):
    """Only uncommitted amounts can be moved out of the funding plan."""
    if (person.get("edof_registration") or person.get("cpf_validated")
            or any(isinstance(row, dict) and row.get("active") and row.get("session_id") == training["id"]
                   and row.get("trainee_id") == person["id"] for row in data.get("wedof_links") or [])):
        raise ValueError("Un dossier CPF est associé. Vérifiez le lien CPF avant de passer en alternance.")
    if any(person.get(key) for key in ("cash_payment_enabled", "cash_payment_installments", "cash_payment_settled",
                                       "qonto_direct_debit_mandate_id", "qonto_invoice", "qonto_invoice_id")):
        raise ValueError("Vérifiez les paiements, le mandat ou la facture de cette fiche avant de passer en alternance.")
    for item in person.get("financings") or []:
        if isinstance(item, dict) and str(item.get("type") or item.get("financing_type") or "").upper() in (
                "CPF", "PERSONNEL", "PERSONAL") and host._money(item.get("amount") or item.get("amount_ttc")):
            raise ValueError("Un financement personnel ou CPF est déjà enregistré. Vérifiez-le dans Financement.")
    for line in data.get("billing_lines") or []:
        if not isinstance(line, dict) or line.get("sessionId") != training["id"] or line.get("traineeId") != person["id"]:
            continue
        if line.get("partner_id") not in (None, "", INTEGRALE_PARTNER_ID):
            continue
        if str(line.get("financingType") or "").upper() == "AUTRE":
            continue
        if host._financial_status(line) in {"cancelled", "canceled", "deleted"}:
            continue
        if (host._financial_status(line) not in ("", "not_invoiced") or any(line.get(k) for k in (
                "qontoInvoiceId", "qontoDraftId", "invoiceGeneratedAt", "directDebitInstallments",
                "qontoMandateId", "qonto_direct_debit_mandate_id", "manualPayments", "qontoBankTransfers"))):
            raise ValueError("Une facture ou un paiement personnel ou CPF existe. Vérifiez le suivi financier avant de changer de parcours.")


def change(host, data, training, person, requested):
    kind = course(training)
    if not kind or requested not in ("standard", "alternance"):
        raise ValueError("Ce parcours ne peut pas être choisi pour cette formation.")
    if host._trainee_registration_is_cancelled(person):
        raise ValueError("Cette inscription est annulée.")
    previous = selected(training, person)
    if previous == requested:
        return
    if person.get("company_convention"):
        raise ValueError("Une convention entreprise est active. Vérifiez-la avant de changer de parcours.")
    if host._convention_offer_lock(dict(person)) == "pending":
        raise ValueError("Annulez la demande de signature en cours avant de changer de parcours.")
    if requested == "alternance":
        check_funding(host, data, training, person)
        person["funding_before_alternance"] = {k: deepcopy(person[k]) for k in FUNDING if k in person}
        funded(person)
    else:
        snapshot = person.pop("funding_before_alternance", None)
        if isinstance(snapshot, dict):
            for k in FUNDING:
                person.pop(k, None)
            person.update({k: snapshot[k] for k in FUNDING if k in snapshot})
        else:
            person.pop("financing_validation_manual_mode", None)
            person.pop("financing_validation_manual_status", None)
            person["financement_status"] = "soon"
    person[field(kind)] = requested
    if requested == "standard" and not isinstance(snapshot, dict) and not host._money(person.get("training_price")):
        fee = host._session_training_price(training, person)
        if fee is not None:
            person["training_price"] = fee
    person["updated_at"] = person["enrolment_pathway_changed_at"] = host._now_iso()
    labels = options(training)
    host.append_trainee_history_event(person, "Parcours du stagiaire modifié",
                                      f"{labels[previous]} → {labels[requested]}", "status")
