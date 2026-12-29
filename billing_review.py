"""Read-only local discrepancies. No bank calls, no ledger mutations or totals."""
from collections import Counter


def funding_review(trainee, entries, cents):
    """Distinguish ambiguous overlap from a repeated source above a known price."""
    if not trainee.get('financings') or len(entries) < 2:
        return None
    keys = [(x['type'], str(x['ref'])) for x in entries]
    if len(set(keys)) != len(keys):
        return 'block'
    try:
        cap = cents(trainee.get('training_price'))
    except (TypeError, ValueError):
        cap = 0
    funded = sum(cents(x['amount']) for x in entries)
    old = {(x['type'], cents(x['amount'])) for x in entries if x['ref'] == 'legacy'}
    structured = [x for x in entries if x['ref'] != 'legacy']
    duplicate = any((x['type'], cents(x['amount'])) in old for x in structured)
    if cap > 0 and funded > cap and duplicate:
        return 'block'
    if (cap <= 0 and duplicate) or (old and structured and 0 < cap < funded):
        return 'check'
    return None


def _positive(value):
    try:
        return max(0,int(str(value or 0)))
    except (TypeError,ValueError):
        return 0


def collect(data, lines, tenant, cents, *, describe_detached=None):
    def own(row):
        return isinstance(row,dict) and str(row.get('partner_id') or tenant)==tenant
    people={}
    for s in data.get('sessions') or []:
        if not own(s):
            continue
        for p in s.get('trainees',s.get('stagiaires')) or []:
            if own(p) and p.get('id'):
                key=str(s.get('id') or ''),str(p['id'])
                people[key]=' '.join(str(p.get(k) or '') for k in ('first_name','last_name')).strip()
    def pair(line):
        return str(line.get('sessionId') or ''),str(line.get('traineeId') or '')
    def qid(line):
        return line.get('qontoInvoiceId') or line.get('qonto_invoice_id')
    raw=[r for r in data.get('billing_lines') or [] if own(r)]
    prohibited={r.get('id') for r in data.get('billing_lines') or [] if isinstance(r,dict) and not own(r)}
    visible=[l for l in lines if pair(l) in people and l.get('id') not in prohibited]
    known={l['id'] for l in visible}
    all_ids=Counter(str(qid(l)) for l in visible if qid(l))
    reviews=[]
    seen=set()

    def add(kind,row,expected=None):
        sid,tid=pair(row)
        key=(kind,sid,tid,'' if kind=='funding' else str(row.get('id') or ''),'' if kind=='funding' else str(qid(row) or ''))
        if key in seen:
            return
        seen.add(key)
        associated=(sid,tid) in people
        reviews.append(dict(kind=kind,sessionId=sid if associated else '',traineeId=tid if associated else '',
            person=people.get((sid,tid),'')[:150],
            specificCase=bool(row.get('specificCase')),
            invoiceDate=str(row.get('issue_date') or row.get('issueDate') or row.get('invoiceDate') or row.get('invoice_date') or '')[:10],
            invoiceGeneratedAt=str(row.get('invoiceGeneratedAt') or '')[:40],
            invoiceStatus=str(row.get('invoiceStatus') or '')[:30],
            number=str(row.get('qontoInvoiceNumber') or row.get('invoiceNumber') or '')[:96],
            invoiceCents=_positive(row.get('qonto_total_amount_cents') or row.get('qontoTotalAmountCents')) or None,
            localCents=expected))
        if kind == 'detached' and describe_detached is not None:
            reviews[-1]['details'] = describe_detached(row)

    for row in raw:
        if row.get('id') in known or row.get('id') in prohibited:
            continue
        if qid(row) or row.get('qontoDraftId') or row.get('qontoInvoiceNumber') or row.get('invoiceStatus')=='external_generated':
            add('detached',row)
    for row in visible:
        if row.get('fundingConflict') or row.get('fundingReview'):
            add('funding',row)
        if qid(row) and all_ids[str(qid(row))]>1:
            add('duplicate',row)
        if row.get('creditNoteStatus')=='requested' and not row.get('qontoCreditNoteId'):
            add('credit',row)
        if row.get('invoiceStatus') in ('cancelled','canceled','deleted'):
            if _positive(row.get('qonto_amount_paid_cents') or row.get('qontoAmountPaidCents')):
                add('receipt',row)
            continue
        remote=_positive(row.get('qonto_total_amount_cents') or row.get('qontoTotalAmountCents'))
        if qid(row) and remote:
            try:
                local=cents(row.get('amount'))
            except ValueError:
                local=None
            if local!=remote:
                add('amount',row,local)
    return reviews
