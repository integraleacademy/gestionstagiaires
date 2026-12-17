'use strict';
function clean(text) {
  return String(text ?? '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').trim();
}

function parseCSV(input) {
  const text = input.replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n');
  const sep = text.split('\n', 1)[0].includes(';') ? ';' : ',';
  const lines = [];
  let row = [], acc = '', quoted = false;
  for (let i=0; i<=text.length; i++) {
    const c = text[i] ?? '\n';
    if (c === '"') {
      if (quoted && text[i+1] === '"') { acc += '"'; i++; }
      else quoted = !quoted;
    } else if (!quoted && (c === sep || c === '\n')) {
      row.push(acc.trim()); acc = '';
      if (c === '\n') { if (row.some(Boolean)) lines.push(row); row = []; }
    } else acc += c;
  }
  if (quoted || !lines.length) throw Error('Vérifier le format CSV.');
  return lines;
}

function compareCRM(text, registered) {
  const [header, ...data] = parseCSV(text);
  const names = header.map(x=>clean(x).replaceAll(' ', '_'));
  const column = (...options)=>names.findIndex(h=>options.includes(h));
  const id = column('id', 'contact_id', 'crm_contact_id'), status = column('statut','status');
  const price = column('prix_vente','prix_de_vente'), converted = column('converted_at','date_conversion');
  if (Math.min(id,status,price)<0) throw Error('Colonnes attendues : id, statut, prix_vente.');
  if ([id,status,price].some(k=>names.indexOf(names[k])!==names.lastIndexOf(names[k])))
    throw Error('Une colonne obligatoire est présente plusieurs fois.');
  const grouped = new Map(), contacts = new Map(), result = [];
  let skipped = 0, matched = 0, convertedCount = 0;
  for (const entry of registered) {
    if (!contacts.has(entry.ref)) contacts.set(entry.ref, []);
    contacts.get(entry.ref).push(entry);
  }
  for (const line of data) {
    if (line.length !== names.length) { skipped++; continue; }
    if (clean(line[status])!=='converti') continue;
    const ref = line[id], digits = line[price].replace(/[\s€]/g,'').replace(',','.');
    if (!ref || ref.length>140 || !/^\d{1,10}(\.\d{1,2})?$/.test(digits)) { skipped++; continue; }
    convertedCount++;
    if (grouped.has(ref)) grouped.get(ref).multiple = true;
    else grouped.set(ref, {value:Math.round(Number(digits)*100), date:(line[converted] || '').slice(0,10)});
  }
  for (const [ref, sale] of grouped) {
    const matches = contacts.get(ref) || [];
    const alert = {domain:'CRM', name:'Piste ' + ref, priority:2, kind:'crm', course:sale.date ? 'Conversion du ' + sale.date : '',
      action:'Vérifier les références et les dates dans le CRM et les inscriptions. Hors cumul.'};
    if (sale.multiple || matches.length>1) alert.title = 'Référence multiple à contrôler';
    else if (!matches.length) { alert.title = 'Vente sans inscription liée'; alert.amount = sale.value; }
    else {
      const row = matches[0];
      alert.sid = row.sid; alert.tid = row.tid;
      if (row.sale == null) alert.title = 'Montant local absent';
      else if (row.sale !== sale.value) { alert.title = 'Prix CRM et inscription différents'; alert.amount = Math.abs(row.sale-sale.value); }
      else { matched++; continue; }
    }
    result.push(alert);
  }
  return {result,matched,skipped,convertedCount};
}

function csvCell(value) {
  let s = String(value ?? '').replace(/[\r\n]/g, ' ');
  if (/^[\s\u0000-\u001f]*[=+\-@＝＋－＠]/.test(s)) s = "'" + s;
  return '"' + s.replaceAll('"','""') + '"';
}

