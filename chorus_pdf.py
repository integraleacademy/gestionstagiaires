"""Read-only, local invoice recognition. Qonto reconciliation uses existing invoice lists."""
from datetime import date, timedelta
from decimal import Decimal
import re
import subprocess
import unicodedata

from lxml import etree
import pymupdf

LIMITS = dict(number=100, recipient=160, siret=14, service=80, commitment=80,
              title=250, contact=250, issued=10, amount=16)
FL_NUMBER = r'(?<![A-Z0-9])FL-\d{4}-\d{1,10}(?![A-Z0-9])'
MONTHS = 'jan fev mar avr mai jui juil aou sep oct nov dec'.split()
DATE = r'(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{4}|\d{1,2}(?:er)? [a-z]{3,10}\.? \d{4})(?!\d)'
MONEY = r'(?:eur\b|€)?\s*(\d{1,3}(?:[ .,\u2019]\d{3})+(?:[.,]\d{2})?|\d{1,9}(?:[.,]\d{2})?)(?![\d.,])'
SIRET = r'(?<!\d)(?:\d[.\- ]*){13}\d(?![ .\-]?\d)'
NO = r'(?:n[°ºo]\.?|numero|num\.?|#)'
BUYER = r"(?:destinataire|factur[eé]e? [aà]|client|acheteur|adresse de facturation|b[eé]n[eé]ficiaire)"
OCR_PAGES = 2


def clean(value):
    return ' '.join(str(value or '').replace('\x00', '').split()).strip()


def fold(text):
    return ''.join(ch for ch in unicodedata.normalize('NFD', text.lower())
                   if not unicodedata.combining(ch)).replace('’', "'").replace('–', '-').replace('‑', '-')


def iso(value):
    value = fold(clean(value)).replace('1er ', '1 ')
    if value.isdigit() and len(value) == 8:
        value = f'{value[:4]}-{value[4:6]}-{value[6:]}'
    parts = re.split(r'[-/. ]+', value)
    if len(parts) != 3:
        return ''
    if len(parts[0]) == 4:
        parts.reverse()
    day, month, year = parts
    if not month.isdigit():
        month = '7' if month.startswith('juil') else str(next(
            (i for i, prefix in enumerate(MONTHS, 1) if month.startswith(prefix)), 0))
    try:
        return date(int(year), int(month), int(day)).isoformat() if len(year) == 4 else ''
    except ValueError:
        return ''


def price(value):
    raw = re.sub(r"[\s'’]", '', clean(value))
    if not re.fullmatch(r'\d[\d.,]{0,16}', raw):
        return ''
    raw = re.sub(r'[.,](?=\d{3}(?:[.,]|$))', '', raw).replace(',', '.')
    if not re.fullmatch(r'\d{1,9}(?:\.\d{1,2})?', raw) or Decimal(raw) <= 0:
        return ''
    return f'{Decimal(raw):.2f}'


def siret(value):
    raw = re.sub(r'[\s.\-]', '', clean(value))
    return raw if re.fullmatch(r'\d{14}', raw) else ''


def fields(**values):
    return {k: clean(v)[:LIMITS[k]] for k, v in values.items() if k in LIMITS and clean(v)}


