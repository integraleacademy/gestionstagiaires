(() => {
  'use strict';
  const $ = id => document.getElementById('ch-' + id);
  const readonly = document.getElementById('chorus').dataset.readonly === '1';
  const api = '/api/admin/chorus';
  const dialog = $('dialog'), form = $('form');
  const esc = value => String(value ?? '').replace(/[&<>'"]/g, c =>
    ({'&':'&amp;', '<':'&lt;', '>':'&gt;', "'":'&#39;', '"':'&quot;'}[c]));
  const price = new Intl.NumberFormat('fr-FR', {style:'currency', currency:'EUR'});
  const money = n => n == null ? 'À vérifier' : price.format(n / 100);
  const amount = n => n == null ? '' : (n / 100).toFixed(2);
  const date = value => value ? String(value).slice(0, 10).split('-').reverse().join('/') : '';
  const norm = s => s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const sub = (s, cls='') => s ? `<span class="ch-sub ${cls}">${esc(s)}</span>` : '';
  const tag = (s, cls='') => `<span class="ch-tag ${cls}">${esc(s)}</span>`;
  const icons = {
    history:'M3 5v5h5M3.3 10a9 9 0 1 1 1.2 7M12 7v5l3 2',
    sync:'M20 6v5h-5M4 18v-5h5M19 11a7.5 7.5 0 0 0-13-4M5 13a7.5 7.5 0 0 0 13 4',
    pdf:'M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4',
    person:'M15 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0M3 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 3 .8M20 14v7M16.5 17.5h7',
    recipient:'M4 21h16M6 21V8h12v13M3 8l9-5 9 5H3M10 12v5m4-5v5'
  };
  const icon = name => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${icons[name]}"/></svg>`;
  let rows = [], recipients = [], today, due, stat = '', saveAction, busy = false, sequence = 0;
  let focus = new URL(location.href).searchParams.get('invoice');
  const cancelled = r => ['cancelled','canceled','void','voided'].includes(r.state);
  const ready = r => !!(r.document || r.qontoId || r.wedof) && !['pending','draft'].includes(r.state) && !cancelled(r);
  const outstanding = r => Math.max(0, r.total - (r.paid || 0));
  const settled = r => ready(r) && r.payment === 'paid';
  const groups = {
    all: () => true,
    deposit: r => ready(r) && stageFor(r) === 'to_deposit',
    sent: r => ready(r) && stageFor(r) === 'deposited',
    rejected: r => ready(r) && stageFor(r) === 'rejected',
    redeposited: r => ready(r) && stageFor(r) === 'redeposited',
    awaiting: r => ready(r) && ['unpaid','partially_paid'].includes(r.payment)
  };
  const labels = {
    unpaid:['Non payée','amber'], paid:['Payée','green'], partially_paid:['Partielle','blue'],
    control:['À vérifier','red'], cancelled:['Annulée','red']
  };
  const stages = {
    to_deposit:['À déposer','amber',''],
    deposited:['Déposée','blue','Date du dépôt'],
    rejected:['Rejetée','red','Date du rejet'],
    redeposited:['Redéposée','violet','Date du nouveau dépôt']
  };
  const stageTag = status => tag(stages[status][0], stages[status][1]);
  const recordedAt = new Intl.DateTimeFormat('fr-FR', {
    timeZone:'Europe/Paris', dateStyle:'short', timeStyle:'short'
  });

  function notice(message='', type='') {
    $('status').className = type;
    $('status').textContent = message;
    $('status').hidden = !message;
  }

  async function request(path='', body, pdf=false) {
    const headers = {Accept:pdf ? 'application/pdf' : 'application/json'};
    const options = {headers, cache:'no-store'};
    if (path.startsWith('/portal/')) options.redirect = 'error';
    if (body !== undefined) {
      options.method = 'POST';
      headers['X-Chorus'] = '1';
      if (body instanceof FormData) options.body = body;
      else {
        headers['Content-Type'] = 'application/json';
        options.body = JSON.stringify(body);
      }
    }
    const response = await fetch(api + path, options);
    if (response.status === 401 || response.redirected) throw Error('Reconnectez-vous à l’administration.');
    if (response.status === 403) throw Error('Vous ne pouvez pas effectuer cette action.');
    if (pdf && response.ok && response.headers.get('content-type')?.startsWith('application/pdf')) return response;
    const result = await response.json().catch(() => ({}));
    if (!response.ok || !result.ok) {
      const error = Error(result.error || (response.status === 413 ? 'PDF trop volumineux.' : 'Opération impossible. Actualisez le suivi.'));
      error.status = response.status;
      throw error;
    }
    return result;
  }

  let portal = {}, portalTimer;
  const portalBadge = item => tag(item.status, 'ch-portal-badge ' +
    ({rejected:'red', action:'amber', payment:'green'}[item.category] || 'blue'));
  const portalDate = (item, again=false) => (again ? 'Redépôt le ' : 'Dépôt le ') + date(item.deposited) +
    (item.statusDate !== item.deposited ? ' · État du ' + date(item.statusDate) : '');
  const laterDeposit = r => r.portal && r.chorusStatus === 'redeposited' && r.statusDate > r.portal.statusDate;
  const redeposited = r => r.chorusStatus === 'redeposited' ||
    r.portalPrevious?.some(p => p.category === 'rejected' && p.statusDate <= r.portal?.deposited);

  function stageFor(r) {
    if (!r.portal || laterDeposit(r)) return r.chorusStatus;
    if (r.portal.category === 'rejected') return 'rejected';
    return redeposited(r) ? 'redeposited' : 'deposited';
  }

  function portalNotice(r) {
    if (r.portalConflict) return sub('Rapprochement à vérifier · ' + r.portalConflict, 'ch-warning');
    if (r.portalPending) return sub('Référence absente du dernier relevé. Vérifiez le numéro ou synchronisez Chorus Pro.', 'ch-warning');
    return '';
  }

  function portalSummary(r) {
    const previous = [...(r.portalPrevious || [])];
    if (laterDeposit(r)) previous.unshift(r.portal);
    const current = !laterDeposit(r) && r.portal;
    if (!current && !previous.length && !portalNotice(r)) return '';
    const deposit = item => `<div><strong>${esc(item.number)}</strong> ${portalBadge(item)}
      ${sub('Chorus Pro n° ' + item.id + ' · ' + portalDate(item, item === current && redeposited(r)))}
      ${item.message ? `<p>${esc(item.message)}</p>` : ''}
      ${portal.manage ? `<details data-portal-history="${esc(item.id)}"><summary>États relevés sur Chorus Pro</summary><div></div></details>` : ''}</div>`;
    return `<div class="wide ch-portal-info">
      ${current ? deposit(current) : sub(r.reference)}
      ${portalNotice(r)}
      ${sub('Suivi interne · ' + stages[r.chorusStatus][0] + ' ' + date(r.statusDate))}
      ${previous.length ? `<details><summary>Dépôts précédents (${previous.length})</summary>${previous.map(deposit).join('')}</details>` : ''}</div>`;
  }

  function bindPortalHistory() {
    for (const box of form.querySelectorAll('[data-portal-history]')) box.ontoggle = async () => {
      if (!box.open) return;
      const panel = box.querySelector('div');
      panel.textContent = 'Chargement…';
      try {
        const {items} = await request('/portal/history/'+encodeURIComponent(box.dataset.portalHistory));
        panel.innerHTML = items.map(i => `<p><b>${esc(i.status)} · ${esc(date(i.date))}</b>${sub(i.message)}
          ${sub('Relevé le ' + recordedAt.format(new Date(i.at)))}</p>`).join('');
      } catch (error) { panel.textContent = error.message; }
    };
  }

  function browsePortal() {
    modal('Factures émises sur Chorus Pro', `<label>Rechercher
      <input id="ch-portal-q" type="search" placeholder="N°, SIRET, destinataire, état…"></label>
      <label>Afficher<select id="ch-portal-filter">
        <option value="">Toutes les factures émises</option><option value="tracked">Dans mon suivi</option>
        <option value="previous">Dépôts précédents</option>
        <option value="other">Hors suivi</option><option value="conflict">Écarts à vérifier</option>
        <option value="rejected">Rejetées ou refusées</option><option value="action">Suspendues ou à corriger</option>
        <option value="processing">En traitement</option><option value="payment">Mises en paiement</option>
      </select></label>
      <p class="wide" role="status" id="ch-portal-count"></p>
      <div class="wide" id="ch-portal-results"></div>
      <p class="wide">Les montants du tableau principal concernent uniquement les factures suivies. La mise en paiement ne confirme pas l’encaissement.</p>`, null);
    const list = $('portal-results'), query = $('portal-q'), filter = $('portal-filter');
    const draw = () => {
      const q = norm(query.value.trim()), mode = filter.value;
      const items = portal.items.filter(i =>
        (!mode || (mode === 'tracked' && i.trackingId) || (mode === 'other' && !i.trackingId && !i.previousTrackingId) ||
        (mode === 'previous' && i.previousTrackingId) ||
        (mode === 'conflict' && i.portalConflict) || mode === i.category) &&
        norm([i.number,i.id,i.recipient,i.siret,i.service,i.commitment,i.status,i.message].join(' ')).includes(q));
      $('portal-count').textContent = items.length + ' sur ' + portal.items.length + ' factures · hors brouillons et suppressions';
      list.innerHTML = items.map(i => `<div class="ch-portal-line">
        <div><strong>${esc(i.number)} · ${esc(money(i.total))}</strong>${sub(i.recipient)}
        ${sub(portalDate(i))}${sub(i.portalConflict,'ch-warning')}
        <details><summary>Détails</summary>${sub('N° Chorus Pro ' + i.id + ' · Facture du ' + date(i.issued))}
        ${sub([i.siret,i.service,i.commitment].filter(Boolean).join(' · '))}${sub(i.message)}</details></div>
        <div>${portalBadge(i)}${i.previousTrackingId ? sub('Dépôt précédent') : ''}
        ${i.trackingId || i.previousTrackingId ? `<br><button type="button" class="ch-link" data-tracking="${esc(i.trackingId || i.previousTrackingId)}">Voir dans le suivi</button>` : sub('Hors suivi')}</div>
        </div>`).join('');
      list.scrollTop = 0;
    };
    query.oninput = filter.onchange = draw;
    list.onclick = e => {
      const id = e.target.closest('[data-tracking]')?.dataset.tracking;
      if (!id) return;
      dialog.close(); reset(); focus = id; render();
      $('rows').scrollIntoView({block:'nearest'});
    };
    draw();
  }

  function portalSettings() {
    const intro = `<div class="wide ch-portal-info"><strong>Intégrale Sécurité Formations</strong>
      ${sub('SIRET 84089988400026 · ' + (portal.account || 'Boîte Gmail non configurée'))}
      <p>Lecture des factures émises chaque jour à ${portal.hour} h, heure de Paris. Aucun dépôt, envoi ni changement de paiement.</p>
      ${portal.enabled ? '<button type="button" class="ch-link danger" id="ch-disable">Désactiver la connexion</button>' : ''}</div>`;
    const available = portal.mailReady && portal.worker;
    const fields = available ? `<label class="wide">Mot de passe Chorus Pro
      <input name="portalPassword" type="password" maxlength="512" required autocomplete="off"></label>
      <label class="wide ch-consent"><input type="checkbox" required name="consent">
      J’autorise Gestion Stagiaires à conserver ce mot de passe chiffré et à lire automatiquement le nouveau code Chorus Pro dans la boîte Gmail associée à Intégrale EDOF à chaque connexion.</label>
      <p class="wide">Une première vérification démarre dès l’activation. Les codes à usage unique ne sont pas conservés.</p>` :
      `<p class="wide ch-warning">${portal.worker ? 'Reconnectez la boîte Gmail dans Intégrale EDOF pour activer le suivi.' : 'Le service de synchronisation est indisponible.'}</p>`;
    modal('Connexion à Chorus Pro', intro + fields, available ? data =>
      request('/portal/command', {action:'connect', account:portal.account,
        password:data.portalPassword, consent:data.consent === 'on'}) : null,
      portal.enabled ? 'Mettre à jour et vérifier' : 'Activer et synchroniser');
    if ($('disable')) $('disable').onclick = () => modal('Désactiver la connexion',
      '<p class="wide">Le mot de passe sera supprimé et les connexions quotidiennes s’arrêteront. Les factures et leur historique resteront disponibles.</p>',
      () => request('/portal/command', {action:'disconnect'}), 'Désactiver');
  }

  function displayPortal(value) {
    portal = value;
    clearTimeout(portalTimer);
    $('portal').hidden = !portal.manage && !portal.success;
    if ($('portal').hidden) return;
    const matched = rows.filter(r => r.portal).length;
    const label = portal.busy ? 'Consultation en cours…' : portal.paused ? 'Connexion à vérifier' :
      portal.enabled ? 'Chaque jour à ' + portal.hour + ' h · Paris' : 'Synchronisation à activer';
    $('portal-title').textContent = 'Chorus Pro · ' + label;
    const last = portal.success && ((portal.source === 'initial' ? 'Import initial du ' : 'Dernière consultation le ') +
      recordedAt.format(new Date(portal.success)));
    $('portal-info').textContent = [portal.error, last, portal.manage && portal.success &&
      matched + ' facture' + (matched === 1 ? ' rapprochée' : 's rapprochées') + ' sur ' + rows.length + (rows.length === 1 ? ' suivie' : ' suivies'),
      !portal.success && !portal.busy && !portal.error && 'Retrouvez ici les statuts et motifs de rejet du portail.'].filter(Boolean).join(' · ');
    $('portal').dataset.state = portal.error ? 'error' : portal.enabled && portal.success && portal.source === 'portal' ? 'active' : '';
    const actions = $('portal-actions');
    actions.replaceChildren();
    function add(label, callback, primary=false) {
      const button = document.createElement('button');
      button.type = 'button'; button.className = 'ch-btn' + (primary ? ' primary' : '');
      button.textContent = label;
      button.onclick = callback;
      actions.append(button);
    }
    if (portal.manage) {
      if (portal.items.length) add('Factures du portail (' + portal.items.length + ')', browsePortal);
      if (!readonly && !portal.busy) {
        if (!portal.success && !portal.enabled) add('Importer le relevé', () =>
          modal('Premier relevé Chorus Pro', `<p class="wide">Utilisez l’export CSV complet de l’onglet Rechercher des factures émises par Intégrale Sécurité Formations, toutes structures destinataires.</p>
            <label class="wide">Export Chorus Pro (.csv)<input name="export" required type="file" accept=".csv,text/csv"></label>`,
            (_,data) => request('/portal/initial',data), 'Importer le relevé'));
        add(portal.enabled ? 'Connexion' : 'Activer la synchronisation', portalSettings, !portal.enabled);
        if (portal.retry) add('Synchroniser maintenant',async e => {
          e.currentTarget.disabled = true;
          try { await request('/portal/command',{action:'sync'}); await load(); }
          catch (error) { notice(error.message,'error'); displayPortal(portal); }
        },true);
      }
    }
    if (portal.busy) {
      const poll = async () => {
        if (document.hidden) return;
        try {
          if (!(await request('/portal/status')).busy) { await load(); return; }
          portalTimer = setTimeout(poll,5000);
        } catch (error) { notice(error.message,'error'); }
      };
      portalTimer = setTimeout(poll,5000);
    }
  }

  dialog.addEventListener('close', () => {
    const input = form.elements.portalPassword;
    if (input) input.value = '';
  });

  function metrics() {
    const cards = [
      ['all','Toutes les factures','#53709d'], ['deposit','À déposer','#dc831a'],
      ['sent','Déposées','#3269ce'], ['rejected','Rejetées','#c22c40'],
      ['redeposited','Redéposées','#7946c3'], ['awaiting','Reste à encaisser','#148270']
    ];
    $('count').textContent = rows.length;
    $('stats').innerHTML = cards.map(([key,label,color]) => {
      const items = rows.filter(groups[key]);
      const sum = items.reduce((total,r) => total + (key === 'awaiting' ? outstanding(r) : (ready(r) ? r.total : 0)), 0);
      const count = key === 'all' ? items.filter(ready).length : items.length;
      const pending = key === 'all' && items.length > count ? ' · ' + (items.length-count) + ' hors total' : '';
      return `<button class="ch-metric" style="--tone:${color}" data-stat="${key}" aria-pressed="${(stat || 'all') === key}">
        <span>${label}</span><b>${money(sum)}</b><small>${count} ${count > 1 ? 'factures' : 'facture'}${pending}</small>
      </button>`;
    }).join('');
  }

  function payment(r) {
    if (cancelled(r)) return tag(...labels.cancelled);
    if (!ready(r)) return '—';
    const balance = r.payment === 'partially_paid' ? sub('Solde ' + money(outstanding(r))) : '';
    return tag(...(labels[r.payment] || labels.control)) + balance +
      sub(settled(r) && r.paidOn ? 'Le ' + date(r.paidOn) : '') +
      sub(r.wedof && !r.synced ? 'Statut WEDOF' : r.qontoId ? (r.synced ? 'Vérifié le ' + date(r.synced) : 'Statut Qonto') : 'Saisie manuelle');
  }

  function entry(r) {
    const act = (action, text, css='', title='') =>
      `<button class="ch-btn ${css}" type="button" data-action="${action}" ${title ? `title="${esc(title)}" aria-label="${esc(title)}"` : ''}>${text}</button>`;
    const student = r.assignment || r;
    const dossier = student.sessionId && student.traineeId
      ? `/admin/sessions/${encodeURIComponent(student.sessionId)}/stagiaires/${encodeURIComponent(student.traineeId)}#conventionFinancementSection` : '';
    const label = dossier ? `<a href="${dossier}" title="Ouvrir la fiche stagiaire">${esc(student.trainee)}</a>`
      : `<strong>${esc(student.trainee)}</strong>`;
    const studentAction = readonly || r.state === 'pending' ? '' :
      `<button class="ch-link" type="button" data-action="trainee">${student.trainee ? 'Modifier le stagiaire' : icon('person') + 'Associer un stagiaire'}</button>`;
    const trainee = student.trainee || studentAction ? `<div class="ch-student">
      ${student.trainee ? label : ''}${studentAction}</div>` : '';

    const description = r.wedof ? 'CPF · WEDOF' : r.document ? 'PDF importé' : r.qontoId || r.state === 'pending' ? 'Qonto' : 'Fiche stagiaire';
    const name = r.number || r.sourceFile || (r.state === 'pending' ? 'Création à vérifier' : r.state === 'draft' ? 'Brouillon Qonto'
      : r.state === 'external_generated' ? 'PDF à importer' : r.qontoId ? 'Facture Qonto' : 'À créer');
    const status = r.portal && !laterDeposit(r)
      ? portalBadge(r.portal) + sub(portalDate(r.portal, redeposited(r))) + sub(r.portal.message,'ch-warning ch-note')
      : (ready(r) || r.statusDate ? stageTag(r.chorusStatus) + sub(date(r.statusDate)) : '—');
    const ref = r.reference || (r.portal && r.portal.number !== r.number ? r.portal.number : '');
    const historyLink = r.state === 'pending' ? '' :
      `<button type="button" class="ch-link ch-history-link" data-action="history">${icon('history')}Historique</button>`;
    const actions = [];
    if (!readonly && r.canIssue) actions.push(act('create','Créer dans Qonto','primary'));
    if (!readonly && !r.document && r.state === 'external_generated') actions.push(act('import','Importer le PDF','primary'));
    if (!readonly && r.state === 'pending') actions.push(act('recover','Vérifier le numéro','primary'));
    if (r.wedof && ready(r) && !r.qontoId && !r.pdfAttached && !readonly) actions.push(act('import','Joindre le PDF'));
    if (ready(r) && (r.document || r.qontoId || r.pdfAttached)) actions.push(act('pdf',icon('pdf') + 'PDF','','Télécharger le PDF classique'));
    if (r.state !== 'pending') actions.push(act('track',readonly ? 'Détails' : 'Suivi','primary'));
    if (r.qontoId && !readonly) actions.push(act('sync',icon('sync'),'','Actualiser le paiement Qonto'));
    const help = !ready(r) && !cancelled(r) && !r.canIssue && r.trainee && !['external_generated','pending'].includes(r.state)
      ? sub('À finaliser sur la fiche stagiaire') : '';
    return `<tr data-id="${esc(r.id)}">
      <td><strong>${esc(name)}</strong>${sub([description,date(r.issued)].filter(Boolean).join(' · '))}
        ${trainee}${sub(r.lineId && !r.document ? r.training || r.title : r.title,'ch-note')}${help}${sub(r.warning,'ch-warning')}</td>
      <td data-label="Destinataire"><button type="button" data-action="recipient" class="ch-link" title="À qui déposer sur Chorus Pro ?">
        ${icon('recipient')}${esc(r.recipient || 'Destinataire à préciser')}</button>
        ${sub(r.service ? 'Service ' + r.service : r.siret)}${sub(r.commitment ? 'Engagement ' + r.commitment : '')}</td>
      <td data-label="Montant TTC"><span class="ch-money">${money(r.total)}</span></td>
      <td data-label="Statut Chorus">${status}${ref ? sub('Réf. Chorus · ' + ref) : ''}${portalNotice(r)}${sub(r.notes,'ch-note')}${historyLink}</td>
      <td data-label="Paiement">${payment(r)}</td>
      <td><div class="ch-entry-actions">${actions.join('')}</div></td>
    </tr>`;
  }

  function matchesQuery(r, query) {
    const student = r.assignment || r;
    const name = norm(student.trainee || '');
    if (name && query.split(/\s+/).every(word => name.includes(word))) return true;
    return norm([r.number,r.sourceFile,name,student.traineeId,student.training,r.recipient,r.siret,
      r.training,r.title,r.service,r.commitment,r.reference,r.notes,r.portal?.number,r.portal?.id,r.portal?.status,
      r.portal?.message,...(r.portalPrevious || []).map(p => p.number)].join(' ')).includes(query);
  }

  function render() {
    metrics();
    const q = norm($('query').value.trim()), pay = $('payment').value, origin = $('origin').value;
    $('clear').hidden = !(focus || q || stat || pay || origin);
    const matches = rows.filter(r => (!focus || focus === r.id) && groups[stat || 'all'](r)
      && (!pay || (cancelled(r) ? pay === 'cancelled' : pay === r.payment))
      && (!origin || ({qonto:r.qontoId, trainee:r.lineId, pdf:r.document || r.pdfAttached})[origin])
      && (!q || matchesQuery(r,q)));
    if (!matches.length) {
      $('rows').innerHTML = rows.length || focus
        ? '<div class="ch-empty"><strong>Aucun résultat</strong>Modifiez les filtres ou cliquez sur « Tout afficher ».</div>'
        : '<div class="ch-empty"><strong>Aucune facture à suivre pour le moment</strong>Créez une facture Qonto, importez un PDF ou cochez CHORUS sur une fiche stagiaire.</div>';
      return;
    }
    $('rows').innerHTML = `<table aria-label="Factures CHORUS"><thead><tr>
      <th>Facture</th><th>Destinataire</th><th>Montant TTC</th><th>Statut Chorus</th><th>Paiement</th><th>Actions</th>
      </tr></thead><tbody>${matches.map(entry).join('')}</tbody></table>`;
  }

  function clearFocus() {
    if (!focus) return;
    focus = '';
    const url = new URL(location.href);
    url.searchParams.delete('invoice');
    history.replaceState({}, '', url);
  }

  function reset() {
    clearFocus();
    stat = '';
    for (const id of ['query','origin','payment']) $(id).value = '';
    render();
  }

  async function load() {
    const seq = ++sequence;
    const data = await request();
    if (seq !== sequence) return;
    rows = data.rows;
    displayPortal(data.portal);
    recipients = data.recipients || [];
    $('directory-count').textContent = recipients.length;
    $('directory').disabled = false;
    today = data.today;
    due = data.due;
    render();
  }

  const field = (name,label,value='',attrs='',wide=false) => `<label class="${wide?'wide':''}">${label}
    <input name="${name}" value="${esc(value)}" ${attrs}></label>`;
  const area = (name,label,value='',length=3000) =>
    `<label class="wide">${label}<textarea name="${name}" maxlength="${length}">${esc(value)}</textarea></label>`;
  const title = text => `<strong class="ch-section wide">${text}</strong>`;
  const copyField = (name,label,value) => `<label>${label}<span class="ch-inline">
    <input name="${name}" value="${esc(value)}" maxlength="${name === 'siret' ? 24 : 80}" ${readonly?'readonly':''}>
    <button class="ch-btn" type="button" data-copy="${name}" aria-label="Copier ${label}">Copier</button></span></label>`;
  const summary = r => `<div class="ch-callout wide"><strong>${esc(r.number || r.sourceFile || (r.assignment || r).trainee || r.title || 'Facture')} · ${money(r.total)} TTC</strong>
    ${esc(r.recipient || 'Destinataire à préciser')}${sub(r.number ? (r.assignment || r).trainee : '')}</div>`;
  function routing(r={}, create=false, profile=false) {
    const required = create ? 'required' : '';
    return (readonly || profile || !recipients.length || r.state === 'pending' ? '' : picker()) +
      field('recipient','Organisme destinataire',r.recipient,`${profile ? 'required' : required} maxlength="160"`,true) +
      (create ? field('siret','SIRET (14 chiffres)',r.siret,'required maxlength="24" inputmode="numeric"') :
        copyField('siret','SIRET',r.siret)) +
      (create ? field('service','Code service',r.service,'maxlength="80"') : copyField('service','Code service',r.service)) +
      (profile ? '' : create ? field('commitment','N° d’engagement juridique',r.commitment,'maxlength="80"') :
        copyField('commitment','N° d’engagement juridique',r.commitment)) +
      field('contact','Contact ou consigne de dépôt',r.contact,'maxlength="250"',profile);
  }

  function addressFields(r, required='') {
    return field('street','Adresse de facturation',r.street,required+' maxlength="160"',true) +
      field('postcode','Code postal',r.postcode,required+' maxlength="12"') +
      field('city','Ville',r.city,required+' maxlength="100"');
  }

  function directoryEntries(query='', choose=false) {
    const text = query.trim();
    const words = /^[\d.\s-]+$/.test(text) ? [text.replace(/[.\s-]/g,'')] : norm(text).split(/\s+/);
    const matches = recipients.filter(item => {
      const value = norm([item.recipient, item.siret, item.service, item.contact, item.city].join(' '));
      return words.every(w => value.includes(w));
    });
    const label = choose ? 'Utiliser' : readonly ? 'Voir' : 'Modifier';
    return matches.map(item => {
      const identity = item.siret ? 'SIRET ' + item.siret : 'SIRET à compléter';
      const service = item.service ? 'Service ' + item.service : '';
      return `<button type="button" class="ch-directory-row" data-profile="${esc(item.id)}">
        <span><strong>${esc(item.recipient)}</strong>
        ${sub([identity,service,item.city].filter(Boolean).join(' · '), item.siret ? '' : 'ch-warning')}
        ${sub(item.contact, 'ch-note')}</span><span class="ch-directory-use">${label}</span></button>`;
    }).join('') || `<p>${recipients.length ? 'Aucun destinataire trouvé.' : 'Aucun destinataire enregistré.'}</p>`;
  }

  function directoryList(choose=false) {
    return `<div class="wide ch-directory-list">
      <input id="ch-find" type="search" aria-label="Rechercher un destinataire" placeholder="Nom, SIRET, code service, ville…" autocomplete="off">
      <div id="ch-profiles" aria-live="polite">${directoryEntries('',choose)}</div></div>`;
  }

  function picker() {
    return `<div class="wide"><details class="ch-picker" id="ch-picker">
        <summary>Choisir un destinataire enregistré <span>${recipients.length}</span></summary>
        ${directoryList(true)}</details><p id="ch-applied" role="status" hidden></p></div>`;
  }

  function openDirectory() {
    const add = readonly ? '' : '<button type="button" id="ch-add-profile" class="ch-btn">+ Ajouter un destinataire</button>';
    modal('Destinataires enregistrés', directoryList() + add +
      '<p class="wide">Les nouveaux destinataires sont enregistrés automatiquement. Chaque numéro d’engagement reste sur sa facture.</p>',null);
    $('add-profile')?.addEventListener('click', () => editProfile());
    $('find').focus();
  }

  function editProfile(item={}) {
    const heading = !item.id ? 'Nouveau destinataire' : readonly ? 'Destinataire' : 'Modifier le destinataire';
    modal(heading,'<div class="wide"><button type="button" class="ch-link" id="ch-back">← Tous les destinataires</button></div>' +
      routing(item, false, true) + addressFields(item) +
      '<p class="wide">Les modifications s’appliquent aux prochaines utilisations. Les factures existantes et la fiche client Qonto restent inchangées.</p>',
      readonly ? null : data => request('/recipients', {...data, id:item.id || '', revision:item.revision}),
      'Enregistrer le destinataire');
    $('back').onclick = openDirectory;
  }

  dialog.addEventListener('input',e => {
    if (e.target.id === 'ch-find') $('profiles').innerHTML = directoryEntries(e.target.value, !!$('picker'));
  });
  dialog.addEventListener('keydown',e => {
    if (e.target.id === 'ch-find' && e.key === 'Enter') e.preventDefault();
  });
  dialog.addEventListener('click',e => {
    const button = e.target.closest('[data-profile]');
    if (!button || busy) return;
    const item = recipients.find(r => r.id === button.dataset.profile);
    if (!item) return;
    if (!$('picker')) return editProfile(item);
    if (readonly) return;
    // Only copy reusable details. The current invoice keeps its own purchase order.
    for (const key of ['recipient','siret','service','contact','street','postcode','city']) {
      const input = form.elements.namedItem(key);
      if (input) input.value = item[key] || '';
    }
    const confirmation = form.querySelector('input[type=checkbox][required]');
    if (confirmation) confirmation.checked = false;
    $('picker').open = false;
    $('applied').hidden = false;
    $('applied').textContent = 'Coordonnées reprises. Vérifiez le SIRET, le service et le n° d’engagement de cette facture.';
    $('picker').querySelector('summary').focus();
  });

  function modal(heading, html, action, submit='Enregistrer') {
    $('dialog-title').textContent = heading;
    $('fields').innerHTML = html;
    $('error').hidden = true;
    $('save').hidden = !action;
    $('save').disabled = false;
    $('save').textContent = submit;
    saveAction = action;
    if (readonly) form.querySelectorAll('input:not([type=search]),textarea,select').forEach(el => {
      if (el.type === 'checkbox' || el.tagName === 'SELECT') el.disabled = true;
      else el.readOnly = true;
    });
    dialog.showModal();
    dialog.scrollTop = 0;
  }

  function modify(r, section, data) {
    return request('/' + r.id, {...data, section, revision:r.revision});
  }

  function recipient(r) {
    modal('Destinataire sur Chorus Pro', summary(r) + routing(r) +
      '<p class="wide">Vérifiez les coordonnées sur le bon de commande. Tout nouveau destinataire rejoint le répertoire. La facture reste inchangée.</p>',
      readonly || r.state === 'pending' ? null : data => modify(r, 'recipient', data));
  }

  function traineeField(r) {
    if (readonly) return '';
    const student = r.assignment || r;
    return `<div class="wide ch-student-field">
      <label>Stagiaire de la facture
        <input id="ch-student" type="text" autocomplete="off" maxlength="160" placeholder="Prénom et nom ou recherche d’une fiche" value="${esc(student.trainee)}" aria-describedby="ch-student-hint">
      </label>
      <div class="ch-student-meta">
        <span id="ch-student-hint" role="status"></span>
        ${r.assignment ? `<button id="ch-release" type="button" class="ch-link">${r.trainee?'Revenir au stagiaire d’origine':'Retirer l’association'}</button>` : ''}
      </div>
      <div id="ch-students" hidden></div>
    </div>`;
  }

  function bindTrainee(r, standalone=false) {
    if (readonly) return () => ({});
    const input = $('student'), hint = $('student-hint'), results = $('students');
    const initial = r.assignment || r;
    const save = $('save');
    let choice, timer, version = 0;
    const context = item => [item.training, item.period, item.traineeId,
      item.archived ? 'Session archivée' : '', item.cancelled ? 'Inscription annulée' : ''].filter(Boolean).join(' · ');
    const message = item => item.traineeId ? 'Fiche sélectionnée · ' + context(item)
      : item.trainee ? 'Nom saisi manuellement dans CHORUS.' : 'Sélectionnez une fiche ou saisissez simplement le nom.';
    hint.textContent = message(initial);
    const clear = () => {
      clearTimeout(timer);
      version++;
      results.hidden = true;
      results.replaceChildren();
    };
    const update = () => {
      if (standalone) {
        save.disabled = choice === undefined || (choice !== null && !input.value.trim());
        save.textContent = choice === null ? (r.trainee ? 'Rétablir le stagiaire' : 'Retirer l’association')
          : choice?.traineeId ? 'Associer la fiche' : 'Enregistrer le nom';
      }
    };
    function select(item) {
      clear();
      choice = item ? {sessionId:item.sessionId, traineeId:item.traineeId} : null;
      input.value = item?.trainee || r.trainee || '';
      hint.textContent = item ? message(item) : r.trainee
        ? 'Le stagiaire de la fiche d’origine sera rétabli à l’enregistrement.'
        : 'L’association sera retirée à l’enregistrement.';
      update();
      if (standalone) save.focus();
    }
    $('release')?.addEventListener('click', () => select(null));
    input.oninput = () => {
      clear();
      const seq = version, query = input.value.trim();
      choice = query ? {trainee:query} : r.assignment ? null : undefined;
      update();
      const manual = 'Vous pouvez enregistrer le nom saisi sans choisir de fiche.';
      hint.textContent = query ? manual : r.assignment ? 'L’association sera retirée à l’enregistrement.' : message(r);
      if (query.length < 2) return;
      timer = setTimeout(async () => {
        if (!input.isConnected || !dialog.open) return;
        try {
          const {items} = await request('/trainees', {query});
          if (!input.isConnected || !dialog.open || version !== seq) return;
          hint.textContent = (items.length ? 'Fiches proposées. ' : 'Aucune fiche trouvée. ') + manual;
          for (const item of items) {
            const button = document.createElement('button');
            button.type = 'button';
            button.innerHTML = `<strong>${esc(item.trainee)}</strong>${sub(context(item))}`;
            button.onclick = () => select(item);
            results.append(button);
          }
          results.hidden = !items.length;
        } catch {
          if (seq === version) hint.textContent = 'Recherche indisponible. ' + manual;
        }
      }, 260);
    };
    update();
    if (standalone) { input.focus(); input.select(); }
    return () => choice === undefined ? {} : {assignment:choice};
  }

  function assignTrainee(r) {
    let pick;
    modal('Stagiaire de la facture', summary(r) + traineeField(r) +
      '<p class="wide">Cette association concerne uniquement le suivi CHORUS. La facture, son destinataire et son paiement restent inchangés.</p>',
      () => modify(r, 'trainee', pick()));
    pick = bindTrainee(r, true);
  }

  function eventItem(item) {
    const meta = item.legacy ? 'Suivi antérieur' :
      [recordedAt.format(new Date(item.at)), item.author].join(' · ');
    const change = item.legacy || item.statusChanged;
    const heading = change ? stageTag(item.status) + (item.date ? ' le ' + esc(date(item.date)) : '')
      : item.payment ? 'Règlement modifié' : item.referenceChanged ? 'Référence modifiée' : 'Commentaire';
    const reference = item.reference ? 'Réf. ' + item.reference : item.referenceChanged ? 'Référence retirée' : '';
    const paymentInfo = item.payment ? sub(labels[item.payment][0] + ' · ' + money(item.paid) + ' encaissés' +
      (item.paidOn ? ' le ' + date(item.paidOn) : '')) : '';
    return `<li class="ch-event ${change ? stages[item.status][1] : ''}">
      <div class="ch-event-head"><strong>${heading}</strong><span>${esc(meta)}</span></div>
      ${change || item.referenceChanged ? sub(reference) : ''}${paymentInfo}
      ${item.comment ? `<p>${esc(item.comment)}</p>` : ''}
    </li>`;
  }

  const historyPanel = '<div id="ch-history" class="wide" aria-live="polite">Chargement de l’historique…</div>';
  async function showEvents(r) {
    const panel = $('history');
    try {
      const {items, revision} = await request('/' + r.id + '/history');
      if (!panel.isConnected) return;
      panel.innerHTML = items.length ? `<ol class="ch-timeline">${items.map(eventItem).join('')}</ol>`
        : '<p>Aucun changement ni commentaire pour le moment.</p>';
      if (revision !== r.revision) {
        panel.insertAdjacentHTML('afterbegin','<p class="ch-warning">Le suivi a changé. Fermez puis actualisez la liste avant de modifier cette facture.</p>');
      }
    } catch (error) {
      panel.textContent = error.message;
    }
  }

  function openHistory(r) {
    const input = readonly ? '' : area('comment','Ajouter un commentaire');
    modal('Historique de la facture', summary(r) + portalSummary(r) + input + historyPanel,
      readonly ? null : data => modify(r, 'comment', data), 'Ajouter le commentaire');
    if (!readonly) {
      const comment = form.elements.comment;
      comment.placeholder = 'Votre commentaire sera ajouté sans changer le statut.';
      comment.required = true;
      $('save').disabled = true;
      comment.oninput = () => { $('save').disabled = !comment.value.trim(); };
    }
    bindPortalHistory();
    showEvents(r);
  }

  function statusFields(r) {
    if (!ready(r)) return r.statusDate ? `<div class="wide">${stageTag(r.chorusStatus)} le ${esc(date(r.statusDate))}${sub(r.reference)}</div>` : '';
    return `<label>Statut Chorus<select name="chorusStatus">
        ${Object.entries(stages).map(([key,[name]]) =>
          `<option value="${key}" ${key === r.chorusStatus ? 'selected' : ''}>${name}</option>`).join('')}
      </select></label>
      <label id="ch-stage-date"><span></span><input type="date" name="statusDate" max="${today}" required></label>
      ${field('reference','Référence Chorus Pro',r.reference,'maxlength="120" aria-describedby="ch-ref-help"',true)}
      <small class="wide" id="ch-ref-help">Ce numéro est prioritaire pour le suivi Chorus. Laissez le champ vide pour détecter les redépôts automatiquement. La facture d’origine reste inchangée.</small>`;
  }

  function bindStatus(r) {
    const {chorusStatus, statusDate, comment} = form.elements;
    if (!chorusStatus) return;
    form.elements.reference.placeholder = r.portal && !r.reference
      ? 'Détecté automatiquement · ' + r.portal.number : 'Numéro exact du dépôt, suffixe compris';
    const wrapper = $('stage-date');
    const update = () => {
      const key = chorusStatus.value;
      const [,color,label] = stages[key];
      chorusStatus.className = 'ch-stage ' + color;
      wrapper.hidden = statusDate.disabled = !label;
      wrapper.querySelector('span').textContent = label;
      statusDate.value = key === r.chorusStatus ? r.statusDate : label ? today : '';
      const previous = key === r.chorusStatus ? r.statusMinDate : r.statusDate;
      statusDate.min = (['rejected','redeposited'].includes(key) && previous) || r.issued || '';
      if (comment) comment.placeholder = key === 'rejected' ? 'Motif du rejet et corrections à prévoir…'
        : key === 'redeposited' ? 'Corrections effectuées avant le nouveau dépôt…' : 'Précisions utiles pour le suivi…';
    };
    chorusStatus.onchange = update;
    update();
  }

  function tracking(r) {
    const manual = r.document && !r.qontoId;
    let html = summary(r) + portalSummary(r) + (r.portal ? title('Suivi interne') : '') + statusFields(r);
    if (!readonly) html += area('comment','Ajouter un commentaire (facultatif)');
    html += `<details class="wide ch-events" ${readonly ? 'open' : ''}><summary>Historique de la facture</summary>${historyPanel}</details>`;
    if (!readonly || manual) html += title('Informations de la facture') + traineeField(r);
    if (manual) html += field('number','Numéro de facture',r.number,(r.number?'required ':'')+'maxlength="100"') +
      field('issued','Date de facture',r.issued,`type="date" max="${today}" ${r.issued?'required':''}`) +
      field('amount','Montant TTC (€)',amount(r.total),'type="number" min="0.01" step="0.01"'+(r.total?' required':'')) +
      field('title','Objet ou stagiaire',r.title,'maxlength="250"');
    if (manual) {
      html += title('Règlement de la facture importée') +
        `<label>Paiement<select name="status"><option value="unpaid">Non payée</option>
          <option value="partially_paid">Partiellement payée</option><option value="paid">Payée</option></select></label>
        <label id="ch-collected">Total encaissé (€)<input name="paid" type="number" step="0.01" min="0.01" max="${amount(r.total-1)}" required value="${r.payment==='partially_paid'?amount(r.paid):''}"></label>
        <label id="ch-paid-on">Date de règlement<input type="date" name="paidOn" max="${today}" value="${esc(r.paidOn)}"></label>`;
    } else if (r.wedof && !r.synced) {
      html += title('Paiement WEDOF') + `<div>${payment(r)}</div>`;
    } else if (r.qontoId) {
      html += title('Paiement Qonto') + `<div>${payment(r)}</div><div>Encaissé <b>${money(r.paid)}</b>${sub('Solde ' + money(outstanding(r)))}</div>`;
    }
    modal('Suivi de la facture',html,readonly ? null : data => {
      if (manual && data.status !== 'partially_paid') data.paid = data.status === 'paid' ? data.amount : '0';
      return modify(r,'tracking',{...data,...pick()});
    });
    const pick = bindTrainee(r);
    const f = form.elements;
    bindStatus(r);
    bindPortalHistory();
    const events = $('history').parentElement;
    if (events.open) showEvents(r);
    else events.addEventListener('toggle', () => showEvents(r), {once:true});
    if (manual) {
      f.amount.oninput = () => {
        f.paid.max = amount(Math.round(Number(f.amount.value) * 100) - 1);
        f.status.disabled = !Number(f.amount.value);
        if (f.status.disabled) { f.status.value = 'unpaid'; f.status.onchange(); }
      };
      f.status.value = r.payment === 'control' ? 'unpaid' : r.payment;
      f.status.onchange = () => {
        $('collected').hidden = f.paid.disabled = f.status.value !== 'partially_paid';
        $('paid-on').hidden = f.paidOn.disabled = f.status.value === 'unpaid';
      };
      f.amount.oninput();
      f.status.onchange();
    }
  }

  function upload(r={}) {
    const file = '<label class="wide">Facture PDF · 10 Mo maximum<input type="file" name="pdf" accept="application/pdf,.pdf" required></label>';
    const send = (_, files) => {
      if (files.get('pdf').size > 10 * 1024 * 1024) throw Error('Le PDF dépasse 10 Mo.');
      if (r.id) files.set('id',r.id);
      return request('/import',files);
    };
    if (r.wedof) return modal('Joindre le PDF', summary(r) + file +
      '<p class="wide">Le paiement reste suivi dans WEDOF.</p>', send, 'Joindre le PDF');
    modal('Importer une facture PDF', (r.id ? summary(r) : '') + file +
      '<div class="ch-callout wide" role="status" id="ch-reading">Choisissez le PDF. Les informations de la facture seront remplies automatiquement.</div>' +
      '<div id="ch-prediction" hidden></div>',send, 'Importer la facture');
    const input = form.elements.pdf, save = $('save'), status = $('reading'), panel = $('prediction');
    save.disabled = true;
    let version = 0;
    input.onchange = async () => {
      const current = ++version, pdf = input.files[0];
      panel.replaceChildren();
      panel.hidden = true;
      $('error').hidden = true;
      save.disabled = true;
      status.textContent = 'Sélectionnez une facture PDF de 10 Mo maximum.';
      if (!pdf || pdf.size > 10 * 1024 * 1024) return;
      const data = new FormData();
      data.set('pdf', pdf);
      status.textContent = 'Lecture de la facture en cours…';
      try {
        const preview = await request('/extract',data);
        if (!input.isConnected || version !== current || !dialog.open) return;
        const f = {...r, ...preview.fields};
        const missing = [['number','numéro'],['issued','date'],['amount','montant TTC'],['recipient','destinataire']]
          .filter(([key]) => !f[key]).map(([,label]) => label);
        const info = missing.length ? 'Données non lues ('+missing.join(', ')+'). Vous pouvez importer le PDF tel quel et compléter le suivi plus tard.'
          : 'Les champs sont préremplis. Vous pouvez importer la facture directement.';
        status.textContent = 'Lecture automatique · ' + preview.method + '. ' + info +
          (preview.linked ? ' Le paiement sera synchronisé avec Qonto si les références restent identiques.' : '');
        panel.innerHTML = '<input type="hidden" name="proof" value="'+esc(preview.proof)+'">' +
          field('number','Numéro de facture',f.number,'maxlength="100"') +
          field('issued','Date de facture',f.issued,'type="date" max="'+today+'"') +
          field('amount','Montant TTC (€)',f.amount,'type="number" min="0.01" step="0.01"') +
          field('title','Objet ou stagiaire',f.title || f.trainee,'maxlength="250"') +
          title('Destinataire') + routing(f) + area('notes','Ajouter un commentaire (facultatif)');
        panel.hidden = false;
        save.disabled = false;
      } catch (error) {
        if (!input.isConnected || version !== current || !dialog.open) return;
        if (error.status && error.status < 500) status.textContent = error.message;
        else {
          status.textContent = 'Aperçu indisponible. Vous pouvez lancer la lecture directement à l’import.';
          save.disabled = false;
        }
      }
    };
  }

  function create(r={}) {
    const requestId = crypto.randomUUID().replaceAll('-','');
    const vat = Number(r.vat || 0);
    const rates = [0,2.1,5.5,10,20].filter(v => !r.id || v === vat);
    modal('Créer une facture Qonto', (r.id ? summary(r) :
      '<p class="wide">Facture indépendante. Pour facturer une ligne de financement existante, cochez CHORUS sur la fiche stagiaire puis utilisez « Créer dans Qonto » sur cette ligne.</p>') +
      routing(r, true) + addressFields(r, 'required') +
      title('Prestation') + field('title','Libellé',r.title,'required maxlength="250"',true) +
      area('description','Précisions à faire figurer sur la facture','',1200) +
      field('amount','Montant TTC (€)',r.id ? amount(r.total) : '',`type="number" min="0.01" step="0.01" required ${r.id?'readonly':''}`) +
      `<label>TVA<select name="vat" required>${rates.map(v => `<option value="${v}">${v === 0 ? '0 % · Formation exonérée' : v+' %'}</option>`).join('')}</select></label>` +
      field('issued','Date de facture',today,`type="date" max="${today}" required`) +
      field('due','Échéance',due,'type="date" required') +
      '<div class="ch-callout wide">Paiement par virement. Le dépôt sur Chorus Pro reste manuel. Aucun e-mail ne sera envoyé par cette action.</div>' +
      '<label class="wide ch-inline"><input type="checkbox" required>Je confirme le destinataire, le montant et la création définitive dans Qonto.</label>',
      data => request('/qonto',{...data, id:r.id || '', requestId}), 'Créer la facture définitive');
  }

  async function download(r) {
    for (let attempt=0; ; attempt++) {
      try {
        const response = await request('/'+r.id+'/pdf',undefined,true);
        const file = await response.blob();
        const a = document.createElement('a');
        a.href = URL.createObjectURL(file);
        a.download = (response.headers.get('content-disposition') || '').match(/filename="?([^";]+)/i)?.[1] || 'Facture.pdf';
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href),60000);
        notice('PDF classique téléchargé.', 'success');
        return;
      } catch (error) {
        if (error.status !== 409 || attempt >= 4) throw error;
        notice('Qonto prépare le PDF… Le téléchargement démarrera dès qu’il sera prêt.');
        await new Promise(resolve => setTimeout(resolve,2400));
      }
    }
  }

  form.addEventListener('submit',async event => {
    event.preventDefault();
    if (busy || !saveAction || readonly || $('save').disabled) return;
    busy = true;
    const label = $('save').textContent;
    $('save').textContent = 'Enregistrement…';
    $('error').hidden = true;
    const data = new FormData(form);
    form.inert = true;
    try {
      const result = await saveAction(Object.fromEntries(data), data);
      dialog.close();
      if (result.id) reset();
      notice(result.portalAction ? 'Suivi Chorus Pro mis à jour.' : result.recipientId ? 'Destinataire enregistré.' : result.id ? 'Facture ajoutée à CHORUS.' : 'Suivi enregistré.', 'success');
      await load();
      if (result.id) {
        const created = [...$('rows').querySelectorAll('tr[data-id]')].find(row => row.dataset.id === result.id);
        created?.scrollIntoView({block:'nearest'});
      }
    } catch (error) {
      if (dialog.open) {
        $('error').hidden = false;
        $('error').textContent = error.message;
        $('error').scrollIntoView({block:'center'});
      } else notice('Enregistrement effectué. Actualisez la liste.', 'error');
      if (error.status >= 500 || error.status === 409 || !error.status) {
        await load().catch(() => {});
        if (rows.some(r => r.state === 'pending') && label === 'Créer la facture définitive') {
          dialog.close();
          reset();
          notice('Création non confirmée. Utilisez « Vérifier le numéro » après vérification dans Qonto.', 'error');
        }
      }
    } finally {
      busy = false;
      form.inert = false;
      $('save').textContent = label;
    }
  });
  dialog.addEventListener('cancel',e => { if (busy) e.preventDefault(); });
  dialog.addEventListener('click',async e => {
    if (e.target.closest('[data-dismiss]') && !busy) dialog.close();
    const button = e.target.closest('[data-copy]');
    if (!button) return;
    const input = form.elements.namedItem(button.dataset.copy);
    input.select();
    if (!input.value) return;
    try {
      await navigator.clipboard.writeText(input.value);
      button.textContent = 'Copié';
      setTimeout(() => {button.textContent = 'Copier';},1500);
    } catch {
      input.focus();
      input.select();
    }
  });
  $('rows').addEventListener('click',async e => {
    const button = e.target.closest('[data-action]');
    if (!button || busy) return;
    const r = rows.find(row => row.id === button.closest('tr').dataset.id);
    if (!r) return;
    notice();
    button.disabled = true;
    try {
      switch (button.dataset.action) {
        case 'trainee': assignTrainee(r); break;
        case 'recipient': recipient(r); break;
        case 'track': tracking(r); break;
        case 'history': openHistory(r); break;
        case 'import': upload(r); break;
        case 'create': create(r); break;
        case 'pdf': await download(r); break;
        case 'recover':
          modal('Vérifier la création dans Qonto',summary(r) +
            field('number','Numéro de la facture retrouvée dans Qonto','','maxlength="100" required',true) +
            '<p class="wide">Vérifiez le montant et le destinataire dans Qonto. Cette vérification ne crée aucune facture.</p>',
            data => request('/'+r.id+'/sync',data),'Rattacher la facture');
          break;
        case 'sync':
          notice('Vérification du paiement dans Qonto…');
          await request('/'+r.id+'/sync',{});
          await load();
          notice('Paiement Qonto actualisé.', 'success');
      }
    } catch (error) {
      notice(error.message,'error');
    } finally {
      button.disabled = false;
    }
  });
  $('stats').addEventListener('click',event => {
    const button = event.target.closest('[data-stat]');
    if (!button) return;
    const next = button.dataset.stat;
    const previous = stat;
    reset();
    stat = next === 'all' || previous === next ? '' : next;
    render();
  });
  for (const id of ['query','payment','origin']) $(id).addEventListener('input',() => {
    clearFocus();
    render();
  });
  $('clear').onclick = reset;
  $('directory').onclick = openDirectory;
  $('import')?.addEventListener('click',() => upload());
  $('create')?.addEventListener('click',() => create());
  async function refresh(force=false) {
    $('refresh').disabled = true;
    notice();
    try {
      await load();
      // Linked invoices use the existing billing job/webhooks. Standalone
      // invoices have no billing line, so reconcile stale open ones on visit.
      if (!readonly) {
        const stale = rows.filter(r => r.qontoId && !r.lineId && ready(r) && !settled(r)
          && (force || !r.synced || Date.now() - Date.parse(r.synced) > 300000))
          .sort((a,b) => (a.synced || '').localeCompare(b.synced || ''));
        let errors = 0;
        for (const row of stale.slice(0,20)) {
          if (dialog.open || document.hidden) break;
          try { await request('/'+row.id+'/sync',{}); } catch { errors++; }
        }
        if (stale.length && !dialog.open) await load();
        if (errors) notice('Certaines factures n’ont pas pu être actualisées dans Qonto. Les derniers montants connus restent affichés.','error');
      }
    } catch (error) {
      notice(error.message,'error');
      if (!rows.length) $('rows').textContent = '';
    } finally {
      $('refresh').disabled = false;
    }
  }
  $('refresh').onclick = () => refresh(true);
  document.addEventListener('visibilitychange',() => {
    if (!document.hidden && !dialog.open && !$('refresh').disabled) refresh();
  });
  refresh();
})();
