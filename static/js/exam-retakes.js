(() => {
  'use strict';
  const dialog = document.getElementById('retakeDialog'), open = document.getElementById('retakeOpen');
  if (!dialog || !open) return;
  const form = document.getElementById('retakeForm'), history = document.getElementById('retakeHistory');
  const feedback = document.getElementById('retakeFeedback'), days = document.getElementById('retakeDays');
  const field = name => form.elements.namedItem(name);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const euros = n => new Intl.NumberFormat('fr-FR', {style:'currency',currency:'EUR'}).format(n);
  let state = null, editing = null, busy = false, timer = null;
  const referencePrices = () => editing?.kind === field('kind').value ? editing.price_reference : state?.defaults.find(d=>d.kind===field('kind').value)?.prices;
  function say(message = '', error = false) {feedback.textContent = message;feedback.classList.toggle('error',error);}
  async function api(url, payload) {
    const response = await fetch(url, payload === undefined ? {headers:{Accept:'application/json'}} : {method:'POST',headers:{'Content-Type':'application/json',Accept:'application/json'},body:JSON.stringify({...payload,csrf:state.csrf})});
    const result = await response.json().catch(() => ({error:'Votre session a expiré. Rechargez la page.'}));
    if (!response.ok || !result.ok) throw new Error(result.error || 'Opération indisponible. Réessayez.');
    return result;
  }
  function calc() {
    const noDays = field('no_days').checked;
    document.getElementById('retakeDaysSection').hidden = noDays;
    field('exam_price').disabled = field('exam_offered').checked;
    field('exam_price').required = !field('exam_offered').checked;
    field('day_price').disabled = noDays || field('days_offered').checked;
    field('day_price').required = !field('day_price').disabled;
    days.querySelectorAll('input').forEach(input => {input.disabled = noDays;});
    const ref = referencePrices() || {};
    const amounts = (value, base, qty, offered) => {
      const unit = Math.max(0,Math.round(Number(value || 0)*100) || 0), reference = Math.max(0,Math.round(Number(base || 0)*100) || 0);
      const gross = Math.max(unit,reference)*qty, discount = offered ? 0 : Math.max(reference-unit,0)*qty;
      return {total:offered?0:unit*qty,gross,discount,gift:offered?gross:0,percent:reference&&qty?discount/(reference*qty)*100:0};
    };
    const exam = amounts(field('exam_price').value,ref.exam_price,1,field('exam_offered').checked);
    const training = amounts(field('day_price').value,ref.day_price,noDays?0:days.children.length,field('days_offered').checked);
    for (const [id,item] of [['retakeExamDiscount',exam],['retakeDayDiscount',training]]) {
      const el=document.getElementById(id);el.hidden=!item.discount;
      el.textContent=`Remise accordée : ${euros(item.discount/100)} (${new Intl.NumberFormat('fr-FR',{maximumFractionDigits:2}).format(item.percent)} %)${id==='retakeDayDiscount'?' sur l’ensemble des journées':''}.`;
    }
    const saving=document.getElementById('retakeSavings'), discount=exam.discount+training.discount, gift=exam.gift+training.gift;
    saving.hidden=!(discount||gift);
    saving.textContent=`Montant avant réductions : ${euros((exam.gross+training.gross)/100)}.`+(discount?` Remises commerciales : ${euros(discount/100)}.`:'')+(gift?` Prestations offertes : ${euros(gift/100)}.`:'');
    document.getElementById('retakeTotal').textContent = euros((exam.total+training.total)/100);
    document.getElementById('retakeFlow').textContent = exam.total+training.total > 0 ? 'Après signature : facture Qonto et lien de paiement par carte. Le règlement intégral confirme le rattrapage.' : 'Si tout est offert : aucune facture. Le rattrapage est confirmé dès la signature de la convention.';
  }
  function addDay(day = {}) {
    const row = document.createElement('div');row.className = 'retake-day';
    row.innerHTML = `<label>Date<input data-day="date" type="date" value="${esc(day.date)}" required></label><label>Début<input data-day="start" type="time" value="${esc(day.start || '09:00')}" required></label><label>Fin<input data-day="end" type="time" value="${esc(day.end || '17:00')}" required></label><button type="button" aria-label="Supprimer la journée">×</button><label class="retake-wide">Programme / module<input data-day="topic" maxlength="300" value="${esc(day.topic || 'Révision et préparation à l’examen')}"></label>`;
    row.querySelector('button').onclick = () => {row.remove();calc();}; days.append(row);calc();
  }
  function sessionDefaults() {
    const current = state.defaults.find(d => d.kind === field('kind').value);
    const chosen = current?.sessions.find(s => s.id === field('target_session').value);
    field('exam_date').value = chosen?.exam_date || '';
    const locationInput = field('location');
    const suggestedLocation = chosen?.location || state.location || '';
    if (!locationInput.value || locationInput.value === locationInput.dataset.suggestion) {
      locationInput.value = suggestedLocation;
    }
    locationInput.dataset.suggestion = suggestedLocation;
    days.replaceChildren();
    (chosen?.preparation_days?.length ? chosen.preparation_days : [{},{}]).forEach(addDay);
    calc();
  }
  function defaults() {
    const current = state.defaults.find(d => d.kind === field('kind').value);
    if (!current) return;
    form.querySelector('[data-retake-exam-label]').textContent = current.kind === 'VTC pratique'
      ? 'Date estimée de l’examen pratique' : 'Date de l’examen';
    field('target_session').innerHTML = '<option value="">Choisir une session d’accueil</option>' + current.sessions.map(s => `<option value="${esc(s.id)}">${esc(s.name)} · ${esc(s.date_label)}</option>`).join('');
    if (current.sessions.length) field('target_session').value = current.sessions[0].id;
    field('failed_exam_date').value = current.failed_exam_date || '';
    sessionDefaults();
    const prices = referencePrices() || current.prices;
    field('exam_price').value = prices.exam_price;field('day_price').value = prices.day_price;
    document.getElementById('retakeExamSource').textContent = prices.source + ' · ' + prices.exam_clause;
    document.getElementById('retakeDaySource').textContent = prices.source + ' · ' + prices.day_clause;
    document.getElementById('retakePriceNote').textContent = prices.note;
    calc();
  }
  function edit(record = null) {
    if (busy) return;
    editing = record;form.reset();days.replaceChildren();form.hidden = false;
    history.hidden = true;
    document.getElementById('retakeNew').hidden = true;
    document.getElementById('retakeSave').textContent = record ? 'Enregistrer et actualiser la convention' : 'Enregistrer et préparer la convention';
    document.getElementById('retakeCancelEdit').hidden = !state.records.length;
    say(record ? 'Modifiez les informations puis enregistrez pour actualiser le PDF de la convention.' : '');
    field('kind').innerHTML = state.defaults.map(d => `<option value="${esc(d.kind)}">${esc(d.label)}</option>`).join('');
    if (record) field('kind').value = record.kind;
    defaults();
    if (record) {
      if (![...field('target_session').options].some(o => o.value === record.target_session)) field('target_session').add(new Option(record.target_name,record.target_session));
      for (const key of ['target_session','exam_date','exam_time','location','exam_price','day_price','notes']) field(key).value = record[key] || '';
      if(record.failed_exam_date)field('failed_exam_date').value=record.failed_exam_date;
      field('failed_exam_details').value=record.failed_exam_details || '';
      for (const key of ['exam_offered','days_offered','no_days','convocation_manual']) field(key).checked = Boolean(record[key]);
      days.replaceChildren();
      record.days.forEach(addDay);
    }
    calc();
  }
  function showHistory() {
    form.hidden = true;editing = null;history.hidden = false;renderHistory();
  }
  function convocationControls(record) {
    if (!record.convocation_url) return '';
    const sent = Boolean(record.convocation_sent_at);
    let description = record.convocation_manual ? 'Envoi manuel après confirmation du rattrapage.' : 'L’envoi automatique aura lieu à la confirmation du rattrapage.';
    if (sent) {
      const date = new Intl.DateTimeFormat('fr-FR', {dateStyle:'short',timeStyle:'short',timeZone:'Europe/Paris'});
      description = `Envoyée le ${date.format(new Date(record.convocation_sent_at))} à ${record.convocation_recipient}.`;
      if (record.convocation_updated) description += ' La version enrichie est disponible en aperçu et prête à être renvoyée.';
    } else if (record.convocation_sendable && !record.convocation_requested) {
      description = 'Envoi manuel. La convocation est prête pour ' + record.convocation_recipient + '.';
    } else if (record.convocation_sendable) {
      description = record.error ? 'Envoi à vérifier. Consultez le détail du suivi.' : 'Envoi en attente pour ' + record.convocation_recipient + '.';
    } else if (record.status === 'confirmed') {
      description = 'Aucun envoi programmé.';
    }
    const button = record.convocation_sendable && !state.read_only
      ? `<button type="button" class="btn btn-primary" data-action="${sent?'resend-convocation':'send-convocation'}" data-id="${esc(record.id)}">${sent?'Renvoyer':'Envoyer'} la convocation</button>` : '';
    return `<section class="retake-invitation"><h4>Convocation à l’examen</h4><p>${esc(description)}</p>
      <div class="retake-links"><a class="btn btn-outline" target="_blank" rel="noopener" href="${esc(record.convocation_url)}">Prévisualiser la convocation</a>${button}</div></section>`;
  }
  function renderHistory() {
    history.innerHTML = state.records.map(r => `<article class="retake-record"><h3>${esc(r.kind)} · ${esc(r.exam_date_label)}</h3><span class="retake-status ${esc(r.status)}">${esc(r.label)}</span>${convocationControls(r)}<p>${esc(r.target_name)}<br>${esc(r.location)}<br><strong>${esc(r.total)} TTC</strong>${r.email_sent ? ' · Documents envoyés par e-mail' : ''}</p>${r.days.length ? '<p>'+r.days.map(d=>`${esc(d.date.split('-').reverse().join('/'))} · ${esc(d.start)}–${esc(d.end)} · ${esc(d.topic)}`).join('<br>')+'</p>' : '<p>Aucune journée de cours supplémentaire.</p>'}${r.failed_exam_date?'<p>Examen non réussi : '+esc(r.failed_exam_date_label)+'</p>':''}${r.has_discount?'<p class="retake-discount">Remises commerciales accordées : '+esc(r.financials.discount_cents)+'</p>':''}${r.needs_review?'<p class="retake-help">Complétez puis enregistrez la nouvelle convention pour ajouter le rappel de l’examen et le détail des remises.</p>':''}${r.error ? `<p class="retake-error" role="alert">${esc(r.error)}</p>` : ''}<div class="retake-links"><a class="btn btn-outline" target="_blank" rel="noopener" href="${esc(r.convention_url)}">Convention${r.signed_at?' signée':''}</a>${r.invoice_url ? `<a class="btn btn-outline" target="_blank" rel="noopener" href="${esc(r.invoice_url)}">Facture Qonto</a>`:''}${r.payment_url ? `<a class="btn btn-outline" target="_blank" rel="noopener" href="${esc(r.payment_url)}">Lien de paiement</a>`:''}${state.read_only?'':r.status==='draft'?`<button type="button" class="btn btn-outline" data-edit="${esc(r.id)}">Modifier</button><button type="button" class="btn btn-outline" data-action="regenerate" data-id="${esc(r.id)}">Actualiser la convention</button><button type="button" class="btn btn-primary" data-action="send" data-id="${esc(r.id)}">Envoyer en signature</button><button type="button" class="btn btn-outline" data-action="cancel" data-id="${esc(r.id)}">Annuler le brouillon</button>`:r.status!=='cancelled'?`<button type="button" class="btn btn-outline" data-action="refresh" data-id="${esc(r.id)}">Actualiser le suivi</button>`:''}</div></article>`).join('');
    document.getElementById('retakeNew').hidden = state.read_only || !state.records.length || !form.hidden;
  }
  async function load(initial = false) {
    const result = await api(dialog.dataset.api + (!initial && state ? '?status=1' : ''));
    state = {...state,...result};
    if (initial) {editing = null;history.hidden = false;form.hidden = state.records.length > 0 || state.read_only;}
    renderHistory();
    if (initial && !form.hidden) edit();
    clearTimeout(timer);
    const working = state.records.some(r=>['queued','signed','signing','payment'].includes(r.status)
      || (r.convocation_sendable && r.convocation_requested && !r.convocation_sent_at && !r.error));
    if (dialog.open && working) timer = setTimeout(()=>load().catch(e=>say(e.message,true)),5000);
  }
  open.onclick = async () => {dialog.showModal();say('Chargement du rattrapage…');try {await load(true);say();} catch(e){say(e.message,true);}};
  dialog.querySelector('[data-retake-close]').onclick = () => dialog.close();
  dialog.addEventListener('close',()=>clearTimeout(timer));
  form.addEventListener('input',calc);
  field('kind').addEventListener('change',defaults);
  field('target_session').addEventListener('change',sessionDefaults);
  field('no_days').addEventListener('change',()=>{if(!field('no_days').checked&&!days.children.length)addDay();calc();});
  document.getElementById('retakeAddDay').onclick = () => addDay();
  document.getElementById('retakeNew').onclick = () => edit();
  document.getElementById('retakeCancelEdit').onclick = () => {if(!busy){showHistory();say('Modifications annulées. La convention précédente est conservée.');}};
  form.onsubmit = async event => {
    event.preventDefault();if(busy)return;busy=true;
    const updating = Boolean(editing), saveButton = document.getElementById('retakeSave');
    saveButton.disabled = true;say(updating ? 'Actualisation de votre convention…' : 'Préparation de votre convention…');
    const payload={id:editing?.id,revision:editing?.revision};
    for(const key of ['kind','target_session','exam_date','exam_time','location','exam_price','day_price','notes','failed_exam_date','failed_exam_details'])payload[key]=field(key).value;
    for(const key of ['exam_offered','days_offered','no_days','convocation_manual'])payload[key]=field(key).checked;
    payload.days=[...days.children].map(row=>Object.fromEntries([...row.querySelectorAll('[data-day]')].map(input=>[input.dataset.day,input.value])));
    try{await api(dialog.dataset.api,payload);showHistory();await load();say(updating ? 'Convention actualisée. Le bouton « Convention » ouvre la nouvelle version.' : 'Convention préparée. Vous pouvez la consulter puis l’envoyer en signature.');}catch(e){say(e.message,true);}finally{busy=false;saveButton.disabled=false;}
  };
  history.onclick=async event=>{
    if (busy || !form.hidden) return;
    const editButton=event.target.closest('[data-edit]');if(editButton){edit(state.records.find(r=>r.id===editButton.dataset.edit));return;}
    const button=event.target.closest('[data-action]');if(!button||busy)return;
    const record=state.records.find(r=>r.id===button.dataset.id);
    const invitation = ['send-convocation','resend-convocation'].includes(button.dataset.action);
    if (button.dataset.action === 'resend-convocation' && !window.confirm('Renvoyer la convocation à ' + record.convocation_recipient + ' ?')) return;
    busy=true;button.disabled=true;
    const regenerating = button.dataset.action === 'regenerate';
    say(regenerating ? 'Actualisation de la convention avec les informations enregistrées…' : button.dataset.action==='send'?'Convention en cours de transmission pour signature…':'Mise à jour du suivi…');
    try{
      if(invitation) {
        const result = await api(`/api/rattrapages/${encodeURIComponent(record.id)}/${button.dataset.action}`,
          {generation:record.convocation_generation, sent_at:record.convocation_sent_at});
        await load();
        say(result.already_sent ? 'La convocation a déjà été envoyée.' : 'Demande enregistrée. La date d’envoi apparaîtra dès la prise en charge du courriel.');
        return;
      }
      if(regenerating) await api(dialog.dataset.api,{id:record.id,revision:record.revision,refresh_convention:true});
      else await api(`/api/rattrapages/${encodeURIComponent(record.id)}/${button.dataset.action}`,{revision:record.revision});
      showHistory();await load();
      say(regenerating ? 'Convention actualisée. Le bouton « Convention » ouvre la nouvelle version.' : button.dataset.action==='send'?'Transmission lancée. Le suivi se met à jour automatiquement.':'Demande enregistrée. Le suivi se met à jour automatiquement.');
    }catch(e){say(e.message,true);}finally{busy=false;button.disabled=false;}
  };
  if(location.hash==='#rattrapage')open.click();
})();
