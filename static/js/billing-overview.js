// One primary follow-up status per document. Auxiliary tags never add invoices.
(function (root) {
  'use strict';
  const schedules = typeof module !== 'undefined' && module.exports
    ? require('./billing-schedule-status.js') : root.BillingSchedule;
  const labels = {
    detached:'Pièce hors de la liste de facturation', amount:'Écart de montant',
    credit:'Avoir à confirmer', receipt:'Règlement sur pièce annulée',
    attachment:'Session CPF à vérifier', duplicate:'Facture liée plusieurs fois', funding:'Financement à vérifier'
  };
  const clean = s => String(s ?? '').trim().toUpperCase();
  const numberOf = l => clean(l.qontoInvoiceNumber);
  const pair = l => JSON.stringify([l.sessionId || '', l.traineeId || l.studentId || '']);
  const amount = l => Math.round(Number(l.amountTTC ?? l.amount ?? 0)*100);
  const categories = ['issues','scheduled','specific','prepare','settled','waiting','unconfirmed','external','cancelled'];
  const priorities = ['missing','partial','excess','uncertain','attachment','duplicate','amount','credit','receipt','funding','sync'];
  const statusText = {
    missing:'Sans paiement prévu', partial:'Solde non couvert', excess:'Trop programmé',
    uncertain:'Échéancier à vérifier', covered:'Échéancier couvert', pending:'En traitement',
    sync:'Données à vérifier', ...labels
  };

  const paris = new Intl.DateTimeFormat('sv-SE', {
    timeZone:'Europe/Paris', year:'numeric', month:'2-digit', day:'2-digit'
  });
  const calendarYear = (now = new Date()) => paris.format(now).slice(0,4);
  function day(value) {
    const s = String(value || '').trim();
    if (!/^20\d\d-\d\d-\d\d(?:$|[T ])/.test(s)) return '';
    const date = new Date(s.slice(0,10)+'T00:00:00Z');
    if (!Number.isFinite(date.valueOf()) || date.toISOString().slice(0,10)!==s.slice(0,10)) return '';
    if (s.length===10 || !/(Z|[+-]\d\d:?\d\d)$/i.test(s)) return s.slice(0,10);
    const instant = new Date(s);
    return Number.isFinite(instant.valueOf()) ? paris.format(instant) : '';
  }
  // An exercise follows the document, never a training, payment or sync date.
  // Never invent an issue day from a number, a draft or an external marker.
  function period(line) {
    const status = clean(line.invoiceStatus);
    const number = clean(line.qontoInvoiceNumber || line.number);
    if (status==='DRAFT' || (['NOT_INVOICED','NOT_GENERATED'].includes(status) &&
        !line.qontoInvoiceId && !number && !line.cpfWedofInvoice)) {
      return {year:'pending', date:'', source:'pending'};
    }
    const issue = day(line.invoiceDate) || day(line.qonto_invoice?.issue_date) ||
      day(line.issue_date) || day(line.issueDate) || day(line.invoice_date);
    if (issue) return {year:issue.slice(0,4), date:issue, source:'issue'};
    const ref = /^FL-(20\d\d)-\d+$/.exec(number)?.[1];
    const created = day(line.invoiceGeneratedAt);
    if (ref && (!created || created.slice(0,4)!==ref)) return {year:ref, date:'', source:'number'};
    if (created) return {year:created.slice(0,4),date:created,source:'creation'};
    return {year:'unknown',date:'',source:'unknown'};
  }
  // A transferred trainee can leave a zero-value WEDOF reference in the
  // previous session. Keep both links, but only one financial document. Do
  // not decide which registration is correct, or merge competing receipts.
  function cpfSessionLinks(regular, cpf, factsFor) {
    const aliases=new Map(), linked=new Set();
    for (const ref of cpf) {
      const number=numberOf(ref);
      if (!ref.cpfWedofReferenceOnly || !ref.cpfPaymentUnknown || ref.specificCase ||
          ref.qontoInvoiceId || ref.qontoDraftId || !ref.traineeId || !ref.sessionId ||
          !/^FL-20\d{2}-\d+$/.test(number) || amount(ref)!==0 ||
          Number(ref.qonto_total_amount_cents||0)!==0 || Number(ref.qonto_amount_paid_cents||0)!==0) continue;
      const matches=regular.filter(l=>numberOf(l)===number);
      if (matches.length!==1) continue;
      const row=matches[0];
      if (!row.id || !row.qontoInvoiceId || !row.sessionId || !factsFor(row).cpf ||
          row.traineeId!==ref.traineeId || row.sessionId===ref.sessionId ||
          !cpf.some(c=>c.id===row.id && c.qontoInvoiceId===row.qontoInvoiceId && numberOf(c)===number)) continue;
      if (!aliases.has(row.id)) aliases.set(row.id,[]);
      aliases.get(row.id).push(ref);
      linked.add(ref);
    }
    const enrich=l=>aliases.has(l.id)?{...l,otherCpfSessions:aliases.get(l.id)}:l;
    return {regular:regular.map(enrich),cpf:cpf.filter(l=>!linked.has(l)).map(enrich)};
  }
  function documentPeriod(members) {
    const years = new Set(members.map(l=>period(l).year));
    return years.size===1 ? [...years][0] : 'unknown';
  }
  function separateCase(follow, member) {
    // Keep the flag on the source record in case a return reopens the balance.
    if (follow.key==='settled') return follow;
    const {primary, issues, ...financial} = follow;
    return {...financial, key:'specific', title:'Cas spécifique',
      detail:member.specificCaseReason || 'Suivi individuel', issues:[], notes:issues};
  }
  function classify(line, facts, signals = [], today) {
    const follow = classifyPayment(line, facts, signals, today);
    return line.specificCase ? separateCase(follow,line) : follow;
  }
  function classifyPayment(line, facts, signals, today) {
    const {invoice, payment, control, external, cpf, exists, cancelled, p} = facts;
    const registration = !!line.registrationCancelled;
    const open = !registration && !cancelled && !external && exists && !line.cpfPaymentUnknown &&
      ['sent','finalized','paid','generated'].includes(invoice) && !control;
    const due = open ? p.remaining_amount_cents : null;
    const paidInFull = open && due===0 && payment==='paid' && p.total_amount_cents>0;
    const plan = !cpf && ((!external && exists) || registration || cancelled) ? schedules.evaluate(line, due ?? 0, today) : null;
    const problems = new Map();
    function issue(code, message) {
      if (!problems.has(code)) problems.set(code, message || statusText[code]);
    }
    const result = (key, title, detail) => ({
      key, title, detail, plan, due, open, issues:Array.from(problems,([code,message])=>({code,message}))
    });
    // These are strictly zero-value references to the same trainee and
    // invoice. Once paid, keep the old session as information in the detail.
    if (line.otherCpfSessions?.length && !paidInFull) {
      issue('attachment','Même référence CPF sur plusieurs sessions. Le montant de la facture est compté une seule fois.');
    }
    for (const signal of signals) {
      if (labels[signal.kind]) issue(signal.kind, labels[signal.kind]);
    }
    if (!registration && !cancelled) {
      if (line.fundingConflict || line.fundingReview) issue('funding','Vérifier la répartition des financements.');
      if (line.creditNoteStatus === 'requested' && !line.qontoCreditNoteId) issue('credit','Émission de l’avoir à confirmer.');
      if (control || (exists && !external && invoice==='not_invoiced')) issue('sync',line.syncWarning || 'Contrôler la pièce dans Qonto.');
      if (open && (!Number.isSafeInteger(due) || !Number.isSafeInteger(p.paid_amount_cents) ||
          p.paid_amount_cents < 0 || p.paid_amount_cents > p.total_amount_cents ||
          (amount(line)>0 && p.total_amount_cents!==amount(line)) ||
          Math.abs(due+p.paid_amount_cents-p.total_amount_cents)>=10)) {
        issue('amount','Vérifier les montants de la facture et de la fiche.');
      }
      if (open && due > 0 && plan && !['covered','pending'].includes(plan.state)) issue(plan.state, plan.reason);
    }
    if (cancelled && p.paid_amount_cents > 0 && !external) issue('receipt');
    if ((registration || cancelled || (open && due===0)) && plan && plan.items.length) {
      issue('excess',registration || cancelled ? 'Un ordre reste prévu après annulation.' : 'Un ordre reste prévu sur une facture soldée.');
    }
    if (line.specificCase && paidInFull && !problems.has('amount')) {
      // Preserve any warnings (including an outstanding debit) on the row.
      const {issues, ...paid}=result('settled','Soldée','Aucun solde restant');
      return {...paid,issues:[],notes:issues};
    }
    if (problems.size) {
      const first=priorities.find(code=>problems.has(code)) || problems.keys().next().value;
      return {...result('issues',statusText[first],problems.get(first)),primary:first};
    }
    if (cancelled || registration) return result('cancelled',registration?'Inscription annulée':'Facture annulée','Hors encaissements attendus');
    if (external) return result('external','Hors logiciel','Paiement suivi à part');
    if (!exists || invoice==='draft') return result('prepare',invoice==='draft'?'À finaliser':'À facturer',invoice==='draft'?'Brouillon créé':'Facture à générer');
    if (cpf && line.cpfPaymentUnknown) {
      return result('unconfirmed','CPF à confirmer','Facture référencée, règlement inconnu. Solde exclu des encaissements attendus.');
    }
    if (payment==='paid' || (open && due===0)) return result('settled','Soldée',
      line.otherCpfSessions?.length ? 'Autre session référencée dans WEDOF' : 'Aucun solde restant');
    if (cpf && due>0) return result('waiting','CPF à recevoir','Solde dû par la Caisse des Dépôts. Date de versement non confirmée.');
    if (plan && ['covered','pending'].includes(plan.state)) return result('scheduled',statusText[plan.state],'Les échéances couvrent la totalité du solde.');
    issue('sync');
    return {...result('issues',statusText.sync,'Contrôler le statut de la facture.'),primary:'sync'};
  }

  // Group before filtering: an allocation conflict must survive a search for
  // a single trainee. Use stable Qonto identifiers, never names or amounts.
  function groupInvoices(lines, factsFor, reviews = [], today) {
    const index = new Map(), unmatched = [], groups = [];
    const keyOf = (l,i) => {
      const id = clean(l.qontoInvoiceId || l.qontoDraftId);
      const n = numberOf(l);
      if (id) return 'id:'+id;
      if (n && /\d/.test(n)) return 'number:'+n;
      return 'row:'+(l.id || i);
    };
    const numberKeys = new Map();
    lines.forEach((l,i)=>{
      const n=numberOf(l);
      if (n && /\d/.test(n) && (l.qontoInvoiceId || l.qontoDraftId)) {
        if (!numberKeys.has(n)) numberKeys.set(n,new Set());
        numberKeys.get(n).add(keyOf(l,i));
      }
    });
    lines.forEach((l,i)=>{
      const known=numberKeys.get(numberOf(l));
      const key=known?.size===1 ? [...known][0] : keyOf(l,i);
      if (!index.has(key)) {
        const group={key,members:[],signals:[],order:i};
        index.set(key,group);groups.push(group);
      }
      const g=index.get(key);
      g.members.push(l);
      if (known?.size>1) g.signals.push({kind:'duplicate'});
    });
    for (const review of reviews) {
      const hit = review.kind==='detached' ? [] : groups.filter(g=>g.members.some(l=>{
        if (!review.traineeId || pair(l)!==pair(review)) return false;
        return review.kind==='funding' || (review.number && clean(review.number)===numberOf(l)) ||
          (!review.number && review.kind!=='funding' && (l.qontoInvoiceId || l.qontoDraftId));
      }));
      if (hit.length===1 || (hit.length && review.kind==='funding')) hit.forEach(g=>g.signals.push(review));
      else unmatched.push(review);
    }
    for (const g of groups) {
      g.line=g.members.find(l=>!l.registrationCancelled) || g.members[0];
      g.facts=factsFor(g.line);
      g.conflict = g.members.length>1 || g.signals.some(r=>r.kind==='duplicate');
      if (g.conflict) g.signals.unshift({kind:'duplicate'});
      g.follow=g.conflict ? {
        key:'issues', primary:'duplicate', title:labels.duplicate,
        detail:'Contrôler le rattachement de la pièce avant de comptabiliser le règlement.',
        plan:null, due:null, open:false,
        issues:[...new Set(g.signals.map(s=>s.kind))].map(code=>({code,message:labels[code]}))
      } : classify(g.line,g.facts,g.signals,today);
      const tagged = g.members.find(l=>l.specificCase);
      if (g.conflict && tagged) g.follow=separateCase(g.follow,tagged);
      g.year=documentPeriod(g.members);
      g.registrationCancelled=g.members.every(l=>l.registrationCancelled);
      // A single document may appear against multiple dossiers. Don't
      // attribute the receipt to any of them or sum conflicting totals.
      g.cents = g.conflict || g.registrationCancelled || g.facts.cancelled ? null : amount(g.line);
      if (!Number.isSafeInteger(g.cents)) g.cents=null;
    }
    return {groups,unmatched};
  }

  function summarize(groups) {
    const stats=Object.fromEntries(categories.map(key=>[key,{count:0,cents:0,known:0}]));
    let total=0;
    for (const g of groups) {
      const key=g.follow.key, bucket=stats[key];
      bucket.count++;
      if (g.cents==null) continue;
      total+=g.cents;
      const sum=key==='settled'?g.facts.p.paid_amount_cents:
        ['issues','waiting','scheduled','specific','unconfirmed'].includes(key)?g.follow.due:g.cents;
      if (Number.isSafeInteger(sum)) {bucket.cents+=sum;bucket.known++;}
    }
    return {stats,total,count:groups.length};
  }

  const api={calendarYear,period,cpfSessionLinks,classify,groupInvoices,summarize,categories,labels,statusText,priorities};
  if(typeof module!=='undefined' && module.exports) module.exports=api;
  else root.BillingOverview=api;
})(typeof window!=='undefined'?window:globalThis);
