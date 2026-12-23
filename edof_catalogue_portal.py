"""Read the EDOF catalogue tree, then interact with one verified session at most.

No API route is invented for an operation. Only the portal's own form may
issue a single, scoped request, after a fresh match on all three identifiers.
"""
from datetime import date, datetime
from zoneinfo import ZoneInfo
import json
from pathlib import Path
import re
import secrets
import time
import unicodedata
from urllib.parse import parse_qsl, unquote, urlsplit

from edof_academy_catalogue import course_key
from edof_catalogue import SNAPSHOT, key
from edof_catalogue_pages import Pages, TOTAL
from edof_directory import normalized, session_date
from edof_readonly_test import SIRET
from edof_throttle import PortalThrottled
import edof_registration_status as registration_status

DOM = Path(__file__).with_name("edof_catalogue_dom.js").read_text(encoding="utf-8")
REGISTRATION_MENU = Path(__file__).with_name("edof_registration_menu.js").read_text(encoding="utf-8")
ORIGIN = "https://of.moncompteformation.gouv.fr"
MONTHS = "janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre".split()
DATE = re.compile(r"\b(?:(\d{4})[.-](\d\d)[.-](\d\d)|(\d{1,2})(?:er)?[ ./-]+([a-z]+|\d{1,2})\.?[ ./-]+(\d{4}))\b")
COURSES = {"APS", "A3P", "DIRIGEANT initial", "SSIAP 1", "SSIAP 1 + SST", "SSIAP 2", "SSIAP 3"}
IDENTIFIER = re.compile(r"[\w.()+@/-]{1,140}")
MENU = {"create":"Dupliquer", "delete": "Supprimer", "update": "Modifier", "open": "Ouvrir à l’inscription", "close": "Fermer à l’inscription"}
# Diagnostics contain only fixed schema names and counts. No catalogue values,
# response text, query strings, identifiers or authentication information.
SCHEMA = frozenset(("items content data results numberOfItems totalElements totalCount numberOfPages "
                    "trainings trainingActions actions sessions trainingSessions offers trainingActionList "
                    "actionList sessionList trainingSessionList formation listeActions listeSessions "
                    "id externalId internalId reference code title name intitule label siret "
                    "trainingId trainingActionId actionId sessionId currentState state status "
                    "city zipCode address location trainingPlace startDate endDate sessionStartDate "
                    "sessionEndDate dateDebut dateFin open opened isOpen isOpened numberOfSessions "
                    "numberOfActions registrationState registrationStatus beginDate pagination page paging pageInfo "
                    "pageNumber pageSize totalPages total totalItems totalResults totalTrainings hasNext last "
                    "first size number totalNumberOfTrainings totalNumberOfElements totalNumberOfPages "
                    "actionState trainingState currentStatus "
                    "sessionState sessionStatus registrationOpen openToRegistration openedForRegistration "
                    "isOpenForRegistration validationStatus isActive isArchived active archived statusCode "
                    "isOpenToRegistration publicationState openForRegistration stateCode accessible "
                    "nbTrainings nbResults max count").split()) | registration_status.BOOL_FIELDS | registration_status.STATE_FIELDS


def shape(obj, depth=0):
    if depth > 7:
        return set()
    if isinstance(obj, list):
        return shape(obj[0],depth+1) if obj else set()
    if not isinstance(obj,dict):
        return set()
    names = SCHEMA.intersection(obj)
    result = set(names)
    for k in names:
        if isinstance(obj[k],(dict,list)):
            result.update(shape(obj[k],depth+1))
    return result


class Incomplete(Exception):
    pass


def dates(line):
    text = ''.join(c for c in unicodedata.normalize("NFD", line.lower()) if not unicodedata.combining(c))
    values = []
    for year, month, day, d, m, y in DATE.findall(text):
        try:
            if not year:
                year, day = y, d
                month = m if m.isdigit() else next(i for i, name in enumerate(MONTHS, 1) if len(m) >= 3 and name.startswith(m))
            values.append(date(int(year), int(month), int(day)).isoformat())
        except (ValueError, StopIteration):
            continue
    return tuple(values) if len(values) == 2 and values[0] <= values[1] else ("", "")


def city(line):
    text = normalized(line)
    candidates = [site for site, pattern in (("puget", r"\b(?:puget|83480|carreou)\b"),
                                             ("paris", r"\b(?:paris|75002|poissonniere)\b"),
                                             ("arpajon", r"\b(?:aurillac|arpajon|15130)\b")) if re.search(pattern, text)]
    return candidates[0] if len(candidates) == 1 else ""


def session_row(offer, action, item):
    line = re.sub(r"\b(?:id|identifiant(?: interne)?)\s*:\s*" + re.escape(item["ref"]), "", item["line"], flags=re.I)
    status = normalized(line)
    state = next((name for name in ("active", "validee", "brouillon", "archivee")
                  if re.search(r"\b" + name + r"\b", status)), "unknown")
    registration = registration_status.from_caption(line)
    start, end = dates(line)
    return dict(offer=offer["ref"], action=action["ref"], ref=item["ref"], course=offer["course"],
                city=city(action["line"]) or city(offer["line"]), start=start, end=end,
                state=state, registration=registration)


def one(locator):
    visible = locator.filter(visible=True)
    visible.first.wait_for(state="visible", timeout=5000)
    if visible.count() != 1:
        raise Incomplete
    return visible


def label(text):
    return re.compile(r"^\s*" + re.escape(text).replace("’", "['’]") + r"\s*$", re.I)


def enrich_status(expected, visible, operation):
    """A collapsed list may omit the badge shown on the actual session.

    Never permit a changed date, centre, identifier or previously known state.
    For date edits and duplication only, allow the unique visible card to
    supply a missing positive state. Do not copy drafts or archived sessions.
    """
    updated=dict(expected)
    if operation in ("update","create") and visible.get("state") in ("validee","active"):
        if expected["state"]=="unknown":
            updated["state"]=visible["state"]
        if expected["registration"]=="unknown" and visible["registration"] in ("open","closed"):
            updated["registration"]=visible["registration"]
    return updated if visible==updated else None


def scope(url):
    return url.startswith(ORIGIN + "/espace-prive/")


FORM_IDS=frozenset(("id","sessionId","sessionIdentifier","trainingSessionId","idSession",
                    "externalId","internalId","idInterne","reference","sessionReference","identifier",
                    "idFormationSession","sessionExternalId","sessionInternalId","newSessionId"))
VALIDATION_FLAGS={
    "validate":"true","valid":"true","validated":"true","validation":"true","validateSession":"true",
    "isValid":"true","isValidated":"true","toValidate":"true","isValidation":"true",
    "draft":"false","isDraft":"false","saveAsDraft":"false","asDraft":"false",
}


def native_form_address(url,prefix,method,body,intent,verified):
    """Recognise the French portal's validated session form only.

    The native POST uses a separate provider identifier (no database id).
    PUT carries both identifiers and the unchanged state of an existing
    session. Never change the upstream request or invent an endpoint.
    """
    operation=intent["operation"]
    if not isinstance(body,dict) or not verified or not url.startswith(ORIGIN+prefix):
        return None
    row=intent["row"]
    if enrich_status(row,verified,operation)!=verified:
        return None
    parts=urlsplit(url)
    if parts.fragment or not parts.query or "&" in parts.query:
        return None
    try:
        pairs=parse_qsl(parts.query,keep_blank_values=True,strict_parsing=True,max_num_fields=1)
    except ValueError:
        return None
    if len(pairs)!=1:
        return None
    name,value=pairs[0]
    # Exactly one lifecycle parameter on the portal's own Valider or
    # Enregistrer les modifications request, never a registration action.
    if (not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,55}",name)
            or not re.search(r"status|statut|state|lifecycle|validation|target|actionType|^mode$",name,re.I)
            or re.search(r"inscri|register|registrat|open|close|activat|publish|broadcast|folder|delete|archive|offer|trainingstatus|actionstatus",name,re.I)):
        return None
    path=[unquote(x) for x in parts.path[len(prefix):].strip("/").split("/")]
    if path[:2]==["organisms","current"]:
        path=path[2:]
    if len(path) not in (5,6) or path[::2]!=["trainings","actions","sessions"]:
        return None
    target=parts._replace(query="").geturl()
    if not all(session_date(body.get(k))==intent[f] for k,f in (("beginDate","start"),("endDate","end"))):
        return None
    if operation=="create":
        if (method!="POST" or len(path)!=5 or value!="VALIDATED" or "session" in body
                or verified["state"] not in ("validee","active")):
            return None
        ref=intent["reference"]
        # The reference must occur once as a top-level provider identifier.
        # Neither the contact/address nor free text can count as an id.
        keys=[k for k,v in body.items() if isinstance(v,str) and v in (ref,SIRET+"_"+ref)]
        if (len(keys)!=1 or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}",keys[0])
                or not re.search(r"id|ref|code|identifier|number|numero|key|identifi|custom|provider",keys[0],re.I)
                or re.search(r"contact|place|address|location|details|info|description|comment|email|phone|action|training|offer|source",keys[0],re.I)):
            return None
        # Use the verified identifier field directly. All parent, id, date
        # and non-opening checks still apply to the unmodified browser POST.
        if not allows_creation(target,prefix,method,body,intent,provider_key=keys[0]):
            return None
    elif operation=="update":
        if (method!="PUT" or len(path)!=6 or match_path(target,prefix,row)!=""
                or value!={"active":"ACTIVE","validee":"VALIDATED"}.get(verified["state"])
                or not all(k in body for k in ("id","trainingId","actionId"))
                or not allows_body("update","",method,body,intent)):
            return None
        if flags(body)["state"] not in ("unknown",verified["state"]):
            return None
        if registration_status.signals(body) - {verified["registration"]}:
            return None
    else:
        return None
    return target


def form_params(url, reference=None):
    """Allow only an exact session reference and explicit validation flags.

    The native duplicate form may send its identifier in the query and
    its two dates in the JSON document. Never forward a changed reference,
    unknown command, duplicate parameter, or enrolment flag.
    """
    parsed=urlsplit(url)
    try:
        pairs=parse_qsl(parsed.query,keep_blank_values=True,strict_parsing=True,max_num_fields=4)
    except ValueError:
        return None
    if parsed.fragment or len(dict(pairs))!=len(pairs):
        return None
    ref_seen=False
    for name,value in pairs:
        if name in FORM_IDS and reference and value==reference and not ref_seen:
            ref_seen=True
        elif name in VALIDATION_FLAGS and value==VALIDATION_FLAGS[name]:
            continue
        elif name in ("status","statusCode","sessionStatus","sessionStatusCode","state") and value in (
                "VALIDATED","VALID","VALIDEE","validated","valid","validee"):
            continue
        else:
            return None
    return parsed._replace(query="").geturl(),ref_seen


def form_url(url, reference=None):
    parsed=form_params(url,reference)
    return parsed[0] if parsed else url


def match_path(url, prefix, row, *, witnessed=()):
    """Bind the resource to all three references or a private, verified detail."""
    if not url.startswith(ORIGIN + prefix):
        return None
    target = urlsplit(url)
    if target.query or target.fragment or any("/" in row[k] or row[k] in (".", "..") for k in ("ref","offer","action")):
        return None
    parts = [unquote(v) for v in target.path[len(prefix):].strip("/").split("/")]
    if any("/" in part or part in ("", ".", "..") for part in parts):
        return None
    if parts[:2] == ["organisms", "current"]:
        parts = parts[2:]
    if parts[:1] in (["catalogue"], ["catalog"]):
        parts = parts[1:]
    session_id = "_".join((SIRET, row["offer"], row["action"], row["ref"]))
    if len(parts) >= 6 and parts[0] in ("trainings", "training-offers", "offers") and parts[2] in ("actions","training-actions"):
        if (parts[1] not in {row["offer"], SIRET+"_"+row["offer"]} or
                parts[3] not in {row["action"], SIRET+"_"+row["action"], "_".join((SIRET, row["offer"], row["action"]))}):
            return None
        parts = parts[4:]
        accepted = {session_id, row["ref"], SIRET+"_"+row["ref"]}
    else:
        accepted = {session_id} | set(witnessed)
    if len(parts) not in (2,3) or parts[0] not in ("sessions", "training-sessions") or parts[1] not in accepted:
        return None
    return parts[2] if len(parts) == 3 else ""


