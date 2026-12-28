(() => {
  'use strict';
  const root = document.getElementById('ia-space');
  if (!root) return;
  const one = (selector, element = root) => element.querySelector(selector);
  const all = (selector, element = root) => [...element.querySelectorAll(selector)];
  const panels = all('[data-space-panel]');
  const byId = id => document.getElementById(id);
  const nav = all('.ia-nav a, .ia-tools a[href="#aide"]', document);
  const aliases = {coordonnees: '.info-completion-card', justificatifs: '.documents-upload-card', 'fiche-pro': '#doc_professional_experience_sheet'};
  const home = byId('accueil');
  const title = document.title;
  const error = byId('documentUploadError')?.textContent.trim();
  if (window.traineeUploadComplete || (error && error !== 'null' && error !== '{}' && !location.hash.startsWith('#doc_'))) {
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

  const bell = byId('ia-bell');
  const bellToggle = one('summary',bell);
  const closeNotices = () => {
    bell.open = false;
    bellToggle.focus({preventScroll:true});
  };
  one('button',bell).addEventListener('click', closeNotices);
  document.addEventListener('keydown', event => {
    if (bell.open && event.key === 'Escape') closeNotices();
  });
  document.addEventListener('click', event => {
    if (!bell.contains(event.target) || event.target.closest('a')) bell.open = false;
  });
  bell.addEventListener('focusout', event => {
    if (event.relatedTarget && !bell.contains(event.relatedTarget)) bell.open = false;
  });

  function renderNotices(items) {
    const count = one('[data-count]',bell);
    count.textContent = items.length || '';
    count.hidden = !items.length;
    bellToggle.setAttribute('aria-label', 'Notifications' + (items.length ? ', '+items.length+' à traiter' : ''));
    const notices = one('[data-notices]',bell);
    if (!items.length) {
      notices.textContent = 'Vous n’avez aucune démarche en attente.';
      return;
    }
    notices.replaceChildren(...items.map(([title, detail, href]) => {
      const a = document.createElement('a');
      a.href = href;
      const b = document.createElement('b');
      const small = document.createElement('small');
      b.textContent = title;
      small.textContent = detail;
      a.append(b,small);
      return a;
    }));
  }

  function syncJustificatifs(rows, todo, locked) {
    const sent = byId('pj-sent');
    if (!sent) return;
    const receipts = byId('pj-receipts');
    const actions = byId('pj-actions');
    // The permit and professional experience form can change without navigation.
    // Move the existing nodes to retain file selections, listeners and form values.
    for (const row of rows) {
      const target = todo.includes(row) ? actions : receipts;
      if (row.parentElement === target) continue;
      const focused = row.contains(document.activeElement);
      row.open = target === actions;
      target.append(row);
      if (target === receipts) sent.hidden = false;
      if (focused) one('summary', target === actions ? row : sent).focus({preventScroll:true});
      if (target === receipts && !one('.docrow[open]', actions) && actions.firstElementChild) {
        actions.firstElementChild.open = true;
      }
    }
    const n = receipts.children.length;
    sent.hidden = !n;
    byId('pj-sent-count').textContent = '(' + n + ')';
    const remaining = todo.length;
    const done = rows.length - remaining;
    const pending = all('.docrow.pending', receipts).length;
    const alert = byId('documentsAlert');
    alert.classList.toggle('is-done', !remaining && !locked);
    alert.textContent = locked ? 'Complétez vos informations avant le dépôt' :
      remaining === 1 ? '1 action restante' : remaining ? remaining + ' actions restantes' :
      !rows.length ? 'Aucun justificatif obligatoire' : pending ? 'Tout est transmis' : 'Aucune action requise';
    byId('documentsProgressText').textContent = !rows.length || locked ? '' :
      done + '/' + rows.length + ' · ' + Math.round(100 * done / rows.length) + ' %' +
      (pending ? ' · ' + pending + ' en vérification' : '');
  }

  function syncDossier() {
    const items = [];
    const profile = one('[data-item="profile"]');
    const info = profile && typeof getInfosProgress === 'function' ? getInfosProgress() : null;
    if (info) {
      const {completed, total, remaining} = info;
      profile.hidden = !remaining && !!one('[data-item="cma-check"]');
      one('b',profile).textContent = remaining ? 'Compléter mes informations' : 'Informations personnelles';
      one('small',profile).textContent = remaining ? completed + ' sur ' + total + ' champs renseignés' : 'Toutes vos informations sont renseignées.';
      const link = one('a',profile);
      link.textContent = remaining ? 'Compléter' : 'Consulter';
      link.classList.toggle('ia-dark', !!remaining);
      one('.ia-tile',profile).classList.toggle('ia-green', !remaining);
      if (remaining) items.push(['Informations à compléter',remaining + (remaining === 1 ? ' champ à renseigner' : ' champs à renseigner'),'#coordonnees']);
    }

    const upload = one('[data-item="upload"]');
    const rows = all('.documents-upload-card .docrow[data-doc-required="true"]');
    const todo = rows.filter(row => row.dataset.docSubmitted !== 'true' || row.classList.contains('missing'));
    const locked = !!one('.documents-upload-card.is-locked');
    syncJustificatifs(rows, todo, locked);
    const missing = todo.length;
    const pending = rows.some(row => row.classList.contains('pending'));
    const rejected = row => row.classList.contains('pj-rejected');
    const label = row => one('.docrow-summary-title',row)?.textContent.trim() || 'Fiche d’expérience professionnelle';
    const destination = row => locked ? '#coordonnees' : row.id ? '#' + row.id : '#justificatifs';
    if (upload && rows.length) {
      const single = missing === 1 && label(todo[0]);
      const link = one('a',upload);
      one('b',upload).textContent = single || 'Pièces justificatives';
      one('small',upload).textContent = locked ? 'Complétez vos informations avant le dépôt.' :
        todo.some(rejected) ? (missing === 1 ? 'À remplacer ou à compléter' : missing + ' pièces à déposer ou à corriger') :
        missing ? missing + (missing === 1 ? ' pièce à déposer' : ' pièces à déposer') :
        pending ? 'Pièces déposées, en cours de vérification.' : 'Toutes les pièces obligatoires sont déposées.';
      link.href = locked ? '#coordonnees' : single ? destination(todo[0]) : '#justificatifs';
      link.textContent = locked ? 'Compléter' : todo.some(rejected) ? 'Corriger' :
        (single && todo[0].matches('.professional-experience-docrow,#doc_candidate_info_sheet')) ? 'Compléter' :
        missing ? 'Déposer' : 'Consulter';
      link.classList.toggle('ia-dark', !locked && !!missing);
      one('.ia-tile',upload).classList.toggle('ia-green', !missing);
    }
    const forms = todo.filter(row => row.matches('.professional-experience-docrow,#doc_candidate_info_sheet'));
    const pieces = todo.filter(row => !forms.includes(row));
    if (pieces.length) {
      const quantity = pieces.length === 1 ? '1 pièce justificative' : pieces.length+' pièces justificatives';
      const task = pieces.some(rejected) ? (pieces.length === 1 ? ' à corriger' : ' à déposer ou à corriger') : ' à déposer';
      items.push([quantity+task, locked ? 'Complétez d’abord vos informations personnelles.' : pieces.map(label).join(' · '),
        locked || pieces.length === 1 ? destination(pieces[0]) : '#justificatifs']);
    }
    for (const form of forms) items.push([label(form), locked ? 'Complétez d’abord vos informations personnelles.' :
      rejected(form) ? 'Fiche à corriger' : 'Remplir la fiche',destination(form)]);
    const pro = one('[data-item="pro"]');
    if (pro) pro.hidden = !!upload || !forms.includes(byId('doc_professional_experience_sheet'));
    if (one('[data-item="sign"]')) items.push(['Convention à signer','Consulter et signer votre convention de formation','#documents']);
    const cma = one('[data-item="cma-start"]');
    if (cma) {
      cma.hidden = byId('vtcCredentialsStatus')?.dataset.submitted === '1';
      if (cma.hidden) one('[data-item="fees"] .ia-pill').textContent = 'En cours';
      else items.push(['Inscription à l’examen VTC','Transmettre vos identifiants ExamenT3P','#examen-vtc']);
    }
    if (one('#projet-cadrage [data-desp-project-form]') && !one('#projet-cadrage .desp-project-files li')) {
      items.push(['Projet de cadrage','Déposer votre projet pour le jury DESP','#projet-cadrage']);
    }
    const vae = one('#etapes-vae .vae-step-card.is-current');
    if (vae && one('.vae-step-action a, a[href*="calendly"]',vae)) {
      items.push(['Mon parcours VAE',one('.vae-step-title small',vae).textContent,'#etapes-vae']);
    }
    const quizzes = all('#questionnaires-uv .uvhub-unit').filter(unit => !one('.uvhub-state.is-done',unit) && one('a.uvhub-link.is-primary',unit));
    if (quizzes.length) items.push([quizzes.length+(quizzes.length === 1 ? ' questionnaire à faire' : ' questionnaires à faire'),'En cours, avec votre formateur','#questionnaires-uv']);
    renderNotices(items);

    const banner = one('[data-completion]');
    const ready = (!profile || info?.remaining === 0) && !missing && !(pro && !pro.hidden);
    banner.hidden = !ready || !(info || rows.length);
    if (!banner.hidden) {
      one('b',banner).textContent = info && rows.length ? 'Informations complètes et justificatifs déposés' :
        info ? 'Toutes vos informations sont renseignées' : 'Tous vos justificatifs sont déposés';
      one('small',banner).textContent = pending ? 'L’équipe du centre de formation vérifie vos pièces justificatives.' :
        info && rows.length ? 'Vous avez transmis toutes les pièces obligatoires de votre dossier administratif.' :
        rows.length ? 'Aucune pièce obligatoire ne manque à votre dossier.' : 'Vos informations personnelles sont enregistrées.';
    }
    const action = one('#accueil a.ia-gold[href="#dossier"]');
    if (action) action.lastChild.textContent = ready ? 'Voir mon dossier' : 'Compléter mon dossier';
  }
  syncDossier();
  const watch = new MutationObserver(syncDossier);
  for (const el of all('#infosSummaryProgressLabel, #vtcCredentialsStatus, #dossierTrackingStep, .docrow, .documents-upload-card, .info-completion-card .saved')) {
    watch.observe(el, {childList:true, attributes:true, attributeFilter:['data-submitted','data-doc-submitted','class']});
  }

  // Keep the original file input, including its validation, keyboard and upload handlers.
  for (const input of all('.upload-form input[type=file], [data-project-slot] input[type=file]')) {
    const form = input.form;
    const queue = one('.tdc-files',form);
    const picker = byId('ia-file-picker').content.firstElementChild.cloneNode(true);
    const label = form.dataset.pickerLabel || (input.multiple ? 'Choisir des fichiers' : 'Choisir un fichier');
    const name = form.dataset.documentLabel || input.labels?.[0]?.textContent.trim();
    const filename = one('.ia-filename',picker);
    one('[data-choose-text]',picker).textContent = label;
    input.setAttribute('aria-label', name ? label + ' · ' + name : label);
    input.before(picker);
    one('.ia-choose',picker).append(input);
    const refresh = () => {
      const files = input.files;
      picker.classList.toggle('has-files', !!files.length);
      if (form.dataset.pickerLabel) {
        const text = !files.length ? label : form.dataset.documentKey === 'id' ?
          'Ajouter un fichier' : input.multiple ? 'Changer les fichiers' : 'Changer le fichier';
        picker.hidden = form.dataset.documentKey === 'id' && files.length >= Number(form.dataset.maxFiles);
        one('[data-choose-text]',picker).textContent = text;
        input.setAttribute('aria-label', text + ' · ' + name);
      }
      filename.textContent = !files.length ? 'Aucun fichier sélectionné' :
        files.length > 1 ? files.length+' fichiers sélectionnés' :
        queue?.children.length ? '1 fichier sélectionné' : files[0].name;
    };
    refresh();
    input.addEventListener('change', refresh);
    form.addEventListener('reset', () => queueMicrotask(refresh));
    // Removing a file or replacing it from the check dialog also changes the list.
    if (queue) new MutationObserver(refresh).observe(queue,{childList:true});
  }

  const contact = byId('ia-contact');
  contact?.addEventListener('submit',async event => {
    event.preventDefault();
    const button = one('button',contact);
    const feedback = one('[role="status"]',contact);
    const field = contact.elements.message;
    if (button.disabled) return;
    feedback.dataset.state = '';
    if (!field.value.trim()) {
      feedback.textContent = 'Écrivez votre message avant de l’envoyer.';
      field.focus();
      return;
    }
    button.disabled = true;
    const body = new URLSearchParams(new FormData(contact));
    field.readOnly = true;
    feedback.textContent = 'Envoi en cours…';
    try {
      const response = await fetch(contact.action, {method:'POST', body, credentials:'same-origin', redirect:'error'});
      const data = await response.json();
      const sent = response.ok && data.ok === true;
      if (sent) field.value = '';
      feedback.dataset.state = sent ? 'success' : 'error';
      feedback.textContent = data.message || 'Envoi impossible. Vérifiez votre connexion puis réessayez.';
    } catch {
      feedback.dataset.state = 'error';
      feedback.textContent = 'L’envoi n’a pas pu être confirmé. Vérifiez votre connexion ou écrivez à ecole@integraleacademy.com.';
    } finally {
      field.readOnly = false;
      button.disabled = false;
    }
  });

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
  const holidays = new Set(one('[data-events]').dataset.holidays.split(','));
  const week = parseDate(one('[data-vtc-date="practice_exam"]')?.dataset.week);
  const events = all('[data-events] li').map(el => {
    const pinned = el.hasAttribute('data-pinned');
    // Match the CMA estimate as a whole week, never as an appointment on Monday.
    const estimate = pinned && week;
    const day = estimate || parseDate(el.dataset.day);
    const end = estimate ? new Date(week.getFullYear(),week.getMonth(),week.getDate()+6,12) : parseDate(el.dataset.end);
    return {day, end:end && day && end >= day ? end : day, title:el.textContent.trim(),
      detail:el.dataset.note, kind:estimate ? 'estimate' : el.dataset.kind, pinned,
      kickoff:el.hasAttribute('data-kickoff')};
  }).sort((a,b) => (a.day?.getTime() ?? Infinity) - (b.day?.getTime() ?? Infinity));
  const upcoming = events.filter(event => !event.end || event.end >= today);
  const focusDay = e => e.day <= today && e.end >= today ? today : e.day;
  const future = upcoming.find(e => e.day);
  const first = future ? focusDay(future) : events.filter(event => event.day).at(-1)?.end || today;
  let month = new Date(first.getFullYear(), first.getMonth(), 1, 12);
  const empty = message => {
    const p = document.createElement('p');
    p.className = 'ia-muted';
    p.textContent = message;
    return p;
  };
  function spanLabel(day, end) {
    if (!day) return '';
    if (+end === +day) return capitalize(longDay(day));
    const format = d => dateFR(d,{day:'numeric', month:'long',year:'numeric'});
    const sameYear = day.getFullYear() === end.getFullYear();
    const start = sameYear && day.getMonth() === end.getMonth() ? day.getDate() :
      sameYear ? dateFR(day,{day:'numeric',month:'long'}) : format(day);
    return 'Du '+start+' au '+format(end);
  }
  function row(event, shortcut=false) {
    const {end, title, detail, kind, pinned} = event;
    const day = pinned ? null : event.day;
    const a = byId('ia-event').content.firstElementChild.cloneNode(true);
    a.dataset.kind = kind;
    const tile = one('.ia-square',a);
    if (day) {
      one('svg',tile).remove();
      one('b',tile).textContent = day.getDate().toString().padStart(2,'0');
      one('small',tile).textContent = dateFR(day,{month:'short'}).replace('.','');
    } else {
      one('b',tile).remove();
      one('small',tile).textContent = kind === 'estimate' ? 'Estimé' : 'À venir';
    }
    one('.ia-copy b',a).textContent = title;
    const date = spanLabel(day,end);
    const line = [date,detail].filter(Boolean).join(' · ') || 'Date à confirmer';
    one('.ia-copy small',a).textContent = line;
    if (event.kickoff) {
      a.setAttribute('data-kickoff','');
      one('.ia-copy small',a).textContent = date;
      const hours = document.createElement('strong');
      hours.textContent = detail;
      one('.ia-copy',a).append(hours);
    }
    a.setAttribute('aria-label', title+', '+line);
    if (shortcut) a.addEventListener('click',() => {
      const focus = focusDay(event);
      if (focus) month = new Date(focus.getFullYear(),focus.getMonth(),1,12);
      drawMonth(true);
    });
    else a.removeAttribute('href');
    return a;
  }
  const next = one('[data-next]');
  const relevant = upcoming.filter(e => !e.pinned);
  if (!relevant.length) {
    one('.ia-next h2').textContent = 'Dates de la session';
    const past = events.filter(e => !e.pinned).slice(events.some(e => e.kickoff) ? -4 : -3);
    next.replaceChildren(...(events.length ? past.map(e => row(e,true)) : [empty('Aucune date n’est encore programmée.')]));
  } else next.replaceChildren(...relevant.slice(0,4).map(e => row(e,true)));

  const days = one('[data-days]');
  const list = one('[data-month-events]');
  const grid = one('.ia-calendar');
  function includesDay(event, date) {
    if (date < event.day || date > event.end) return false;
    if (event.kind !== 'onsite' || +event.day === +event.end) return true;
    return date.getDay() !== 0 && date.getDay() !== 6 && !holidays.has(dateFR(date));
  }
  function drawMonth(showAll=false) {
    const y = month.getFullYear(), m = month.getMonth();
    const last = new Date(y,m+1,0,12);
    const inMonth = events.filter(e => e.day && e.day <= last && e.end >= month);
    one('[data-month]').textContent = capitalize(dateFR(month,{month:'long',year:'numeric'}));
    days.replaceChildren();
    for (const label of ['Lu','Ma','Me','Je','Ve','Sa','Di']) {
      const el = document.createElement('small');
      el.textContent = label;
      days.append(el);
    }
    for (let n=0; n<(month.getDay()+6)%7; n++) days.append(document.createElement('i'));
    for (let n=1; n<=last.getDate(); n++) {
      const date = new Date(y,m,n,12);
      const matches = inMonth.filter(e => includesDay(e,date));
      const el = document.createElement(matches.length ? 'button' : 'span');
      el.textContent = n;
      if (matches.length) {
        el.type = 'button';
        el.dataset.kind = ['exam','onsite','remote','period','estimate'].find(k => matches.some(e=>e.kind === k));
        if (matches.some(e => e.kickoff)) el.setAttribute('data-kickoff','');
        if (matches.some(e => e.kind === 'estimate')) el.setAttribute('data-estimated','');
        el.setAttribute('aria-pressed','false');
        el.title = matches.map(e => e.kind === 'estimate' ? 'Semaine estimée de l’examen pratique VTC · jour à confirmer' :
          e.kickoff ? e.title + ' · ' + e.detail : e.title).join(' · ');
        el.setAttribute('aria-label',longDay(date) + ' · ' + el.title);
        el.addEventListener('click', () => {
          list.replaceChildren(...matches.map(e=>row(e)));
          for (const b of all('button',days)) b.setAttribute('aria-pressed',String(el === b));
        });
      }
      if (+date === +today) el.setAttribute('aria-current','date');
      days.append(el);
    }
    const results = showAll ? events : inMonth;
    list.replaceChildren(...(results.length ? results.map(e=>row(e)) : [empty('Aucune date prévue ce mois-ci.')]));
  }
  if (events.length) {
    one("[data-remote-note]").hidden = !events.some(e => e.kind === "remote" && e.end > e.day);
    for (const leg of all('.ia-legend [data-kind]')) leg.hidden = !events.some(e=> e.kind === leg.dataset.kind);
    grid.hidden = false;
    drawMonth(true);
    one('[data-all]').addEventListener('click', () => drawMonth(true));
    const showWeek = () => {
      if (week) month = new Date(week.getFullYear(),week.getMonth(),1,12);
      drawMonth(!week);
    };
    one('[data-vtc-estimate]')?.addEventListener('click',showWeek);
    const jump = one('[data-show-week]');
    if (jump && week) {
      jump.hidden = false;
      jump.addEventListener('click', () => {
        showWeek();
        one('[data-month]').focus({preventScroll:true});
        days.closest('.ia-box').scrollIntoView({block:'center'});
      });
    }
    for (const b of all('[data-step]')) b.addEventListener('click',() => {
      month.setMonth(month.getMonth()+Number(b.dataset.step));
      drawMonth();
    });
  }
})();