if (typeof module !== 'undefined') module.exports = {compareCRM, csvCell, parseCSV};
if (typeof document !== 'undefined') {
  const $ = id=>document.getElementById(id);
  const cash = n=>new Intl.NumberFormat('fr-FR',{style:'currency',currency:'EUR'}).format(n/100);
  const date = x=>x ? x.slice(0,10).split('-').reverse().join('/') : '';
  const time = x=>date(x) + ' à ' + x.slice(11,16).replace(':',' h ');
  const pill = ['','Haute','À vérifier','Suivi','Expliqué'];
  let report, rows=[], extras=[], selection=[], page=0, tab='all';
  const size=30;
  const count = (n,word)=>n+' '+word+(n>1?'s':'');
  const sum = arr=>arr.reduce((v,r)=>v+(r.amount || 0),0);
  function node(tag, value, cls) {
    const el = document.createElement(tag);
    if (value) el.textContent = value;
    if (cls) el.className = cls;
    return el;
  }
  function showMessage(msg) {
    $('notice').textContent=msg;
    $('notice').hidden=!msg;
  }
  function card(row) {
    const el=node('article'), area=node('div'), target=node('div'), reason=node('div');
    area.append(node('span',pill[row.priority],'pill p'+row.priority),node('small',row.domain));
    const who = row.name || row.course || 'Contrôle général';
    const link = node(row.sid ? 'a' : 'strong',who);
    if (row.sid && ![row.sid,row.tid].some(i=>i==='.'||i==='..')) {
      link.href='/admin/sessions/'+encodeURIComponent(row.sid)+(row.tid?'/stagiaires/'+encodeURIComponent(row.tid):'/trainees');
    }
    target.append(link);
    const sub = [row.name && row.course, row.center, row.end && 'Fin le '+date(row.end), row.archived && 'Archivée'].filter(Boolean);
    if (sub.length) target.append(node('small',sub.join(' · ')));
    reason.append(node('strong',row.title),node('small',row.action));
    if (row.kind && row.trace) reason.append(node('small',row.trace));
    el.append(area,target,reason,node('div',row.amount!=null ? cash(row.amount) : '', 'sum'));
    return el;
  }
  let sourceSize=0;
  function draw() {
    const pages = Math.max(1,Math.ceil(selection.length/size));
    page=Math.min(page,pages-1);
    $('list').replaceChildren(...selection.slice(page*size,(page+1)*size).map(card));
    if (!selection.length) $('list').append(node('p','Aucun signalement dans cette sélection.','empty'));
    $('prev').disabled=!page; $('next').disabled=page===pages-1;
    $('page').textContent=(page+1)+' / '+pages;
    const explainedCount=selection.filter(r=>r.priority===4).length;
    $('count').textContent=count(selection.length,'résultat')+' sur '+sourceSize+(explainedCount?' · '+explainedCount+' hors alertes':'');
    $('subtotal').textContent=['activity','calendar'].includes(tab)?'Sélection · '+cash(sum(selection)):'';
    $('export').disabled=!selection.length;
  }
  function filter() {
    const q=clean($('query').value), domain=$('domain').value, priority=$('priority').value, yr=$('year').value;
    let source=rows;
    if (tab==='explained'||(tab==='all' && priority==='4')) source=report.explained||[];
    else if (tab==='all' && q && !priority) source=[...rows,...(report.explained||[])];
    selection=source.filter(r=>(tab==='explained'||tab==='all'||(tab==='priority'?r.priority===1:tab===r.kind)) &&
      (!domain||r.domain===domain) && (!priority || +priority===r.priority) && (!yr || r.end?.startsWith(yr)) &&
      (!q || clean([r.name,r.course,r.center,r.tid,r.sid,r.title,r.action,r.trace].join(' ')).includes(q)));
    page=0;
    sourceSize=source.length;
    draw();
  }
  function activate(key) {
    tab=key;
    for(const id of ['query','domain','priority','year']) $(id).value='';
    for(const b of document.querySelectorAll('[data-tab]')) b.setAttribute('aria-pressed',String(b.dataset.tab===tab));
    $('priority').disabled=tab==='priority'||tab==='explained';
    $('priority').value=tab==='priority'?'1':tab==='explained'?'4':'';
    $('heading').textContent=({attachment:'Portraits et documents à vérifier',activity:'Écarts avec activité',calendar:'Présence à confirmer',priority:'Priorité haute',all:'Dossiers à vérifier',crm:'Comparaison CRM',explained:'Écarts expliqués · hors alertes'})[tab];
    filter();
  }
  function update() {
    rows=[...extras,...report.rows];
    $('qAll').textContent=rows.length;
    $('nAll').textContent='10 domaines' + (extras.length?' · comparaison CRM incluse':'');
    $('qPriority').textContent=report.priority;
    $('levels').textContent=report.priority+' en priorité · '+rows.filter(r=>r.priority===2).length+' à vérifier · '+rows.filter(r=>r.priority===3).length+' en suivi';
    const resolved=(report.explained || []).length;
    $('attachments').textContent='Fichiers à vérifier ('+rows.filter(r=>r.kind==='attachment').length+' signalements)';
    $('explained').hidden=!resolved;
    $('explained').textContent='Écarts expliqués ('+resolved+')';
    $('orders').textContent=report.sepa==='lu' ?
      'Contrôle SEPA · '+(report.stats.sepa_checked||0)+' échéanciers rapprochés · '+(report.stats.sepa_incomplete||0)+' à confirmer' :
      'Ordres Qonto non vérifiés · '+(report.sepa||'lecture en attente')+'. Les échéances locales restent à confirmer.';
    for(const name of ['Activity','Calendar']) {
      const set = rows.filter(r=>r.kind===name.toLowerCase());
      $('q'+name).textContent=cash(sum(set));
      $('n'+name).textContent=count(set.length,'inscription')+' à vérifier';
    }
  }
  function populate() {
    const s=report.stats;
    $('main').hidden=false;
    $('subtitle').textContent=count(s.sessions,'session')+' · '+count(s.enrolled,'inscription')+' · '+s.ended+' période'+(s.ended>1?'s terminées':' terminée');
    $('asof').textContent='Dernier contrôle le '+time(report.generated);
    const bullets=[
      'Portraits et documents · '+(s.attachment_checked||0)+' fichiers liés contrôlés, '+(s.attachment_broken||0)+' vides ou indisponibles. '+(s.attachment_candidates||0)+' fichiers à rapprocher sur '+(s.attachment_cases||0)+' dossiers actifs. Les anciennes versions sont possibles. Aucun rattachement automatique.',
      s.archived+' inscriptions en archives incluses. '+s.cancelled+' annulations et '+s.withdrawn+' interruptions hors cumul. '+s.unreadable+' contrôle(s) incomplet(s).',
      'Facturation suivie à partir du '+date(report.start)+'. '+s.legacy+' inscriptions terminées antérieures à cette date. Hors VAE, ces dossiers sont à reconstituer séparément.',
      'Qonto · '+report.bank+' le '+time(report.bank_at)+' · '+report.bank_size+' pièces lues, '+s.matched+' références rapprochées, '+s.unmatched+' non retrouvées. Comparaison des statuts et paiements de factures, hors rapprochement du relevé bancaire.',
      'Prélèvements Qonto · '+(report.sepa||'non lus')+'. Les ordres et les encaissements sont distingués des totaux de facture. Contrôler les règlements hors plateforme.',
      'Chorus Pro · registre local '+report.chorus+' · '+report.chorus_size+' suivis actifs. Les réceptions et rejets doivent être confirmés sur le portail.',
      'CPF · pièces WEDOF enregistrées localement. Un accord de financement ne prouve ni l’émission ni le paiement.',
      'CNAPS et documents · pièces et dates disponibles sur la fiche et dans le dernier suivi local pour les entrées passées ou dans les 30 jours. Vérifier les dispenses et l’activité couverte.',
      'CRM · '+s.linked+' inscriptions liées. Pour détecter les ventes sans inscription, comparer un fichier des conversions de la période.',
      'Automatisations · erreurs enregistrées, convocations en retard et dernière exécution WEDOF connue. La réception des messages reste à vérifier.',
      'Sécurité · '+(report.backup==null?'copie locale non retrouvée':'dernière copie locale du registre il y a '+report.backup+' h')+'. La restauration et la confidentialité des modèles restent à contrôler séparément.'
    ];
    $('coverage').replaceChildren(...bullets.map(t=>node('p',t)));
    const build=(id,items)=>{const prev=$(id).value;$(id).options.length=1;
      for(const value of items) $(id).add(new Option(value,value));
      if(items.includes(prev)) $(id).value=prev;
    };
    build('year',[...new Set([...report.rows,...(report.explained||[])].map(r=>r.end?.slice(0,4)).filter(Boolean))].sort().reverse());
    build('domain',report.domains);
    update();filter();
  }
  async function load(tries=0) {
    try {
      const res=await fetch('/api/admin/controle-qualite',{cache:'no-store',credentials:'same-origin'});
      if(res.status===401 || res.status===403 || res.redirected) throw Error('Accès restreint. Reconnectez-vous à l’administration.');
      if(res.status===202 && tries<60) {
        showMessage('Premier contrôle en cours. Les résultats apparaîtront automatiquement.');
        return setTimeout(()=>load(tries+1),4000);
      }
      if(!res.ok || res.status===202) throw Error('Contrôle indisponible. Vérifier le traitement avant de conclure.');
      const result=await res.json();
      report=result.report;
      const issues=[];
      if (result.stale) issues.push('Dernier contrôle incomplet ou ancien. Vérifier les sources avant toute action.');
      if(report.bank!=='lu'||report.chorus!=='lu'||report.stats.unreadable) issues.push('Certaines données manquent. Consulter le périmètre des sources.');
      if (result.busy && tries<60) {issues.push('Actualisation locale en cours…');setTimeout(()=>load(tries+1),3000);}
      showMessage(issues.join(' '));
      populate();
    } catch(e) {showMessage(e.message || 'Impossible de charger le bilan.');}
  }
  for(const id of ['domain','priority','year','query']) $(id).addEventListener('input',filter);
  for(const b of document.querySelectorAll('[data-tab]')) b.onclick=()=>activate(b.dataset.tab);
  $('reset').onclick=()=>activate('all');
  $('prev').onclick=()=>{page--;draw();$('heading').scrollIntoView();};
  $('next').onclick=()=>{page++;draw();$('heading').scrollIntoView();};
  $('clearcrm').onclick=()=>{
    extras=[];$('crmfile').value='';$('crmstatus').textContent='';$('clearcrm').hidden=true;update();activate('all');
  };
  $('crmfile').onchange=async e=>{
    const f=e.target.files[0]; if(!f)return;
    $('clearcrm').click();
    try {
      if (f.size>8*1024*1024) throw Error('Fichier trop volumineux. Limiter la période à 8 Mo par fichier.');
      const cmp=compareCRM(await f.text(),report.crm);
      extras=cmp.result;
      $('crmstatus').textContent=cmp.convertedCount+' conversion(s) comparée(s) · '+cmp.matched+' correspondance(s) · '+extras.length+' à vérifier · '+cmp.skipped+' ligne(s) illisible(s).';
      $('clearcrm').hidden=false;update();activate('crm');
    }catch(error){$('crmstatus').textContent=error.message;}
  };
  $('export').onclick=()=>{
    const lines=[['Priorité','Domaine','Session','Référence stagiaire','Formation','Fin','Constat','À vérifier','Indice','Écart TTC en euros','Périmètre'],
      ...selection.map(r=>[pill[r.priority],r.domain,r.sid,r.tid||(!r.sid?r.name:''),r.course,r.end,r.title,r.action,r.trace,
        r.amount==null?'':(r.amount/100).toFixed(2).replace('.',','),({activity:'Activité',calendar:'Présence à confirmer'})[r.kind]||'Hors cumul'])];
    const csv=lines.map(r=>r.map(csvCell).join(';')).join('\r\n');
    const a=node('a');
    a.href=URL.createObjectURL(new Blob(['\uFEFF',csv],{type:'text/csv;charset=utf-8'}));
    a.download='controle-'+report.generated.slice(0,10)+'.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  };
  load();
}
