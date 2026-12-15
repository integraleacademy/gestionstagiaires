"""Continue only successful, scoped catalogue list GETs from this tab.

No endpoint, new filter, or credential is supplied by Plateforme Gestion.
Parent keys must come from the same run's official list. These reads cannot
select a control for a change.
"""
import json
import re
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

from edof_directory import private_headers, check_throttling
from edof_readonly_test import SIRET
from edof_throttle import PortalThrottled

PAGE = {"page", "pagenumber", "pageindex", "numpage", "indexpage", "currentpage", "numeropage"}
OFFSET = {"offset", "first", "start", "startindex", "firstresult", "skip"}
SIZE = {"max", "size", "pagesize", "limit", "maxresults", "resultsperpage", "perpage",
        "itemsperpage", "numberofitemsperpage", "nbparpage", "taillepage", "count"}
SAFE_ID = re.compile(r"[\w@()+.-]{1,140}")
TOTAL = ("totalNumberOfTrainings","numberOfTrainings","totalElements","totalCount","numberOfItems",
         "totalItems","total","nbFormations","nbTotal","totalTrainings","totalResults","numberOfResults",
         "nbResults","nbTrainings","totalNumberOfElements","totalNumberOfItems","totalNbOfTrainings",
         "totalRecords","totalResultCount","nbTotalElements","totalNumberOfResults","totalOffers")


def parent_url(url, old, new, *, require_all=False):
    """Replace whole, witnessed parent keys only, never URL fragments or text."""
    if len(new) != len(old) or not old or len(old) > 2:
        return
    if any(not SAFE_ID.fullmatch(v) or v in (".","..") for v in old+new):
        return
    if len(set(old)) != len(old):
        return
    origin = urlsplit(url)
    found = set()

    def replace(token):
        for i, original in enumerate(old):
            if token in (original, SIRET+"_"+original):
                found.add(i)
                return token[:-len(original)] + new[i]
        if len(old)==2 and token in ("_".join(old), SIRET+"_"+"_".join(old)):
            found.update((0,1))
            return token[:-len("_".join(old))]+"_".join(new)
        return token

    path = "/".join(quote(replace(unquote(v)),safe="()+@") for v in origin.path.split("/"))
    query = [(k,replace(v) if re.fullmatch(r"(?:id|(?:training|action|trainingaction|formation|offer)(?:id|ref|key)?)",k,re.I) else v)
             for k,v in parse_qsl(origin.query,keep_blank_values=True)]
    if len(old)-1 not in found or (require_all and len(found)!=len(old)):
        return
    return origin._replace(path=path,query=urlencode(query)).geturl()


def continuation(url, length, index):
    parts = urlsplit(url)
    pairs = parse_qsl(parts.query,keep_blank_values=True)
    offsets = [(k,v) for k,v in pairs if k.lower() in PAGE | OFFSET]
    limits = [(k,v) for k,v in pairs if k.lower() in SIZE and v.isdigit() and int(v)==length]
    if len(offsets)==1 and offsets[0][1] in ("0","1"):
        field, value = offsets[0]
        if field.lower() in OFFSET and int(value):
            return
        position = int(value)+index*(length if field.lower() in OFFSET else 1)
    elif not offsets and len(limits)==1 and index==1 and length<100:
        field, position = limits[0][0], 100
    else:
        return
    return parts._replace(query=urlencode([(k,str(position) if k==field else v) for k,v in pairs])).geturl()


class Pages:
    def __init__(self, base, client, guard, diag):
        self.base, self.client, self.guard, self.diag = base, client, guard, diag
        self.examples, self.fetched = {}, set()
        self.stopped = False
        self.failures = 0
        self.empty_actions = set()

    def safe(self, url):
        if not url.startswith(self.base):
            return False
        parts = urlsplit(url)
        path = unquote(parts.path[len(urlsplit(self.base).path):])
        return (not parts.fragment and not re.search(r"\\|%|(?:^|/)\.{1,2}(?:/|$)|registration-folders|invoices|factures",path,re.I)
                and bool(re.search(r"(?:trainings?|catalog|actions?|sessions?|offres?|offers?|formations?)",path,re.I)))

    def remember(self, stage, request, parents, length):
        if (not self.client or stage in self.examples or not length or request.method!="GET"
                or not self.safe(request.url)):
            return
        if parents and not parent_url(request.url,parents,parents):
            return
        self.examples[stage] = (request,parents,length)
        self.diag["lists"] = list(self.examples)
        if not parents:
            self.diag["cursor"] = bool(continuation(request.url,length,1))

    def more(self, stage, parents=(), index=1):
        if self.stopped or stage not in self.examples or len(self.fetched)>=45:
            return
        request,old,length = self.examples[stage]
        url = parent_url(request.url,old,parents) if parents else continuation(request.url,length,index)
        if not url or not self.safe(url) or url in self.fetched or url == request.url:
            return
        self.guard()
        self.fetched.add(url)
        self.diag["continued"] = len(self.fetched)
        try:
            response = self.client.get(url, headers=private_headers(request), timeout=15000, max_redirects=0)
            try:
                check_throttling(response)
                if response.status != 200 or not self.safe(response.url):
                    self.diag["list_status"] = response.status
                    self.failures += 1
                    # An isolated server error on one list does not invalidate
                    # other parents. Never retry this URL, and always stop on
                    # permission, identity, redirect or rate limit responses.
                    self.stopped = response.status not in (404,500) or self.failures>=3
                    return
                raw = response.body()
                if len(raw)<=4000000:
                    result = json.loads(raw)
                    # A bare empty list has no row IDs to compare. Count it
                    # only when the observed, unfiltered request identifies
                    # both parents, with neither a redirect nor pagination.
                    if stage=="sessions" and result==[] and len(parents)==2:
                        exact=parent_url(request.url,old,parents,require_all=True)==url
                        if exact and not urlsplit(url).query and response.url==url:
                            self.empty_actions.add(parents)
                            self.diag["empty_actions"]=len(self.empty_actions)
                        else:
                            self.diag["unconfirmed_empty"]=[exact,bool(urlsplit(url).query),response.url==url]
                    return result
            finally:
                response.dispose()
        except PortalThrottled:
            raise
        except Exception:
            self.stopped = True
            self.diag["list_unavailable"] = True
