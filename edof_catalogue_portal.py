"""Read the EDOF catalogue tree, then interact with one verified session at most.

No API route is invented for an operation. Only the portal's own form may
issue a single, scoped request, after a fresh match on all three identifiers.
"""
from datetime import date
import json
from pathlib import Path
import re
import secrets
import time
import unicodedata
from urllib.parse import unquote, urlsplit

from edof_academy_catalogue import course_key
from edof_catalogue import SNAPSHOT, key
from edof_directory import normalized, session_date
from edof_readonly_test import SIRET
from edof_throttle import PortalThrottled

DOM = Path(__file__).with_name("edof_catalogue_dom.js").read_text(encoding="utf-8")
ORIGIN = "https://of.moncompteformation.gouv.fr"
MONTHS = "janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre".split()
DATE = re.compile(r"\b(?:(\d{4})[.-](\d\d)[.-](\d\d)|(\d{1,2})(?:er)?[ ./-]+([a-z]+|\d{1,2})\.?[ ./-]+(\d{4}))\b")
COURSES = {"APS", "A3P", "DIRIGEANT initial", "SSIAP 1", "SSIAP 1 + SST", "SSIAP 2", "SSIAP 3"}
IDENTIFIER = re.compile(r"[\w.()+@/-]{1,140}")
MENU = {"delete": "Supprimer", "update": "Modifier", "open": "Ouvrir à l’inscription", "close": "Fermer à l’inscription"}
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
                    "first size number totalNumberOfTrainings totalNumberOfElements totalNumberOfPages").split())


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
    status = normalized(item["line"])
    state = next((name for name in ("active", "validee", "brouillon", "archivee")
                  if re.search(r"\b" + name + r"\b", status)), "unknown")
    registration = "unknown"
    if re.search(r"\b(?:fermee|fermees|non ouverte)\b", status):
        registration = "closed"
    elif re.search(r"\b(?:ouverte|ouvertes)\b", status):
        registration = "open"
    line = re.sub(r"\b(?:id|identifiant(?: interne)?)\s*:\s*" + re.escape(item["ref"]), "", item["line"], flags=re.I)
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


