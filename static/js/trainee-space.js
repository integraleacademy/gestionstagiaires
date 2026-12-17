(() => {
  'use strict';
  const root = document.getElementById('ia-space');
  if (!root) return;
  const one = (selector, element = root) => element.querySelector(selector);
  const all = (selector, element = root) => [...element.querySelectorAll(selector)];
  const panels = all('[data-space-panel]');
  const byId = id => document.getElementById(id);
  const nav = all('.ia-nav a, .ia-tools a[href="#aide"]', document);
  const aliases = {coordonnees: '.info-completion-card', justificatifs: '.documents-upload-card', 'fiche-pro': '.pro-sheet-launch'};
  const home = byId('accueil');
  const title = document.title;
  const error = byId('documentUploadError')?.textContent.trim();
  if (window.traineeUploadComplete || (error && error !== 'null' && error !== '{}')) {
    history.replaceState(null, '', '#justificatifs');
  }

  function show(navigate) {
    const key = location.hash.slice(1);
    let target = Object.hasOwn(aliases, key) ? one(aliases[key]) : byId(key);
    const panel = target?.closest('[data-space-panel]') || home;
    if (panel === home) target = home;
    for (const section of panels) section.hidden = section !== panel;
    for (const a of nav) {
      if (a.hash.slice(1) === panel.id) a.setAttribute('aria-current', 'page');
      else a.removeAttribute('aria-current');
    }
    const heading = one('h1',panel);
    document.title = panel === home ? title : heading.textContent + ' · Intégrale Academy';
    for (let node = target; node && node !== panel; node = node.parentElement) {
      if (node.tagName !== 'DETAILS' || node.classList.contains('is-locked')) continue;
      if (!node.querySelector(':scope > summary[aria-disabled="true"]')) node.open = true;
    }
    if (target.closest('.is-locked')) {
      target = one('.info-completion-card') || target;
      if (target.tagName === 'DETAILS' && !target.classList.contains('is-locked')) target.open = true;
    }
    if (!navigate && !key) return;
    if (target === panel) {
      if (navigate) heading.focus({preventScroll: true});
      window.scrollTo(0,0);
    } else {
      target.scrollIntoView({block:'start'});
      if (navigate) (target.matches('details') ? target.querySelector('summary') : target)?.focus({preventScroll:true});
    }
  }
  window.addEventListener('hashchange', () => show(true));
  document.addEventListener('click', event => {
    const a = event.target.closest('a[href^="#"]');
    if (a && a.hash && a.hash === location.hash && !event.ctrlKey && !event.metaKey) {
      event.preventDefault();
      show(true);
    }
  });
  show(false);

  function syncDossier() {
    const profile = one('[data-item="profile"]');
    if (profile && typeof getInfosProgress === 'function') {
      const {completed, total, remaining} = getInfosProgress();
      profile.hidden = !remaining && !!one('[data-item="cma-check"]');
      one('b',profile).textContent = remaining ? 'Compléter mes informations' : 'Informations personnelles';
      one('small',profile).textContent = completed + ' sur ' + total + ' champs renseignés';
      const link = one('a',profile);
      link.textContent = remaining ? 'Compléter' : 'Consulter';
      link.classList.toggle('ia-dark', !!remaining);
    }
    const upload = one('[data-item="upload"]');
    if (upload) {
      const rows = all('.documents-upload-card .docrow[data-doc-required="true"]');
      const todo = rows.filter(row => row.dataset.docSubmitted !== 'true' || row.classList.contains('missing'));
      const rejected = todo.filter(row => row.dataset.docSubmitted === 'true');
      const missing = todo.length;
      const pending = rows.filter(row => row.classList.contains('pending')).length;
      const locked = one('.documents-upload-card.is-locked');
      const link = one('a',upload);
      if (rows.length) {
        const single = missing === 1 && one('.docmeta .label',todo[0])?.textContent.trim();
        one('b',upload).textContent = single || 'Pièces justificatives';
        one('small',upload).textContent = locked ? 'Complétez vos informations avant le dépôt.' :
          rejected.length ? (missing === 1 ? 'À remplacer ou à compléter' : missing + ' pièces à déposer ou à corriger') :
          missing ? missing + (missing === 1 ? ' pièce à déposer' : ' pièces à déposer') :
          pending ? 'Documents en cours de vérification.' : 'Toutes les pièces obligatoires sont déposées.';
        link.href = locked ? '#coordonnees' : single && todo[0].id ? '#' + todo[0].id : '#justificatifs';
        link.textContent = locked ? 'Compléter' : rejected.length ? 'Corriger' : missing ? 'Déposer' : 'Consulter';
        link.classList.toggle('ia-dark', !locked && !!missing);
      }
    }
    if (byId('vtcCredentialsStatus')?.dataset.submitted === '1') {
      const pending = one('[data-item="cma-start"]');
      if (pending) {
        pending.hidden = true;
        one('[data-item="fees"] .ia-pill').textContent = 'En cours';
      }
    }
    const step = byId('dossierTrackingStep');
    const action = one('#accueil a.ia-gold[href="#dossier"]');
    if (action && step) action.lastChild.textContent = step.classList.contains('done') || !(profile || upload) ? 'Voir mon dossier' : 'Compléter mon dossier';
  }
  syncDossier();
  const watch = new MutationObserver(syncDossier);
  for (const el of all('#infosSummaryProgressLabel, #vtcCredentialsStatus, #dossierTrackingStep, .docrow, .info-completion-card .saved')) {
    watch.observe(el, {childList:true, attributes:true, attributeFilter:['data-submitted','data-doc-submitted','class']});
  }

  function populateModules(modules, origin) {
    const box = one('.ia-modules');
    if (!box || !Array.isArray(modules) || !modules.length) return;
    const items = modules.map((m, i) => {
      const row = byId('ia-module').content.firstElementChild.cloneNode(true);
      const tile = one('.ia-tile',row);
      tile.textContent = m.complete ? '✓' : String(i+1).padStart(2,'0');
      tile.classList.add(m.complete ? 'ia-green' : m.url ? 'ia-blue' : 'ia-disabled');
      one('b', row).textContent = m.title;
      const activities = m.total ? m.count+' / '+m.total+' activités' : '';
      one('small',row).textContent = m.complete ? 'Module terminé' :
        [activities,m.remaining ? 'Temps restant '+m.remaining : ''].filter(Boolean).join(' · ');
      const link = one('a',row);
      if (m.url && new URL(m.url,location.href).origin === origin) {
        link.href = m.url;
        link.textContent = m.complete ? 'Revoir' : m.count ? 'Reprendre' : 'Ouvrir';
        link.setAttribute('aria-label',link.textContent+' · '+m.title);
        one('.ia-pill',row).remove();
      } else link.remove();
      return row;
    });
    one('[data-module-list]').replaceChildren(...items);
    box.hidden = false;
    one('#cours').classList.add('ia-has-modules');
  }

  async function loadProgress() {
    if (!root.dataset.progressUrl || parseDate(root.dataset.opens) > today) return;
    try {
      const result = await fetch(root.dataset.progressUrl, {credentials:'same-origin', cache:'no-store', redirect:'error'});
      if (!result.ok) return;
      const data = await result.json();
      if (!Number.isFinite(data.percent) || data.percent < 0 || data.percent > 100) return;
      populateModules(data.modules,one('[data-course-link]').origin);
      for (const box of all('.ia-progress')) {
        one('progress',box).value = data.percent;
        one('b',box).textContent = data.percent + ' %';
        box.hidden = false;
      }
      for (const cta of all('[data-course-link]')) {
        const destination = new URL(data.resume || cta.href, location.href);
        if (destination.origin !== cta.origin) continue;
        cta.href = destination.href;
        one('span',cta).textContent = data.resume ? (data.started ? 'Reprendre mon cours' : 'Commencer mon cours') : 'Voir mes cours';
        if (data.module) one('[data-current-lesson]',cta.parentElement).textContent = data.module;
      }
    } catch { /* En cas d’indisponibilité, garder le lien d’accès normal au Campus. */ }
  }


  const dateFR = (day, options) => day.toLocaleDateString('fr-FR',options);
  const capitalize = s => s[0].toUpperCase()+s.slice(1);
  const now = new Date();
  const dateInParis = dateFR(now,{day:'2-digit', month:'2-digit', year:'numeric', timeZone:'Europe/Paris'});
  function parseDate(value) {
    const parts = /^(\d\d)\/(\d\d)\/(\d{4})$/.exec(value);
    if (!parts) return null;
    return new Date(+parts[3],+parts[2]-1,+parts[1],12);
  }
  const today = parseDate(dateInParis) || now;
  loadProgress();
  window.addEventListener('pageshow', event => { if (event.persisted) loadProgress(); });
  const longDay = date => dateFR(date,{weekday:'long',day:'numeric',month:'long',year:'numeric'});
  one('[data-today]').textContent = capitalize(longDay(today));
  const events = all('[data-events] li').map(el => ({
    day:parseDate(el.dataset.day), title:el.textContent.trim(), detail:el.dataset.note,
    pinned:el.hasAttribute('data-pinned')
  })).sort((a,b) => (a.day?.getTime() ?? Infinity) - (b.day?.getTime() ?? Infinity));
  const upcoming = events.filter(event => !event.day || event.day >= today);
  const first = upcoming.find(event => event.day)?.day || events.filter(event => event.day).at(-1)?.day || today;
  let month = new Date(first.getFullYear(), first.getMonth(), 1, 12);
  const empty = message => {
    const p = document.createElement('p');
    p.className = 'ia-muted';
    p.textContent = message;
    return p;
  };
  function row({day,title,detail}, shortcut=false) {
    const a = byId('ia-event').content.firstElementChild.cloneNode(true);
    const tile = one('.ia-square',a);
    if (day) {
      one('svg',tile).remove();
      one('b',tile).textContent = day.getDate().toString().padStart(2,'0');
      one('small',tile).textContent = dateFR(day,{month:'short'}).replace('.','');
      a.setAttribute('aria-label',title + ', ' + longDay(day) + (detail ? ', '+detail : ''));
    } else {
      one('b',tile).remove();
      one('small',tile).textContent = 'À venir';
    }
    one('.ia-copy b',a).textContent = title;
    const date = day && dateFR(day,{weekday:'long',day:'numeric',month:'long',year:'numeric'});
    one('.ia-copy small',a).textContent = (shortcut ? (detail || date) : [date, detail].filter(Boolean).join(' · ')) || 'Date à confirmer';
    if (shortcut) a.addEventListener('click',() => {
      if (day) month = new Date(day.getFullYear(),day.getMonth(),1,12);
      drawMonth(!day);
    });
    else a.removeAttribute('href');
    return a;
  }
  const next = one('[data-next]');
  if (!upcoming.length) {
    one('.ia-next h2').textContent = 'Dates de la session';
    next.replaceChildren(...(events.length ? events.slice(-3).map(e => row(e,true)) : [empty('Aucune date n’est encore programmée.')]));
  } else next.replaceChildren(...upcoming.filter(e => !e.pinned).slice(0,4).map(e => row(e,true)));

  const days = one('[data-days]');
  const list = one('[data-month-events]');
  const grid = one('.ia-calendar');
  function drawMonth(showAll=false) {
    const y = month.getFullYear(), m = month.getMonth();
    const inMonth = events.filter(e => e.day?.getFullYear() === y && e.day?.getMonth() === m);
    one('[data-month]').textContent = capitalize(dateFR(month,{month:'long',year:'numeric'}));
    days.replaceChildren();
    for (const label of ['Lu','Ma','Me','Je','Ve','Sa','Di']) {
      const el = document.createElement('small');
      el.textContent = label;
      days.append(el);
    }
    for (let n=0; n<(month.getDay()+6)%7; n++) days.append(document.createElement('i'));
    for (let n=1; n<=new Date(y,m+1,0).getDate(); n++) {
      const matches = inMonth.filter(e => e.day.getDate() === n);
      const el = document.createElement(matches.length ? 'button' : 'span');
      el.textContent = n;
      if (matches.length) {
        el.type = 'button';
        el.setAttribute('aria-label',longDay(matches[0].day) + ' · ' + matches.map(e=>e.title).join(', '));
        el.addEventListener('click', () => {
          list.replaceChildren(...matches.map(e=>row(e)));
          for (const b of all('button',days)) b.setAttribute('aria-pressed',String(el === b));
        });
      }
      if (+new Date(y,m,n,12) === +today) el.setAttribute('aria-current','date');
      days.append(el);
    }
    const results = showAll ? events : inMonth;
    list.replaceChildren(...(results.length ? results.map(e=>row(e)) : [empty('Aucune date prévue ce mois-ci.')]));
  }
  if (events.length) {
    grid.hidden = false;
    drawMonth(true);
    one('[data-all]').addEventListener('click', () => drawMonth(true));
    for (const b of all('[data-step]')) b.addEventListener('click',() => {
      month.setMonth(month.getMonth()+Number(b.dataset.step));
      drawMonth();
    });
  }
})();
