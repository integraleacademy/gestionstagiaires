// Local collection status uses cents. Receipts and Qonto amounts stay exact.
function paymentDueCents(balanceCents) {
  const cents = Math.round(balanceCents);
  return cents < 10 ? 0 : cents;
}
