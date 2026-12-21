// Loaded only for the first confirmation page of a saved, opted-in room enquiry.
(() => {
  'use strict';
  const node = document.getElementById('room-receipt');
  if (!node) return;
  const {key, click, order} = node.dataset;
  node.remove();
  if (!['https://www.integraleconnect.com', 'https://integraleconnect.com'].includes(location.origin)
      || window.top !== window.self || !document.querySelector('.receipt')
      || navigator.globalPrivacyControl || navigator.doNotTrack === '1'
      || !['gclid', 'gbraid', 'wbraid'].includes(key) || !/^[a-zA-Z0-9._~+/=-]{1,512}$/.test(click || '')
      || !/^[a-f0-9]{32}$/.test(order || '')) return;

  // Share the existing Form_Submit goal with the school. Campaign reports
  // distinguish room enquiries. Never count them as a purchase or a CRM sale.
  const destination = 'AW-630477929';
  const data = window.dataLayer = window.dataLayer || [];
  function gtag() { data.push(arguments); }
  const safe = new URL('/34poissonniere', location.origin);
  safe.searchParams.set(key, click);
  // The conversion linker also reads the current address. Expose only this
  // click while the tag is firing. Do not add a visit or reload the receipt.
  const tagged = safe.href + '#reservation';
  const clean = () => {
    if (location.href === tagged) history.replaceState(history.state, '', '/34poissonniere#reservation');
  };
  try { history.replaceState(history.state, '', tagged); } catch { /* use page_location below */ }
  window.addEventListener('pagehide', clean, {once: true});
  setTimeout(clean, 4000);
  const page = {page_location: safe.href, page_referrer: '', allow_enhanced_conversions: false,
    allow_ad_personalization_signals: false, user_data: {}};
  gtag('consent', 'default', {ad_storage: 'denied', ad_user_data: 'denied',
    analytics_storage: 'denied', ad_personalization: 'denied'});
  gtag('consent', 'update', {ad_storage: 'granted', ad_user_data: 'granted'});
  gtag('js', new Date());
  gtag('config', destination, {...page, send_page_view: false, cookie_expires: 0});
  gtag('event', 'conversion', {...page, send_to: destination + '/47P6CP7Mwc4bEOmo0awC',
    transaction_id: 'p34-' + order, event_callback: clean, event_timeout: 3500});
  const tag = document.createElement('script');
  tag.async = true;
  tag.referrerPolicy = 'no-referrer';
  tag.addEventListener('error', clean, {once: true});
  tag.src = 'https://www.googletagmanager.com/gtag/js?id=' + destination;
  document.head.appendChild(tag);
})();
