/* Determine the current state from the inverse operation offered for one
   verified session. Never select an option or inspect another card's menu. */
({number, ref, overlay}) => {
  const clean = s => (s || '').normalize('NFD').replace(/[\u0300-\u036f]/g,'')
    .toLowerCase().replace(/[^a-z0-9]+/g,' ').trim();
  const hit = document.querySelector('[data-ia-edof-hit="'+number+'"]');
  const menu = document.querySelector('[data-ia-edof="menu-'+number+'"]');
  const visible = e => e && e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden'
    && !e.closest('[inert],[hidden],[aria-hidden=true],[disabled],:disabled,.disabled,[aria-disabled=true]');
  if (!hit || !visible(menu) || !visible(hit)) return null;
  const id = /\b(?:id|identifiant(?: interne)?)\s*:\s*([^\s|•]+)/i.exec(hit.innerText);
  if (!id || id[1] !== ref) return null;
  // EDOF renders the options of *every* session at once, including the
  // collapsed dropdowns. Use the owning session, never the surrounding
  // action or a sibling's registration command.
  const session = hit.closest('article.session.card');
  if (session && (menu.closest('article.session.card') !== session ||
      session.querySelectorAll('[data-ia-edof-hit]').length !== 1)) return null;
  let card = session;
  for (let p = hit; !session && p && p !== document.body; p = p.parentElement) {
    if (p.querySelectorAll('[data-ia-edof-hit]').length > 1) break;
    if (p.contains(menu)) card = p;
  }
  if (!card || ![menu.innerText,menu.title,menu.getAttribute('aria-label')].some(s =>
      /^operations?(?: arrow drop down| expand more| keyboard arrow down)?$/.test(clean(s)))) return null;
  if (menu.closest('a[href]:not([href="#"]),[type=submit],form button:not([type=button])')) return null;
  const controls = 'button,a,[role=menuitem],[role=option],mat-option,li,.dropdown-item,[mat-menu-item]';
  const actions = [];
  for (const e of (session || document).querySelectorAll(controls)) {
    if (!visible(e) || e.contains(menu) || e === menu || e.innerText?.length > 150) continue;
    if (session && (e.closest('article.session.card') !== session ||
        !e.matches('.dropdown__list a.dropdown__list__item, [role=menuitem], [role=option], button'))) continue;
    const text = clean(e.innerText || e.getAttribute('aria-label') || e.title);
    const match = /^(?:lock open |lock |event available |event busy |visibility off |visibility )?(ouvrir|fermer) (?:(?:la |cette )?session )?(?:a l |aux |les |l )inscriptions?$/.exec(text);
    if (!match) continue;
    const linked = [menu.getAttribute('aria-controls'), menu.getAttribute('aria-owns')]
      .some(id => id && document.getElementById(id)?.contains(e));
    const floating = e.closest('[role=menu],[role=listbox],.cdk-overlay-pane,.dropdown-menu,mat-menu-content');
    // Without an explicit ARIA owner accept only a newly revealed overlay,
    // with no other session, while this menu remains open.
    const local = card.contains(e) || linked || (overlay && floating &&
      !floating.querySelector('[data-ia-edof-hit]') && menu.getAttribute('aria-expanded') !== 'false'
      && !menu.getAttribute('aria-controls') && !menu.getAttribute('aria-owns'));
    actions.push({e, local, registration:match[1] === 'fermer' ? 'open' : 'closed'});
  }
  const unique = actions.filter(a => !actions.some(b => a !== b && a.e.contains(b.e)));
  if (unique.length === 0) return 'empty';
  if (unique.length !== 1 || !unique[0].local) return 'ambiguous';
  return unique[0].registration;
}