def allows_body(operation, suffix, method, body, intent):
    if operation == "delete":
        return method == "DELETE" and not suffix and body in (None, {})
    if operation in ("open", "close"):
        return method in ("POST", "PUT", "PATCH") and suffix in (operation, operation+"-registration", operation+"-registrations") and body in (None, {})
    if operation != "update" or method not in ("PUT", "PATCH") or suffix or not isinstance(body, dict):
        return False
    data = body.get("session", body)
    if not isinstance(data, dict):
        return False
    row = intent["row"]
    full = "_".join((SIRET, row["offer"], row["action"], row["ref"]))
    for fields, permitted in (
        (("id","sessionId","externalId"), (full, row["ref"], SIRET+"_"+row["ref"])),
        (("trainingId","offerId"), (row["offer"], SIRET+"_"+row["offer"])),
        (("trainingActionId","actionId"), (row["action"], SIRET+"_"+row["action"],
                                           "_".join((SIRET,row["offer"],row["action"])))),
    ):
        if any(str(data[k]) not in permitted for k in fields if k in data):
            return False
    for keys, expected in ((("sessionStartDate", "startDate", "beginDate", "dateDebut"), "start"),
                           (("sessionEndDate", "endDate", "dateFin"), "end")):
        found = [data[k] for k in keys if k in data]
        if len(found) != 1 or session_date(found[0]) != intent[expected]:
            return False
    return True


def allows_creation(url, prefix, method, body, intent, *, provider_key=None):
    """Only the verified duplicate form can add one new, unopened session.

    Both parents must be explicit, either in the URL or in the body. Never
    PUT the source, publish an offer, or accept an unscoped session id.
    """
    if method!="POST" or not isinstance(body,dict) or not url.startswith(ORIGIN+prefix):
        return False
    row=intent["row"]
    new_ref=intent["reference"]
    params=form_params(url,new_ref)
    if params is None:
        return False
    clean_url,ref_in_query=params
    target=urlsplit(clean_url)
    if (new_ref.casefold()==row["ref"].casefold() or not re.fullmatch(r"[a-zA-Z0-9]{1,32}",new_ref)
            or any("/" in row[k] or row[k] in (".","..") for k in ("offer","action","ref"))):
        return False
    parts=[unquote(p) for p in target.path[len(prefix):].strip("/").split("/")]
    if parts[:2]==["organisms","current"]:
        parts=parts[2:]
    if parts[:1] in (["catalogue"],["catalog"]):
        parts=parts[1:]
    if not parts or parts[-1] not in ("sessions","training-sessions"):
        return False
    parent="_".join((row["offer"],row["action"]))
    full_parent=SIRET+"_"+parent
    offers=(row["offer"],SIRET+"_"+row["offer"])
    actions=(row["action"],SIRET+"_"+row["action"],parent,full_parent)
    nested=(len(parts)==5 and parts[0] in ("trainings","training-offers","offers") and parts[1] in offers
            and parts[2] in ("actions","training-actions") and parts[3] in actions)
    scoped=len(parts)==3 and parts[0] in ("actions","training-actions") and parts[1] in (parent,full_parent)
    if len(parts)!=1 and not (nested or scoped):
        return False
    data=body.get("session",body)
    if not isinstance(data,dict):
        return False
    ids=FORM_IDS|{provider_key} if provider_key else FORM_IDS
    parents=(("trainingId","offerId"),("trainingActionId","actionId"))
    if not (any(k in data or k in body for k in ids) or (nested and ref_in_query)) or (not nested and not scoped and not all(
            any(k in data for k in fields) for fields in parents)):
        return False
    for obj in (body,data):
        for fields, valid in ((ids,(new_ref,SIRET+"_"+new_ref,full_parent+"_"+new_ref)),
                              (parents[0],offers),(parents[1],actions),(("siret",),(SIRET,))):
            if any(obj[k] not in valid for k in fields if k in obj):
                return False
        if ("open" in registration_status.signals(obj) or any(obj.get(k) not in (False,None)
                for k in registration_status.BOOL_FIELDS | {"published","isActive","active"})):
            return False
        if any(normalized(str(obj[k])) in ("active","ouverte","ouvert","opened","open","published")
               for k in ("state","status","statusCode","registrationState","registrationStatus") if k in obj):
            return False
    return allows_body("update","","PUT",data,{**intent,"row":dict(row,ref=new_ref)})


def pick(row, *fields):
    for name in fields:
        val = row.get(name)
        if isinstance(val, (str,int)) and not isinstance(val,bool) and str(val).strip():
            return str(val).strip()
    return ""


def object_reference(obj, specific):
    if pick(obj, "siret") not in ("", SIRET):
        return ""
    for field in ("externalId","internalId","idInterne","reference",specific,"id"):
        ref = pick(obj,field)
        if not ref:
            continue
        if re.match(r"^\d{14}_", ref) and not ref.startswith(SIRET+"_"):
            return ""
        ref = ref.removeprefix(SIRET+"_")
        if IDENTIFIER.fullmatch(ref):
            return ref
    return ""


def children_of(obj, *fields):
    if not isinstance(obj, dict):
        return []
    for field in fields:
        value = obj.get(field)
        if isinstance(value,dict):
            value = value.get("items") or value.get("content")
        if isinstance(value,list):
            return [r for r in value if isinstance(r,dict)]
    return []


def offer_total(payload, count):
    """Read totals only on the list envelope, never on a training or an action."""
    numbers = set()
    def collect(obj, depth):
        if not isinstance(obj, dict) or depth > 4:
            return
        for field in TOTAL:
            n = obj.get(field)
            if type(n) is int and n >= count:
                numbers.add(n)
        for field in ("content","data","result","trainings","pagination","page","paging","pageInfo","meta","metadata"):
            collect(obj.get(field),depth+1)
    collect(payload,0)
    return numbers.pop() if len(numbers) == 1 else None


def location_of(obj):
    if not isinstance(obj,dict):
        return ""
    fields = [pick(obj,k) for k in ("city","zipCode","postalCode","name","cityName","ville","codePostal","address","address1")]
    for field in ("address","location","trainingLocation","trainingPlace","trainingAddress","place","lieuFormation"):
        nested = obj.get(field)
        if isinstance(nested,dict):
            fields.append(location_of(nested))
    return city(" ".join(fields))


def course_of(title, reference):
    name = course_key(title)
    # These are recognised, distinct pathways. course_key deliberately
    # returns no initial qualification for them. Do not treat them as
    # unknown initial offers, even if the reference names a SSIAP level.
    title_text = normalized(title)
    if re.search(r"\bmodules? complementaires?\b",title_text):
        return "Module complémentaire"
    if re.search(r"\bpar equivalences?\b",title_text):
        return "Par équivalence"
    # The catalogue title can describe the same occupation for a MAC and
    # for the initial qualification. Do not mix their sessions or controls.
    ref = normalized(reference).replace(" ","")
    if name in ("APS","A3P") and (re.fullmatch(r"mac(?:aps|apr|a3p)(?:sst)?(?:20\d\d)?",ref)
            or re.search(r"\bmac\b|\bmaintien (?:et )?actualisation\b|\brecyclage\b",normalized(title))):
        return "MAC "+name
    if name and name not in ("SSIAP","SST"):
        return name
    # Some catalogue titles only spell out the qualification. Keep combined
    # courses, renewals and refresher courses separate from the initial ones.
    label = normalized(title+" "+reference)
    if re.search(r"recycl|remise a niveau|\bran\b|\brec\b|equivalence|\bmac\b|\bpack\b|\bvae\b",label):
        return name
    match = re.fullmatch(r"ssiap\s*([123])(?:\s*(sst))?",normalized(reference))
    if match and not re.search(r"\baps\b|prevention et de securite",label):
        return "SSIAP "+match[1]+(" + SST" if match[2] or re.search(r"\bsst\b|sauveteur secouriste",label) else "")
    if not name and re.fullmatch(r"(?:tfp\s*|cqp\s*)?aps",normalized(reference)):
        return "APS"
    return name


def flags(item):
    state = normalized(pick(item,"sessionState","sessionStatus","currentState","currentStatus","state","status","statut",
                            "stateCode","statusCode","validationStatus","publicationState"))
    state = {"active":"active","activated":"active","valid":"validee","validated":"validee",
             "validee":"validee","draft":"brouillon","brouillon":"brouillon","archived":"archivee",
             "archivee":"archivee"}.get(state,"unknown")
    if item.get("isArchived") is True or item.get("archived") is True:
        state = "archivee"
    elif state=="unknown" and (item.get("active") is True or item.get("isActive") is True):
        state = "active"
    return dict(state=state, registration=registration_status.from_record(item))


def collection(body, stage):
    data = body
    for nested in ("content","data","result"):
        if isinstance(data,dict) and isinstance(data.get(nested),dict) and not data.get("trainings"):
            data = data[nested]
    names = {"offers":("trainings","formations","offers"),"actions":("actions","trainingActions"),
             "sessions":("trainingSessions","sessions")}
    return data if isinstance(data,list) else children_of(data,*names[stage],"items","content","results")


def from_payload(body):
    """Only records actually delivered with the official catalogue GET.
    A nested response gives presence evidence even for collapsed UI sections.
    It cannot prove absence and never identifies a control for writing.
    """
    sources = body if isinstance(body,list) else children_of(body,"items","content","trainings","formations","offers","data","results")
    if not sources and isinstance(body,dict):
        sources = [body]
    for offer in sources:
        if not isinstance(offer,dict):
            continue
        title = pick(offer,"title","trainingTitle","name","label","intitule","intituleFormation")
        offer_id = object_reference(offer, "trainingId")
        course = course_of(title,offer_id)
        if course not in COURSES or not offer_id:
            continue
        for action in children_of(offer,"actions","trainingActions","trainingActionList","actionList","listeActions"):
            action_id=object_reference(action,"trainingActionId")
            if not action_id:
                continue
            place=location_of(action) or city(title)
            for item in children_of(action,"sessions","trainingSessions","sessionList","trainingSessionList","listeSessions"):
                ref = object_reference(item,"sessionId")
                start=session_date(pick(item,"sessionStartDate","startDate","beginDate","dateDebut","dateDebutSession"))
                end=session_date(pick(item,"sessionEndDate","endDate","dateFin","dateFinSession"))
                if not ref or not start or not end or end < start:
                    continue
                yield dict(offer=offer_id,action=action_id,ref=ref,course=course,city=place,start=start,end=end,**flags(item))


def catalogue_target(page, diag):
    # The portal renders the mobile and desktop menus at once. The official
    # list link remains present even when neither submenu is expanded.
    links = page.locator('a[href]').evaluate_all("""links => links.map(a=>[a.href,
        [a.textContent,a.title,a.getAttribute('aria-label')].filter(Boolean).join(' ')])""")
    choices = {}
    counts = [0,0,0,0]
    for href, description in links:
        parsed = urlsplit(href)
        route = parsed.fragment.rstrip("/")
        if not (href.startswith(ORIGIN+"/espace-prive/html/#/") and not parsed.query
                and re.fullmatch(r"/[a-zA-Z-]+(?:/[a-zA-Z-]+){0,4}",route)):
            continue
        label_text, path = normalized(description), normalized(route)
        if "catalog" not in label_text and "catalog" not in path:
            continue
        counts[0] += 1
        if re.search(r"\b(?:ajout\w*|modif\w*|edit\w*|suppr\w*|creer|creation|create|new|add|duplicate|archiv\w*|"
                     r"saisir|saisie|import\w*|export\w*|histori\w*|aide|guide|gerer les imports|telecharg\w*|bilan|suivi|"
                     r"detail\w*|rejet\w*|certifica\w*|habilitation\w*|modeles?|indicateurs?|depot|deposer)\b", label_text+" "+path):
            continue
        counts[1] += 1
        score = 0
        if re.search(r"\b(?:voir|visualiser|afficher|consulter|acceder|gerer)\s+(?:le |la |mon |au |mes |les )?(?:catalogue|offres|formations|liste)\b",label_text):
            score = 5
        elif re.search(r"\b(?:liste|list|consultation|consulter|recherche|search|gestion|affichage|voir|offres|formations|trainings|offers)\b",path) and "catalog" in path:
            score = 4
        elif re.fullmatch(r"(?:mon |le )?catalogue(?: de formations?| d offres?)?",path):
            score = 3
        elif "catalog" in path and "catalogue" in label_text:
            score = 2
        if score:
            counts[2] += 1
            choices[href] = max(score, choices.get(href,0))
    best = [url for url,score in choices.items() if score == max(choices.values())]
    counts[3] = len(best)
    diag["navigation"] = counts
    return best[0] if len(best)==1 else None