def xml_fields(doc):
    """Use only the buyer party and the invoice total, never seller ID or balance."""
    for name in doc.embfile_names()[:12]:
        if not name.lower().endswith('.xml'):
            continue
        try:
            info = doc.embfile_info(name)
            if not 0 < info.get('size', 0) <= 1500000:
                continue
            raw = doc.embfile_get(name)
            if len(raw) > 1500000:
                continue
            root = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True,
                                                          load_dtd=False, huge_tree=False))
            if root.getroottree().docinfo.doctype:
                continue
            def values(*paths):
                for path in paths:
                    for item in root.iterfind('./' + '/'.join('{*}' + part for part in path.split('/'))):
                        yield clean(item.text)
            def value(*paths):
                return next(filter(bool, values(*paths)), '')
            if etree.QName(root).localname == 'CrossIndustryInvoice':
                header = 'SupplyChainTradeTransaction/ApplicableHeaderTradeAgreement/'
                payment = 'SupplyChainTradeTransaction/ApplicableHeaderTradeSettlement/'
                party = header + 'BuyerTradeParty/'
                if value(payment + 'InvoiceCurrencyCode') not in ('EUR', ''):
                    continue
                return fields(
                    number=value('ExchangedDocument/ID'),
                    issued=iso(value('ExchangedDocument/IssueDateTime/DateTimeString')),
                    amount=price(value(payment+'SpecifiedTradeSettlementHeaderMonetarySummation/GrandTotalAmount')),
                    recipient=value(party+'Name'),
                    siret=next(filter(bool, map(siret, values(party+'SpecifiedLegalOrganization/ID',
                                                            party+'GlobalID', party+'ID'))), ''),
                    service=value(header+'BuyerReference'),
                    commitment=value(header+'BuyerOrderReferencedDocument/IssuerAssignedID'),
                    contact=value(party+'DefinedTradeContact/PersonName',
                                  party+'DefinedTradeContact/EmailURIUniversalCommunication/URIID'),
                    title=value('SupplyChainTradeTransaction/IncludedSupplyChainTradeLineItem/SpecifiedTradeProduct/Name'))
            if etree.QName(root).localname == 'Invoice' and value('DocumentCurrencyCode') in ('EUR', ''):
                party = 'AccountingCustomerParty/Party/'
                return fields(number=value('ID'), issued=iso(value('IssueDate')),
                              amount=price(value('LegalMonetaryTotal/TaxInclusiveAmount')),
                              recipient=value(party+'PartyLegalEntity/RegistrationName', party+'PartyName/Name'),
                              siret=siret(value(party+'PartyLegalEntity/CompanyID', party+'PartyIdentification/ID')),
                              contact=value(party+'Contact/Name', party+'Contact/ElectronicMail'),
                              service=value('BuyerReference'), commitment=value('OrderReference/ID'),
                              title=value('InvoiceLine/Item/Name', 'InvoiceLine/Item/Description'))
        except (ValueError, KeyError, RuntimeError, TypeError, etree.XMLSyntaxError):
            continue
    return {}


def buyer_fields(lines):
    # Keep extraction local to the buyer block. The supplier's footer also has a SIRET.
    for i, line in enumerate(lines):
        match = re.match(r'^' + BUYER + r'(?:\s*[:\-]\s*|\s*$|\s+)(.*)$', line, re.I)
        if not match:
            continue
        if re.match(r'^(?:n[°o]|id\b|réf\.? |siret|contact\b)', match[1], re.I):
            continue
        block = []
        for item in [match[1], *lines[i+1:i+9]]:
            if not item:
                continue
            if re.match(r"^(?:emetteur|vendeur|fournisseur|description|produits?|date\b|objet\b|"
                        r"facture\b|designation\b|prestations?\b|total\b|coordonnees|conditions|"
                        r"integrale (?:securite|academy)|capital social|mentions legales)", fold(item)):
                break
            block.append(item)
        if not block:
            continue
        name = re.split(r'\s+(?:SIRET|SIREN|TVA|N°|Code service)\b', block[0], flags=re.I)[0].strip(' -:')
        if not re.search(r'[a-zA-Z]{2}', name) or re.match(r'^\d{1,5}\s|^siret|^siren', fold(name)):
            continue
        section = '\n'.join(block)
        tax = re.search(r'(?:siret|n[°o] (?:de )?siret)\s*[:\-]?\s*(' + SIRET + ')', section, re.I)
        mail = re.search(r'[\w.+\-]+@[\w.\-]+\.[a-z]{2,}', section, re.I)
        return fields(recipient=name, siret=siret(tax[1]) if tax else '', contact=mail[0] if mail else '')
    return {}


