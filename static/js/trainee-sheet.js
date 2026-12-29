const sheetContext = JSON.parse(document.getElementById("traineeSheetContext").textContent);
const rosterReturnLink = document.querySelector("[data-return-to-roster]");
if (rosterReturnLink && document.referrer) {
  const previous = new URL(document.referrer);
  if (previous.origin === location.origin &&
      [rosterReturnLink.pathname, rosterReturnLink.dataset.allVtc].includes(previous.pathname)) {
    rosterReturnLink.href = previous.pathname + previous.search;
  }
}
const vaeResetDossierForm = document.getElementById("vaeResetDossierForm");
const vaeResetConfirmModal = document.getElementById("vaeResetConfirmModal");
const vaeResetConfirmYes = document.getElementById("vaeResetConfirmYes");
const vaeResetConfirmNo = document.getElementById("vaeResetConfirmNo");
let vaeResetConfirmed = false;

if(vaeResetDossierForm){
  vaeResetDossierForm.addEventListener("submit", (event)=>{
    if(vaeResetConfirmed) return;
    event.preventDefault();
    if(!vaeResetConfirmModal || !vaeResetConfirmYes || !vaeResetConfirmNo){
      if(window.confirm("Confirmez-vous la réinitialisation du livret 1 ? Tout le contenu du dossier de faisabilité VAE et les justificatifs seront supprimés.")){
        vaeResetConfirmed = true;
        vaeResetDossierForm.submit();
      }
      return;
    }
    openModal("vaeResetConfirmModal");
    vaeResetConfirmYes.focus();
  });
}

if(vaeResetConfirmNo){
  vaeResetConfirmNo.addEventListener("click", ()=>{
    closeModal("vaeResetConfirmModal");
  });
}

if(vaeResetConfirmYes && vaeResetDossierForm){
  vaeResetConfirmYes.addEventListener("click", ()=>{
    vaeResetConfirmed = true;
    vaeResetConfirmYes.disabled = true;
    vaeResetConfirmYes.textContent = "Réinitialisation…";
    vaeResetDossierForm.submit();
  });
}

const yousignSignatureProgress = document.getElementById("yousignSignatureProgress");
window.showConventionTransmissionProgress = function(){
  if(!yousignSignatureProgress) return;
  yousignSignatureProgress.classList.add("is-visible");
  yousignSignatureProgress.setAttribute("aria-hidden", "false");
  document.body.classList.add("yousign-sync-is-running");
};
window.hideConventionTransmissionProgress = function(){
  if(!yousignSignatureProgress) return;
  yousignSignatureProgress.classList.remove("is-visible");
  yousignSignatureProgress.setAttribute("aria-hidden", "true");
  document.body.classList.remove("yousign-sync-is-running");
};


document.addEventListener("submit", async (event)=>{
  const form = event.target.closest('form[data-convention-preview-required="true"]');
  if(!form || form.dataset.conventionPreviewConfirmed === "1") return;
  event.preventDefault();
  event.stopImmediatePropagation();
  const previewUrl = form.dataset.conventionPreviewUrl || "";
  if(previewUrl){ await window.openConventionPreview?.(previewUrl); }
  const message = "La prévisualisation est fermée. Confirmer l’envoi Yousign maintenant ?";
  const ok = window.AppModal
    ? await window.AppModal.confirm({type:"info", title:"Vérifier la convention avant envoi", message, primaryText:"Envoyer maintenant", secondaryText:"Annuler", tertiaryText:"Envoyer plus tard"})
    : window.confirm(message);
  if(ok){
    form.dataset.conventionPreviewConfirmed = "1";
    form.requestSubmit ? form.requestSubmit() : form.submit();
  }
}, true);

document.addEventListener("submit", async (event)=>{
  const form = event.target.closest('form[data-yousign-force-new="true"]');
  if(!form || form.dataset.yousignRegenerateConfirmed === "1") return;
  event.preventDefault();
  event.stopImmediatePropagation();
  const signed = form.dataset.conventionSigned === "1";
  const message = signed
    ? "Créer une nouvelle demande de signature ? La convention déjà signée sera archivée."
    : "Annuler la demande de signature actuelle et envoyer une nouvelle convention au stagiaire ?";
  const ok = window.AppModal
    ? await window.AppModal.confirm({type:"warning", title:signed ? "Nouvelle version de la convention" : "Annuler et régénérer la convention", message, primaryText:signed ? "Créer une nouvelle version" : "Annuler et régénérer", secondaryText:"Conserver"})
    : window.confirm(message);
  if(ok){
    form.dataset.yousignRegenerateConfirmed = "1";
    form.requestSubmit ? form.requestSubmit() : form.submit();
  }
}, true);

const conventionCancelButtons = document.querySelectorAll("[data-cancel-convention]");
conventionCancelButtons.forEach(button => {
  button.addEventListener("click", async event => {
    event.preventDefault();
    event.stopPropagation();
    const message = "Le lien de signature sera désactivé. Vous pourrez ensuite préparer et envoyer une nouvelle convention.";
    const confirmed = window.AppModal
      ? await window.AppModal.confirm({type: "warning", title: "Annuler la demande de signature ?",
          message, primaryText: "Confirmer l’annulation", secondaryText: "Conserver la demande"})
      : window.confirm(message);
    if (!confirmed) return;
    conventionCancelButtons.forEach(control => { control.disabled = true; });
    const feedback = button.nextElementSibling;
    feedback.classList.remove("is-error");
    feedback.textContent = "Annulation en cours…";
    try {
      const response = await fetch(button.dataset.cancelConvention, {
        method: "POST",
        headers: {"Content-Type": "application/json", "Accept": "application/json"},
        body: JSON.stringify({request_id: button.dataset.requestId}),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.ok) throw new Error(result.error || "L’annulation n’a pas pu être confirmée.");
      window.location.reload();
    } catch (error) {
      feedback.classList.add("is-error");
      feedback.textContent = error.message || "Connexion interrompue. Réessayez dans quelques instants.";
      conventionCancelButtons.forEach(control => { control.disabled = false; });
    }
  });
});

document.querySelectorAll(".automation-loading-form").forEach((form)=>{
  form.addEventListener("submit", async (event)=>{
    const btn = form.querySelector("button");
    const isConventionTransmission = form.dataset.conventionTransmissionForm === "true" || /\/convention\/(?:yousign|signature\/create)(?:$|[?#])/.test(form.action || "");
    if(isConventionTransmission){
      event.preventDefault();
      const conventionPayload = await requestVaeConventionTransmission();
      if(!conventionPayload) return;
      if(conventionPayload.company_convention_url){ window.location.href = conventionPayload.company_convention_url; return; }
      if(conventionPayload.send_convention === false){
        try{ await saveVaeConventionFinancing(conventionPayload); }catch(error){ alert(error.message || "Impossible de sauvegarder les montants de financement."); }
        return;
      }
      if(btn){ btn.disabled = true; btn.setAttribute("aria-busy", "true"); btn.dataset.originalText = btn.textContent; btn.textContent = "Transmission…"; }
      const sent = await sendVaeConventionSignature(conventionPayload, {forceNew: form.dataset.yousignForceNew === "true"});
      if(!sent && btn){ btn.disabled = false; btn.removeAttribute("aria-busy"); btn.textContent = btn.dataset.originalText || "Réessayer"; }
      return;
    }
    if(form.hasAttribute("data-convocation-generate")){
      event.preventDefault();
      if(!btn || btn.disabled) return;
      const original = btn.textContent;
      btn.disabled = true;
      btn.setAttribute("aria-busy", "true");
      btn.textContent = "Demande en cours…";
      try{
        const job = await window.convocationJobs.submit(form.action);
        await window.convocationJobs.wait(job, status => {
          btn.textContent = status === "running" ? "Génération en cours…" : "Génération en attente…";
        });
        window.location.reload();
      }catch(error){
        alert(error.message || "Génération impossible.");
        btn.disabled = false;
        btn.removeAttribute("aria-busy");
        btn.textContent = original;
      }
      return;
    }
    if(btn){ btn.disabled = true; btn.setAttribute("aria-busy", "true"); btn.dataset.originalText = btn.textContent; btn.textContent = "Traitement…"; }
    if(form.action.includes("/automation/")){
      event.preventDefault();
      try{
        const response = await fetch(form.action, {method: "POST", headers: {"X-Requested-With": "fetch"}});
        const result = await response.json().catch(()=>({ok:false,error:"Réponse serveur invalide."}));
        if(!response.ok || !result.ok) throw new Error(result.error || "Action impossible.");
        window.location.reload();
      }catch(error){
        if(isConventionTransmission && typeof window.hideConventionTransmissionProgress === "function"){
          window.hideConventionTransmissionProgress();
        }
        alert(error.message || "Action impossible.");
        if(btn){ btn.disabled = false; btn.removeAttribute("aria-busy"); btn.textContent = btn.dataset.originalText || "Réessayer"; }
      }
    }
  });
});
const btnAutomationSendEntryAttestation = document.getElementById("btnAutomationSendEntryAttestation");
if(btnAutomationSendEntryAttestation){
  btnAutomationSendEntryAttestation.addEventListener("click", async ()=>{
    if(btnAutomationSendEntryAttestation.disabled) return;
    const original = btnAutomationSendEntryAttestation.textContent;
    btnAutomationSendEntryAttestation.disabled = true;
    btnAutomationSendEntryAttestation.setAttribute("aria-busy", "true");
    btnAutomationSendEntryAttestation.textContent = "Envoi…";
    try{
      const response = await fetch(sheetContext.entryAttestationUrl, {method:"POST", headers:{"Content-Type":"application/json"}});
      const result = await response.json().catch(()=>({ok:false,error:"Réponse serveur invalide."}));
      if(!response.ok || !result.ok) throw new Error(result.error || "Erreur lors de l’envoi de l’attestation d’entrée.");
      window.location.reload();
    }catch(error){
      alert(error.message || "Erreur lors de l’envoi de l’attestation d’entrée.");
      btnAutomationSendEntryAttestation.disabled = false;
      btnAutomationSendEntryAttestation.removeAttribute("aria-busy");
      btnAutomationSendEntryAttestation.textContent = original;
    }
  });
}
const btnAutomationSendEndAttestation = document.getElementById("btnAutomationSendEndAttestation");
if(btnAutomationSendEndAttestation){
  btnAutomationSendEndAttestation.addEventListener("click", async ()=>{
    if(btnAutomationSendEndAttestation.disabled) return;
    const original = btnAutomationSendEndAttestation.textContent;
    btnAutomationSendEndAttestation.disabled = true;
    btnAutomationSendEndAttestation.setAttribute("aria-busy", "true");
    btnAutomationSendEndAttestation.textContent = "Envoi…";
    try{
      const response = await fetch(sheetContext.endAttestationUrl, {method:"POST", headers:{"Content-Type":"application/json"}});
      const result = await response.json().catch(()=>({ok:false,error:"Réponse serveur invalide."}));
      if(!response.ok || !result.ok) throw new Error(result.error || "Erreur lors de l’envoi de l’attestation de fin.");
      window.location.reload();
    }catch(error){
      alert(error.message || "Erreur lors de l’envoi de l’attestation de fin.");
      btnAutomationSendEndAttestation.disabled = false;
      btnAutomationSendEndAttestation.removeAttribute("aria-busy");
      btnAutomationSendEndAttestation.textContent = original;
    }
  });
}

const btnAutomationSendConvocation = document.getElementById("btnAutomationSendConvocation");
if(btnAutomationSendConvocation){
  btnAutomationSendConvocation.addEventListener("click", async ()=>{
    if(btnAutomationSendConvocation.disabled) return;
    const original = btnAutomationSendConvocation.textContent;
    btnAutomationSendConvocation.disabled = true;
    btnAutomationSendConvocation.setAttribute("aria-busy", "true");
    btnAutomationSendConvocation.textContent = "Envoi…";
    try{
      const job = await window.convocationJobs.submit(sheetContext.convocationUrl);
      await window.convocationJobs.wait(job, status => {
        btnAutomationSendConvocation.textContent = status === "running" ? "Envoi en cours…" : "Envoi en attente…";
      });
      window.location.reload();
    }catch(error){
      alert(error.message || "Erreur lors de l’envoi de la convocation.");
      btnAutomationSendConvocation.disabled = false;
      btnAutomationSendConvocation.removeAttribute("aria-busy");
      btnAutomationSendConvocation.textContent = original;
    }
  });
}

  // =========================
// Financement details autosave + totals
// =========================
const financementDetails = document.getElementById("financementDetails");
if(financementDetails){
  const cpfAmount = document.getElementById("cpfAmount");
  const personalAmount = document.getElementById("personalAmount");
  const otherAmount = document.getElementById("otherAmount");
  const trainingPrice = document.getElementById("trainingPrice");
  const cashPaymentEnabled = document.getElementById("cashPaymentEnabled");
  const cashPaymentAmount = document.getElementById("cashPaymentAmount");
  const cashPaymentAmountWrap = document.getElementById("cashPaymentAmountWrap");
  const cashPaymentSettled = document.getElementById("cashPaymentSettled");
  const cashPaymentSettlementDetails = document.getElementById("cashPaymentSettlementDetails");
  const cashPaymentSettledDate = document.getElementById("cashPaymentSettledDate");
  const cashPaymentSettledComment = document.getElementById("cashPaymentSettledComment");
  const excludeFromSalesTracking = document.getElementById("excludeFromSalesTracking");
  const salesTrackingAmount = document.getElementById("salesTrackingAmount");
  const cashPaymentHint = document.getElementById("cashPaymentHint");
  const cashPaymentInstallmentsList = document.getElementById("cashPaymentInstallmentsList");
  const cashPaymentAddInstallmentBtn = document.getElementById("cashPaymentAddInstallmentBtn");
  const rawCashPaymentInstallments = sheetContext.cashInstallments;
  const initialCashPaymentInstallments = Array.isArray(rawCashPaymentInstallments)
    ? rawCashPaymentInstallments
    : [];
  const totalLine = document.getElementById("paymentTotalLine");
  const diffLine = document.getElementById("paymentDiffLine");
  const isReadOnly = financementDetails.getAttribute("data-read-only") === "1";

  const debounceMap = {};

  const parseAmount = (value) => {
    const normalized = (value || "").toString().replace(",", ".").trim();
    const n = parseFloat(normalized);
    return Number.isNaN(n) ? 0 : n;
  };
  let cashPaymentInstallments = initialCashPaymentInstallments.map((item)=>({
    amount: parseAmount(item?.amount),
    date: (item?.date || "").toString().trim(),
  }));

  const formatEuros = (value) => {
    const rounded = Math.round(value * 100) / 100;
    return rounded.toLocaleString("fr-FR", {
      minimumFractionDigits: rounded % 1 === 0 ? 0 : 2,
      maximumFractionDigits: 2,
    });
  };

  const computeDefaultPrice = () => {
    const dataDefault = parseAmount(financementDetails.getAttribute("data-default-price"));
    if (dataDefault > 0) return dataDefault;
    return 0;
  };

  const renderTotals = () => {
    if(!totalLine) return;
    const cpfVal = parseAmount(cpfAmount?.value);
    const personalVal = parseAmount(personalAmount?.value);
    const otherVal = parseAmount(otherAmount?.value);
    const total = cpfVal + personalVal + otherVal;

    const priceRaw = parseAmount(trainingPrice?.value);
    const price = trainingPrice?.value?.trim() ? priceRaw : computeDefaultPrice();

    totalLine.textContent = `TOTAL (calcul automatique) : ${formatEuros(total)} € / ${formatEuros(price)} € (prix de la formation).`;

    if(diffLine){
      const diff = price - total;
      diffLine.textContent = `Différence de : ${formatEuros(diff)} €`;
      diffLine.style.color = diff === 0 ? "#16a34a" : "#dc2626";
      diffLine.style.fontWeight = "700";
    }
  };

  const setupAutosave = (input, field) => {
    if(!input || isReadOnly) return;
    input.addEventListener("input", ()=>{
      renderTotals();
      if(debounceMap[field]) clearTimeout(debounceMap[field]);
      debounceMap[field] = setTimeout(async ()=>{
        try{
          await updateTrainee({ [field]: input.value });
          window.dispatchEvent(new CustomEvent("qonto-billing-refresh", { detail: { field } }));
        }catch(e){
          console.error("Erreur sauvegarde financement", field);
        }
      }, 450);
    });
  };

  setupAutosave(cpfAmount, "cpf_amount");
  setupAutosave(personalAmount, "personal_amount");
  setupAutosave(otherAmount, "other_amount");
  setupAutosave(trainingPrice, "training_price");
  setupAutosave(cashPaymentAmount, "cash_payment_amount");
  setupAutosave(cashPaymentSettledDate, "cash_payment_settled_date");
  setupAutosave(cashPaymentSettledComment, "cash_payment_settled_comment");
  setupAutosave(salesTrackingAmount, "sales_tracking_amount");

  if(excludeFromSalesTracking && !isReadOnly){
    excludeFromSalesTracking.addEventListener("change", async ()=>{
      try{
        await updateTrainee({ exclude_from_sales_tracking: excludeFromSalesTracking.checked });
      }catch(e){
        console.error("Erreur sauvegarde exclusion suivi des ventes");
      }
    });
  }

  const getCashInstallmentsTotal = () => {
    return cashPaymentInstallments.reduce((sum, item)=> sum + parseAmount(item?.amount), 0);
  };
  window.getFinanceCashInstallmentsTotal = getCashInstallmentsTotal;
  window.getFinanceCashInstallments = () => cashPaymentInstallments.map(item => ({...item}));

  const collectCashInstallmentsPayload = () => {
    return cashPaymentInstallments
      .map((item)=>({
        amount: Math.round(parseAmount(item?.amount) * 100) / 100,
        date: (item?.date || "").trim(),
      }))
      .filter((item)=> item.amount > 0 || item.date);
  };

  const syncCashSettledFromInstallments = async () => {
    if(!cashPaymentEnabled?.checked || !cashPaymentSettled || !cashPaymentAmount) return;
    const targetAmount = parseAmount(cashPaymentAmount.value);
    const paidAmount = getCashInstallmentsTotal();
    const isSettledFromInstallments = targetAmount > 0 && Math.abs(paidAmount - targetAmount) < 0.01;
    const settledChanged = cashPaymentSettled.checked !== isSettledFromInstallments;
    cashPaymentSettled.checked = isSettledFromInstallments;
    if(cashPaymentSettledDate && isSettledFromInstallments){
      const latestDate = cashPaymentInstallments
        .map((item)=> (item?.date || "").trim())
        .filter(Boolean)
        .sort()
        .slice(-1)[0] || "";
      cashPaymentSettledDate.value = latestDate;
    }else if(cashPaymentSettledDate && !isSettledFromInstallments){
      cashPaymentSettledDate.value = "";
    }
    renderCashPaymentState();
    if(!isReadOnly && (settledChanged || cashPaymentSettledDate)){
      try{
        await updateTrainee({
          cash_payment_settled: cashPaymentSettled.checked,
          cash_payment_settled_date: cashPaymentSettledDate?.value || "",
        });
      }catch(e){
        console.error("Erreur synchronisation règlement espèces");
      }
    }
  };

  const saveCashInstallments = async () => {
    if(isReadOnly) return;
    try{
      await updateTrainee({ cash_payment_installments: collectCashInstallmentsPayload() });
      await syncCashSettledFromInstallments();
    }catch(e){
      console.error("Erreur sauvegarde versements espèces");
    }
  };

  const renderCashInstallments = () => {
    if(!cashPaymentInstallmentsList) return;
    cashPaymentInstallmentsList.innerHTML = "";
    cashPaymentInstallments.forEach((item, index)=>{
      const row = document.createElement("div");
      row.style.display = "grid";
      row.style.gridTemplateColumns = isReadOnly ? "1fr 1fr" : "1fr 1fr auto";
      row.style.gap = "8px";

      const amountInput = document.createElement("input");
      amountInput.type = "number";
      amountInput.min = "0";
      amountInput.step = "0.01";
      amountInput.placeholder = "Montant";
      amountInput.value = item.amount > 0 ? item.amount : "";
      amountInput.disabled = isReadOnly;
      amountInput.addEventListener("change", async ()=>{
        cashPaymentInstallments[index].amount = parseAmount(amountInput.value);
        await saveCashInstallments();
      });

      const dateInput = document.createElement("input");
      dateInput.type = "date";
      dateInput.value = item.date || "";
      dateInput.disabled = isReadOnly;
      dateInput.addEventListener("change", async ()=>{
        cashPaymentInstallments[index].date = (dateInput.value || "").trim();
        await saveCashInstallments();
      });

      row.appendChild(amountInput);
      row.appendChild(dateInput);

      if(!isReadOnly){
        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.className = "btn btn-ghost";
        removeBtn.textContent = "Supprimer";
        removeBtn.addEventListener("click", async ()=>{
          cashPaymentInstallments.splice(index, 1);
          renderCashInstallments();
          await saveCashInstallments();
        });
        row.appendChild(removeBtn);
      }

      cashPaymentInstallmentsList.appendChild(row);
    });
    if(cashPaymentInstallments.length === 0){
      const empty = document.createElement("div");
      empty.className = "hint";
      empty.textContent = "Aucun versement saisi.";
      cashPaymentInstallmentsList.appendChild(empty);
    }
  };

  if(cashPaymentAddInstallmentBtn && !isReadOnly){
    cashPaymentAddInstallmentBtn.addEventListener("click", ()=>{
      cashPaymentInstallments.push({ amount: 0, date: "" });
      renderCashInstallments();
    });
  }

  const renderCashPaymentState = () => {
    if(!cashPaymentEnabled) return;
    if(cashPaymentAmountWrap){
      cashPaymentAmountWrap.style.display = cashPaymentEnabled.checked ? "flex" : "none";
    }
    if(cashPaymentSettlementDetails){
      cashPaymentSettlementDetails.style.display = "none";
    }
    if(cashPaymentHint){
      const amount = parseAmount(cashPaymentAmount?.value);
      const paid = getCashInstallmentsTotal();
      if(cashPaymentEnabled.checked && amount <= 0){
        cashPaymentHint.textContent = "Renseigne le montant qui sera réglé en espèces.";
        cashPaymentHint.style.color = "#dc2626";
      }else if(cashPaymentEnabled.checked && cashPaymentSettled?.checked){
        const settledDate = (cashPaymentSettledDate?.value || "").trim();
        const dateHint = settledDate ? ` le ${formatIsoDateFr(settledDate)}` : "";
        cashPaymentHint.textContent = `${formatEuros(amount)} € déclarés réglés en espèces${dateHint}.`;
        cashPaymentHint.style.color = "#16a34a";
      }else if(cashPaymentEnabled.checked){
        cashPaymentHint.textContent = `Prévision en espèces : ${formatEuros(amount)} € · Versements saisis : ${formatEuros(paid)} €.`;
        cashPaymentHint.style.color = "#475569";
      }else{
        cashPaymentHint.textContent = "";
      }
    }
    window.refreshFinanceDashboard?.();
  };

  if(cashPaymentEnabled && !isReadOnly){
    cashPaymentEnabled.addEventListener("change", async ()=>{
      if(!cashPaymentEnabled.checked && cashPaymentSettled){
        cashPaymentSettled.checked = false;
      }
      renderCashPaymentState();
      try{
        const payload = { cash_payment_enabled: cashPaymentEnabled.checked };
        if(!cashPaymentEnabled.checked){
          payload.cash_payment_settled = false;
        }
        await updateTrainee(payload);
      }catch(e){
        console.error("Erreur sauvegarde paiement espèces");
      }
    });
  }

  if(cashPaymentSettled && !isReadOnly){
    cashPaymentSettled.addEventListener("change", async ()=>{
      renderCashPaymentState();
      try{
        await updateTrainee({ cash_payment_settled: cashPaymentSettled.checked });
      }catch(e){
        console.error("Erreur sauvegarde statut règlement espèces");
      }
    });
  }

  [cpfAmount, personalAmount, otherAmount, trainingPrice].forEach((input)=>{
    if(!input) return;
    input.addEventListener("change", renderTotals);
  });
  cashPaymentAmount?.addEventListener("input", renderCashPaymentState);
  cashPaymentAmount?.addEventListener("change", async ()=>{
    renderCashPaymentState();
    await syncCashSettledFromInstallments();
  });
  cashPaymentSettledDate?.addEventListener("change", renderCashPaymentState);

  renderCashInstallments();
  renderTotals();
  renderCashPaymentState();
}

  function toClassSafe(s){
  return (s || "").toString().trim().toLowerCase().replace(/\s+/g,"_");
}

function applyStatusPill(selectEl){
  if(!selectEl) return;
  selectEl.classList.add("status-pill");

  [...selectEl.classList].forEach(c=>{
    if(c.startsWith("is-")) selectEl.classList.remove(c);
  });

  const v = toClassSafe(selectEl.value);
  if(v) selectEl.classList.add("is-" + v);
  else selectEl.classList.add("is-soon");
}

function setDossierPill(status){
  const pill = document.getElementById("dossierStatusPill");
  if(!pill) return;
  pill.classList.remove("pill-green", "pill-red");
  const isComplete = status === "complete";
  pill.classList.add(isComplete ? "pill-green" : "pill-red");
  pill.textContent = isComplete ? "DOSSIER COMPLET" : "DOSSIER INCOMPLET";
}

function formatIsoDateFr(isoDate){
  const raw = (isoDate || "").toString().trim();
  if(!raw) return "";
  const m = raw.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if(!m) return raw;
  return `${m[3]}/${m[2]}/${m[1]}`;
}

function updateDocsRelanceState(status, plannedDateIso){
  const btn = document.getElementById("btnDocsRelance");
  const isComplete = status === "complete";
  const schedule = document.getElementById("docsAutomaticSchedule");
  if(schedule) schedule.style.display = isComplete ? "none" : "";
  if(btn){
    btn.disabled = isComplete;
    btn.classList.toggle("btn-disabled-muted", isComplete);
  }

  const hint = document.getElementById("docsRelancePlannedHint");
  const dateEl = document.getElementById("docsRelancePlannedDate");
  if(dateEl){
    const formatted = formatIsoDateFr(plannedDateIso);
    dateEl.textContent = formatted;
    if(hint){
      hint.style.display = formatted ? "" : "none";
    }
  }
}

  // util modal (si ton base.html fournit déjà openModal/closeModal, ça marchera aussi)
  function openModal(id){
    document.getElementById(id).setAttribute("aria-hidden","false");
    document.getElementById(id).classList.add("show");
  }
  function closeModal(id){ document.getElementById(id).setAttribute("aria-hidden","true"); document.getElementById(id).classList.remove("show"); }

  function confirmTransferTrainee(formEl){
    const select = formEl?.querySelector('select[name="target_session_id"]');
    if(!select || !select.value){
      alert("Merci de sélectionner une session de destination.");
      return false;
    }
    const selectedLabel = select.options[select.selectedIndex]?.textContent?.trim() || "la session choisie";
    return confirm(`Confirmer le transfert vers "${selectedLabel}" ?\n\nLe candidat sera retiré de la session actuelle.`);
  }

  function normalizeTransferSessionSearch(value){
    return (value || "").toString().normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim();
  }

  function initTransferSessionSearch(){
    const input = document.getElementById("transferSessionSearch");
    const select = document.getElementById("transferSessionSelect");
    const wrap = document.getElementById("transferSessionSearchWrap");
    const clear = document.getElementById("transferSessionSearchClear");
    const status = document.getElementById("transferSessionSearchStatus");
    const results = document.getElementById("transferSessionResults");
    const empty = document.getElementById("transferSessionSearchEmpty");
    if(!input || !select || !wrap || !clear || !status || !results || !empty) return;
    const sessionOptions = Array.from(select.options).slice(1);
    const selectSession = (option, button)=>{
      select.value = option.value;
      results.querySelectorAll(".transfer-session-result").forEach((result)=>{
        const selected = result === button;
        result.classList.toggle("is-selected", selected);
        result.setAttribute("aria-selected", selected ? "true" : "false");
      });
      status.textContent = `Session sélectionnée : ${option.textContent.trim()}`;
    };
    const filterSessions = ()=>{
      const query = normalizeTransferSessionSearch(input.value);
      const matches = query ? sessionOptions.filter((option)=>normalizeTransferSessionSearch(option.textContent).includes(query)) : [];
      results.replaceChildren();
      matches.forEach((option)=>{
        const button = document.createElement("button");
        button.type = "button";
        button.className = "transfer-session-result";
        button.setAttribute("role", "option");
        button.setAttribute("aria-selected", option.value === select.value ? "true" : "false");
        button.textContent = option.textContent.trim();
        if(option.value === select.value) button.classList.add("is-selected");
        button.addEventListener("click", ()=>selectSession(option, button));
        results.appendChild(button);
      });
      wrap.classList.toggle("has-value", Boolean(input.value));
      results.classList.toggle("show", matches.length > 0);
      input.setAttribute("aria-expanded", matches.length > 0 ? "true" : "false");
      empty.classList.toggle("show", Boolean(query) && matches.length === 0);
      status.textContent = query ? `${matches.length} session${matches.length > 1 ? "s" : ""} trouvée${matches.length > 1 ? "s" : ""}. Choisissez-la ci-dessous.` : "Saisissez le nom, la formation ou la date de la session.";
    };
    input.addEventListener("input", ()=>{ select.value = ""; filterSessions(); });
    clear.addEventListener("click", ()=>{ input.value = ""; select.value = ""; filterSessions(); input.focus(); });
    filterSessions();
  }

  initTransferSessionSearch();

  document.querySelectorAll("[data-close-modal]").forEach(b=>{
    b.addEventListener("click", ()=>{
      const id = b.getAttribute("data-close-modal");
      closeModal(id);
    });
  });


  const brevoNoCreditNotice = sheetContext.brevoNotice;
  if(brevoNoCreditNotice && Object.keys(brevoNoCreditNotice).length){
    openModal("brevoCreditModal");
  }

  updateDocsRelanceState(sheetContext.dossierStatus, sheetContext.plannedDate);

  const btnOpenFinancementReject = document.getElementById("btnOpenFinancementReject");
  const btnSendFinancementPending = document.getElementById("btnSendFinancementPending");
  const financementPendingSentAt = document.getElementById("financementPendingSentAt");
  const financementRejectForm = document.getElementById("financementRejectForm");
  const financementRejectAmount = document.getElementById("financementRejectAmount");
  const financementRejectDate = document.getElementById("financementRejectDate");
  const btnSendFinancementReject = document.getElementById("btnSendFinancementReject");
  const financementRejectedNote = document.getElementById("financementRejectedNote");

  function ensureAdminCommentFlag(updatedValue){
    const adminComment = document.getElementById("traineeComment");
    if(!adminComment) return;
    const flagText = "⚠️ Prélèvement rejeté";
    if(updatedValue){
      adminComment.value = updatedValue;
      adminComment.dispatchEvent(new Event("input"));
      return;
    }
    if((adminComment.value || "").includes(flagText)) return;
    adminComment.value = (adminComment.value || "").trim()
      ? `${adminComment.value.trim()}\n${flagText}`
      : flagText;
    adminComment.dispatchEvent(new Event("input"));
  }

  if(btnOpenFinancementReject){
    btnOpenFinancementReject.addEventListener("click", ()=>openModal("financementRejectModal"));
  }

  if(btnSendFinancementPending){
    btnSendFinancementPending.addEventListener("click", async ()=>{
      if(btnSendFinancementPending.disabled) return;
      if(!await window.confirmMailSmsSend?.()) return;
      btnSendFinancementPending.disabled = true;
      try{
        const res = await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/financement-en-attente/send`, {
          method: "POST",
          headers: {"Content-Type":"application/json"}
        });
        const data = await res.json().catch(()=> ({}));
        if(!res.ok || data.ok === false){
          throw new Error(data.error || "send_failed");
        }

        btnSendFinancementPending.classList.remove("btn-outline");
        btnSendFinancementPending.classList.add("btn-disabled-muted");

        if(financementPendingSentAt){
          const dateText = data.sent_at_fr || "";
          financementPendingSentAt.innerHTML = `🟧 Prélèvement en attente envoyé le : <strong>${dateText}</strong>`;
          financementPendingSentAt.style.display = "block";
        }

        const emailMsg = data.email_ok ? "Mail envoyé." : "Mail non envoyé (adresse manquante).";
        const smsMsg = data.sms_ok ? "SMS envoyé." : "SMS non envoyé (numéro manquant).";
        alert(`Prélèvement en attente : ${emailMsg} ${smsMsg}`);
      }catch(e){
        alert("Erreur lors de l'envoi du mail/SMS de prélèvement en attente.");
        btnSendFinancementPending.disabled = false;
      }
    });
  }

  if(financementRejectForm){
    financementRejectForm.addEventListener("submit", async (e)=>{
      e.preventDefault();
      if(!await window.confirmMailSmsSend?.()) return;
      if(!financementRejectAmount || !financementRejectDate) return;
    const amount = (financementRejectAmount.value || "").trim();
    const scheduledDate = (financementRejectDate.value || "").trim();
    if(!amount || !scheduledDate){
      alert("Merci de renseigner le montant et la date.");
      return;
    }

    if(btnSendFinancementReject) btnSendFinancementReject.disabled = true;

    try{
      const res = await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/financement-rejet/send`, {
        method: "POST",
        headers: {"Content-Type":"application/json"},
        body: JSON.stringify({ amount: amount, scheduled_date: scheduledDate })
      });
      const data = await res.json().catch(()=> ({}));
      if(!res.ok || data.ok === false){
        throw new Error(data.error || "send_failed");
      }

      if(financementSelect){
        financementSelect.value = "in_review";
        applyStatusPill(financementSelect);
      }

      if(financementRejectedNote){
        financementRejectedNote.textContent = data.note || "⚠️ Prélèvement rejeté";
        financementRejectedNote.style.display = "block";
      }

      if(btnOpenFinancementReject){
        btnOpenFinancementReject.classList.remove("btn-outline");
        btnOpenFinancementReject.classList.add("btn-orange");
      }

      ensureAdminCommentFlag(data.comment);

      closeModal("financementRejectModal");
      const emailMsg = data.email_ok ? "Mail envoyé." : "Mail non envoyé (adresse manquante).";
      const smsMsg = data.sms_ok ? "SMS envoyé." : "SMS non envoyé (numéro manquant).";
      alert(`Prélèvement rejeté : ${emailMsg} ${smsMsg}`);
    }catch(e){
      alert("Erreur lors de l'envoi du mail/SMS de prélèvement rejeté.");
    }finally{
      if(btnSendFinancementReject) btnSendFinancementReject.disabled = false;
    }
    });
  }

  // --- PRE/CAR live formatter ---
  function formatPreCarDisplay(raw){
    raw = (raw || "").toString().toUpperCase().replace(/\s+/g, "");
    raw = raw.replace(/[^A-Z0-9-]/g, "");

    const limitTo = (value, maxChars = 25) => {
      let out = "";
      let count = 0;
      for (const ch of value) {
        if (ch !== "-") {
          if (count >= maxChars) break;
          count += 1;
        }
        out += ch;
      }
      return out;
    };

    const compact = raw.replace(/[^A-Z0-9]/g, "");

    if (compact.startsWith("PRE") || compact.startsWith("CAR")) {
      const prefix = compact.startsWith("PRE") ? "PRE" : "CAR";
      let digits = compact.slice(3).replace(/\D/g, "");
      let out = prefix;

      let hasDep = false;
      if (raw.startsWith(prefix + "-")) {
        const firstSegment = raw.slice(prefix.length + 1).split("-")[0];
        if (/^\d{3}$/.test(firstSegment)) hasDep = true;
      }
      if (!hasDep && digits.length > 19) hasDep = true;

      if (hasDep) {
        digits = digits.slice(0, 22);
        const dep = digits.slice(0, 3);
        const y = digits.slice(3, 7);
        const m = digits.slice(7, 9);
        const d = digits.slice(9, 11);
        const last = digits.slice(11, 22);
        if (dep) out += "-" + dep;
        if (y) out += "-" + y;
        if (m) out += "-" + m;
        if (d) out += "-" + d;
        if (last) out += "-" + last;
      } else {
        digits = digits.slice(0, 19);
        const y = digits.slice(0, 4);
        const m = digits.slice(4, 6);
        const d = digits.slice(6, 8);
        const last = digits.slice(8, 19);
        if (y) out += "-" + y;
        if (m) out += "-" + m;
        if (d) out += "-" + d;
        if (last) out += "-" + last;
      }
      return limitTo(out, 25);
    }

    const year = compact.match(/^\d{0,4}/)?.[0] || "";
    let rest = compact.slice(year.length);
    const dossier = rest.match(/^\d{0,7}/)?.[0] || "";
    rest = rest.slice(dossier.length);
    const type = rest.match(/^[A-Z]{0,3}/)?.[0] || "";
    rest = rest.slice(type.length);
    const region = rest.match(/^[A-Z0-9]{0,2}/)?.[0] || "";
    rest = rest.slice(region.length);
    const serial = (rest.match(/^\d{0,7}/)?.[0] || "");

    const grouped = [year, dossier, type, region, serial].filter(Boolean);
    return limitTo(grouped.join("-"), 23);
  }

  function normalizePRE(s){
    return formatPreCarDisplay(s);
  }

  function isValidPRE(v){
    return /^(?:(PRE|CAR)-(?:\d{3}-)?\d{4}-\d{2}-\d{2}-\d{11,}|\d{4}-\d{7}-(PRE|CAR)-[A-Z0-9]{2}-\d{7})$/.test(v);
  }

  document.addEventListener("DOMContentLoaded", ()=>{
    const preReceptionForm = document.getElementById("preReceptionForm");
    const preReceptionInput = document.getElementById("preReceptionNumber");
    const btnSavePreReception = document.getElementById("btnSavePreReception");

    if(preReceptionInput){
      preReceptionInput.addEventListener("input", ()=>{
        preReceptionInput.value = normalizePRE(preReceptionInput.value);
      });
    }

    document.querySelectorAll("[data-pre-reception]").forEach((btn)=>{
      btn.addEventListener("click", ()=>{
        if(preReceptionInput){
          preReceptionInput.value = normalizePRE(preReceptionInput.value);
        }
        openModal("preReceptionModal");
      });
    });

    preReceptionForm?.addEventListener("submit", async (e)=>{
      e.preventDefault();
      if(!preReceptionInput) return;

      const normalized = normalizePRE(preReceptionInput.value || "");
      if(!isValidPRE(normalized)){
        alert("Numéro PRE/CAR invalide. Formats attendus : PRE-083-2025-12-01-20250000000, PRE-2025-12-01-20250000000 ou 2026-0002805-PRE-3P-1050370");
        return;
      }

      preReceptionInput.value = normalized;
      if(btnSavePreReception) btnSavePreReception.disabled = true;

      try{
        const res = await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/pre-reception`, {
          method: "POST",
          headers: {"Content-Type":"application/json"},
          body: JSON.stringify({ pre_number: normalized })
        });
        const data = await res.json().catch(()=> ({}));
        if(!res.ok || data.ok === false){
          throw new Error(data.error || "save_failed");
        }
        traineePreNumber = normalized;
        closeModal("preReceptionModal");
        const emailMsg = data.email_ok ? "Mail envoyé au stagiaire." : "Mail non envoyé (adresse manquante).";
        alert(`Numéro PRE enregistré. ${emailMsg}`);
      }catch(e){
        alert("Erreur lors de l'enregistrement du numéro PRE.");
      }finally{
        if(btnSavePreReception) btnSavePreReception.disabled = false;
      }
    });
  });

  // Test FR modal logic
  function openTestModal(mode){
    const title = document.getElementById("testModalTitle");
    const form = document.getElementById("testForm");
    if(mode === "notify"){
      title.textContent = "Notifier test de français";
      form.action = sheetContext.testNotifyUrl;
    }else if(mode === "echec"){
      title.textContent = "Échec test de français";
      form.action = sheetContext.testFailureUrl;
    }else{
      title.textContent = "Relancer test de français";
      form.action = sheetContext.testReminderUrl;
    }
    openModal("testModal");
  }

  const forceDossierCheckbox = document.getElementById("forceDossierComplete");
  if(forceDossierCheckbox){
    forceDossierCheckbox.addEventListener("change", async ()=>{
      const value = forceDossierCheckbox.checked;
      try{
        const res = await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/update`, {
          method:"POST",
          headers: {"Content-Type":"application/json"},
          body: JSON.stringify({ force_dossier_complete: value })
        });
        const data = await res.json().catch(()=> ({}));
        if(!res.ok || data.ok === false){
          throw new Error("save_failed");
        }
        if(data?.dossier_status){
          setDossierPill(data.dossier_status);
          updateDocsRelanceState(data.dossier_status, data.docs_relance_auto_planned_date || "");
        }else{
          setDossierPill(value ? "complete" : "incomplete");
          updateDocsRelanceState(value ? "complete" : "incomplete", "");
        }
      }catch(e){
        forceDossierCheckbox.checked = !value;
        alert("Erreur sauvegarde dossier");
      }
    });
  }

  // Autosave documents
  document.addEventListener("DOMContentLoaded", ()=>{
    const docsTable = document.getElementById("docsTable");
    if(docsTable){
      const sessionId = docsTable.getAttribute("data-session-id");
      const traineeId = docsTable.getAttribute("data-trainee-id");

      async function saveDoc(key, field, value){
        const row = Array.from(docsTable.querySelectorAll("tr[data-doc-key]")).find(el => el.dataset.docKey === key);
        const attachment_revision = row?.dataset.attachmentRevision;
        const res = await fetch(`/api/sessions/${sessionId}/stagiaires/${traineeId}/documents/update`, {
          method:"POST",
          headers: {"Content-Type":"application/json"},
          body: JSON.stringify({ key, field, value, attachment_revision })
        });
        const data = await res.json().catch(()=> ({}));
        if(!res.ok || data.ok === false){
          throw new Error(res.status === 409 && data.error || "Enregistrement non confirmé. Rechargez la fiche.");
        }
        if(data?.dossier_status){
          setDossierPill(data.dossier_status);
          updateDocsRelanceState(data.dossier_status, data.docs_relance_auto_planned_date || "");
        }
        return data;
      }

      function updateDocPill(row, status){
        if(!row) return;
        const hint = row.querySelector("td:nth-child(2) .hint");
        if(!hint) return;
        let pillClass = "pill-yellow";
        let label = "A CONTRÔLER";
        if(status === "CONFORME"){
          pillClass = "pill-green";
          label = "CONFORME";
        }else if(status === "NON CONFORME"){
          pillClass = "pill-red";
          label = "NON CONFORME";
        }else if(status === "NON DÉPOSÉ"){
          pillClass = "pill-gray";
          label = "NON DÉPOSÉ";
        }
        hint.innerHTML = `<span class="pill ${pillClass}">${label}</span>`;
      }

      function updateDocumentsHeaderButtonState(){
        const docsBtn = document.getElementById("btnOpenDocumentsSection");
        if(!docsBtn) return;

        const rows = docsTable.querySelectorAll("tr[data-doc-key]");
        let hasToControl = false;
        let hasTrackableDoc = false;
        let allConforme = true;

        rows.forEach((tr)=>{
          const sel = tr.querySelector("select.sel-doc");
          if(!sel) return;
          hasTrackableDoc = true;
          const status = (sel.value || "").toUpperCase().trim();
          if(status === "A CONTRÔLER" || status === "A CONTROLER"){
            hasToControl = true;
          }
          if(status !== "CONFORME"){
            allConforme = false;
          }
        });

        docsBtn.classList.remove("btn-outline", "btn-docs-pending", "btn-docs-ok", "btn-docs-idle");

        if(hasToControl){
          docsBtn.classList.add("btn-docs-pending");
          docsBtn.textContent = "📁 Mes documents";
        }else if(hasTrackableDoc && allConforme){
          docsBtn.classList.add("btn-docs-ok");
          docsBtn.textContent = "📁 Mes documents ✅";
        }else{
          docsBtn.classList.add("btn-docs-idle");
          docsBtn.textContent = "📁 Mes documents";
        }
      }

      // select changes
      docsTable.querySelectorAll("tr[data-doc-key]").forEach(tr=>{
        const key = tr.getAttribute("data-doc-key");

        const sel = tr.querySelector("select.sel-doc");
        if(sel){
          sel.addEventListener("change", async ()=>{
            const previousValue = sel.getAttribute("data-prev-value") || "";
            try{
              await saveDoc(key, "status", sel.value);
              sel.setAttribute("data-prev-value", sel.value);
              updateDocPill(tr, sel.value);
              updateDocumentsHeaderButtonState();
            }catch(e){
              sel.value = previousValue;
              updateDocPill(tr, previousValue);
              updateDocumentsHeaderButtonState();
              alert(e.message);
            }
          });
          sel.setAttribute("data-prev-value", sel.value || "");
        }

      });

      let activeDocRow = null;
      let activeDocButton = null;
      let activeDocKey = null;
      const docCommentModal = document.getElementById("docCommentModal");
      const docCommentInput = document.getElementById("docCommentInput");
      const docCommentSave = document.getElementById("docCommentSave");

      docsTable.querySelectorAll(".doc-comment-btn").forEach(btn=>{
        btn.addEventListener("click", ()=>{
          activeDocKey = btn.getAttribute("data-doc-key");
          activeDocButton = btn;
          activeDocRow = btn.closest("tr");
          const existing = btn.getAttribute("data-comment") || "";
          if(docCommentInput) docCommentInput.value = existing;
          openModal("docCommentModal");
          docCommentInput?.focus();
        });
      });

      const professionalSheetStatus = docsTable.querySelector(".professional-sheet-status");
      if(professionalSheetStatus){
        professionalSheetStatus.setAttribute("data-prev-value", professionalSheetStatus.value);
        professionalSheetStatus.addEventListener("change", async ()=>{
          const previousValue = professionalSheetStatus.getAttribute("data-prev-value") || "A CONTRÔLER";
          professionalSheetStatus.disabled = true;
          try{
            const response = await fetch(professionalSheetStatus.dataset.updateUrl, {
              method: "POST",
              headers: {"Content-Type": "application/json"},
              body: JSON.stringify({status: professionalSheetStatus.value})
            });
            const result = await response.json().catch(()=> ({}));
            if(!response.ok || !result.ok) throw new Error(result.error || "save_failed");
            professionalSheetStatus.setAttribute("data-prev-value", professionalSheetStatus.value);
            const feedback = docsTable.querySelector(".professional-sheet-status-feedback");
            if(feedback) feedback.textContent = `Statut enregistré : ${result.status_label}`;
            const badge = docsTable.querySelector(".professional-sheet-status-badge");
            if(badge){
              badge.textContent = result.status_label;
              badge.classList.remove("pill-yellow", "pill-green", "pill-red");
              badge.classList.add(result.status === "CONFORME" ? "pill-green" : result.status === "NON CONFORME" ? "pill-red" : "pill-yellow");
            }
          }catch(error){
            professionalSheetStatus.value = previousValue;
            alert("Erreur lors de l’enregistrement du statut de la fiche.");
          }finally{
            professionalSheetStatus.disabled = false;
          }
        });
      }

      updateDocumentsHeaderButtonState();

      if(docCommentSave){
        docCommentSave.addEventListener("click", async ()=>{
          if(!activeDocKey) return;
          const value = (docCommentInput?.value || "").toString();
          try {
            await saveDoc(activeDocKey, "comment", value);
          } catch (error) {
            alert(error.message);
            return;
          }
          if(activeDocButton) activeDocButton.setAttribute("data-comment", value);
          if(activeDocRow){
            const preview = activeDocRow.querySelector(".doc-comment-preview");
            if(preview){
              preview.textContent = value.trim().length ? "Commentaire enregistré" : "Aucun commentaire";
            }
          }
          closeModal("docCommentModal");
        });
      }
    }
  });

  const cnapsContactBtn = document.getElementById("btnCnapsContact");
  if(cnapsContactBtn){
    const canWrite = sheetContext.canWrite;
    cnapsContactBtn.addEventListener("click", ()=>{
      if(!canWrite) return;
      const sessionId = cnapsContactBtn.getAttribute("data-session-id");
      const traineeId = cnapsContactBtn.getAttribute("data-trainee-id");
      if(!sessionId || !traineeId) return;
      const payload = JSON.stringify({
        items: [{ session_id: sessionId, trainee_id: traineeId }]
      });
      if(navigator.sendBeacon){
        navigator.sendBeacon(
          "/api/cnaps/pre_request",
          new Blob([payload], { type: "application/json" })
        );
        return;
      }
      fetch("/api/cnaps/pre_request", {
        method:"POST",
        headers: {"Content-Type":"application/json"},
        body: payload,
        keepalive: true,
      }).catch(()=>{});
    });
  }

  document.querySelectorAll('form[data-mail-sms-confirm="true"]').forEach((form)=>{
    form.addEventListener("submit", async (e)=>{
      if(form.dataset.confirmedMailSms === "true") return;
      e.preventDefault();
      const ok = await window.confirmMailSmsSend?.();
      let sendNotificationsInput = form.querySelector('input[name="send_notifications"]');
      if(!sendNotificationsInput){
        sendNotificationsInput = document.createElement('input');
        sendNotificationsInput.type = 'hidden';
        sendNotificationsInput.name = 'send_notifications';
        form.appendChild(sendNotificationsInput);
      }
      sendNotificationsInput.value = ok ? '1' : '0';
      form.dataset.confirmedMailSms = "true";
      form.requestSubmit?.();
      setTimeout(()=>{ delete form.dataset.confirmedMailSms; }, 0);
    });
  });

  const cnapsPreRelanceBtn = document.getElementById("btnCnapsPreRelance");
  if(cnapsPreRelanceBtn){
    cnapsPreRelanceBtn.addEventListener("click", async ()=>{
      if(!await window.confirmMailSmsSend?.()) return;
      try{
        cnapsPreRelanceBtn.disabled = true;
        const r = await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/cnaps-pre-relance/send`, {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({})
        });
        const data = await r.json();
        if(!r.ok || !data.ok){
          throw new Error(data.error || "send_failed");
        }
        alert(`Relance PRE envoyée. Mail: ${data.email_ok ? "oui" : "non"} / SMS: ${data.sms_ok ? "oui" : "non"}`);
      }catch(e){
        console.error(e);
        alert("Erreur lors de l'envoi de la relance PRE.");
      }finally{
        cnapsPreRelanceBtn.disabled = false;
      }
    });
  }

  const chkCnapsOk = document.getElementById("chkCnapsOk");
  if(chkCnapsOk){
    chkCnapsOk.addEventListener("change", async ()=>{
      const newVal = chkCnapsOk.checked ? "CARTE PROFESSIONNELLE OK" : "INCONNU";
      try{
        await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/update`, {
          method:"POST",
          headers: {"Content-Type":"application/json"},
          body: JSON.stringify({ cnaps: newVal })
        });
        window.location.reload();
      }catch(e){
        alert("Erreur sauvegarde CNAPS");
      }
    });
  }

  // VAE relances manuelles
  document.querySelectorAll('[data-vae-relance-send]').forEach((btn)=>{
    btn.addEventListener('click', async ()=>{
      const relanceKey = btn.getAttribute('data-vae-relance-send');
      if(!relanceKey) return;

      let confirmed = true;
      if(typeof window.confirmMailSmsSend === 'function'){
        confirmed = await window.confirmMailSmsSend();
      }else{
        confirmed = window.confirm('Voulez-vous envoyer le mail / SMS ?');
      }
      if(!confirmed) return;

      btn.disabled = true;
      try{
        const res = await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/vae-relance/${relanceKey}/send`, {
          method:'POST',
          headers:{'Content-Type':'application/json'},
          body: JSON.stringify({}),
        });
        const data = await res.json().catch(()=>({}));
        if(!res.ok || data.ok === false){
          const serverError = (data && (data.error || data.message)) ? ` (${data.error || data.message})` : '';
          throw new Error(`send_failed${serverError}`);
        }
        alert(`Relance envoyée. Mail: ${data.email_ok ? 'oui' : 'non'} / SMS: ${data.sms_ok ? 'oui' : 'non'}`);
        window.location.reload();
      }catch(e){
        console.error(e);
        alert(`Erreur lors de l'envoi de la relance VAE${e?.message ? ` : ${e.message}` : '.'}`);
        btn.disabled = false;
      }
    });
  });



  const vaeConventionConfig = {
    financingUrl: sheetContext.financingUrl,
    signatureUrl: sheetContext.signatureUrl,
    previewUrl: sheetContext.conventionPreviewUrl,
    isVae: sheetContext.isVae,
    trainingType: sheetContext.trainingType,
    defaults: {
      ssiap_pathway: sheetContext.pathway,
      training_price: sheetContext.price,
      cpf_amount: sheetContext.cpfAmount,
      personal_amount: sheetContext.personalAmount,
      other_amount: sheetContext.otherAmount
    }
  };

  async function saveVaeConventionFinancing(payload){
    if(sheetContext.alternanceConvention) return;
    const response = await fetch(vaeConventionConfig.financingUrl, {
      method: "POST",
      headers: {"Content-Type":"application/json", "Accept":"application/json"},
      body: JSON.stringify(payload || {})
    });
    const data = await response.json().catch(()=>({}));
    if(!response.ok || data.ok === false){
      throw new Error(data.error || "Impossible de sauvegarder les montants de financement.");
    }
  }

  async function requestVaeConventionTransmission(){
    if(sheetContext.afcEnabled){
    await window.openConventionPreview?.(vaeConventionConfig.previewUrl, {
      title: "Convention AFC France Travail",
      description: "APS + SSIAP 1 + SST + Habilitation électrique. Aucun frais de formation à la charge du stagiaire.",
      frameTitle: "Aperçu de la convention AFC"
    });
    const send = window.AppModal
      ? await window.AppModal.confirm({type:"info", title:"Convention AFC France Travail", message:"Envoyer cette convention au stagiaire pour signature ? Formation financée dans le cadre du marché France Travail, reste à charge : 0 €.", primaryText:"Envoyer pour signature", secondaryText:"Annuler"})
      : window.confirm("Envoyer la convention AFC France Travail pour signature ? Reste à charge stagiaire : 0 €.");
    return send ? {send_convention:true} : null;
    }
    return await window.openConventionTransmission?.({
      alternance: sheetContext.alternanceConvention === true,
      companyUrl: sheetContext.companyConventionUrl || "",
      defaults: vaeConventionConfig.defaults,
      trainingType: vaeConventionConfig.trainingType,
      previewUrl: vaeConventionConfig.previewUrl,
      onPreview: async (payload)=>{
        // Reserve the tab during the click, before saving any edited financing fields.
        const tab = window.open("about:blank", "_blank");
        if (!tab) throw new Error("Autorisez l’ouverture du nouvel onglet pour consulter la convention.");
        tab.opener = null;
        try {
          await saveVaeConventionFinancing(payload);
          tab.location.replace(vaeConventionConfig.previewUrl);
        } catch (error) {
          tab.close();
          throw error;
        }
      }
    });
  }

  async function sendVaeConventionSignature(payload, options = {}){
    try{
      await saveVaeConventionFinancing(payload);
      window.showConventionTransmissionProgress?.();
      const data = await window.convocationJobs.sendConvention(
        vaeConventionConfig.signatureUrl, {...payload, force_new: !!options.forceNew}, sheetContext.alternanceConvention === true);
      window.hideConventionTransmissionProgress?.();
      await (window.showConventionResult?.({
        title: vaeConventionConfig.isVae ? "Convention VAE envoyée" : "Convention envoyée",
        message: data.email_ok === false ? "La demande Yousign a été créée, mais l’e-mail n’a pas pu être envoyé automatiquement." : (vaeConventionConfig.isVae ? "La convention VAE a été envoyée au stagiaire pour signature électronique." : "La convention a été envoyée au stagiaire pour signature électronique."),
        type: data.email_ok === false ? "warning" : "success"
      }) || Promise.resolve(window.alert(vaeConventionConfig.isVae ? "Convention VAE envoyée." : "Convention envoyée.")));
      window.location.reload();
      return true;
    }catch(error){
      window.hideConventionTransmissionProgress?.();
      await (window.showConventionResult?.({type:"error", title: vaeConventionConfig.isVae ? "Convention VAE non envoyée" : "Convention non envoyée", message:error.message || (vaeConventionConfig.isVae ? "Impossible d’envoyer la convention VAE." : "Impossible d’envoyer la convention."), buttonText:"Compris"}) || Promise.resolve(window.alert(error.message || (vaeConventionConfig.isVae ? "Impossible d’envoyer la convention VAE." : "Impossible d’envoyer la convention."))));
      return false;
    }
  }

  // VAE (actions dédiées DIRIGEANT VAE)
  let vaeActionRequestInFlight = false;
  window.setVaeAction = async function setVaeAction(actionKey){
    if(vaeActionRequestInFlight){
      return;
    }
    const payload = {};
    const currentVaeActionDates = sheetContext.vaeDates;
    const isReset = !!currentVaeActionDates[actionKey];
    const now = new Date();
    const clickedAt = `${String(now.getDate()).padStart(2, "0")}/${String(now.getMonth() + 1).padStart(2, "0")}/${now.getFullYear()}`;
    const statusesSendingMail = ["livret_1_analysis", "livret_1_validated", "livret_2_todo", "livret_2_analysis", "livret_2_validated", "jury", "certified"];
    const actionStatusMap = {
      livret_1_received: "livret_1_analysis",
      livret_1_validated: "livret_1_validated",
      financement_validated: "livret_2_todo",
      livret_2_received: "livret_2_analysis",
      livret_2_validated: "livret_2_validated",
      financement_l2_validated: "financement_l2_validated",
      jury_date: "jury",
      diplome_obtenu: "certified",
    };
    const orderedActions = [
      "diplome_obtenu",
      "jury_date",
      "financement_l2_validated",
      "livret_2_validated",
      "livret_2_received",
      "financement_validated",
      "livret_1_validated",
      "livret_1_received",
    ];

    if(isReset){
      const nextActionDates = { ...currentVaeActionDates };
      delete nextActionDates[actionKey];
      payload.vae_action_dates = nextActionDates;

      if(actionKey === "jury_date"){
        payload.vae_jury_date = "";
      }

      const latestDoneAction = orderedActions.find((key) => !!nextActionDates[key]);
      payload.vae_status = latestDoneAction ? actionStatusMap[latestDoneAction] : "livret_1_todo";
    }else{

      if(actionKey === "livret_1_received"){
        payload.vae_status = "livret_1_analysis";
      }else if(actionKey === "livret_1_validated"){
        payload.vae_status = "livret_1_validated";
      }else if(actionKey === "financement_validated"){
        payload.vae_status = "livret_2_todo";
      }else if(actionKey === "livret_2_received"){
        payload.vae_status = "livret_2_analysis";
      }else if(actionKey === "livret_2_validated"){
        payload.vae_status = "livret_2_validated";
      }else if(actionKey === "financement_l2_validated"){
        payload.vae_status = "financement_l2_validated";
      }else if(actionKey === "jury_date"){
        const raw = window.prompt("Indiquez la date d'examen (JJ/MM/AAAA)");
        if(raw === null) return;
        const value = (raw || "").trim();
        const m = value.match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
        if(!m){
          alert("Format attendu : JJ/MM/AAAA");
          return;
        }
        payload.vae_status = "jury";
        payload.vae_jury_date = `${m[3]}-${m[2]}-${m[1]}`;
      }else if(actionKey === "diplome_obtenu"){
        payload.vae_status = "certified";
      }else if(actionKey === "livret_1_transmitted_scotia"){
        // date only
      }else if(actionKey === "livret_2_transmitted_scotia"){
        // date only
      }else{
        return;
      }

      payload.vae_action_dates = {
        ...currentVaeActionDates,
        [actionKey]: clickedAt,
      };
    }

    let vaeConventionPayload = null;
    if(!isReset && actionKey === "financement_validated" && sheetContext.noCompanyConvention){
      vaeConventionPayload = await requestVaeConventionTransmission();
      if(!vaeConventionPayload) return;
    }

    vaeActionRequestInFlight = true;

    let sendVaeNotification = !isReset;
    if(statusesSendingMail.includes(payload.vae_status)){
      sendVaeNotification = await window.confirmMailSmsSend?.();
    }

    try{
      const res = await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/update`, {
        method:"POST",
        headers: {"Content-Type":"application/json"},
        body: JSON.stringify({
          ...payload,
          send_vae_notification: !!sendVaeNotification,
        })
      });
      const data = await res.json().catch(()=>({}));
      if(!res.ok || data.ok === false){
        throw new Error('save_failed');
      }
      if(vaeConventionPayload){
        if(vaeConventionPayload.send_convention === false){
          await saveVaeConventionFinancing(vaeConventionPayload);
        }else{
          const sent = await sendVaeConventionSignature(vaeConventionPayload);
          if(sent) return;
        }
      }
      if(!isReset && (actionKey === "livret_1_transmitted_scotia" || actionKey === "livret_2_transmitted_scotia")){
        window.location.href = "/scotia";
        return;
      }
      window.location.reload();
    }catch(e){
      vaeActionRequestInFlight = false;
      alert("Erreur mise à jour statut VAE");
    }
  }

  window.propulseScotia = async function propulseScotia(){
    try{
      const res = await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/update`, {
        method:"POST",
        headers: {"Content-Type":"application/json"},
        body: JSON.stringify({
          scotia_force_visible: true,
          send_vae_notification: false,
        })
      });
      const data = await res.json().catch(()=>({}));
      if(!res.ok || data.ok === false){
        throw new Error("save_failed");
      }
      window.location.href = "/scotia";
    }catch(e){
      alert("Erreur lors de la propulsion vers SCOTIA");
    }
  }

    // ✅ Checkbox "Test validé" -> test_fr_status = validated / in_progress
  const chk = document.getElementById("chkTestFrValidated");
  if(chk){
    chk.addEventListener("change", async ()=>{
      const newVal = chk.checked ? "validated" : "in_progress";

      try{
        await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/update`, {
          method:"POST",
          headers: {"Content-Type":"application/json"},
          body: JSON.stringify({ test_fr_status: newVal })
        });
        window.location.reload();
      }catch(e){
        alert("Erreur sauvegarde test de français");
      }
    });
  }

  // =========================
// Facturation Qonto centralisée
(function(){
  const card = document.getElementById("qontoInvoiceCard");
  if(!card) return;
  const sessionId = card.dataset.sessionId;
  const traineeId = card.dataset.traineeId;
  const readOnly = card.dataset.readOnly === "1";
  const box = document.getElementById("qontoInvoiceHistory");
  const syncBtn = document.getElementById("btnSyncQontoTrainee");
  const scheduleQontoDebitBtn = document.getElementById("btnScheduleQontoDebit");
  const addQontoDebitBtn = document.getElementById("btnAddQontoDebit");
  const resetFinancialTrackingBtn = document.getElementById("btnResetFinancialTracking");
  const quickGenerateBtn = document.getElementById("btnQuickGenerateInvoice");
  const financeNotificationsBtn = document.getElementById("btnToggleFinanceNotifications");
  const financeNotificationsCount = document.getElementById("financeNotificationsCount");
  let financeNotificationsOpen = false;
  const financeValidationWrap = document.querySelector('.finance-validation-admin');
  const financeValidationStatus = document.getElementById('financeValidationStatus');
  const financeValidationForceForm = document.getElementById('financeForceValidatedForm');
  const financeValidationForceBtn = document.getElementById('btnForceFinanceValidated');
  const financeValidationAutoBtn = document.getElementById('btnFinanceAutoMode');
  let financeValidationManualMode = financeValidationWrap?.dataset.manualMode === 'manual';
  let financeValidationManualStatus = financeValidationWrap?.dataset.manualStatus || '';
  let currentFinancementStatus = sheetContext.financingStatus;
  let financeStatusSyncInFlight = false;
  let currentLines = [];
  let currentFinancialSummary = null;
  let currentCpfWedofInvoice = null;
  let currentLine = null;
  let modalLoading = false;
  let installmentDraftActive = false;
  let installmentEditBusy = false;
  let installmentDraftContainer = null;
  const esc = v => String(v ?? "").replace(/[&<>'"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[c]));
  const CPF_QONTO_CLIENT={type:'company',displayType:'Société',name:'CAISSE DES DEPOTS',email:'',addressLine1:'56 rue de Lille',addressLine2:'Mon Compte Formation',zipCode:'75356',city:'PARIS 07 SP',country:'FR',taxIdentificationNumber:'18002002600019',vatNumber:''};
  function isCpfQontoLine(line){const blob=[line?.financingType,line?.financeur,line?.financeurName,line?.financingLabel,line?.typeFinanceur].join(' ').toLowerCase();return /\bcpf\b|mon compte formation|caisse des d[ée]p[ôo]ts/.test(blob);}
  function getCpfQontoClientDefaults(){return {...CPF_QONTO_CLIENT};}
  const fmtMoney = n => new Intl.NumberFormat('fr-FR',{style:'currency',currency:'EUR'}).format(Number(n||0));
  const cpfAmount = document.getElementById('cpfAmount');
  const personalAmount = document.getElementById('personalAmount');
  const otherAmount = document.getElementById('otherAmount');
  const trainingPrice = document.getElementById('trainingPrice');
  const salesTrackingAmount = document.getElementById('salesTrackingAmount');
  const cashPaymentEnabled = document.getElementById('cashPaymentEnabled');
  const cashPaymentSettled = document.getElementById('cashPaymentSettled');
  let cpfValidated = sheetContext.cpfValidated;
  const cpfFranceTravail = sheetContext.franceTravail;
  const cpfFranceTravailHtml = sheetContext.franceTravailHtml;
  const cashPaymentAmount = document.getElementById('cashPaymentAmount');
  const label = s => ({paid:'Payée',sent:'Envoyée',finalized:'Facture finalisée',draft:'Brouillon créé',cancelled:'Non facturé',deleted:'Non facturé',not_invoiced:'Non facturé',not_generated:'Non facturé'}[s]||'Non facturé');
  const cls = s => s==='paid'?'green':(['sent','finalized'].includes(s)?'blue':(s==='draft'?'orange':'gray'));
  async function parseJsonResponse(response, fallbackMessage){
    const contentType = response.headers.get('content-type') || '';
    const raw = await response.text();
    if(contentType.includes('application/json')){
      try{return raw ? JSON.parse(raw) : {};}
      catch(err){throw new Error('Réponse API invalide : JSON illisible.');}
    }
    const title = raw.match(/<title[^>]*>([^<]+)<\/title>/i)?.[1]?.trim();
    const isLoginPage = response.redirected || response.url.includes('/admin/login') || /Connexion|login/i.test(title||'');
    if(isLoginPage) throw new Error('Votre session administrateur a expiré. Rechargez la page puis reconnectez-vous.');
    throw new Error(title || fallbackMessage || 'Réponse serveur invalide : HTML reçu au lieu de JSON.');
  }
  async function billingApi(url, body){
    const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json','Accept':'application/json'},body:JSON.stringify(body||{})});
    const j=await parseJsonResponse(r,'Action impossible');
    if(!r.ok||!j.ok){const error=new Error(j.error||j.message||'Action impossible');error.details=j;throw error;}
    return j;
  }
  let billingLoadPromise = null;
  function load(){
    if(billingLoadPromise) return billingLoadPromise;
    billingLoadPromise = loadLocalBilling().finally(()=>{ billingLoadPromise = null; });
    return billingLoadPromise;
  }
  async function loadLocalBilling(){
    // The scheduled Qonto job/webhooks update the stored state. Reading an
    // open tab must not trigger another bank synchronization every 30 seconds.
    const r = await fetch(`/api/billing/trainee/${encodeURIComponent(traineeId)}/session/${encodeURIComponent(sessionId)}?local=1`,{headers:{'Accept':'application/json'}});
    const j = await parseJsonResponse(r,'Chargement impossible');
    if(!r.ok||!j.ok) throw new Error(j.error||'Chargement impossible');
    currentLines = j.lines || [];
    currentFinancialSummary = j.financial_summary || null;
    currentCpfWedofInvoice = j.cpf_wedof_invoice || null;
    render(currentLines);
    if (scheduleSection?.open) readBankSchedule();
    updateQuickInvoiceAction();
  }
  const billingSection = document.getElementById('conventionFinancementSection');
  let localTraineePollTimer;
  function scheduleLocalTraineePoll(immediate=false){
    clearTimeout(localTraineePollTimer);
    if(document.hidden || !billingSection?.open) return;
    if(immediate) load().catch(e=>{ box.textContent = e.message || 'Impossible de charger la facturation.'; });
    localTraineePollTimer=setTimeout(async()=>{try{if(!document.hidden && billingSection?.open) await load();}catch(e){/* retain current finance display */}scheduleLocalTraineePoll();},30000);
  }
  document.addEventListener('visibilitychange',()=>scheduleLocalTraineePoll(!document.hidden));
  window.refreshQontoInvoiceHistory = () => load().catch(e=>{ box.innerHTML = `<div class="qonto-error">${esc(e.message)}</div>`; });
  window.addEventListener('qonto-billing-refresh', async () => {
    // A read started before autosave can still return the old allocation.
    if (billingLoadPromise) await billingLoadPromise.catch(() => {});
    await window.refreshQontoInvoiceHistory();
  });
  function paymentStatusLabel(status){return ({not_applicable:'Non applicable',partially_paid:'Partiellement payé',paid:'Payé',partial:'Paiement partiel',failed:'Rejeté',unpaid:'Non payé',draft:'Brouillon',canceled:'Annulée',cancelled:'Annulée',unknown:'Inconnu',pending:'En attente'}[String(status||'').toLowerCase()]||status||'Inconnu');}

  function mandateState(lines){
    const signedStatuses = new Set(['accepted','approved','signed','validated','active','completed','success','succeeded']);
    const pendingStatuses = new Set(['pending','sent','created','waiting','waiting_signature','processing','in_progress']);
    const personalLines = lines.filter(l=>String([l.financingType,l.financingLabel,l.financeurName,l.financeur].join(' ')).toLowerCase().includes('personnel') || l.paymentMode === 'sepa_direct_debit');
    const statuses = personalLines.map(l=>String(l.qonto_mandate_status || l.qontoMandateStatus || l.mandateStatus || l.qontoPaymentGlobalStatus || '').toLowerCase());
    const hasSigned = personalLines.some(l=>l.qonto_mandate_signed_at || l.mandateSignedAt || signedStatuses.has(String(l.qonto_mandate_status || l.qontoMandateStatus || l.mandateStatus || '').toLowerCase()));
    const hasSent = hasSigned || personalLines.some(l=>{const status=String(l.qonto_mandate_status || l.qontoMandateStatus || l.mandateStatus || '').toLowerCase();return !['failed','rejected','cancelled','canceled','expired'].includes(status)&&(l.qonto_direct_debit_mandate_id || l.qontoMandateId || l.mandateId || (l.directDebitInstallments || []).length || pendingStatuses.has(status));});
    return {hasSent, hasSigned, statuses};
  }
  function lineHasValidatedMandate(line){
    const signedStatuses = new Set(['accepted','approved','signed','validated','active','completed','success','succeeded']);
    const status = String(line.qonto_mandate_status || line.qontoMandateStatus || line.mandateStatus || '').toLowerCase();
    return Boolean(line.qonto_mandate_signed_at || line.mandateSignedAt || signedStatuses.has(status));
  }
  function lineHasPendingMandate(line){
    const pendingStatuses = new Set(['pending','pending_signature','sent','created','waiting','waiting_signature','processing','in_progress']);
    const status = String(line.qonto_mandate_status || line.qontoMandateStatus || line.mandateStatus || '').toLowerCase();
    const hasMandate = Boolean(line.qonto_direct_debit_mandate_id || line.qontoMandateId || line.mandateId);
    const hasSignUrl = Boolean(line.sign_url || line.qonto_mandate_sign_url);
    return hasMandate && hasSignUrl && pendingStatuses.has(status) && !lineHasValidatedMandate(line);
  }
  function qontoScheduleState(lines){
    const sepaLines = lines.filter(l=>l.paymentMode === 'sepa_direct_debit' && lineHasValidatedMandate(l)
      &&(!l.paymentPlan?.qontoSchedulingOperation||l.paymentPlan.qontoSchedulingOperation.state==='completed'));
    const schedules = sepaLines
      .map(l=>Array.isArray(l.directDebitInstallments) ? l.directDebitInstallments : [])
      .filter(installments=>installments.length);
    const hasScheduledInQonto=schedules.length>0 && schedules.every(installments=>installments.every(installment=>Boolean(installment.qonto_direct_debit_subscription_id)));
    const needsQontoScheduling=sepaLines.some(line=>!line.financial_tracking_override?.enabled && logicalInstallmentsForLine(line).some(row=>!row.qonto_direct_debit_subscription_id && !['completed','paid','succeeded','success'].includes(String(row.status||'').toLowerCase())));
    return {hasScheduledInQonto, needsQontoScheduling};
  }
  function generatedCashPersonalInvoiceAmount(lines){
    return lines
      .filter(l=>{
        const label = String([l.financingType,l.financingLabel,l.financeurName,l.financeur].join(' ')).toLowerCase();
        const isPersonal = label.includes('personnel') || String(l.financingType || '').toUpperCase().includes('PERSONNEL');
        const isCash = l.paymentMode !== 'sepa_direct_debit';
        const hasInvoice = !!(l.qontoInvoiceId || l.qontoDraftId || l.invoiceGeneratedAt || ['draft','finalized','sent','paid'].includes(String(l.invoiceStatus || '').toLowerCase()));
        const isActive = !['cancelled','deleted'].includes(String(l.invoiceStatus || '').toLowerCase());
        return isPersonal && isCash && hasInvoice && isActive;
      })
      .reduce((total, line)=>total + lineAmount(line), 0);
  }
  function financingValidationFrom(c, lines){
    if(sheetContext.alternanceConvention) return {label:'Financement validé', tone:'green', icon:'✓'};
    if(financeValidationManualMode && financeValidationManualStatus === 'validated') return {label:'Financement validé', tone:'green', icon:'✓', manual:true};
    const epsilon = 0.01;
    if(c.montantCpf <= epsilon && c.montantPersonnel <= epsilon && c.montantAutre <= epsilon) return {label:'Financement à valider', tone:'gray', icon:'⌛'};
    const fullyFunded = c.prixFormation > epsilon && c.totalFinancement + epsilon >= c.prixFormation;
    const trackedAmountFullyPaid = c.objectifFacturation > epsilon && c.resteAPayer <= 0;
    if(c.montantAutre > epsilon && fullyFunded && trackedAmountFullyPaid) return {label:'Financement validé', tone:'green', icon:'✓'};
    if(c.montantPersonnel > epsilon){
      if(generatedCashPersonalInvoiceAmount(lines) + epsilon >= c.montantPersonnel) return {label:'Financement validé', tone:'green', icon:'✓'};
      const mandate = mandateState(lines);
      if(mandate.hasSigned) return {label:'Financement validé', tone:'green', icon:'✓'};
      if(mandate.hasSent) return {label:'Mandat de prélèvement en cours de validation', tone:'orange', icon:'⚠'};
      return {label:'Financement à valider', tone:'gray', icon:'⌛'};
    }
    if(c.prixFormation > epsilon && c.montantCpf + epsilon >= c.prixFormation && c.montantPersonnel <= epsilon && c.montantAutre <= epsilon) return {label:'Financement validé', tone:'green', icon:'✓'};
    return {label:'Financement à valider', tone:'gray', icon:'⌛'};
  }
  function syncFinancementStatusIfValidated(state){
    if(state.tone !== 'green' || currentFinancementStatus === 'validated' || financeStatusSyncInFlight) return;
    financeStatusSyncInFlight = true;
    updateTrainee({financement_status:'validated'})
      .then(()=>{ currentFinancementStatus = 'validated'; })
      .catch((error)=>{ console.error('Synchronisation statut financement impossible', error); })
      .finally(()=>{ financeStatusSyncInFlight = false; });
  }
  function applyFinancingValidationState(state){
    if(!financeValidationStatus) return;
    financeValidationStatus.className = `finance-validation-status finance-validation-status--${state.tone}`;
    financeValidationStatus.innerHTML = `<span class="finance-validation-status__icon">${esc(state.icon)}</span><span class="finance-validation-status__label">${esc(state.label)}</span>${state.manual?'<span class="finance-validation-status__manual">manuel</span>':''}`;
    financeValidationForceBtn?.toggleAttribute('disabled', state.manual);
    if(financeValidationAutoBtn) financeValidationAutoBtn.style.display = state.manual ? '' : 'none';
  }
  function renderFinancingValidation(c, lines){
    const state = financingValidationFrom(c, lines);
    applyFinancingValidationState(state);
    syncFinancementStatusIfValidated(state);
  }
  const isoToday=()=>{const d=new Date();d.setMinutes(d.getMinutes()-d.getTimezoneOffset());return d.toISOString().slice(0,10);};
  function addDays(date,days){const d=new Date(date+'T00:00:00');d.setDate(d.getDate()+days);return d.toISOString().slice(0,10);}
  function addMonths(date, months){const d=new Date(date+'T00:00:00'); const day=d.getDate(); d.setMonth(d.getMonth()+months); if(d.getDate()!==day)d.setDate(0); return d.toISOString().slice(0,10);}
  function debitCutoffDate(line=currentLine){const limit=line?.examDate||line?.dateEnd||line?.dateStart||''; return limit ? addDays(String(limit).slice(0,10),-3) : '';}
  function maxInstallmentsFor(first,line=currentLine){const cutoff=debitCutoffDate(line); if(!first||!cutoff||first>cutoff)return 0; let count=0,next=first; while(next<=cutoff&&count<60){count++; next=addMonths(first,count);} return count;}
  function defaultFirstDebitDate(line=currentLine){const recommended=addDays(isoToday(),7), cutoff=debitCutoffDate(line); return cutoff&&recommended>cutoff?cutoff:recommended;}
  function splitInstallments(total,count){count=Math.max(1,Number(count||1)); const cents=Math.round(Number(total||0)*100), base=Math.floor(cents/count); return Array.from({length:count},(_,i)=>(base+(i===count-1?cents-base*count:0))/100);}
  function scheduleRows(total,count,first){return splitInstallments(total,count).map((amount,i)=>({date:addMonths(first,i),amount,status:'scheduled'}));}
  function rebalanceScheduleAmounts(){const rows=[...document.querySelectorAll('[data-installment-row]')], amounts=splitInstallments(SepaMandateAmount.total(),rows.length); rows.forEach((row,i)=>{const input=row.querySelector('[data-installment-amount]'); if(input)input.value=amounts[i].toFixed(2);});}
  function rebuildInstallmentOptions(selected){const select=document.getElementById('installments'); if(!select)return; const first=document.getElementById('firstDebitDate')?.value||defaultFirstDebitDate(); const max=maxInstallmentsFor(first); select.innerHTML=''; if(max<1){select.append(new Option('0', '0', true, true)); return;} for(let i=1;i<=max;i++)select.append(new Option(String(i),String(i),false,i===Math.min(Number(selected||max),max)));}
  function renderSchedulePreview(){const box=document.getElementById('installmentPreview'); if(!box||!currentLine)return; const mode=document.querySelector('input[name=paymentMode]:checked')?.value||'cash'; const sepaFields=document.getElementById('sepaPaymentFields'); if(sepaFields)sepaFields.style.display=mode==='cash'?'none':''; if(mode==='cash'){box.innerHTML='<div class="hint">Paiement comptant : aucune échéance SEPA.</div>'; return;} const first=document.getElementById('firstDebitDate')?.value||defaultFirstDebitDate(); const count=Number(document.getElementById('installments')?.value||0); const cutoff=debitCutoffDate(); if(!count){box.innerHTML=`<div class="billing-modal-error">Aucune échéance possible${cutoff?` avant le ${esc(formatIsoDateFr(cutoff))}`:''}. Passez en comptant ou modifiez la date de premier prélèvement.</div>`; return;} box.innerHTML=scheduleRows(SepaMandateAmount.total(),count,first).map((r,i)=>`<div class="kv" data-installment-row><div style="display:flex;justify-content:space-between;gap:8px;align-items:center;"><b>Échéance ${i+1}</b><button type="button" class="btn btn-outline" data-remove-installment style="padding:4px 8px;">Supprimer</button></div><div class="label">Date</div><input type="date" data-installment-date value="${esc(r.date)}" max="${esc(cutoff)}"><div class="label">Montant</div><input type="number" data-installment-amount min="0" step="0.01" value="${r.amount.toFixed(2)}"></div>`).join('')+`<div class="hint">Échéances calculées automatiquement jusqu’à 3 jours avant la date limite (examen ou fin de session)${cutoff?` (${esc(formatIsoDateFr(cutoff))})`:''}. Les dates et montants restent modifiables.</div>`; box.querySelectorAll('[data-remove-installment]').forEach(btn=>btn.onclick=()=>{btn.closest('[data-installment-row]')?.remove(); const rows=box.querySelectorAll('[data-installment-row]').length; const select=document.getElementById('installments'); if(select){rebuildInstallmentOptions(rows); select.value=String(rows);} rebalanceScheduleAmounts();});}
  function getPaymentPlanPayload(){return SepaMandateAmount.plan(modalMessage);}
  function installmentDate(installment){return String(installment?.date||installment?.due_date||'').slice(0,10);}
  function installmentIsRejected(installment){return ['failed','returned','rejected','refunded','declined'].includes(String(installment?.status||'').toLowerCase());}
  function installmentRejectionTreated(installment){return Boolean(installment?.rejection_treated||installment?.rejection_treated_at);}
  function installmentCountsTowardSchedule(installment){return !installment?.qonto_projection_only&&!installment?.tracking_removed_at&&!installment?.excluded_from_schedule_totals&&!installmentRejectionTreated(installment);}
  function installmentSchedulePosition(installment,fallback=1){const value=Number(installment?.schedule_index||installment?.index||fallback);return Number.isFinite(value)&&value>0?value:fallback;}
  function installmentAttemptTime(installment){return String(installment?.created_at||installment?.reprogrammed_at||installment?.updated_at||'');}
  function installmentAttemptAuthority(installment){const status=String(installment?.status||'').toLowerCase();if(['completed','paid','succeeded','success'].includes(status))return 4;if(installmentIsRejected(installment))return 3;if(['cancelled','canceled'].includes(status))return 2;return 1;}
  function installmentRankAfter(candidate,current){for(let i=0;i<candidate.length;i++){if(candidate[i]===current[i])continue;return candidate[i]>current[i];}return false;}
  function currentInstallmentForSlot(candidates){const attempts=new Map();candidates.forEach(({item,order})=>{const subscription=String(item?.qonto_direct_debit_subscription_id||''),key=subscription?`qonto:${subscription}`:`row:${order}`,current=attempts.get(key),candidateRank=[installmentAttemptAuthority(item),Number(Boolean(item?.qonto_direct_debit_collection_id)),String(item?.updated_at||''),order],currentRank=current?[installmentAttemptAuthority(current.item),Number(Boolean(current.item?.qonto_direct_debit_collection_id)),String(current.item?.updated_at||''),current.order]:null;if(!current||installmentRankAfter(candidateRank,currentRank))attempts.set(key,{item,order});});const rows=[...attempts.values()],paid=rows.filter(({item})=>['completed','paid','succeeded','success'].includes(String(item?.status||'').toLowerCase())),pool=paid.length?paid:rows;return pool.sort((a,b)=>installmentAttemptTime(a.item).localeCompare(installmentAttemptTime(b.item))||a.order-b.order).at(-1)?.item;}
  function logicalInstallmentsForLine(line){const items=Array.isArray(line?.directDebitInstallments)?line.directDebitInstallments:[],slots=new Map();items.forEach((item,index)=>{if(!installmentCountsTowardSchedule(item))return;const position=installmentSchedulePosition(item,index+1);if(!slots.has(position))slots.set(position,[]);slots.get(position).push({item,order:index+1});});return [...slots.entries()].sort((a,b)=>a[0]-b[0]).map(([,candidates])=>currentInstallmentForSlot(candidates)).filter(Boolean);}
  function installmentScheduleTotal(line,items=Array.isArray(line?.directDebitInstallments)?line.directDebitInstallments:[]){
    if(line?.financial_tracking_override?.source==='inline_schedule' || items.some(row=>row.qonto_projection_only) ||
       (items.some(row=>row.qonto_schedule_bounded) && items.every(row=>row.qonto_direct_debit_subscription_id && !row.is_rejection_retry))){
      return logicalInstallmentsForLine(line).length;
    }
    const paymentPlan=line?.paymentPlan||{},paymentSchedule=Array.isArray(paymentPlan.schedule)?paymentPlan.schedule:[],normalized=paymentSchedule.length||Number(paymentPlan.installments||0),frequencies=new Map();items.forEach(item=>{let total=Number(item?.schedule_total||0);if(!total){const match=String(item?.reference||'').match(/[ée]ch[ée]ance\s+\d+\s*\/\s*(\d+)/i);total=Number(match?.[1]||0);}if(total>0)frequencies.set(total,(frequencies.get(total)||0)+1);});const explicit=[...frequencies.entries()].sort((a,b)=>b[1]-a[1]||a[0]-b[0])[0]?.[0]||0,stored=Number(line?.sepa_payment_plan?.total_installments||0),base=Math.max(0,...items.map((item,index)=>item?.is_rejection_retry?0:installmentSchedulePosition(item,index+1))),effective=logicalInstallmentsForLine(line).length;return normalized||base||explicit||stored||effective;}
  function installmentScheduleContext(line){const items=Array.isArray(line?.directDebitInstallments)?line.directDebitInstallments:[],effective=logicalInstallmentsForLine(line);return {items,effective,current:new Set(effective),total:installmentScheduleTotal(line,items)};}
  function installmentStatusLabel(installment){if(installment?.tracking_removed_at)return 'Supprimée du suivi';const value=String(installment?.status||'scheduled').toLowerCase();if(installmentIsRejected(installment)&&installmentRejectionTreated(installment))return 'Rejet traité';if(['completed','paid','succeeded','success'].includes(value))return 'Payé';if(installmentIsRejected(installment))return 'Rejeté';if(installment?.tracking_pending_qonto)return 'À mettre à jour dans Qonto';if(value==='scheduled'&&installment?.manual_tracking_entry)return 'Programmé';return installment?.qonto_direct_debit_subscription_id?'Programmé':'À venir';}
  function installmentFailureReasonLabel(reason){const value=String(reason||'').trim().toLowerCase();const labels={blocked_account:'Compte bancaire bloqué',insufficient_funds:'Solde insuffisant',closed_account:'Compte bancaire clôturé',invalid_account:'Coordonnées bancaires invalides',bank_account_closed:'Compte bancaire clôturé',revoked_mandate:'Mandat de prélèvement révoqué',no_mandate:'Mandat de prélèvement absent',mandate_not_found:'Mandat de prélèvement introuvable',refused_by_bank:'Prélèvement refusé par la banque',debtor_dispute:'Prélèvement contesté par le titulaire',duplicate:'Prélèvement en double',regulatory_reason:'Rejet pour raison réglementaire',technical_error:'Erreur technique bancaire'};return labels[value]||(value?'Motif bancaire non répertorié':'');}
  function renderScheduleModal(line){
    const items=(line.initialDebitSchedule || []).map(row=>({...row,line}));
    return `<div class="billing-modal-head"><h2>Échéancier initial</h2><button class="billing-modal-close" type="button" data-modal-close aria-label="Fermer">✕</button></div>${initialScheduleSummary([line],items)}${initialTable(items)}<div class="billing-modal-actions"><button class="btn btn-outline" data-modal-close>Fermer</button></div>`;
  }
  function closeBillingModal(){document.querySelectorAll('.billing-modal-overlay').forEach(m=>m.remove());currentLine=null;modalLoading=false;}
  function qontoInfoCompletionUrl(line=currentLine){const sid=line?.sessionId||sheetContext.sessionId,tid=line?.traineeId||line?.studentId||sheetContext.traineeId;return sid&&tid?`/admin/sessions/${encodeURIComponent(sid)}/stagiaires/${encodeURIComponent(tid)}#conventionFinancementSection`:'';}
function isQontoIncompleteClientError(text){return /informations client incomplètes/i.test(String(text||''));}
function modalMessage(text,type='error'){const msg=document.getElementById('modalMsg');if(!msg)return;msg.className=type==='success'?'billing-modal-success':'billing-modal-error';if(type==='error'&&isQontoIncompleteClientError(text)){const url=qontoInfoCompletionUrl();const action=url?`<div class="billing-modal-actions" style="justify-content:flex-start;margin-top:12px;"><a class="btn btn-primary" href="${esc(url)}" data-qonto-info-completion>Compléter les informations</a></div>`:'';msg.innerHTML=`<div>${esc(text)}</div>${action}`;return;}msg.textContent=text;}
  function isOtherFinancingLine(line){return String(line?.financingType||line?.typeFinanceur||'').toUpperCase().includes('AUTRE');}
  function invoiceRecipientFields(line){
    if(!isOtherFinancingLine(line))return '';
    return `<div class="qonto-invoice-card" id="otherInvoiceRecipient" style="margin-top:14px;"><div class="qonto-title">Entreprise à facturer</div><div class="muted" style="margin-bottom:12px;">La facture et le mandat de prélèvement seront établis au nom de cette entreprise, et non du stagiaire.</div><div class="billing-modal-grid"><label><span class="label">Nom de l’entreprise *</span><input id="invoiceCompanyName" required value="${esc(line.companyName||line.clientName||'')}"></label><label><span class="label">Email de facturation (facultatif)</span><input id="invoiceCompanyEmail" type="email" value="${esc(line.clientEmail||'')}"><span class="invoice-notes-hint">Sans email, la facture pourra être téléchargée puis envoyée manuellement.</span></label><label><span class="label">Adresse *</span><input id="invoiceCompanyAddress" required value="${esc(line.clientAddress||'')}"></label><label><span class="label">Code postal *</span><input id="invoiceCompanyZipCode" required value="${esc(line.clientZipCode||'')}"></label><label><span class="label">Ville *</span><input id="invoiceCompanyCity" required value="${esc(line.clientCity||'')}"></label><label><span class="label">SIRET *</span><input id="invoiceCompanySiret" inputmode="numeric" required value="${esc(line.siret||'')}"></label></div><label class="invoice-notes-field" for="invoiceNotes"><span class="label">Informations à faire apparaître sur la facture</span><span class="invoice-notes-hint">Ajoutez les références utiles qui seront visibles sur le document.</span><textarea id="invoiceNotes" rows="3" placeholder="Ex. : numéro de dossier, référence de commande…">${esc(line.invoiceNotes||'')}</textarea></label></div>`;
  }
  function getInvoiceRecipientPayload(){
    if(!isOtherFinancingLine(currentLine))return null;
    const value=id=>String(document.getElementById(id)?.value||'').trim();
    const recipient={companyName:value('invoiceCompanyName'),email:value('invoiceCompanyEmail'),address:value('invoiceCompanyAddress'),zipCode:value('invoiceCompanyZipCode'),city:value('invoiceCompanyCity'),siret:value('invoiceCompanySiret'),invoiceNotes:value('invoiceNotes')};
    if(!recipient.companyName||!recipient.address||!recipient.zipCode||!recipient.city||!recipient.siret){modalMessage('Renseignez le nom, le SIRET et l’adresse complète de l’entreprise à facturer.','error');return false;}
    if(!/^\d{14}$/.test(recipient.siret.replace(/[\s.-]/g,''))){modalMessage('Le SIRET de l’entreprise doit contenir exactement 14 chiffres.','error');return false;}
    return recipient;
  }
  function hasSepaPaymentPlan(line, paymentPlan){return String(paymentPlan?.paymentMode||paymentPlan?.mode||line?.paymentMode||'cash')==='sepa'||String(line?.paymentMode||'')==='sepa_direct_debit'||(Array.isArray(line?.directDebitInstallments)&&line.directDebitInstallments.length>0);}
  function createdInvoiceMessage(line, paymentPlan){const isFinal=['finalized','sent','paid'].includes(String(line.invoiceStatus||'').toLowerCase());const sepa=hasSepaPaymentPlan(line,paymentPlan);if(sepa)return isFinal?'Facture définitive générée et mandat de prélèvement créé.':'Brouillon créé et mandat de prélèvement créé. Vous pouvez maintenant consulter la facture ou synchroniser le paiement.';return isFinal?'Facture définitive générée avec paiement comptant. Vous pouvez maintenant consulter la facture ou synchroniser le paiement.':'Brouillon créé avec paiement comptant. Vous pouvez maintenant consulter la facture ou synchroniser le paiement.';}
  function renderInvoiceModalContent(line, created=false, paymentPlan=null){
    if(lineHasExternalInvoice(line))return `<div class="billing-modal-head"><h2>Facture générée ailleurs</h2><button class="billing-modal-close" type="button" data-modal-close aria-label="Fermer">✕</button></div><div class="billing-modal-existing">Cette facture est déjà enregistrée comme générée ailleurs. Aucune nouvelle facture n’est nécessaire.</div><p>Le téléchargement sera disponible après rattachement de la facture Qonto.</p><div class="billing-modal-actions"><button type="button" class="btn btn-outline" data-modal-close>Fermer</button></div>`;
    const vat=Number(line.vatRate||0), totalTtc=Number(line.amountTTC||line.amount||0), totalHt=vat?totalTtc/(1+vat/100):totalTtc, totalTva=totalTtc-totalHt, hasInvoice=!!(line.qontoInvoiceId||line.qontoDraftId), completionUrl=qontoInfoCompletionUrl(line), completionButton=completionUrl?`<a class="btn btn-outline" href="${esc(completionUrl)}" data-qonto-info-completion>Compléter les informations</a>`:'';
    const supplement = !hasInvoice && line.financingType === 'PERSONNEL' && line.invoicePartIndex > 1;
    const previous = supplement ? currentLines.filter(row =>
      row.financingType === line.financingType && row.financingRef === line.financingRef &&
      (row.invoicePartIndex || 1) < line.invoicePartIndex && lineCountsAsInvoiced(row)) : [];
    const detail = previous.map(row => `${esc(row.qontoInvoiceNumber || 'Facture')} (${fmtMoney(lineAmount(row))})`).join(', ');
    const title = supplement ? 'Facture complémentaire' : 'Vérification avant création Qonto';
    const help = supplement
      ? `${detail ? 'Déjà facturé · ' + detail + '. ' : ''}Il reste ${fmtMoney(totalTtc)} à facturer sur le financement personnel. Les factures précédentes restent inchangées.`
      : 'Vérifiez les informations et le mode de paiement avant de confirmer la création de la facture définitive.';
    return `<div class="billing-modal-head"><div><h2>${title}</h2><div class="muted">${help}</div><span class="billing-modal-step">Étape 1 · Récapitulatif</span></div><button class="billing-modal-close" type="button" data-modal-close aria-label="Fermer">✕</button></div>${hasInvoice?'<div class="billing-modal-existing">Une facture existe déjà pour cette ligne.</div>':''}
      ${hasInvoice||isCpfQontoLine(line)?'':InvoiceAmount.controls(line)}
      <div class="billing-modal-summary"><p><strong>Stagiaire :</strong> ${esc(line.traineeFirstName)} ${esc(line.traineeLastName)}</p><p><strong>Formation :</strong> ${esc(line.formationName)}</p><p><strong>Session / nom pédagogique :</strong> ${esc(line.sessionName||line.formationName)}</p><p><strong>Dates :</strong> ${esc(line.dateLabel)}</p><p><strong>Financeur :</strong> ${esc(line.financeurName||line.financingLabel||line.financingType)}</p><p><strong>Montant du financement :</strong> ${fmtMoney(line.fundingTotalCents == null ? totalTtc : line.fundingTotalCents/100)}</p><p><strong>Numéro facture :</strong> ${esc(line.qontoInvoiceNumber||line.qontoInvoiceId||line.qontoDraftId||'En attente')}</p><p><strong>Statut facture :</strong> ${label(line.invoiceStatus)}</p><p><strong>Statut paiement :</strong> ${paymentStatusLabel(line.paymentStatus)}</p></div>${isCpfQontoLine(line)?'<div class="billing-modal-success">Client CPF pré-rempli automatiquement</div>':''}<div class="billing-modal-grid"><div class="kv"><b>Total HT</b><br><span id="invoiceTotalHt">${fmtMoney(totalHt)}</span></div><div class="kv"><b>TVA / exonération</b><br>${vat}% · <span id="invoiceVat">${fmtMoney(totalTva)}</span></div><div class="kv"><b>Total TTC</b><br><span id="invoiceTotalTtc">${fmtMoney(totalTtc)}</span></div><div class="kv"><b>Client</b><br>${esc(line.clientName||'')}</div></div>${invoiceRecipientFields(line)}<div class="qonto-invoice-card" style="margin-top:14px;"><div class="qonto-title">Mode de paiement</div><label><input type="radio" name="paymentMode" value="cash" checked> Comptant</label><br><label><input type="radio" name="paymentMode" value="sepa"> Prélèvement SEPA en plusieurs fois</label><div id="sepaPaymentFields" class="billing-modal-grid"><div><div class="label">Nombre d’échéances possibles</div><select id="installments"></select></div><div><div class="label">Date du premier prélèvement</div><input id="firstDebitDate" type="date" value="${esc(defaultFirstDebitDate(line))}" max="${esc(debitCutoffDate(line))}"></div><div><div class="label">Fréquence</div><input value="Mensuelle" disabled></div></div><div id="installmentPreview" class="billing-modal-grid"></div></div><div id="modalMsg" class="${created?'billing-modal-success':''}">${created?(['finalized','sent','paid'].includes(String(line.invoiceStatus||'').toLowerCase())?'Facture définitive générée et mandat de prélèvement créé.':'Brouillon créé et mandat de prélèvement créé. Vous pouvez maintenant consulter la facture ou synchroniser le paiement.'):''}</div><div class="billing-modal-actions"><button type="button" class="btn btn-outline" data-modal-close>Fermer</button>${!hasInvoice?completionButton:''}${hasInvoice?`<a class="btn btn-outline" href="/admin/qonto/invoices/${encodeURIComponent(line.qontoInvoiceId||line.qontoDraftId||"")}/pdf" target="_blank" rel="noopener">Voir la facture</a>`:`<button type="button" class="btn btn-primary" id="openInvoiceDecision">Continuer</button>`}</div>`;
  }
  function bindModalCloseButtons(){document.querySelectorAll('[data-modal-close]').forEach(btn=>btn.onclick=closeBillingModal);}
  function renderQontoTransmission(kind){const title=kind==='mandate'?'Mandat de prélèvement en cours de transmission':(kind==='reschedule'?'Nouveau prélèvement en cours de transmission':'Facture en cours de transmission');return `<div class="qonto-result qonto-result--loading" role="status" aria-live="polite"><div class="qonto-result__brand">QONTO</div><div class="qonto-result__loader" aria-hidden="true"><span></span><span></span><span></span></div><div class="qonto-result__eyebrow">Transmission sécurisée</div><h2>${title}</h2><p>Nous envoyons les informations à Qonto et attendons sa confirmation. Ne fermez pas cette fenêtre.</p><div class="qonto-result__progress"><span></span></div></div>`;}
  function renderQontoSuccess(kind, reference, line, remainingCents=0){const mandate=kind==='mandate',rum=String(line?.qonto_mandate_rum||'').trim(),invoiceWithMandate=!mandate&&line?.paymentMode==='sepa_direct_debit'&&rum,title=mandate?'Mandat de prélèvement créé avec succès':(invoiceWithMandate?'Facture et mandat créés avec succès':'Facture créée avec succès'),label=mandate?'Numéro RUM':'Numéro de facture',safeReference=esc(reference||'Confirmation Qonto reçue'),invoiceReference=`<div class="qonto-result__reference"><span>${label}</span><strong>${safeReference}</strong></div>`,mandateReference=invoiceWithMandate?`<div class="qonto-result__reference"><span>Numéro RUM du mandat</span><strong>${esc(rum)}</strong></div>`:'',message=invoiceWithMandate?'Qonto a confirmé la création de la facture et du mandat de prélèvement. Le RUM a été ajouté automatiquement à la stratégie de financement.':'Qonto a confirmé la création. Cette référence est enregistrée automatiquement dans le dossier du stagiaire.',pdf=!mandate&&line?.qontoInvoiceId?`<a class="btn btn-outline" href="/admin/qonto/invoices/${encodeURIComponent(line.qontoInvoiceId)}/pdf" target="_blank" rel="noopener">Voir la facture</a>`:'';return `<div class="qonto-result qonto-result--success" role="status" aria-live="polite"><button class="billing-modal-close qonto-result__close" type="button" data-modal-close aria-label="Fermer">✕</button><div class="qonto-result__brand">QONTO</div><div class="qonto-result__check" aria-hidden="true">✓</div><div class="qonto-result__eyebrow">Confirmation reçue</div><h2>${title}</h2><p>${message}</p>${invoiceReference}${mandateReference}${remainingCents>0?`<p><strong>Reste à facturer : ${fmtMoney(remainingCents/100)}</strong></p>`:''}<div class="billing-modal-actions">${pdf}<button type="button" class="btn btn-primary" data-modal-close>Terminer</button></div></div>`;}
  function renderQontoRescheduleSuccess(result){const count=Number(result?.count||1),dates=(Array.isArray(result?.collectionDates)?result.collectionDates:[result?.collectionDate]).filter(Boolean).map(formatIsoDateFr),ids=Array.isArray(result?.subscriptionIds)?result.subscriptionIds.filter(Boolean):[],title=count>1?'Nouveaux prélèvements mis en place avec succès':'Nouveau prélèvement mis en place avec succès';return `<div class="qonto-result qonto-result--success" role="status" aria-live="polite"><button class="billing-modal-close qonto-result__close" type="button" data-modal-close aria-label="Fermer">✕</button><div class="qonto-result__brand">QONTO</div><div class="qonto-result__check" aria-hidden="true">✓</div><div class="qonto-result__eyebrow">Confirmation reçue</div><h2>${title}</h2><p>Qonto a confirmé la programmation. Le rejet initial est maintenant marqué comme traité et le nouveau prélèvement apparaît dans l’échéancier.</p><div class="qonto-result__reference"><span>Date${dates.length>1?'s':''} des nouveaux prélèvements</span><strong>${esc(dates.join(' · ')||'Confirmée par Qonto')}</strong></div>${ids.length?`<div class="qonto-result__reference"><span>Référence${ids.length>1?'s':''} Qonto</span><strong>${esc(ids.join(' · '))}</strong></div>`:''}<div class="billing-modal-actions"><button type="button" class="btn btn-primary" data-modal-close>Terminer</button></div></div>`;}
  function renderQontoRescheduleError(message){return `<div class="qonto-result qonto-result--error" role="alert"><button class="billing-modal-close qonto-result__close" type="button" data-modal-close aria-label="Fermer">✕</button><div class="qonto-result__brand">QONTO</div><div class="qonto-result__error" aria-hidden="true">!</div><div class="qonto-result__eyebrow">Transmission interrompue</div><h2>Le nouveau prélèvement n’a pas pu être confirmé</h2><p>${esc(message||'Reprogrammation impossible pour le moment.')}</p><div class="billing-modal-actions"><button type="button" class="btn btn-outline" data-modal-close>Fermer</button></div></div>`;}
  function bindInvoiceModalControls() {
    bindModalCloseButtons();
    if (lineHasGeneratedInvoice(currentLine)) return;
    SepaMandateAmount.mount(currentLine, rebalanceScheduleAmounts);
    document.getElementById('openInvoiceDecision').onclick = showFinalDecision;
    rebuildInstallmentOptions();
    document.getElementById('firstDebitDate')?.addEventListener('change', () => {
      rebuildInstallmentOptions();
      renderSchedulePreview();
    });
    document.getElementById('installments')?.addEventListener('change', renderSchedulePreview);
    document.querySelectorAll('input[name=paymentMode]').forEach(el => el.addEventListener('change', renderSchedulePreview));
    InvoiceAmount.bind(currentLine, renderSchedulePreview);
  }
  function decisionCard(question, yesId, noId, help){return `<div class="qonto-invoice-card" style="margin-top:16px;background:linear-gradient(135deg,#eef6ff,#ffffff);border:1px solid #bfdbfe;box-shadow:0 18px 45px rgba(37,99,235,.12);"><div class="qonto-title" style="font-size:20px;margin-bottom:8px;">${esc(question)}</div>${help?`<div class="muted" style="margin-bottom:16px;">${esc(help)}</div>`:''}<div class="billing-modal-actions" style="justify-content:flex-start;margin-top:10px;"><button type="button" class="btn btn-primary" id="${yesId}">Oui</button><button type="button" class="btn btn-outline" id="${noId}">Non</button></div></div>`;}
  function showFinalDecision() {
    const review = InvoiceAmount.confirmation(currentLine, modalMessage);
    if (!review || getInvoiceRecipientPayload() === false || !getPaymentPlanPayload()) return;
    const msg = document.getElementById('modalMsg');
    msg.className = '';
    msg.innerHTML = decisionCard(review.question, 'confirmFinalYes', 'confirmFinalNo', review.help);
    document.getElementById('confirmFinalYes').onclick = createCurrentInvoice;
    document.getElementById('confirmFinalNo').onclick = () => msg.replaceChildren();
  }
  function openGenerateInvoiceModal(line){if(lineHasExternalInvoice(line)){showQontoFeedback('Cette facture est déjà générée ailleurs. Aucune nouvelle facture n’est nécessaire.');return;}currentLine=line;document.body.insertAdjacentHTML('beforeend',`<div class="billing-modal-overlay no-print" role="dialog" aria-modal="true"><div class="billing-modal">${renderInvoiceModalContent(line)}</div></div>`);bindInvoiceModalControls();}
  function openCreateMandateModal(line){currentLine=line;document.body.insertAdjacentHTML('beforeend',`<div class="billing-modal-overlay no-print" role="dialog" aria-modal="true"><div class="billing-modal"><div class="billing-modal-head"><div><h2>Créer un mandat de prélèvement</h2><div class="muted">Crée le client Qonto si nécessaire, le mandat SEPA et son lien de signature, sans créer de facture.</div></div><button class="billing-modal-close" type="button" data-modal-close aria-label="Fermer">✕</button></div>${invoiceRecipientFields(line)}<div class="billing-modal-grid"><div><div class="label">Nombre d’échéances</div><select id="installments"></select></div><div><div class="label">Date du premier prélèvement</div><input id="firstDebitDate" type="date" value="${esc(defaultFirstDebitDate(line))}" max="${esc(debitCutoffDate(line))}"></div></div><input type="radio" name="paymentMode" value="sepa" checked hidden><div id="installmentPreview" class="billing-modal-grid"></div><div id="modalMsg"></div><div class="billing-modal-actions"><button type="button" class="btn btn-outline" data-modal-close>Fermer</button><button type="button" class="btn btn-primary" id="confirmCreateMandate">Créer le mandat de prélèvement</button></div></div></div></div>`);bindModalCloseButtons();SepaMandateAmount.mount(line, rebalanceScheduleAmounts);rebuildInstallmentOptions((line.directDebitInstallments||[]).length||undefined);document.getElementById('firstDebitDate')?.addEventListener('change',()=>{rebuildInstallmentOptions();renderSchedulePreview();});document.getElementById('installments')?.addEventListener('change',renderSchedulePreview);renderSchedulePreview();document.getElementById('confirmCreateMandate').onclick=createCurrentMandate;}
  function rejectedInstallments(){
    return currentLines.flatMap(line=>(line.directDebitInstallments||[]).map((installment,index)=>({line,installment,index})))
      .filter(({line,installment,index})=>installmentIsRejected(installment) && !installmentRejectionTreated(installment) && !line.debitRejectionReview?.treatedIndices?.includes(index));
  }
  function openRescheduleRejectedDebitModal(){
    const rejected=rejectedInstallments();
    if(!rejected.length)return;
    const minDate=new Date();minDate.setDate(minDate.getDate()+1);
    const minIso=minDate.toISOString().slice(0,10);
    const rows=rejected.map((item,i)=>`<div class="kv" data-rejected-debit-row="${i}" style="display:grid;grid-template-columns:auto minmax(180px,1fr) minmax(130px,.45fr) minmax(150px,.5fr);gap:12px;align-items:center"><input type="checkbox" data-rejected-debit-check checked aria-label="Sélectionner le prélèvement du ${esc(formatIsoDateFr(installmentDate(item.installment)))}"><div><b>${esc(formatIsoDateFr(installmentDate(item.installment)))}</b><div class="muted">Montant rejeté : ${fmtMoney(item.installment.amount)}</div></div><label><span class="label">Montant à prélever</span><input type="number" data-rejected-debit-amount min="0.01" step="0.01" value="${Number(item.installment.amount||0).toFixed(2)}" required></label><label><span class="label">Nouvelle date</span><input type="date" data-rejected-debit-date min="${minIso}" value="${minIso}" required></label></div>`).join('');
    document.body.insertAdjacentHTML('beforeend',`<div class="billing-modal-overlay no-print" role="dialog" aria-modal="true"><div class="billing-modal"><div class="billing-modal-head"><div><h2>Reprogrammer des prélèvements</h2><div class="muted">Sélectionnez les prélèvements rejetés, puis indiquez une date et un montant pour chacun.</div></div><button class="billing-modal-close" type="button" data-modal-close aria-label="Fermer">✕</button></div><div style="display:grid;gap:10px;margin-top:16px">${rows}</div><div id="modalMsg"></div><div class="billing-modal-actions"><button type="button" class="btn btn-outline" data-modal-close>Annuler</button><button type="button" class="btn btn-primary" id="confirmRescheduleRejectedDebit">Reprogrammer la sélection</button></div></div></div>`);
    bindModalCloseButtons();
    document.querySelectorAll('[data-rejected-debit-check]').forEach(check=>check.addEventListener('change',()=>{check.closest('[data-rejected-debit-row]')?.querySelectorAll('[data-rejected-debit-amount],[data-rejected-debit-date]').forEach(input=>input.disabled=!check.checked);}));
    document.getElementById('confirmRescheduleRejectedDebit').onclick=async()=>{
      const items=[...document.querySelectorAll('[data-rejected-debit-row]')].filter(row=>row.querySelector('[data-rejected-debit-check]')?.checked).map(row=>{const selected=rejected[Number(row.dataset.rejectedDebitRow)],installment=selected.installment;return {lineId:selected.line.id,installmentIndex:selected.index,subscriptionId:installment.qonto_direct_debit_subscription_id||'',collectionId:installment.qonto_direct_debit_collection_id||'',dueDate:installmentDate(installment),amount:Number(row.querySelector('[data-rejected-debit-amount]')?.value),collectionDate:row.querySelector('[data-rejected-debit-date]')?.value||''};});
      if(!items.length){modalMessage('Sélectionnez au moins un prélèvement rejeté.','error');return;}
      if(items.some(item=>!Number.isFinite(item.amount)||item.amount<=0)){modalMessage('Indiquez un montant supérieur à zéro pour chaque prélèvement sélectionné.','error');return;}
      if(items.some(item=>!item.collectionDate)){modalMessage('Choisissez une nouvelle date pour chaque prélèvement sélectionné.','error');return;}
      const button=document.getElementById('confirmRescheduleRejectedDebit');button.disabled=true;button.textContent='Reprogrammation…';
      const modal=document.querySelector('.billing-modal');modalLoading=true;modal.innerHTML=renderQontoTransmission('reschedule');
      try{const result=await billingApi('/api/billing/reschedule-rejected-debit',{items,source:'admin_trainee'});await load();modal.innerHTML=renderQontoRescheduleSuccess(result);bindModalCloseButtons();}
      catch(error){modal.innerHTML=renderQontoRescheduleError(error.message||'Reprogrammation impossible');bindModalCloseButtons();}
      finally{modalLoading=false;}
    };
  }
  async function createCurrentMandate(){if(!currentLine||modalLoading)return;const paymentPlan=getPaymentPlanPayload();if(!paymentPlan)return;const invoiceRecipient=getInvoiceRecipientPayload();if(invoiceRecipient===false)return;if(!paymentPlan.schedule.length){modalMessage('Aucune échéance SEPA possible avant la date limite.','error');return;}modalLoading=true;const modal=document.querySelector('.billing-modal');modal.innerHTML=renderQontoTransmission('mandate');try{const result=await billingApi('/api/billing/create-mandate',{lineId:currentLine.id,source:'admin_trainee',paymentPlan,invoiceRecipient});const updated=result.line||currentLine;const rum=updated.qonto_mandate_rum||result.rum||'';currentLine=updated;currentLines=currentLines.map(line=>line.id===updated.id?updated:line);const rumInput=document.getElementById('qontoMandateNumber');if(rumInput&&rum)rumInput.value=rum;await load();modal.innerHTML=renderQontoSuccess('mandate',rum,updated);bindModalCloseButtons();}catch(err){modal.innerHTML=renderQontoTransmission('mandate')+`<div id="modalMsg" class="billing-modal-error">${esc(err.message||'Création du mandat impossible')}</div><div class="billing-modal-actions"><button type="button" class="btn btn-outline" data-modal-close>Fermer</button></div>`;bindModalCloseButtons();}finally{modalLoading=false;}}
  async function createCurrentInvoice() {
    if (!currentLine || modalLoading) return;
    if (lineHasGeneratedInvoice(currentLine)) {
      modalMessage('Une facture existe déjà pour cette ligne.');
      return;
    }
    const line = currentLine;
    const invoiceAmountCents = InvoiceAmount.selectedCents(line);
    const expectedAmountCents = InvoiceAmount.availableCents(line);
    const paymentPlan = getPaymentPlanPayload();
    const invoiceRecipient = getInvoiceRecipientPayload();
    if (invoiceAmountCents === null || !paymentPlan || invoiceRecipient === false) return;
    if (paymentPlan.paymentMode !== 'cash' && !paymentPlan.schedule.length) {
      modalMessage('Aucune échéance SEPA possible avant la date limite.');
      return;
    }
    modalLoading = true;
    const modal = document.querySelector('.billing-modal');
    const form = document.createDocumentFragment();
    form.append(...modal.childNodes);
    modal.innerHTML = renderQontoTransmission('invoice');
    let draft;
    try {
      draft = (await billingApi('/api/billing/create-draft', {
        lineId: line.id, source: 'admin_trainee', invoiceAmountCents, expectedAmountCents, paymentPlan, invoiceRecipient,
      })).line;
      const updated = (await billingApi('/api/billing/finalize', {lineId: draft.id, source: 'admin_trainee'})).line;
      currentLine = updated;
      currentLines = currentLines.map(row => row.id === updated.id ? updated : row);
      render(currentLines);
      updateQuickInvoiceAction();
      const rumInput = document.getElementById('qontoMandateNumber');
      if (rumInput && updated.qonto_mandate_rum) rumInput.value = updated.qonto_mandate_rum;
      modal.innerHTML = renderQontoSuccess('invoice', updated.qontoInvoiceNumber || updated.qontoInvoiceId, updated, expectedAmountCents - invoiceAmountCents);
      bindModalCloseButtons();
    } catch (err) {
      const recorded = draft || err.details?.line;
      if (recorded && lineHasGeneratedInvoice(recorded)) {
        currentLine = recorded;
        modal.innerHTML = renderInvoiceModalContent(recorded);
        bindModalCloseButtons();
        modalMessage('La facture existe dans Qonto. ' + err.message);
      } else {
        modal.replaceChildren(form);
        modalMessage(err.message || 'Création impossible.');
      }
    } finally {
      try {
        // A poll started before the invoice was issued may still contain the old balance.
        if (billingLoadPromise) await billingLoadPromise.catch(() => {});
        await load();
      } catch {
        showQontoFeedback('Rechargez la fiche pour actualiser les montants à facturer.', 'error');
      } finally {
        modalLoading = false;
      }
    }
  }
  function pct(value,total){return total>0?Math.max(0,Math.min(150,(Number(value||0)/total)*100)):0;}
  function invoiceStatusLabel(line){if(lineHasExternalInvoice(line))return 'Facture générée ailleurs';const has=!!(line.qontoInvoiceId||line.qontoDraftId);if(!has)return 'Facture non générée';if(line.paymentStatus==='paid'||line.invoiceStatus==='paid'||linePaymentStatus(line)==='paid')return 'Facture payée';if(line.paymentStatus==='unpaid'&&['sent','finalized'].includes(line.invoiceStatus))return 'Facture impayée';return ({sent:'Facture envoyée',finalized:'Facture générée',draft:'Brouillon',cancelled:'Annulée',control:'À contrôler'}[line.invoiceStatus]||'Facture générée');}
  function invoiceBadge(line){if(lineHasExternalInvoice(line))return linePaymentStatus(line)==='paid'?'green':'purple';const has=!!(line.qontoInvoiceId||line.qontoDraftId);if(!has)return 'red';if(line.invoiceStatus==='paid'||line.paymentStatus==='paid'||linePaymentStatus(line)==='paid')return 'green';if(line.paymentStatus==='unpaid'&&['sent','finalized'].includes(line.invoiceStatus))return 'orange';if(['sent','finalized'].includes(line.invoiceStatus))return 'blue';if(line.invoiceStatus==='draft')return 'orange';return 'gray';}
  function badge(text,tone){return `<span class="finance-badge finance-badge--${tone||'gray'}">${esc(text)}</span>`;}
  function canonicalInvoiceEntry(l){return l?.qonto_invoice || null;}
  function lineHasExternalInvoice(l){return !(l.qontoInvoiceId||l.qontoDraftId)&&['external_generated','external','generated_externally'].includes(String(l.invoiceStatus||'').toLowerCase());}
  function lineHasGeneratedInvoice(l){return !!(l.qontoInvoiceId||l.qontoDraftId)||['external_generated','external','generated_externally'].includes(String(l.invoiceStatus||'').toLowerCase());}
  function lineCountsAsInvoiced(line){
    const status=String(line.invoiceStatus||line.qontoStatus||line.qonto_status||'').trim().toLowerCase();
    if(['draft','canceled','cancelled','deleted'].includes(status))return false;
    if(!status&&line.qontoDraftId&&!line.qontoInvoiceId)return false;
    return lineHasGeneratedInvoice(line);
  }
  function invoiceOriginBadges(lines){
    const generated=(lines||[]).filter(l=>!isCpfQontoLine(l)&&lineHasGeneratedInvoice(l));
    const hasQonto=generated.some(l=>!!(l.qontoInvoiceId||l.qontoDraftId));
    const hasExternal=generated.some(l=>['external_generated','external','generated_externally'].includes(String(l.invoiceStatus||'').toLowerCase())&&!(l.qontoInvoiceId||l.qontoDraftId));
    return `${hasQonto?badge('QONTO','black'):''}${hasExternal?badge('Générée ailleurs','purple'):''}`;
  }
  function lineAmount(l){const e=canonicalInvoiceEntry(l);return e?Number(e.total_amount_cents ?? 0)/100:Number(l.amountTTC||l.amount||0)}
  function linePaid(l){
    const e=canonicalInvoiceEntry(l),rawInstallments=Array.isArray(l?.directDebitInstallments)?l.directDebitInstallments:[],installments=logicalInstallmentsForLine(l),paidStatuses=new Set(['completed','paid','succeeded','success']),terminalStatuses=new Set([...paidStatuses,'failed','returned','rejected','refunded','declined']);
    const installmentPaid=installments.filter(i=>paidStatuses.has(String(i.status||'').toLowerCase())).reduce((total,i)=>total+Number(i.amount||0),0);
    // Once Qonto has reported a terminal collection, the SEPA history is the
    // authority. This also covers collections completed before the invoice.
    if(Array.isArray(l.qontoBankTransfers)&&l.qontoBankTransfers.length){
      const collected=l.qontoCollectedAmountCents!=null?Number(l.qontoCollectedAmountCents)/100:installmentPaid;
      return Math.max(collected+Number(l.qontoBankTransferPaidCents||0)/100,Number(e?.paid_amount_cents||0)/100);
    }
    if(rawInstallments.some(i=>terminalStatuses.has(String(i.status||'').toLowerCase())))return l.qontoCollectedAmountCents!=null?Number(l.qontoCollectedAmountCents)/100:installmentPaid;
    return e?Number(e.paid_amount_cents ?? 0)/100:installmentPaid;
  }
  function lineRemaining(l){return paymentDueCents((lineAmount(l)-linePaid(l))*100)/100;}
  function pendingQontoDebitScheduling(line){
    const operation=line.paymentPlan?.qontoSchedulingOperation;
    return operation&&['in_progress','partial','failed'].includes(operation.state)
      &&Array.isArray(operation.schedule)&&operation.schedule.length?operation:null;
  }
  function canScheduleFirstQontoDebit(line){
    const mandateStatus=String(line.qonto_mandate_status||line.mandateStatus||'').toLowerCase();
    const invoiceStatus=String(line.invoiceStatus||'').toLowerCase();
    const schedules=[line.directDebitInstallments,line.sepa_payment_plan?.installments,line.paymentPlan?.schedule,line.initialDebitSchedule];
    return !readOnly&&!isCpfQontoLine(line)&&['PERSONNEL','AUTRE'].includes(String(line.financingType||'').toUpperCase())
      &&!line.registrationCancelled&&Boolean(line.qontoInvoiceId)&&Boolean(line.qontoInvoiceNumber)
      &&!line.cashPaymentEnabled&&!line.manualPaymentInvoiceId&&!line.amountPaid&&!line.amount_paid
      &&!line.financial_tracking_override?.enabled
      &&['finalized','sent','unpaid','partially_paid','overdue'].includes(invoiceStatus)
      &&Boolean(line.qonto_direct_debit_mandate_id)&&['active','signed'].includes(mandateStatus)
      &&(Boolean(pendingQontoDebitScheduling(line))||(!line.paymentPlan?.qontoSchedulingOperation&&Math.round(lineRemaining(line)*100)>0
      &&!line.qonto_direct_debit_subscription_id&&!schedules.some(rows=>Array.isArray(rows)&&rows.length)));
  }
  // The offer is based on the *visible* financing line. Qonto remains the
  // authority on eligibility, signed mandates and already-reserved amounts.
  // Do not hide an actionable unpaid gap because a local status is stale.
  function canScheduleAdditionalQontoDebit(line){
    return !readOnly&&!isCpfQontoLine(line)&&!lineHasExternalInvoice(line)&&
      ['PERSONNEL','AUTRE'].includes(String(line.financingType||line.typeFinanceur||'').toUpperCase())&&
      !line.registrationCancelled&&
      !['cancelled','canceled','deleted'].includes(String(line.invoiceStatus||'').toLowerCase());
  }
  function linePaymentStatus(l){const e=canonicalInvoiceEntry(l),amount=lineAmount(l),paid=linePaid(l),raw=String(e?.payment_status||'unpaid').toLowerCase();if(['canceled','cancelled','control'].includes(raw))return raw;if(amount>0&&paymentDueCents((amount-paid)*100)===0)return 'paid';if(paid>0)return 'partially_paid';return raw;}
  // The payment plan is persisted while the mandate is awaiting signature so
  // subscriptions can be created afterwards.  It must not be presented as a
  // programmed debit schedule until Qonto confirms the mandate.
  function allInstallments(lines){return lines.flatMap(l=>{if(!lineHasValidatedMandate(l)&&l?.financial_tracking_override?.source!=='inline_schedule')return [];const context=installmentScheduleContext(l);return context.items.map((it,i)=>({...it,line:l,sourceIndex:i,index:installmentSchedulePosition(it,i+1),total:context.total,isCurrentScheduleAttempt:context.current.has(it)})).filter(item=>!item.qonto_projection_only);});}
  function statusFromRatio(value,total,labels){if(total<=0)return [labels.none,'gray'];if(value<=0)return [labels.zero,'gray'];if(value<total)return [labels.partial,'orange'];if(value===total)return [labels.done,'green'];return [labels.over,'red'];}
  function paymentBadge(paid, planned, emptyLabel){
    const paidCents = Math.round(paid * 100);
    const plannedCents = Math.round(planned * 100);
    if(plannedCents>0 && paidCents<=plannedCents && paymentDueCents(plannedCents-paidCents)===0) return ['Payé','green'];
    return statusFromRatio(paidCents,plannedCents,{none:emptyLabel,zero:'Non payé',partial:'Paiement partiel',done:'Payé',over:'Trop-perçu'});
  }
  function computeFinance(lines){
    const parseMoneyValue=(value)=>{const n=parseFloat(String(value||'').replace(',','.').trim());return Number.isNaN(n)?0:n;};
    const defaultPrice=()=>parseMoneyValue(document.getElementById('financementDetails')?.dataset.defaultPrice);
    const prixFormation=trainingPrice?.value?.trim()?parseMoneyValue(trainingPrice.value):defaultPrice();
    const montantCpf=parseMoneyValue(cpfAmount?.value), montantPersonnel=parseMoneyValue(personalAmount?.value), montantAutre=parseMoneyValue(otherAmount?.value);
    const totalFinancement=montantCpf+montantPersonnel+montantAutre;
    const objectifFacturation=(montantPersonnel+montantAutre)>0?(montantPersonnel+montantAutre):(totalFinancement>0?0:prixFormation);
    const active=lines.filter(l=>!['canceled','cancelled','deleted'].includes(String(l.invoiceStatus||'').toLowerCase()));
    const billable=active.filter(l=>!isCpfQontoLine(l));
    const invoiced=billable.filter(lineCountsAsInvoiced);
    const totalFacture=invoiced.reduce((a,l)=>a+lineAmount(l),0);
    const qontoPaid=billable.reduce((a,l)=>a+linePaid(l),0);
    const cashInstallmentsTotal=window.getFinanceCashInstallmentsTotal?window.getFinanceCashInstallmentsTotal():0;
    const cashPlanned=parseMoneyValue(cashPaymentAmount?.value);
    let cashPaid=0;
    if(cashPaymentEnabled?.checked){
      cashPaid=cashPaymentSettled?.checked && cashPlanned>0 ? cashPlanned : cashInstallmentsTotal;
      if(cashPlanned>0)cashPaid=Math.min(cashPaid,cashPlanned);
    }
    const totalPaye=qontoPaid+cashPaid;
    const installments=allInstallments(lines),effectiveInstallments=installments.filter(i=>i.isCurrentScheduleAttempt);const paidStatuses=new Set(['completed','paid','succeeded','success']);const rejectStatuses=new Set(['failed','returned','rejected','refunded','declined']);
    const mensualitesPayees=effectiveInstallments.filter(i=>paidStatuses.has(String(i.status||'').toLowerCase())).length;
    const nombreRejets=Object.values(reviewSelection(lines)).reduce((sum,keys)=>sum+keys.length,0);
    const nombreRejetsTraites=lines.reduce((sum,line)=>sum+(line.debitRejectionReview?.treated.length ??
      installments.filter(it=>it.line===line && installmentRejectionTreated(it)).length),0);
    const today=isoToday();
    const upcoming=effectiveInstallments.filter(i=>!paidStatuses.has(String(i.status||'').toLowerCase())&&!rejectStatuses.has(String(i.status||'').toLowerCase())&&installmentDate(i)>=today).sort((a,b)=>installmentDate(a).localeCompare(installmentDate(b)))[0];
    const computed={prixFormation,montantCpf,montantPersonnel,montantAutre,totalFinancement,objectifFacturation,totalFacture,totalPaye,resteAFacturer:objectifFacturation-totalFacture,resteAPayer:objectifFacturation-totalPaye,differenceFinancement:totalFinancement-prixFormation,progressFacturation:pct(totalFacture,objectifFacturation),progressPaiement:pct(totalPaye,objectifFacturation),cashPaymentEnabled:Boolean(cashPaymentEnabled?.checked),cashPlanned,cashPaid,installments,effectiveInstallments,montantTotalEcheancier:effectiveInstallments.reduce((total,item)=>total+Number(item.amount||0),0),totalMensualites:effectiveInstallments.length,mensualitesPayees,mensualitesRestantes:Math.max(effectiveInstallments.length-mensualitesPayees,0),montantPreleve:effectiveInstallments.filter(i=>paidStatuses.has(String(i.status||'').toLowerCase())).reduce((a,i)=>a+Number(i.amount||0),0),montantRestantAPrelever:effectiveInstallments.filter(i=>!paidStatuses.has(String(i.status||'').toLowerCase())).reduce((a,i)=>a+Number(i.amount||0),0),prochaineEcheance:upcoming,nombreRejets,nombreRejetsTraites,qontoPaymentEntries:[]};
    if(currentFinancialSummary){
      computed.objectifFacturation=Number(currentFinancialSummary.planned_total_cents ?? Math.round(computed.objectifFacturation*100))/100;
      computed.totalFacture=Number(currentFinancialSummary.invoiced_total_cents||0)/100;
      computed.totalPaye=Number(currentFinancialSummary.paid_total_cents||0)/100;
      computed.cashPaid=Number(currentFinancialSummary.cash_paid_total_cents??Math.round(cashPaid*100))/100;
      computed.resteAFacturer=computed.objectifFacturation-computed.totalFacture;
      computed.resteAPayer=Number(currentFinancialSummary.remaining_total_cents||0)/100;
      computed.progressFacturation=Number(currentFinancialSummary.invoicing_percentage||0);
      computed.progressPaiement=Number(currentFinancialSummary.payment_percentage||0);
      computed.qontoPaymentEntries=currentFinancialSummary.qonto_payment_entries||[];
    }
    if(computed.resteAPayer>0){
      computed.resteAPayer=paymentDueCents(computed.resteAPayer*100)/100;
    }
    if(computed.objectifFacturation>0){
      computed.progressPaiement=computed.resteAPayer>0?Math.min(computed.progressPaiement,99):100;
    }
    const fundingMetrics=(key,fallbackPlanned)=>{
      const bucket=currentFinancialSummary?.by_financer?.[key];
      const relatedLines=invoiced.filter(line=>{
        const type=[line.financingType,line.financingLabel,line.financeurName].filter(Boolean).join(' ').toUpperCase();
        return key==='PERSONNEL'?type.includes('PERSONNEL'):(type.includes('AUTRE')||type.includes('OTHER'));
      });
      const planned=bucket?Number(bucket.planned_amount_cents||0)/100:fallbackPlanned;
      const invoicedAmount=bucket?Number(bucket.invoiced_amount_cents||0)/100:relatedLines.reduce((total,line)=>total+lineAmount(line),0);
      return {planned,invoiced:invoicedAmount,remainingToInvoice:Math.max(planned-invoicedAmount,0)};
    };
    const personalFunding=fundingMetrics('PERSONNEL',montantPersonnel);
    const otherFunding=fundingMetrics('AUTRE',montantAutre);
    computed.personalFundingPlanned=personalFunding.planned;
    computed.personalFundingInvoiced=personalFunding.invoiced;
    computed.personalFundingRemainingToInvoice=personalFunding.remainingToInvoice;
    computed.otherFundingPlanned=otherFunding.planned;
    computed.otherFundingInvoiced=otherFunding.invoiced;
    computed.otherFundingRemainingToInvoice=otherFunding.remainingToInvoice;
    return computed;
  }
  function paymentMethodTotals(c, lines, summary){
    const cash = Math.round(c.cashPaid * 100);
    const total = Math.round(c.totalPaye * 100);
    let debits = 0;
    let transfers = 0;
    for(const entry of c.qontoPaymentEntries){
      const amount = Number(entry.paid_amount_cents || 0);
      if(entry.source === 'qonto_direct_debit'){
        debits += amount;
      }else if(entry.source === 'qonto_bank_transfer'){
        transfers += amount;
      }else if(entry.source === 'qonto' && entry.invoice_id){
        const line = lines.find(item => (item.qontoInvoiceId || item.qontoDraftId) === entry.invoice_id);
        const debit = Number(line?.qontoCollectedAmountCents || 0);
        const transfer = Number(line?.qontoBankTransferPaidCents || 0);
        // An invoice can report a receipt without identifying its payment method.
        if(debit + transfer <= amount){
          debits += debit;
          transfers += transfer;
        }
      }
    }
    const qonto = Number(summary?.qonto_paid_total_cents ?? total - cash);
    return [
      ['Espèces', cash],
      ['Prélèvements Qonto', debits],
      ['Virements bancaires', transfers],
      ['Qonto · mode non précisé', qonto - debits - transfers],
      ['Autres règlements saisis', total - cash - qonto],
    ].filter(([, cents]) => cents > 0);
  }
  function cashCoversEntirePersonalFunding(c){const personalFunding=Number(c?.personalFundingPlanned||0),cashPlanned=Number(c?.cashPlanned||0);return Boolean(c?.cashPaymentEnabled)&&personalFunding>0&&cashPlanned+0.01>=personalFunding;}
  function chorusToggle(l){
    return `
        <div style="grid-column:1/-1;display:flex;align-items:center;gap:14px;flex-wrap:wrap">
          <label style="display:inline-flex;align-items:center;gap:7px;cursor:pointer;font-weight:800">
            <input type="checkbox" data-chorus-line="${esc(l.id)}" style="width:17px;height:17px;margin:0"
              ${l.chorusId?'checked':''} ${readOnly?'disabled':''}> CHORUS
          </label>
          ${l.chorusId ? `<a href="/admin/sessions/facturation?view=chorus&amp;invoice=${encodeURIComponent(l.chorusId)}">Voir le suivi CHORUS →</a>`
            : '<span class="muted">Suivre cette facture dans l’onglet CHORUS</span>'}
        </div>`;
  }
  function renderChorusControls(lines){
    const area=document.getElementById('financeChorus');
    const list=document.getElementById('financeChorusLines');
    if(!area || !list) return false;
    const available=lines.filter(line=>typeof line.chorusId==='string' && !isCpfQontoLine(line));
    area.hidden=!available.length;
    area.style.display=available.length?'':'none';
    list.innerHTML=available.map(line=>{
      const label=line.financeurName||line.financingLabel||line.financingType||'Financement';
      const reference=line.qontoInvoiceNumber || (line.invoicePartIndex ? 'Partie '+line.invoicePartIndex : '');
      const title=[label,reference,fmtMoney(lineAmount(line))].filter(Boolean).join(' · ');
      return `<div style="padding:8px 0;overflow-wrap:anywhere"><strong>${esc(title)}</strong>${chorusToggle(line)}</div>`;
    }).join('');
    return true;
  }
  function renderSummary(c){
    updateAccordionSummaries(currentLines,c);
    const personalFundingFact=statusFromRatio(c.personalFundingInvoiced,c.personalFundingPlanned,{none:'Non facturé',zero:'Non facturé',partial:'Partiellement facturé',done:'Facturé',over:'Surfacturé'});
    const otherFundingFact=statusFromRatio(c.otherFundingInvoiced,c.otherFundingPlanned,{none:'Non facturé',zero:'Non facturé',partial:'Partiellement facturé',done:'Facturé',over:'Surfacturé'});
    const pay=paymentBadge(c.totalPaye,c.objectifFacturation,'Non payé');
    const mandate=mandateState(currentLines);
    const qontoSchedule=qontoScheduleState(currentLines);
    const inst=c.totalMensualites===0&&!c.nombreRejets&&!c.nombreRejetsTraites?['Aucun échéancier','gray']:(c.nombreRejets?['Rejet à traiter','red']:(c.totalMensualites>0&&c.mensualitesPayees===c.totalMensualites?['Terminé','green']:(c.nombreRejetsTraites?['Rejet traité','blue']:(mandate.hasSigned||c.prochaineEcheance?['Prélèvements programmés','green']:(c.mensualitesPayees?['En cours','orange']:['Mandat en attente','orange'])))));
    const adjusted=(parseFloat(String(salesTrackingAmount?.value||'').replace(',','.'))||0)>0;
    const cpfTone=cpfValidated?'green':'orange';
    const cpfValue=cpfValidated?c.montantCpf:0;
    const hasCpfAmount=c.montantCpf>0;
    const hasPersonalFundingAmount=c.personalFundingPlanned>0;
    const hasOtherFundingAmount=c.otherFundingPlanned>0;
    const cpfLine=currentLines.find(line=>isCpfQontoLine(line)&&!!(line.qontoInvoiceId||line.qontoDraftId));
    const cpfBucket=currentFinancialSummary?.by_financer?.CPF;
    const cpfInvoice=canonicalInvoiceEntry(cpfLine);
    const cpfInvoiceId=String(cpfLine?.qontoInvoiceId||cpfLine?.qontoDraftId||'');
    const cpfWedofInvoiceNumber=String(currentCpfWedofInvoice?.invoice_number||'');
    const cpfWedofBillingState=String(currentCpfWedofInvoice?.billing_state||'').toLowerCase();
    const cpfWedofUrl=String(currentCpfWedofInvoice?.wedof_url||'');
    const cpfInvoiceNumber=String(cpfInvoice?.invoice_number||cpfLine?.qontoInvoiceNumber||cpfWedofInvoiceNumber||cpfInvoiceId);
    const cpfInvoiceTotal=cpfBucket?.qonto_tracked?Number(cpfBucket.invoiced_amount_cents||0)/100:(cpfLine?lineAmount(cpfLine):c.montantCpf);
    const cpfInvoicePaid=cpfBucket?.qonto_tracked?Number(cpfBucket.paid_amount_cents||0)/100:(cpfLine?linePaid(cpfLine):0);
    const cpfPaymentStatus=String(cpfBucket?.payment_status||cpfInvoice?.payment_status||cpfLine?.paymentStatus||'unpaid').toLowerCase();
    const cpfInvoiceStatus=String(cpfLine?.invoiceStatus||cpfInvoice?.status||'').toLowerCase();
    const cpfInvoiceState=cpfInvoiceId?(cpfPaymentStatus==='paid'?['Facture payée','green']:(['partially_paid','partial'].includes(cpfPaymentStatus)?['Paiement partiel','orange']:(cpfInvoiceStatus==='draft'?['Brouillon Qonto','blue']:(['canceled','cancelled'].includes(cpfInvoiceStatus)?['Facture annulée','red']:(cpfInvoiceStatus==='control'?['À contrôler','red']:['En attente de paiement','orange']))))):(cpfWedofBillingState==='paid'?['Payée dans WEDOF','green']:['Facturée dans WEDOF','green']);
    const cpfInvoicePaidAt=String(cpfInvoice?.paid_at||cpfLine?.paidAt||'');
    const hasCpfInvoice=Boolean(cpfInvoiceId||cpfWedofInvoiceNumber||['billed','paid'].includes(cpfWedofBillingState));
    const cpfInvoiceAmountHtml=cpfInvoiceId?`${fmtMoney(cpfInvoicePaid)} encaissé sur ${fmtMoney(cpfInvoiceTotal)}${cpfPaymentStatus==='paid'&&cpfInvoicePaidAt?` · Payée le ${formatIsoDateFr(cpfInvoicePaidAt.slice(0,10))}`:''}`:`Montant facturé : ${fmtMoney(cpfInvoiceTotal)}${cpfWedofBillingState==='paid'?' · Paiement confirmé par WEDOF':' · Paiement géré hors plateforme'}`;
    const cpfInvoiceLink=cpfInvoiceId?`<a class="finance-summary-card__cpf-invoice-link" href="/admin/qonto/invoices/${encodeURIComponent(cpfInvoiceId)}/pdf" target="_blank" rel="noopener"><span aria-hidden="true">👁</span> Visualiser la facture</a>`:(cpfWedofUrl?`<a class="finance-summary-card__cpf-invoice-link" href="${esc(cpfWedofUrl)}" target="_blank" rel="noopener"><span aria-hidden="true">↗</span> Ouvrir dans WEDOF</a>`:'');
    const cpfSource=cpfLine || currentCpfWedofInvoice?.chorusLine;
    const cpfChorus=typeof cpfSource?.chorusId === 'string' ? chorusToggle(cpfSource) : '';
    const cpfInvoiceHtml=hasCpfInvoice?`<div class="finance-summary-card__cpf-invoice"><div class="finance-summary-card__cpf-invoice-head"><strong>Facture CPF</strong>${badge(cpfInvoiceState[0],cpfInvoiceState[1])}</div><div class="finance-summary-card__cpf-invoice-number">${esc(cpfInvoiceNumber||'Référence non communiquée')}</div><div class="finance-summary-card__cpf-invoice-amount">${cpfInvoiceAmountHtml}</div>${cpfInvoiceLink}${cpfChorus}</div>`:'';
    const methods = paymentMethodTotals(c,currentLines,currentFinancialSummary);
    const receiptsHtml = methods.map(([method,cents]) =>
      `<div><dt>${esc(method)}</dt><dd>${fmtMoney(cents/100)}</dd></div>`
    ).join('');
    const surplus = Math.round((c.totalPaye - c.objectifFacturation) * 100) / 100;
    const balanceLabel = surplus > 0 ? 'Trop-perçu' : 'Reste à payer';
    const balance = surplus > 0 ? surplus : c.resteAPayer;
    const receiptsDetail = `<dl class="finance-receipts">${receiptsHtml}<div class="finance-receipts__balance"><dt>${balanceLabel}</dt><dd>${fmtMoney(balance)}</dd></div></dl>`;
    const showDirectDebitKpi=!cashCoversEntirePersonalFunding(c);
    const personalFundingLines=currentLines.filter(line=>[line.financingType,line.financingLabel,line.financeurName].filter(Boolean).join(' ').toUpperCase().includes('PERSONNEL'));
    const otherFundingLines=currentLines.filter(line=>{const type=[line.financingType,line.financingLabel,line.financeurName].filter(Boolean).join(' ').toUpperCase();return type.includes('AUTRE')||type.includes('OTHER');});
    const fundingCards=[
      {label:'Prix formation',icon:'€',value:fmtMoney(c.prixFormation),badge:adjusted?badge('Tarif ajusté','blue'):badge('Tarif standard','gray'),tone:adjusted?'blue':'gray',meta:'Montant de référence'},
      ...(hasCpfAmount?[{label:'CPF',icon:'<img class="finance-summary-card__cpf-logo" src="/templates/cpf.jpg" alt="Logo CPF">',value:`${fmtMoney(cpfValue)} / ${fmtMoney(c.montantCpf)}`,badge:badge(cpfValidated?'CPF validé':'CPF non validé',cpfTone),tone:cpfTone,meta:cpfValidated?'Montant CPF confirmé':'Cliquez quand le CPF est confirmé',cpf:true,cpfInvoiceHtml}]:[]),
      ...(hasPersonalFundingAmount?[{label:'Financement personnel',icon:'👤',value:`${fmtMoney(c.personalFundingInvoiced)} / ${fmtMoney(c.personalFundingPlanned)}`,badge:badge(personalFundingFact[0],personalFundingFact[1])+invoiceOriginBadges(personalFundingLines),tone:(c.personalFundingPlanned>0&&c.personalFundingInvoiced<c.personalFundingPlanned)?'orange':personalFundingFact[1],meta:`Reste à facturer : ${fmtMoney(c.personalFundingRemainingToInvoice)}`}]:[]),
      ...(hasOtherFundingAmount?[{label:'Autres financements',icon:'🏢',value:`${fmtMoney(c.otherFundingInvoiced)} / ${fmtMoney(c.otherFundingPlanned)}`,badge:badge(otherFundingFact[0],otherFundingFact[1])+invoiceOriginBadges(otherFundingLines),tone:(c.otherFundingPlanned>0&&c.otherFundingInvoiced<c.otherFundingPlanned)?'orange':otherFundingFact[1],meta:`Reste à facturer : ${fmtMoney(c.otherFundingRemainingToInvoice)}`}]:[])
    ];
    const paymentCards=[
      {label:'Total encaissé',icon:'€',value:fmtMoney(c.totalPaye),
       badge:badge(pay[1]==='green'?'Soldé':pay[0],pay[1]),tone:pay[1],
       meta:`Sur ${fmtMoney(c.objectifFacturation)} ${hasCpfAmount?'à encaisser hors CPF':'à encaisser'}`,
       detail:receiptsDetail},
      ...(showDirectDebitKpi?[{label:'Prélèvements',icon:'↻',value:`${c.mensualitesPayees}/${c.totalMensualites}`,badge:[badge(inst[0],inst[1]),mandate.hasSigned?badge('✅ Mandat OK','green'):(mandate.hasSent?badge('⚠ Mandat de prélèvement en cours de validation','orange'):''),bankSnapshot?.upcoming?.length?badge(`${bankSnapshot.upcoming.length} programmation(s) Qonto`,'blue'):(qontoSchedule.needsQontoScheduling?badge('⚠ Échéancier à programmer dans Qonto','orange'):'')].filter(Boolean).join(''),tone:qontoSchedule.needsQontoScheduling?'orange':inst[1],meta:qontoSchedule.needsQontoScheduling?'Le mandat est validé, mais les échéances ne sont pas encore créées dans Qonto. Cliquez sur Programmer les échéances.':(c.prochaineEcheance?`Consulter les prochaines échéances`:'Aucune prochaine échéance au plan'),mandateAction:!mandate.hasSent,scheduleAction:qontoSchedule.needsQontoScheduling,rescheduleAction:c.nombreRejets>0}]:[]),
    ];
    const renderCard=card=>`<div class="finance-summary-card ${card.cpf?'finance-summary-card--cpf ':''}is-${card.tone}"><div class="finance-summary-card__top"><span>${card.label}</span><span class="finance-summary-card__icon ${card.iconTone?`finance-summary-card__icon--${card.iconTone}`:''}">${card.icon}</span></div><div class="finance-summary-card__value">${card.value}</div>${card.cpf?`<div class="finance-summary-card__cpf-meter"><span style="width:${cpfValidated?100:0}%"></span></div>`:''}<div class="finance-summary-card__cpf-actions"><span>${card.badge}</span>${card.cpf&&!readOnly?`<button class="finance-summary-card__cpf-btn ${cpfValidated?'finance-summary-card__cpf-btn--undo':''}" type="button" data-cpf-toggle="${cpfValidated?'0':'1'}" title="${cpfValidated?'Annuler validation CPF':'Valider le CPF'}" aria-label="${cpfValidated?'Annuler validation CPF':'Valider le CPF'}">${cpfValidated?'✕':'✅'}</button>`:''}</div><div class="finance-summary-card__meta">${card.meta}</div>${card.detail||''}${card.cpf?cpfFranceTravailHtml:''}${card.cpfInvoiceHtml||''}${card.rescheduleAction&&!readOnly?'<button type="button" class="qonto-action-btn qonto-action-btn--primary" data-reschedule-rejected-debit style="margin-top:8px;width:100%;justify-content:center">Reprogrammer un prélèvement</button>':''}${card.mandateAction&&!readOnly?'<button type="button" class="qonto-action-btn qonto-action-btn--primary" data-create-mandate style="margin-top:8px;width:100%;justify-content:center">Créer un mandat de prélèvement</button>':''}${card.scheduleAction&&!readOnly?'<button type="button" class="qonto-action-btn qonto-action-btn--primary" data-schedule-qonto style="margin-top:8px;width:100%;justify-content:center">Programmer les échéances</button>':''}</div>`;
    document.getElementById('financeSummaryCards').innerHTML=`<section class="finance-kpi-group finance-kpi-group--funding" aria-labelledby="financeFundingKpisTitle"><div class="finance-kpi-group__head"><div><span class="finance-kpi-group__eyebrow">Origine des fonds</span><h3 id="financeFundingKpisTitle">Financement</h3></div><span class="finance-kpi-group__count">${fundingCards.length} indicateur${fundingCards.length===1?'':'s'}</span></div><div class="finance-summary-grid" style="--finance-kpi-count:${fundingCards.length}">${fundingCards.map(renderCard).join('')}</div></section><section class="finance-kpi-group finance-kpi-group--payment" aria-labelledby="financePaymentKpisTitle"><div class="finance-kpi-group__head"><div><span class="finance-kpi-group__eyebrow">Encaissements</span><h3 id="financePaymentKpisTitle">Paiement</h3></div><span class="finance-kpi-group__count">${paymentCards.length} indicateur${paymentCards.length===1?'':'s'}</span></div><div class="finance-summary-grid" style="--finance-kpi-count:${paymentCards.length}">${paymentCards.map(renderCard).join('')}</div></section>`;
    document.querySelector('[data-reschedule-rejected-debit]')?.addEventListener('click',openRescheduleRejectedDebitModal);
    document.querySelector('[data-create-mandate]')?.addEventListener('click',()=>{const line=currentLines.find(l=>String(l.financingType||l.financingLabel||'').toLowerCase().includes('personnel'))||currentLines.find(l=>!isCpfQontoLine(l));if(line)openCreateMandateModal(line);else alert('Aucune ligne de financement compatible.');});
    document.querySelector('[data-schedule-qonto]')?.addEventListener('click',()=>syncBtn?.click());
    document.querySelector('[data-cpf-toggle]')?.addEventListener('click', async (event)=>{const btn=event.currentTarget;const next=btn.dataset.cpfToggle==='1';btn.disabled=true;btn.textContent=next?'…':'…';try{await updateTrainee({cpf_validated:next});cpfValidated=next;renderSummary(computeFinance(currentLines));}catch(e){btn.disabled=false;btn.textContent=next?'✅':'✕';alert(next?'Erreur sauvegarde CPF validé':'Erreur annulation CPF validé');}});
    const validatedCpfAmount=cpfValidated?c.montantCpf:0;
    const fundingTotal=c.totalFacture+validatedCpfAmount;
    const fundingDiff=fundingTotal-c.prixFormation;
    const fundingTone=c.prixFormation<=0?'orange':(Math.abs(fundingDiff)<=0.01?'green':(fundingDiff<0?'orange':'red'));
    const fundingTitle=fundingTone==='green'?'Financement OK':(fundingDiff<0?'Attention, financement incomplet':'Trop financé');
    const fundingIcon=fundingTone==='green'?'✅':(fundingDiff<0?'⚠️':'⚠️');
    const nonCpfFundingDetails=[c.personalFundingPlanned>0?`Financement personnel ${fmtMoney(c.personalFundingInvoiced)}`:'',c.otherFundingPlanned>0?`Autres financements ${fmtMoney(c.otherFundingInvoiced)}`:''].filter(Boolean).join(' + ')||`Financements hors CPF ${fmtMoney(c.totalFacture)}`;
    document.getElementById('financeAlerts').style.display='block';
    document.getElementById('financeAlerts').innerHTML=`<div class="finance-funding-check finance-funding-check--${fundingTone}"><div class="finance-funding-check__icon">${fundingIcon}</div><div><div class="finance-funding-check__title">${fundingTitle}</div><div class="finance-funding-check__detail">${nonCpfFundingDetails} + CPF ${cpfValidated?'validé':'non validé'} ${fmtMoney(validatedCpfAmount)} = ${fmtMoney(fundingTotal)} / prix formation ${fmtMoney(c.prixFormation)}${Math.abs(fundingDiff)>0.01?` · Écart : ${fmtMoney(Math.abs(fundingDiff))}`:''}</div></div></div>`;
    document.getElementById('financeProgressPanel').innerHTML=`<div class="finance-progress-row"><strong>Facturation</strong><div class="finance-progress-track"><div class="finance-progress-fill" style="width:${Math.min(c.progressFacturation,100)}%"></div></div><strong>${Math.round(c.progressFacturation)}%</strong></div><div class="finance-progress-row"><strong>Paiement</strong><div class="finance-progress-track"><div class="finance-progress-fill ${c.progressPaiement>=100?'finance-progress-fill--green':'finance-progress-fill--orange'}" style="width:${Math.min(c.progressPaiement,100)}%"></div></div><strong>${Math.round(c.progressPaiement)}%</strong></div>`;
  }
  function setAccordionHint(id,text,tone='blue'){const el=document.getElementById(id);if(!el)return;el.textContent=text;el.className=`finance-accordion-hint finance-badge--${tone}`;}
  function updateAccordionSummaries(lines,c){const invoiceCount=lines.filter(lineCountsAsInvoiced).length;setAccordionHint('financeSettingsSummary',`CPF ${fmtMoney(c.montantCpf)} · Personnel ${fmtMoney(c.montantPersonnel)}`,'blue');setAccordionHint('financeInvoicesSummary',`${invoiceCount}/${lines.length} factures générées`,invoiceCount===lines.length&&lines.length?'green':(invoiceCount?'orange':'red'));setAccordionHint('financePaymentsSummary',`${fmtMoney(c.totalPaye)} encaissé · reste ${fmtMoney(Math.max(c.resteAPayer,0))}`,c.resteAPayer<=0&&c.objectifFacturation>0?'green':(c.totalPaye>0?'orange':'red'));const installmentHint=c.totalMensualites?`${c.mensualitesPayees} mensualités payées sur ${c.totalMensualites}${c.nombreRejets?' · rejet à traiter':(c.nombreRejetsTraites?' · rejet traité':'')}`:'Aucun échéancier';setAccordionHint('financeInstallmentsSummary',installmentHint,c.nombreRejets?'red':(c.totalMensualites&&c.mensualitesPayees===c.totalMensualites?'green':(c.nombreRejetsTraites?'blue':(c.totalMensualites?'orange':'gray'))));}
  function renderBreakdown(lines,c){
    const defs=[['CPF',c.montantCpf,'finance-line--cpf'],['Personnel',c.montantPersonnel,'finance-line--personal'],['Autre financement',c.montantAutre,'finance-line--other']];
    document.getElementById('financeBreakdown').innerHTML=defs.map(([name,planned,typeClass])=>{
      const related=lines.filter(l=>(l.financeurName||l.financingLabel||l.financingType||'').toLowerCase().includes(name.split(' ')[0].toLowerCase())||(name==='Personnel'&&String(l.financingType).includes('PERSONNEL'))||(name==='CPF'&&isCpfQontoLine(l))||(name.startsWith('Autre')&&String(l.financingType).includes('AUTRE')));
      const bucket=currentFinancialSummary?.by_financer?.[name==='CPF'?'CPF':(name==='Personnel'?'PERSONNEL':'AUTRE')];
      const inv=bucket?Number(bucket.invoiced_amount_cents||0)/100:related.filter(lineCountsAsInvoiced).reduce((a,l)=>a+lineAmount(l),0);
      const paid=bucket?Number(bucket.paid_amount_cents||0)/100:related.reduce((a,l)=>a+linePaid(l),0);
      const external=Boolean(bucket?.externally_managed);
      const qontoTracked=external&&Boolean(bucket?.qonto_tracked);
      const wedofBilled=name==='CPF'&&['billed','paid'].includes(String(currentCpfWedofInvoice?.billing_state||'').toLowerCase());
      const remaining=bucket?.remaining_amount_cents!=null?paymentDueCents(bucket.remaining_amount_cents)/100:paymentDueCents((planned-paid)*100)/100;
      const paymentStatus=String(bucket?.payment_status||'').toLowerCase();
      const trackedState=paymentStatus==='paid'?['Facture payée','green']:(['partially_paid','partial'].includes(paymentStatus)?['Paiement partiel','orange']:(paymentStatus==='draft'?['Brouillon Qonto','blue']:(['canceled','cancelled'].includes(paymentStatus)?['Facture annulée','red']:(paymentStatus==='control'?['À contrôler','red']:['En attente de paiement','orange']))));
      const st=qontoTracked?trackedState:(external?[wedofBilled?'Facturée dans WEDOF':'Géré hors plateforme','green']:paymentBadge(paid,planned,'Non prévu'));
      return `<div class="finance-line ${typeClass}"><strong>${esc(name)}${name==='CPF'&&cpfFranceTravail?.status==='validated'?`<small class="finance-line__cpf-funding">Dont France Travail : ${esc(cpfFranceTravail.amount_label)}</small>`:''}</strong><div><span class="finance-mini-label">Prévu</span>${fmtMoney(planned)}</div><div><span class="finance-mini-label">Facturé</span>${fmtMoney(inv)}</div>${external&&!qontoTracked?'<div><span class="finance-mini-label">Paiement</span>Géré hors plateforme</div><div><span class="finance-mini-label">À encaisser ici</span>0,00 €</div>':`<div><span class="finance-mini-label">Payé</span>${fmtMoney(paid)}</div><div><span class="finance-mini-label">Reste à payer</span>${fmtMoney(Math.max(remaining,0))}</div>`}${badge(st[0],st[1])}</div>`;
    }).join('');
  }
  function canCreateInvoice(line){
    return !isCpfQontoLine(line)&&!lineHasGeneratedInvoice(line) && !line.generationInProgress &&
      !line.registrationCancelled && !line.fundingConflict && Number(line.amount ?? line.amountTTC) > 0;
  }
  function invoiceActionText(line){
    if (line.invoicePartIndex > 1 && !line.invoicePartCents) {
      return line.financingType === 'PERSONNEL' ? 'Facture complémentaire' : 'Facturer le solde';
    }
    return 'Générer une facture';
  }
  function firstInvoiceToGenerate(){return currentLines.find(canCreateInvoice);}
  function updateQuickInvoiceAction(){
    if(!quickGenerateBtn) return;
    const line=firstInvoiceToGenerate();
    const remainingToInvoice=Number(computeFinance(currentLines).resteAFacturer||0);
    const hasUnrepresentedInvoice=Math.round(remainingToInvoice*100)>0;
    quickGenerateBtn.disabled=readOnly||(!line&&!hasUnrepresentedInvoice);
    if(line){
      const detail = line.invoicePartIndex > 1 ? `(${fmtMoney(line.amount)})` : line.financeurName||line.financingLabel||line.financingType||'';
      quickGenerateBtn.textContent=`🧾 ${invoiceActionText(line)} ${detail}`.trim();
      quickGenerateBtn.title='Vérifier le montant et le mode de paiement avant de créer la facture dans Qonto';
    }else if(hasUnrepresentedInvoice){
      const draft=currentLines.some(row=>!isCpfQontoLine(row)&&row.invoiceStatus==='draft');
      quickGenerateBtn.textContent=draft ? 'Voir le brouillon Qonto' : `Vérifier les factures (${fmtMoney(remainingToInvoice)} à facturer)`;
      quickGenerateBtn.title=draft ? 'Ouvrir les factures pour vérifier le brouillon avant de le finaliser' : 'Vérifiez les factures déjà liées et la répartition des montants avant de créer une facture.';
    }else{
      quickGenerateBtn.textContent='✅ Toutes les factures sont générées';
      quickGenerateBtn.title='Aucune facture à générer';
    }
  }
  function renderAlerts(lines,c){const alerts=[];lines.filter(l=>l.qontoBankTransferSyncWarning).forEach(l=>alerts.push([esc(l.qontoBankTransferSyncWarning),'orange','⚠️']));lines.filter(l=>l.qontoDirectDebitSyncWarning).forEach(l=>alerts.push([esc(l.qontoDirectDebitSyncWarning),'red','⚠️']));if(c.nombreRejets)alerts.push(['Un prélèvement a été rejeté. Action requise.','red','⚠️']);if(c.resteAFacturer>0.01)alerts.push([`Reste ${fmtMoney(c.resteAFacturer)} à facturer.`,'orange','💳']);lines.filter(l=>!isCpfQontoLine(l)&&!lineHasGeneratedInvoice(l)).forEach(l=>alerts.push(l.generationInProgress?[`Génération engagée pour ${esc(l.financeurName||l.financingLabel||l.financingType)} : vérifiez la facture dans Qonto. Si elle existe, utilisez « Rattacher une facture Qonto ».`,'orange','⚠️']:[`Facture à générer pour ${esc(l.financeurName||l.financingLabel||l.financingType)}.`,'orange','🧾']));if(Math.abs(c.differenceFinancement)>=0.01)alerts.push([`Total financé ${c.differenceFinancement<0?'inférieur':'supérieur'} au prix formation de ${fmtMoney(Math.abs(c.differenceFinancement))}.`,'orange','ℹ️']);if(c.resteAPayer<-0.01)alerts.push([`Trop-perçu : ${fmtMoney(Math.abs(c.resteAPayer))}.`,'red','⚠️']);const box=document.getElementById('financeAlerts');if(financeNotificationsCount) financeNotificationsCount.textContent=String(alerts.length);financeNotificationsBtn?.classList.toggle('has-alerts', alerts.length>0);financeNotificationsBtn?.toggleAttribute('disabled', alerts.length===0);financeNotificationsBtn?.setAttribute('aria-expanded', financeNotificationsOpen&&alerts.length?'true':'false');box.style.display=alerts.length&&financeNotificationsOpen?'':'none';box.innerHTML=alerts.length?`<div class="finance-notifications__head"><div class="finance-notifications__title"><span aria-hidden="true">🔔</span><span>Notifications</span></div><span class="finance-notifications__count">${alerts.length}</span></div><div class="finance-notifications__list">${alerts.map(a=>`<div class="finance-alert finance-alert--${a[1]}"><strong>${a[2]}</strong><span>${a[0]}</span></div>`).join('')}</div>`:'';}
  function financePaymentRows(lines,c){
    const rows=[];
    const representedTransfers=new Set();
    (c.qontoPaymentEntries||[]).forEach(entry=>{
      if(Array.isArray(entry.transactions)&&entry.transactions.length){
        let representedAmount=0;
        entry.transactions.forEach(transfer=>{
          if(String(transfer.status||'').toLowerCase()!=='completed'||Number(transfer.amount_cents||0)<=0||representedTransfers.has(String(transfer.id)))return;
          representedTransfers.add(String(transfer.id));
          representedAmount+=Number(transfer.amount_cents);
          rows.push({date:transfer.paid_at||entry.paid_at||'',dateLabel:'Reçu le',amount:Number(transfer.amount_cents)/100,mode:'Virement bancaire',status:'Encaissé',invoice:entry.invoice_number||'',remaining:null,note:[transfer.payer_name||transfer.label,transfer.reference||entry.reference].filter(Boolean).join(' · ')});
        });
        if(Number(entry.paid_amount_cents)>representedAmount)rows.push({date:entry.last_synced_at||'',dateLabel:'Dernière synchronisation',amount:(Number(entry.paid_amount_cents)-representedAmount)/100,mode:'Qonto',status:paymentStatusLabel(entry.payment_status),invoice:entry.invoice_number||entry.invoice_id,remaining:Number(entry.remaining_amount_cents||0)/100,note:'Autres encaissements remontés par Qonto'});
      }else if(Number(entry.paid_amount_cents||0)>0){
        const invoice = entry.invoice_id && lines.find(line=>(line.qontoInvoiceId||line.qontoDraftId)===entry.invoice_id);
        const isDebit = entry.source==='qonto_direct_debit' || Number(invoice?.qontoCollectedAmountCents)===Number(entry.paid_amount_cents);
        rows.push({date:entry.last_synced_at||'',dateLabel:'Dernière synchronisation',amount:Number(entry.paid_amount_cents)/100,mode:isDebit?'Prélèvement Qonto':'Qonto',status:paymentStatusLabel(entry.payment_status),invoice:entry.invoice_number||entry.invoice_id,remaining:Number(entry.remaining_amount_cents||0)/100,note:'Montant encaissé remonté par Qonto'});
      }
    });
    if(c.qontoPaymentEntries?.length)return rows;
    lines.forEach(line=>{
      if(isCpfQontoLine(line)||['cancelled','canceled','deleted'].includes(String(line.invoiceStatus||'').toLowerCase())||line.qontoInvoiceId||line.qontoDraftId||linePaid(line)<=0)return;
      if(Array.isArray(line.qontoBankTransfers)&&line.qontoBankTransfers.length){
        line.qontoBankTransfers.forEach(transfer=>{
          if(String(transfer.status||'').toLowerCase()!=='completed'||Number(transfer.amount_cents||0)<=0||representedTransfers.has(String(transfer.id)))return;
          representedTransfers.add(String(transfer.id));
          rows.push({date:transfer.paid_at||'',dateLabel:'Reçu le',amount:Number(transfer.amount_cents)/100,mode:'Virement bancaire',status:'Encaissé',invoice:'',remaining:null,note:transfer.reference||transfer.label||''});
        });
      }else{
        rows.push({date:line.paidAt||line.updatedAt||'',dateLabel:'Date du paiement',amount:linePaid(line),mode:line.paymentMode==='sepa_direct_debit'?'Prélèvement':'Virement',status:'Encaissé',invoice:'',remaining:null});
      }
    });
    return rows;
  }
  function renderPayments(lines,c){
    const rows=financePaymentRows(lines,c);
    const cashItems=window.getFinanceCashInstallments?window.getFinanceCashInstallments():[];
    const cashTotal=window.getFinanceCashInstallmentsTotal?window.getFinanceCashInstallmentsTotal():0;
    if(cashPaymentEnabled?.checked&&cashTotal>0)cashItems.forEach(item=>rows.push({date:item.date,dateLabel:'Reçu le',amount:item.amount,mode:'Espèces',status:'Encaissé',invoice:'',remaining:null}));
    document.getElementById('financePayments').innerHTML=`<div class="finance-line ${c.resteAPayer<=0&&c.objectifFacturation>0?'finance-line--paid':'finance-line--unpaid'}"><strong>Total encaissé</strong><div>${fmtMoney(c.totalPaye)}</div><div><span class="finance-mini-label">Reste à payer</span>${fmtMoney(Math.max(c.resteAPayer,0))}</div><div><span class="finance-mini-label">Taux de paiement</span>${Math.round(c.progressPaiement)}%</div></div>`+(Number(c.totalPaye||0)>0?rows.map(row=>`<div class="finance-line"><strong>${esc(row.mode)}</strong><div><span class="finance-mini-label">Facture</span>${esc(row.invoice||'—')}</div><div><span class="finance-mini-label">Montant encaissé</span>${fmtMoney(row.amount)}</div><div><span class="finance-mini-label">Solde facture côté Qonto</span>${row.remaining==null?'—':fmtMoney(Math.max(row.remaining,0))}</div><div>${badge(row.status,row.status==='Partiellement payé'?'orange':'green')}</div><div><span class="finance-mini-label">${esc(row.dateLabel)}</span>${formatIsoDateFr(String(row.date).slice(0,10))||'—'}${row.note?` · ${esc(row.note)}`:''}</div></div>`).join(''):'<div class="finance-empty">Aucun paiement enregistré pour le moment.</div>');
  }
  function installmentEditSnapshot(line){
    return installmentScheduleContext(line).items.map((item,index)=>[
      installmentDate(item),Math.round(Number(item.amount||0)*100),String(item.status||''),
      String(item.qonto_direct_debit_subscription_id||''),String(item.qonto_direct_debit_collection_id||''),
      installmentSchedulePosition(item,index+1),Boolean(item.excluded_from_schedule_totals),
      installmentRejectionTreated(item),String(item.tracking_removed_at||'')
    ]);
  }
  function installmentEditFeedback(message,error=false){
    const feedback=document.getElementById('installmentEditFeedback');
    if(!feedback)return;
    feedback.className=`qonto-feedback qonto-feedback--${error?'error':'success'}`;
    feedback.textContent=message;
    feedback.hidden=false;
  }
  function lockInstallmentDraft(container){
    installmentDraftContainer=container;
    document.getElementById('financeInstallments').querySelectorAll('button,input,select').forEach(control=>{
      control.disabled=Boolean(container&&!container.contains(control));
    });
  }
  async function saveInstallmentEdit(line,action,details={}){
    if(readOnly||installmentEditBusy)return;
    installmentEditBusy=true;
    const container=document.getElementById('financeInstallments');
    container.querySelectorAll('button,input,select').forEach(control=>control.disabled=true);
    installmentEditFeedback('Enregistrement du suivi…');
    let result;
    try{
      result=await billingApi('/api/billing/installments',{
        scope:'tracking',action,lineId:line.id,sessionId,traineeId,
        expectedSchedule:installmentEditSnapshot(line),...details
      });
    }catch(error){
      lockInstallmentDraft(installmentDraftContainer);
      installmentEditFeedback(error.message||'Enregistrement impossible.',true);
      installmentEditBusy=false;
      return;
    }
    installmentDraftActive=false;
    installmentDraftContainer=null;
    installmentEditBusy=false;
    try{await load();installmentEditFeedback(result.message);}
    catch(error){
      // The save already succeeded: prevent a second addition if the refresh
      // fails, and explain how to recover without submitting it again.
      installmentEditFeedback('Modification enregistrée. Rechargez la page pour afficher le nouvel échéancier.',true);
    }
  }
  const scheduleSection = document.getElementById('financeScheduleSection');
  let scheduleView = 'plan';
  let editingSchedule = false;
  let reviewBusy = false;
  let bankSnapshot = null;
  let bankLoading = false;
  let bankError = '';
  let bankChecked = 0;
  const bankStates = {
    scheduled:['Programmé','blue'], in_progress:['En cours','blue'],
    pending_mandate_signature:['Mandat à signer','orange'], on_hold:['En attente chez Qonto','orange'],
    pending:['En cours','blue'], processing:['En cours','blue'], success:['Encaissé','green'],
    completed:['Encaissé','green'], paid:['Encaissé','green'], succeeded:['Encaissé','green'],
    failed:['Rejeté','red'], declined:['Rejeté','red'], rejected:['Rejeté','red'],
    returned:['Retourné · non encaissé','red'], refunded:['Remboursé','red'],
    canceled:['Annulé','gray'], cancelled:['Annulé','gray']
  };
  const frequencies = {one_off:'Une fois', daily:'Quotidienne', weekly:'Hebdomadaire', monthly:'Mensuelle',
    quarterly:'Trimestrielle', yearly:'Annuelle', custom:'Personnalisée'};
  function hasBankSchedule() {
    return currentLines.some(line => !isCpfQontoLine(line) && (line.qonto_direct_debit_mandate_id ||
      line.qonto_direct_debit_subscription_id || line.directDebitInstallments?.some(it => it.qonto_direct_debit_collection_id || it.qonto_direct_debit_subscription_id)));
  }
  async function readBankSchedule(force=false) {
    if (!scheduleSection?.open || !hasBankSchedule() || bankLoading || (!force && Date.now()-bankChecked < 300000)) return;
    bankLoading = true;
    bankError = '';
    bankChecked = Date.now();
    renderInstallments(computeFinance(currentLines));
    try {
      const url = `/api/billing/trainee/${encodeURIComponent(traineeId)}/session/${encodeURIComponent(sessionId)}/bank-schedule`;
      const response = await fetch(url,{headers:{Accept:'application/json'},cache:'no-store'});
      const data = await parseJsonResponse(response,'Lecture Qonto impossible.');
      if (!response.ok || !data.ok) throw new Error(data.error || 'Lecture Qonto impossible.');
      bankSnapshot = data;
    } catch (error) {
      bankError = error.message;
    } finally {
      bankLoading = false;
      render(currentLines);
    }
  }
  scheduleSection?.addEventListener('toggle', () => { if (scheduleSection.open) readBankSchedule(); });

  function scheduleDate(value, missing='Date à confirmer') {
    const when=scheduleEventDate(value);
    return esc(when?formatIsoDateFr(when.day):missing);
  }
  function scheduleTable(headings, rows, empty) {
    if (!rows.length) return `<p class="schedule-empty">${esc(empty)}</p>`;
    return `<table class="schedule-table"><thead><tr>${headings.map(h=>`<th scope="col">${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table>`;
  }
  function sameDayNotices(upcoming) {
    const groups = new Map();
    for (const sub of upcoming) {
      if (!sub.date || !['scheduled','in_progress'].includes(sub.status)) continue;
      const day = groups.get(sub.date) || {count:0,cents:0};
      day.count++;
      day.cents+=sub.amount_cents;
      groups.set(sub.date,day);
    }
    return [...groups].filter(([,d])=>d.count>1).map(([date,d]) =>
      `<div class="schedule-notice"><span><strong>${scheduleDate(date)}</strong> · ${d.count} prélèvements programmés, soit <strong>${fmtMoney(d.cents/100)}</strong></span></div>`
    ).join('');
  }
  function nextBankOperations(upcoming,today) {
    const next=[];
    for (const row of upcoming) {
      const issued=row.open_collections || [];
      const dated=issued.filter(item=>!item.date || item.date>=today);
      if (issued.length && issued.length===row.remaining_count) {
        next.push(...dated.map(item=>({...item,frequency:row.frequency,reference:row.reference,end_date:row.end_date})));
        continue;
      }
      if (row.date && row.date<today && !issued.length) continue;
      const first=dated.filter(item=>item.date).sort((a,b)=>a.date.localeCompare(b.date))[0];
      const nextDate=row.date>=today?row.date:null;
      const firstIsIssued=first && (!nextDate || first.date<=nextDate);
      next.push({...row,date:firstIsIssued?first.date:nextDate,amount_cents:firstIsIssued?first.amount_cents:row.amount_cents});
    }
    return next.sort((a,b)=>(a.date || '9999').localeCompare(b.date || '9999'));
  }
  function operationTable(records,today) {
    const rows = records.map(row => {
      const scheduled=(!row.subscription_id && row.status==='in_progress' && row.date) ||
        (row.status==='pending' && row.date>today);
      const state=scheduled?bankStates.scheduled:bankStates[row.status];
      const detail = [
        ...(row.open_collections || []).map(item=>`<span>Prélèvement émis · ${scheduleDate(item.date,'Date de présentation non communiquée')} · ${fmtMoney(item.amount_cents/100)} · ${esc(bankStates[item.status]?.[0] || 'Statut à confirmer')}</span>`),
        row.end_date && row.frequency!=='one_off' && `<span>Fin de la programmation Qonto · ${scheduleDate(row.end_date)}</span>`,
        row.reference && `<span>Libellé · ${esc(row.reference)}</span>`,
        row.id && `<span>Référence Qonto · ${esc(row.id)}</span>`
      ].filter(Boolean).join('');
      const date=scheduleDate(row.date,'En attente de date');
      const occurrence=row.frequency==='one_off'?'Ponctuel':(frequencies[row.frequency] || 'Fréquence à confirmer');
      const seriesTotal = row.remaining_count>1 && Number.isSafeInteger(row.remaining_cents)
        ? `<small>${row.remaining_count} échéances restantes · ${fmtMoney(row.remaining_cents/100)}</small>` : '';
      return `<tr><td>${detail?`<details data-operation-id="next-${esc(row.id)}"><summary>${date}</summary><div class="schedule-operation">${detail}</div></details>`:date}</td>
        <td>${esc(occurrence)}</td><td>${badge(...(state || ['Statut à confirmer','orange']))}</td><td><strong>${fmtMoney(row.amount_cents/100)}</strong>${seriesTotal}</td></tr>`;
    });
    return scheduleTable(['Date prévue','Fréquence','Statut Qonto','Montant'],rows,'Aucun prélèvement à venir dans Qonto.');
  }
  function initialTable(items, multipleLines=false) {
    const ordered=[...items].sort((a,b)=>(scheduleEventDate(a.date)?.day || '9999').localeCompare(scheduleEventDate(b.date)?.day || '9999'));
    const headings=multipleLines?['Date convenue','Financement','Montant convenu']:['Date convenue','Montant convenu'];
    const rows=ordered.map(item=>`<tr><td>${scheduleDate(item.date,'Date absente du plan initial')}</td>
      ${multipleLines?`<td>${esc(item.line.financeurName || item.line.financingType || 'Non précisé')}</td>`:''}<td><strong>${fmtMoney(item.amount)}</strong></td></tr>`);
    return scheduleTable(headings,rows,'Aucun échéancier initial pour ce dossier.');
  }

  function scheduleStats(entries) {
    return `<div class="schedule-totals">${entries.map(([label,value,tone])=>`<div class="schedule-stat ${tone?'is-'+tone:''}"><span>${esc(label)}</span><strong>${value}</strong></div>`).join('')}</div>`;
  }

  function scheduleBalances(lines, {initial = false} = {}) {
    let planned = 0, paid = 0;
    for (const line of lines) {
      const original = line.initialDebitSchedule || [];
      // The frozen plan may contain only the first series of debits. Use it
      // for history, or as a fallback for older lines without a current total.
      const hasCurrentTotal = canonicalInvoiceEntry(line)?.total_amount_cents != null ||
        line.amountTTC != null || line.amount != null;
      planned += original.length && (initial || !hasCurrentTotal)
        ? original.reduce((sum,row)=>sum+Math.round(Number(row.amount)*100),0)
        : Math.round(lineAmount(line)*100);
      paid += Math.round(linePaid(line)*100);
    }
    return {planned, paid, outstanding: paymentDueCents(planned-paid)};
  }

  function initialScheduleSummary(lines,items) {
    const {planned,paid,outstanding} = scheduleBalances(lines, {initial:true});
    return scheduleStats([
      ['Total prévu',lines.length?fmtMoney(planned/100):'—'],
      ['Déjà payé',lines.length?fmtMoney(paid/100):'—'],
      ['Reste à payer',lines.length?fmtMoney(outstanding/100):'—'],
      ['Échéances initiales',items.length]
    ]);
  }

  function updatedScheduleSummary(lines,upcoming,c,today) {
    const activeLines=lines.filter(line=>!['canceled','cancelled','deleted'].includes(String(line.invoiceStatus||'').toLowerCase()));
    if (!activeLines.length && !upcoming.length) return '';
    const showDate=scheduleView==='summary';
    const heading='<h4>Prélèvements SEPA</h4>';
    const openDetails=showDate?'<button type="button" class="schedule-sepa-link" data-schedule-target="next">Voir les échéances <span aria-hidden="true">→</span></button>':'';
    const header=`<header>${heading}${openDetails}</header>`;
    let unavailable='';
    if (!hasBankSchedule() && !upcoming.length) {
      unavailable='Aucun mandat ou prélèvement Qonto rattaché à cet échéancier.';
    } else if (bankLoading || bankError || !bankSnapshot) {
      unavailable=bankLoading?'Lecture des prélèvements dans Qonto…':'Programmation indisponible. Actualisez Qonto pour connaître les montants.';
    }
    if (unavailable) return `<section class="schedule-sepa">${header}<p class="schedule-sepa-message" role="status">${unavailable}</p></section>`;
    const {planned,paid,outstanding}=scheduleBalances(activeLines);
    const confirmed=upcoming.filter(row=>['scheduled','in_progress','processing','pending','on_hold'].includes(row.status));
    const exact=confirmed.every(row=>Number.isSafeInteger(row.remaining_cents) && row.remaining_cents>0);
    const scheduled=confirmed.reduce((sum,row)=>sum+(row.remaining_cents ?? row.confirmed_cents ?? (row.date>=today?row.amount_cents:0)),0);
    const history=bankSnapshot?.history || [];
    const bankPaid=history.filter(row=>['paid','completed','succeeded','success'].includes(row.status)).reduce((sum,row)=>sum+row.amount_cents,0);
    const reversedIds=new Set(history.filter(installmentIsRejected).map(row=>row.id));
    const recordedDebits=activeLines.every(line=>line.qontoCollectedAmountCents!=null)
      ? activeLines.reduce((sum,line)=>sum+Number(line.qontoCollectedAmountCents),0) : paid;
    const paidNeedsSync=bankPaid>recordedDebits || activeLines.some(line=>(line.directDebitInstallments || []).some(row=>
      ['paid','completed','succeeded','success'].includes(row.status) && reversedIds.has(row.qonto_direct_debit_collection_id)));

    // Money earmarked for cash is still unpaid but should not be scheduled as a debit.
    const cashReserved=c.cashPaymentEnabled?Math.max(0,Math.round((c.cashPlanned-c.cashPaid)*100)):0;
    const dossierOutstanding=Math.round(Math.max(0,c.resteAPayer)*100);
    let balanceToCover=Math.min(outstanding,Math.max(0,dossierOutstanding-cashReserved));
    if (currentFinancialSummary?.by_financer && activeLines.every(line=>['PERSONNEL','AUTRE'].includes(line.financingType))) {
      const byFinancer=['PERSONNEL','AUTRE'].reduce((sum,type)=>{
        const balance=scheduleBalances(activeLines.filter(line=>line.financingType===type)).outstanding;
        const unpaid=currentFinancialSummary.by_financer[type]?.remaining_amount_cents;
        if (unpaid==null) return sum+balance;
        return sum+Math.min(balance,Math.max(0,unpaid-(type==='PERSONNEL'?cashReserved:0)));
      },0);
      balanceToCover=Math.min(balanceToCover,byFinancer);
    }
    const gap=balanceToCover-scheduled;
    const date=confirmed.flatMap(row=>[row.date,...(row.open_collections || []).map(item=>item.date)])
      .filter(day=>day && day>=today).sort()[0];
    const firstDate=showDate && date?`<small>Prochaine date · ${scheduleDate(date)}</small>`:'';
    let result;
    let tone='';
    if (paidNeedsSync) {
      result='Encaissements à rapprocher avec Qonto';
    } else if (upcoming.some(row=>row.status==='pending_mandate_signature') ||
               (!upcoming.length && activeLines.some(line=>line.qonto_direct_debit_mandate_id && lineHasPendingMandate(line)))) {
      result='Signature du mandat en attente';
    } else if (confirmed.length!==upcoming.length) {
      result='Confirmation de Qonto en attente';
    } else if (!exact) {
      result='Nombre de prélèvements restant à confirmer';
    } else if (planned<=0) {
      result='Montant initial à renseigner';
    } else if (gap>0) {
      tone='is-due';
      const external=activeLines.length && activeLines.every(line=>lineHasExternalInvoice(line)
        && line.directDebitInstallments?.some(row=>row.qonto_schedule_bounded));
      result=`<strong>${fmtMoney(gap/100)}</strong> ${external?'hors échéancier SEPA':'à programmer'}`;
    } else if (gap<0) {
      tone='is-due';
      result=`<strong>${fmtMoney(-gap/100)}</strong> programmés en trop`;
    } else if (scheduled>0) {
      tone='is-covered';
      result='Solde SEPA entièrement programmé';
    } else {
      result='Aucun prélèvement supplémentaire à programmer';
    }
    const label=confirmed.some(row=>['processing','pending','on_hold'].includes(row.status))?'Programmé ou en cours chez Qonto':'Programmé chez Qonto';
    const program=confirmed.length || !upcoming.length?`<strong>${exact?'':'Au moins '}${fmtMoney(scheduled/100)}</strong>`:'Aucun montant confirmé';
    // Show the action where the missing amount is actually displayed.
    const addAction=tone==='is-due'&&gap>0&&!paidNeedsSync&&exact&&
      confirmed.length===upcoming.length&&currentLines.some(canScheduleAdditionalQontoDebit)
      ?'<button class="btn btn-primary" type="button" data-add-qonto-debit>+ Programmer une nouvelle échéance</button>':'';
    return `<section class="schedule-sepa">${header}<div class="schedule-sepa-body"><div><span class="schedule-sepa-label">${label}</span>${program}${firstDate}</div>
      <div class="schedule-sepa-result ${tone}" style="display:flex;align-items:center;justify-content:flex-end;gap:10px;flex-wrap:wrap"><span>${result}</span>${addAction}</div></div></section>`;
  }

  function reviewSelection(lines) {
    const result={};
    for(const line of lines) {
      const treated=new Set(line.debitRejectionReview?.treated || []);
      const keys=new Set([...(line.debitRejectionReview?.pending || []), ...(bankSnapshot?.rejectionKeys?.[line.id] || [])]);
      const pending=[...keys].filter(key=>!treated.has(key));
      if(pending.length) result[line.id]=pending;
    }
    return result;
}

  function dossierBalance(c) {
    const balance=Math.max(0,c.resteAPayer);
    return `<section class="schedule-balance" aria-label="Montants du dossier hors CPF">
      <div class="schedule-balance-label">Montants du dossier <span>Hors CPF</span></div>
      ${scheduleStats([['Total prévu',fmtMoney(c.objectifFacturation)],['Déjà payé',fmtMoney(c.totalPaye),'green'],
        ['Reste à payer',fmtMoney(balance),balance>0?'amber':'green']])}</section>`;
  }

  function scheduleEventDate(value) {
    const raw=String(value || '').trim();
    const legacy=raw.match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
    const iso=legacy?`${legacy[3]}-${legacy[2]}-${legacy[1]}`:raw;
    const match=iso.match(/^(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$/i);
    if (!match) return null;
    const check=new Date(match[1]+'T12:00:00Z');
    if (!Number.isFinite(check.getTime()) || check.toISOString().slice(0,10)!==match[1]) return null;
    if (!match[3]) return {day:match[1],time:'',stamp:null};
    const instant=new Date(iso);
    if (!Number.isFinite(instant.getTime())) return null;
    const local=instant.toLocaleString('sv-SE',{timeZone:'Europe/Paris',dateStyle:'short',timeStyle:'medium'});
    const [day,time]=local.split(' ');
    return {day,time:time.slice(0,5),stamp:instant.getTime()};
  }

  function scheduleEventsTable(events, empty, ascending=false, view='') {
    const dated=[], undated=[];
    for (const event of events) {
      const when=scheduleEventDate(event.date);
      (when?dated:undated).push({event,when});
    }
    const direction=ascending?1:-1;
    dated.sort((a,b)=>{
      const day=direction*a.when.day.localeCompare(b.when.day);
      if (day) return day;
      if (a.when.stamp!=null && b.when.stamp!=null && a.when.stamp!==b.when.stamp) {
        return direction*(a.when.stamp-b.when.stamp);
      }
      // A known day without a time cannot be ordered within that day's timed actions.
      if (a.when.time || b.when.time) return Number(!a.when.time)-Number(!b.when.time);
      return String(a.event.key).localeCompare(String(b.event.key));
    });
    undated.sort((a,b)=>String(a.event.plannedDate || '9999').localeCompare(String(b.event.plannedDate || '9999')) ||
      String(a.event.key).localeCompare(String(b.event.key)));
    function row({event,when}) {
      const planned=scheduleEventDate(event.plannedDate)?.day;
      const details=(event.details || []).filter(Boolean).map(value=>`<span>${esc(value)}</span>`).join('');
      const title=details
        ? `<details data-operation-id="${esc(event.key)}"><summary>${esc(event.label)}</summary><div class="schedule-operation">${details}</div></details>`
        : esc(event.label);
      const context=[when && planned && (!event.dateRole || planned!==when.day) && 'Échéance du '+formatIsoDateFr(planned),
        event.context,event.source].filter(Boolean).join(' · ');
      const date=when?`<time datetime="${esc(when.stamp!=null?new Date(when.stamp).toISOString():when.day)}">${scheduleDate(when.day)}</time>`:
        planned?`<time datetime="${esc(planned)}">${scheduleDate(planned)}</time>`:'—';
      const subdate=when?[when.time,event.dateRole].filter(Boolean).join(' · '):'';
      return `<tr><td>${date}${subdate?`<small class="schedule-event-time">${esc(subdate)}</small>`:''}</td><td>${title}<small class="schedule-event-context">${esc(context)}</small></td><td>${badge(...event.state)}</td><td>${event.amount==null?'—':fmtMoney(event.amount)}</td></tr>`;
    }
    const headings=[ascending?'Date prévue':'Date','Opération','Situation',view==='history'?'Montant concerné':'Montant'];
    const timeline=dated.length || !undated.length?scheduleTable(headings,dated.map(row),empty):'';
    if (!undated.length) return timeline;
    const cancellations=undated.every(({event})=>event.undatedCancellation);
    const heading=cancellations?'Annulations sans date communiquée par Qonto':
      ascending?'Échéances en attente de date':'Opérations sans date communiquée';
    const dateColumn=undated.some(({event})=>event.plannedDate)?'Échéance prévue':'Échéance';
    return timeline+`<details class="schedule-undated" data-operation-id="undated-${esc(view || (ascending?'next':'events'))}"><summary>${heading} (${undated.length})</summary>${scheduleTable([dateColumn,...headings.slice(1)],undated.map(row),'')}</details>`;
  }

  function transferEvents(lines) {
    const transfers = new Map();
    const manual = [];
    for (const line of lines.filter(line=>!isCpfQontoLine(line))) {
      const records = line.qontoBankTransfers || [];
      for (const record of records) {
        const id = record.id || record.transaction_id;
        if (!id) continue;
        const existing = transfers.get(id);
        if (existing) {
          if (existing.lineId!==line.id || existing.status!==record.status || existing.amount!==Number(record.amount_cents)/100) {
            existing.state=['À vérifier','orange'];
          }
          continue;
        }
        const state = {completed:['Encaissé','green'],reversed:['Annulé par la banque','red'],ambiguous:['À vérifier','orange']};
        transfers.set(id,{
          key:'transfer-'+id, lineId:line.id, status:record.status, date:record.paid_at || record.settled_at, dateRole:'Virement reçu',
          label:record.payer_name || record.label || 'Virement reçu', source:'Virement · '+bankTransferLabel(line),
          amount:Number(record.amount_cents)/100, state:state[record.status] || ['À vérifier','orange'],
          details:[record.reference, line.qontoInvoiceNumber, 'Référence Qonto · '+id]
        });
      }
      if (!records.length && line.paymentMode==='bank_transfer' && Number(line.amountPaid || line.amount_paid)>0) {
        manual.push({key:'manual-'+line.id,date:line.paidAt,label:'Virement enregistré',source:bankTransferLabel(line),
          amount:Number(line.amountPaid || line.amount_paid),state:['Saisi sur la fiche','blue'],details:[line.qontoInvoiceNumber]});
      }
    }
    return [...transfers.values(),...manual];
  }

  function debitActivity(lines,today) {
    const history=bankSnapshot?.history || [], upcoming=bankSnapshot?.upcoming || [];
    const issued=upcoming.flatMap(row=>row.open_collections || (row.subscription_id?[row]:[]));
    const historicIds=new Set(history.map(row=>row.id));
    const remote=new Map();
    for (const row of [...issued,...history]) remote.set(row.id,row);
    const overdue=upcoming.filter(row=>!row.subscription_id && row.date && row.date<today &&
      !(row.open_collections || []).some(item=>item.date===row.date));
    const remoteDates=new Set([...remote.values(),...overdue].map(row=>(row.subscription_id || row.id)+'/'+row.date));
    const undatedCollections=new Set([...remote.values()].filter(row=>!row.date).map(row=>row.subscription_id));
    const collectionIds=new Set(remote.keys());
    const events=[], pastCancellations=[];
    for (const row of [...remote.values(),...overdue]) {
      const booked=row.transaction_at || row.transaction_date;
      const isCollection=remote.has(row.id);
      const reason=installmentFailureReasonLabel(row.reason);
      events.push({key:(isCollection?'debit-':'schedule-')+row.id,
        date:booked || row.date,dateRole:booked?'Relevé bancaire':isCollection?'Présentation':'Échéance prévue',
        plannedDate:row.date,label:isCollection?'Prélèvement':'Prélèvement prévu',source:'Qonto',
        state:bankStates[row.status] || ['Statut à vérifier','orange'],amount:row.amount_cents/100,
        details:[row.reference,reason==='Motif bancaire non répertorié'?row.reason:reason,row.reason_code,'Référence Qonto · '+row.id],
        bankId:isCollection?row.id:null,terminal:historicIds.has(row.id)});
    }
    // Mark distinct presentations explicitly when their day, amount and result coincide.
    const sameDay=new Map();
    for (const event of events.filter(item=>item.bankId)) {
      const key=[scheduleEventDate(event.date)?.day,event.amount,event.state[0]].join('/');
      if (!sameDay.has(key)) sameDay.set(key,[]);
      sameDay.get(key).push(event);
    }
    for (const group of sameDay.values()) {
      if (group.length<2) continue;
      const suffixes=new Set(group.map(e=>String(e.bankId).slice(-8)));
      for (const e of group) {
        const ref=String(e.bankId);
        e.context='Réf. '+(ref.length>8 && suffixes.size===group.length?'…'+ref.slice(-8):ref);
      }
    }
    const changes=bankSnapshot?.changes || [];
    const bySubscription=new Map();
    for (const change of changes.filter(item=>item.kind==='collection')) {
      collectionIds.add(change.id);
      if (!change.subscription_id) continue;
      if (change.planned_date) remoteDates.add(change.subscription_id+'/'+change.planned_date);
      else undatedCollections.add(change.subscription_id);
      if (!bySubscription.has(change.subscription_id)) bySubscription.set(change.subscription_id,[]);
      bySubscription.get(change.subscription_id).push(change);
    }
    const paired=new Map();
    const cancelledPrograms=new Set(changes.filter(change=>change.kind==='subscription').map(change=>change.id));
    for (const sub of changes.filter(item=>item.kind==='subscription' && item.frequency==='one_off')) {
      const children=bySubscription.get(sub.id) || [];
      if (children.length!==1) continue;
      const child=children[0];
      // Combine only the same identified one-off, retaining its two Qonto references.
      if (sub.amount_cents===child.amount_cents && sub.planned_date===child.planned_date && (sub.date || '')===(child.date || '')) paired.set(child.id,sub);
    }
    const pairedSubs=new Set([...paired.values()].map(item=>item.id));
    for (const change of changes) {
      if (change.kind==='subscription' && pairedSubs.has(change.id)) continue;
      const isDebit=change.kind==='collection', parent=isDebit?paired.get(change.id):null;
      const event={key:'cancel-'+change.kind+'-'+change.id,date:change.date,plannedDate:change.planned_date,
        dateRole:'Annulation',label:parent?'Prélèvement et programmation annulés':isDebit?'Prélèvement annulé':'Programmation annulée',
        source:'Qonto',amount:change.amount_cents/100,state:['Annulé','gray'],undatedCancellation:true,
        details:[change.reference || parent?.reference,'Référence Qonto · '+change.id,parent && 'Programmation Qonto · '+parent.id],
        terminal:true,historyOnly:true};
      events.push(event);
      if (isDebit && change.planned_date && change.planned_date<today) {
        pastCancellations.push({...event,date:change.planned_date,dateRole:'Échéance prévue'});
      }
    }
    const subscriptions=new Set(upcoming.map(row=>row.subscription_id || row.id));
    const programs=new Map(upcoming.filter(row=>!row.subscription_id).map(row=>[row.id,row]));
    const bankReadToday=!bankLoading && !bankError && scheduleEventDate(bankSnapshot?.checked_at)?.day===today;
    const localUpcoming=[];
    for (const line of lines) {
      const saved=line.directDebitInstallments || [];
      const items=saved.length || bankSnapshot ? saved : (line.initialDebitSchedule || []);
      for (const [index,item] of items.entries()) {
        if (item.qonto_projection_only) continue;
        const cid=item.qonto_direct_debit_collection_id, sid=item.qonto_direct_debit_subscription_id;
        const state=bankStates[item.qonto_collection_status_raw || item.status || 'scheduled'];
        const terminal=Boolean(state && ['green','red','gray'].includes(state[1]));
        if (cid && collectionIds.has(cid)) continue;
        // A removal is an edit event; its due date is never the day of that edit.
        if (item.tracking_removed_at && (!terminal || state[1]==='gray')) continue;
        if (state?.[1]==='gray' && !cid && cancelledPrograms.has(sid)) continue;
        const date=installmentDate(item);
        if (!terminal && !item.tracking_pending_qonto && sid &&
            ((date>=today && subscriptions.has(sid)) || remoteDates.has(sid+'/'+date))) continue;
        const cancelled=state?.[1]==='gray';
        const actionDate=cancelled?(item.canceled_at || item.cancelled_at):(terminal && date>today?null:date);
        let situation=state, context='';
        if (!terminal) {
          situation=[saved.length?'Prévue sur la fiche':'Prévue au plan initial','gray'];
          const program=sid && programs.get(sid);
          if (item.tracking_pending_qonto) {
            situation=['Prévision locale','blue'];
          } else if (cid && item.qonto_collection_status_raw && state) {
            situation=state;
            context='Dernier statut Qonto enregistré';
          } else if (bankReadToday && program && !cid && date && date<today && !undatedCollections.has(sid)) {
            situation=['Aucun prélèvement présenté à cette date','gray'];
            const next=nextBankOperations([program],today).find(row=>row.date);
            if (next) context='Prochaine date indiquée par Qonto · '+formatIsoDateFr(next.date);
          }
        }
        const local={key:'local-'+line.id+'-'+index,date:actionDate,plannedDate:date,
          dateRole:cancelled?'Annulation':'Échéance prévue',label:'Échéance de la fiche',source:'Suivi local',context,
          amount:Number(item.amount),state:situation,
          details:[line.qontoInvoiceNumber,cid && 'Référence Qonto · '+cid],terminal};
        if (!terminal && !item.excluded_from_schedule_totals && (!date || date>=today)) localUpcoming.push(local);
        else if (terminal || !item.excluded_from_schedule_totals) events.push(local);
      }
    }
    const past=[], journal=[];
    for (const event of events) {
      const day=scheduleEventDate(event.date)?.day;
      if (event.terminal || (day && day<=today)) journal.push(event);
      if (!event.historyOnly && day && (day<today || (day===today && event.terminal))) past.push(event);
    }
    return {past:[...past,...pastCancellations],history:journal,localUpcoming};
  }

  function cashScheduleEvents(c) {
    const total=currentFinancialSummary?.cash_paid_total_cents ?? Math.round(c.cashPaid*100);
    if (!(total>0)) return [];
    const events=(window.getFinanceCashInstallments?.() || []).filter(item=>Number(item.amount)>0).map((item,i)=>({
      key:'cash-'+i,date:item.date,label:'Versement en espèces',source:'Suivi local',amount:Number(item.amount),
      state:['Encaissé','green'],details:[item.comment]
    }));
    const rest=total-events.reduce((sum,item)=>sum+Math.round(item.amount*100),0);
    if (rest>0) events.push({key:'cash-settled',date:document.getElementById('cashPaymentSettledDate')?.value,
      label:'Règlement en espèces',source:'Suivi local',amount:rest/100,state:['Encaissé','green']});
    return events;
  }

  function scheduleAuditEvents(lines) {
    const labels={add:'Échéance ajoutée au suivi',update:'Échéance modifiée sur la fiche',delete:'Échéance retirée du suivi'};
    const events=[];
    for (const line of lines) {
      const removed=new Set();
      const removalKey=(row,index)=>JSON.stringify([row.qonto_direct_debit_collection_id || row.schedule_index || row.index || index+1,row.tracking_removed_at]);
      for (const [i,edit] of (line.financial_tracking_override?.edit_history || []).entries()) {
        const before=edit.before || [], after=edit.after || [];
        let index=after.findIndex((row,j)=>!before[j] || installmentDate(row)!==installmentDate(before[j]) ||
          Number(row.amount)!==Number(before[j].amount) || row.tracking_removed_at!==before[j].tracking_removed_at);
        if (edit.action==='delete' && before.length>after.length && index===-1) index=after.length;
        const previous=before[index], current=after[index];
        const affected=edit.action==='delete'?previous || current:current;
        if (edit.action==='delete' && current?.tracking_removed_at) removed.add(removalKey(current,index));
        const changes=[];
        if (edit.action==='update' && previous && current) {
          if (installmentDate(previous)!==installmentDate(current)) changes.push('Ancienne date · '+formatIsoDateFr(installmentDate(previous)));
          if (Number(previous.amount)!==Number(current.amount)) changes.push('Ancien montant · '+fmtMoney(previous.amount));
        }
        events.push({key:'edit-'+line.id+'-'+i,date:edit.at || current?.tracking_removed_at,
          plannedDate:affected && installmentDate(affected),label:labels[edit.action] || 'Modification du calendrier',
          source:'Fiche stagiaire',state:['Sans mouvement bancaire','blue'],amount:affected?.amount,
          context:changes.join(' · '),details:[edit.by && 'Modifié par '+edit.by,line.qontoInvoiceNumber]});
      }
      // Older edits can outlive the capped audit log. Keep their actual removal timestamp.
      for (const [i,row] of (line.directDebitInstallments || []).entries()) {
        if (!row.tracking_removed_at || removed.has(removalKey(row,i))) continue;
        events.push({key:'removed-'+line.id+'-'+i,date:row.tracking_removed_at,plannedDate:installmentDate(row),label:labels.delete,
          source:'Fiche stagiaire',state:['Sans mouvement bancaire','blue'],amount:row.amount,details:[line.qontoInvoiceNumber]});
      }
    }
    return events;
  }


  function financialScheduleSummary(c,lines,upcoming,today) {
    const methods=paymentMethodTotals(c,currentLines,currentFinancialSummary);
    const financing=[['Prix de la formation',c.prixFormation],...[
      ['CPF',c.montantCpf],['Financement personnel',c.personalFundingPlanned],['Autres financements',c.otherFundingPlanned]
    ].filter(([,amount])=>amount>0)];
    const billed=[['Facturé',c.totalFacture]];
    if (c.resteAFacturer>0.005) billed.push(['À facturer',c.resteAFacturer]);
    if (c.resteAFacturer< -0.005) billed.push(['Facturé au-delà du montant prévu',-c.resteAFacturer]);
    const groups=[
      ['Financement',financing],
      ['Facturation hors CPF',billed],
      ['Règlements reçus hors CPF',methods.map(([method,cents])=>[method,cents/100])]
    ];
    const detail=groups.map(([title,rows])=>`<section><h5>${title}</h5>${rows.length?`<dl>${rows.map(([label,value])=>
      `<div><dt>${esc(label)}</dt><dd>${fmtMoney(value)}</dd></div>`).join('')}</dl>`:'<p>Aucun règlement reçu.</p>'}</section>`).join('');
    const overpayment=Math.round((c.totalPaye-c.objectifFacturation)*100);
    const surplus=overpayment>0?`<p class="schedule-surplus"><span>Trop-perçu sur le dossier</span> <strong>${fmtMoney(overpayment/100)}</strong></p>`:'';
    return surplus+updatedScheduleSummary(lines,upcoming,c,today)+
      `<details class="schedule-financial-details" data-operation-id="financial-breakdown"><summary>Détail du financement, des factures et des règlements</summary>
        <div class="schedule-financial-lines">${detail}</div></details>`;
  }

  function scheduleReadView(c, canEdit) {
    const lines=currentLines.filter(line=>!isCpfQontoLine(line) && (line.initialDebitSchedule?.length ||
      line.paymentMode==='sepa_direct_debit' || line.directDebitInstallments?.length || line.qonto_direct_debit_subscription_id));
    const initial=lines.flatMap(line=>(line.initialDebitSchedule || []).map(row=>({...row,line})));
    const upcoming=bankSnapshot?.upcoming || [];
    const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Paris'}).format(new Date());
    const views=[['plan','Échéancier initial'],['past','Échéances passées'],['next','Prochaines échéances'],
      ['history','Historique complet'],['transfers','Virements'],['summary','Synthèse financière']];
    const tabs=views.map(([key,title])=>{
      const count=key==='past' && c.nombreRejets>0
        ? ` <span class="schedule-tab-count" title="Rejets à traiter">${c.nombreRejets} rejet${c.nombreRejets>1?'s':''}</span>` : '';
      return `<button type="button" role="tab" id="schedule-tab-${key}" aria-selected="${key===scheduleView}" aria-controls="schedule-panel" tabindex="${key===scheduleView?0:-1}" data-schedule-view="${key}">${title}${count}</button>`;
    }).join('');
    const bankView=['past','next','history','summary'].includes(scheduleView) && hasBankSchedule();
    const checked=Date.parse(bankSnapshot?.checked_at || '');
    const stamp=Number.isFinite(checked)?new Date(checked).toLocaleString('fr-FR',{timeZone:'Europe/Paris',dateStyle:'short',timeStyle:'short'}):'';
    const source=bankLoading?'Lecture de Qonto en cours…':[
      bankError,stamp?`Dernière lecture Qonto le ${stamp}`:''
    ].filter(Boolean).join(' · ');
    let content;
    switch (scheduleView) {
      case 'plan': {
        const total=initial.reduce((sum,row)=>sum+Math.round(Number(row.amount)*100),0);
        const totalDiffers=total!==Math.round(c.objectifFacturation*100);
        content=(initial.length?`<div class="schedule-view-head"><h4>Échéances convenues au départ</h4><span>${initial.length} échéance${initial.length>1?'s':''}${totalDiffers?' · '+fmtMoney(total/100)+' au plan initial':''}</span></div>`:'')+
          initialTable(initial,new Set(initial.map(row=>row.line.id)).size>1);
        break;
      }
      case 'past':
        content='<div class="schedule-view-head"><h4>Échéances arrivées à terme</h4><span>Plus récentes en premier</span></div>'+
          scheduleEventsTable(debitActivity(lines,today).past,hasBankSchedule() && !bankSnapshot?'Les échéances bancaires passées seront affichées après lecture de Qonto.':'Aucune échéance passée sur ce dossier.');
        break;
      case 'next': {
        const next=nextBankOperations(upcoming,today);
        const local=debitActivity(lines,today).localUpcoming;
        const coverage=updatedScheduleSummary(lines,upcoming,c,today);
        content=coverage+sameDayNotices(next);
        if (bankSnapshot) content+='<div class="schedule-view-head"><h4>Calendrier Qonto</h4></div>'+operationTable(next,today);
        else if (!coverage && !local.length) content+=`<p class="schedule-empty">${bankLoading?'Chargement des programmations Qonto…':hasBankSchedule()?'Programmations Qonto indisponibles.':'Aucune programmation Qonto rattachée à cette fiche.'}</p>`;
        if (local.length) content+='<div class="schedule-view-head"><h4>Prévisions de la fiche</h4></div>'+scheduleEventsTable(local,'',true);
        break;
      }
      case 'history':
        content='<div class="schedule-view-head"><h4>Journal des opérations</h4><span>Plus récentes en premier</span></div>'+
          scheduleEventsTable([...debitActivity(lines,today).history,...transferEvents(currentLines),...cashScheduleEvents(c),...scheduleAuditEvents(lines)],hasBankSchedule() && !bankSnapshot?'Les opérations bancaires seront affichées après lecture de Qonto.':'Aucune opération dans l’historique.',false,'history');
        break;
      case 'transfers':
        content=`<div class="schedule-view-head"><h4>Virements rattachés au dossier</h4>${readOnly?'':'<button type="button" class="btn btn-primary" data-schedule-transfer>Rattacher un virement</button>'}</div>`+
          scheduleEventsTable(transferEvents(currentLines),'Aucun virement rattaché à ce dossier.');
        break;
      case 'summary':
        content=financialScheduleSummary(c,lines,upcoming,today);
        break;
    }
    let review='';
    if (scheduleView==='past' && c.nombreRejets) {
      const plural=c.nombreRejets>1;
      const label=plural?'Marquer ces rejets comme traités':'Marquer ce rejet comme traité';
      review=`<div class="schedule-notice schedule-rejections"><strong>${c.nombreRejets} rejet${plural?'s':''} à traiter</strong>
        ${readOnly?'':`<button type="button" data-ack-rejections ${reviewBusy?'disabled':''}>${label}</button>`}</div>`;
    } else if (scheduleView==='past' && c.nombreRejetsTraites) {
      review=`<p class="schedule-review-done">${c.nombreRejetsTraites} rejet${c.nombreRejetsTraites>1?'s traités':' traité'}</p>`;
    }
    const confirmedUpcoming=upcoming.filter(row=>['scheduled','in_progress','processing','pending','on_hold'].includes(String(row.status||'')));
    const knownUpcoming=confirmedUpcoming.length===upcoming.length&&confirmedUpcoming.every(row=>Number.isSafeInteger(row.remaining_cents)&&row.remaining_cents>0);
    const alreadyScheduled=confirmedUpcoming.reduce((sum,row)=>sum+Number(row.remaining_cents||0),0);
    const canAddDebit=scheduleView==='next'&&!readOnly&&!!bankSnapshot&&!bankLoading&&!bankError&&knownUpcoming&&
      Math.round(c.resteAPayer*100)>alreadyScheduled&&currentLines.some(canScheduleAdditionalQontoDebit);
    const actions=bankView || canAddDebit || (canEdit && scheduleView==='next')?`<div class="schedule-actions">
      ${bankView?`<small role="status">${esc(source)}</small><button type="button" data-bank-refresh aria-disabled="${bankLoading}">Actualiser Qonto</button>`:''}
      ${canAddDebit?'<button type="button" class="btn btn-primary" data-add-qonto-debit>+ Programmer une nouvelle échéance</button>':''}
      ${canEdit && scheduleView==='next'?'<button type="button" data-edit-schedule>Modifier le suivi local</button>':''}</div>`:'';
    return `<div class="schedule-nav" role="tablist" aria-label="Échéancier et prélèvements">${tabs}</div>
      <div class="schedule-content" id="schedule-panel" role="tabpanel" aria-labelledby="schedule-tab-${scheduleView}" tabindex="0">
      ${dossierBalance(c)}${content}${review}${actions}</div>`;

  }

  function bindRejectionReview(container) {
    const button=container.querySelector('[data-ack-rejections]');
    if (!button || readOnly) return;
    const selection=reviewSelection(currentLines);
    const bankProof=bankSnapshot?.rejectionProof || '';
    button.onclick=async ()=>{
      if (reviewBusy) return;
      reviewBusy=true;
      button.disabled=true;
      try {
        await billingApi(`/api/billing/trainee/${encodeURIComponent(traineeId)}/session/${encodeURIComponent(sessionId)}/acknowledge-rejections`,{rejections:selection,bankProof});
        if (billingLoadPromise) await billingLoadPromise;
        await load();
        installmentEditFeedback('Le traitement des rejets affichés est enregistré.');
      } catch(error) {
        installmentEditFeedback(error.message || 'Enregistrement impossible.',true);
      } finally {
        reviewBusy=false;
        const current=container.querySelector('[data-ack-rejections]');
        if(current) current.disabled=false;
      }
    };
}

  function renderInstallments(c){
    if (installmentDraftActive || installmentEditBusy) return;
    const items=[...c.effectiveInstallments].sort((a,b)=>installmentDate(a).localeCompare(installmentDate(b)));
    const candidates=currentLines.filter(line=>!isCpfQontoLine(line) && line.paymentMode==='sepa_direct_debit'
      && !line.registrationCancelled && !['cancelled','deleted'].includes(line.invoiceStatus));
    const container=document.getElementById('financeInstallments');
    if (!container) return;
    const feedback='<div id="installmentEditFeedback" role="status" aria-live="polite" hidden></div>';
    if (!editingSchedule || readOnly) {
      const active=document.activeElement;
      let focusSelector='';
      if (container.contains(active)) {
        if (active.id) focusSelector='#'+CSS.escape(active.id);
        else if (active.matches('summary') && active.parentElement.dataset.operationId) {
          focusSelector='[data-operation-id="'+CSS.escape(active.parentElement.dataset.operationId)+'"] > summary';
        } else {
          const action=['data-bank-refresh','data-ack-rejections','data-schedule-transfer','data-edit-schedule','data-schedule-target'].find(name=>active.hasAttribute(name));
          if (action) focusSelector='['+action+']';
        }
      }
      const expanded = new Set([...container.querySelectorAll('[data-operation-id][open]')].map(el=>el.dataset.operationId));
      container.innerHTML=feedback+scheduleReadView(c,!readOnly && candidates.length>0);
      bindRejectionReview(container);
      container.querySelectorAll('[data-operation-id]').forEach(el=>{ if(expanded.has(el.dataset.operationId)) el.open=true; });
      if (focusSelector) container.querySelector(focusSelector)?.focus({preventScroll:true});
      const tabs = [...container.querySelectorAll('[data-schedule-view]')];
      function showView(key) {
        scheduleView=key;
        renderInstallments(c);
        container.querySelector('[role="tab"][aria-selected="true"]')?.focus({preventScroll:true});
      }
      container.querySelectorAll('[data-schedule-target]').forEach(button=>{
        button.onclick=()=>showView(button.dataset.scheduleTarget);
      });
      tabs.forEach((button,index)=>{
        button.onclick=()=>showView(button.dataset.scheduleView);
        button.onkeydown=event=>{
          const targets={ArrowLeft:(index+tabs.length-1)%tabs.length,ArrowRight:(index+1)%tabs.length,Home:0,End:tabs.length-1};
          if (!(event.key in targets)) return;
          event.preventDefault();
          tabs[targets[event.key]].click();
        };
      });
      container.querySelector('[data-schedule-transfer]')?.addEventListener('click',openBankTransferModal);
      container.querySelector('[data-edit-schedule]')?.addEventListener('click',()=>{
        editingSchedule=true;
        renderInstallments(c);
        container.querySelector('[data-close-editor]')?.focus();
      });
      container.querySelector('[data-bank-refresh]')?.addEventListener('click',()=>readBankSchedule(true));
      container.querySelectorAll('[data-add-qonto-debit]').forEach(button=>button.addEventListener('click',openAdditionalQontoDebitModal));
      return;
    }
    const rows=items.map((it,i)=>{
      const paid=['completed','paid','succeeded','success'].includes(it.status);
      const canRemove=!paid && !['processing','in_progress','submitted','on_hold'].includes(it.qonto_collection_status_raw || it.status) && candidates.includes(it.line);
      const canEdit=canRemove && !installmentIsRejected(it);
      const date=canEdit?`<input type="date" data-edit-installment-date="${i}" value="${esc(installmentDate(it))}" aria-label="Date de l’échéance">`:scheduleDate(installmentDate(it));
      const amount=canEdit?`<input type="number" data-edit-installment-amount="${i}" value="${Number(it.amount||0).toFixed(2)}" min="0.01" max="1000000" step="0.01" required aria-label="Montant de l’échéance en euros">`:fmtMoney(it.amount);
      const actions=canRemove?`<div class="finance-actions"><button type="button" class="btn btn-primary" data-save-installment="${i}" hidden>Enregistrer</button><button type="button" class="btn btn-outline" data-cancel-installment="${i}" hidden>Annuler</button><button type="button" class="qonto-action-btn qonto-action-btn--danger" data-delete-installment="${i}">Retirer du suivi</button></div>`:'';
      return `<div class="finance-installment-row schedule-edit-row"><label>Date du suivi${date}</label><label>Montant (€)${amount}</label><span>${esc(installmentStatusLabel(it))}</span>${actions}</div>`;
    }).join('');
    const add=!readOnly&&candidates.length?`<div><button type="button" class="btn btn-outline" id="addTrackedInstallment">+ Ajouter une échéance</button><form id="newTrackedInstallment" class="finance-installment-add" hidden><label${candidates.length===1?' hidden':''}>Financement<select name="lineId">${candidates.map(line=>`<option value="${esc(line.id)}">${esc(line.financeurName||line.financingType)} · ${fmtMoney(line.amountTTC||line.amount)}</option>`).join('')}</select></label><label>Date<input name="date" type="date" required></label><label>Montant (€)<input name="amount" type="number" min="0.01" max="1000000" step="0.01" required inputmode="decimal"></label><div class="finance-actions"><button class="btn btn-primary" type="submit">Ajouter au suivi</button><button class="btn btn-outline" type="button" id="cancelNewInstallment">Annuler</button></div></form></div>`:'';
    container.innerHTML=feedback+'<div class="schedule-editor-head"><strong>Modifier l’échéancier de la fiche</strong><button type="button" class="btn btn-outline" data-close-editor>Terminer</button></div><p class="schedule-help">Ces modifications concernent le suivi local. Pour modifier ou annuler un prélèvement bancaire, utilisez Qonto.</p>'+rows+add;
    container.querySelector('[data-close-editor]').onclick=()=>{
      editingSchedule=false;
      renderInstallments(c);
      container.querySelector('[data-edit-schedule]')?.focus();
    };
    container.querySelectorAll('[data-edit-installment-date],[data-edit-installment-amount]').forEach(input=>input.addEventListener('input',()=>{
      installmentDraftActive=true;
      const row=input.closest('.finance-installment-row');
      lockInstallmentDraft(row);
      row.querySelector('[data-save-installment]').hidden=false;
      row.querySelector('[data-cancel-installment]').hidden=false;
    }));
    container.querySelectorAll('[data-cancel-installment]').forEach(button=>button.onclick=()=>{installmentDraftActive=false;installmentDraftContainer=null;renderInstallments(computeFinance(currentLines));});
    container.querySelectorAll('[data-save-installment]').forEach(button=>button.onclick=()=>{
      const item=items[Number(button.dataset.saveInstallment)],row=button.closest('.finance-installment-row');
      const date=row.querySelector('[data-edit-installment-date]'),amount=row.querySelector('[data-edit-installment-amount]');
      if(!date.value||!date.reportValidity()){installmentEditFeedback('Choisissez une date valide.',true);return;}
      if(!amount.reportValidity()){installmentEditFeedback('Indiquez un montant positif avec deux décimales maximum.',true);return;}
      saveInstallmentEdit(item.line,'update',{installmentIndex:item.sourceIndex,date:date.value,amount:Number(amount.value)});
    });
    container.querySelectorAll('[data-delete-installment]').forEach(button=>button.onclick=()=>{
      const item=items[Number(button.dataset.deleteInstallment)];
      if(!confirm(`Supprimer du suivi l’échéance du ${formatIsoDateFr(installmentDate(item))} de ${fmtMoney(item.amount)} ?\n\nLe prélèvement bancaire reste inchangé : son annulation doit être faite dans Qonto. L’historique est conservé.`))return;
      saveInstallmentEdit(item.line,'delete',{installmentIndex:item.sourceIndex});
    });
    const addButton=document.getElementById('addTrackedInstallment'),form=document.getElementById('newTrackedInstallment');
    if(addButton)addButton.onclick=()=>{installmentDraftActive=true;form.hidden=false;addButton.hidden=true;lockInstallmentDraft(form);form.elements.date.focus();};
    document.getElementById('cancelNewInstallment')?.addEventListener('click',()=>{installmentDraftActive=false;installmentDraftContainer=null;renderInstallments(computeFinance(currentLines));});
    if(form)form.onsubmit=event=>{
      event.preventDefault();if(!form.reportValidity())return;
      const line=candidates.find(item=>String(item.id)===form.elements.lineId.value);
      if(line)saveInstallmentEdit(line,'add',{date:form.elements.date.value,amount:Number(form.elements.amount.value)});
    };
  }
  function render(lines){
    if(addQontoDebitBtn){
      const candidates=lines.filter(canScheduleAdditionalQontoDebit);
      const balance=computeFinance(lines);
      const hasDebits=hasBankSchedule()&&(bankSnapshot?.upcoming?.length>0 || lines.some(line=>line.directDebitInstallments?.length));
      const ready=(bankSnapshot?.upcoming||[]).every(row=>
        ['scheduled','in_progress','processing','pending','on_hold'].includes(String(row.status||''))&&
        Number.isSafeInteger(row.remaining_cents)&&row.remaining_cents>0);
      const reserved=(bankSnapshot?.upcoming||[]).reduce((sum,row)=>sum+Number(row.remaining_cents||0),0);
      const canOffer=hasDebits&&!!bankSnapshot&&!bankLoading&&!bankError&&ready&&
        Math.round(balance.resteAPayer*100)>reserved;
      addQontoDebitBtn.hidden=!(candidates.length&&canOffer);
      addQontoDebitBtn.style.display=candidates.length&&canOffer?'':'none';
      addQontoDebitBtn.disabled=readOnly;
    }
    if(scheduleQontoDebitBtn){
      const candidates=lines.filter(canScheduleFirstQontoDebit);
      scheduleQontoDebitBtn.hidden=!candidates.length;
      scheduleQontoDebitBtn.style.display=candidates.length?'':'none';
      scheduleQontoDebitBtn.disabled=readOnly;
      scheduleQontoDebitBtn.textContent=candidates.some(pendingQontoDebitScheduling)?'Reprendre la programmation':'Programmer un prélèvement';
    }
    const c=computeFinance(lines); renderFinancingValidation(c, lines); renderSummary(c); renderBreakdown(lines,c); renderAlerts(lines,c); renderPayments(lines,c); renderInstallments(c);
    const hasChorusPanel=renderChorusControls(lines);
    if(!lines.length){ box.innerHTML = '<div class="finance-empty">Aucune ligne de facturation disponible. Vérifiez les montants de financement.</div>'; return; }
    box.innerHTML = lines.map(l=>{
      const has = !!(l.qontoInvoiceId || l.qontoDraftId);
      const cpfTrackingOnly = isCpfQontoLine(l);
      const external = lineHasExternalInvoice(l);
      const rowTone = invoiceBadge(l)==='green'?'finance-line--paid':(invoiceBadge(l)==='orange'?'finance-line--unpaid':(invoiceBadge(l)==='red'?'finance-line--danger':'finance-line--info'));
      const id = esc(l.id);
      const chorus = !hasChorusPanel && typeof l.chorusId === 'string' ? chorusToggle(l) : '';
      const view = has ? `<a class="qonto-action-btn qonto-action-btn--secondary" href="/admin/qonto/invoices/${encodeURIComponent(l.qontoInvoiceId||l.qontoDraftId||"")}/pdf" target="_blank" rel="noopener" data-action-control><span aria-hidden="true">👁</span> Voir</a>` : '';
      const create = canCreateInvoice(l) && !readOnly ? `<button class="qonto-action-btn qonto-action-btn--primary" data-create="${id}" data-action-control><span aria-hidden="true">🧾</span> ${invoiceActionText(l)}</button>` : '';
      const sync = has && !readOnly ? `<button class="qonto-action-btn qonto-action-btn--secondary qonto-desktop-secondary" data-sync-line="${id}" data-action-control><span aria-hidden="true">↻</span> Synchroniser</button>` : '';
      const finalize = !cpfTrackingOnly && has && l.invoiceStatus==='draft' && !readOnly ? `<button class="qonto-action-btn qonto-action-btn--primary" data-finalize="${id}" data-action-control><span aria-hidden="true">✓</span> Finaliser le brouillon</button>` : '';
      const reset = !cpfTrackingOnly && has && l.invoiceStatus==='draft' && !readOnly ? `<button class="qonto-action-btn qonto-action-btn--danger qonto-desktop-secondary" data-reset="${id}" data-action-control><span aria-hidden="true">✕</span> Dissocier le brouillon</button>` : '';
      const send = !cpfTrackingOnly && has && ['finalized'].includes(l.invoiceStatus) && !readOnly ? `<button class="qonto-action-btn qonto-action-btn--secondary qonto-desktop-secondary" data-send="${id}" data-action-control><span aria-hidden="true">✉</span> Envoyer par Qonto</button>` : '';
      const resendMandate = !cpfTrackingOnly && lineHasPendingMandate(l) && !readOnly ? `<button class="qonto-action-btn qonto-action-btn--primary qonto-desktop-secondary" data-mandate="${id}" data-action-control><span aria-hidden="true">✉</span> Renvoyer le mandat de prélèvement</button>` : '';
      const schedule = !cpfTrackingOnly && l.paymentMode==='sepa_direct_debit' ? `<button class="qonto-action-btn qonto-action-btn--secondary qonto-desktop-secondary" data-schedule="${id}" data-action-control><span aria-hidden="true">📅</span> Échéancier</button>` : '';
      const mobileActions = (sync || reset || send || resendMandate || schedule) ? `<details class="qonto-mobile-actions"><summary class="qonto-action-btn qonto-action-btn--secondary" aria-label="Actions secondaires">•••</summary><div class="qonto-mobile-actions__menu">${sync.replace(' qonto-desktop-secondary','')}${send.replace(' qonto-desktop-secondary','')}${resendMandate.replace(' qonto-desktop-secondary','')}${schedule.replace(' qonto-desktop-secondary','')}${reset.replace(' qonto-desktop-secondary','')}</div></details>` : '';
      return `<div class="qonto-invoice-row ${rowTone}"><div class="qonto-invoice-row__type"><span class="qonto-invoice-row__icon" aria-hidden="true">💳</span><strong>${esc(l.financeurName||l.financingLabel||l.financingType)}</strong></div><div class="qonto-invoice-row__content"><div class="qonto-invoice-row__value"><span class="finance-mini-label">Facture</span>${esc(canonicalInvoiceEntry(l)?.invoice_number||l.qontoInvoiceNumber||(external?'Générée ailleurs':'—'))}${external?`<div style="margin-top:6px">${badge('Facture générée ailleurs','purple')}</div>`:''}</div><div class="qonto-invoice-row__value"><span class="finance-mini-label">${l.invoicePartIndex>1&&!has&&!external?'Solde à facturer':'Montant TTC'}</span>${fmtMoney(lineAmount(l))}</div><div class="qonto-invoice-row__value"><span class="finance-mini-label">Encaissé</span><span class="${linePaid(l)>0?'text-green':''}">${fmtMoney(linePaid(l))}</span></div><div class="qonto-invoice-row__value"><span class="finance-mini-label">Reste à payer</span><span class="${lineRemaining(l)>0?'text-orange':''}">${lineRemaining(l)>0?fmtMoney(lineRemaining(l)):(linePaymentStatus(l)==='paid'?'Soldé':fmtMoney(0))}</span></div><div class="qonto-invoice-row__value"><span class="finance-mini-label">Créée le</span>${has||external?formatIsoDateFr(String(l.invoiceGeneratedAt||l.createdAt||'').slice(0,10))||'—':'—'}</div><div class="qonto-invoice-row__value"><span class="finance-mini-label">Échéance</span>${formatIsoDateFr(String(l.dueDate||l.due_date||'').slice(0,10))||'—'}</div>${badge(paymentStatusLabel(linePaymentStatus(l)),linePaymentStatus(l)==='paid'?'green':(linePaymentStatus(l)==='partially_paid'?'orange':invoiceBadge(l)))}</div><div class="qonto-invoice-actions">${create}${view}${sync}${finalize}${send}${resendMandate}${schedule}${mobileActions}</div>${chorus}${external?'<div class="muted" style="grid-column:1/-1">Facture déjà générée ailleurs : aucune nouvelle facture à créer. Le téléchargement sera disponible après rattachement de la facture Qonto.</div>':''}${l.syncWarning?`<div class="qonto-error" style="grid-column:1/-1">${esc(l.syncWarning)}</div>`:''}</div>`;
    }).join('');
  }
  window.refreshFinanceDashboard=()=>render(currentLines);
  function showQontoFeedback(message,type='success'){
    const html = `<div class="qonto-feedback qonto-feedback--${type}" role="${type==='error'?'alert':'status'}">${esc(message)}</div>`;
    box.insertAdjacentHTML('afterbegin', html);
  }
  function showQontoSyncModal(title='Synchronisation Qonto en cours', description='Nous récupérons les factures, paiements et échéances à jour. Cela ne prendra que quelques instants.'){
    document.getElementById('qontoSyncProgressModal')?.remove();
    document.body.insertAdjacentHTML('beforeend', `<div class="qonto-sync-overlay no-print" id="qontoSyncProgressModal" role="dialog" aria-modal="true" aria-labelledby="qontoSyncProgressTitle" aria-describedby="qontoSyncProgressDescription"><div class="qonto-sync-dialog"><div class="qonto-sync-brand">Connexion sécurisée</div><div class="qonto-sync-visual" aria-hidden="true"><span class="qonto-sync-ring"></span><span class="qonto-sync-icon">↻</span></div><h2 id="qontoSyncProgressTitle">${esc(title)}</h2><p id="qontoSyncProgressDescription">${esc(description)}</p><div class="qonto-sync-progress" aria-hidden="true"><span></span></div><div class="qonto-sync-safe"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" aria-hidden="true"><path d="m5 12 4 4L19 6"/></svg>Vous pouvez laisser cette fenêtre ouverte</div></div></div>`);
  }
  function hideQontoSyncModal(){ document.getElementById('qontoSyncProgressModal')?.remove(); }
  function bankTransferLines(lines){
    return lines.filter(item=>['PERSONNEL','AUTRE'].includes(String(item.financingType||'').toUpperCase()) && !isCpfQontoLine(item) && !['cancelled','canceled','deleted'].includes(String(item.invoiceStatus||'').toLowerCase()));
  }
  function bankTransferLabel(line){
    return String(line.financingType||'').toUpperCase()==='PERSONNEL'?'Financement personnel':(line.financeurName||line.financingLabel||'Autre financement');
  }
  async function openBankTransferModal(event){
    const fromSchedule=Boolean(event?.currentTarget?.hasAttribute('data-schedule-transfer'));
    const focusTrigger=()=>document.querySelector(fromSchedule?'[data-schedule-transfer]':'#btnAssignBankTransfer')?.focus();
    if(readOnly || document.getElementById('bankTransferModal'))return;
    const overlay=document.createElement('div');
    overlay.id='bankTransferModal';overlay.className='billing-modal-overlay no-print';
    overlay.setAttribute('role','dialog');overlay.setAttribute('aria-modal','true');overlay.setAttribute('aria-labelledby','bankTransferTitle');
    overlay.innerHTML=`<div class="billing-modal"><div class="billing-modal-head"><div><h2 id="bankTransferTitle">Affecter un virement reçu</h2><p>Recherchez le payeur, même si son nom est différent de celui du stagiaire.</p></div><button type="button" class="billing-modal-close" data-bank-close aria-label="Fermer">✕</button></div><div data-bank-body role="status" aria-live="polite">Chargement des financements…</div><div class="billing-modal-actions"><button type="button" class="btn btn-outline" data-bank-close>Fermer</button></div></div>`;
    document.body.appendChild(overlay);
    let busy=false;
    function close(){if(!busy){overlay.remove();focusTrigger();}}
    overlay.querySelectorAll('[data-bank-close]').forEach(button=>button.onclick=close);
    overlay.addEventListener('keydown',event=>{if(event.key==='Escape')close();});
    overlay.querySelector('[data-bank-close]').focus();
    const content=overlay.querySelector('[data-bank-body]');
    try{await load();}catch(error){content.className='qonto-error';content.textContent=error.message||'Chargement des financements impossible. Fermez puis réessayez.';return;}
    if(!overlay.isConnected)return;
    const lines=bankTransferLines(currentLines);
    if(!lines.length){content.textContent='Aucun financement personnel ou autre financement hors CPF renseigné pour ce dossier. Renseignez le financement dans les paramètres avant d’affecter un virement.';return;}
    let line=lines.find(item=>lineRemaining(item)>0)||lines[0];
    const start=new Date((line.dateStart||new Date().toISOString().slice(0,10))+'T12:00:00');
    start.setDate(start.getDate()-180);
    const since=Number.isNaN(start.getTime())?'':start.toISOString().slice(0,10);
    const name=`${line.traineeFirstName||''} ${line.traineeLastName||''}`.trim();
    content.removeAttribute('role');content.removeAttribute('aria-live');
    content.innerHTML=`<div class="billing-modal-summary" data-bank-summary></div><form data-bank-search>${lines.length>1?`<label>Financement à créditer<select name="lineId">${lines.map(item=>`<option value="${esc(item.id)}" ${item.id===line.id?'selected':''}>${esc(bankTransferLabel(item))} · ${esc(item.qontoInvoiceNumber||'Sans numéro de facture')} · ${fmtMoney(lineRemaining(item))} restant</option>`).join('')}</select></label>`:''}<div class="billing-modal-grid"><label>Nom du payeur ou libellé<input name="query" type="search" placeholder="Ex. : nom du parent, du conjoint ou de l’entreprise" minlength="2" maxlength="100" required></label><label>Virements reçus depuis le<input name="dateFrom" type="date" value="${esc(since)}" max="${new Date().toISOString().slice(0,10)}"></label></div><div class="billing-modal-actions"><button class="btn btn-primary" type="submit">Rechercher les virements</button></div></form><div data-bank-feedback role="status" aria-live="polite"></div><div data-bank-results></div>`;
    const form=overlay.querySelector('form'),feedback=overlay.querySelector('[data-bank-feedback]'),results=overlay.querySelector('[data-bank-results]');
    function updateSummary(){overlay.querySelector('[data-bank-summary]').innerHTML=`<strong>Dossier : ${esc(name)}</strong><p>${esc(bankTransferLabel(line))} · ${esc(line.qontoInvoiceNumber||'Sans numéro de facture')} · Reste à payer : ${fmtMoney(lineRemaining(line))}</p>`;}
    updateSummary();
    if(form.elements.lineId)form.elements.lineId.onchange=()=>{
      if(busy){form.elements.lineId.value=line.id;return;}
      line=lines.find(item=>item.id===form.elements.lineId.value)||line;
      results.replaceChildren();feedback.textContent='';updateSummary();
    };
    form.elements.query.focus();
    form.onsubmit=async event=>{
      event.preventDefault();if(busy||!form.reportValidity())return;
      busy=true;form.querySelector('button').disabled=true;results.replaceChildren();
      feedback.className='muted';feedback.textContent='Recherche des virements reçus dans Qonto…';
      try{
        const response=await billingApi('/api/billing/bank-transfers/search',{lineId:line.id,query:form.elements.query.value,dateFrom:form.elements.dateFrom.value});
        const transfers=response.transactions||[];
        feedback.textContent=transfers.length?`${transfers.length} virement(s) trouvé(s). Vérifiez le payeur, la date et le montant avant de confirmer.${response.truncated?' Précisez la recherche pour voir les autres résultats.':''}`:'Aucun virement trouvé. Essayez un autre nom ou une date de début plus ancienne.';
        if(response.invoice_return_cents > 0){
          feedback.textContent += ' Prélèvements retournés inclus dans le montant payé de la facture Qonto : '+fmtMoney(response.invoice_return_cents/100)+'.';
        }
        if(response.reserved_cents > 0){
          feedback.textContent += ' Prélèvements prévus : '+fmtMoney(response.reserved_cents/100)+'. Disponible pour un virement : '+fmtMoney(response.available_cents/100)+'.';
        }
        results.innerHTML=transfers.map((transfer,index)=>`<div class="qonto-invoice-card" style="margin-top:12px"><strong>${esc(transfer.payer_name||transfer.label||'Payeur non renseigné')}</strong><p>${fmtMoney(transfer.amount_cents/100)} · Reçu le ${formatIsoDateFr(String(transfer.paid_at).slice(0,10))}</p><p class="muted">${esc(transfer.reference||transfer.label||'Sans libellé')}</p>${transfer.blocked_reason?`<p>${esc(transfer.blocked_reason)}</p>`:`<button type="button" class="btn btn-primary" data-bank-assign="${index}">Affecter à ce dossier</button>`}</div>`).join('');
        results.querySelectorAll('[data-bank-assign]').forEach(button=>button.onclick=async()=>{
          if(busy)return;
          const transfer=transfers[Number(button.dataset.bankAssign)];
          const alreadyPaid=response.invoice_debits_cents||0;
          const returned=response.invoice_return_cents||0;
          const returnedNotice=returned?'\n\nLa facture Qonto inclut '+fmtMoney(returned/100)+' de prélèvements retournés. Confirmez que ce montant correspond aux retours du dossier.':'';
          const separate=alreadyPaid?'\n\nPrélèvements encaissés vérifiés : '+fmtMoney(alreadyPaid/100)+'. Confirmez que le virement sélectionné est un règlement distinct.':'';
          if(!confirm(`Affecter le virement de ${fmtMoney(transfer.amount_cents/100)} reçu de ${transfer.payer_name||transfer.label} le ${formatIsoDateFr(String(transfer.paid_at).slice(0,10))} au dossier de ${name} (${bankTransferLabel(line)}) ?\n\nReste à payer après affectation : ${fmtMoney((response.remaining_cents-transfer.amount_cents)/100)}.${returnedNotice}${separate}`))return;
          busy=true;overlay.querySelectorAll('button').forEach(item=>item.disabled=true);
          feedback.className='muted';feedback.textContent='Vérification du virement et affectation au dossier…';
          try{
            const assigned=await billingApi('/api/billing/bank-transfers/assign',{selectionToken:transfer.selection_token,confirmSeparateTransfer:alreadyPaid>0,confirmedReturnCents:returned});
            await load();overlay.remove();
            if(fromSchedule) {
              focusTrigger();
              installmentEditFeedback(assigned.message);
            } else {
              const payments=document.getElementById('financePayments');if(payments?.closest('details'))payments.closest('details').open=true;
            }
            showQontoFeedback(`${assigned.message} ${assigned.remaining_cents===0?'Financement soldé.':`Reste à payer : ${fmtMoney(assigned.remaining_cents/100)}.`}`);
          }catch(error){feedback.className='qonto-error';feedback.textContent=error.message||'Affectation impossible.';results.replaceChildren();}
          finally{busy=false;overlay.querySelectorAll('button').forEach(item=>item.disabled=false);}
        });
      }catch(error){feedback.className='qonto-error';feedback.textContent=error.message||'Recherche impossible.';}
      finally{busy=false;form.querySelector('button').disabled=false;}
    };
  }
  document.getElementById('btnAssignBankTransfer')?.addEventListener('click',openBankTransferModal);
  async function openFirstQontoDebitModal(){
    if(readOnly||document.getElementById('qontoFirstDebitModal'))return;
    const overlay=document.createElement('div');
    overlay.id='qontoFirstDebitModal';
    overlay.className='billing-modal-overlay no-print';
    overlay.tabIndex=-1;
    overlay.setAttribute('role','dialog');
    overlay.setAttribute('aria-modal','true');
    overlay.setAttribute('aria-labelledby','qontoFirstDebitTitle');
    overlay.innerHTML='<div class="billing-modal"><div class="billing-modal-head"><div><h2 id="qontoFirstDebitTitle">Programmer un prélèvement</h2><p>Définissez les échéances à prélever sur le mandat déjà signé.</p><span class="billing-modal-step" data-debit-step>Étape 1 · Préparer les échéances</span></div><button class="billing-modal-close" type="button" data-debit-close aria-label="Fermer">✕</button></div><div data-debit-content role="status" aria-live="polite">Chargement du dossier…</div></div>';
    document.body.appendChild(overlay);
    const content=overlay.querySelector('[data-debit-content]');
    let busy=false;
    function close(){
      if(busy)return;
      overlay.remove();
      (scheduleQontoDebitBtn&&!scheduleQontoDebitBtn.hidden?scheduleQontoDebitBtn:syncBtn)?.focus();
    }
    function setBusy(value){
      busy=value;
      overlay.setAttribute('aria-busy',value?'true':'false');
      overlay.querySelectorAll('button,input,select').forEach(control=>control.disabled=value||control.hasAttribute('data-debit-locked'));
    }
    overlay.addEventListener('click',event=>{if(event.target.closest('[data-debit-close]'))close();});
    overlay.addEventListener('keydown',event=>{
      if(event.key==='Escape'){event.preventDefault();close();}
      if(event.key==='Tab'){
        const controls=Array.from(overlay.querySelectorAll('button:not(:disabled),input:not(:disabled):not([type="hidden"]),select:not(:disabled)'));
        const first=controls[0],last=controls[controls.length-1];
        if(!controls.length){event.preventDefault();overlay.focus();}
        else if(!controls.includes(document.activeElement)){event.preventDefault();(event.shiftKey?last:first).focus();}
        else if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus();}
        else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus();}
      }
    });
    overlay.querySelector('[data-debit-close]').focus();
    // Use UTC calendar arithmetic so a browser timezone cannot move a debit
    // to the previous date while constructing the proposed schedule.
    function dayOffset(value,days){const date=new Date(value+'T12:00:00Z');date.setUTCDate(date.getUTCDate()+days);return date.toISOString().slice(0,10);}
    function monthOffset(value,months){
      const [year,month,day]=value.split('-').map(Number),target=month-1+months;
      const lastDay=new Date(Date.UTC(year,target+1,0,12)).getUTCDate();
      return new Date(Date.UTC(year,target,Math.min(day,lastDay),12)).toISOString().slice(0,10);
    }
    try{
      await load();
      if(!overlay.isConnected)return;
      const lines=currentLines.filter(canScheduleFirstQontoDebit);
      if(!lines.length){content.textContent='Aucun financement à programmer : vérifiez la facture, le mandat actif et les échéances déjà présentes sur la fiche.';return;}
      let line=lines.find(pendingQontoDebitScheduling)||lines[0],draft=[];
      const minimumDate=dayOffset(isoToday(),1);
      function cutoffDate(){const limit=line.examDate||line.dateEnd;return limit?dayOffset(String(limit).slice(0,10),-3):'';}
      function resetDraft(){
        const operation=pendingQontoDebitScheduling(line);
        if(operation){draft=operation.schedule.map(row=>({date:String(row.date||row.due_date||'').slice(0,10),amount:Number(row.amount??Number(row.amount_cents)/100)}));return;}
        const cutoff=cutoffDate(),recommended=dayOffset(isoToday(),7);
        draft=[{date:cutoff&&cutoff>=minimumDate&&recommended>cutoff?cutoff:recommended,amount:Math.round(lineRemaining(line)*100)/100}];
      }
      function dossierSummary(){
        const name=`${line.traineeFirstName||''} ${line.traineeLastName||''}`.trim();
        return `<div class="billing-modal-summary"><p><strong>Stagiaire :</strong> ${esc(name)}</p><p><strong>Facture :</strong> ${esc(line.qontoInvoiceNumber||line.qontoInvoiceId)} · ${esc(bankTransferLabel(line))}</p><p><strong>Mandat signé :</strong> ${esc(line.qonto_mandate_rum||line.qonto_direct_debit_mandate_id)}</p><p><strong>Reste à payer :</strong> ${fmtMoney(lineRemaining(line))}</p></div>`;
      }
      function renderEditor(){
        const resuming=Boolean(pendingQontoDebitScheduling(line)),cutoff=cutoffDate(),locked=resuming?' disabled data-debit-locked':'';
        overlay.querySelector('[data-debit-step]').textContent=resuming?'Étape 1 · Vérifier la reprise':'Étape 1 · Préparer les échéances';
        overlay.querySelector('#qontoFirstDebitTitle').textContent=resuming?'Reprendre la programmation':'Programmer un prélèvement';
        content.removeAttribute('role');content.removeAttribute('aria-live');
        content.innerHTML=`${dossierSummary()}${resuming?'<div class="billing-modal-existing">Une programmation est déjà engagée. La reprise conserve ses dates et ses montants et vérifie les échéances déjà transmises à Qonto.</div>':''}<form data-debit-form>${lines.length>1?`<div class="billing-modal-grid"><label>Financement<select name="lineId">${lines.map(item=>`<option value="${esc(item.id)}"${item.id===line.id?' selected':''}>${esc(bankTransferLabel(item))} · ${esc(item.qontoInvoiceNumber||'Facture Qonto')}${pendingQontoDebitScheduling(item)?' · Reprise':''}</option>`).join('')}</select></label></div>`:''}<div class="billing-modal-grid"><label>Montant total à prélever (€)<input name="debitAmount" type="number" min="0.01" step="0.01" max="${lineRemaining(line).toFixed(2)}" value="${(draft.reduce((sum,row)=>sum+Math.round(row.amount*100),0)/100).toFixed(2)}" required${locked}></label><label>Nombre d’échéances<input name="count" type="number" min="1" max="60" step="1" value="${draft.length}" required${locked}></label><label>Date du premier prélèvement<input name="firstDate" type="date" min="${minimumDate}"${cutoff?` max="${esc(cutoff)}"`:''} value="${esc(draft[0].date)}" required${locked}></label></div><p class="hint">${resuming?'Les échéances de cette programmation sont conservées pour la reprise.':'Les dates proposées sont mensuelles. Vous pouvez adapter chaque date et chaque montant.'}${cutoff?` Date limite : ${esc(formatIsoDateFr(cutoff))}.`:''}</p><div class="billing-modal-grid" data-debit-rows></div><p data-debit-total role="status" aria-live="polite"></p><p data-debit-feedback role="status" aria-live="polite"></p><div class="billing-modal-actions"><button class="btn btn-outline" type="button" data-debit-close>Annuler</button><button class="btn btn-primary" type="submit">${resuming?'Vérifier la reprise':'Vérifier avant programmation'}</button></div></form>`;
        const form=content.querySelector('form'),rowsBox=form.querySelector('[data-debit-rows]'),feedback=form.querySelector('[data-debit-feedback]');
        function readRows(){return Array.from(rowsBox.querySelectorAll('[data-debit-row]')).map(row=>({date:row.querySelector('[data-debit-date]').value,amount:Number(row.querySelector('[data-debit-amount]').value)}));}
        function updateTotal(){
          const total=readRows().reduce((sum,row)=>sum+Math.round((Number.isFinite(row.amount)?row.amount:0)*100),0),remaining=Math.round(lineRemaining(line)*100),difference=remaining-total;
          const message=resuming?'Programmation à reprendre':difference===0?'Reste à payer entièrement réparti':difference>0?`Solde hors prélèvement : ${fmtMoney(difference/100)}`:`Dépassement : ${fmtMoney(-difference/100)}`;
          const totalElement=form.querySelector('[data-debit-total]');
          totalElement.className=!resuming&&difference<0?'qonto-error':'muted';
          totalElement.textContent=`Total des échéances : ${fmtMoney(total/100)} · ${message}`;
        }
        function renderRows(){
          rowsBox.innerHTML=draft.map((row,index)=>`<div class="kv" data-debit-row><strong>Échéance ${index+1}</strong><label><span class="label">Date</span><input data-debit-date type="date" min="${minimumDate}"${cutoff?` max="${esc(cutoff)}"`:''} value="${esc(row.date)}" aria-label="Date de l’échéance ${index+1}" required${locked}></label><label><span class="label">Montant (€)</span><input data-debit-amount type="number" min="0.01" step="0.01" value="${Number(row.amount).toFixed(2)}" inputmode="decimal" aria-label="Montant de l’échéance ${index+1}" required${locked}></label></div>`).join('');
          rowsBox.querySelectorAll('input').forEach(input=>input.addEventListener('input',()=>{draft=readRows();if(input.matches('[data-debit-amount]'))form.elements.debitAmount.value=(draft.reduce((sum,row)=>sum+Math.round(row.amount*100),0)/100).toFixed(2);if(input===rowsBox.querySelector('[data-debit-date]'))form.elements.firstDate.value=draft[0].date;feedback.textContent='';updateTotal();}));
          updateTotal();
        }
        function rebuildRows(){
          if(resuming||!form.elements.count.reportValidity()||!form.elements.firstDate.reportValidity())return;
          const count=Number(form.elements.count.value),first=form.elements.firstDate.value;
          draft=splitInstallments(form.elements.debitAmount.valueAsNumber,count).map((amount,index)=>({date:monthOffset(first,index),amount}));
          feedback.textContent='';renderRows();
        }
        form.elements.debitAmount.addEventListener('input',()=>{
          if(!resuming&&form.elements.debitAmount.checkValidity()){
            const amounts=splitInstallments(form.elements.debitAmount.valueAsNumber,draft.length);
            draft=readRows().map((row,index)=>({...row,amount:amounts[index]}));
            renderRows();
          }
        });
        form.elements.count.addEventListener('change',rebuildRows);
        form.elements.firstDate.addEventListener('change',rebuildRows);
        form.elements.lineId?.addEventListener('change',()=>{line=lines.find(item=>item.id===form.elements.lineId.value)||line;resetDraft();renderEditor();});
        form.onsubmit=async event=>{
          event.preventDefault();
          if(busy||!form.reportValidity())return;
          draft=readRows();
          const total=draft.reduce((sum,row)=>sum+Math.round(row.amount*100),0);
          if(total!==Math.round(form.elements.debitAmount.valueAsNumber*100)||total>Math.round(lineRemaining(line)*100)){feedback.className='qonto-error';feedback.textContent='Vérifiez le montant à prélever et sa répartition entre les échéances.';return;}
          if(!resuming&&draft.some((row,index)=>index>0&&row.date<=draft[index-1].date)){feedback.className='qonto-error';feedback.textContent='Chaque échéance doit avoir une date distincte, après la précédente.';return;}
          setBusy(true);feedback.className='muted';feedback.textContent='Vérification du mandat, de la facture et des échéances dans Qonto…';
          try{
            const preview=await billingApi('/api/billing/direct-debit/preview',{lineId:line.id,schedule:draft,debitAmount:total/100});
            if(!preview.selectionToken||!preview.summary||!Array.isArray(preview.schedule)||!preview.schedule.length||!Number.isSafeInteger(preview.summary.totalCents)||preview.summary.totalCents<=0)throw new Error('Le récapitulatif reçu ne permet pas de confirmer cette programmation. Relancez la vérification.');
            renderConfirmation(preview);
          }catch(error){feedback.className='qonto-error';feedback.textContent=error.message||'Vérification impossible.';}
          finally{setBusy(false);}
        };
        renderRows();
        (resuming?form.querySelector('button[type="submit"]'):form.elements.count).focus();
      }
      function renderConfirmation(preview){
        const summary=preview.summary,count=preview.schedule.length;
        overlay.querySelector('[data-debit-step]').textContent='Étape 2 · Confirmer dans Qonto';
        content.innerHTML=`<div class="billing-modal-summary"><p><strong>Stagiaire :</strong> ${esc(summary.traineeName)}</p><p><strong>Facture :</strong> ${esc(summary.invoiceNumber)}</p><p><strong>Mandat signé :</strong> ${esc(summary.mandateRum)}</p><p><strong>Reste à payer vérifié :</strong> ${fmtMoney(summary.remainingCents/100)}</p><p><strong>Total de la programmation :</strong> ${fmtMoney(summary.totalCents/100)} en ${count} prélèvement${count>1?'s':''}</p></div><div class="billing-modal-grid">${preview.schedule.map((row,index)=>`<div class="kv"><strong>Échéance ${index+1}</strong><p>${esc(formatIsoDateFr(row.date))} · ${fmtMoney(row.amount)}</p></div>`).join('')}</div><p class="hint">${preview.resuming?'La reprise vérifie les échéances déjà transmises avant de compléter la programmation. ':''}Ces prélèvements utilisent le mandat déjà signé. Qonto notifiera le client de leur programmation.</p><p data-debit-confirm-feedback role="status" aria-live="polite"></p><div class="billing-modal-actions"><button class="btn btn-outline" type="button" data-debit-back>${preview.resuming?'Retour':'Modifier les échéances'}</button><button class="btn btn-primary" type="button" data-debit-confirm>${preview.resuming?'Confirmer et reprendre':'Confirmer et programmer'} dans Qonto</button></div>`;
        content.querySelector('[data-debit-back]').onclick=()=>{if(!busy)renderEditor();};
        const confirmButton=content.querySelector('[data-debit-confirm]');
        confirmButton.onclick=async()=>{
          if(busy)return;
          setBusy(true);
          const feedback=content.querySelector('[data-debit-confirm-feedback]');
          feedback.textContent='Transmission de la programmation à Qonto. Attendez sa confirmation…';
          try{
            const result=await billingApi('/api/billing/direct-debit/schedule',{selectionToken:preview.selectionToken});
            bankChecked=0;
            let refreshFailed=false;
            try{await load();}catch(error){refreshFailed=true;}
            setBusy(false);close();
            showQontoFeedback(`${result.message||'La programmation a été confirmée par Qonto.'}${refreshFailed?' Rechargez la page pour afficher le suivi actualisé.':''}`);
          }catch(error){
            let refreshFailed=false;
            try{await load();}catch(refreshError){refreshFailed=true;}
            const confirmed=Number(error.details?.confirmedCount||0);
            const confirmedMessage=confirmed?`${confirmed} échéance${confirmed>1?'s':''} déjà confirmée${confirmed>1?'s':''} dans Qonto. `:'';
            const nextStep=refreshFailed?'Rechargez la page pour vérifier le suivi de la programmation.':currentLines.some(pendingQontoDebitScheduling)?'Utilisez « Reprendre la programmation » sur la fiche pour compléter les mêmes échéances.':'Vérifiez le suivi de la fiche avant toute nouvelle demande.';
            content.innerHTML=`<div class="billing-modal-error" role="alert">${esc(error.message||'La programmation n’a pas pu être confirmée.')}</div><p>${esc(confirmedMessage+nextStep)}</p><div class="billing-modal-actions"><button class="btn btn-outline" type="button" data-debit-close>Revenir à la fiche</button></div>`;
          }finally{setBusy(false);}
        };
        confirmButton.focus();
      }
      resetDraft();renderEditor();
    }catch(error){content.textContent=error.message||'Chargement impossible.';}
  }
  async function openAdditionalQontoDebitModal(){
    if(readOnly||document.getElementById('qontoAdditionalDebitModal'))return;
    const candidates=currentLines.filter(canScheduleAdditionalQontoDebit);
    if(!candidates.length){showQontoFeedback('Aucune échéance supplémentaire disponible sur cette fiche. Vérifiez le suivi Qonto.');return;}
    const overlay=document.createElement('div');
    overlay.id='qontoAdditionalDebitModal';
    overlay.className='billing-modal-overlay no-print';
    overlay.setAttribute('role','dialog');
    overlay.setAttribute('aria-modal','true');
    overlay.setAttribute('aria-labelledby','qontoAdditionalDebitTitle');
    overlay.tabIndex=-1;
    overlay.innerHTML='<div class="billing-modal"><div class="billing-modal-head"><div><h2 id="qontoAdditionalDebitTitle">Programmer une nouvelle échéance</h2><p>Ajoutez un prélèvement au mandat signé, sans modifier les précédents.</p><span class="billing-modal-step" data-add-step>Étape 1 · Préparer l’échéance</span></div><button class="billing-modal-close" type="button" data-add-close aria-label="Fermer">✕</button></div><div data-add-content role="status" aria-live="polite">Vérification du solde Qonto…</div></div>';
    document.body.appendChild(overlay);
    const content=overlay.querySelector('[data-add-content]');
    let busy=false,selected=candidates[0],availability=null;
    const opener=document.activeElement;
    function close(){
      if(busy)return;
      overlay.remove();
      (opener?.isConnected?opener:document.getElementById('btnAddQontoDebit'))?.focus({preventScroll:true});
    }
    function setBusy(value){
      busy=value;
      overlay.setAttribute('aria-busy',value?'true':'false');
      overlay.querySelectorAll('button,input,select').forEach(control=>control.disabled=value);
    }
    overlay.addEventListener('click',event=>{if(event.target.closest('[data-add-close]'))close();});
    overlay.addEventListener('keydown',event=>{
      if(event.key==='Escape'){event.preventDefault();close();}
      if(event.key==='Tab'){
        const controls=Array.from(overlay.querySelectorAll('button:not(:disabled),input:not(:disabled),select:not(:disabled)'));
        if(!controls.length){event.preventDefault();overlay.focus();return;}
        const first=controls[0],last=controls[controls.length-1];
        if(!controls.includes(document.activeElement)){event.preventDefault();(event.shiftKey?last:first).focus();}
        else if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus();}
        else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus();}
      }
    });
    overlay.querySelector('[data-add-close]').focus();
    const tomorrow=()=>{
      const date=new Date(isoToday()+'T12:00:00Z');
      date.setUTCDate(date.getUTCDate()+1);
      return date.toISOString().slice(0,10);
    };
    function returnNote(cents){
      return cents>0?`<p>Le calcul tient compte de ${fmtMoney(cents/100)} de prélèvements retournés par la banque.</p>`:'';
    }
    function renderForm(){
      overlay.querySelector('[data-add-step]').textContent='Étape 1 · Préparer l’échéance';
      const day=new Date(isoToday()+'T12:00:00Z');
      day.setUTCDate(day.getUTCDate()+7);
      const occupied=new Set(availability.occupiedDates||[]);
      for(let i=0;i<90&&occupied.has(day.toISOString().slice(0,10));i++)day.setUTCDate(day.getUTCDate()+1);
      const defaultDate=day.toISOString().slice(0,10);
      const choice=candidates.length>1?`<label>Financement<select name="lineId">${candidates.map(item=>`<option value="${esc(item.id)}"${item.id===selected.id?' selected':''}>${esc(bankTransferLabel(item))} · ${esc(item.qontoInvoiceNumber||'Facture Qonto')}</option>`).join('')}</select></label>`:'';
      content.removeAttribute('role');
      content.removeAttribute('aria-live');
      content.innerHTML=`<div class="billing-modal-summary"><p><strong>Stagiaire :</strong> ${esc(availability.traineeName||'—')}</p><p><strong>Facture Qonto :</strong> ${esc(availability.invoiceNumber||'—')}</p><p><strong>Mandat signé :</strong> ${esc(availability.mandateRum||'—')}</p><p><strong>Reste à payer :</strong> ${fmtMoney(availability.remainingCents/100)}</p><p><strong>Déjà programmé dans Qonto :</strong> ${fmtMoney(availability.scheduledCents/100)}</p><p><strong>Disponible pour une nouvelle échéance :</strong> ${fmtMoney(availability.availableCents/100)}</p>${returnNote(availability.returnAdjustmentCents)}</div><form data-add-form><div class="billing-modal-grid">${choice}<label>Montant de la nouvelle échéance (€)<input name="amount" type="number" inputmode="decimal" min="0.01" max="${(availability.availableCents/100).toFixed(2)}" step="0.01" value="${(availability.availableCents/100).toFixed(2)}" required></label><label>Date de prélèvement<input name="date" type="date" min="${tomorrow()}" value="${defaultDate}" required></label></div><p class="hint">Cette action crée un prélèvement supplémentaire dans Qonto, après confirmation. Les échéances existantes ne seront pas modifiées.</p><p data-add-feedback role="status" aria-live="polite"></p><div class="billing-modal-actions"><button class="btn btn-outline" type="button" data-add-close>Annuler</button><button class="btn btn-primary" type="submit">Vérifier avant programmation</button></div></form>`;
      const form=content.querySelector('[data-add-form]');
      form.elements.lineId?.addEventListener('change',()=>{
        selected=candidates.find(item=>item.id===form.elements.lineId.value)||selected;
        loadAvailability();
      });
      form.onsubmit=async event=>{
        event.preventDefault();
        if(busy||!form.reportValidity())return;
        const feedback=form.querySelector('[data-add-feedback]');
        feedback.textContent='Vérification de la facture, du mandat et des prélèvements existants dans Qonto…';
        setBusy(true);
        try{
          const response=await billingApi('/api/billing/direct-debit/additional/preview',{
            lineId:selected.id,amount:form.elements.amount.value,date:form.elements.date.value,
          });
          renderConfirmation(response);
        }catch(error){
          feedback.className='qonto-error';
          feedback.textContent=error.message||'Vérification impossible.';
        }finally{setBusy(false);}
      };
      form.elements.amount.focus({preventScroll:true});
    }
  function renderCovered(){
    overlay.querySelector('[data-add-step]').textContent='Étape 1 · Situation vérifiée dans Qonto';
    const records=Array.isArray(availability.commitments)?availability.commitments:[];
    const frequencyLabels={one_off:'Ponctuel',monthly:'Mensuel',weekly:'Hebdomadaire',quarterly:'Trimestriel',yearly:'Annuel',custom:'Personnalisé'};
    const operations=records.length?records.map(row=>{
      const count=Number.isSafeInteger(row.remainingCount)&&row.remainingCount>0
        ? row.remainingCount+' prélèvement'+(row.remainingCount>1?'s':'')+' restant'+(row.remainingCount>1?'s':'')
        : 'Nombre d’échéances à confirmer';
      const frequency=frequencyLabels[row.frequency]||'Fréquence à confirmer';
      const date=row.date?formatIsoDateFr(row.date):'Date à confirmer';
      const last=row.endDate?' · Jusqu’au '+formatIsoDateFr(row.endDate):'';
      return `<div class="kv" style="padding:12px 0;border-bottom:1px solid #e2e8f0"><strong>${esc(frequency)} · ${fmtMoney(row.amountCents/100)} par prélèvement</strong><p class="muted">${esc(count)} · Prochaine date : ${esc(date)}${esc(last)}</p><p>Montant restant programmé chez Qonto : <strong>${fmtMoney(row.remainingCents/100)}</strong></p></div>`;
    }).join(''):'<p class="muted">Aucun détail d’échéance communiqué par Qonto.</p>';
    content.removeAttribute('role');
    content.removeAttribute('aria-live');
    content.innerHTML=`<div class="billing-modal-summary">
        <p><strong>Facture :</strong> ${esc(availability.invoiceNumber||'—')}</p>
        <p><strong>Reste à payer :</strong> ${fmtMoney(availability.remainingCents/100)}</p>
        <p><strong>Prélèvements déjà programmés :</strong> ${fmtMoney(availability.scheduledCents/100)}</p>
        <p><strong>Solde disponible pour une nouvelle échéance :</strong> ${fmtMoney(availability.availableCents/100)}</p>
        ${returnNote(availability.returnAdjustmentCents)}
      </div>
      <div class="billing-modal-error" role="status"><strong>Aucun nouveau prélèvement à créer.</strong> Selon les échéances actuellement confirmées par Qonto, le solde de cette facture est déjà entièrement couvert.</div>
      <h3 style="font-size:1rem;margin-top:18px">Prélèvements existants dans Qonto</h3>
      <div>${operations}</div>
      <p class="hint">Un prélèvement mensuel peut comporter plusieurs échéances futures, même si le calendrier affiche une seule date. Aucune opération bancaire n’a été déclenchée.</p>
      <div class="billing-modal-actions"><button class="btn btn-outline" type="button" data-add-close>Fermer</button><button class="btn btn-primary" type="button" data-add-recheck>Actualiser et revérifier Qonto</button></div>`;
    content.querySelector('[data-add-recheck]').onclick=loadAvailability;
  }
    function renderConfirmation(preview){
      const summary=preview.summary,row=preview.schedule[0];
      const reviewCents=summary.reviewReturnCents||0;
      const review=reviewCents?`<p><strong>Retour SEPA à vérifier sur la facture</strong></p><p>En confirmant, vous indiquez que les ${fmtMoney(reviewCents/100)} inscrits comme payés correspondent aux prélèvements retournés et restent dus par le client.</p>`:'';
      const confirmLabel=reviewCents?'Confirmer le retour et programmer':'Confirmer et programmer dans Qonto';
      overlay.querySelector('[data-add-step]').textContent='Étape 2 · Confirmer dans Qonto';
      content.innerHTML=`<div class="billing-modal-summary"><p><strong>Stagiaire :</strong> ${esc(summary.traineeName)}</p><p><strong>Facture :</strong> ${esc(summary.invoiceNumber)}</p><p><strong>Mandat signé :</strong> ${esc(summary.mandateRum)}</p><p><strong>Déjà programmé :</strong> ${fmtMoney(summary.scheduledCents/100)}</p><p><strong>Nouvelle échéance :</strong> ${fmtMoney(summary.totalCents/100)} le ${esc(formatIsoDateFr(row.date))}</p><p><strong>Montant restant non programmé après l’ajout :</strong> ${fmtMoney((summary.availableCents-summary.totalCents)/100)}</p>${review}</div><p class="hint">La confirmation déclenche la création d’un nouveau prélèvement SEPA dans Qonto et la notification du client.</p><p data-add-confirm-feedback role="status" aria-live="polite"></p><div class="billing-modal-actions"><button class="btn btn-outline" type="button" data-add-back>Modifier</button><button class="btn btn-primary" type="button" data-add-confirm>${confirmLabel}</button></div>`;
      content.querySelector('[data-add-back]').onclick=()=>{if(!busy)renderForm();};
      content.querySelector('[data-add-confirm]').onclick=async()=>{
        if(busy)return;
        const feedback=content.querySelector('[data-add-confirm-feedback]');
        feedback.textContent='Transmission à Qonto en cours…';
        setBusy(true);
        try{
          const saved=await billingApi('/api/billing/direct-debit/additional/schedule',{selectionToken:preview.selectionToken,confirmedReturnCents:reviewCents});
          bankChecked=0;
          bankSnapshot=null;
          let refreshFailed=false;
          try{await load();if(scheduleSection?.open)await readBankSchedule(true);}catch(error){refreshFailed=true;}
          setBusy(false);
          close();
          showQontoFeedback(`${saved.message||'Nouvelle échéance programmée chez Qonto.'}${refreshFailed?' Actualisez le dossier pour voir le nouveau suivi.':''}`);
        }catch(error){
          feedback.className='qonto-error';
          feedback.textContent=`${error.message||'Programmation impossible.'}${error.details?.requiresVerification?' Vérifiez impérativement cette échéance dans Qonto avant toute autre tentative.':''}`;
        }finally{setBusy(false);}
      };
      content.querySelector('[data-add-confirm]').focus();
    }
    async function loadAvailability(){
      if(busy)return;
      setBusy(true);
      content.setAttribute('role','status');
      content.setAttribute('aria-live','polite');
      content.textContent='Vérification du solde Qonto et des échéances déjà programmées…';
      try{
        const response=await fetch(`/api/billing/direct-debit/additional/availability?lineId=${encodeURIComponent(selected.id)}`,{headers:{Accept:'application/json'},cache:'no-store'});
        const result=await parseJsonResponse(response,'Vérification Qonto indisponible.');
        if(!response.ok||!result.ok)throw new Error(result.error||'Vérification Qonto indisponible.');
        availability=result;
        // Bank-side coverage is authoritative. Do not offer a second debit.
        if(result.covered||result.canSchedule===false||result.availableCents<=0)renderCovered();
        else renderForm();
        bankChecked=0;
        if(scheduleSection?.open)await readBankSchedule(true);
      }catch(error){
        content.innerHTML=`<div class="billing-modal-error" role="alert">${esc(error.message||'Programmation indisponible.')}</div><p>Vérifiez les opérations Qonto existantes avant de créer une nouvelle échéance.</p><div class="billing-modal-actions"><button type="button" class="btn btn-outline" data-add-close>Fermer</button></div>`;
      }finally{setBusy(false);}
    }
    await loadAvailability();
  }
  scheduleQontoDebitBtn?.addEventListener('click',openFirstQontoDebitModal);
  addQontoDebitBtn?.addEventListener('click',openAdditionalQontoDebitModal);
  document.getElementById('btnAttachQontoInvoice')?.addEventListener('click',async()=>{
    if(readOnly || document.getElementById('qontoInvoiceAttachmentModal'))return;
    const trigger=document.getElementById('btnAttachQontoInvoice');
    const overlay=document.createElement('div');
    overlay.id='qontoInvoiceAttachmentModal';
    overlay.className='billing-modal-overlay no-print';
    overlay.setAttribute('role','dialog');
    overlay.setAttribute('aria-modal','true');
    overlay.setAttribute('aria-labelledby','qontoInvoiceAttachmentTitle');
    overlay.innerHTML='<div class="billing-modal"><div class="billing-modal-head"><div><h2 id="qontoInvoiceAttachmentTitle">Rattacher une facture Qonto</h2><p>Retrouvez une facture existante grâce à son numéro, puis vérifiez son rattachement au dossier.</p></div><button type="button" class="billing-modal-close" data-invoice-close aria-label="Fermer">✕</button></div><div data-invoice-content role="status" aria-live="polite">Chargement des financements…</div><div class="billing-modal-actions"><button type="button" class="btn btn-outline" data-invoice-close>Fermer</button></div></div>';
    document.body.appendChild(overlay);
    let busy=false;
    function close(){if(!busy){overlay.remove();trigger?.focus();}}
    function setBusy(value){
      busy=value;
      overlay.setAttribute('aria-busy',value?'true':'false');
      overlay.querySelectorAll('button,input,select').forEach(control=>control.disabled=value);
    }
    overlay.querySelectorAll('[data-invoice-close]').forEach(button=>button.onclick=close);
    overlay.addEventListener('keydown',event=>{
      if(event.key==='Escape'){event.preventDefault();close();}
      if(event.key==='Tab'){
        const controls=Array.from(overlay.querySelectorAll('button:not(:disabled),input:not(:disabled),select:not(:disabled)'));
        if(!controls.length)return;
        const first=controls[0],last=controls[controls.length-1];
        if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus();}
        else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus();}
      }
    });
    overlay.querySelector('[data-invoice-close]').focus();
    const content=overlay.querySelector('[data-invoice-content]');
    try{
      await load();
      if(!overlay.isConnected)return;
      const lines=currentLines.filter(line=>['PERSONNEL','AUTRE'].includes(String(line.financingType||'').toUpperCase())&&!isCpfQontoLine(line)&&!line.registrationCancelled&&!line.qontoInvoiceId&&!line.qontoDraftId);
      if(!lines.length){
        content.textContent='Aucun financement personnel ou autre financement à rattacher. Les financements de ce dossier ont déjà leur facture Qonto, ou ne sont pas éligibles.';
        return;
      }
      content.removeAttribute('role');
      content.removeAttribute('aria-live');
      content.innerHTML=`<div class="billing-modal-summary" data-invoice-dossier></div><form data-invoice-search><div class="billing-modal-grid"><label>Financement<select name="lineId">${lines.map(line=>`<option value="${esc(line.id)}">${esc(bankTransferLabel(line))} · ${fmtMoney(lineAmount(line))}</option>`).join('')}</select></label><label>Numéro exact de la facture<input name="invoiceNumber" type="text" maxlength="80" placeholder="Ex. : FL-2026-123" autocomplete="off" required></label></div><div class="billing-modal-actions"><button class="btn btn-primary" type="submit">Rechercher la facture</button></div></form><p data-invoice-feedback role="status" aria-live="polite"></p><div data-invoice-result></div>`;
      const form=content.querySelector('form');
      const feedback=content.querySelector('[data-invoice-feedback]');
      const result=content.querySelector('[data-invoice-result]');
      let line=lines[0];
      function updateDossier(){
        const name=`${line.traineeFirstName||''} ${line.traineeLastName||''}`.trim();
        const dates=[line.dateStart,line.dateEnd].filter(Boolean).map(formatIsoDateFr).join(' → ');
        content.querySelector('[data-invoice-dossier]').innerHTML=`<strong>Dossier : ${esc(name)}</strong><p>${esc(line.formationName||line.sessionName||'')} ${dates?`· ${esc(dates)}`:''}</p><p>${esc(bankTransferLabel(line))} · ${fmtMoney(lineAmount(line))}</p>`;
      }
      function clearResult(){result.replaceChildren();feedback.textContent='';}
      updateDossier();
      form.elements.lineId.onchange=()=>{
        line=lines.find(item=>item.id===form.elements.lineId.value)||line;
        clearResult();updateDossier();
      };
      form.elements.invoiceNumber.addEventListener('input',clearResult);
      form.elements.invoiceNumber.focus();
      form.onsubmit=async event=>{
        event.preventDefault();
        if(busy||!form.reportValidity())return;
        const invoiceNumber=form.elements.invoiceNumber.value.trim();
        if(!invoiceNumber){form.elements.invoiceNumber.focus();return;}
        setBusy(true);result.replaceChildren();
        feedback.className='muted';
        feedback.textContent='Recherche de la facture et vérification du client et du montant…';
        try{
          const response=await billingApi('/api/billing/invoices/search',{lineId:line.id,invoiceNumber});
          const invoice=response.invoice;
          if(!invoice?.id||!invoice.number||!Number.isFinite(Number(invoice.total_amount_cents))||!response.selectionToken)throw new Error('La réponse de Qonto ne permet pas de vérifier cette facture. Réessayez la recherche.');
          const status=({finalized:'Finalisée',sent:'Envoyée',paid:'Payée',unpaid:'Non payée',partially_paid:'Partiellement payée',overdue:'En retard'})[String(invoice.status||'').toLowerCase()]||invoice.status||'Statut non renseigné';
          const dateLabel=value=>value?formatIsoDateFr(String(value).slice(0,10)):'—';
          const performance=invoice.performance_start_date||invoice.performance_end_date?`${dateLabel(invoice.performance_start_date)} → ${dateLabel(invoice.performance_end_date)}`:'';
          feedback.textContent='Facture vérifiée. Confirmez le client, le montant et la période avant de la rattacher.';
          result.innerHTML=`<div class="qonto-invoice-card"><h3>${esc(invoice.number)}</h3><div class="billing-modal-summary"><p><strong>Client :</strong> ${esc(invoice.client_name||line.clientName||'Non renseigné')}</p><p><strong>Montant TTC :</strong> ${fmtMoney(Number(invoice.total_amount_cents)/100)} · ${esc(status)}</p><p><strong>Formation du dossier :</strong> ${esc(line.formationName||line.sessionName||'Non renseignée')}</p><p><strong>Période facturée :</strong> ${performance?esc(performance):'Période non renseignée dans Qonto'}</p><p><strong>Émise le :</strong> ${esc(dateLabel(invoice.issue_date))} · <strong>Échéance :</strong> ${esc(dateLabel(invoice.due_date))}</p></div><div class="billing-modal-actions"><button type="button" class="btn btn-primary" data-invoice-attach>Rattacher au dossier</button></div></div>`;
          const attachButton=result.querySelector('[data-invoice-attach]');
          attachButton.onclick=async()=>{
            if(busy)return;
            setBusy(true);
            feedback.className='muted';feedback.textContent='Rattachement de la facture au dossier…';
            try{
              const attached=await billingApi('/api/billing/invoices/attach',{selectionToken:response.selectionToken});
              let refreshFailed=false;
              try{await load();}catch(error){refreshFailed=true;}
              overlay.remove();trigger?.focus();
              showQontoFeedback(`${attached.message||'Facture Qonto rattachée au dossier.'}${refreshFailed?' Rechargez la page pour afficher le suivi actualisé.':''}`);
            }catch(error){
              feedback.className='qonto-error';feedback.textContent=error.message||'Rattachement impossible. Relancez la recherche.';
              result.replaceChildren();
            }finally{setBusy(false);}
          };
        }catch(error){
          feedback.className='qonto-error';feedback.textContent=error.message||'Recherche impossible.';
        }finally{setBusy(false);}
      };
    }catch(error){content.textContent=error.message||'Chargement impossible.';}
  });
  document.getElementById('btnAttachQontoDebit')?.addEventListener('click',async()=>{
    if(readOnly)return;
    const overlay=document.createElement('div');
    overlay.className='billing-modal-overlay no-print';
    overlay.setAttribute('role','dialog');overlay.setAttribute('aria-modal','true');
    overlay.setAttribute('aria-label','Rattacher un prélèvement Qonto');
    overlay.innerHTML='<div class="billing-modal"><div class="billing-modal-header"><div><h2>Rattacher un prélèvement Qonto</h2><p>Sélectionnez un prélèvement déjà encaissé sur le mandat de ce dossier.</p></div><button type="button" class="billing-modal-close" data-close aria-label="Fermer">✕</button></div><div data-content role="status" aria-live="polite">Chargement…</div><div class="billing-modal-actions"><button type="button" class="btn btn-outline" data-close>Fermer</button></div></div>';
    document.body.appendChild(overlay);
    let busy=false;
    function close(){if(!busy){overlay.remove();document.getElementById('btnAttachQontoDebit')?.focus();}}
    overlay.querySelectorAll('[data-close]').forEach(button=>button.onclick=close);
    overlay.addEventListener('keydown',event=>{if(event.key==='Escape')close();});
    overlay.querySelector('[data-close]').focus();
    const content=overlay.querySelector('[data-content]');
    try{
      await load();if(!overlay.isConnected)return;
      const lines=currentLines.filter(line=>!isCpfQontoLine(line)&&line.paymentMode==='sepa_direct_debit'&&!line.registrationCancelled);
      if(!lines.length){content.textContent='Aucun financement par prélèvement sur ce dossier. Renseignez d’abord son mandat Qonto.';return;}
      content.innerHTML=`<label>Financement<select data-line>${lines.map(line=>`<option value="${esc(line.id)}">${esc(line.financeurName||line.financingType)} · ${esc(line.qontoInvoiceNumber||'Sans facture')} · ${fmtMoney(lineAmount(line))}</option>`).join('')}</select></label><div class="billing-modal-actions"><button class="btn btn-primary" type="button" data-search>Rechercher dans Qonto</button></div><p data-feedback></p><div data-results></div>`;
      const selector=content.querySelector('[data-line]'),search=content.querySelector('[data-search]'),feedback=content.querySelector('[data-feedback]'),results=content.querySelector('[data-results]');
      selector.onchange=()=>{results.replaceChildren();feedback.textContent='';};
      search.onclick=async()=>{
        if(busy)return;busy=true;search.disabled=true;selector.disabled=true;results.replaceChildren();
        feedback.className='muted';feedback.textContent='Recherche des prélèvements encaissés dans Qonto…';
        try{
          const line=lines.find(item=>item.id===selector.value);
          const response=await billingApi('/api/billing/direct-debits/search',{lineId:line.id});
          const records=response.collections||[];
          feedback.textContent=records.length?'Vérifiez la date, le montant et le libellé avant le rattachement.':'Aucun prélèvement encaissé non rattaché trouvé sur ce mandat.';
          results.innerHTML=records.map((record,index)=>`<div class="qonto-invoice-card" style="margin-top:12px"><strong>${fmtMoney(record.amount)} · ${formatIsoDateFr(record.date)}</strong><p>${esc(record.reference||'Sans libellé')}</p>${record.already_entered?'<p>Ce paiement est déjà saisi : seul son lien Qonto sera ajouté.</p>':''}<small>Prélèvement ${esc(record.id)}</small><p>${record.blocked_reason?esc(record.blocked_reason):`<button type="button" class="btn btn-primary" data-attach="${index}">Rattacher à ce dossier</button>`}</p></div>`).join('');
          results.querySelectorAll('[data-attach]').forEach(button=>button.onclick=async()=>{
            if(busy)return;const record=records[Number(button.dataset.attach)];
            if(!confirm(`Rattacher le prélèvement de ${fmtMoney(record.amount)} du ${formatIsoDateFr(record.date)} à ce dossier ?\n\nCette action met à jour le suivi local. Les prélèvements programmés dans Qonto restent à vérifier séparément.`))return;
            busy=true;overlay.querySelectorAll('button,select').forEach(item=>item.disabled=true);
            feedback.className='muted';feedback.textContent='Vérification du paiement et rattachement…';
            try{
              const attached=await billingApi('/api/billing/direct-debits/attach',{selectionToken:record.selection_token});
              await load();overlay.remove();showQontoFeedback(`${attached.message} Reste à payer : ${fmtMoney(attached.remaining_cents/100)}.`);
            }catch(error){feedback.className='qonto-error';feedback.textContent=error.message||'Rattachement impossible.';results.replaceChildren();}
            finally{busy=false;overlay.querySelectorAll('button,select').forEach(item=>item.disabled=false);}
          });
        }catch(error){feedback.className='qonto-error';feedback.textContent=error.message||'Recherche impossible.';}
        finally{busy=false;search.disabled=false;selector.disabled=false;}
      };
      search.click();
    }catch(error){content.textContent=error.message||'Chargement impossible.';}
  });
  function setRowBusy(btn,busy){
    const row = btn.closest('.qonto-invoice-row');
    row?.querySelectorAll('[data-action-control]').forEach(control=>{ if('disabled' in control) control.disabled=busy; else control.setAttribute('aria-disabled', busy?'true':'false'); });
  }
  document.getElementById('conventionFinancementSection')?.addEventListener('change', async event => {
    const input = event.target.closest('[data-chorus-line]');
    if (!input || readOnly) return;
    const line = [...currentLines, currentCpfWedofInvoice?.chorusLine].find(item => item?.id === input.dataset.chorusLine);
    if (!line) return;
    const enabled = input.checked;
    input.disabled = true;
    try {
      const response = await fetch('/api/admin/chorus/link', {
        method: 'POST', headers: {'Content-Type':'application/json', 'X-Chorus':'1', Accept:'application/json'},
        body: JSON.stringify({lineId:line.id, qontoId:line.qontoInvoiceId || line.qontoDraftId || '', enabled})
      });
      const result = await parseJsonResponse(response, 'Modification du suivi CHORUS impossible.');
      if (!response.ok || !result.ok) throw new Error(result.error || 'Enregistrement impossible.');
      line.chorusId = result.id;
      render(currentLines);
      showQontoFeedback(enabled ? 'Ligne ajoutée à CHORUS.' : 'Ligne retirée de CHORUS. Le suivi est conservé.');
    } catch (error) {
      input.checked = !enabled;
      input.disabled = false;
      showQontoFeedback(error.message, 'error');
    }
  });
  box.addEventListener('click', async e=>{
    const action = e.target.closest('[data-create],[data-finalize],[data-send],[data-reset],[data-mandate],[data-schedule],[data-sync-line]');
    if(!action) return;
    const id = action.dataset.create || action.dataset.finalize || action.dataset.send || action.dataset.reset || action.dataset.mandate || action.dataset.schedule || action.dataset.syncLine;
    if(!id) return;
    try{
      if(action.dataset.create){ const line = currentLines.find(l=>l.id===id); if(line) openGenerateInvoiceModal(line); return; }
      if(action.dataset.schedule){ const line=currentLines.find(l=>l.id===id); if(line){document.body.insertAdjacentHTML('beforeend',`<div class="billing-modal-overlay no-print" role="dialog" aria-modal="true"><div class="billing-modal">${renderScheduleModal(line)}</div></div>`); document.querySelectorAll('[data-modal-close]').forEach(btn=>btn.onclick=closeBillingModal);} return; }
      if(action.dataset.reset && !confirm('Dissocier ce brouillon localement ? Aucune annulation dans Qonto. Vérifiez le brouillon dans Qonto avant toute nouvelle émission.')) return;
      const original = action.innerHTML;
      setRowBusy(action,true);
      action.innerHTML = '<span aria-hidden="true">⏳</span> Traitement…';
      let successMessage = 'Action Qonto terminée.';
      if(action.dataset.mandate){ await billingApi('/api/billing/resend-mandate',{lineId:id,source:'admin_trainee'}); successMessage = 'Lien de mandat renvoyé.'; }
      if(action.dataset.syncLine){ const syncData=await billingApi('/api/billing/sync-qonto',{lineId:id,source:'admin_trainee'}); const paid=syncData?.invoice?.paid_amount_cents ?? syncData?.invoice?.amount_paid_cents; successMessage = paid!=null ? `Facture Qonto synchronisée — ${fmtMoney(paid/100)} encaissés` : 'Facture Qonto synchronisée.'; }
      if(action.dataset.finalize){ await billingApi('/api/billing/finalize',{lineId:id,source:'admin_trainee'}); successMessage = 'Brouillon Qonto finalisé.'; }
      if(action.dataset.send){ await billingApi('/api/billing/send',{lineId:id,source:'admin_trainee'}); successMessage = 'Facture envoyée par Qonto.'; }
      if(action.dataset.reset){ await billingApi('/api/billing/cancel-or-reset',{lineId:id,source:'admin_trainee'}); successMessage = 'Brouillon dissocié localement. Aucune annulation dans Qonto.'; }
      action.innerHTML = original;
      await load();
      showQontoFeedback(successMessage);
    }catch(err){ showQontoFeedback(err.message||'Action impossible','error'); setRowBusy(action,false); }
  });
  financeNotificationsBtn?.addEventListener('click', ()=>{ financeNotificationsOpen = !financeNotificationsOpen; render(currentLines); });
  quickGenerateBtn?.addEventListener('click', ()=>{
    const line=firstInvoiceToGenerate();
    if(line) return openGenerateInvoiceModal(line);
    const section=box.closest('details');
    if(section){
      section.open=true;
      section.scrollIntoView({block:'center'});
    }
  });
  syncBtn?.addEventListener('click', async ()=>{ syncBtn.disabled=true; showQontoSyncModal(); try{ const j=await billingApi('/api/billing/sync-qonto',{traineeId,sessionId,source:'admin_trainee',refreshWedof:true}); bankChecked=0; bankSnapshot=null; await load(); if(j.failed_count){const detail=j.errors?.[0]?.message||'Qonto a refusé la programmation des échéances.';throw new Error(`Échéancier non programmé : ${detail}`);} hideQontoSyncModal(); alert(j.message||'Synchronisation terminée'); }catch(e){ hideQontoSyncModal(); alert(e.message||'Synchronisation Qonto impossible pour le moment'); } finally{ hideQontoSyncModal(); syncBtn.disabled=false; }});
  function financialResetStatusLabel(status){
    const value=String(status||'').toLowerCase();
    if(['completed','paid','succeeded','success'].includes(value))return 'Réglé';
    if(['scheduled','pending','active','in_progress','on_hold'].includes(value))return 'Programmé';
    if(['failed','rejected','declined'].includes(value))return 'Rejeté';
    return value||'Inconnu';
  }
  let financialResetDraftRows=[];
  function financialResetLineIsPersonal(line){
    return [line?.financingType,line?.typeFinanceur,line?.financingLabel,line?.financeurName]
      .some(value=>['PERSONNEL','PERSONAL'].includes(String(value||'').trim().toUpperCase()));
  }
  function financialResetRawRows(line){
    const direct=Array.isArray(line?.directDebitInstallments)?line.directDebitInstallments.filter(item=>item&&typeof item==='object'):[];
    if(direct.length)return direct;
    const sepa=Array.isArray(line?.sepa_payment_plan?.installments)?line.sepa_payment_plan.installments.filter(item=>item&&typeof item==='object'):[];
    if(sepa.length)return sepa;
    return Array.isArray(line?.paymentPlan?.schedule)?line.paymentPlan.schedule.filter(item=>item&&typeof item==='object'):[];
  }
  function financialResetLineHasTracking(line){
    const paymentMode=String(line?.paymentMode||'').trim().toLowerCase();
    const planMode=String(line?.paymentPlan?.mode||line?.paymentPlan?.paymentMode||'').trim().toLowerCase();
    return financialResetRawRows(line).length>0
      || ['sepa','direct_debit','sepa_direct_debit'].includes(paymentMode)
      || ['sepa','direct_debit','sepa_direct_debit'].includes(planMode)
      || Boolean(line?.qonto_direct_debit_mandate_id||line?.qonto_direct_debit_subscription_id||line?.qonto_mandate_rum);
  }
  function financialResetTargetLine(){
    const personal=currentLines.filter(financialResetLineIsPersonal);
    const pool=personal.length?personal:currentLines.filter(financialResetLineHasTracking);
    const withRows=pool.filter(line=>financialResetRawRows(line).length>0);
    const tracked=pool.filter(financialResetLineHasTracking);
    const matches=withRows.length?withRows:(tracked.length?tracked:personal);
    return matches.length===1?matches[0]:null;
  }
  function financialResetNormalizedStatus(status){
    const value=String(status||'scheduled').toLowerCase();
    if(['completed','paid','succeeded','success'].includes(value))return 'completed';
    if(['failed','returned','rejected','refunded','declined'].includes(value))return 'failed';
    return 'scheduled';
  }
  function financialResetRowsFromLine(line){
    const direct=Array.isArray(line?.directDebitInstallments)&&line.directDebitInstallments.length?logicalInstallmentsForLine(line):[];
    const source=direct.length?direct:financialResetRawRows(line);
    return [...source]
      .sort((a,b)=>installmentDate(a).localeCompare(installmentDate(b)))
      .map(item=>({
        date:installmentDate(item),
        amount_cents:Number.isInteger(item?.amount_cents)?Number(item.amount_cents):Math.round(Number(item?.amount||0)*100),
        status:financialResetNormalizedStatus(item?.status)
      }));
  }
  function financialResetRowHtml(row,index){
    const amount=(Number(row?.amount_cents||0)/100).toFixed(2);
    const status=financialResetNormalizedStatus(row?.status);
    return `<div class="kv" data-financial-reset-row style="display:grid;grid-template-columns:minmax(145px,1fr) minmax(125px,.8fr) minmax(150px,1fr) auto;gap:10px;align-items:end;">
      <label><span class="label">Date</span><input type="date" data-financial-reset-date value="${esc(row?.date||'')}"></label>
      <label><span class="label">Montant</span><input type="number" min="0.01" step="0.01" data-financial-reset-amount value="${esc(amount)}"></label>
      <label><span class="label">Statut</span><select data-financial-reset-status><option value="completed"${status==='completed'?' selected':''}>Réglé</option><option value="scheduled"${status==='scheduled'?' selected':''}>Programmé</option><option value="failed"${status==='failed'?' selected':''}>Rejeté</option></select></label>
      <button type="button" class="btn btn-outline" data-financial-reset-remove="${index}" aria-label="Supprimer cette échéance">Supprimer</button>
    </div>`;
  }
  function collectFinancialResetRows(){
    return [...document.querySelectorAll('[data-financial-reset-row]')].map(row=>({
      date:String(row.querySelector('[data-financial-reset-date]')?.value||'').trim(),
      amount_cents:Math.round(Number(String(row.querySelector('[data-financial-reset-amount]')?.value||0).replace(',','.'))*100),
      status:String(row.querySelector('[data-financial-reset-status]')?.value||'scheduled')
    }));
  }
  function updateFinancialResetTotals(line){
    const rows=collectFinancialResetRows();
    const total=rows.reduce((sum,row)=>sum+Number(row.amount_cents||0),0);
    const paid=rows.filter(row=>row.status==='completed').reduce((sum,row)=>sum+Number(row.amount_cents||0),0);
    const expected=Math.round(Number(lineAmount(line)||0)*100);
    const gap=expected-total;
    const totalNode=document.getElementById('financialResetDraftTotal');
    const paidNode=document.getElementById('financialResetDraftPaid');
    const gapNode=document.getElementById('financialResetDraftGap');
    if(totalNode)totalNode.textContent=fmtMoney(total/100);
    if(paidNode)paidNode.textContent=fmtMoney(paid/100);
    if(gapNode){
      gapNode.textContent=Math.abs(gap)<=1?(gap===0?'Total conforme':'Écart d’arrondi de 0,01 € accepté'):`Écart de ${fmtMoney(Math.abs(gap)/100)}`;
      gapNode.style.color=Math.abs(gap)<=1?'#15803d':'#b91c1c';
    }
  }
  function renderFinancialResetEditor(line){
    const expected=Math.round(Number(lineAmount(line)||0)*100);
    return `<div class="billing-modal-head"><div><h2>Corriger le suivi financier</h2><div class="muted">Renseignez ici l’échéancier réel de cette fiche.</div><span class="billing-modal-step">Étape 1 · Saisie</span></div><button class="billing-modal-close" type="button" data-modal-close aria-label="Fermer">✕</button></div>
      <div class="billing-modal-error" style="margin:14px 0;">L’ancien historique Qonto peut contenir plusieurs plans. Les lignes ci-dessous sont donc modifiables : vérifiez chaque date, montant et statut.</div>
      <div id="financialResetRows" style="display:grid;gap:10px;">${financialResetDraftRows.map(financialResetRowHtml).join('')}</div>
      <div class="billing-modal-actions" style="justify-content:flex-start;"><button type="button" class="btn btn-outline" id="addFinancialResetRow">+ Ajouter une échéance</button></div>
      <div class="billing-modal-grid" style="margin-top:14px;"><div class="kv"><b>Montant personnel attendu</b><br>${fmtMoney(expected/100)}</div><div class="kv"><b>Total saisi</b><br><span id="financialResetDraftTotal">—</span></div><div class="kv"><b>Déjà réglé</b><br><span id="financialResetDraftPaid">—</span></div><div class="kv"><b>Contrôle</b><br><span id="financialResetDraftGap">—</span></div></div>
      <div class="hint" style="margin-top:12px;">Cette action modifie uniquement le suivi de cette fiche : elle ne crée, ne modifie et n’annule aucun prélèvement dans Qonto. Une sauvegarde automatique sera conservée.</div>
      <div id="modalMsg"></div><div class="billing-modal-actions"><button type="button" class="btn btn-outline" data-modal-close>Annuler</button><button type="button" class="btn btn-primary" id="verifyFinancialReset">Vérifier l’échéancier</button></div>`;
  }
  function bindFinancialResetEditor(line){
    bindModalCloseButtons();
    document.querySelectorAll('[data-financial-reset-date],[data-financial-reset-amount],[data-financial-reset-status]').forEach(input=>input.addEventListener('input',()=>updateFinancialResetTotals(line)));
    document.querySelectorAll('[data-financial-reset-remove]').forEach(button=>button.onclick=()=>{
      financialResetDraftRows=collectFinancialResetRows().filter((row,index)=>index!==Number(button.dataset.financialResetRemove));
      const modal=document.querySelector('.billing-modal');
      if(modal)modal.innerHTML=renderFinancialResetEditor(line);
      bindFinancialResetEditor(line);
    });
    const add=document.getElementById('addFinancialResetRow');
    if(add)add.onclick=()=>{
      financialResetDraftRows=collectFinancialResetRows();
      financialResetDraftRows.push({date:'',amount_cents:0,status:'scheduled'});
      const modal=document.querySelector('.billing-modal');
      if(modal)modal.innerHTML=renderFinancialResetEditor(line);
      bindFinancialResetEditor(line);
    };
    const verify=document.getElementById('verifyFinancialReset');
    if(verify)verify.onclick=()=>verifyFinancialReset(line);
    updateFinancialResetTotals(line);
  }
  function renderFinancialResetReview(preview){
    const rows=(preview.installments||[]).map((item,index)=>`<div class="kv"><b>${index+1}/${preview.installments.length} · ${esc(formatIsoDateFr(item.date)||item.date)}</b><br>${fmtMoney(Number(item.amount_cents||0)/100)} · ${esc(financialResetStatusLabel(item.status))}</div>`).join('');
    const gap=Math.abs(Number(preview.expected_amount_cents||0)-Number(preview.detected_amount_cents||0));
    return `<div class="billing-modal-head"><div><h2>Vérifiez avant d’appliquer</h2><div class="muted">Voici exactement ce qui apparaîtra sur cette fiche.</div><span class="billing-modal-step">Étape 2 · Confirmation</span></div><button class="billing-modal-close" type="button" data-modal-close aria-label="Fermer">✕</button></div>
      <div class="billing-modal-grid" style="margin-top:14px;">${rows}</div>
      <div class="billing-modal-grid" style="margin-top:14px;"><div class="kv"><b>Total de l’échéancier</b><br>${fmtMoney(Number(preview.detected_amount_cents||0)/100)}</div><div class="kv"><b>Déjà réglé</b><br>${fmtMoney(Number(preview.paid_amount_cents||0)/100)}</div><div class="kv"><b>Reste contractuel</b><br>${fmtMoney(Number(preview.remaining_amount_cents||0)/100)}</div><div class="kv"><b>Contrôle</b><br>${gap===1?'Écart d’arrondi de 0,01 € accepté':'Total conforme'}</div></div>
      <div class="billing-modal-success" style="margin-top:14px;">Seule cette fiche sera mise à jour. Qonto et les autres stagiaires resteront inchangés.</div>
      <div id="modalMsg"></div><div class="billing-modal-actions"><button type="button" class="btn btn-outline" id="editFinancialReset">Retour à la modification</button><button type="button" class="btn btn-primary" id="applyFinancialReset">Confirmer et appliquer</button></div>`;
  }
  async function verifyFinancialReset(line){
    const rows=collectFinancialResetRows();
    financialResetDraftRows=rows;
    const verify=document.getElementById('verifyFinancialReset');
    if(verify){verify.disabled=true;verify.textContent='Vérification…';}
    try{
      const result=await billingApi('/api/billing/reset-financial-tracking',{traineeId,sessionId,preview:true,manualInstallments:rows,source:'admin_trainee'});
      const preview=result.preview||{};
      financialResetDraftRows=(preview.installments||[]).map(row=>({...row}));
      const modal=document.querySelector('.billing-modal');
      if(!modal)return;
      modal.innerHTML=renderFinancialResetReview(preview);
      bindModalCloseButtons();
      document.getElementById('editFinancialReset').onclick=()=>{modal.innerHTML=renderFinancialResetEditor(line);bindFinancialResetEditor(line);};
      document.getElementById('applyFinancialReset').onclick=()=>applyFinancialReset(line,preview);
    }catch(error){
      modalMessage(error.message||'L’échéancier n’est pas valide.','error');
      if(verify){verify.disabled=false;verify.textContent='Vérifier l’échéancier';}
    }
  }
  async function applyFinancialReset(line,preview){
    const apply=document.getElementById('applyFinancialReset');
    if(apply){apply.disabled=true;apply.textContent='Application…';}
    try{
      const result=await billingApi('/api/billing/reset-financial-tracking',{traineeId,sessionId,confirm:true,manualInstallments:financialResetDraftRows,previewFingerprint:preview.fingerprint,source:'admin_trainee'});
      await load();
      const updatedPreview=result.preview||preview;
      const modal=document.querySelector('.billing-modal');
      if(!modal)return;
      modal.innerHTML=`<div class="qonto-result qonto-result--success" role="status"><button class="billing-modal-close qonto-result__close" type="button" data-modal-close aria-label="Fermer">✕</button><div class="qonto-result__check" aria-hidden="true">✓</div><div class="qonto-result__eyebrow">Correction enregistrée</div><h2>Le suivi financier est maintenant à jour</h2><p>${esc(result.message||'La correction a été appliquée uniquement à cette fiche.')}</p><div class="qonto-result__reference"><span>Déjà réglé</span><strong>${fmtMoney(Number(updatedPreview.paid_amount_cents||0)/100)}</strong></div><div class="qonto-result__reference"><span>Reste contractuel</span><strong>${fmtMoney(Number(updatedPreview.remaining_amount_cents||0)/100)}</strong></div><div class="billing-modal-actions"><button type="button" class="btn btn-primary" data-modal-close>Terminer</button></div></div>`;
      bindModalCloseButtons();
    }catch(error){
      modalMessage(error.message||'La correction a été annulée sans modification.','error');
      if(apply){apply.disabled=false;apply.textContent='Confirmer et appliquer';}
    }
  }
  resetFinancialTrackingBtn?.addEventListener('click', ()=>{
    const line=financialResetTargetLine();
    if(!line){alert('Aucun échéancier personnel unique n’a été trouvé sur cette fiche.');return;}
    currentLine=line;
    financialResetDraftRows=financialResetRowsFromLine(line);
    if(!financialResetDraftRows.length)financialResetDraftRows=[{date:'',amount_cents:0,status:'scheduled'}];
    document.body.insertAdjacentHTML('beforeend',`<div class="billing-modal-overlay no-print" role="dialog" aria-modal="true"><div class="billing-modal">${renderFinancialResetEditor(line)}</div></div>`);
    bindFinancialResetEditor(line);
  });
  const mandateSearchBtn=document.getElementById('btnSearchQontoMandate');
  const mandateNumberInput=document.getElementById('qontoMandateNumber');
  const mandateSearchFeedback=document.getElementById('qontoMandateSearchFeedback');
  mandateSearchBtn?.addEventListener('click', async ()=>{
    const mandateRum=String(mandateNumberInput?.value||'').trim();
    mandateSearchFeedback.className='qonto-mandate-search__feedback';
    if(!mandateRum){ mandateSearchFeedback.textContent='Saisissez un numéro RUM de mandat.'; mandateSearchFeedback.classList.add('is-error'); mandateNumberInput?.focus(); return; }
    const original=mandateSearchBtn.innerHTML;
    mandateSearchBtn.disabled=true; mandateSearchBtn.textContent='Recherche…';
    try{
      const response=await fetch(`/api/admin/trainees/${encodeURIComponent(traineeId)}/qonto-mandate/search`,{method:'POST',headers:{'Content-Type':'application/json','Accept':'application/json'},body:JSON.stringify({rum:mandateRum})});
      const result=await parseJsonResponse(response,'Recherche du mandat impossible');
      if(!response.ok||!result.ok) throw new Error(result.error||'Aucun mandat Qonto trouvé avec ce RUM');
      const status=result.mandate?.status||'inconnu';
      mandateSearchFeedback.textContent=`Mandat RUM ${result.mandate?.rum||mandateRum} retrouvé — statut : ${status}.`;
      mandateSearchFeedback.classList.add('is-success');
      await load();
    }catch(error){ mandateSearchFeedback.textContent=error.message||'Recherche du mandat impossible.'; mandateSearchFeedback.classList.add('is-error'); }
    finally{ mandateSearchBtn.disabled=false; mandateSearchBtn.innerHTML=original; }
  });
  [cpfAmount, personalAmount, otherAmount, trainingPrice].forEach(input=>input?.addEventListener('input', ()=>{ const c=computeFinance(currentLines); renderFinancingValidation(c, currentLines); }));
  async function saveFinanceValidationOverride(payload){
    if(typeof updateTrainee === 'function') return updateTrainee(payload);
    const response = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/stagiaires/${encodeURIComponent(traineeId)}/update`,{
      method:'POST',
      headers:{'Content-Type':'application/json','Accept':'application/json'},
      body:JSON.stringify(payload)
    });
    const result = await parseJsonResponse(response,'Sauvegarde du statut financement impossible');
    if(!response.ok || !result.ok) throw new Error(result.error || result.message || 'Sauvegarde du statut financement impossible');
    return result;
  }
  function setFinanceSaveIndicator(message, tone='saved'){
    const indicator = document.getElementById('financeSaveIndicator');
    if(!indicator) return;
    indicator.textContent = message;
    indicator.className = `finance-save-indicator is-${tone}`;
  }
  financeValidationForceForm?.addEventListener('submit', async (event)=>{
    event.preventDefault();
    if(financeValidationForceBtn.disabled) return;
    financeValidationForceBtn.disabled = true;
    const originalLabel = financeValidationForceBtn.textContent;
    financeValidationForceBtn.textContent = 'Validation…';
    setFinanceSaveIndicator('Validation du financement…','saving');
    try{
      if(financeValidationForceForm?.action){
        const response = await fetch(financeValidationForceForm.action,{method:'POST',headers:{'Accept':'application/json'}});
        const result = await parseJsonResponse(response,'Forçage du statut impossible');
        if(!response.ok || !result.ok) throw new Error(result.error || result.message || 'Forçage du statut impossible');
      }else{
        await saveFinanceValidationOverride({financing_validation_manual_mode:'manual', financing_validation_manual_status:'validated', financement_status:'validated'});
      }
      financeValidationManualMode = true;
      financeValidationManualStatus = 'validated';
      if(financeValidationWrap){
        financeValidationWrap.dataset.manualMode = 'manual';
        financeValidationWrap.dataset.manualStatus = 'validated';
      }
      currentFinancementStatus = 'validated';
      applyFinancingValidationState({label:'Financement validé', tone:'green', icon:'✓', manual:true});
      setFinanceSaveIndicator('Financement validé','saved');
    }catch(e){
      alert(e.message || 'Forçage du statut impossible');
      setFinanceSaveIndicator('Erreur de validation','error');
      financeValidationForceBtn.disabled = false;
    }finally{
      financeValidationForceBtn.textContent = originalLabel;
    }
  });
  financeValidationAutoBtn?.addEventListener('click', async ()=>{
    financeValidationAutoBtn.disabled = true;
    try{
      await updateTrainee({financing_validation_manual_mode:'', financing_validation_manual_status:''});
      financeValidationManualMode = false;
      financeValidationManualStatus = '';
      if(financeValidationWrap){
        financeValidationWrap.dataset.manualMode = '';
        financeValidationWrap.dataset.manualStatus = '';
      }
      renderFinancingValidation(computeFinance(currentLines), currentLines);
    }catch(e){ alert(e.message || 'Retour au calcul automatique impossible'); }
    finally{ financeValidationAutoBtn.disabled = false; renderFinancingValidation(computeFinance(currentLines), currentLines); }
  });
  billingSection?.addEventListener('toggle', () => scheduleLocalTraineePoll(billingSection.open));
  scheduleLocalTraineePoll(billingSection?.open);
})();

// Financement status update
// =========================
const financementSelect = document.getElementById("financementSelect");

if(financementSelect){
  applyStatusPill(financementSelect); // ✅ couleur au chargement

  financementSelect.addEventListener("change", async ()=>{
    applyStatusPill(financementSelect); // ✅ couleur immédiate

    const value = financementSelect.value;

    try{
      await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/update`, {
        method:"POST",
        headers: {"Content-Type":"application/json"},
        body: JSON.stringify({ financement_status: value })
      });
      window.location.reload();
    }catch(e){
      alert("Erreur sauvegarde financement");
    }
  });
}

const financementNewDateIndicator = document.getElementById("financementNewDateIndicator");
if(financementNewDateIndicator){
  financementNewDateIndicator.addEventListener("click", async ()=>{
    if(financementNewDateIndicator.getAttribute("data-seen") === "1"){
      return;
    }
    try{
      await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/update`, {
        method:"POST",
        headers: {"Content-Type":"application/json"},
        body: JSON.stringify({ financement_new_date_seen: true })
      });
      financementNewDateIndicator.textContent = "🟢";
      financementNewDateIndicator.setAttribute("data-seen", "1");
    }catch(e){
      alert("Erreur sauvegarde prélèvement");
    }
  });
}
  
// ✅ Checkbox "Pas de permis" (A3P) -> no_permis = true/false
const chkNoPermis = document.getElementById("chkNoPermis");
if(chkNoPermis){
  chkNoPermis.addEventListener("change", async ()=>{
    try{
      await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/update`, {
        method:"POST",
        headers: {"Content-Type":"application/json"},
        body: JSON.stringify({ no_permis: chkNoPermis.checked })
      });
      window.location.reload();
    }catch(e){
      alert("Erreur sauvegarde permis");
    }
  });
}

const chkNoBacDiploma = document.getElementById("chkNoBacDiploma");
if(chkNoBacDiploma){
  chkNoBacDiploma.addEventListener("change", async ()=>{
    try{
      await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/update`, {
        method:"POST",
        headers: {"Content-Type":"application/json"},
        body: JSON.stringify({ no_bac_diploma: chkNoBacDiploma.checked })
      });
      window.location.reload();
    }catch(e){
      alert("Erreur sauvegarde diplôme");
    }
  });
}


  // =========================
// Commentaire stagiaire autosave
// =========================
const traineeComment = document.getElementById("traineeComment");
if(traineeComment){
  let t=null;
  traineeComment.addEventListener("input", ()=>{
    if(t) clearTimeout(t);
    t = setTimeout(async ()=>{
      try{
        await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/update`, {
          method:"POST",
          headers: {"Content-Type":"application/json"},
          body: JSON.stringify({ comment: traineeComment.value })
        });
      }catch(e){
        console.log("Erreur sauvegarde commentaire stagiaire");
      }
    }, 450);
  });
}


  // ===== RELANCE TELEPHONIQUE (UI only) =====
  const btnOpenPhoneRelance = document.getElementById("btnOpenPhoneRelance");
  const phoneRelanceForm = document.getElementById("phoneRelanceForm");
  const phoneRelanceMissingPreview = document.getElementById("phoneRelanceMissingPreview");
  const btnOpenVtcBookModal = document.getElementById("btnOpenVtcBookModal");
  const btnConfirmVtcBookSent = document.getElementById("btnConfirmVtcBookSent");
  const vtcBookSentLine = document.getElementById("vtcBookSentLine");
  const vtcBookSentDate = document.getElementById("vtcBookSentDate");

  // 1) Calcul des docs manquants / non conformes depuis le tableau docs
  function computeMissingDocsFromTable(){
    const out = [];
    const table = document.getElementById("docsTable");
    if(!table) return out;

    table.querySelectorAll("tr[data-doc-key]").forEach(tr=>{
      const docLabel = tr.querySelector("td")?.innerText?.trim() || "Document";
      const sel = tr.querySelector("select.sel-doc");
      // si pas de select => on saute
      if(!sel) return;

      const status = (sel.value || "").toUpperCase().trim();
      // non déposé / à contrôler / non conforme => incomplet
      if(status === "NON DÉPOSÉ" || status === "A CONTRÔLER" || status === "A CONTROLER" || status === "NON CONFORME"){
        out.push(`- ${docLabel} : ${status}`);
      }
    });

    return out;
  }

  // 2) Calcul des infos manquantes via les champs connus (fallback)
  // On ne peut pas lire directement les infos du public space ici, donc on utilise les valeurs du stagiaire injectées par Jinja.
  let traineePreNumber = sheetContext.preNumber;
  function computeMissingInfosFromTrainee(){
    const missing = [];

    const birth_date = (sheetContext.birthDate).trim();
    const birth_city = (sheetContext.birthCity).trim();
    const birth_country = (sheetContext.birthCountry).trim();
    const nationality = (sheetContext.nationality).trim();
    const address = (sheetContext.address).trim();
    const zip_code = (sheetContext.zipCode).trim();
    const city = (sheetContext.city).trim();

    const carte_vitale_raw = (sheetContext.carteVitale).trim();
    const pre_number_raw = (traineePreNumber || "").trim();

    if(!birth_date) missing.push("- Date de naissance");
    if(!birth_city) missing.push("- Ville de naissance");
    if(!birth_country) missing.push("- Pays de naissance");
    if(!nationality) missing.push("- Nationalité");
    if(!address) missing.push("- Adresse postale");
    if(!zip_code) missing.push("- Code postal");
    if(!city) missing.push("- Ville");

    // sécu : 15 chiffres
    if(!carte_vitale_raw){
      missing.push("- Numéro de sécurité sociale");
    } else {
      const digits = carte_vitale_raw.replace(/\D+/g,"");
      if(digits.length !== 15) missing.push("- Numéro de sécurité sociale (15 chiffres)");
    }

    // PRE/CAR format (on reste simple côté front)
    if(!pre_number_raw){
      missing.push("- Numéro PRE / CAR");
    } else {
      const pre = pre_number_raw.toUpperCase().replace(/\s+/g,"");
      const ok = /^(?:(PRE|CAR)-(?:\d{3}-)?\d{4}-\d{2}-\d{2}-\d{11,}|\d{4}-\d{7}-(PRE|CAR)-[A-Z0-9]{2}-\d{7})$/.test(pre);
      if(!ok) missing.push("- Numéro PRE / CAR (format invalide)");
    }

    return missing;
  }

  function buildMissingPreviewText(){
    const docs = computeMissingDocsFromTable();
    const infos = computeMissingInfosFromTrainee();

    let txt = "";
    txt += "📄 Documents incomplets :\n";
    txt += (docs.length ? docs.join("\n") : "- Aucun (selon les statuts actuels)") + "\n\n";
    txt += "🧾 Informations à compléter :\n";
    txt += (infos.length ? infos.join("\n") : "- Aucune") + "\n";
    return txt;
  }

  // OUVERTURE MODALE + remplissage preview
  btnOpenPhoneRelance?.addEventListener("click", ()=>{
    if(phoneRelanceMissingPreview){
      phoneRelanceMissingPreview.textContent = buildMissingPreviewText();
    }
    openModal("phoneRelanceModal");
  });

  // Pour l’instant : on empêche l’envoi (pas encore branché backend)
phoneRelanceForm?.addEventListener("submit", async (e)=>{
  e.preventDefault();
  if(!await window.confirmMailSmsSend?.()) return;

  const btn = document.getElementById("btnSendPhoneRelance");
  const commentEl = document.getElementById("phoneRelanceComment");
  const comment = (commentEl?.value || "").trim();

  if(btn){
    btn.disabled = true;
    btn.textContent = "Envoi...";
  }

  try{
    const r = await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/phone-relance/send`, {
      method:"POST",
      headers: {"Content-Type":"application/json"},
      body: JSON.stringify({ comment })
    });

    const res = await r.json();

    if(!res.ok){
      alert("Erreur envoi relance : " + (res.error || "unknown"));
      return;
    }

    // ✅ ferme la modale + refresh pour voir l’historique
    closeModal("phoneRelanceModal");
    window.location.reload();

  }catch(err){
    alert("Erreur réseau / serveur (relance téléphonique).");
  }finally{
    if(btn){
      btn.disabled = false;
      btn.textContent = "ENVOYER";
    }
  }
});

  btnOpenVtcBookModal?.addEventListener("click", ()=>{
    openModal("vtcBookModal");
  });

  btnConfirmVtcBookSent?.addEventListener("click", async ()=>{
    const now = new Date();
    const sentAt = `${String(now.getDate()).padStart(2, "0")}/${String(now.getMonth() + 1).padStart(2, "0")}/${now.getFullYear()}`;

    try{
      btnConfirmVtcBookSent.disabled = true;
      const res = await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/update`, {
        method:"POST",
        headers: {"Content-Type":"application/json"},
        body: JSON.stringify({ vtc_book_sent_at: sentAt })
      });
      const data = await res.json().catch(()=>({}));
      if(!res.ok || data.ok === false){
        throw new Error("save_failed");
      }

      if(vtcBookSentDate) vtcBookSentDate.textContent = sentAt;
      if(vtcBookSentLine) vtcBookSentLine.style.display = "block";
      btnConfirmVtcBookSent.classList.remove("btn-primary");
      btnConfirmVtcBookSent.classList.add("btn-disabled-muted");
      if(btnOpenVtcBookModal){
        btnOpenVtcBookModal.disabled = true;
        btnOpenVtcBookModal.classList.remove("btn-blue");
        btnOpenVtcBookModal.classList.add("btn-disabled-muted");
      }
      closeModal("vtcBookModal");
    }catch(e){
      alert("Erreur lors de la sauvegarde de l'envoi du livre.");
      btnConfirmVtcBookSent.disabled = false;
    }
  });

  const financeSection = document.getElementById("conventionFinancementSection");
  function resetFinanceSection(){
    if(!financeSection) return;
    financeSection.open = false;
    financeSection.classList.add("is-hidden");
  }
  if (location.hash === "#conventionFinancementSection") {
    openAdminDetailsSection("conventionFinancementSection", {behavior: "instant"});
  } else {
    resetFinanceSection();
  }
  window.addEventListener("pageshow", () => { if(location.hash !== "#conventionFinancementSection") resetFinanceSection(); });

  function openAdminDetailsSection(targetId, options = {}){
    if(!targetId) return false;
    const target = document.getElementById(targetId);
    if(!target) return false;
    target.classList.remove("is-hidden");
    target.open = true;
    target.scrollIntoView({ behavior: options.behavior || "smooth", block: "start" });
    return true;
  }

  document.querySelectorAll("[data-finance-close]").forEach((btn)=>{
    btn.addEventListener("click", ()=>{
      resetFinanceSection();
      financeSection?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  });
  document.querySelectorAll("[data-open-section]").forEach((btn)=>{
    btn.addEventListener("click", ()=>{
      openAdminDetailsSection(btn.getAttribute("data-open-section"));
    });
  });
  document.addEventListener("click", (event)=>{
    const link = event.target.closest("[data-qonto-info-completion]");
    if(!link) return;
    const href = link.getAttribute("href") || "";
    const hash = href.includes("#") ? href.slice(href.indexOf("#") + 1) : "conventionFinancementSection";
    const samePage = !href || href.startsWith("#") || href.split("#")[0] === window.location.pathname;
    if(!samePage) return;
    event.preventDefault();
    document.querySelectorAll(".billing-modal-overlay").forEach((modal)=>modal.remove());
    currentLine = null;
    modalLoading = false;
    openAdminDetailsSection(hash || "conventionFinancementSection");
    if(hash) history.replaceState(null, "", `#${hash}`);
  });

  // Serialize edits made in this tab, including rapid changes to related funding fields.
  let pendingSheetSave = Promise.resolve();
  const enrolmentDialog = document.getElementById("enrolmentDialog");
  if (enrolmentDialog) {
    const form = enrolmentDialog.querySelector("form");
    const mode = form.elements.enrolment_pathway;
    const save = form.querySelector('[type="submit"]');
    const cancel = form.querySelector('[data-dismiss]');
    const error = form.querySelector('[role="alert"]');
    const initial = mode.value;
    const refresh = () => {
      error.hidden = true;
      save.disabled = mode.value === initial;
      form.querySelectorAll('[data-mode]').forEach(p => { p.hidden = p.dataset.mode !== mode.value; });
    };
    document.getElementById("changeEnrolment").addEventListener("click", () => {
      mode.value = initial;
      refresh();
      enrolmentDialog.showModal();
    });
    mode.addEventListener("change", refresh);
    cancel.addEventListener("click", () => enrolmentDialog.close());
    enrolmentDialog.addEventListener("cancel", event => { if (mode.disabled) event.preventDefault(); });
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (save.disabled || mode.value === initial) return;
      save.disabled = mode.disabled = cancel.disabled = true;
      save.textContent = "Enregistrement…";
      error.hidden = true;
      try {
        await pendingSheetSave;
        const response = await fetch(form.dataset.url, {
          method: "POST",
          headers: {"Content-Type": "application/json", "X-Trainee-Revision": sheetContext.editRevisions.enrolment_pathway},
          body: JSON.stringify({enrolment_pathway: mode.value})
        });
        const result = await response.json();
        if (!response.ok || !result.ok) throw new Error(result.error || "Enregistrement impossible.");
        window.location.reload();
      } catch (reason) {
        save.disabled = mode.disabled = cancel.disabled = false;
        save.textContent = "Enregistrer le parcours";
        error.textContent = reason instanceof TypeError || reason instanceof SyntaxError
          ? "Enregistrement non confirmé. Recharge la fiche pour vérifier le parcours." : reason.message;
        error.hidden = false;
      }
    });
  }

  function updateTrainee(payload){
    const job = pendingSheetSave.then(()=>persistTraineeEdit(payload));
    pendingSheetSave = job.catch(()=>{});
    return job;
  }

  async function persistTraineeEdit(payload){
    const indicator = document.getElementById("financeSaveIndicator");
    if(indicator){ indicator.textContent="Sauvegarde en cours…"; indicator.className="finance-save-indicator is-saving"; }
    const fields = Object.keys(payload);
    const field = fields.length===1 ? fields[0] : null;
    const tokens = sheetContext.editRevisions || {};
    const previous = field ? tokens[field] : null;
    const headers = {"Content-Type":"application/json"};
    if(previous) headers["X-Trainee-Revision"]=previous;
    try{
      const res = await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/update`, {
        method:"POST", headers, body: JSON.stringify(payload)
      });
      const json = await res.json();
      if(!res.ok || json.ok===false) throw new Error(json.message || json.error || "Erreur de sauvegarde");
      if(previous && json.field_revisions){
        // Do not advance fields changed in a different tab.
        for(const [key, token] of Object.entries(tokens)){
          if(token===previous && json.field_revisions[key]) tokens[key] = json.field_revisions[key];
        }
      }
      if(indicator){ indicator.textContent="Sauvegardé"; indicator.className="finance-save-indicator is-saved"; }
      return json;
    }catch(error){
      if(indicator){ indicator.textContent="Erreur de sauvegarde"; indicator.className="finance-save-indicator is-error"; }
      let warning=document.getElementById("sheetSaveWarning");
      if(!warning){
        warning=document.createElement("div");
        warning.id="sheetSaveWarning";
        warning.setAttribute("role","alert");
        warning.style.cssText="position:fixed;bottom:1rem;left:1rem;max-width:min(32rem,calc(100vw - 2rem));box-sizing:border-box;z-index:11000;background:#7f1d1d;color:white;padding:1rem;border-radius:.75rem;line-height:1.45";
        document.body.appendChild(warning);
      }
      warning.textContent=error.message && /Rechargez/.test(error.message) ? error.message :
        "Une modification n’a pas pu être confirmée. Gardez une copie de votre saisie et vérifiez la fiche avant de recommencer.";
      throw error;
    }
  }

  const registrationCancelledCheckbox = document.getElementById("registrationCancelledCheckbox");
  const registrationCancelledControl = document.getElementById("registrationCancelledControl");
  const registrationCancelledBanner = document.getElementById("registrationCancelledBanner");
  const cancellationCalculatorButton = document.getElementById("btnCancellationCalculator");
  const cancellationCalculatorModal = document.getElementById("cancellationIndemnityModal");
  const cancellationCalculatorDate = document.getElementById("cancellationCalculatorDate");
  const cancellationCalculatorPrice = document.getElementById("cancellationCalculatorPrice");
  const cancellationCalculatorPaid = document.getElementById("cancellationCalculatorPaid");
  const cancellationCalculatorHours = document.getElementById("cancellationCalculatorHours");
  const cancellationCalculatorTotalHours = document.getElementById("cancellationCalculatorTotalHours");
  const cancellationCalculatorDeliveredHours = document.getElementById("cancellationCalculatorDeliveredHours");
  const cancellationCalculatorLoading = document.getElementById("cancellationCalculatorLoading");
  const cancellationCalculatorError = document.getElementById("cancellationCalculatorError");
  const cancellationCalculatorResult = document.getElementById("cancellationCalculatorResult");
  const copyCancellationCalculationButton = document.getElementById("btnCopyCancellationCalculation");
  const prepareCancellationEmailButton = document.getElementById("btnPrepareCancellationEmail");
  const cancellationEmailModal = document.getElementById("cancellationEmailModal");
  const cancellationEmailRecipient = document.getElementById("cancellationEmailRecipient");
  const cancellationEmailSubject = document.getElementById("cancellationEmailSubject");
  const cancellationEmailLoading = document.getElementById("cancellationEmailLoading");
  const cancellationEmailError = document.getElementById("cancellationEmailError");
  const cancellationEmailWarning = document.getElementById("cancellationEmailWarning");
  const cancellationEmailPreview = document.getElementById("cancellationEmailPreview");
  const cancellationEmailLayout = document.getElementById("cancellationEmailLayout");
  const cancellationEmailText = document.getElementById("cancellationEmailText");
  const backToCancellationCalculationButton = document.getElementById("btnBackToCancellationCalculation");
  const sendCancellationEmailButton = document.getElementById("btnSendCancellationEmail");
  const cancellationCalculatorEndpoint = sheetContext.cancellationUrl;
  const cancellationEmailPreviewEndpoint = sheetContext.cancellationPreviewUrl;
  const cancellationEmailSendEndpoint = sheetContext.cancellationSendUrl;
  const adminTraineeHero = document.getElementById("adminTraineeHero");
  const registrationCancellationReadOnly = sheetContext.readOnly;
  const cancellationMoneyFormatter = new Intl.NumberFormat("fr-FR", {style:"currency", currency:"EUR"});
  const receiptButton = document.getElementById("btnCancellationReceipt");
  const previewIntro = document.getElementById("cancellationEmailIntro");
  const financialIntro = previewIntro?.textContent;
  let receiptMode = false;
  let previewSequence = 0;
  let currentCancellationCalculation = null;
  let currentCancellationEmailPreview = null;
  let cancellationCalculationTimer = null;
  let cancellationCalculationRequest = 0;

  function cancellationLocalIsoDate(){
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth()+1).padStart(2,"0")}-${String(now.getDate()).padStart(2,"0")}`;
  }

  function cancellationFormatMoney(cents){
    return cancellationMoneyFormatter.format(Number(cents || 0) / 100);
  }

  function cancellationFormatDate(isoDate){
    if(!isoDate) return "—";
    const parsed = new Date(`${isoDate}T12:00:00`);
    return Number.isNaN(parsed.getTime()) ? isoDate : parsed.toLocaleDateString("fr-FR");
  }

  function cancellationSetText(id, value){
    const node = document.getElementById(id);
    if(node) node.textContent = value;
  }

  function cancellationSetError(message){
    if(!cancellationCalculatorError) return;
    cancellationCalculatorError.textContent = message || "Le calcul est momentanément indisponible.";
    cancellationCalculatorError.hidden = false;
    if(cancellationCalculatorResult) cancellationCalculatorResult.hidden = true;
    if(copyCancellationCalculationButton) copyCancellationCalculationButton.disabled = true;
    if(prepareCancellationEmailButton) prepareCancellationEmailButton.disabled = true;
  }

  function renderCancellationCalculation(calculation){
    currentCancellationCalculation = calculation;
    if(cancellationCalculatorError) cancellationCalculatorError.hidden = true;
    if(cancellationCalculatorResult) cancellationCalculatorResult.hidden = false;
    if(cancellationCalculatorHours) cancellationCalculatorHours.hidden = !calculation.during_training;

    if(cancellationCalculatorPaid && cancellationCalculatorPaid.value === ""){
      cancellationCalculatorPaid.value = (Number(calculation.deductible_paid_cents || 0) / 100).toFixed(2);
    }
    if(cancellationCalculatorPrice && cancellationCalculatorPrice.value === ""){
      cancellationCalculatorPrice.value = (Number(calculation.training_price_cents || 0) / 100).toFixed(2);
    }
    if(cancellationCalculatorTotalHours && cancellationCalculatorTotalHours.value === "" && calculation.total_training_hours != null){
      cancellationCalculatorTotalHours.value = String(calculation.total_training_hours);
    }

    cancellationSetText("cancellationCalculatorRule", calculation.rule_label || "Règle contractuelle");
    const daysBefore = Number(calculation.days_before_start || 0);
    const timing = calculation.during_training
      ? (daysBefore === 0 ? "Le jour du démarrage" : `${Math.abs(daysBefore)} jour${Math.abs(daysBefore) > 1 ? "s" : ""} après le début`)
      : `${daysBefore} jour${daysBefore > 1 ? "s" : ""} avant le début`;
    cancellationSetText("cancellationCalculatorTiming", timing);
    cancellationSetText("cancellationCalculatorTrainingPrice", cancellationFormatMoney(calculation.training_price_cents));
    cancellationSetText("cancellationCalculatorCpf", cancellationFormatMoney(calculation.cpf_amount_cents));
    cancellationSetText("cancellationCalculatorPersonal", cancellationFormatMoney(calculation.personal_amount_cents));
    cancellationSetText("cancellationCalculatorOther", cancellationFormatMoney(calculation.other_amount_cents));
    cancellationSetText(
      "cancellationCalculatorCpfMeta",
      calculation.cpf_paid_cents > 0
        ? `${cancellationFormatMoney(calculation.cpf_paid_cents)} encaissé côté CPF · non déduit`
        : "Non déduit automatiquement"
    );
    cancellationSetText("cancellationCalculatorPersonalMeta", `${cancellationFormatMoney(calculation.personal_paid_cents)} déjà encaissé`);
    cancellationSetText(
      "cancellationCalculatorOtherMeta",
      calculation.other_paid_cents > 0
        ? `${cancellationFormatMoney(calculation.other_paid_cents)} encaissé · non déduit`
        : "Aucun encaissement détecté"
    );
    cancellationSetText("cancellationCalculatorPenaltyLabel", `Pénalité contractuelle (${Number(calculation.penalty_rate || 0)} %)`);
    cancellationSetText("cancellationCalculatorPenalty", cancellationFormatMoney(calculation.penalty_cents));
    const prorataRow = document.getElementById("cancellationCalculatorProrataRow");
    if(prorataRow) prorataRow.hidden = !calculation.during_training;
    cancellationSetText("cancellationCalculatorProrata", cancellationFormatMoney(calculation.prorata_cents));
    cancellationSetText("cancellationCalculatorTotalDue", cancellationFormatMoney(calculation.total_due_cents));
    cancellationSetText("cancellationCalculatorDeducted", `− ${cancellationFormatMoney(calculation.deductible_paid_cents)}`);

    const balance = document.getElementById("cancellationCalculatorBalance");
    balance?.classList.remove("is-settled", "is-refund");
    if(!calculation.calculation_complete){
      cancellationSetText("cancellationCalculatorBalanceLabel", "Minimum provisoire à réclamer");
      cancellationSetText("cancellationCalculatorBalanceAmount", cancellationFormatMoney(calculation.balance_due_cents));
    }else if(calculation.balance_status === "refund_due"){
      balance?.classList.add("is-refund");
      cancellationSetText("cancellationCalculatorBalanceLabel", "Somme à rembourser au stagiaire");
      cancellationSetText("cancellationCalculatorBalanceAmount", cancellationFormatMoney(calculation.refund_due_cents));
    }else if(calculation.balance_status === "settled"){
      balance?.classList.add("is-settled");
      cancellationSetText("cancellationCalculatorBalanceLabel", "Dossier soldé");
      cancellationSetText("cancellationCalculatorBalanceAmount", cancellationFormatMoney(0));
    }else{
      cancellationSetText("cancellationCalculatorBalanceLabel", "Solde à réclamer au stagiaire");
      cancellationSetText("cancellationCalculatorBalanceAmount", cancellationFormatMoney(calculation.balance_due_cents));
    }

    const warnings = [];
    if(!calculation.calculation_complete){
      warnings.push("Renseignez la durée totale et les heures effectivement dispensées pour intégrer le prorata de formation. Le montant affiché est seulement un minimum provisoire.");
    }
    if(Math.abs(Number(calculation.financing_gap_cents || 0)) > 1){
      warnings.push(`Les financements renseignés diffèrent du coût initial de ${cancellationFormatMoney(Math.abs(calculation.financing_gap_cents))}. Vérifiez les montants avant d’utiliser le résultat.`);
    }
    if(["financing", "default"].includes(calculation.training_price_source)){
      warnings.push("Le coût initial n’était pas enregistré sur le dossier : il a été prérempli automatiquement. Vérifiez-le dans le champ prévu avant d’utiliser le résultat.");
    }
    if(Number(calculation.cpf_paid_cents || 0) > 0 || Number(calculation.other_paid_cents || 0) > 0){
      warnings.push("Un encaissement CPF ou autre financeur a été détecté. Il est affiché mais n’est pas déduit automatiquement du solde dû par le stagiaire.");
    }
    if(calculation.cancellation_after_training){
      warnings.push("La date choisie est postérieure à la fin de formation : vérifiez manuellement la situation avant toute demande de paiement.");
    }
    const warningNode = document.getElementById("cancellationCalculatorWarning");
    if(warningNode){
      warningNode.textContent = warnings.join(" ");
      warningNode.hidden = warnings.length === 0;
    }
    if(copyCancellationCalculationButton) copyCancellationCalculationButton.disabled = !calculation.calculation_complete;
    if(prepareCancellationEmailButton){
      const recipient = String(document.getElementById("editEmail")?.value || cancellationEmailRecipient?.value || "").trim();
      prepareCancellationEmailButton.disabled = !calculation.calculation_complete || !recipient || registrationCancellationReadOnly;
      prepareCancellationEmailButton.title = recipient ? "Prévisualiser le mail avant envoi" : "Ajoutez d’abord l’adresse e-mail du stagiaire";
    }
  }

  async function refreshCancellationCalculation(){
    if(!cancellationCalculatorDate?.value) return;
    const requestNumber = ++cancellationCalculationRequest;
    if(cancellationCalculatorLoading) cancellationCalculatorLoading.hidden = !!currentCancellationCalculation;
    const params = new URLSearchParams({cancellation_date:cancellationCalculatorDate.value});
    if(cancellationCalculatorPrice?.value !== "") params.set("training_price_amount", cancellationCalculatorPrice.value);
    if(cancellationCalculatorPaid?.value !== "") params.set("deductible_paid_amount", cancellationCalculatorPaid.value);
    if(cancellationCalculatorTotalHours?.value !== "") params.set("total_training_hours", cancellationCalculatorTotalHours.value);
    if(cancellationCalculatorDeliveredHours?.value !== "") params.set("delivered_hours", cancellationCalculatorDeliveredHours.value);
    try{
      const response = await fetch(`${cancellationCalculatorEndpoint}?${params.toString()}`, {headers:{"Accept":"application/json"}});
      const payload = await response.json().catch(()=>({}));
      if(requestNumber !== cancellationCalculationRequest) return;
      if(!response.ok || payload.ok === false) throw new Error(payload.error || "Calcul impossible.");
      renderCancellationCalculation(payload.calculation || {});
    }catch(error){
      if(requestNumber !== cancellationCalculationRequest) return;
      cancellationSetError(error.message || "Calcul impossible.");
    }finally{
      if(requestNumber === cancellationCalculationRequest && cancellationCalculatorLoading) cancellationCalculatorLoading.hidden = true;
    }
  }

  function scheduleCancellationCalculation(){
    clearTimeout(cancellationCalculationTimer);
    cancellationCalculationTimer = setTimeout(refreshCancellationCalculation, 220);
  }

  function cancellationCalculationPayload(){
    const payload = {cancellation_date:cancellationCalculatorDate?.value || ""};
    if(cancellationCalculatorPrice?.value !== "") payload.training_price_amount = cancellationCalculatorPrice.value;
    if(cancellationCalculatorPaid?.value !== "") payload.deductible_paid_amount = cancellationCalculatorPaid.value;
    if(cancellationCalculatorTotalHours?.value !== "") payload.total_training_hours = cancellationCalculatorTotalHours.value;
    if(cancellationCalculatorDeliveredHours?.value !== "") payload.delivered_hours = cancellationCalculatorDeliveredHours.value;
    return payload;
  }

  cancellationCalculatorButton?.addEventListener("click", ()=>{
    if(cancellationCalculatorDate && !cancellationCalculatorDate.value){
      cancellationCalculatorDate.value = cancellationLocalIsoDate();
    }
    openModal("cancellationIndemnityModal");
    refreshCancellationCalculation();
  });
  if(window.location.hash === "#cancellationIndemnityModal" && cancellationCalculatorButton && !cancellationCalculatorButton.hidden){
    window.setTimeout(() => cancellationCalculatorButton.click(), 0);
  }
  [cancellationCalculatorDate, cancellationCalculatorPrice, cancellationCalculatorPaid, cancellationCalculatorTotalHours, cancellationCalculatorDeliveredHours].forEach((input)=>{
    input?.addEventListener("input", scheduleCancellationCalculation);
    input?.addEventListener("change", scheduleCancellationCalculation);
  });

  copyCancellationCalculationButton?.addEventListener("click", async ()=>{
    const calculation = currentCancellationCalculation;
    if(!calculation || !calculation.calculation_complete) return;
    const summary = [
      `Date d’annulation : ${cancellationFormatDate(calculation.cancellation_date)}`,
      `Coût total initial de la formation : ${cancellationFormatMoney(calculation.training_price_cents)}`,
      `Financement Compte Personnel de Formation (CPF) : ${cancellationFormatMoney(calculation.cpf_amount_cents)}`,
      `Financement personnel prévu : ${cancellationFormatMoney(calculation.personal_amount_cents)}`,
      `Somme déjà versée retenue : ${cancellationFormatMoney(calculation.deductible_paid_cents)}`,
      `Pénalité financière appliquée : ${cancellationFormatMoney(calculation.penalty_cents)} (${Number(calculation.penalty_rate || 0)} % du coût initial)`,
      ...(calculation.during_training ? [`Prestations effectivement dispensées : ${cancellationFormatMoney(calculation.prorata_cents)} (${calculation.delivered_hours || 0} h sur ${calculation.total_training_hours || 0} h)`] : []),
      calculation.balance_status === "refund_due"
        ? `Somme à rembourser : ${cancellationFormatMoney(calculation.refund_due_cents)}`
        : `Solde à régler : ${cancellationFormatMoney(calculation.balance_due_cents)}`,
    ].join("\n");
    try{
      await navigator.clipboard.writeText(summary);
    }catch(error){
      const textarea = document.createElement("textarea");
      textarea.value = summary;
      textarea.style.position = "fixed";
      textarea.style.opacity = "0";
      document.body.appendChild(textarea);
      textarea.select();
      document.execCommand("copy");
      textarea.remove();
    }
    const original = copyCancellationCalculationButton.textContent;
    copyCancellationCalculationButton.textContent = "Récapitulatif copié ✓";
    setTimeout(()=>{ copyCancellationCalculationButton.textContent = original; }, 1800);
  });

  function resetCancellationEmailPreview(){
    currentCancellationEmailPreview = null;
    if(cancellationEmailLoading) cancellationEmailLoading.hidden = false;
    if(cancellationEmailError){
      cancellationEmailError.hidden = true;
      cancellationEmailError.textContent = "";
    }
    if(cancellationEmailWarning){
      cancellationEmailWarning.hidden = true;
      cancellationEmailWarning.textContent = "";
    }
    if(cancellationEmailPreview) cancellationEmailPreview.hidden = true;
    cancellationEmailLayout.replaceChildren();
    cancellationEmailText.open = false;
    cancellationEmailText.querySelector("summary").textContent = "Lire la version texte";
    cancellationEmailText.querySelector("pre").textContent = "";
    if(cancellationEmailSubject) cancellationEmailSubject.value = "";
    if(sendCancellationEmailButton) sendCancellationEmailButton.disabled = true;
  }

  function showCancellationEmailError(message){
    if(cancellationEmailLoading) cancellationEmailLoading.hidden = true;
    if(cancellationEmailPreview) cancellationEmailPreview.hidden = true;
    if(cancellationEmailError){
      cancellationEmailError.textContent = message || "Le mail n’a pas pu être préparé.";
      cancellationEmailError.hidden = false;
    }
    if(sendCancellationEmailButton) sendCancellationEmailButton.disabled = true;
  }

  async function displayCancellationEmail(payload){
    const text = (payload.text || "").trim();
    const html = (payload.html || "").trim();
    if (!html && !text) throw new Error("Le contenu du mail est vide. Rouvrez l’aperçu avant l’envoi.");
    cancellationEmailText.querySelector("pre").textContent = text;
    cancellationEmailText.hidden = !text;
    cancellationEmailPreview.hidden = false;
    if (html) {
      const frame = document.createElement("iframe");
      frame.id = "cancellationEmailFrame";
      frame.title = "Aperçu du mail d’annulation";
      frame.setAttribute("sandbox", "allow-same-origin");
      const readable = await new Promise(resolve => {
        const check = () => {
          clearTimeout(timeout);
          resolve(Boolean(frame.contentDocument?.body?.innerText.trim()));
        };
        const timeout = setTimeout(() => resolve(false), 3500);
        frame.addEventListener("load", check, {once: true});
        frame.srcdoc = html;
        cancellationEmailLayout.replaceChildren(frame);
      });
      if (!frame.isConnected || readable) return;
      frame.remove();
    }
    if (!text) throw new Error("Le contenu du mail ne s’affiche pas. Rouvrez l’aperçu avant l’envoi.");
    cancellationEmailText.open = true;
    cancellationEmailText.querySelector("summary").textContent = "Version texte du mail";
  }

  async function previewCancellationEmail(receipt){
    if(!receipt && !currentCancellationCalculation?.calculation_complete) return;
    const sequence = ++previewSequence;
    receiptMode = receipt;
    if(backToCancellationCalculationButton) backToCancellationCalculationButton.hidden = receipt;
    if(previewIntro) previewIntro.textContent = receipt
      ? "Votre annulation est enregistrée. Vous pouvez envoyer cet accusé de réception au stagiaire après relecture."
      : financialIntro;
    resetCancellationEmailPreview();
    const currentRecipient = String(document.getElementById("editEmail")?.value || cancellationEmailRecipient?.value || "").trim();
    if(cancellationEmailRecipient) cancellationEmailRecipient.value = currentRecipient;
    closeModal("cancellationIndemnityModal");
    openModal("cancellationEmailModal");
    try{
      const response = await fetch(receipt ? sheetContext.receiptPreviewUrl : cancellationEmailPreviewEndpoint, {
        method:"POST",
        headers:{"Accept":"application/json", "Content-Type":"application/json"},
        body:JSON.stringify(receipt ? {} : cancellationCalculationPayload()),
      });
      const payload = await response.json().catch(()=>({}));
      if(sequence !== previewSequence) return;
      if(!response.ok || payload.ok === false) throw new Error(payload.error || "Le mail n’a pas pu être préparé.");
      if(cancellationEmailRecipient) cancellationEmailRecipient.value = payload.recipient || currentRecipient;
      if(cancellationEmailSubject) cancellationEmailSubject.value = payload.subject || "";
      await displayCancellationEmail(payload);
      if(sequence !== previewSequence) return;
      currentCancellationEmailPreview = payload;
      const warnings = Array.isArray(payload.warnings) ? payload.warnings.filter(Boolean) : [];
      if(cancellationEmailWarning){
        cancellationEmailWarning.textContent = warnings.join(" ");
        cancellationEmailWarning.hidden = warnings.length === 0;
      }
      if(cancellationEmailLoading) cancellationEmailLoading.hidden = true;

      if(sendCancellationEmailButton) {
        sendCancellationEmailButton.disabled = registrationCancellationReadOnly || Boolean(payload.already_sent);
        sendCancellationEmailButton.textContent = payload.already_sent ? "Accusé déjà envoyé" : "Envoyer le mail";
      }
    }catch(error){
      if(sequence !== previewSequence) return;
      showCancellationEmailError(error.message || "Le mail n’a pas pu être préparé.");
    }
  }
  prepareCancellationEmailButton?.addEventListener("click", () => previewCancellationEmail(false));
  receiptButton?.addEventListener("click", () => previewCancellationEmail(true));
  if (receiptButton && !receiptButton.hidden && location.hash === "#accuse-annulation") {
    history.replaceState(null, "", location.pathname + location.search);
    previewCancellationEmail(true);
  }

  backToCancellationCalculationButton?.addEventListener("click", ()=>{
    closeModal("cancellationEmailModal");
    openModal("cancellationIndemnityModal");
  });

  sendCancellationEmailButton?.addEventListener("click", async ()=>{
    if(!currentCancellationEmailPreview || registrationCancellationReadOnly) return;
    const originalLabel = sendCancellationEmailButton.textContent;
    sendCancellationEmailButton.disabled = true;
    sendCancellationEmailButton.textContent = "Envoi en cours…";
    if(cancellationEmailError) cancellationEmailError.hidden = true;
    try{
      const response = await fetch(receiptMode ? sheetContext.receiptSendUrl : cancellationEmailSendEndpoint, {
        method:"POST",
        headers:{"Accept":"application/json", "Content-Type":"application/json"},
        body:JSON.stringify(receiptMode ? {preview_token:currentCancellationEmailPreview.preview_token} : cancellationCalculationPayload()),
      });
      const payload = await response.json().catch(()=>({}));
      if(!response.ok || payload.ok === false) throw new Error(payload.error || "Le mail n’a pas pu être envoyé.");
      closeModal("cancellationEmailModal");
      window.showMailSentBadge?.();
      const successMessage = `Le mail d’annulation a bien été envoyé à ${payload.recipient || cancellationEmailRecipient?.value || "la personne"}.`;
      if(window.AppModal){
        await window.AppModal.alert(successMessage, {type:"success", title:"Mail envoyé", primaryText:"Fermer"});
      }else{
        window.alert(successMessage);
      }
      window.location.reload();
    }catch(error){
      if(cancellationEmailError){
        cancellationEmailError.textContent = error.message || "Le mail n’a pas pu être envoyé.";
        cancellationEmailError.hidden = false;
      }
      sendCancellationEmailButton.disabled = false;
    }finally{
      sendCancellationEmailButton.textContent = originalLabel;
    }
  });

  function renderRegistrationCancellation(cancelled){
    if(registrationCancelledCheckbox) registrationCancelledCheckbox.checked = cancelled;
    registrationCancelledControl?.classList.toggle("is-cancelled", cancelled);
    adminTraineeHero?.classList.toggle("is-registration-cancelled", cancelled);
    if(registrationCancelledBanner) registrationCancelledBanner.hidden = !cancelled;
    if(cancellationCalculatorButton) cancellationCalculatorButton.hidden = !cancelled;
    if(receiptButton) receiptButton.hidden = !cancelled;
    if(!cancelled && cancellationCalculatorModal?.classList.contains("show")){
      closeModal("cancellationIndemnityModal");
    }
    if(!cancelled && cancellationEmailModal?.classList.contains("show")){
      closeModal("cancellationEmailModal");
    }
  }

  registrationCancelledCheckbox?.addEventListener("change", async ()=>{
    const previous = !registrationCancelledCheckbox.checked;
    const next = registrationCancelledCheckbox.checked;
    renderRegistrationCancellation(previous);
    const dialog = document.getElementById("registrationConfirmation");
    dialog.dataset.mode = next ? "cancel" : "restore";
    dialog.querySelector("h2").textContent = next ? "Annuler cette inscription ?" : "Réactiver cette inscription ?";
    dialog.querySelector("#registrationConfirmationDescription").textContent = next
      ? "Le dossier sera conservé. Le stagiaire ne sera plus comptabilisé dans les indicateurs et toutes les automatisations seront désactivées."
      : "Le stagiaire sera de nouveau comptabilisé dans les effectifs, les ventes et les indicateurs.";
    dialog.querySelector("#registrationConfirmationNext").hidden = !next;
    dialog.querySelector("#registrationConfirmationSubmit").textContent = next ? "Annuler l’inscription" : "Réactiver l’inscription";
    dialog.returnValue = "";
    const choice = new Promise(resolve => dialog.addEventListener("close", () => resolve(dialog.returnValue), {once: true}));
    dialog.showModal();
    if (await choice !== "confirm") return;

    registrationCancelledCheckbox.disabled = true;
    try{
      const result = await updateTrainee({ registration_cancelled: next });
      renderRegistrationCancellation(Boolean(result.registration_cancelled));
      if (next && result.registration_cancelled) history.replaceState(null, "", "#accuse-annulation");
      window.location.reload();
    }catch(error){
      renderRegistrationCancellation(previous);
      window.alert("La modification du statut d’inscription n’a pas pu être enregistrée.");
    }finally{
      registrationCancelledCheckbox.disabled = registrationCancellationReadOnly;
    }
  });

  const contactDebounce = {};
  const unsavedIdentity = new Set();
  const identityFields = new Set(["first_name", "last_name", "email"]);
  let identityRevision = 0;

  function setupContactAutosave({ inputId, field }){
    const input = document.getElementById(inputId);
    if(!input) return;

    input.addEventListener("input", ()=>{
      const value = input.value;

      if(identityFields.has(field)){
        unsavedIdentity.add(field);
        identityRevision++;
      }
      if(contactDebounce[field]) clearTimeout(contactDebounce[field]);
      const timer = contactDebounce[field] = setTimeout(async ()=>{
        try{
          await updateTrainee({ [field]: value });
          if(contactDebounce[field] === timer) unsavedIdentity.delete(field);
        }catch(e){
          console.error("Erreur sauvegarde contact", field);
        }
      }, 450);
    });
  }

  // The server re-reads this registration and commits a verified status atomically.
  // Never send email or date of birth in a URL, or reload over an unsaved edit.
  const refreshCnaps = document.getElementById("btnRefreshCnaps");
  if(refreshCnaps && sheetContext.canWrite && !refreshCnaps.disabled){
    const panel = refreshCnaps.closest(".trainee-cnaps-panel");
    const feedback = document.getElementById("cnapsFeedback");
    const showFeedback = text => {
      feedback.textContent = text;
      feedback.hidden = !text;
    };
    async function checkCnaps(automatic){
      if(refreshCnaps.disabled) return;
      if(unsavedIdentity.size){
        showFeedback("Attendez la sauvegarde de l’identité puis relancez la vérification.");
        return;
      }
      const revision = identityRevision;
      refreshCnaps.disabled = true;
      showFeedback("Vérification du dossier CNAPS…");
      try{
        const path = `/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/refresh-external?cnaps_only=1`;
        const response = await window.cnapsRead(path + (automatic ? "&automatic=1" : ""), {method: "POST"});
        const data = await response.json();
        if(revision !== identityRevision || response.status === 409){
          showFeedback("La fiche a changé. Relancez la vérification.");
          return;
        }
        if(!response.ok || !data.ok) throw new Error("refresh_failed");
        const status = (data.cnaps_status || "INCONNU").toUpperCase();
        const badge = panel.querySelector(".cnaps");
        const colors = {TRANSM:"transmis", ENREG:"enregistre", INSTRU:"instruction",
                        ACCEPT:"accepte", REFUS:"refuse", DOC:"docs", CARTE:"accepte"};
        const key = Object.keys(colors).find(prefix => status.startsWith(prefix));
        badge.className = "cnaps cnaps-" + (colors[key] || "inconnu");
        badge.textContent = "CNAPS : " + status;
        if(data.cnaps_changed && data.cnaps_history?.length){
          const history = panel.querySelector(".trainee-cnaps-history");
          history.querySelectorAll(".trainee-cnaps-history__entry").forEach(el => el.remove());
          for(const row of data.cnaps_history){
            const entry = document.createElement("span");
            entry.className = "trainee-cnaps-history__entry";
            entry.textContent = row.status + " · " + row.date;
            history.append(entry);
          }
          history.hidden = false;
        }
        showFeedback(data.cnaps_message || (automatic ? "" : "Statut vérifié."));
      }catch{
        showFeedback("Vérification CNAPS indisponible. Réessayez dans un instant.");
      }finally{
        refreshCnaps.disabled = false;
      }
    }
    refreshCnaps.addEventListener("click", () => checkCnaps(false));
    if(refreshCnaps.hasAttribute("data-check-unknown")) checkCnaps(true);
  }

  setupContactAutosave({
    inputId: "editLastName",
    field: "last_name"
  });
  setupContactAutosave({
    inputId: "editFirstName",
    field: "first_name"
  });
  setupContactAutosave({
    inputId: "editEmail",
    field: "email"
  });
  setupContactAutosave({
    inputId: "editPhone",
    field: "phone"
  });
  setupContactAutosave({
    inputId: "editSsiapExamDate",
    field: "ssiap_exam_date"
  });
  setupContactAutosave({
    inputId: "editVtcCmarId",
    field: "vtc_cmar_id"
  });
  setupContactAutosave({
    inputId: "editVtcRealTrainingDates",
    field: "vtc_real_training_dates"
  });
  setupContactAutosave({
    inputId: "editApsElearningLogin",
    field: "aps_elearning_login"
  });
  setupContactAutosave({
    inputId: "editApsElearningPassword",
    field: "aps_elearning_password"
  });

  const elearningInput = document.getElementById("editElearningLink");
  const elearningSaveHint = document.getElementById("elearningSaveHint");
  if(elearningInput){
    elearningInput.addEventListener("change", async ()=>{
      try{
        const linkValue = (elearningInput.value || "").trim();
        let sendElearningNotification = false;
        if(linkValue){
          sendElearningNotification = await window.confirmMailSmsSend?.();
        }
        const result = await updateTrainee({
          elearning_link: linkValue,
          send_elearning_notification: !!sendElearningNotification,
        });
        if(!elearningSaveHint) return;
        const sentAt = (result && result.elearning_link_sent_at) ? result.elearning_link_sent_at : "";
        if(!sentAt){
          elearningSaveHint.style.display = "none";
          elearningSaveHint.innerHTML = "";
          return;
        }
        const flags = [];
        if(result.elearning_link_email_ok) flags.push("📧 Email envoyé");
        if(result.elearning_link_sms_ok) flags.push("📱 SMS envoyé");
        elearningSaveHint.style.display = "block";
        elearningSaveHint.innerHTML = `✅ Notification e-learning envoyée (${flags.join(" • ") || "envoi en cours"})`;
      }catch(e){
        console.error("Erreur sauvegarde lien e-learning");
      }
    });
  }

  const editVtcCmLogin = document.getElementById("editVtcCmLogin");
  const editVtcCmPassword = document.getElementById("editVtcCmPassword");
  const vtcCredentialsAdminHint = document.getElementById("vtcCredentialsAdminHint");

  const showVtcAdminHint = (text, isError=false) => {
    if(!vtcCredentialsAdminHint) return;
    vtcCredentialsAdminHint.style.display = "block";
    vtcCredentialsAdminHint.style.color = isError ? "#b91c1c" : "#15803d";
    vtcCredentialsAdminHint.textContent = text;
  };

  const saveVtcCredentialsFromAdmin = () => {
    if(contactDebounce.vtc_credentials) clearTimeout(contactDebounce.vtc_credentials);
    contactDebounce.vtc_credentials = setTimeout(async ()=>{
      try{
        const login = (editVtcCmLogin?.value || "").trim();
        const password = (editVtcCmPassword?.value || "").trim();
        const payload = {
          vtc_cm_login: login,
          vtc_cm_password: password,
        };
        if(login && password){
          payload.vtc_cm_submitted_at = new Date().toISOString();
        }
        await updateTrainee(payload);
        showVtcAdminHint("✅ Identifiants Chambre des métiers enregistrés.");
      }catch(e){
        showVtcAdminHint("Erreur sauvegarde identifiants Chambre des métiers.", true);
      }
    }, 450);
  };

  [editVtcCmLogin, editVtcCmPassword].forEach((input)=>{
    if(!input) return;
    input.addEventListener("input", saveVtcCredentialsFromAdmin);
  });

  const btnOpenBookModal = document.getElementById("btnOpenBookModal");
  const btnBookSent = document.getElementById("btnBookSent");
  const bookSentHint = document.getElementById("bookSentHint");
  const bookSentInlineHint = document.getElementById("bookSentInlineHint");
  if(btnOpenBookModal){
    btnOpenBookModal.addEventListener("click", ()=>openModal("bookSentModal"));
  }
  if(btnBookSent){
    btnBookSent.addEventListener("click", async ()=>{
      if(btnBookSent.disabled) return;
      btnBookSent.disabled = true;
      btnBookSent.textContent = "Enregistrement...";
      try{
        const nowIso = new Date().toISOString();
        await updateTrainee({ vtc_book_sent_at: nowIso });
        const nowFr = new Date(nowIso).toLocaleDateString("fr-FR");
        if(bookSentHint){
          bookSentHint.style.display = "block";
          bookSentHint.innerHTML = `✅ Livre VTC envoyé le ${nowFr}`;
        }
        if(bookSentInlineHint){
          bookSentInlineHint.style.display = "block";
          bookSentInlineHint.innerHTML = `✅ Livre VTC envoyé le <strong>${nowFr}</strong>`;
        }
        if(!bookSentInlineHint){
          const host = btnOpenBookModal?.parentElement;
          if(host){
            const line = document.createElement("div");
            line.id = "bookSentInlineHint";
            line.className = "hint";
            line.style.marginTop = "8px";
            line.innerHTML = `✅ Livre VTC envoyé le <strong>${nowFr}</strong>`;
            host.insertAdjacentElement("afterend", line);
          }
        }
        btnBookSent.classList.remove("btn-primary");
        btnBookSent.classList.add("btn-disabled-muted");
        btnBookSent.textContent = "Livre envoyé";
        if(btnOpenBookModal){
          btnOpenBookModal.disabled = true;
          btnOpenBookModal.classList.remove("btn-orange", "btn-vtc-book-ready");
          btnOpenBookModal.classList.add("btn-disabled-muted");
        }
      }catch(e){
        btnBookSent.disabled = false;
        btnBookSent.textContent = "Livre envoyé";
        alert("Erreur lors de l'enregistrement de l'envoi du livre.");
      }
    });
  }

const chkHideInfos = document.getElementById("chkHideInfos");
if(chkHideInfos){
  chkHideInfos.addEventListener("change", async ()=>{
    try{
      await updateTrainee({ public_hide_infos: chkHideInfos.checked });
      window.location.reload();
    }catch(e){
      alert("Erreur sauvegarde visibilité infos");
    }
  });
}

const chkHideDocs = document.getElementById("chkHideDocs");
if(chkHideDocs){
  chkHideDocs.addEventListener("change", async ()=>{
    try{
      await updateTrainee({ public_hide_docs: chkHideDocs.checked });
      window.location.reload();
    }catch(e){
      alert("Erreur sauvegarde visibilité documents");
    }
  });
}

const chkScotiaForceVisible = document.getElementById("chkScotiaForceVisible");
if(chkScotiaForceVisible){
  chkScotiaForceVisible.addEventListener("change", async ()=>{
    try{
      await updateTrainee({ scotia_force_visible: chkScotiaForceVisible.checked });
      window.location.reload();
    }catch(e){
      alert("Erreur sauvegarde visibilité page Scotia");
    }
  });
}


  const chkHideSuivi = document.getElementById("public_hide_suivi");
  if(chkHideSuivi){
  chkHideSuivi.addEventListener("change", async ()=>{
    try{
      await updateTrainee({ public_hide_suivi: chkHideSuivi.checked });
      window.location.reload();
    }catch(e){
      alert("Erreur sauvegarde visibilité suivi dossier");
    }
  });
}

const chkExamFeesPaid = document.getElementById("chkExamFeesPaid");
const examFeesPaidHint = document.getElementById("examFeesPaidHint");
const formatDateFr = (d) => {
  const dd = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const yyyy = d.getFullYear();
  return `${dd}/${mm}/${yyyy}`;
};

if(chkExamFeesPaid){
  chkExamFeesPaid.addEventListener("change", async ()=>{
    try{
      let sendExamFeesNotification = false;
      const isDirigeantVae = sheetContext.showVae;
      if(chkExamFeesPaid.checked){
        if(isDirigeantVae){
          const currentCmarId = (document.getElementById("editVtcCmarId")?.value || "").trim();
          const providedCmarId = window.prompt("Paiement des frais d'examen coché. Merci de saisir l'identifiant CMAR :", currentCmarId);
          if(providedCmarId === null){
            chkExamFeesPaid.checked = false;
            return;
          }
          const normalizedCmarId = providedCmarId.trim();
          if(!normalizedCmarId){
            window.alert("L'identifiant CMAR est obligatoire pour valider le paiement des frais d'examen.");
            chkExamFeesPaid.checked = false;
            return;
          }
          const cmarInput = document.getElementById("editVtcCmarId");
          if(cmarInput) cmarInput.value = normalizedCmarId;
          await updateTrainee({ vtc_cmar_id: normalizedCmarId });
        }
        sendExamFeesNotification = await window.confirmMailSmsSend?.();
      }
      await updateTrainee({
        exam_fees_paid: chkExamFeesPaid.checked,
        send_exam_fees_notification: !!sendExamFeesNotification,
      });
      if(examFeesPaidHint){
        if(chkExamFeesPaid.checked){
          examFeesPaidHint.style.display = "block";
          examFeesPaidHint.innerHTML = `Frais d'examen réglés le <strong>${formatDateFr(new Date())}</strong>`;
        }else{
          examFeesPaidHint.style.display = "none";
          examFeesPaidHint.innerHTML = "";
        }
      }
    }catch(e){
      alert("Erreur sauvegarde paiement frais d'examen");
    }
  });
}

const btnVtcTheoryExam = document.getElementById("btnVtcTheoryExam");
const btnVtcTheoryRetake = document.getElementById("btnVtcTheoryRetake");
const btnVtcTheoryExamUndo = document.getElementById("btnVtcTheoryExamUndo");
const btnVtcPracticeConvocation = document.getElementById("btnVtcPracticeConvocation");
const btnVtcPracticeConvocationUndo = document.getElementById("btnVtcPracticeConvocationUndo");
const btnVtcPracticeExamSuccess = document.getElementById("btnVtcPracticeExamSuccess");
const btnVtcPracticeExamSuccessUndo = document.getElementById("btnVtcPracticeExamSuccessUndo");
const vtcStatusHint = document.getElementById("vtcStatusHint");

const vtcStatusState = {
  theory: {
    sentAt: sheetContext.theorySent,
    emailOk: sheetContext.theoryEmailOk,
    smsOk: sheetContext.theorySmsOk,
  },
  practiceConvocation: {
    sentAt: sheetContext.practiceConvocationSent,
  },
  practiceExam: {
    sentAt: sheetContext.practiceSent,
    emailOk: sheetContext.practiceEmailOk,
    smsOk: sheetContext.practiceSmsOk,
  },
  failures: {
    theory: sheetContext.theoryFailed,
    practice: sheetContext.practiceFailed,
  },
  retakeTheory: sheetContext.retakingTheory,
};

const setStepValidatedUi = (btn, undoBtn, isValidated) => {
  if(btn){
    btn.classList.toggle("btn-primary", isValidated);
    btn.classList.toggle("btn-outline", !isValidated);
    btn.disabled = isValidated;
  }
  if(undoBtn){
    undoBtn.style.display = isValidated ? "" : "none";
  }
};

const renderVtcStatus = () => {
  setStepValidatedUi(btnVtcTheoryExam, btnVtcTheoryExamUndo, vtcStatusState.theory.sentAt);
  setStepValidatedUi(btnVtcPracticeConvocation, btnVtcPracticeConvocationUndo, vtcStatusState.practiceConvocation.sentAt);
  setStepValidatedUi(btnVtcPracticeExamSuccess, btnVtcPracticeExamSuccessUndo, vtcStatusState.practiceExam.sentAt);
  if(btnVtcTheoryRetake){
    btnVtcTheoryRetake.style.display = vtcStatusState.failures.theory ? "" : "none";
  }

  if(!vtcStatusHint) return;

  const lines = [];
  if(vtcStatusState.failures.theory) lines.push("<div>❌ Échec examen théorique</div>");
  else if(vtcStatusState.retakeTheory) lines.push("<div>🟡 Repassage examen théorique</div>");

  if(vtcStatusState.theory.sentAt){
    const emailFlag = vtcStatusState.theory.emailOk ? '<span style="margin-left:8px;">📧 Email envoyé</span>' : '<span style="margin-left:8px;">📧 Email non envoyé</span>';

const smsFlag = vtcStatusState.theory.smsOk ? '<span style="margin-left:8px;">📱 SMS envoyé</span>' : '<span style="margin-left:8px;">📱 SMS non envoyé</span>';
    lines.push(`✅ Examen théorique validé ${emailFlag}${smsFlag}`);
  }

  if(vtcStatusState.practiceConvocation.sentAt){
    lines.push("<div>✅ Convocation formation pratique validée</div>");
  }

  if(vtcStatusState.practiceExam.sentAt){
    const emailFlag = vtcStatusState.practiceExam.emailOk ? '<span style="margin-left:8px;">📧 Email envoyé</span>' : '<span style="margin-left:8px;">📧 Email non envoyé</span>';
    const smsFlag = vtcStatusState.practiceExam.smsOk ? '<span style="margin-left:8px;">📱 SMS envoyé</span>' : '<span style="margin-left:8px;">📱 SMS non envoyé</span>';
    lines.push(`<div>✅ Examen pratique validé ${emailFlag}${smsFlag}</div>`);
  }

  if(vtcStatusState.failures.practice) lines.push("<div>❌ Échec examen pratique</div>");

  if(lines.length){
    vtcStatusHint.style.display = "block";
    vtcStatusHint.innerHTML = lines.join("<br>");
  }else{
    vtcStatusHint.style.display = "none";
    vtcStatusHint.innerHTML = "";
  }
};

if(btnVtcTheoryExam){
  btnVtcTheoryExam.addEventListener("click", async ()=>{
    if(btnVtcTheoryExam.disabled) return;
    const sendMail = await window.confirmMailSmsSend?.();
    try{
      btnVtcTheoryExam.disabled = true;
      const r = await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/vtc-theory-exam/send`, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({ send_notifications: !!sendMail }),
      });
      const data = await r.json();
      if(!r.ok || !data.ok){
        throw new Error(data.error || "send_failed");
      }

      vtcStatusState.theory.sentAt = true;
      vtcStatusState.theory.emailOk = !!data.email_ok;
      vtcStatusState.theory.smsOk = !!data.sms_ok;
      vtcStatusState.retakeTheory = false;
      renderVtcStatus();
    }catch(e){
      btnVtcTheoryExam.disabled = false;
      alert("Erreur lors de l'envoi de la convocation formation pratique.");
    }
  });
}

if(btnVtcTheoryRetake){
  btnVtcTheoryRetake.addEventListener("click", async ()=>{
    const ok = window.confirm("Passer en statut \"Repassage examen théorique\" ?");
    if(!ok) return;
    try{
      btnVtcTheoryRetake.disabled = true;
      const res = await updateTrainee({
        vtc_theory_result: "",
        vtc_theory_result_label: "repassage examen théorique",
      });
      if(!res || res.ok === false) throw new Error("save_failed");
      vtcStatusState.failures.theory = false;
      vtcStatusState.retakeTheory = true;
      renderVtcStatus();
    }catch(e){
      alert("Erreur lors du passage en repassage théorie.");
    }finally{
      btnVtcTheoryRetake.disabled = false;
    }
  });
}

if(btnVtcTheoryExamUndo){
  btnVtcTheoryExamUndo.addEventListener("click", async ()=>{
    const ok = window.confirm("Dévalider l'étape \"Examen théorique\" ?");
    if(!ok) return;
    try{
      btnVtcTheoryExamUndo.disabled = true;
      const res = await updateTrainee({
        vtc_theory_exam_sent_at: "",
        vtc_theory_exam_email_ok: false,
        vtc_theory_exam_sms_ok: false,
      });
      if(!res || res.ok === false) throw new Error("save_failed");
      vtcStatusState.theory.sentAt = false;
      vtcStatusState.theory.emailOk = false;
      vtcStatusState.theory.smsOk = false;
      renderVtcStatus();
    }catch(e){
      alert("Erreur lors de la dévalidation de l'examen théorique.");
    }finally{
      btnVtcTheoryExamUndo.disabled = false;
    }
  });
}

if(btnVtcPracticeConvocation){
  btnVtcPracticeConvocation.addEventListener("click", async ()=>{
    if(btnVtcPracticeConvocation.disabled) return;
    try{
      btnVtcPracticeConvocation.disabled = true;
      const res = await updateTrainee({ vtc_practice_convocation_sent_at: new Date().toISOString() });
      if(!res || res.ok === false){
        throw new Error("save_failed");
      }
      vtcStatusState.practiceConvocation.sentAt = true;
      renderVtcStatus();
    }catch(e){
      btnVtcPracticeConvocation.disabled = false;
      alert("Erreur lors de la sauvegarde du statut VTC.");
    }
  });
}

if(btnVtcPracticeConvocationUndo){
  btnVtcPracticeConvocationUndo.addEventListener("click", async ()=>{
    const ok = window.confirm("Dévalider l'étape \"Convocation formation pratique\" ?");
    if(!ok) return;
    try{
      btnVtcPracticeConvocationUndo.disabled = true;
      const res = await updateTrainee({ vtc_practice_convocation_sent_at: "" });
      if(!res || res.ok === false) throw new Error("save_failed");
      vtcStatusState.practiceConvocation.sentAt = false;
      renderVtcStatus();
    }catch(e){
      alert("Erreur lors de la dévalidation de la convocation formation pratique.");
    }finally{
      btnVtcPracticeConvocationUndo.disabled = false;
    }
  });
}

if(btnVtcPracticeExamSuccess){
  btnVtcPracticeExamSuccess.addEventListener("click", async ()=>{
    if(btnVtcPracticeExamSuccess.disabled) return;
    try{
      btnVtcPracticeExamSuccess.disabled = true;
      const r = await fetch(`/api/sessions/${sheetContext.sessionId}/stagiaires/${sheetContext.traineeId}/vtc-practice-exam-success/send`, {
        method: "POST",
        headers: {"Content-Type": "application/json"}
      });
      const data = await r.json();
      if(!r.ok || !data.ok){
        throw new Error(data.error || "send_failed");
      }
      vtcStatusState.practiceExam.sentAt = true;
      vtcStatusState.practiceExam.emailOk = !!data.email_ok;
      vtcStatusState.practiceExam.smsOk = !!data.sms_ok;
      renderVtcStatus();
    }catch(e){
      btnVtcPracticeExamSuccess.disabled = false;
      alert("Erreur lors de l'envoi de la notification examen pratique.");
    }
  });
}

if(btnVtcPracticeExamSuccessUndo){
  btnVtcPracticeExamSuccessUndo.addEventListener("click", async ()=>{
    const ok = window.confirm("Dévalider l'étape \"Examen pratique\" ?");
    if(!ok) return;
    try{
      btnVtcPracticeExamSuccessUndo.disabled = true;
      const res = await updateTrainee({
        vtc_practice_exam_sent_at: "",
        vtc_practice_exam_email_ok: false,
        vtc_practice_exam_sms_ok: false,
        vtc_practice_result: "",
        vtc_practice_result_label: "",
      });
      if(!res || res.ok === false) throw new Error("save_failed");
      vtcStatusState.practiceExam.sentAt = false;
      vtcStatusState.practiceExam.emailOk = false;
      vtcStatusState.practiceExam.smsOk = false;
      renderVtcStatus();
    }catch(e){
      alert("Erreur lors de la dévalidation de l'examen pratique.");
    }finally{
      btnVtcPracticeExamSuccessUndo.disabled = false;
    }
  });
}

renderVtcStatus();

const btnEtiquetteWord = document.getElementById("btnEtiquetteWord");
if(btnEtiquetteWord){
  btnEtiquetteWord.addEventListener("click", (e)=>{
    if(btnEtiquetteWord.dataset.downloaded !== "1") return;
    const ok = window.confirm("Vous avez déjà ouvert l'étiquette WORD, voulez-vous continuer ?");
    if(!ok){
      e.preventDefault();
    }
  });
}
document.querySelectorAll("[data-learning-summary]").forEach(section => {
  let loaded = false, pending = false;
  section.addEventListener("toggle", async () => {
    if (!section.open || loaded || pending) return;
    const content = section.querySelector("[data-summary-content]");
    content.textContent = "Chargement du suivi…";
    pending = true;
    try {
      const response = await fetch(section.dataset.learningSummary, {headers: {Accept: "text/html"}});
      if (!response.ok || response.redirected) throw new Error();
      content.innerHTML = await response.text();
      loaded = true;
    } catch {
      content.textContent = "Le suivi est indisponible. Rouvrez la rubrique pour réessayer.";
    } finally {
      pending = false;
    }
  });
});

// All convention entry points use the same type, finance and signature flow.
if(new URLSearchParams(window.location.search).get("preparer_convention") === "1"){
  const prepareConvention = ()=>{
    const url = new URL(window.location.href);
    url.searchParams.delete("preparer_convention");
    window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
    const form = document.querySelector('form[data-convention-transmission-form="true"]');
    const submit = form?.querySelector('button[type="submit"]');
    if(form && submit && !submit.disabled){
      for(let parent = form.parentElement; parent; parent = parent.parentElement){
        if(parent.tagName === "DETAILS") parent.open = true;
      }
      requestAnimationFrame(()=>form.requestSubmit());
    }
  };
  // The shared dialogs/functions are rendered later by base.html.
  if(document.readyState === "loading") document.addEventListener("DOMContentLoaded", prepareConvention, {once:true});
  else prepareConvention();
}
