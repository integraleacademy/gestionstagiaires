"""Read session registration independently of catalogue publication."""
import re

from edof_directory import normalized


# Field names, never values, may be included in the existing schema diagnostics.
BOOL_FIELDS = frozenset({
    "openToRegistration", "openedForRegistration", "isOpenForRegistration", "registrationOpen",
    "isOpenToRegistration", "openForRegistration", "isOpen", "isOpened", "open", "opened",
    "openToRegistrations", "openForRegistrations", "isRegistrationOpen", "registrationsOpen",
    "isOpenedForRegistration", "isOpenedToRegistration", "openedToRegistration", "registrationOpened",
    "openToSubscription", "openForSubscription", "isOpenForSubscription", "isOpenToSubscription",
    "openedForSubscription", "openedToSubscription", "isSubscriptionOpen", "subscriptionOpen",
    "openToEnrollment", "openForEnrollment", "openForEnrolment", "isEnrollmentOpen",
    "isSessionOpenForRegistration", "sessionOpenToRegistration", "sessionRegistrationOpen",
    "isInscriptionOpen", "openForInscription", "isOpenToInscription", "openToInscription",
    "isOpenedForSubscription", "isOpenedToSubscription", "subscriptionOpened", "isSubscriptionOpened",
    "ouvertInscription", "ouverteInscription", "inscriptionOuverte", "ouvertAuxInscriptions",
    "ouvertALInscription", "ouverteALInscription", "ouvertureInscription",
})
STATE_FIELDS = frozenset({"registrationState", "registrationStatus", "registrationStatusCode",
                          "subscriptionState", "subscriptionStatus", "enrollmentStatus", "statutInscription"})
OPEN = {"open", "opened", "ouvert", "ouverte", "open for registration", "open to registration"}
CLOSED = {"close", "closed", "ferme", "fermee", "not open", "non ouverte", "non ouvert"}


def signals(record):
    answers = set()
    for field in BOOL_FIELDS.intersection(record):
        value = record[field]
        if type(value) is bool:
            answers.add("open" if value else "closed")
    for field in STATE_FIELDS.intersection(record):
        value = record[field]
        if isinstance(value, str):
            word = normalized(value)
            if word in OPEN | CLOSED:
                answers.add("open" if word in OPEN else "closed")
    # Only explicit registration codes carry information here. ACTIVE is
    # a publication state and can remain unchanged after registration closes.
    code = normalized(str(record.get("statusCode") or ""))
    if code in ("registration open", "open for registration", "open to registration"):
        answers.add("open")
    if code in ("registration closed", "closed for registration", "closed to registration"):
        answers.add("closed")
    return answers


def from_record(record):
    answers = signals(record)
    return answers.pop() if len(answers) == 1 else "unknown"


def from_caption(text):
    # The portal uses both a standalone badge and a longer accessible label.
    # An operation ("Ouvrir", "Fermer") is not a status badge.
    text = normalized(text)
    if re.search(r"\b(?:non|pas|plus|jamais) ouvert(?:e?s?)\b", text):
        return "closed"
    closed = re.search(r"\b(?:fermees?|cloturees?|inscriptions? (?:fermes?|clotures?))\b", text)
    opened = re.search(r"\b(?:ouvertes?|inscriptions? ouverts?|ouvert (?:a l|aux) inscriptions?)\b", text)
    if bool(closed) == bool(opened):
        return "unknown"
    return "closed" if closed else "open"