def read_text(text):
    lines = [clean(line) for line in text.splitlines() if clean(line)]
    text = '\n'.join(lines)
    low = fold(text)
    def after(label, value, group=1):
        m = re.search(r'(?:(?<!\w)|(?=\n))(?:' + label + r')\s*[:#\-]?\s*' + value, low)
        return text[m.start(group):m.end(group)].strip() if m else ''
    def code(label):
        return after(label, r'([a-z0-9][a-z0-9._/\-]{0,79})\b')
    number = after(r'(?:'+NO+r" (?:de (?:la )?)?facture|facture ?"+NO+r"|invoice (?:no\.?|number))",
                   r'([a-z0-9][a-z0-9._/\-]{0,99})\b')
    if not re.search(r'\d', number):
        number = after('facture|invoice', r'((?=[a-z0-9._/\-]{0,14}\d)[a-z0-9][a-z0-9._/\-]{1,99})\b')
    if not number and (m := re.search(FL_NUMBER, text, re.I)):
        number = m[0].upper()
    issued = after(r"date (?:d[^\w\n]?emission|(?:de )?(?:la )?facture|de facturation|du document)|"
                   r"emis[e]? le|facture du|invoice date|issue date", '('+DATE+')')
    if not issued:
        issued = after(r'(?:^|\n)date|facture [^\n]{1,60}? du', '('+DATE+')')
    total = after(r"(?:montant (?:total )?|total (?:general )?|prix total )(?:t\.?t\.?c\.?|toutes taxes comprises)"
                  r"(?: \(?(?:eur|€)\)?)?|total (?:incl\.? vat|including tax)", MONEY)
    if not total:
        total = after(r"(?:^|\n)(?:net a payer|montant total|total a payer|total)(?: en euros?)?", MONEY)
    title = after(r'(?:^|\n)(?:stagiaire|apprenant|objet(?: de la facture)?|intitule(?: de la formation)?)\s*[:\-]', r'([^\n]{1,250})')
    if not title:
        title = after(r'(?:^|\n)(?:designation|description|prestations?|produits? et services)[^\n]*\n', r'([^\n]{1,200})')
        title = re.sub(r' \d+(?:[,.]\d+)? (?:unité[s]? )?\d+(?: \d{3})?[.,]\d{2}(?: .*)?$', '', title, flags=re.I)
    if not title:
        title = after(r'(?:^|\n)', r'(formation [^\n]{2,180})')
    service = code(r"code (?:du |de )?service(?: (?:execut(?:eur|ant)|destinataire|chorus(?: pro)?))?|service destinataire")
    order = code(r"(?:"+NO+r" ?)?(?:d[^\w\n]?)?engagement(?: juridique)?|(?:bon|numero) de commande|"
                 r"reference (?:de )?(?:la )?commande|purchase order|(?:^|\n)ej\b")
    routed = after(r"(?:siret (?:du |de l')?(?:destinataire|client|acheteur)|siret chorus(?: pro)?)", '(' + SIRET + ')')
    buyer = buyer_fields(lines)
    if routed:
        buyer['siret'] = siret(routed)
    return fields(**buyer, number=number, issued=iso(issued), amount=price(total),
                  title=title, service=service, commitment=order)


def ocr(page):
    """No third-party upload. Bound both the raster size and OCR runtime."""
    scale = min(2.5, 2450 / max(page.rect.width, page.rect.height, 1))
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY)
    try:
        result = subprocess.run(['tesseract', 'stdin', 'stdout', '-l', 'fra+eng'],
                                input=pix.tobytes('png'), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=9, check=False)
        return result.stdout[:100000].decode('utf-8', 'replace')
    except (OSError, subprocess.TimeoutExpired):
        return ''


