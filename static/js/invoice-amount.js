const InvoiceAmount = (() => {
  const euro = new Intl.NumberFormat('fr-FR', {style: 'currency', currency: 'EUR'});
  const money = cents => euro.format(cents / 100);
  const byId = id => document.getElementById(id);
  const availableCents = line => Math.round(Number(line.amount ?? line.amountTTC) * 100);
  const partialSelected = () => !!document.querySelector('input[name=invoicePortion][value=partial]:checked');

  function controls(line) {
    if (line.invoicePartCents || line.reservedInvoicePartCents) return '';
    const available = availableCents(line);
    return `<fieldset class="invoice-amount-choice"><legend>Montant à facturer</legend>
      <div class="invoice-amount-options">
        <label><input type="radio" name="invoicePortion" value="full" checked> ${line.invoicePartIndex > 1 ? "Facturer le solde" : "Tout facturer"} (${money(available)})</label>
        <label><input type="radio" name="invoicePortion" value="partial"> Facturer une partie</label>
      </div>
      <div class="invoice-amount-entry" id="partialAmountFields" hidden>
        <label for="partialInvoiceAmount">Montant TTC de cette facture (€)</label>
        <input id="partialInvoiceAmount" type="number" inputmode="decimal" min="0.01" max="${(available / 100).toFixed(2)}" step="0.01" aria-describedby="partialAmountPreview">
        <p class="invoice-amount-note" id="partialAmountPreview" aria-live="polite"></p>
      </div></fieldset>`;
  }

  function selectedCents(line) {
    const available = availableCents(line);
    if (!partialSelected()) return available;
    const field = byId('partialInvoiceAmount');
    if (!field || !field.value || !field.checkValidity()) return null;
    const cents = Math.round(field.valueAsNumber * 100);
    return Number.isSafeInteger(cents) && cents > 0 && cents <= available ? cents : null;
  }

  function confirmation(line, reportError) {
    const cents = selectedCents(line);
    if (cents === null) {
      reportError('Indiquez le montant TTC de cette facture.');
      byId('partialInvoiceAmount')?.focus();
      return null;
    }
    const remaining = availableCents(line) - cents;
    return {
      question: line.invoicePartIndex > 1 && line.financingType === 'PERSONNEL'
        ? `Créer une facture complémentaire de ${money(cents)} TTC dans Qonto ?`
        : `Créer une facture Qonto de ${money(cents)} TTC ?`,
      help: remaining > 0 ? `${money(remaining)} resteront disponibles pour une prochaine facture.` : 'Cette facture couvre tout le montant disponible.',
    };
  }

  function bind(line, renderSchedule) {
    const available = availableCents(line);
    const alreadyPaid = line.mandateAvailableCents == null ? 0 : Math.max(0, available - line.mandateAvailableCents);

    function updateTotals() {
      const cents = selectedCents(line);
      const fields = byId('partialAmountFields');
      if (fields) fields.hidden = !partialSelected();
      const note = byId('partialAmountPreview');
      if (note) note.textContent = cents === null ? `Saisissez un montant entre 0,01 € et ${money(available)}.` :
        `Reste à facturer après cette facture : ${money(available - cents)}.`;
      const ht = cents === null ? null : Math.round(cents / (1 + Number(line.vatRate || 0) / 100));
      byId('invoiceTotalHt').textContent = ht === null ? '—' : money(ht);
      byId('invoiceVat').textContent = ht === null ? '—' : money(cents - ht);
      byId('invoiceTotalTtc').textContent = cents === null ? '—' : money(cents);
      SepaMandateAmount.setAvailable(Math.max(0, (cents || 0) - alreadyPaid));
      renderSchedule();
    }

    const field = byId('partialInvoiceAmount');
    document.querySelectorAll('input[name=invoicePortion]').forEach(radio => radio.addEventListener('change', () => {
      updateTotals();
      if (radio.value === 'partial') field.focus();
    }));
    field?.addEventListener('input', updateTotals);
    const modal = document.querySelector('.billing-modal');
    function clearDecision() {
      if (byId('confirmFinalYes')) byId('modalMsg').replaceChildren();
    }
    modal.addEventListener('input', clearDecision);
    modal.addEventListener('change', clearDecision);
    updateTotals();
  }

  return {availableCents, controls, selectedCents, confirmation, bind};
})();
