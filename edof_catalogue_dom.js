/* Executed in the verified EDOF tab. Use the visible hierarchy only. */
(pageNumber = 1) => {
  const clean = s => (s || '').replace(/\s+/g,' ').trim();
  const norm = s => clean(s).normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
  const shown = e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
  const id = /\b(?:id|identifiant(?: interne)?)\s*:\s*([^\s|•]+)/i;
  const count = /\b(\d+)\s+(action|session)s?\b/i;
  const dates = /\d{1,2}(?:er)?(?:[/.-]\d{1,2}[/.-]|\s+[a-zéûô.]+\s+)\d{4}/i;
  const pageText = clean(document.body.innerText);
  const hits = [...document.querySelectorAll('body *')].filter(e => {
    const raw = e.textContent || '';
    if (raw.length>3000 || !/\b(?:ID|Identifiant(?: interne)?)\s*:/i.test(raw) || !shown(e)) return false;
    const rendered = clean(e.innerText);
    return id.test(rendered) && ![...e.children].some(child => shown(child) && id.test(clean(child.innerText)));
  });
  const control = 'button,a,mat-expansion-panel-header,.dropdown-toggle,[role=button],[role=combobox],mat-select,select,[aria-haspopup],[aria-expanded]';
  const getControls = e => [...e.querySelectorAll(control)].filter(shown);
  const actionText = e => norm(e.getAttribute('aria-label') || e.innerText || e.title);
  const ops = e => /\boperations?\b/.test(actionText(e)) || e.matches('mat-select,select');
  const opLabels = [...document.querySelectorAll('body *')].filter(e => e.textContent.length<100
    && /\boperations?\b/.test(norm(e.textContent)) && shown(e)
    && ![...e.children].some(child=>/\boperations?\b/.test(norm(child.textContent))));
  // A list of sessions can itself be an expandable DIV. Its role and
  // aria-expanded describe the whole group. Never tag that shared ancestor
  // as the Operations control for one session, even on the last line.
  const opControl = (e,card) => {
    const owner=e.closest(control);
    return owner && card.contains(owner) ? owner : e;
  };
  const records = [];
  document.querySelectorAll('[data-ia-edof-last]').forEach(e => e.removeAttribute('data-ia-edof-last'));
  document.querySelectorAll('[data-ia-edof]').forEach(e => e.removeAttribute('data-ia-edof'));
  document.querySelectorAll('[data-ia-edof-hit]').forEach(e => e.removeAttribute('data-ia-edof-hit'));
  for (const [i,hit] of hits.entries()) {
    hit.setAttribute('data-ia-edof-hit',i);
    let line, opener, menu, title, fallback, card;
    const ref = id.exec(clean(hit.innerText))[1];
    for (let p = hit; p && p !== document.body; p = p.parentElement) {
      if (hits.some(h => h !== hit && p.contains(h))) break;
      const t = clean([...p.childNodes].map(n => n.nodeType===3 ? n.nodeValue : (n.innerText || '')).join(' '));
      const controls = getControls(p);
      if (t.length > 2000) break;
      fallback = t;
      const valid = count.test(t) || dates.test(t) || /permanent|sans date|non renseign|garantie|entrées? et sorties?/i.test(t);
      if (!valid) continue;
      line = t;
      card = p;
      title = clean(p.querySelector('h2,h3,h4,h5,strong')?.innerText);
      const menuText = opLabels.find(e=>p.contains(e));
      menu = menuText ? opControl(menuText,p) : controls.find(ops);
      if (count.test(t)) {
        const labels = [...p.querySelectorAll('*')].filter(e => shown(e) && count.test(clean(e.innerText)) && clean(e.innerText).length < 70);
        const label = labels.at(-1);
        opener = controls.find(e => !ops(e) && count.test(clean(e.innerText)))
          || label?.closest(control) || controls.find(e => !ops(e) && /expand|keyboard.arrow|chevron|arrow.drop|deplier|(?:afficher|voir) (?:les )?(?:actions|sessions)/.test(actionText(e)))
          || [...p.querySelectorAll('mat-icon,i,[class*="chevron"]')].find(e=>shown(e) && !e.closest('[aria-haspopup]') && /expand|arrow|chevron/.test(norm(e.textContent+' '+e.className)))
          || label;
      }
      if (menu && (!count.test(t) || opener)) break;
    }
    if (!line) {
      records.push({i,ref,line:fallback||'',title:'',kind:'unclassified',count:0,menu:false,opener:false});
      continue;
    }
    // Restrict accessible badges to this one ID. A sibling's badge or the
    // availability of an entire offer must never open a session by inference.
    const hintAttrs = ['title','aria-label','alt','mattooltip','ng-reflect-message','data-original-title'];
    const hints = [card,...card.querySelectorAll(hintAttrs.map(a=>'['+a+']').join(','))]
      .filter(shown).flatMap(e=>hintAttrs.map(a=>norm(e.getAttribute(a))))
      .filter(t=>t.length<100 && !/\d/.test(t) &&
        /^(?:(?:cette |la )?session (?:est )?|(?:les )?inscriptions? (?:sont )?)?(?:non )?(?:ouvert|ferm[e])e?s?(?: (?:a l['’ ]|aux )inscriptions?)?[.!]?$/.test(t));
    if (hints.length) line += ' '+[...new Set(hints)].join(' ');
    if (opener && !ops(opener)) opener.setAttribute('data-ia-edof','expand-'+i);
    if (menu) menu.setAttribute('data-ia-edof','menu-'+i);
    const counter = count.exec(line);
    records.push({i, ref, line, title,
      kind:counter ? (counter[2].toLowerCase()==='action' ? 'offer' : 'action') : 'session',
      count:counter ? Number(counter[1]) : 0, menu:!!menu, opener:!!opener});
  }
  const pages = 'mat-paginator,ngb-pagination,p-pagination,p-paginator,mat-paginator-container,[aria-label*="pagination" i],[class*="paginat" i],[class*="pager" i]';
  const pager = [...document.querySelectorAll(pages)].filter(shown);
  const enabled = e => !e.closest('.disabled,[disabled],[aria-disabled="true"],[aria-current="page"]')
    && (!e.closest('a[href]') || e.closest('a[href]').href.startsWith(location.origin + '/espace-prive/'));
  const controls = getControls(document).filter(enabled);
  const nav = e => (!e.closest('form') || (e.closest(pages) && e.type!=='submit')) && !e.hasAttribute('data-ia-edof') && !ops(e);
  const captions = e => [e.getAttribute('aria-label'),e.title,e.innerText].map(norm);
  // Bind a nested 'more sessions' control only to the preceding action
  // inside the same card. It can never become the catalogue's next page.
  document.querySelectorAll('[data-ia-edof-more]').forEach(e=>e.removeAttribute('data-ia-edof-more'));
  const further = controls.filter(e => nav(e) && captions(e).some(s =>
    /^(?:(?:voir|afficher|charger|montrer) (?:les? )?(?:\d+ )?(?:plus de |davantage de |autres |toutes les )?sessions(?: suivantes| supplementaires)?|sessions suivantes|(?:voir|afficher|charger) (?:plus|la suite))(?:\s*\(\d+\))?$/.test(s)));
  for (const e of further) {
    // On the expanded EDOF card, the count moves below the sessions.
    // Its header can now look like a session due to the modification date.
    const action = e.closest('article.action.card');
    if (action) {
      const owner = hits.filter(h=>h.closest('article.action.card')===action && !h.closest('article.session'));
      if (owner.length===1 && !e.closest('article.session') &&
          (owner[0].compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING))
        e.setAttribute('data-ia-edof-more',owner[0].getAttribute('data-ia-edof-hit'));
      continue;
    }
    for(let p=e.parentElement;p && p!==document.body;p=p.parentElement) {
      const inside = records.filter(r=>p.contains(hits[r.i]));
      if(!inside.length || inside.every(r=>r.kind==='session')) continue;
      const owner = inside[0];
      if(['action','unclassified'].includes(owner.kind) && inside.slice(1).every(r=>r.kind==='session') &&
         (hits[owner.i].compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING))
        e.setAttribute('data-ia-edof-more',owner.i);
      break;
    }
  }
  const directed = controls.filter(e => nav(e) &&
    (captions(e).some(s=>/\b(?:page suivante|next page|resultats suivants|formations suivantes)\b|^suivante?$/.test(s))
     || e.matches('.mat-mdc-paginator-navigation-next,.mat-paginator-navigation-next,[rel="next"],.page-next,.pagination-next,.p-paginator-next,.fr-pagination__link--next')
     || e.closest('.page-next,.pagination-next,.next.page-item')
     || (e.closest(pages) && captions(e).some(s=>/^(?:>|›|→|chevron_right|keyboard_arrow_right|navigate_next|next)$/.test(s)))));
  const numbered = controls.filter(e => nav(e) && e.closest(pages) &&
    captions(e).some(s=>s===String(pageNumber+1) || s==='page '+(pageNumber+1)));
  const more = controls.filter(e => nav(e) && !e.hasAttribute('data-ia-edof-more') && hits.length &&
    (hits.at(-1).compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING) &&
    captions(e).some(s=>/^(?:voir|afficher|charger|montrer)\s+(?:les?\s+)?(?:\d+\s+)?(?:plus|davantage|la suite|(?:offres|formations|resultats) suivant(?:e)?s)(?: (?:de |d'|d’)?(?:formations|offres|resultats))?(?:\s*(?:\(\d+\)|\+|…|\.{3}))?$/.test(s)));
  let next = numbered.length===1 ? numbered : directed.length ? directed : more;
  if (next.length>1 && next.every(e=>e.closest(pages)) && next.every(e=>actionText(e)===actionText(next[0]))) next = [next[0]];
  if (hits.length) hits.at(-1).setAttribute('data-ia-edof-last','true');
  if (next.length===1) next[0].setAttribute('data-ia-edof','next');
  const selectors = [...document.querySelectorAll('select,mat-select,[role=combobox]')].filter(shown).filter(enabled).filter(e => {
    if(e.disabled || e.getAttribute('aria-disabled')==='true' || e.hasAttribute("data-ia-edof")) return false;
    const around = norm(e.parentElement?.parentElement?.innerText);
    if(!pager.some(p=>p.contains(e)) && !/(?:par page|afficher \d+ (?:offres|formations|resultats)|nombre de resultats)/.test(around)) return false;
    if(e.tagName!=='SELECT') return /^(?:5|10|20|25)$/.test(clean(e.innerText));
    const sizes = [...e.options].map(o=>Number(clean(o.text)));
    return sizes.includes(10) && sizes.some(v=>v>10 && v<=100) && sizes.every(Number.isFinite);
  });
  let size = null;
  if(selectors.length) {
    const sel = selectors[0];
    if(sel.tagName==='SELECT'){
      const eligible = [...sel.options].filter(o=>!o.disabled && +o.text<=100 && +o.text>Number(sel.selectedOptions[0]?.text));
      if(eligible.length) size = {native:true,value:eligible.sort((a,b)=>+b.text-+a.text)[0].value};
    } else size = {native:false};
    if(size) sel.setAttribute('data-ia-edof','size');
  }
  const total = norm(pageText).match(/\b(\d+)\s+(?:formations?|offres?)(?:\s+de formation)?\b(?!\s+par page)/);
  const range = norm(pageText).match(/\b(\d+)\s*[-–a]\s*(\d+)\s*(?:sur|of|\/)\s*(\d+)\b/);
  const alternate = norm(pageText).match(/\b(\d+)\s+resultats?\b(?!\s+par page)/);
  return {records, size, total: range ? +range[3] : total ? +total[1] : alternate ? +alternate[1] : null, ids:hits.length,
    controls:[records.filter(r=>r.opener).length, records.filter(r=>r.menu).length,
      (pageText.match(/\bID\s*:/ig)||[]).length, (pageText.match(/\b\d+\s+actions?\b/ig)||[]).length,
      (pageText.match(/\b\d+\s+sessions?\b/ig)||[]).length, !!dates.test(pageText)],
    markers:[/catalogue/i.test(pageText), /identifiant/i.test(pageText), /op.rations/i.test(pageText),
      count.test(pageText), /\bID\s*:/i.test(pageText), /(?:aucune formation|aucun r.sultat)/i.test(pageText)],
    pager:pager.length, next:next.length, navigationCounts:[directed.length,numbered.length,more.length,
      pager.length,controls.filter(e=>captions(e).some(s=>/suivant|voir plus|afficher plus|charger plus/.test(s))).length], ops:opLabels.length,
    busy:[...document.querySelectorAll('mat-spinner,mat-progress-spinner,[aria-busy=true]')].some(shown),
    empty:/aucune (?:formation|offre)|aucun (?:resultat|element)/.test(norm(pageText))};
}