def recognize(content, filename):
    text, columns, scanned = [], [], 0
    with pymupdf.open(stream=content, filetype='pdf') as doc:
        structured = xml_fields(doc)
        for i in sorted(set([0, doc.page_count-1, *range(min(3, doc.page_count))])):
            page = doc[i]
            raw = page.get_text('text', sort=True)[:50000]
            if len(clean(raw)) < 45 and page.get_images() and scanned < OCR_PAGES:
                scanned += 1
                raw = ocr(page) or raw
            text.append(raw)
            if i == 0:
                # Addresses are often displayed side by side, with the buyer on the right.
                rect = page.rect
                area = pymupdf.Rect(rect.width * .46, 0, rect.width, rect.height * .68)
                columns.append(page.get_text('text', clip=area, sort=True)[:10000])
                columns.append(page.get_text('text', sort=False)[:20000])
    found = read_text('\n'.join(text))
    for raw in reversed(columns):
        other = read_text(raw)
        # Keep a company's name, SIRET and contact together, especially when
        # extraction order interleaves adjacent columns.
        if other.get('recipient'):
            different = found.get('recipient') != other['recipient']
            for key in ('recipient', 'siret', 'contact'):
                if other.get(key):
                    found[key] = other[key]
                elif different:
                    found.pop(key, None)
        found = {**other, **found}
    found.update(structured)
    printed = bool(found.get('number'))
    if not printed and (match := re.search(FL_NUMBER, filename, re.I)):
        found['number'] = match[0].upper()
    method = 'Factur-X / XML' if structured else 'scan' if scanned else 'PDF'
    return found, method, printed


def qonto_match(host, found, filename):
    """Read an existing invoice only. Never send the file or PDF text to any API."""
    number = found.get('number', '')
    if not re.fullmatch(FL_NUMBER, number, re.I) or not host._qonto_is_configured():
        return {}, {}
    number = number.upper()
    # Use the same date filters as the CPF discovery process. Match the full
    # number locally. The YYMM prefix on a Qonto download only narrows the search.
    params = {'per_page':100, 'exclude_imported':'false', 'sort_by':'created_at:desc'}
    prefix = re.match(r'^(\d{2})(0[1-9]|1[0-2])-FL-20\1-', filename, re.I)
    if found.get('issued'):
        when = date.fromisoformat(found['issued'])
    elif prefix:
        when = date(2000 + int(prefix[1]), int(prefix[2]), 15)
    else:
        when = None
    if when and 1900 <= when.year <= 9900:
        params['filter[created_at_from]'] = f'{when - timedelta(days=19)}T00:00:00Z'
        params['filter[created_at_to]'] = f'{when + timedelta(days=20)}T23:59:59Z'
    candidates = {}
    for page in (1, 2):
        result = host.list_qonto_invoices({**params, 'page':page})
        candidates.update({item['id']:item for item in host._iter_qonto_invoice_payloads(result)
                           if item.get('id') and host._qonto_invoice_number(item).strip().upper() == number})
        if candidates or not (result.get('meta') or {}).get('next_page'):
            break
    if len(candidates) != 1:
        return {}, {}
    key, = candidates
    invoice = host._qonto_invoice_payload(host.get_qonto_invoice(key))
    if (invoice.get('id') != key or host._qonto_invoice_number(invoice).strip().upper() != number
            or invoice.get('status') not in ('paid', 'unpaid', 'overdue', 'partially_paid')
            or invoice.get('currency', 'EUR') != 'EUR'):
        return {}, {}
    total = host._qonto_invoice_total_cents_for_discovery(invoice)
    issued = iso(invoice.get('issue_date'))
    if not total or total <= 0 or not issued:
        return {}, {}
    amount = f'{Decimal(total) / 100:.2f}'
    if (found.get('amount') and found['amount'] != amount) or (found.get('issued') and found['issued'] != issued):
        return {}, {}
    client_id, company = host._qonto_invoice_client_identity(invoice)
    client = invoice.get('client') if isinstance(invoice.get('client'), dict) else {}
    if not company and client_id and re.fullmatch(r'[\w-]+', str(client_id)):
        try:
            client = host._qonto_request('GET', '/v2/clients/'+str(client_id)).get('client') or {}
            company = client.get('name') or ''
        except (RuntimeError, ValueError, KeyError):
            client = {}
    tax = siret(client.get('tax_identification_number'))
    if tax and found.get('siret') and tax[:9] != found['siret'][:9]:
        return {}, {}
    description = read_text(host._qonto_invoice_discovery_text(invoice))
    items = invoice.get('items') or [{}]
    data = fields(number=number, issued=issued, amount=amount, recipient=company,
                  title=description.get('title') or items[0].get('title'),
                  siret=description.get('siret') or tax, service=description.get('service'),
                  commitment=invoice.get('purchase_order'), contact=client.get('email'))
    return data, invoice
