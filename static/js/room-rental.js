(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const photos = Array.from(byId('photo-data').children, el => el.dataset);
  const gallery = byId('gallery');
  const hero = byId('hero-photo');
  let heroIndex = 0;
  let galleryIndex = 0;
  const wrapIndex = n => (n + photos.length) % photos.length;

  function heroSlide(index) {
    heroIndex = wrapIndex(index);
    const photo = photos[heroIndex];
    hero.srcset = `${photo.small} 820w, ${photo.src} ${photo.width}w`;
    hero.src = photo.src;
    hero.alt = photo.alt;
    byId('hero-count').textContent =
      `${String(heroIndex + 1).padStart(2, '0')} / ${String(photos.length).padStart(2, '0')}`;
  }
  document.querySelector('[data-hero-controls]').hidden = false;
  document.querySelector('[data-prev]').addEventListener('click', () => heroSlide(heroIndex - 1));
  document.querySelector('[data-next]').addEventListener('click', () => heroSlide(heroIndex + 1));

  function showPhoto(index) {
    galleryIndex = wrapIndex(index);
    const photo = photos[galleryIndex];
    byId('large-photo').src = photo.src;
    byId('large-photo').alt = photo.alt;
    byId('large-caption').textContent = `${galleryIndex + 1} / ${photos.length} · ${photo.title}`;
  }
  document.querySelectorAll('[data-open-photo]').forEach(link => link.addEventListener('click', event => {
    if (!gallery.showModal || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    showPhoto(Number(link.dataset.openPhoto));
    gallery.showModal();
    document.body.style.overflow = 'hidden';
  }));
  document.querySelector('[data-close]').addEventListener('click', () => gallery.close());
  document.querySelector('[data-gallery-prev]').addEventListener('click', () => showPhoto(galleryIndex -
  1));
  document.querySelector('[data-gallery-next]').addEventListener('click', () => showPhoto(galleryIndex +
  1));
  gallery.addEventListener('close', () => {
    document.body.style.overflow = '';
  });
  gallery.addEventListener('click', e => {
    if (e.target.classList.contains('viewer')) gallery.close();
  });
  gallery.addEventListener('keydown', e => {
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault();
      showPhoto(galleryIndex + (e.key === 'ArrowRight' ? 1 : -1));
    }
  });
  const form = byId('booking-form');
  if (!form) {
    document.querySelector('.receipt')?.focus();
    return;
  }
  const quote = byId('quote-form');
  // An ad click never enables measurement on its own. Only add the identifier to
  // the submitted form if the visitor checks the optional box on that form.
  const privacyOff = () => navigator.globalPrivacyControl || navigator.doNotTrack === '1';
  if (!privacyOff() && ['https://www.integraleconnect.com', 'https://integraleconnect.com'].includes(location.origin)) {
    const query = new URLSearchParams(location.search);
    const key = ['gclid', 'wbraid', 'gbraid'].find(k => /^[a-zA-Z0-9._~+/=-]{1,512}$/.test(query.get(k) || ''));
    if (key) {
      for (const panel of [form, quote]) {
        const label = panel?.querySelector('.ads-choice');
        if (!label) continue;
        label.hidden = false;
        panel.addEventListener('formdata', e => {
          if (e.formData.get('ads_consent') !== 'yes' || privacyOff()) return;
          e.formData.set('ads_key', key);
          e.formData.set('ads_click', query.get(key));
        });
      }
    }
  }
  quote?.addEventListener('submit', () => { quote.querySelector('button[type="submit"]').disabled = true; });
  window.addEventListener('pageshow', () => {
    if (quote) quote.querySelector('button[type="submit"]').disabled = false;
  });
  const calendar = byId('calendar');
  const fields = byId('day-fields');
  const {
    first,
    start,
    last,
    today,
    end,
    url
  } = calendar.dataset;
  const selection = new Set(Array.from(fields.querySelectorAll('input'), el => el.value));
  const knownAvailability = new Map();
  const returnedDate = form.elements.first.value;
  if (!selection.size && returnedDate) selection.add(returnedDate);
  const initial = [...selection].sort()[0]?.slice(0, 7);
  let month = initial && first <= initial && initial <= last ? initial : start;
  let data = null;
  let failed = false;
  let loading = false;
  let requestNumber = 0;
  const pricing = JSON.parse(form.dataset.pricing);
  const catering = Array.from(form.querySelectorAll('input[name="catering"]'));
  function updateCatering() {
    const eligible = Number(form.elements.people.value) >= Number(form.dataset.cateringMinimum);
    for (const option of catering) {
      option.disabled = !eligible;
      if (!eligible) option.checked = false;
    }
  }
  form.elements.people.addEventListener('input', updateCatering);
  updateCatering();

  function showPrice(slot) {
    const count = selection.size;
    byId('price-summary').hidden = !count;
    if (!count) return;
    const rate = pricing.cents[slot === 'day' ? 'day' : 'half'];
    const units = count * pricing.halfDays[slot];
    let discount = 0;
    for (const [days, percent] of pricing.discounts) {
      if (units >= days * 2) discount = percent;
    }
    const total = Math.round(rate * count * (100 - discount) / 100);
    const amount = new Intl.NumberFormat('fr-FR', {
      minimumFractionDigits: total % 100 ? 2 : 0,
      maximumFractionDigits: 2
    });
    const duration = slot === 'day' ? 'journée' : 'demi-journée';
    const detail = [`${count} ${duration}${count > 1 ? 's' : ''}`];
    if (discount) detail.push(`remise de ${discount} % incluse`);
    detail.push('hors restauration');
    byId('rent-total').textContent = amount.format(total / 100) + ' € HT';
    byId('rent-detail').textContent = detail.join(' · ');
  }
  const statusLabels = {
    free: 'disponible',
    busy: 'occupé',
    unknown: 'disponibilité à vérifier',
    past: 'hors période'
  };
  const weekDate = new Intl.DateTimeFormat('fr-FR', {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC'
  });
  const quickDate = new Intl.DateTimeFormat('fr-FR', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC'
  });
  const monthLabel = new Intl.DateTimeFormat('fr-FR', {
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC'
  });
  const dateFor = key => new Date(key + 'T12:00:00Z');

  function pick(key) {
    if (selection.has(key)) selection.delete(key);
    else selection.add(key);
    draw();
    document.querySelector(`.cal-day[data-date="${key}"]`)?.focus({
      preventScroll: true
    });
  }

  function draw() {
    const slot = form.elements.slot.value;
    const firstDate = dateFor(month + '-01');
    const year = firstDate.getUTCFullYear(),
      idx = firstDate.getUTCMonth();
    const count = new Date(Date.UTC(year, idx + 1, 0)).getUTCDate();
    const grid = byId('cal-days');
    grid.replaceChildren();
    grid.setAttribute('aria-busy', String(loading));
    byId('month-name').textContent = monthLabel.format(firstDate);
    byId('month-prev').disabled = month <= first;
    byId('month-next').disabled = month >= last;
    byId('slot-hours').textContent = form.querySelector('[name="slot"]:checked').dataset.hours + ' · heure de Paris';
    showPrice(slot);
    for (let i = 0; i < (firstDate.getUTCDay() + 6) % 7; i++) grid.append(document.createElement('span'));
    let unknown = false;
    for (let d = 1; d <= count; d++) {
      const key = `${month}-${String(d).padStart(2,'0')}`;
      const state = key < today || key > end ? 'past' : data?.[key]?.[slot] || 'unknown';
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'cal-day';
      button.dataset.state = state;
      button.dataset.date = key;
      button.textContent = String(d);
      button.disabled = loading || state === 'past' || (state === 'busy' && !selection.has(key));
      button.setAttribute('aria-label', `${weekDate.format(dateFor(key))}, ${statusLabels[state]}`);
      button.setAttribute('aria-pressed', String(selection.has(key)));
      button.addEventListener('click', () => pick(key));
      grid.append(button);
      if (state === 'unknown') unknown = true;
    }
    fields.replaceChildren();
    const chips = byId('selected-days');
    chips.replaceChildren();
    for (const key of [...selection].sort()) {
      const input = document.createElement('input');
      input.type = 'hidden';
      input.name = 'days';
      input.value = key;
      fields.append(input);
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.textContent = quickDate.format(dateFor(key)) + ' ×';
      chip.setAttribute('aria-label', 'Retirer le ' + weekDate.format(dateFor(key)));
      chip.addEventListener('click', () => pick(key));
      chips.append(chip);
    }
    const message = loading ? 'Chargement des disponibilités…' : failed || unknown ?
      'Les créneaux à vérifier peuvent être demandés. Notre équipe vérifiera leur disponibilité.' :
      'Sélectionnez une ou plusieurs dates, même non consécutives.';
    byId('cal-notice').textContent = message;
    byId('retry-calendar').hidden = loading || (!failed && !unknown);
  }
  async function loadMonth() {
    const number = ++requestNumber;
    loading = true;
    failed = false;
    data = null;
    draw();
    try {
      const reply = await fetch(`${url}?mois=${encodeURIComponent(month)}`, {
        headers: {
          Accept: 'application/json'
        },
        cache: 'no-store'
      });
      if (!reply.ok) throw Error();
      const result = await reply.json();
      if (!result.days) throw Error();
      if (number === requestNumber) {
        data = result.days;
        for (const [date, availability] of Object.entries(data)) knownAvailability.set(date, availability);
      }
    } catch {
      if (number === requestNumber) failed = true;
    } finally {
      if (number === requestNumber) {
        loading = false;
        draw();
      }
    }
  }

  function navigate(delta) {
    const d = dateFor(month + '-01');
    d.setUTCMonth(d.getUTCMonth() + delta);
    const key = d.toISOString().slice(0, 7);
    if (key < first || key > last) return;
    month = key;
    loadMonth();
  }
  byId('retry-calendar').addEventListener('click', loadMonth);
  byId('month-prev').addEventListener('click', () => navigate(-1));
  byId('month-next').addEventListener('click', () => navigate(1));
  form.querySelectorAll('[name="slot"]').forEach(el => el.addEventListener('change', () => {
    const invalid = [...selection].filter(d => knownAvailability.get(d)?.[el.value] === 'busy');
    invalid.forEach(d => selection.delete(d));
    draw();
    if (invalid.length) byId('cal-notice').textContent =
      'Les dates occupées sur ce créneau ont été retirées. Vérifiez votre sélection.';
  }));
  byId('fallback-dates').querySelectorAll('input').forEach(el => {
    el.required = false;
    el.disabled = true;
  });
  byId('fallback-dates').hidden = true;
  calendar.hidden = false;
  form.addEventListener('submit', event => {
    if (!selection.size) {
      event.preventDefault();
      byId('cal-notice').textContent = 'Sélectionnez au moins une date pour envoyer votre demande.';
      byId('cal-days').querySelector('button:not(:disabled)')?.focus();
      return;
    }
    form.querySelector('[type="submit"]').disabled = true;
  });
  window.addEventListener('pageshow', () => {
    form.querySelector('[type="submit"]').disabled = false;
  });
  // Fetch only when the calendar is approached so the first photo stays the loading priority.
  if ('IntersectionObserver' in window) {
    const observer = new IntersectionObserver(entries => {
      if (entries.some(e => e.isIntersecting)) {
        observer.disconnect();
        loadMonth();
      }
    }, {
      rootMargin: '700px'
    });
    observer.observe(calendar);
  } else loadMonth();
  document.querySelector('.form-error')?.focus();
})();