class Catalogue:
    def __init__(self, page, spec, vault, prefix, checkpoint, *, client=None):
        self.page, self.spec, self.vault, self.prefix = page, spec, vault, prefix
        self.checkpoint = checkpoint
        self.intent = spec["intent"]
        self.operation = self.intent["operation"]
        self.armed = self.sent = False
        self.workspace_denied = False
        self.last_expansion = None
        self.request_key = self.status = None
        self.reads = 0
        self.diag_reads = 0
        self.total = None
        self.witnessed = set()
        self.headers, self.descriptions, self.places, self.by_action = {}, {}, {}, {}
        self.current_offer = self.current_action = None
        self.captured = {}
        self.observed_rows = {}
        self.diag = dict(stage="menu", reads=0, pages=0, sessions=0, offers=0, actions=0)
        self.deadline = time.monotonic() + 275
        self.today = datetime.now(ZoneInfo("Europe/Paris")).date().isoformat()
        self.pages = Pages(ORIGIN+prefix,client,self.guard,self.diag)
        self.action_ids = {}
        self.parent_lines = {}
        self.offer_counts = {}
        self.action_counts = {}
        self.unpaged = {}
        self.sibling_cards = {}
        self.conflicts = set()
        self.failed_lists = set()

    def metrics(self):
        return {**self.diag, "reads":self.reads, "private_reads":self.diag_reads, "sent":self.sent, "status":self.status}

    def capture(self, response):
        if response.status in (401,403,429) and response.url.startswith(ORIGIN + "/"):
            self.workspace_denied = True
        if response.request.method != "GET" or not response.url.startswith(ORIGIN + self.prefix):
            return
        tail = urlsplit(response.url).path[len(self.prefix):].lower()
        if response.status!=200:
            if (self.operation == "create" and self.diag["stage"] == "operation"
                    and not self.sent and response.status >= 400
                    and re.search(r"trainings?|actions?|sessions?", tail)):
                self.diag["form_read_status"] = response.status
            if (response.status>=400 and self.pages.safe(response.url)
                    and self.diag["stage"] in ("actions","sessions") and self.current_offer):
                part = self.diag["stage"]
                pair = (self.current_offer["ref"],(self.current_action or {}).get("ref"))
                self.failed_lists.add(pair)
                self.diag.setdefault("errors",[]).append([part,response.status,self.current_offer["course"]])
                if response.status not in (404,500) or len(self.failed_lists)>=3:
                    self.pages.stopped = True
            return
        self.diag_reads += 1
        if not re.search(r"trainings?|offres?|catalog|actions?|sessions?|offers?|formations?", tail) or "registration-folders" in tail:
            return
        self.reads += 1
        # The total of the offer list helps detect collapsed or paginated results.
        reading_total = self.diag["stage"] == "offers" and self.total is None
        stage = self.diag["stage"]
        # response.body() may finish after the next card has opened.
        # Associate this GET with the stage and parents at response time.
        source, item = self.current_offer, self.current_action
        report = self.diag.setdefault("schema", {})
        try:
            raw = response.body()
            if len(raw) > 4000000:
                return
            body = json.loads(raw)
            if stage not in report:
                report[stage] = sorted(shape(body))
            if reading_total and isinstance(body, dict) and isinstance(body.get("items"), list) and type(body.get("numberOfItems")) is int:
                self.total = body["numberOfItems"]
                self.diag["total"] = self.total
            if stage not in ("actions","sessions") or (source and (stage=="actions" or item)):
                self.capture_descriptions(body,response.request,stage=stage,source=source,item=item)
            if self.operation != "check":
                self.witness(body)
            elif stage in ("offers","pagination","actions","sessions"):
                for entry in from_payload(body):
                    self.captured[key(entry)] = entry
                self.diag["nested"] = len(self.captured)
        except Exception:
            pass

    def capture_descriptions(self, body, request=None, *, stage=None, source=None, item=None):
        """Read a successful list and validate every parent link before use."""
        stage = stage or self.diag["stage"]
        if stage == "pagination":
            stage = "offers"
        if stage not in ("offers","actions","sessions"):
            return
        candidates = collection(body,stage)
        if not candidates or not all(isinstance(obj,dict) for obj in candidates):
            return
        if stage=="offers":
            total = offer_total(body,len(candidates))
            if total is not None and candidates:
                if self.total is not None and total != self.total:
                    self.diag["total_changed"] = True
                self.total = self.diag["total"] = total
            self.diag["list_size"] = len(candidates)
            known = 0
            for obj in candidates:
                ref = object_reference(obj,"trainingId")
                title = pick(obj,"title","trainingTitle","label","name")
                if ref and title:
                    self.descriptions[ref] = title
                    known += 1
            if known and request and self.operation=="check":
                self.pages.remember("offers",request,(),len(candidates))
            return
        source = source or self.current_offer
        if not source or source["course"] not in COURSES:
            return
        offer = source["ref"]
        self.diag[stage+"_size"] = len(candidates)
        if stage=="actions":
            for obj in candidates:
                ref = object_reference(obj,"trainingActionId")
                parent = pick(obj,"trainingId").removeprefix(SIRET+"_")
                if not ref or parent!=offer:
                    continue
                self.action_ids.setdefault(offer,set()).add(ref)
                location = location_of(obj)
                if location:
                    self.places[(offer,ref)] = location
                if request and self.operation=="check":
                    self.pages.remember("actions",request,(offer,),len(candidates))
            return
        item = item or self.current_action
        if not item:
            return
        action = item["ref"]
        place = self.places.get((offer,action)) or city(item["line"]) or city(source["line"])
        if not place:
            place = city(re.sub(r"(paris|puget|arpajon)",r" \1 ",action,flags=re.I))
        if isinstance(body,list) and self.operation=="check" and all(
                pick(obj,"trainingId").removeprefix(SIRET+"_")==offer and
                pick(obj,"trainingActionId","actionId").removeprefix(SIRET+"_") in (action,offer+"_"+action)
                for obj in candidates):
            witness = request or (self.pages.examples.get("sessions") or (None,))[0]
            if witness and not urlsplit(witness.url).query:
                self.unpaged[(offer,action)] = len(body)
        for raw in candidates:
            parent_id = pick(raw,"trainingActionId","actionId").removeprefix(SIRET+"_")
            offer_id = pick(raw,"trainingId").removeprefix(SIRET+"_")
            if ((parent_id and parent_id not in (action,offer+"_"+action)) or (offer_id and offer_id!=offer)
                    or (not request and (not parent_id or not offer_id))):
                continue
            ref = object_reference(raw,"sessionId")
            start = session_date(pick(raw,"startDate","beginDate","sessionStartDate","dateDebut","dateDebutSession"))
            end = session_date(pick(raw,"endDate","sessionEndDate","dateFin","dateFinSession"))
            if ref and start and end and end >= start:
                entry = dict(offer=offer,action=action,ref=ref,start=start,end=end,
                             course=source["course"],city=place,**flags(raw))
                self.by_action.setdefault((offer,action),{})[ref] = entry
                if self.operation=="check":
                    self.captured[key(entry)] = entry
                    if request and parent_id and offer_id:
                        self.pages.remember("sessions",request,(offer,action),len(candidates))

    def additional_lists(self):
        """Recover collapsed or off-screen rows for a presence check only."""
        if self.operation!="check" or not self.pages.examples:
            return
        known = len(self.descriptions)
        if known and (known < self.total if self.total is not None else known>=10):
            for index in range(1,12):
                extra = self.pages.more("offers",index=index)
                if not extra:
                    break
                self.capture_descriptions(extra,stage="offers")
                if len(self.descriptions)==known or (self.total is not None and len(self.descriptions)>=self.total):
                    break
                known = len(self.descriptions)
                if len(collection(extra,"offers")) < self.pages.examples["offers"][2]:
                    break
        self.diag["listed"] = len(self.descriptions)
        for ref,title in self.descriptions.copy().items():
            course = course_of(title,ref)
            if course not in COURSES:
                continue
            source = dict(ref=ref,course=course,line=title)
            if ref not in self.action_ids and self.offer_counts.get(ref)!=0 and (ref,None) not in self.failed_lists:
                actions = self.pages.more("actions",(ref,))
                if actions:
                    self.capture_descriptions(actions,stage="actions",source=source)
            for action in sorted(self.action_ids.get(ref,())):
                pair = ref,action
                if pair in self.by_action or self.action_counts.get(pair)==0 or pair in self.failed_lists:
                    continue
                sessions = self.pages.more("sessions",pair)
                if (sessions==[] and pair in self.pages.empty_actions and pair not in self.unpaged
                        and pair not in self.action_counts):
                    self.unpaged[pair]=0
                elif pair not in self.action_counts:
                    self.diag["counterless_list"]=[course, type(sessions).__name__ if type(sessions) in
                        (list,dict) else "unknown",len(collection(sessions,"sessions")) if sessions else 0]
                if sessions:
                    item = dict(ref=action,line=self.parent_lines.get(pair,""))
                    self.capture_descriptions(sessions,stage="sessions",source=source,item=item)
        self.diag["nested"] = len(self.captured)

    def witness(self, data, depth=0):
        # EDOF can expose an establishment-scoped session ID without the
        # parent IDs in its URL. Only accept it after the portal itself tied
        # it to the selected offer, action and original dates in this read.
        if depth > 7:
            return
        if isinstance(data, list):
            for entry in data:
                self.witness(entry, depth+1)
        if not isinstance(data, dict):
            return
        row = self.intent["row"]
        session_id = data.get("sessionId") or data.get("id")
        if (session_id in (row["ref"], SIRET+"_"+row["ref"])
                and data.get("trainingId") in (row["offer"], SIRET+"_"+row["offer"])
                and (data.get("trainingActionId") or data.get("actionId")) in (row["action"], SIRET+"_"+row["action"])
                and all(data[f] in (row["action"], SIRET+"_"+row["action"])
                        for f in ("actionId","trainingActionId") if f in data)
                and pick(data,"siret") in ("", SIRET)
                and session_date(data.get("sessionStartDate") or data.get("startDate") or data.get("beginDate")) == row["start"]
                and session_date(data.get("sessionEndDate") or data.get("endDate")) == row["end"]):
            self.witnessed.add(session_id)
        for value in data.values():
            if isinstance(value, (dict,list)):
                self.witness(value, depth+1)

    def allows_simulation(self, request):
        return False

    def operation_shape(self,request,data):
        # Fixed vocabulary and predicates only. Never log a request body,
        # a URL, a parameter value, or a reference from the catalogue.
        words={"organisms","current","catalogue","catalog","trainings","actions","training-actions",
               "sessions","session","training-sessions","offers","validate","creation","duplicate",
               "edit","create","update","open","close","registration","check","validate-session"}
        parsed=urlsplit(request.url)
        path=parsed.path[len(self.prefix):] if request.url.startswith(ORIGIN+self.prefix) else ""
        pieces=[unquote(p) for p in path.strip("/").split("/")]
        fields=SCHEMA|FORM_IDS|{"session","siret","isActive","isOpenToRegistration","guaranteed","status","state",
                       "trainingActionId","identifier","code","registration","externalId","trainingSessionId"}
        row=self.intent["row"]
        details=data.get("session",data) if isinstance(data,dict) else {}
        visible=sorted(fields.intersection(details)) if isinstance(details,dict) else []
        desired=self.intent.get("reference",row["ref"])
        def category(value):
            return next((k for k,s in (("offer",row["offer"]),("action",row["action"]),("session",desired),
                ("source",row["ref"]),("parent","_".join((row["offer"],row["action"]))),
                ("full","_".join((row["offer"],row["action"],desired))))
                if isinstance(value,str) and value in (s,SIRET+"_"+s)), "other")
        keys=fields|set(VALIDATION_FLAGS)|{"mode","isCreation","isUpdate","isDuplicate","duplicate",
             "isDuplication","action","statusCode","sessionStatusCode","sourceSessionId","draftMode",
             "validationMode","creationMode","isToValidate","trainingSession","isToBeValidated",
             "finalize","validateTrainingSession","toBeValidated","sessionCode","sessionRef","ref",
             "codeSession","isDraftMode","session","idExterne","referenceId","isValidatedSession",
             "targetStatus","newStatus","newStatusCode","targetStatusCode","requestedStatus","nextStatus",
             "statusToSet","sessionState","statusToApply","desiredStatus","expectedStatus","targetState",
             "customId","customIdentifier","customSessionId","sessionCustomId","internalReference",
             "externalReference","technicalId","providerId","idProvider","functionalId","idOf","idOF",
             "trainingCustomId","actionCustomId","sessionKey","sessionInternalIdentifier","sessionExternalIdentifier"}
        def safe_key(k):
            return k if k in keys else "other"
        def kind(v):
            if isinstance(v,str) and v in ("true","false","VALIDATED","VALID","VALIDEE","DRAFT","ACTIVE","CREATE","UPDATE"):
                return v
            if isinstance(v,dict):
                return "object"
            if isinstance(v,list):
                return "array"
            return category(v)
        def identity_fields(obj):
            return [[safe_key(k),kind(v)] for k,v in obj.items() if k in keys or category(v)!="other"][:22] if isinstance(obj,dict) else []
        self.diag["attempt"]={"params":[[safe_key(k),kind(v)] for k,v in parse_qsl(parsed.query,keep_blank_values=True)[:6]],
                "outer":identity_fields(data),"inner":identity_fields(details) if data is not details else [],
                "key_patterns":[[len(k),[w for w in ("id","ref","code","status","state","target","session","key","valid","provider","custom","identifier","number","technical","internal","external","stage","action","statut","current","life","transition","mode","of") if w in k.lower()]]
                                for k in ([k for k,_ in parse_qsl(parsed.query)] + ([k for k,v in data.items() if category(v)=="session"] if isinstance(data,dict) else []))[:5]],
                "dates":[session_date(details.get(k))==self.intent.get(field)
                         for k,field in (("beginDate","start"),("endDate","end"))] if isinstance(details,dict) else [],
                "route":[s if s in words else category(s) for s in pieces[:10]],
                "method":request.method if request.method in ("POST","PUT","PATCH","DELETE") else "other",
                "query":bool(parsed.query),"fields":visible,
                "ids":{k:category(details[k]) for k in visible if k.lower().endswith("id")}}

    def allows(self, request):
        if (not self.armed or self.sent or self.operation == "check" or time.time() >= self.spec["expires"]
                or request.resource_type not in ("xhr", "fetch")):
            return False
        try:
            if request.frame != self.page.main_frame or not scope(request.frame.url):
                return False
            data=request.post_data_json if request.post_data else None
            self.operation_shape(request,data)
            native=False
            if (self.operation in ("create","update") and self.diag.get("step")=="save"
                    and self.diag.get("date_fields")==2 and self.diag.get("choices")==[1,False]):
                native=native_form_address(request.url,self.prefix,request.method,data,self.intent,
                                           getattr(self,"verified",None)) is not None
                self.diag["attempt"]["native"]=native
            if native:
                pass  # Fully scoped and validated above. Forward the original request once.
            elif self.operation=="create":
                if not allows_creation(request.url,self.prefix,request.method,data,self.intent):
                    return False
            else:
                address=form_url(request.url,self.intent["row"]["ref"]) if self.operation=="update" else request.url
                suffix = match_path(address, self.prefix, self.intent["row"], witnessed=self.witnessed)
                if suffix is None or not allows_body(self.operation, suffix, request.method,data,self.intent):
                    return False
        except Exception:
            return False
        self.sent = True
        self.armed = False
        self.request_key = (request.url, request.method)
        return True

    def observe(self, response):
        if self.sent and self.request_key == (response.url, response.request.method):
            self.status = response.status

    def guard(self):
        if time.monotonic() > self.deadline or not scope(self.page.url):
            raise Incomplete
        self.checkpoint(False)

    def scan(self):
        self.guard()
        view = self.page.evaluate(DOM,self.page_number)
        # Expanded EDOF cards no longer display the counter with their ID.
        # Keep the header only if its ID and position match the control
        # clicked in this exact page. Never reconstruct a session or its menu.
        records = view["records"]
        enclosing = None
        for pos, entry in enumerate(records):
            original = self.headers.get((entry["i"],entry["ref"]))
            if not original:
                # Expanding the preceding action shifts later siblings down.
                # Require the same parent, exact text and private action ID.
                original=self.sibling_cards.get((enclosing,entry["ref"],entry["line"]))
            if original and original["kind"] in ("offer","action"):
                if entry["kind"] != original["kind"]:
                    self.diag["restored"] = self.diag.get("restored",0)+1
                records[pos] = dict(original,opener=entry["opener"],menu=entry["menu"])
            if records[pos]["kind"]=="offer":
                enclosing=records[pos]["ref"]
        self.diag["unclassified"] = sum(r["kind"]=="unclassified" for r in records)
        self.diag.update({k: view[k] for k in ("ops", "ids", "pager", "next")})
        self.diag["records"] = len(view["records"])
        self.diag["counts"] = [sum(1 for r in view["records"] if r["kind"] == k) for k in ("offer", "action", "session")]
        self.diag["markers"] = view["markers"]
        self.diag["controls"] = view["controls"]
        return view

    def wait(self, predicate, seconds=12):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.page.wait_for_timeout(300)
            view = self.scan()
            if not view["busy"] and predicate(view):
                return view
        raise Incomplete

    def control(self, kind, number):
        return one(self.page.locator(f'[data-ia-edof="{kind}-{number}"]'))

    def enter_workspace(self):
        """Recover a missing private menu without starting a login or repeating a form."""
        from edof_server_browser import LIST_URL
        from playwright.sync_api import TimeoutError as BrowserTimeout
        self.guard()
        if self.armed or self.workspace_denied:
            raise Incomplete
        self.diag["stage"] = "workspace"
        if self.page.url != LIST_URL:
            self.page.goto(LIST_URL, wait_until="domcontentloaded", timeout=20000)
        self.guard()
        menu = self.page.locator('a[href*="catalog" i]').first
        try:
            menu.wait_for(state="attached", timeout=6000)
        except BrowserTimeout:
            # Hash-only navigation can leave Angular on the same empty shell.
            # Only refresh the exact private folder list and only once per job.
            self.guard()
            if (self.page.url != LIST_URL or self.armed or self.sent or self.workspace_denied
                    or self.diag.get("workspace_reload") or self.pages.stopped
                    or self.page.locator('input[type=password],input[type=date]:visible,'
                                         'input.mat-datepicker-input:visible,[role=dialog]:visible').count()):
                raise Incomplete
            self.diag["workspace_reload"] = True
            self.page.reload(wait_until="domcontentloaded", timeout=22000)
            self.guard()
            menu.wait_for(state="attached", timeout=12000)
        self.guard()
        if self.workspace_denied:
            raise Incomplete

    def catalogue(self):
        self.guard()
        self.headers.clear()
        self.page_number = 1
        self.by_action.clear()
        self.descriptions.clear()
        self.places.clear()
        self.action_ids.clear()
        self.unpaged.clear()
        self.sibling_cards.clear()
        self.offer_counts.clear()
        self.action_counts.clear()
        self.parent_lines.clear()
        self.observed_rows.clear()
        self.conflicts.clear()
        self.current_offer = self.current_action = None
        self.diag["stage"] = "menu"
        self.total = None
        before = self.reads
        link = self.page.get_by_text(re.compile(r"^\s*(?:voir|consulter|afficher)\s+(?:le|mon)\s+catalogue\s*$", re.I)).filter(visible=True)
        self.diag["catalogue_links"] = self.page.locator('a[href*="catalog" i]').count()
        self.diag["catalogue_labels"] = self.page.get_by_text(re.compile("catalogue",re.I)).filter(visible=True).count()
        target = catalogue_target(self.page, self.diag)
        if (not target and not link.count() and not self.diag["catalogue_links"] and not self.armed
                and not self.sent and scope(self.page.url)):
            # An individual 5xx can replace the catalogue with a private error
            # screen. Re-enter the standard workspace before a fresh read. The
            # day worker must still own the authenticated tab. No login here.
            self.enter_workspace()
            target = catalogue_target(self.page,self.diag)
            self.diag["workspace_restored"] = bool(target)
        if not target and not link.count():
            menu = self.page.get_by_text(re.compile(r"^\s*(?:mon |le )?catalogue(?: de formations?| d[’']offres?)?\s*$", re.I)).filter(visible=True)
            if menu.count():
                self.diag["stage"] = "open_menu"
                trigger = menu.first
                trigger.hover(timeout=4500)
                self.page.wait_for_timeout(400)
                if not link.count():
                    trigger.click(timeout=5500)
                    self.page.wait_for_timeout(500)
                target = catalogue_target(self.page, self.diag)
        self.diag["stage"] = "offers"
        self.diag["links"] = link.count()
        if target:
            # Hash navigation stays in the already authenticated Angular app.
            if self.page.url == target and not self.sent:
                # A previous check left the catalogue open. Navigate back from
                # the workspace instead of reloading a deep link with stale UI.
                self.enter_workspace()
                if catalogue_target(self.page, self.diag) != target:
                    raise Incomplete
                self.diag["stage"] = "offers"
                before = self.reads
            if self.page.url == target:
                self.page.reload(wait_until="domcontentloaded",timeout=25000)
            else:
                self.page.goto(target,wait_until="commit",timeout=18000)
        elif link.count():
            one(link).click(timeout=6000)
        elif not re.search(r"catalog|formation|training", urlsplit(self.page.url).fragment, re.I):
            raise Incomplete
        # Re-entering an already selected tab must force an independent server read.
        self.page.wait_for_timeout(750)
        if self.reads == before and not self.page.locator('mat-spinner:visible,mat-progress-spinner:visible').count():
            existing = self.scan()
            if existing["records"] or existing["empty"]:
                self.page.reload(wait_until="domcontentloaded", timeout=25000)
        # Angular briefly renders “0 formation” with an empty state while the
        # GET is in flight. Never infer that a catalogue has been wiped from
        # a placeholder, even when a different request has already succeeded.
        def loaded(view):
            return self.reads > before and any(r["kind"]=="offer" for r in view["records"])
        try:
            view = self.wait(loaded, 22)
        except Incomplete:
            # One same-session navigation when reloading the already open
            # catalogue landed on an empty shell. No form interaction here.
            if not target or self.armed or self.reads!=before or not scope(self.page.url):
                raise
            self.guard()
            self.diag["stage"]="workspace"
            # A local duplicate form can retain the route until its unsaved
            # edits are discarded. Reset the verified tab once, without
            # accepting any dialog or replaying the form.
            if self.page.locator('input.mat-datepicker-input:visible, input[placeholder*="JJ/MM/AA" i]:visible, input[type=date]:visible').count():
                self.diag["form_reset"]=True
                self.page.reload(wait_until="domcontentloaded",timeout=22000)
                self.guard()
                self.page.locator('a[href*="catalog" i]').first.wait_for(state="attached",timeout=12000)
                self.guard()
            else:
                self.enter_workspace()
            if catalogue_target(self.page,self.diag)!=target:
                raise Incomplete
            self.diag["workspace_restored"]=True
            self.diag["stage"]="offers"
            before=self.reads
            self.page.goto(target,wait_until="commit",timeout=18000)
            view=self.wait(loaded,22)
        self.diag["first_page"] = [view["pager"],view["next"],bool(view.get("size")),view["total"]]
        self.total = self.total if self.total is not None else view["total"]
        # Prefer the portal's own rows-per-page setting, including for a
        # subsequent change. A larger page keeps the same controls reachable.
        size = view.get("size")
        if size and (self.total is None or self.total>view["ids"]) and view["ids"]:
            first = view["ids"]
            before = self.reads
            sel = one(self.page.locator('[data-ia-edof="size"]'))
            if size["native"]:
                sel.select_option(value=size["value"],timeout=4000)
            else:
                sel.click(timeout=4000)
                options = self.page.locator('mat-option:visible,[role="option"]:visible')
                options.first.wait_for(state="visible",timeout=3500)
                sizes = [v.strip() for v in options.all_inner_texts()]
                choices = [int(v) for v in sizes if v.isdigit() and first<int(v)<=100]
                if not choices or not all(v.isdigit() for v in sizes):
                    self.page.keyboard.press("Escape")
                    return self.scan()
                one(options.filter(has_text=label(str(max(choices))))).click(timeout=4000)
            view = self.wait(lambda v: v["ids"]>first or (self.reads>before and v["ids"]>=first))
        return view

    @staticmethod
    def children(view, kind, ref):
        rows = view["records"]
        matches = [i for i, r in enumerate(rows) if r["kind"] == kind and r["ref"] == ref]
        if len(matches) != 1:
            raise Incomplete
        i = matches[0]
        stop = ("offer",) if kind == "offer" else ("offer", "action")
        result = []
        for record in rows[i+1:]:
            if record["kind"] in stop:
                break
            if record["kind"] == ("action" if kind == "offer" else "session"):
                result.append(record)
        return result

    def needs_registration(self, row):
        # The planning also displays ongoing courses. EDOF may keep their
        # registrations open after the first day, even through the last day.
        return (row["registration"] == "unknown" and row["state"] not in ("archivee", "brouillon")
                and bool(row["start"]) and (row["end"] or row["start"]) >= self.today)

    def expand(self, row, parent=None):
        kind, ref = row["kind"], row["ref"]
        def children(v):
            if parent:
                # The actual child list needs all sessions, not only action headers.
                records = v["records"]
                indices = [i for i, r in enumerate(records) if r["kind"] == "offer" and r["ref"] == parent]
                if len(indices) != 1:
                    raise Incomplete
                index = indices[0]
                stop = next((i for i in range(index+1,len(records)) if records[i]["kind"] == "offer"), len(records))
                v = {"records": records[index+1:stop]}
            return self.children(v, kind, ref)
        # Pace large catalogue traversals before locating the next control.
        # All existing traffic limits, timeouts and write checks still apply.
        if self.operation == "check" and self.diag_reads >= 5 and self.last_expansion is not None:
            delay = 3.0 - (time.monotonic() - self.last_expansion)
            if delay > 0:
                self.page.wait_for_timeout(int(delay*1000))
        view = self.scan()
        opened = children(view)
        if parent and self.operation=="check" and (parent,ref) not in self.by_action:
            # A second action without a numeric counter can look like a
            # session. It must not suppress the read of the first action.
            siblings = self.action_ids.get(parent, set()) - {ref}
            opened = [r for r in opened if r["ref"] not in siblings or dates(r["line"])[0]]
        if row["count"] and not opened:
            candidates = ([r for r in view["records"] if r["kind"] == kind] if not parent else self.children(view,"offer",parent))
            same = [r for r in candidates if r["ref"] == ref]
            if len(same) != 1 or not same[0]["opener"]:
                raise Incomplete
            if self.operation == "check":
                self.last_expansion = time.monotonic()
            self.headers[(same[0]["i"],ref)] = dict(same[0])
            self.control("expand", same[0]["i"]).click(timeout=4500)
            def ready(v):
                try:
                    found = children(v)
                except Incomplete:
                    return False
                return bool(found) or (kind=="action" and bool(self.by_action.get((parent,ref))))
            view = self.wait(ready, 8)
        result = children(view)
        if kind=="offer":
            # Only trust sibling IDs supplied for this exact offer. An
            # unnumbered action is a boundary, not evidence of zero dates.
            known = self.action_ids.get(ref,set())
            shown = {r["ref"] for r in result}
            if known and shown < known and len(known)==row["count"]:
                # The preflight must use the same boundaries as the read.
                # Never recover the target action itself or infer a menu.
                if self.operation != "check":
                    target = self.intent["row"]
                    if (target["offer"] != ref or target["action"] not in shown
                            or len(shown) != len(result)):
                        raise Incomplete
                records=view["records"]
                start=next(i for i,r in enumerate(records) if r["kind"]=="offer" and r["ref"]==ref)
                end=next((i for i in range(start+1,len(records)) if records[i]["kind"]=="offer"),len(records))
                for missing in known-shown:
                    candidates=[r for r in records[start+1:end] if r["ref"]==missing]
                    if len(candidates)!=1 or dates(candidates[0]["line"])[0]:
                        continue
                    card = candidates[0]
                    no_dates = re.search(r"\b(?:aucune|pas de) session[s]?[.!]?$",card["line"].strip(),re.I)
                    card.update(kind="action",count=0 if no_dates else None,opener=False)
                    self.sibling_cards[(ref,missing,card["line"])]=dict(card)
                    self.diag["sibling_headers"]=self.diag.get("sibling_headers",0)+1
                result=children(view)
        if kind=="action" and self.operation!="check":
            # A change always needs the real visible menu. Reveal a later
            # session only inside its own action after a fresh private match.
            target = self.intent["row"]
            entry = self.by_action.get((parent,ref),{}).get(target["ref"])
            expected = ("offer","action","ref","course","start","end")
            if entry and all(entry[k]==target[k] for k in expected):
                for _ in range(20):
                    if any(i["ref"]==target["ref"] for i in result) or len(result)>=row["count"]:
                        break
                    matches = [a for a in self.children(view,"offer",parent) if a["ref"]==ref]
                    if len(matches)!=1:
                        raise Incomplete
                    more = self.page.locator(f'[data-ia-edof-more="{matches[0]["i"]}"]')
                    if more.count()!=1:
                        break
                    seen = {i["ref"] for i in result}
                    more.click(timeout=4500)
                    view = self.wait(lambda v: any(i["ref"] not in seen for i in children(v)),8)
                    result = children(view)
        if kind=="action" and self.operation=="check" and (parent,ref) in self.by_action:
            # A catalogue GET can contain all dates but no registration flags.
            # Reveal additional cards only under this verified action, and only
            # while there are ongoing or upcoming sessions outside the window.
            entries = self.by_action[(parent,ref)]
            for _ in range(20):
                seen = {r["ref"] for r in result}
                if (len(entries) != row["count"] or not seen or not seen <= entries.keys()
                        or len(seen) != len(result) or time.monotonic() > self.deadline - 45
                        or not any(k not in seen and self.needs_registration(e)
                                   for k,e in entries.items())):
                    break
                matches = [a for a in self.children(view,"offer",parent) if a["ref"]==ref]
                if len(matches) != 1:
                    break
                more = self.page.locator(f'[data-ia-edof-more="{matches[0]["i"]}"]')
                if more.count() != 1:
                    break
                more.click(timeout=3500)
                try:
                    view = self.wait(lambda v: any(i["ref"] not in seen for i in children(v)), 4)
                except Incomplete:
                    self.guard()
                    break
                result = children(view)
                self.diag["registration_expansions"] = self.diag.get("registration_expansions",0) + 1
            # The portal can render only a window of older dates. Use the
            # matching GET only when all visible IDs and dates agree. It may
            # supply missing dates, never an operation button.
            visible = {r["ref"]:r for r in result}
            if (len(entries)==row["count"] and len(result)==len(visible) and visible.keys() <= entries.keys()
                    and all(dates(r["line"]) in (("",""),(entries[k]["start"],entries[k]["end"]))
                            for k,r in visible.items())):
                recovered = []
                for k,entry in entries.items():
                    if k in visible and dates(visible[k]["line"])[0]:
                        recovered.append(visible[k])
                    else:
                        recovered.append(dict(ref=k,line=entry["start"]+" au "+entry["end"],menu=False))
                        self.diag["from_action"] = self.diag.get("from_action",0)+1
                return recovered
        return result

    def load_more_offers(self, view):
        """Collect the full append-only list before opening any cards.

        EDOF hides counters on expanded cards. Loading the next batch after
        that would mix old children with the new top-level offers. Require
        the previous list in exactly the same order on every append.
        """
        def ids(state):
            return [r["ref"] for r in state["records"] if r["kind"]=="offer"]
        refs = ids(view)
        if (not refs or not self.total or len(refs)>=self.total or len(refs)!=view["ids"]
                or (self.operation=="check" and self.diag.get("cursor") is not False)
                or view["navigationCounts"][:3]!=[0,0,1]):
            return view
        self.diag["batches"] = [len(refs)]
        for _ in range(12):
            if len(refs)>=self.total or view["navigationCounts"][:3]!=[0,0,1]:
                break
            self.guard()
            self.diag["stage"]="pagination"
            before=self.reads
            one(self.page.locator('[data-ia-edof="next"]')).click(timeout=5000)
            try:
                updated=self.wait(lambda v: self.reads>before and bool(set(ids(v))-set(refs)),18)
            except Incomplete:
                self.guard()
                self.diag["batch_timeout"]=True
                return self.scan()
            current=ids(updated)
            self.diag["batches"].append(len(current))
            if (current[:len(refs)]!=refs or len(set(current))!=len(current)
                    or len(current)>self.total):
                # This control replaces the page, or the catalogue changed.
                # Start the ordinary per-page traversal on the first list.
                self.diag["batch_changed"]=True
                return self.catalogue()
            view,refs=updated,current
        return view

    def registration_menu(self, item):
        """Only inspect the available command. Never select a registration action."""
        if self.armed or not item.get("menu") or time.monotonic() >= self.deadline - 35:
            return "unknown"
        self.guard()
        number = item["i"]
        menu = self.page.locator(f'[data-ia-edof="menu-{number}"]')
        def inspect(overlay=False):
            return self.page.evaluate(REGISTRATION_MENU, dict(number=number,ref=item["ref"],overlay=overlay))
        answer = inspect()
        if answer == "empty":
            # Portal versions use either hover or click for the Operations menu.
            # The write gate is closed throughout, including a write's preflight.
            self.diag["registration_menus"] = self.diag.get("registration_menus",0) + 1
            try:
                menu.hover(timeout=1400)
                self.page.wait_for_timeout(180)
                answer = inspect(True)
                if answer == "empty":
                    menu.click(timeout=1400)
                    self.page.wait_for_timeout(260)
                    answer = inspect(True)
            except PortalThrottled:
                raise
            except Exception:
                answer = None
            finally:
                self.page.keyboard.press("Escape")
                self.page.mouse.move(0,0)
                self.guard()
        return answer if answer in ("open","closed") else "unknown"

    def traversal(self, target=None):
        view = self.catalogue()
        # For a change as well as a check, resolve the exact same offer
        # hierarchy. A session is actionable only with its own visible menu.
        view = self.load_more_offers(view)
        self.diag["stage"] = "tree"
        total = self.total if self.total is not None else view["total"]
        # A long catalogue can lazy-load its next batch at the last card.
        # Stay inside this tab and keep the original controls and traffic limits.
        if not view["next"] and view["ids"] and (
                total is not None and total>view["ids"] or total is None and view["ids"]>=10):
            self.diag["stage"] = "pagination"
            for _ in range(10):
                last = self.page.locator('[data-ia-edof-last="true"]')
                if last.count()!=1:
                    break
                size = view["ids"]
                last.scroll_into_view_if_needed(timeout=3500)
                try:
                    view = self.wait(lambda v: v["ids"]>size or v["next"],5)
                except Incomplete:
                    self.guard()
                    break
                if view["next"] or total is not None and view["ids"]>=total:
                    break
            self.diag["stage"] = "tree"
        seen, rows, valid, complete = set(), [], set(), True
        if view["empty"] and not view["ids"] and total == 0:
            raise Incomplete
        previous = []
        # Record all collapsed headers before expanding any individual offer.
        for record in view["records"]:
            if record["kind"]=="offer" and IDENTIFIER.fullmatch(record["ref"]):
                self.offer_counts[record["ref"]] = record["count"]
        for _ in range(50):
            self.diag["pages"] += 1
            offers = [r for r in view["records"] if r["kind"] == "offer"]
            if self.operation=="check":
                self.diag.setdefault("page_nav",[]).append([len(offers),view["total"],*view["navigationCounts"]])
            # Some interfaces append results rather than replacing the page.
            refs = [r["ref"] for r in offers]
            if previous and refs[:len(previous)]==previous:
                offers = offers[len(previous):]
            previous = refs
            if not offers or view["ids"] != len(view["records"]) or any(r["kind"]=="unclassified" for r in view["records"]):
                complete = False
            if not offers:
                raise Incomplete
            if not target and self.diag.get("batches") and self.total==len(offers):
                # The portal previously replaced the whole page on a single
                # action error. Read requested SSIAP tracks first, then the
                # remaining offers, locating each header again by reference.
                def priority(offer):
                    course = course_of(self.descriptions.get(offer["ref"],offer["title"]),offer["ref"])
                    return 0 if course.startswith("SSIAP ") else 2 if course=="APS" else 1
                offers.sort(key=priority)
            for offer in offers:
                if offer["ref"] in seen or not IDENTIFIER.fullmatch(offer["ref"]):
                    if target:
                        raise Incomplete
                    self.diag["skipped_offers"] = self.diag.get("skipped_offers",0)+1
                    complete = False
                    continue
                seen.add(offer["ref"])
                self.offer_counts[offer["ref"]] = offer["count"]
                self.diag["offers"] += 1
                offer["course"] = course_of(re.split(r"\bID\s*:", offer["line"], flags=re.I)[0] or offer["title"],offer["ref"])
                if self.descriptions.get(offer["ref"]):
                    offer["course"] = course_of(self.descriptions[offer["ref"]],offer["ref"]) or offer["course"]
                if not offer["course"]:
                    offer["course"] = course_of(offer["title"] or offer["line"],offer["ref"])
                if offer["course"] not in COURSES:
                    if not offer["course"] and re.search(r"ssiap|desp|\baps\b|a3p|protection rapproch", offer["line"], re.I):
                        complete = False
                    continue
                if target and target["offer"] != offer["ref"]:
                    continue
                self.diag["eligible"] = self.diag.get("eligible", 0) + 1
                self.diag["stage"] = "actions"
                self.current_offer, self.current_action = offer, None
                try:
                    actions = self.expand(offer)
                except Incomplete:
                    if target or time.monotonic() > self.deadline or not scope(self.page.url):
                        raise
                    complete = False
                    self.diag["missing_actions"] = self.diag.get("missing_actions",0)+1
                    continue
                if len(actions) != offer["count"] or len(set(r["ref"] for r in actions)) != len(actions):
                    self.diag["action_mismatch"] = self.diag.get("action_mismatch",0)+1
                    self.diag.setdefault("action_sizes",[]).append([offer["count"],len(actions),len(self.action_ids.get(offer["ref"],()))])
                    complete = False
                for action in actions:
                    if not IDENTIFIER.fullmatch(action["ref"]):
                        complete = False
                        continue
                    if target and target["action"] != action["ref"]:
                        continue
                    self.parent_lines[offer["ref"],action["ref"]] = action["line"]
                    if self.operation=="check" and action["count"] is None:
                        complete=False
                        continue
                    self.action_counts[offer["ref"],action["ref"]] = action["count"]
                    self.diag["actions"] += 1
                    self.diag["stage"] = "sessions"
                    self.current_action = action
                    try:
                        items = self.expand(action, offer["ref"])
                    except Incomplete:
                        if target or time.monotonic() > self.deadline or not scope(self.page.url):
                            raise
                        self.diag["missing_sessions"] = self.diag.get("missing_sessions",0)+1
                        complete = False
                        continue
                    place = self.places.get((offer["ref"],action["ref"]))
                    if place and not city(action["line"]):
                        action["line"] += " " + place
                    details = self.by_action.get((offer["ref"], action["ref"]), {})
                    if len(items) != action["count"]:
                        self.diag["session_mismatch"] = self.diag.get("session_mismatch",0)+1
                        self.diag.setdefault("session_sizes",[]).append([action["count"],len(items),len(details)])
                    if len(items)!=action["count"] and (not target or len(details)!=action["count"]):
                        complete = False
                    matched = []
                    for item in items:
                        if not IDENTIFIER.fullmatch(item["ref"]):
                            complete = False
                            continue
                        row = self.combine(session_row(offer, action, item), details.get(item["ref"]))
                        fingerprint = key(row)
                        if fingerprint in valid:
                            if target:
                                raise Incomplete
                            complete = False
                            continue
                        valid.add(fingerprint)
                        if not row["start"]:
                            complete = False
                        if (self.needs_registration(row) and fingerprint not in self.conflicts
                                and (not target or target["ref"] == item["ref"])):
                            row["registration"] = self.registration_menu(item)
                        if target and target["ref"] == item["ref"]:
                            matched.append((row,item))
                        if not target and row["start"]:
                            self.observed_rows[fingerprint] = row
                            if item.get("menu"):
                                self.diag["session_menus"] = self.diag.get("session_menus",0)+1
                        rows.append(row)
                        self.diag["sessions"] = len(rows)
                    if target:
                        matches = matched
                        self.diag["match"]=[complete,len(matches),len(items),len(details),action["count"]]
                        if len(matches)==1:
                            self.diag["difference"]=[k for k in ("offer","action","ref","course","start","end","state","registration","city")
                                                      if matches[0][0][k]!=target[k]]
                            self.diag["menu_found"]=bool(matches[0][1].get("menu"))
                            self.diag["badges"]=[target["state"],matches[0][0]["state"],
                                                 target["registration"],matches[0][0]["registration"]]
                        if self.operation=="create":
                            # Recheck the whole parent list, including collapsed dates,
                            # just before opening the portal's duplicate form.
                            if (not details or len(details)!=action["count"] or target["ref"] not in details
                                    or any(r["ref"].casefold()==self.intent["reference"].casefold()
                                           or r["start"]==self.intent["start"] or r["end"]==self.intent["end"]
                                           for r in details.values())):
                                raise Incomplete
                        if (not complete or key(target) in self.conflicts or len(matches) != 1
                                or not matches[0][1]["menu"]):
                            raise Incomplete
                        verified=enrich_status(target,matches[0][0],self.operation)
                        if verified is None:
                            raise Incomplete
                        self.verified=verified
                        return matches[0][1], True
            if total is not None and len(seen)==total and (not view["next"] or self.diag.get("batches",[None])[-1]==total):
                break
            current = self.scan()
            if not current["next"] and not view["next"]:
                break
            self.diag["stage"] = "pagination"
            if current["next"] != 1:
                raise Incomplete
            self.headers.clear()
            self.sibling_cards.clear()
            self.page_number += 1
            one(self.page.locator('[data-ia-edof="next"]')).click(timeout=5000)
            view = self.wait(lambda v: any(r["kind"] == "offer" and r["ref"] not in seen for r in v["records"]),18)
        else:
            raise Incomplete
        if target or (seen and not self.diag["actions"] and not rows):
            raise Incomplete
        self.diag["stage"] = "summary"
        if not rows and self.captured:
            return list(self.captured.values()),False
        if not rows and not complete:
            raise Incomplete
        return rows, complete and not self.diag.get("total_changed") and total == len(seen) and not (set(self.descriptions) - seen)

    def combine(self, row, detail):
        if not detail:
            return row
        result = dict(row)
        for field in ("city","course","start","end","state","registration"):
            if not row[field] or row[field]=="unknown":
                result[field] = detail[field]
            elif detail[field] and detail[field]!="unknown" and detail[field]!=row[field]:
                self.conflicts.add(key(row))
        return result

    def partial_rows(self, rows):
        # Distinct centres, variants and duplicated listings can share dates.
        # Only the three catalogue references establish identity.
        merged = {}
        for row in rows:
            fingerprint = key(row)
            merged[fingerprint] = self.combine(row,self.captured.get(fingerprint))
        for fingerprint,row in self.captured.items():
            merged.setdefault(fingerprint,row)
        return [r for k,r in merged.items() if k not in self.conflicts]

    def verified_tree(self, rows):
        """Prove coverage independently of hidden menus using exact cardinalities.

        Only the catalogue's announced total, every visible offer, every
        action and every dated record from the corresponding official GET
        count. Guessed totals, missing parents and conflicts remain partial.
        """
        if (not self.total or len(self.descriptions)!=self.total or self.diag.get("total_changed") or self.failed_lists
                or set(self.offer_counts)!=set(self.descriptions) or self.conflicts or not rows):
            self.diag["coverage_gap"]=["offers",self.total,len(self.descriptions),len(self.offer_counts),
                                      len(set(self.offer_counts)-set(self.descriptions)),len(self.failed_lists)]
            return False
        known = set()
        for ref,title in self.descriptions.items():
            course = course_of(title,ref)
            if course not in COURSES:
                if not course and re.search(r"ssiap|desp|\baps\b|a3p|protection rapproch",title,re.I):
                    self.diag["coverage_gap"]=["course",bool(re.search(r"module complementaire|equivalence",normalized(title)))]
                    return False
                continue
            actions = self.action_ids.get(ref,set())
            if self.offer_counts[ref]!=len(actions):
                self.diag["coverage_gap"]=["actions",course,self.offer_counts[ref],len(actions)]
                return False
            for action in actions:
                pair = ref,action
                expected = self.action_counts.get(pair)
                entries = self.by_action.get(pair,{})
                if expected is None:
                    # An unpaginated array explicitly returned by the observed
                    # parent list is authoritative if the accordion is closed.
                    expected = self.unpaged.get(pair)
                if expected!=len(entries):
                    self.diag["coverage_gap"]=["sessions",course,expected,len(entries),self.unpaged.get(pair)]
                    return False
                for entry in entries.values():
                    if not entry["start"] or not entry["end"] or not entry["city"]:
                        self.diag["coverage_gap"]=["detail",course,bool(entry["city"])]
                        return False
                    known.add(key(entry))
        if len(known)!=len(rows) or known!={key(row) for row in rows}:
            self.diag["coverage_gap"]=["rows",len(known),len(rows)]
            return False
        return True

    def read_catalogue(self):
        try:
            rows, complete = self.traversal()
        except Incomplete:
            if not self.reads or not scope(self.page.url):
                raise
            rows,complete = list(self.observed_rows.values()),False
        if not complete and time.monotonic() < self.deadline-15:
            try:
                self.additional_lists()
            except Incomplete:
                pass
        result = self.partial_rows(rows)
        # A verified non-empty training tree may contain zero sessions
        # immediately after a confirmed deletion of its last session.
        if not result and not (self.sent and self.intent["operation"]=="delete" and complete and self.total):
            raise Incomplete
        if self.conflicts or self.failed_lists or len(result)!=len(rows) or any(not row["start"] for row in result):
            complete = False
        if not complete and self.verified_tree(result):
            self.diag["verified_totals"] = True
            complete = True
        return result, complete

    def save(self, rows, complete):
        self.diag["saved"] = len(rows)
        self.diag["dated"] = sum(bool(r["start"]) for r in rows)
        self.diag["located"] = sum(bool(r["city"]) for r in rows)
        self.diag["states"] = sum(r["state"]!="unknown" for r in rows)
        self.diag["upcoming_registrations"] = {status:sum(r["start"] >= self.today and r["registration"] == status
                                                        for r in rows) for status in ("open","closed","unknown")}
        self.diag["conflicts"] = len(self.conflicts)
        self.diag["courses"] = {name:sum(r["course"]==name for r in rows) for name in sorted(COURSES)}
        self.vault.put(SNAPSHOT, dict(rows=rows, complete=complete, checked=time.time(),
                                     version=secrets.token_hex(16)), ttl=7*86400)

    def menu_choice(self,menu):
        """Use the single revealed action, whether EDOF opens on hover or click.

        Material renders icon names inside some captions. An operation on a
        different level of the catalogue is never a substitute for a session.
        """
        operation=self.operation
        word=MENU[operation]
        if operation not in ("update","create"):
            menu.click(timeout=5500)
            return one(self.page.get_by_text(label(word)))
        matcher=re.compile(re.escape(word),re.I)
        # Exclude controls which were visible before opening this card.
        def locate():
            return self.page.evaluate(r"""({op,number})=>{
              const visible=e=>e.getClientRects().length>0 && getComputedStyle(e).visibility!=='hidden'
                  && getComputedStyle(e).display!=='none' && Number(getComputedStyle(e).opacity)!==0;
              const clean=s=>(s||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase().replace(/[^a-z0-9]+/g,' ').trim();
              const verb=op==='create'?'dupliquer':'modifier';
              const selector='a,button,[role=menuitem],[role=button],[role=option],mat-option,li,.dropdown-item,[mat-menu-item]';
              const trigger=document.querySelector('[data-ia-edof="menu-'+number+'"]');
              const hit=document.querySelector('[data-ia-edof-hit="'+number+'"]');
              // Some catalogue versions keep the session actions visible
              // inline. Only the subtree containing exactly this session
              // and its verified trigger may supply a pre-existing control.
              let card=null;
              for(let p=hit;p&&p!==document.body;p=p.parentElement){
                if(p.querySelectorAll('[data-ia-edof-hit]').length>1)break;
                if(trigger && p.contains(trigger))card=p;
              }
              const usable=c=>{
                for(let p=c;p&&p!==document.body;p=p.parentElement){
                  const css=getComputedStyle(p);
                  if(css.visibility==='hidden'||css.display==='none'||Number(css.opacity)===0)return false;
                }
                const r=c.getBoundingClientRect();
                return r.width>0&&r.height>0&&getComputedStyle(c).pointerEvents!=='none';
              };
              const hits=new Set(), local=new Set();
              const info={bound:!!card,matched:0,inline:0,disabled:0,visible:0,elsewhere:0};
              if(card){
                info.commands=[...card.querySelectorAll('a,button,[role=menuitem],li,[role=button]')]
                  .filter(e=>e.textContent.length<100 && /dupliquer|modifier/i.test(e.textContent))
                  .slice(0,8).map(e=>[e.tagName,/modifier/i.test(e.textContent)?'edit':'copy',clean(e.textContent).length,!!visible(e),!!usable(e),!!e.closest('[disabled],:disabled,.disabled,[aria-disabled=true]')]);
              }
              document.querySelectorAll('[data-ia-edof-choice]').forEach(e=>e.removeAttribute('data-ia-edof-choice'));
              const matches=s=>{
                const t=clean(s).replace(/^(?:edit|content copy|file copy|copy|create|mode edit|library add|control point duplicate|duplicate|note add|border color|assignment|add) ?/,'')
                                .replace(/ ?(?:edit|content copy|file copy|copy|create|mode edit|library add|duplicate)$/,'').trim();
                return new RegExp('^'+verb+'(?: (?:la |cette |une |ma )?(?:fiche |les dates de la )?session(?: de formation)?)?$').test(t);
              };
              for (const e of document.querySelectorAll('body *')) {
                if(e.textContent.length>260 || !visible(e)) continue;
                if(![e.innerText,e.title,e.getAttribute('aria-label')].some(matches))continue;
                const c=e.closest(selector)||e;
                if(!visible(c)||c===trigger||c.contains(trigger)||c.closest('[hidden],[inert],[aria-hidden=true]'))continue;
                const same=!!card&&card.contains(c);
                if(same){
                  info.matched++;
                  if(c.closest(':disabled,[disabled],[aria-disabled=true],.disabled'))info.disabled++;
                  if(!usable(c))continue;
                  info.visible++;
                }else if(c.closest('[data-ia-edof-before]')){
                  info.elsewhere++;
                  continue;
                }
                const text=clean(c.innerText);
                if (/supprimer|archiver|fermer|ouvrir|inscription|action de formation|offre de formation/.test(text))continue;
                if(text.includes(op==='create'?'modifier':'dupliquer'))continue;
                if(same && matches(c.innerText||c.title||c.getAttribute('aria-label')))local.add(c);
                else if(!same)hits.add(c);
              }
              info.inline=local.size;
              const selected=local.size?local:hits;
              const choices=[...selected].filter(c=>![...selected].some(d=>c!==d && c.contains(d)));
              if(choices.length===1)choices[0].setAttribute('data-ia-edof-choice',op);
              return [choices.length,choices.length===1 && !!choices[0].closest(':disabled,[disabled],[aria-disabled=true],.disabled'),info];
            }""",dict(op=operation,number=self.menu_number))
        self.diag["step"]="reveal"
        menu.scroll_into_view_if_needed(timeout=3500)
        self.page.evaluate(r"""()=>{for(const e of document.querySelectorAll('[data-ia-edof-before]'))
          e.removeAttribute('data-ia-edof-before');
          for(const e of document.querySelectorAll('a,button,[role=menuitem],li,[role=button]')){
            if(e.getClientRects().length && e.innerText.length<80 && /modifier|dupliquer/i.test(e.innerText)
                && !/op[eé]ration/i.test(e.innerText) && getComputedStyle(e).visibility!=='hidden')
              e.setAttribute('data-ia-edof-before','true');
          }}""")
        try:
            menu.hover(timeout=2400)
        except Exception:
            self.guard()
        self.page.wait_for_timeout(550)
        count,disabled,details=locate()
        self.diag["hover_item"]=details
        self.diag["hover_choices"]=count
        if not count:
            self.diag["step"]="trigger"
            try:
                menu.click(timeout=2400)
            except Exception:
                self.guard()
            try:
                self.page.get_by_text(matcher).filter(visible=True).first.wait_for(state="visible",timeout=3000)
            except Exception:
                self.guard()
            self.page.wait_for_timeout(250)
            count,disabled,details=locate()
            self.diag["click_item"]=details
        if not count and details.get("bound"):
            # A paragraph sometimes labels a separate down-arrow button.
            # Only open an unambiguous dropdown next to that exact label.
            self.diag["step"]="dropdown"
            found=menu.evaluate(r"""trigger=>{
              document.querySelectorAll('[data-ia-edof-arrow]').forEach(e=>e.removeAttribute('data-ia-edof-arrow'));
              const candidates='[aria-haspopup=menu],[aria-haspopup=true],.dropdown-toggle,[data-toggle=dropdown],[data-bs-toggle=dropdown],button,[role=button],mat-icon,i,[class*=chevron],[class*=arrow]';
              for(let p=trigger.parentElement;p && p!==document.body;p=p.parentElement){
                if(p.querySelectorAll('[data-ia-edof-hit]').length>1)break;
                if(p.querySelectorAll('[data-ia-edof^="menu-"]').length!==1)break;
                const items=[...p.querySelectorAll(candidates)].filter(e=>{
                  if(e===trigger || e.contains(trigger) || e.closest('[disabled],:disabled,.disabled,[aria-disabled=true],[hidden],[inert],a[href]'))return false;
                  const t=[e.innerText,e.title,e.getAttribute('aria-label')].join(' ').toLowerCase().trim();
                  if(t.length>75||/supprim|archiv|creer|créer|ouvrir|fermer|inscri|modifier|dupliqu|ajouter|session|formation/.test(t))return false;
                  const r=e.getBoundingClientRect();
                  const css=getComputedStyle(e);
                  if(!r.height||!r.width||css.visibility==='hidden'||css.opacity==='0')return false;
                  return (e.matches('[aria-haspopup=menu],[aria-haspopup=true],.dropdown-toggle,[data-toggle=dropdown],[data-bs-toggle=dropdown]') ||
                    /op[eé]rations|arrow.drop.down|expand.more|keyboard.arrow.down|chevron.down|more.vert/.test(t+' '+e.className));
                });
                const unique=items.filter(e=>!items.some(other=>other!==e && other.contains(e)));
                if(unique.length===1)unique[0].setAttribute('data-ia-edof-arrow','true');
                if(unique.length || p.querySelectorAll('[data-ia-edof-hit]').length)return unique.length;
              }
              return 0;
            }""")
            self.diag["dropdowns"]=found
            if found==1:
                one(self.page.locator('[data-ia-edof-arrow="true"]')).click(timeout=3200)
                self.page.wait_for_timeout(500)
                count,disabled,details=locate()
                self.diag["dropdown_item"]=details
        self.diag["choices"]=[count,disabled]
        if count!=1 or disabled:
            raise Incomplete
        self.diag["step"]="choice"
        return one(self.page.locator(f'[data-ia-edof-choice="{operation}"]'))

    def validate_button(self, *, draft=False):
        """Locate the final control by its rendered caption, including links.

        Do not accept actions on enrolments or any other catalogue level.
        Material sometimes includes its icon in the accessible name.
        """
        word="enregistrer" if draft else "valider"
        candidates=self.page.locator('button:visible,a:visible,[role=button]:visible').filter(
            has_text=re.compile(word,re.I))
        candidates.first.wait_for(state="visible",timeout=5500)
        accepted=[]
        self.diag["validation_choices"]=[]
        for candidate in candidates.all():
            info=candidate.evaluate("""e=>{
              const label=e.cloneNode(true);
              for(const i of label.querySelectorAll('svg,mat-icon,i,[aria-hidden=true],.material-icons,.mat-icon,.sr-only,.visually-hidden'))
                i.remove();
              return [e.tagName,label.textContent,e.innerText,!!e.closest('[disabled],:disabled,[aria-disabled=true],.disabled')];
            }""")
            tag,content,caption,disabled=info
            descriptions=[normalized(x) for x in (content,caption)]
            descriptions.extend(re.sub(r"^(?:save|done|check|check circle(?: outline)?|arrow forward|done all|verified) ?| ?(?:save|done|check|check circle(?: outline)?|arrow forward|done all|verified)$",
                                       "",x).strip() for x in descriptions.copy())
            valid=any(re.fullmatch(r"enregistrer les modifications" if draft else
                    r"(?:enregistrer et )?valider(?: (?:la session|cette session|les modifications|ma session|la saisie|mes modifications|la fiche)(?: de formation)?)?",x)
                    for x in descriptions)
            self.diag["validation_choices"].append([tag,valid,disabled,len(content),len(caption)])
            if valid and not disabled and not any(re.search(
                    r"inscri|publier|ouvrir|offre|consent|accepte|condition|archiver|supprimer",t) for t in descriptions):
                accepted.append(candidate)
        if len(accepted)!=1:
            raise Incomplete
        return accepted[0]


    def prepare_duplicate(self):
        """Reuse only the selected action's registration details, never its dates or id."""
        self.diag["step"]="identifier"
        selector = self.page.locator('input[placeholder*="identifiant" i]:visible, input[formcontrolname*="internalId" i]:visible, input[formcontrolname="id"]:visible, input[name="sessionId"]:visible')
        labelled = self.page.get_by_role("textbox",name=re.compile("identifiant",re.I))
        if not selector.count() and not labelled.count():
            # The input may load before its validation button. Wait without clicking a second time.
            check = self.page.get_by_role("button",name=re.compile(r"^\s*(?:(?:search|check|done|check_circle)\s*)?V[ée]rifier(?:\s+(?:l[’']identifiant|mon identifiant|la disponibilit[ée]|search|check|done))?\s*$",re.I))
            selector.or_(labelled).or_(check).filter(visible=True).first.wait_for(state="visible",timeout=15000)
            self.guard()
        if not selector.count() and not labelled.count():
            selector=self.page.locator('input:visible:not([type]),input[type=text]:visible').filter(
                visible=True).and_(self.page.locator('input:not([readonly]):not(:disabled):not([placeholder*="JJ/" i]):not(.mat-datepicker-input)'))
        identifier=one(labelled if labelled.count()==1 else selector)
        if not identifier.is_editable():
            raise Incomplete
        ref=self.intent["reference"]
        identifier.fill(ref)
        if identifier.input_value()!=ref:
            raise Incomplete
        self.diag["step"]="availability"
        verify=one(self.page.get_by_role("button",name=re.compile(r"^\s*(?:(?:search|check|done|check_circle)\s*)?V[ée]rifier(?:\s+(?:l[’']identifiant|mon identifiant|la disponibilit[ée]|search|check|done))?\s*$",re.I)))
        verify.click(timeout=5500)
        self.page.wait_for_timeout(650)
        # A duplicate may contain free text specific to last year's session.
        # Omit optional details instead of republishing the old dates.
        fixed=self.page.get_by_label(re.compile(r"^(?:Entrées?[- ]sorties? )?(?:à )?dates fixes",re.I))
        if fixed.count()==1 and fixed.is_enabled() and not fixed.is_checked():
            fixed.check(timeout=3000)

    def session_menu(self, item):
        """Keep the operations control tied to the same visible session.

        In a long list the card can be redrawn, and the operations wrapper
        can have a zero-sized box even when its label is visible. Position
        the verified ID first. Never choose a different card by proximity.
        """
        number=item["i"]
        selector=f'[data-ia-edof="menu-{number}"]'
        for attempt in range(3):
            records=self.scan()["records"]
            matching=[r for r in records if r["kind"]=="session" and r["ref"]==item["ref"] and r["menu"]]
            if len(matching)!=1 or matching[0]["i"]!=number or matching[0]["line"]!=item["line"]:
                raise Incomplete
            info=self.page.evaluate(r"""n=>{
              const hit=document.querySelector('[data-ia-edof-hit="'+n+'"]');
              const trigger=document.querySelector('[data-ia-edof="menu-'+n+'"]');
              if(!hit)return {};
              const active=e=>e && e.getClientRects().length && getComputedStyle(e).visibility!=='hidden' &&
                !e.closest('[hidden],[inert],.disabled,:disabled,[disabled],[aria-disabled=true]');
              const box=e=>active(e)&&[...e.getClientRects()].some(r=>r.height>0 && r.width>0);
              const label=e=>(e.getAttribute('aria-label')||e.innerText||e.title||'').trim();
              const isMenu=e=>/^op[eé]rations?(?:\s*(?:arrow_drop_down|expand_more|keyboard_arrow_down|▾|▼))?$/i.test(label(e));
              const out={hit:true,tag:trigger?.tagName,box:!!box(trigger),active:!!active(trigger)};
              for(let p=hit;p&&p!==document.body;p=p.parentElement){
                if(p.querySelectorAll('[data-ia-edof-hit]').length>1)break;
                if(!trigger||!p.contains(trigger))continue;
                out.bound=true;
                if(!active(trigger))break;
                if(!box(trigger)){
                  const items=[...trigger.querySelectorAll('*')].filter(e=>box(e)&&isMenu(e));
                  const labels=items.filter(e=>!items.some(other=>other!==e && e.contains(other)));
                  out.labels=labels.length;
                  if(labels.length===1){
                    trigger.removeAttribute('data-ia-edof');
                    labels[0].setAttribute('data-ia-edof','menu-'+n);
                    out.box=true;
                  }
                }
                break;
              }
              return out;
            }""",number)
            self.diag.setdefault("menu_checks",[]).append(info)
            menu=self.page.locator(selector)
            if info.get("bound") and info.get("box") and menu.count()==1 and menu.is_visible():
                return menu
            if attempt==2:
                break
            self.diag["step"]="position"
            hit=self.page.locator(f'[data-ia-edof-hit="{number}"]')
            if hit.count()==1:
                hit.evaluate("e=>e.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'})",timeout=1800)
                if attempt:
                    try:
                        hit.hover(timeout=1400)
                    except Exception:
                        self.guard()
            self.page.wait_for_timeout(450)
        raise Incomplete

    def change(self, item):
        self.diag["stage"] = "operation"
        self.diag["step"]="menu"
        if self.operation in ("create","update"):
            menu=self.session_menu(item)
        else:
            menu=self.control("menu", item["i"])
        self.diag["trigger_tag"]=menu.evaluate("e=>e.tagName")
        text = MENU[self.operation]
        if menu.evaluate("e => e.tagName") == "SELECT":
            option = menu.locator("option").filter(has_text=label(text))
            if option.count() != 1:
                raise Incomplete
            self.armed = self.operation in ("open", "close")
            menu.select_option(label=option.inner_text())
        else:
            self.menu_number=item["i"]
            choice=self.menu_choice(menu)
            self.armed = self.operation in ("open", "close")
            self.diag["step"]="choice_click"
            if self.operation in ("create","update"):
                # A floating panel may cover the trigger once it opens. Use
                # only the uniquely marked menu item, never a screen position.
                if not choice.is_enabled() or not choice.is_visible():
                    raise Incomplete
                choice.evaluate("e=>e.click()")
            else:
                choice.click(timeout=5000)
        creating=self.operation=="create"
        if creating:
            self.prepare_duplicate()
        if self.operation == "update" or creating:
            self.diag["step"]="dates"
            dates_fields = self.page.locator('input[matdatepicker]:visible, input.mat-datepicker-input:visible, input[placeholder*="JJ/MM/AAAA" i]:visible, input[type=date]:visible, input[formcontrolname="beginDate" i]:visible, input[formcontrolname="endDate" i]:visible, input[placeholder*="JJ/MM/AA" i]:visible')
            dates_fields.first.wait_for(state="visible", timeout=8000)
            self.diag["date_fields"]=dates_fields.count()
            if dates_fields.count() != 2:
                raise Incomplete
            for index, field in enumerate(("start", "end")):
                self.diag["step"]=field
                control = dates_fields.nth(index)
                if not control.is_editable():
                    raise Incomplete
                if not creating and session_date(control.input_value()) != self.intent["row"][field]:
                    raise Incomplete
                iso = self.intent[field]
                control.fill(iso if control.get_attribute("type") == "date" else date.fromisoformat(iso).strftime("%d/%m/%Y"))
                control.press("Tab")
                if session_date(control.input_value()) != iso:
                    raise Incomplete
            self.diag["step"]="validate"
            self.page.wait_for_timeout(250)
            if creating:
                optional=self.page.locator('textarea:visible')
                if optional.count()>1:
                    raise Incomplete
                if optional.count()==1 and optional.input_value():
                    optional.fill("")
            active=getattr(self,"verified",self.intent["row"])["state"] in ("validee","active")
            has_validation=self.page.locator('button:visible,a:visible,[role=button]:visible').filter(
                has_text=re.compile("valider",re.I)).count()
            save=self.validate_button(draft=not creating and not (active and has_validation))
            self.diag["step"]="save"
            self.armed = True
            save.click(timeout=5000)
        elif self.operation == "delete":
            dialog = one(self.page.locator('[role="dialog"],[role="alertdialog"],dialog[open]'))
            if not re.search(r"\bsession\b", dialog.inner_text(), re.I):
                raise Incomplete
            confirm = one(dialog.get_by_role("button", name=re.compile(r"^(?:oui[, ]*|confirmer(?: la suppression)?|supprimer(?: la session)?|oui, supprimer)$", re.I)))
            self.armed = True
            confirm.click(timeout=5000)
        for _ in range(70):
            self.page.wait_for_timeout(200)
            self.guard()
            if self.status is not None:
                break
        self.armed = False
        if self.status is None or not 200 <= self.status < 300:
            raise Incomplete

    def run(self):
        try:
            if self.operation == "check":
                rows, complete = self.read_catalogue()
                self.save(rows, complete)
                return "catalogue_ready" if complete else "catalogue_partial"
            snap = self.vault.get(SNAPSHOT)
            if not snap or snap["version"] != self.intent["version"] or self.spec["expires"] <= time.time():
                return "catalogue_stale"
            target = self.intent["row"]
            item, _ = self.traversal(target)
            self.change(item)
            self.page.wait_for_timeout(650)
            # Read back with the same coverage safeguards as a manual check.
            # The write gate remains permanently closed after its first send.
            operation = self.operation
            self.operation = "check"
            try:
                rows, complete = self.read_catalogue()
            finally:
                self.operation = operation
            self.save(rows, complete)
            matches = [r for r in rows if key(r) == key(target)]
            # Missing information on a collapsed card is allowed only if
            # it was also absent on the original list. Reject any observed
            # change to a previously known state or registration status.
            def same_status(row):
                return all(row[k] in (target[k],self.verified[k]) for k in ("state","registration"))
            if self.operation=="create":
                added=[r for r in rows if r["ref"]==self.intent["reference"] and
                       all(r[k]==target[k] for k in ("offer","action","course","city"))]
                confirmed=(len(added)==1 and len(matches)==1 and same_status(matches[0]) and
                           all(matches[0][k]==target[k] for k in ("start","end","city","course")) and
                           all(added[0][k]==self.intent[k] for k in ("start","end"))
                           and added[0]["state"] not in ("brouillon","archivee"))
            elif self.operation == "delete":
                confirmed = complete and not matches
            elif len(matches) == 1 and self.operation == "update":
                confirmed = (all(matches[0][k] == self.intent[k] for k in ("start", "end"))
                             and all(matches[0][k]==target[k] for k in ("city","course")) and same_status(matches[0]))
            else:
                confirmed = len(matches) == 1 and matches[0]["registration"] == ("open" if self.operation == "open" else "closed")
            return "catalogue_confirmed" if confirmed else "catalogue_uncertain"
        except PortalThrottled:
            raise
        except Exception as exc:
            self.diag["failure"] = type(exc).__name__ if type(exc).__name__ in {
                "Error", "ValueError", "KeyError", "Incomplete", "TimeoutError", "StopRun", "AttributeError", "TypeError"
            } else "other"
            if self.sent:
                return "catalogue_uncertain"
            if self.diag["stage"]=="operation":
                try:
                    self.diag["controls_on_form"]=self.page.evaluate("""() => {
                      const shown=e=>e.getClientRects().length>0;
                      const buttons=Array.from(document.querySelectorAll('button,a,[role=button]')).filter(shown);
                      const form=Array.from(document.querySelectorAll('input,textarea,select,mat-select')).filter(shown);
                      const text=document.body.innerText.toLowerCase();
                      return {inputs:form.length,disabled:form.filter(e=>e.disabled).length,
                        invalid:form.filter(e=>e.matches('.ng-invalid,[aria-invalid=true]')).length,
                        choices:buttons.filter(e=>/dupliquer|modifier/i.test(e.innerText)&&e.innerText.length<70).map(e=>[e.tagName,e.innerText.length,!!e.disabled,/session/i.test(e.innerText)]).slice(0,5),
                        types:form.map(e=>e.type||e.tagName).slice(0,16),
                        labels:['dupliquer','modifier','identifiant','vérifier','valider','enregistrer','date de début','obligatoire','erreur','déjà utilisé','confirmer','inscription'].filter(k=>text.includes(k)),
                        buttons:buttons.filter(e=>/valider|vérifier|enregistrer|confirmer/i.test(e.innerText)).map(b=>!!b.disabled).slice(0,8)};
                    }""")
                except Exception:
                    pass
            if self.operation == "check":
                if self.reads and scope(self.page.url) and isinstance(exc,Incomplete):
                    rows = self.partial_rows(self.observed_rows.values())
                    if rows:
                        self.save(rows,False)
                        return "catalogue_partial"
                return "catalogue_unavailable"
            if self.diag["stage"] in ("workspace","menu","offers","open_menu","pagination"):
                return "catalogue_unavailable"
            return "catalogue_blocked" if self.diag["stage"] == "operation" else "catalogue_stale"
        finally:
            self.armed = False