def scope(url):
    return url.startswith(ORIGIN + "/espace-prive/")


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
        for field in ("totalNumberOfTrainings","numberOfTrainings","totalTrainings","totalNumberOfElements",
                      "totalElements","totalCount","numberOfItems","totalItems","totalResults","total","nbFormations"):
            n = obj.get(field)
            if type(n) is int and n >= count:
                numbers.add(n)
        for field in ("content","data","result","trainings","pagination","page","paging","pageInfo"):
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
        course = course_key(title)
        offer_id = object_reference(offer, "trainingId")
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
                state = normalized(pick(item,"state","status","currentState","statut"))
                state = {"active":"active","activated":"active","valid":"validee","validated":"validee",
                         "validee":"validee","draft":"brouillon","brouillon":"brouillon","archived":"archivee",
                         "archivee":"archivee"}.get(state,"unknown")
                reg=normalized(pick(item,"registrationState","registrationStatus"))
                registration={"closed":"closed","opened":"open","open":"open","fermee":"closed","ouverte":"open"}.get(reg,"unknown")
                for name in ("openToRegistration","openedForRegistration","isOpenForRegistration","registrationOpen"):
                    if type(item.get(name)) is bool:
                        registration="open" if item[name] else "closed"
                yield dict(offer=offer_id,action=action_id,ref=ref,course=course,city=place,start=start,end=end,
                           state=state,registration=registration)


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
    def __init__(self, page, spec, vault, prefix, checkpoint):
        self.page, self.spec, self.vault, self.prefix = page, spec, vault, prefix
        self.checkpoint = checkpoint
        self.intent = spec["intent"]
        self.operation = self.intent["operation"]
        self.armed = self.sent = False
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

    def metrics(self):
        return {**self.diag, "reads":self.reads, "private_reads":self.diag_reads, "sent":self.sent, "status":self.status}

    def capture(self, response):
        if (response.request.method != "GET" or response.status != 200 or
                not response.url.startswith(ORIGIN + self.prefix)):
            return
        self.diag_reads += 1
        tail = urlsplit(response.url).path[len(self.prefix):].lower()
        if not re.search(r"trainings?|offres?|catalog|actions?|sessions?|offers?|formations?", tail) or "registration-folders" in tail:
            return
        self.reads += 1
        # The total of the offer list helps detect collapsed or paginated results.
        reading_total = self.diag["stage"] == "offers" and self.total is None
        stage = self.diag["stage"]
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
            self.capture_descriptions(body)
            if self.operation != "check":
                self.witness(body)
            elif stage in ("offers","pagination","actions","sessions"):
                for entry in from_payload(body):
                    self.captured[key(entry)] = entry
                self.diag["nested"] = len(self.captured)
        except Exception:
            pass

    def capture_descriptions(self, body):
        """Use only the list and the action or session requested by this tab."""
        stage = self.diag["stage"]
        data = body
        for nested in ("content","data","result"):
            if isinstance(data,dict) and isinstance(data.get(nested),dict):
                data = data[nested]
        if stage in ("offers","pagination"):
            candidates = data if isinstance(data,list) else children_of(data,"trainings","items","content","results")
            total = offer_total(body,len(candidates))
            if total is not None and candidates:
                if self.total is not None and total != self.total:
                    self.diag["total_changed"] = True
                self.total = self.diag["total"] = total
            self.diag["list_size"] = len(candidates)
            for obj in candidates:
                if isinstance(obj,dict):
                    ref=object_reference(obj,"trainingId")
                    title=pick(obj,"title","trainingTitle","label","name")
                    if ref and title:
                        self.descriptions[ref]=title
            return
        if not self.current_offer or stage not in ("actions","sessions"):
            return
        source = self.current_offer
        candidates = data if isinstance(data,list) else children_of(data,"items","content","results","actions","trainingActions","trainingSessions","sessions")
        if not candidates:
            return
        self.diag[stage+"_size"] = len(candidates)
        if stage=="actions":
            for obj in candidates:
                if not isinstance(obj,dict):
                    continue
                ref = object_reference(obj,"trainingActionId")
                if ref and location_of(obj):
                    self.places[(source["ref"],ref)] = location_of(obj)
            return
        if not self.current_action:
            return
        item = self.current_action
        place = self.places.get((source["ref"],item["ref"])) or city(item["line"]) or city(source["line"])
        for raw in candidates:
            if not isinstance(raw,dict):
                continue
            parent_id = pick(raw,"trainingActionId","actionId").removeprefix(SIRET+"_")
            offer_id = pick(raw,"trainingId").removeprefix(SIRET+"_")
            if ((parent_id and parent_id not in (item["ref"],source["ref"]+"_"+item["ref"])) or
                    (offer_id and offer_id != source["ref"])):
                continue
            ref = object_reference(raw,"sessionId")
            start = session_date(pick(raw,"startDate","beginDate","sessionStartDate","dateDebut","dateDebutSession"))
            end = session_date(pick(raw,"endDate","sessionEndDate","dateFin","dateFinSession"))
            if ref and start and end and end >= start:
                entry=dict(offer=source["ref"],action=item["ref"],ref=ref,start=start,end=end,
                           course=source["course"],city=place,state="unknown",registration="unknown")
                self.by_action.setdefault((source["ref"],item["ref"]),{})[ref] = entry
                if self.operation=="check":
                    self.captured[key(entry)] = entry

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
                and data.get("trainingActionId") in (row["action"], SIRET+"_"+row["action"])
                and session_date(data.get("sessionStartDate") or data.get("startDate")) == row["start"]
                and session_date(data.get("sessionEndDate") or data.get("endDate")) == row["end"]):
            self.witnessed.add(session_id)
        for value in data.values():
            if isinstance(value, (dict,list)):
                self.witness(value, depth+1)

    def allows_simulation(self, request):
        return False

    def allows(self, request):
        if (not self.armed or self.sent or self.operation == "check" or time.time() >= self.spec["expires"]
                or request.resource_type not in ("xhr", "fetch")):
            return False
        try:
            if request.frame != self.page.main_frame or not scope(request.frame.url):
                return False
            suffix = match_path(request.url, self.prefix, self.intent["row"], witnessed=self.witnessed)
            if suffix is None or not allows_body(self.operation, suffix, request.method,
                    request.post_data_json if request.post_data else None, self.intent):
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
        for pos, entry in enumerate(records):
            original = self.headers.get((entry["i"],entry["ref"]))
            if original and original["kind"] in ("offer","action"):
                if entry["kind"] != original["kind"]:
                    self.diag["restored"] = self.diag.get("restored",0)+1
                records[pos] = dict(original,opener=entry["opener"],menu=entry["menu"])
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

    def catalogue(self):
        self.guard()
        self.headers.clear()
        self.page_number = 1
        self.current_offer = self.current_action = None
        self.diag["stage"] = "menu"
        self.total = None
        before = self.reads
        link = self.page.get_by_text(re.compile(r"^\s*(?:voir|consulter|afficher)\s+(?:le|mon)\s+catalogue\s*$", re.I)).filter(visible=True)
        self.diag["catalogue_links"] = self.page.locator('a[href*="catalog" i]').count()
        self.diag["catalogue_labels"] = self.page.get_by_text(re.compile("catalogue",re.I)).filter(visible=True).count()
        target = catalogue_target(self.page, self.diag)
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
        return self.wait(lambda view: self.reads > before and (any(r["kind"]=="offer" for r in view["records"]) or view["empty"]), 22)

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
        view = self.scan()
        if row["count"] and not children(view):
            candidates = ([r for r in view["records"] if r["kind"] == kind] if not parent else self.children(view,"offer",parent))
            same = [r for r in candidates if r["ref"] == ref]
            if len(same) != 1 or not same[0]["opener"]:
                raise Incomplete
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
        if kind=="action" and self.operation=="check" and (parent,ref) in self.by_action:
            # The portal can render only a window of older dates. Use the
            # matching GET only when all visible IDs and dates agree. It may
            # supply missing dates, never an operation button.
            entries = self.by_action[(parent,ref)]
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

    def traversal(self, target=None):
        view = self.catalogue()
        self.diag["stage"] = "tree"
        total = self.total if self.total is not None else view["total"]
        # A long catalogue can lazy-load its next batch at the last card.
        # Stay inside this tab and keep the original controls and traffic limits.
        if self.operation=="check" and not view["next"] and view["ids"] and (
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
            return [], True
        previous = []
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
            for offer in offers:
                if offer["ref"] in seen or not IDENTIFIER.fullmatch(offer["ref"]):
                    if target:
                        raise Incomplete
                    self.diag["skipped_offers"] = self.diag.get("skipped_offers",0)+1
                    complete = False
                    continue
                seen.add(offer["ref"])
                self.diag["offers"] += 1
                offer["course"] = course_key(re.split(r"\bID\s*:", offer["line"], flags=re.I)[0] or offer["title"])
                if self.descriptions.get(offer["ref"]):
                    offer["course"] = course_key(self.descriptions[offer["ref"]]) or offer["course"]
                if not offer["course"]:
                    offer["course"] = course_key(offer["title"] or offer["line"])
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
                    complete = False
                for action in actions:
                    if not IDENTIFIER.fullmatch(action["ref"]):
                        complete = False
                        continue
                    if target and target["action"] != action["ref"]:
                        continue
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
                    if len(items) != action["count"]:
                        self.diag["session_mismatch"] = self.diag.get("session_mismatch",0)+1
                        complete = False
                    for item in items:
                        if not IDENTIFIER.fullmatch(item["ref"]):
                            complete = False
                            continue
                        row = session_row(offer, action, item)
                        fingerprint = key(row)
                        if fingerprint in valid:
                            if target:
                                raise Incomplete
                            complete = False
                            continue
                        valid.add(fingerprint)
                        if not row["start"]:
                            complete = False
                        if not target and row["start"]:
                            self.observed_rows[fingerprint] = row
                        rows.append(row)
                        self.diag["sessions"] = len(rows)
                    if target:
                        matches = [(r, item) for item in items if (r := session_row(offer, action, item))["ref"] == target["ref"]]
                        if (not complete or len(matches) != 1 or matches[0][0] != target or not matches[0][1]["menu"]):
                            raise Incomplete
                        return matches[0][1], True
            if total is not None and len(seen)==total and not view["next"]:
                break
            current = self.scan()
            if not current["next"] and not view["next"]:
                break
            self.diag["stage"] = "pagination"
            if current["next"] != 1:
                raise Incomplete
            self.headers.clear()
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
        return rows, complete and not self.diag.get("total_changed") and total == len(seen)

    def partial_rows(self, rows):
        # Prefer the visible controls over a second representation of the
        # same session. Only use the private response for additional dates.
        merged = [self.captured.get(key(r), r) if not r["start"] else r for r in rows]
        present = {key(r) for r in merged}
        return merged + [entry for k,entry in self.captured.items() if k not in present]

    def save(self, rows, complete):
        self.diag["saved"] = len(rows)
        self.diag["dated"] = sum(bool(r["start"]) for r in rows)
        self.diag["located"] = sum(bool(r["city"]) for r in rows)
        self.vault.put(SNAPSHOT, dict(rows=rows, complete=complete, checked=time.time(),
                                     version=secrets.token_hex(16)), ttl=7*86400)

    def change(self, item):
        self.diag["stage"] = "operation"
        menu = self.control("menu", item["i"])
        text = MENU[self.operation]
        if menu.evaluate("e => e.tagName") == "SELECT":
            option = menu.locator("option").filter(has_text=label(text))
            if option.count() != 1:
                raise Incomplete
            self.armed = self.operation in ("open", "close")
            menu.select_option(label=option.inner_text())
        else:
            menu.click(timeout=5000)
            choice = one(self.page.get_by_text(label(text)))
            self.armed = self.operation in ("open", "close")
            choice.click(timeout=5000)
        if self.operation == "update":
            dates_fields = self.page.locator('input[matdatepicker]:visible, input.mat-datepicker-input:visible, input[placeholder*="JJ/MM/AAAA" i]:visible, input[type=date]:visible')
            dates_fields.first.wait_for(state="visible", timeout=8000)
            if dates_fields.count() != 2:
                raise Incomplete
            for index, field in enumerate(("start", "end")):
                control = dates_fields.nth(index)
                if session_date(control.input_value()) != self.intent["row"][field]:
                    raise Incomplete
                iso = self.intent[field]
                control.fill(iso if control.get_attribute("type") == "date" else date.fromisoformat(iso).strftime("%d/%m/%Y"))
                control.press("Tab")
                if session_date(control.input_value()) != iso:
                    raise Incomplete
            save = self.page.get_by_role("button", name=re.compile(r"^\s*enregistrer les modifications\s*$", re.I))
            validate = self.page.get_by_role("button",name=label("Valider")).filter(visible=True)
            if self.intent["row"]["state"] in ("validee","active") and validate.count():
                # When both buttons exist the other button saves a draft.
                save = validate
            save = one(save)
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
                rows, complete = self.traversal()
                if not complete and self.captured:
                    rows = self.partial_rows(rows)
                self.save(rows, complete)
                return "catalogue_ready" if complete else "catalogue_partial"
            snap = self.vault.get(SNAPSHOT)
            if not snap or snap["version"] != self.intent["version"] or self.spec["expires"] <= time.time():
                return "catalogue_stale"
            target = self.intent["row"]
            item, _ = self.traversal(target)
            self.change(item)
            self.page.wait_for_timeout(650)
            rows, complete = self.traversal()
            self.save(rows, complete)
            matches = [r for r in rows if key(r) == key(target)]
            if self.operation == "delete":
                confirmed = complete and not matches
            elif len(matches) == 1 and self.operation == "update":
                confirmed = (all(matches[0][k] == self.intent[k] for k in ("start", "end"))
                             and all(matches[0][k] == target[k] for k in ("state","registration")))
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
            if self.operation == "check":
                if self.reads and scope(self.page.url) and isinstance(exc,Incomplete):
                    rows = self.partial_rows(self.observed_rows.values())
                    if rows:
                        self.save(rows,False)
                        return "catalogue_partial"
                return "catalogue_unavailable"
            return "catalogue_blocked" if self.diag["stage"] == "operation" else "catalogue_stale"
        finally:
            self.armed = False
