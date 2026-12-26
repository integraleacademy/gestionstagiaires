/* The server projects cents, eligibility and dates. Cards, print, export and
 * the visible list share exactly the same filtered rows (before pagination). */
(() => {
  'use strict';
  const root = document.getElementById('ia-facturation');
  if (!root) return;
  const el = key => document.getElementById('ia-' + key);
  const esc = escapeHtml;
  const toast = (message,type) => {
    const notice=el('feedback');
    notice.textContent=message;
    notice.hidden=false;
    notice.classList.toggle('ia-failure',type==='error');
    clearTimeout(notice.timer);
    notice.timer=setTimeout(()=>{notice.hidden=true;},type==='error'?10000:5000);
  };
  const money = new Intl.NumberFormat('fr-FR', {style:'currency', currency:'EUR'});
  const euros = n => Number.isSafeInteger(n) ? money.format(n/100) : '—';
  const date = value => value ? String(value).slice(0,10).split('-').reverse().join('/') : '—';
  const time = stamp => stamp && !isNaN(Date.parse(stamp)) ? new Date(stamp).toLocaleString('fr-FR',
    {dateStyle:'short',timeStyle:'short',timeZone:'Europe/Paris'}) : 'non disponible';
  const normalize = s => String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase().trim();
  const sum = (rows, key) => rows.reduce((a, r) => a + r[key], 0);
  const count = (n, word) => n + ' ' + word + (n > 1 ? 's' : '');
  const checked = r => Object.keys(r.flags).length > 0;
  const registrationKey = r => r.sid && r.tid ? JSON.stringify([r.sid,r.tid]) : r.id;
  const checkCount = rows => new Set(rows.filter(checked).map(registrationKey)).size;
  function contextCounts(list) {
    const files=new Set(list.map(registrationKey)).size;
    const invoices=list.filter(r=>r.invoiced && !r.flags.duplicate).length;
    const payers=new Set(list.filter(r=>r.payer && !r.flags.orphan).map(r=>
      r.funding==='PERSONNEL'?registrationKey(r):r.funding+'|'+normalize(r.payer))).size;
    return [count(files,'dossier'),count(invoices,'facture'),count(payers,'payeur')].join(' · ');
  }
  const groups = {open:r=>r.due>0, late:r=>r.late>0, issue:r=>r.bill>0, check:checked, all:()=>true};
  const titles = {open:'À encaisser',late:'En retard',issue:'À facturer',check:'À vérifier',all:'Toutes les lignes'};
  const mainKey = {open:'due',late:'late',issue:'bill',check:'due',all:'due'};
  const states = {not_invoiced:'À créer',draft:'Brouillon',sent:'Envoyée',finalized:'Finalisée',
    external_generated:'Hors logiciel',cancelled:'Annulée',control:'À contrôler'};
  const channels = {to_deposit:'À déposer',deposited:'Déposée',rejected:'Rejetée',redeposited:'Redéposée'};
  const payments = {
    partial:r=>r.due && r.paid>0, unpaid:r=>r.due && !r.paid,
    paid:r=>r.invoiced && !r.excluded && r.due===0, next:r=>!!r.next,
    missing:r=>r.due && r.sepa && !r.next, reject:r=>r.flags.reject, plan:r=>r.flags.plan,
    specific:r=>r.flags.specific, excess:r=>r.flags.excess, credit:r=>r.flags.credit, unknown:r=>r.excluded && checked(r), stale:r=>r.stale
  };
  const names = ['search','funding','session','formation','person','status','payment','chorus','dates','from','to','min','max','sort'].filter(k=>el(k));
  const values = () => Object.fromEntries(names.map(k=>[k,el(k).value]));
  const writable = root.dataset.write==='1';
  if(!writable){
    el('export').hidden=true;
    el('batch').hidden=true;
  }
  const api = '/api/admin/billing-lines/overview';
  const size = 40;
  const initial = new URLSearchParams(location.search);
  const saved = history.state?.billing || {};
  let chosen = new Set(), batch=false, page=Math.max(0,saved.page||0);
  let group = Object.hasOwn(groups, saved.group) ? saved.group : (initial.get('view')==='cpf'?'all':'open');
  let list=[], current=[], rows=[], ready=false, busy=false, loading=false, data, detailId='', detailRows=[], serial=0;
  let lastRead=0, failed=false;
  const get = async url => {
    const response = await fetch(url,{headers:{Accept:'application/json'},cache:'no-store'});
    const obj = await parseJsonResponse(response,'Lecture impossible. Vérifiez votre connexion.');
    if (!response.ok || !obj.ok) throw new Error(obj.error||'Lecture impossible');
    return obj;
  };
  const options = (key, entries) => {
    const input=el(key), old=input.value;
    input.length=1;
    [...entries].sort((a,b)=>a[1].localeCompare(b[1],'fr')).forEach(([v,label])=>input.add(new Option(label,v)));
    if (old && !entries.has(old)) input.add(new Option('Hors de la liste actuelle',old));
    input.value=old;
  };
  const remember = () => {
    // Keep searches out of HTTP request URLs and server logs.
    history.replaceState({...history.state,billing:{page,group,filters:values(),expanded:!el('filters').hidden}},'');
  };
  const priority = r => r.flags.reject || r.flags.chorus ? 0 : r.late ? 1 :
    r.flags.plan || r.flags.credit || r.flags.duplicate ? 2 : checked(r) ? 3 : r.due ? 4 : r.bill ? 5 : 6;
  function compare(a,b,mode) {
    if(mode==='name')return a.name.localeCompare(b.name,'fr');
    if(mode==='issued')return b.issued.localeCompare(a.issued);
    if(mode==='deadline')return (a.deadline||'9999').localeCompare(b.deadline||'9999');
    if(mode==='balance')return b.due-a.due;
    return priority(a)-priority(b) || b.late-a.late || (a.next||a.deadline||'9999').localeCompare(b.next||b.deadline||'9999')
      || b[mainKey[group]]-a[mainKey[group]] || a.name.localeCompare(b.name,'fr');
  }
  function filter(r,f,words){
    const stamp=r[f.dates];
    return (!words.length||words.every(word=>r.search.includes(word))) && (!f.funding||r.funding===f.funding)
      && (!f.session||r.sid===f.session) && (!f.person||r.tid===f.person) && (!f.formation||r.formation===f.formation)
      && (!f.status||(f.status==='inactive'?r.inactive:r.state===f.status))
      && (!f.payment||payments[f.payment](r)) && (!f.chorus||(f.chorus==='any'?r.chorus:r.chorus===f.chorus))
      && (!f.from||stamp>=f.from) && (!f.to||stamp&&stamp<=f.to)
      && (!f.min||r.total>=Math.round(Number(f.min)*100)) && (!f.max||r.total<=Math.round(Number(f.max)*100));
  }
  function cards(base){
    root.querySelectorAll('[data-show]').forEach(button=>{
      const key=button.dataset.show;
      button.setAttribute('aria-pressed',String(group===key));
      if(key==='all')return;
      const matches=base.filter(groups[key]);
      button.querySelector('b').textContent=key==='check'?count(checkCount(matches),'dossier'):euros(sum(matches,mainKey[key]));
      button.querySelector('small').textContent=key==='check'?
        count(matches.filter(r=>r.excluded).length,'ligne')+' hors totaux':
        key==='issue'?count(matches.length,'ligne')+' · '+count(matches.filter(r=>r.state==='draft').length,'brouillon'):
        count(matches.length,'facture')+(key==='open'?' · dont '+count(matches.filter(payments.partial).length,'partielle'):'');
    });
  }
  function follow(r){
    let label='', tone='', sub='';
    if(r.orphanPlan){label='Échéancier non rattaché';tone='check';}
    else if(r.inactive){label='Inscription annulée';tone='check';}
    else if(r.state==='cancelled'){label='Facture annulée';}
    else if(r.excluded){label='Solde à confirmer';tone='check';}
    else if(r.bill){label=r.state==='draft'?'Brouillon':'À facturer';}
    else if(payments.paid(r)){label='Soldée';tone='paid';}
    else if(r.flags.reject){label='Rejet SEPA';tone='late';}
    else if(r.late){label='En retard';tone='late';}
    else if(r.flags.plan||r.flags.pending){label='SEPA à vérifier';tone='check';}
    else if(r.due){label=r.paid?'Règlement partiel':'Non réglée';}
    else {label=states[r.state]||'À vérifier';tone='check';}
    if(r.next)sub='Prélèvement le '+date(r.next)+(r.nextAmount?' · '+euros(r.nextAmount):' · montant à vérifier');
    else if(r.due && !r.sepa && r.deadline)sub='Échéance le '+date(r.deadline);
    else if(r.due && r.sepa)sub='Aucune prochaine date confirmée';
    else if(r.issued)sub='Émission le '+date(r.issued);
    const flag = r.flags.excess || r.flags.chorus || r.flags.plan || r.flags.edit || (r.flags.reject && label==='Rejet SEPA' ? '' : Object.values(r.flags)[0]);
    return `<span class="ia-follow"><span class="ia-state ${tone}">${esc(label)}</span>
      ${r.late?`<small class="ia-red">${euros(r.late)} en retard</small>`:''}
      ${sub?`<small>${esc(sub)}</small>`:''}
      ${flag&&flag!==label?`<small>${esc(flag)}</small>`:''}
      ${r.chorus?`<small>Chorus Pro · ${esc(channels[r.chorus])}</small>`:''}</span>`;
  }
  const eligible = r=>r.pdf || (writable && r.generate);
  function item(r,index,printing){
    const checkbox=!printing && batch && eligible(r)?`<input type="checkbox" class="no-print" data-select="${esc(r.id)}" aria-label="Sélectionner ${esc(r.payer+' '+r.number)}" ${chosen.has(r.id)?'checked':''}>`:'';
    const amount = r.excluded?'—':r.bill?euros(r.bill):r.invoiced?euros(r.due):'—';
    const caption = r.excluded?'Hors totaux':r.bill?'À facturer':'Reste dû';
    const ident = [r.name!==r.payer?r.name:'',r.formation].filter(Boolean).join(' · ');
    const ref = [r.number,r.funding==='CPF'&&r.ref?'CPF '+r.ref:'',states[r.state]].filter(Boolean).join(' · ');
    return `<article class="ia-item">${checkbox}
      <button class="ia-grid" type="button" aria-expanded="false" aria-controls="ia-row-${index}" data-detail-id="${esc(r.id)}">
        <span class="ia-payer">${esc(r.payer||r.name||'Payeur à identifier')}<small>${esc(ident)}</small><small>${esc(ref)}</small></span>
        <span class="ia-num"><span class="ia-inset">Facturé</span>${r.invoiced&&r.total?euros(r.total):'—'}</span>
        <span class="ia-num"><span class="ia-inset">Encaissé</span>${r.excluded?'—':r.invoiced||r.paid?euros(r.paid):'—'}</span>
        <span class="ia-num ia-balance"><span class="ia-inset">${caption}</span>${amount}
        ${r.excluded||r.bill&&group!=='issue'?`<small>${caption}</small>`:''}</span>
        ${follow(r)}<span class="ia-toggle"></span>
      </button><div class="ia-details" id="ia-row-${index}" hidden></div></article>`;
  }
  function draw(printing=false) {
    if(!ready)return;
    const f=values(), words=normalize(f.search).split(/\s+/).filter(Boolean);
    const base=rows.filter(r=>filter(r,f,words));
    cards(base);
    list=base.filter(groups[group]).sort((a,b)=>compare(a,b,f.sort));
    page=Math.min(page, Math.max(Math.ceil(list.length/size)-1,0));
    current=list.slice(page*size,(page+1)*size);
    const shown=printing?list:current;
    el('list').innerHTML=shown.map((r,i)=>item(r,i,printing)).join('')||
      '<div class="ia-blank">Aucune ligne pour cette sélection. <button type="button" data-reset-all>Voir toutes les lignes</button></div>';
    el('pages').hidden=list.length<=size;
    el('prev').disabled=page===0;
    el('next').disabled=(page+1)*size>=list.length;
    el('position').textContent=`Page ${page+1} sur ${Math.ceil(list.length/size)}`;
    const active=names.filter(k=>f[k] && !(k==='dates'&&f[k]==='issued'));
    const advanced=active.filter(k=>!['funding','search'].includes(k));
    el('more').textContent=advanced.length?`Filtres (${advanced.length})`:'Filtres';
    el('clear').hidden=!active.length;
    el('scope').textContent=titles[group]+' · '+count(list.length,'ligne')+
      (list.length && (group==='all'||group==='check')?' · '+contextCounts(list):'')+
      (printing&&active.length?' · '+active.map(k=>el(k).selectedOptions?.[0]?.text||f[k]).join(' · '):'');
    el('label').textContent=group==='issue'?'À facturer':group==='all'||group==='check'?'Solde / à émettre':'Reste dû';
    const due=sum(list,'due'), late=sum(list,'late'), bill=sum(list,'bill');
    const parts=[`<strong>Reste à encaisser · ${euros(due)}</strong>`,`Dont en retard · ${euros(late)}`];
    if(bill||group==='issue')parts.push(`<strong>À facturer · ${euros(bill)}</strong>`);
    if(group==='issue')parts.splice(0,2);
    if(list.some(r=>r.excluded))parts.push(count(list.filter(r=>r.excluded).length,'ligne')+' hors totaux');
    el('total').innerHTML=parts.map(x=>`<span>${x}</span>`).join('');
    el('export').disabled=!due||busy||failed;
    el('batch').disabled=!list.some(eligible)||busy||failed;
    syncSelection();
    remember();
  }
  function resetView(resetGroup){
    for(const k of names) {const node=el(k); if(node.options)node.selectedIndex=0;else node.value='';}
    if(resetGroup)group='all';
    advanced(false);
    change();
  }
  function advanced(open){
    el('filters').hidden=!open;
    el('more').setAttribute('aria-expanded',String(open));
  }
  function change({keepPage=false,keepBatch=false}={}){
    serial++; detailId=''; detailRows=[]; chosen.clear();
    if(!keepBatch)batch=false;
    if(!keepPage)page=0;
    draw();
  }
  function notice(msg=''){
    const node=el('alert');
    node.hidden=!msg&&!data?.notices.length;
    node.textContent=msg || (data?.notices||[]).join(' ');
    if(!msg && !node.hidden){
      const plans=rows.filter(r=>r.flags.plan);
      if(plans.length){
        const plansBtn=document.createElement('button');
        plansBtn.type='button';
        plansBtn.textContent='Échéanciers à vérifier ('+checkCount(plans)+')';
        plansBtn.onclick=()=>{group='check';resetView(false);el('payment').value='plan';advanced(true);change();};
        node.append(plansBtn);
      }
      const btn=document.createElement('button');
      btn.type='button'; btn.textContent='Voir les contrôles';
      btn.onclick=()=>{group='check';resetView(false);};
      node.append(btn);
    }
  }
  async function refresh(){
    if(loading)return;
    loading=true;
    el('refresh').disabled=true;
    try{
      data=await get(api+'?cards=1');
      rows=data.rows;
      for(const r of rows)r.search=normalize([r.payer,r.name,r.number,r.formation,r.session,r.ref,r.funding,
        r.total/100,r.due/100,euros(r.total),euros(r.due),...Object.values(r.flags)].join(' '));
      options('formation',new Map(rows.filter(r=>r.formation).map(r=>[r.formation,r.formation])));
      options('person',new Map(rows.filter(r=>r.tid).map(r=>[r.tid,r.name||'Sans nom'])));
      options('session',new Map(rows.filter(r=>r.sid).map(r=>[r.sid,[r.session||r.formation,date(r.start)].join(' · ')])));
      if(!ready){
        if(!saved.filters && initial.get('session')){
          if(!rows.some(r=>r.sid===initial.get('session')))el('session').add(new Option('Session sans ligne',initial.get('session')));
          if(initial.get('trainee')){
            if(!rows.some(r=>r.tid===initial.get('trainee')))el('person').add(new Option('Dossier sans ligne',initial.get('trainee')));
            el('person').value=initial.get('trainee');
          }
          el('session').value=initial.get('session');
          group='all';
          saved.expanded=true;
        }
        if(saved.filters)for(const k of names)el(k).value=saved.filters[k]|| (k==='dates'?'issued':'');
        else if(initial.get('view')==='cpf')el('funding').value='CPF';
        advanced(!!saved.expanded);
      }
      lastRead=Date.now(); ready=true; failed=false;
      el('start').textContent=date(data.start);
      el('stamp').textContent='Montants TTC · '+date(data.today)+' · Dernier passage Qonto '+time(data.updated)+(data.checked?' · Contrôle bancaire '+time(data.checked):'');
      notice();
      change({keepPage:true});
    }catch(err){
      failed=true;
      notice(ready?'Actualisation impossible. Dernière liste conservée, actions suspendues.':'Chargement impossible. Actualisez la page ou reconnectez-vous.');
      if(ready)change({keepPage:true});
      else el('scope').textContent='Aucune donnée chargée';
      console.warn('Lecture de la facturation impossible',err.message);
    }finally{loading=false; el('refresh').disabled=false;}
  }
  window.refreshBillingOverview=refresh;


  const link = (href,label) => `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`;
  const action = (r,cmd,label,style='')=>`<button type="button" class="${style}" data-cmd="${cmd}" data-line="${esc(r.id)}">${esc(label)}</button>`;
  const stat = (title,amount,color='')=>`<div class="${color}">${title}<b>${euros(amount)}</b></div>`;
  const ledger = (a,b,c)=>`<div class="ia-detail-line"><span>${esc(a)}</span><strong>${esc(b)}</strong><span>${esc(c)}</span></div>`;
  const historyLines = events=>events.map(h=>ledger(time(h.at),h.action||'',
    [h.result,h.message].filter(Boolean).join(' · '))).join('')||'<p>Aucun événement enregistré pour cette ligne.</p>';
  root.addEventListener('toggle',async event=>{
    const box=event.target;
    if(!box.open||!box.dataset?.log||box.dataset.loading)return;
    const id=box.dataset.log, body=box.querySelector('div');
    box.dataset.loading='1';
    body.textContent='Lecture de l’historique…';
    try{
      const info=await get(api+'?detail='+encodeURIComponent(id));
      if(!root.contains(box))return;
      const line=info.rows.find(r=>r.id===id);
      body.innerHTML=historyLines(line.history);
      box.querySelector('summary').textContent='Historique · '+line.history.length;
      delete box.dataset.log;
    }catch{
      body.textContent='Historique indisponible. Fermez puis rouvrez pour réessayer.';
    }finally{delete box.dataset.loading;}
  },true);
  function invoice(r) {
    const links=[], edits=[];
    const src=r.source;
    if(r.pdf)links.push(link('/admin/qonto/invoices/'+encodeURIComponent(r.bankId)+'/pdf','Voir le PDF'));
    if(r.wedof && /^https:\/\/(?:[a-z0-9-]+\.)*wedof\.fr\//i.test(r.wedof))links.push(link(r.wedof,'Voir dans WEDOF'));
    if(r.chorus)links.push(link('/admin/sessions/facturation?view=chorus','Ouvrir Chorus Pro'));
    if(writable && !failed && src){
      const canIssue=!r.inactive && !r.excluded && r.funding!=='CPF' && r.bill && !src.fundingConflict && !src.generationInProgress;
      if(canIssue && r.state==='not_invoiced' && r.chorus!=='to_deposit'){
        links.push(action(r,'create',src.invoicePartIndex>1?'Facturer le solde':'Créer la facture','ia-primary'));
        edits.push(action(r,'external','Marquer comme facturée ailleurs'));
      }
      if(canIssue && r.state==='draft' && r.bankId)links.push(action(r,'finalize','Finaliser le brouillon','ia-primary'));
      if(src.qontoInvoiceId)links.push(action(r,'sync','Vérifier sur Qonto'));
      if(!r.inactive && r.funding!=='CPF'){
        edits.push(action(r,'specific',src.specificCase?'Retirer le cas spécifique':'Signaler un cas spécifique'));
        if(r.state==='external_generated'||r.state==='control'||(src.specificCase && r.bankId)){
          edits.push(action(r,'reset','Retirer le lien local','ia-danger'));
        }
      }
    }
    const warnings=Object.values(r.flags);
    const heading=[r.number||states[r.state]||'Pièce à contrôler',r.payer||r.name,r.funding==='PERSONNEL'?'Personnel':r.funding==='CPF'?'CPF':'Autre financeur'].join(' · ');
    const dates=[states[r.state]||'État inconnu',r.issued?'Émise le '+date(r.issued):'',r.deadline?'Échéance le '+date(r.deadline):'',
      r.sent?'Envoi le '+date(r.sent):'',r.paidAt&&payments.paid(r)?'Soldée le '+date(r.paidAt):'',
      r.chorus?'Chorus Pro · '+channels[r.chorus]+' '+date(r.chorusDate):'',r.ref?'WEDOF '+r.ref:'',r.wedofState].filter(Boolean).join(' · ');
    return `<section class="ia-invoice"><h3>${esc(heading)}</h3><p>${esc(dates)}</p>
      ${warnings.length?`<div class="ia-alert">${esc(warnings.join(' · '))}${r.excluded?' · Hors totaux':''}</div>`:''}
      ${r.reason||r.note?`<p>${esc([r.reason,r.note].filter(Boolean).join(' · '))}</p>`:''}
      <div class="ia-history">
        ${stat(r.invoiced?'Facturé TTC':'Montant de la ligne',r.total||null)}
        ${stat(r.excluded?'Règlement à vérifier':'Encaissé',r.excluded&&!r.paid?null:r.paid,'paid')}
        ${stat(r.bill?'À facturer':'Reste dû',r.excluded?null:r.bill||r.due,'open')}
        ${r.due?stat('Dont en retard',r.late,'late'):''}
        ${r.excess?stat('Excédent à confirmer',r.excess,'check'):''}
        ${r.flags.local?stat('Financement prévu',r.local,'check'):''}
      </div>
      ${(r.transfers||[]).map(t=>ledger('Virement · '+date(t.date),euros(t.cents),t.status==='completed'?'Rapproché':t.status==='reversed'?'Annulé':'En attente')).join('')}
      ${r.orphanPlan&&!r.plan?`<p>Ancien échéancier à contrôler dans Qonto. Aucun montant ajouté aux totaux.</p>`:r.sepa?`<p><b>Échéancier SEPA</b> · Montant prévu ${euros(r.planned)} · Échéances actives ${euros(r.scheduled)} · Mandat ${esc(mandate(r.mandate))}</p>
        ${(r.plan||[]).map(it=>ledger(date(it.date),euros(it.cents),it.label)).join('')||'<p>Aucune échéance enregistrée.</p>'}
        <p>Dernière lecture SEPA · ${time(r.debitSync)}</p>`:''}
      ${r.creditReference?`<p>Référence de l’avoir · ${esc(r.creditReference)}</p>`:''}
      ${r.wedofSynced?`<p>Dernière lecture WEDOF · ${time(r.wedofSynced)}</p>`:''}
      ${r.transferSync?`<p>Dernier contrôle des virements · ${time(r.transferSync)}</p>`:''}
      ${r.chorusSynced?`<p>Dernière lecture de la pièce Chorus · ${time(r.chorusSynced)}</p>`:''}
      ${r.bankId?`<p>Dernière lecture de la facture Qonto · ${time(r.synced)}</p>`:''}
      <div class="ia-actions">${links.join('')}</div>
      <details data-log="${!r.history&&r.historyCount?esc(r.id):''}"><summary>Historique · ${r.historyCount??r.history?.length??0}</summary>
        <div>${r.historyCount&&!r.history?'':historyLines(r.history||[])}</div></details>
      ${edits.length?`<details><summary>Autres actions</summary><div class="ia-actions">${edits.join('')}</div></details>`:''}</section>`;
  }
  function mandate(raw){
    const s=normalize(raw);
    if(['active','signed','valid','validated','approved'].includes(s))return 'validé';
    if(['cancelled','revoked','expired','canceled','inactive'].includes(s))return 'inactif';
    if(s.includes('pending')||s==='created')return 'à signer';
    return 'à confirmer';
  }
  function dossier(focus,info) {
    const t=info.training;
    const url='/admin/sessions/'+encodeURIComponent(focus.sid);
    const main=info.rows.find(r=>r.id===focus.id);
    if(!main||['due','total','paid','bill','late','state','excluded'].some(k=>main[k]!==focus[k]))
      return 'Les montants ou le statut ont changé. Actualisez la liste.';
    const siblings=info.rows.filter(r=>r.id!==focus.id);
    return `<h3>${esc(focus.name||focus.payer||'Dossier à identifier')} · ${esc(focus.session||focus.formation)}</h3>
      ${t?`<div class="ia-actions">
          ${link(url+'/stagiaires/'+encodeURIComponent(focus.tid)+'#conventionFinancementSection','Fiche et financement')}
          ${link(url+'/trainees/financial','Bilan de session')}</div>
          <p>Formation hors CPF · Les montants comprennent les parts non facturées.${t.registration_cancelled?' Inscription annulée, hors totaux.':''}</p>
          <div class="ia-history">${stat('Formation',t.planned_total_cents)}${stat('Facturé',t.invoiced_total_cents)}
            ${stat('Encaissé',t.paid_total_cents,'paid')}${stat('Solde de formation',t.remaining_total_cents,'open')}</div>
          ${t.cash_paid_total_cents?`<details><summary>Dont espèces · ${euros(t.cash_paid_total_cents)}</summary>
            ${info.cash.map(it=>ledger(date(it.date),euros(it.cents),'Espèces')).join('')||'Règlement global enregistré'}</details>`:''}`:''}
      ${invoice(main)}
      ${siblings.length?`<p>Autres financements ou factures du même dossier, indépendamment des filtres</p>${siblings.map(invoice).join('')}`:''}`;
  }
  async function expand(button){
    const token=++serial, id=button.dataset.detailId, panel=document.getElementById(button.getAttribute('aria-controls'));
    const close=detailId===id;
    root.querySelectorAll('[data-detail-id][aria-expanded=true]').forEach(node=>{
      node.setAttribute('aria-expanded','false');
      document.getElementById(node.getAttribute('aria-controls')).hidden=true;
    });
    detailRows=[];detailId='';
    if(close)return;
    detailId=id;
    button.setAttribute('aria-expanded','true');panel.hidden=false;panel.textContent='Chargement de la fiche financière…';
    try{
      const focus=list.find(r=>r.id===id);
      // Use the very same snapshot for the card, the invoice and its other payers.
      const info=data.accounts ? {
        ...data.accounts[focus.account],
        rows:rows.filter(r=>r.id===id || (focus.sid && focus.tid && r.sid===focus.sid && r.tid===focus.tid))
      } : await get(api+'?detail='+encodeURIComponent(id));
      if(token!==serial)return;
      detailRows=info.rows;
      panel.innerHTML=dossier(focus,info);
    }catch{if(token===serial)panel.textContent='Fiche indisponible. Fermez puis rouvrez le détail.';}
  }
  function syncSelection(){
    el('bulk').hidden=!batch;
    el('batch').setAttribute('aria-pressed',String(batch));
    const selectedRows=current.filter(r=>chosen.has(r.id));
    const invoices=selectedRows.filter(r=>r.generate);
    el('n').textContent=count(selectedRows.length,'ligne')+' · '+count(invoices.length,'facture')+' à créer · '+euros(sum(invoices,'bill'));
    if(el('generate'))el('generate').disabled=!invoices.length||busy;
    el('download').disabled=!selectedRows.some(r=>r.pdf)||busy;
    el('select').textContent=chosen.size&&current.filter(eligible).every(r=>chosen.has(r.id))?'Tout désélectionner':'Sélectionner cette page';
  }
  const ask=(title,message,primaryText)=>AppModal.confirm({title,message,primaryText,secondaryText:'Annuler',type:'warning'});
  async function act(cmd,r){
    if(!r?.source||!writable||failed)return;
    const id=r.id, payload={lineId:id,source:'facturation'};
    const path='/api/admin/billing-lines/'+encodeURIComponent(id);
    switch(cmd){
      case 'create': handleOpenGenerateInvoiceModal(r.source);return;
      case 'finalize': await finalizeExistingDraft(r.source);return;
      case 'sync':
        if(!await ask('Vérifier la facture dans Qonto', 'Mettre à jour le suivi local de cette facture à partir de Qonto ?','Vérifier'))return;
        await billingApi(path+'/sync-payment',{});break;
      case 'specific': {
        const enabled=!r.source.specificCase;
        const reason=enabled?await AppModal.prompt('Motif du suivi spécifique','',{title:'Cas spécifique'}):'';
        if(enabled&&!reason?.trim())return;
        if(!enabled&&!await ask('Retirer le signalement','Retirer le cas spécifique pour cette ligne ?','Retirer'))return;
        await billingApi(path+'/specific-case',{enabled,reason});break;
      }
      case 'external': {
        const note=await AppModal.prompt('Référence de la facture ou logiciel utilisé','',{title:'Facturation hors logiciel'});
        if(note===null||note===undefined)return;
        if(!await ask('Facture émise ailleurs',`Confirmer la facturation hors logiciel de ${euros(r.total)} pour ${r.payer} ?`,'Confirmer'))return;
        await billingApi('/api/billing/mark-external',{...payload,note:note||'Facturée hors logiciel'});break;
      }
      case 'reset':
        if(!await ask('Retirer le lien local',`${r.number||r.payer} · Aucune annulation dans Qonto. Vérifiez la facture dans Qonto avant toute nouvelle émission.`,'Retirer le lien'))return;
        await billingApi('/api/billing/cancel-or-reset',payload);break;
      default:return;
    }
    toast('Suivi mis à jour.','success');
    await refresh();
  }
  async function download(path,body,name){
    const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const type=response.headers.get('content-type')||'';
    if(!response.ok||!(/spreadsheetml|application\/zip/.test(type))){
      const result=await parseJsonResponse(response,'Téléchargement impossible.');
      throw new Error(result.error||'Téléchargement impossible.');
    }
    const a=document.createElement('a');
    a.href=URL.createObjectURL(await response.blob());a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
  }
  async function generate(){
    const items=current.filter(r=>chosen.has(r.id)&&r.generate);
    if(!writable||!items.length||failed)return;
    const ids=items.map(r=>r.id);
    const excluded=current.filter(r=>chosen.has(r.id)&&!r.generate);
    const message=items.map((r,i)=>`${i+1}. ${r.payer} · ${r.formation} · ${euros(r.bill)}`).join('\n')+
      (excluded.length?'\n\nDéjà facturées ou non éligibles, exclues de la création\n'+
        excluded.map(r=>[r.payer,r.number,states[r.state]].filter(Boolean).join(' · ')).join('\n'):'');
    if(!await ask(`Créer et finaliser ${count(items.length,'facture')} dans Qonto · ${euros(sum(items,'bill'))}`,
      message+'\n\nSeules les lignes numérotées seront facturées.','Créer et finaliser'))return;
    if(!ids.every(id=>chosen.has(id)&&current.some(r=>r.id===id&&r.generate)))throw new Error('Sélection modifiée. Recommencez.');
    try{
      const result=await billingApi('/api/admin/billing-lines/bulk-generate',{ids,finalize:true,expected:Object.fromEntries(items.map(r=>[r.id,r.bill]))});
      toast(`${result.created.length} créée(s) · ${result.ignored.length} ignorée(s) · ${result.failed.length} échec(s)`,result.failed.length?'error':'success');
    }finally{await refresh();}
  }


  async function handle(node){
    if(node.dataset.cmd)return act(node.dataset.cmd,detailRows.find(r=>r.id===node.dataset.line));
    const key=node.id.replace(/^ia-/,'');
    if(key==='refresh')return refresh();
    if(key==='print'){el('menu').open=false;window.print();return;}
    if(key==='sync'&&writable){
      el('menu').open=false;
      if(!await ask('Synchronisation Qonto','Actualiser les statuts et les paiements locaux depuis Qonto ?','Synchroniser'))return;
      try{
        const res=await billingApi('/api/billing/sync-qonto',{});
        const errors=res.failed_count||res.errors?.length;
        toast(errors?'Synchronisation partielle · '+errors+' erreur(s)':'Synchronisation terminée.', errors?'error':'success');
      }finally{await refresh();}
      return;
    }
    if(failed)return;
    if(key==='generate')return generate();
    if(key==='download'){
      const ids=current.filter(r=>r.pdf&&chosen.has(r.id)).map(r=>r.id);
      if(ids.length)return download('/api/admin/billing-lines/bulk-download',{ids},'References-Qonto.zip');
    }
    if(key==='export'){
      const items=list.filter(r=>r.due).map(r=>[r.id,r.total,r.paid,r.due,r.late]);
      if(items.length)return download(api+'/export',{items},'Reste-a-encaisser-'+data.today+'.xlsx');
    }
  }
  root.addEventListener('click',async event=>{
    const node=event.target.closest('button');
    if(!node||busy)return;
    // Keep filters responsive during a background read. Never start an
    // invoice operation, a selection or an export from a changing snapshot.
    if(loading && !(ready && (node.dataset.show || ['ia-more','ia-clear','ia-prev','ia-next'].includes(node.id))))return;
    if(node.dataset.show){group=node.dataset.show;change();return;}
    if(node.dataset.detailId)return expand(node);
    if(node.hasAttribute('data-reset-all'))return resetView(true);
    switch(node.id){
      case 'ia-more':advanced(el('filters').hidden);remember();return;
      case 'ia-clear':resetView(false);return;
      case 'ia-batch':case 'ia-cancel':batch=!batch;change({keepPage:true,keepBatch:true});return;
      case 'ia-select':
        if(current.filter(eligible).every(r=>chosen.has(r.id)))chosen.clear();
        else current.filter(eligible).forEach(r=>chosen.add(r.id));
        root.querySelectorAll('[data-select]').forEach(n=>{n.checked=chosen.has(n.dataset.select);});
        syncSelection();return;
      case 'ia-next':case 'ia-prev':
        page+=node.id==='ia-prev'?-1:1;
        change({keepPage:true});el('scope').scrollIntoView({block:'start'});return;
    }
    busy=true;node.disabled=true;
    try{await handle(node);}
    catch(err){toast(err.message||'Opération impossible.','error');}
    finally{
      busy=false;node.disabled=false;
      el('export').disabled=!list.some(groups.open)||failed;
      el('batch').disabled=!list.some(eligible)||failed;
      syncSelection();
    }
  });
  root.addEventListener('change',event=>{
    const node=event.target;
    if(node.hasAttribute('data-select')){
      if(node.checked)chosen.add(node.dataset.select);else chosen.delete(node.dataset.select);
      syncSelection();
    }
  });
  for(const k of names)el(k).addEventListener(el(k).options?'change':'input',()=>{
    if(['payment','status','chorus'].includes(k) && el(k).value)group='all';
    if(k==='search'&&el(k).value.trim())group='all';
    if(k==='funding'&&el(k).value==='CPF')group='all';
    change();
  });
  document.addEventListener('click',evt=>{if(!el('menu').contains(evt.target))el('menu').open=false;});
  document.addEventListener('keydown',evt=>{if(evt.key==='Escape')el('menu').open=false;});
  window.addEventListener('beforeprint',()=>draw(true));
  window.addEventListener('afterprint',()=>change({keepPage:true}));
  // No polling in background tabs. Never replace an open form or a selection.
  function maybeRefresh(){
    if(!document.hidden&&!busy&&!loading&&!batch&&!detailId&&!currentLine&&Date.now()-lastRead>120000)refresh();
  }
  document.addEventListener('visibilitychange',maybeRefresh);
  setInterval(maybeRefresh,120000);
  refresh();
})();
