const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync(require('node:path').join(__dirname,'../static/js/trainee-sheet.js'),'utf8');
function ui(){
  const ctx=vm.createContext({scheduleView:'plan',bankSnapshot:null,bankLoading:false,bankError:'',readOnly:false,reviewBusy:false,
    currentFinancialSummary:null,window:{},document:{getElementById:()=>null},formatIsoDateFr:String,installmentDate:r=>r.date || r.due_date || '',
    installmentFailureReasonLabel:()=>'',bankTransferLabel:()=> 'Personnel',badge:(s)=>s,
    bankStates:{declined:['Rejeté','red'],scheduled:['Programmé','blue'],completed:['Encaissé','green'],canceled:['Annulé','gray']},
    Date:class extends Date{constructor(...args){super(...(args.length?args:['2026-11-07T12:00:00Z']));}},
    esc:String,fmtMoney:n=>Number(n).toFixed(2),scheduleDate:String,isCpfQontoLine:line=>line.financingType==='CPF',hasBankSchedule:()=>true,
    linePaid:line=>line.paid || 0,installmentIsRejected:row=>['refunded','rejected','failed','returned','declined'].includes(row.status),
    operationTable:rows=>rows.map(r=>r.date).join(' '),sameDayNotices:()=>'',scheduleTable:(heads,rows)=>heads.join(' ')+rows.join(' ')});
  vm.runInContext(fs.readFileSync(require('node:path').join(__dirname, '../static/js/payment-balance.js'), 'utf8'),ctx);
  for(const name of ['canonicalInvoiceEntry','lineAmount','lineHasExternalInvoice','canScheduleAdditionalQontoDebit','paymentMethodTotals','nextBankOperations','initialTable','scheduleStats','scheduleBalances','initialScheduleSummary','updatedScheduleSummary','reviewSelection','dossierBalance','scheduleEventDate','scheduleEventsTable','transferEvents','cashScheduleEvents','debitActivity','scheduleAuditEvents','financialScheduleSummary','scheduleReadView']){
    const start=source.indexOf('  function '+name+'(');assert.notEqual(start,-1);
    const end=source.indexOf('\n  function ',start+1);
    vm.runInContext(source.slice(start,end),ctx);
  }
  return ctx;
}
function finance(ctx){
  const sepa=ctx.currentLines[0], totals=ctx.scheduleBalances([sepa]);
  return {objectifFacturation:totals.planned/100,totalPaye:totals.paid/100,resteAPayer:totals.outstanding/100,
    progressPaiement:totals.planned?100*totals.paid/totals.planned:0,cashPaid:0};
}
test('four original months stay independent from the bank next occurrences and its total',()=>{
  const ctx=ui();
  ctx.currentLines=[{id:'L',initialDebitSchedule:['09','10','11','12'].map(m=>({date:'2026-'+m+'-30',amount:367.5}))}];
  ctx.bankSnapshot={checked_at:'2026-11-07T04:00:00Z',upcoming:['10','10','10','30'].map(d=>({date:'2026-11-'+d,amount_cents:36750,status:'scheduled',frequency:d==='30'?'monthly':'one_off'}))};
  let html=ctx.scheduleReadView(finance(ctx),true);
  assert.match(html,/Échéancier initial/);assert.match(html,/2026-12-30/);assert.doesNotMatch(html,/Prévue au plan|Impayée|2026-11-10/);
  ctx.scheduleView='next';html=ctx.scheduleReadView(finance(ctx),true);
  assert.match(html,/Au moins 1470.00/);assert.doesNotMatch(html,/2026-12-30/);
  assert.equal((html.match(/2026-11-10/g)||[]).length,3);
  ctx.bankSnapshot=null;
  assert.match(ctx.scheduleReadView(finance(ctx),true),/Programmation indisponible/);
});
test('review selects each visible rejection once and reopens only for a new collection',()=>{
  const ctx=ui(),lines=[{id:'L',debitRejectionReview:{pending:['collection:A'],treated:['collection:B']}}];
  ctx.bankSnapshot={rejectionKeys:{L:['collection:A','collection:B','collection:C']}};
  assert.deepEqual(Array.from(ctx.reviewSelection(lines).L),['collection:A','collection:C']);
  lines[0].debitRejectionReview={pending:[],treated:['collection:A','collection:B','collection:C']};
  assert.deepEqual(Object.keys(ctx.reviewSelection(lines)),[]);
  ctx.bankSnapshot.rejectionKeys.L.push('collection:D');
  assert.deepEqual(Array.from(ctx.reviewSelection(lines).L),['collection:D']);
});

test('planned, paid, scheduled and uncovered amounts stay distinct',()=>{
  const ctx=ui();
  const line = {id:'L',initialDebitSchedule:[{date:'2026-11-04',amount:539.5},{date:'2026-12-04',amount:539.5}]};
  ctx.currentLines=[line,{id:'CPF',financingType:'CPF',paid:3221},{id:'cash',paymentMode:'cash',paid:500}];
  ctx.bankSnapshot={checked_at:'2026-11-07',history:[{id:'reject',status:'declined',amount_cents:53950}],
    upcoming:[{date:'2026-12-04',frequency:'one_off',status:'scheduled',amount_cents:53950,remaining_count:1,remaining_cents:53950}]};
  ctx.scheduleView='next';
  let html=ctx.scheduleReadView(finance(ctx),true);
  assert.match(html,/Programmé chez Qonto<\/span><strong>539.50<\/strong>/);
  assert.match(html,/Déjà payé<\/span><strong>0.00/);
  assert.match(html,/539.50<\/strong> à programmer/);
  line.paid=100;
  html=ctx.scheduleReadView(finance(ctx),true);
  assert.match(html,/Reste à payer<\/span><strong>979.00/);
  assert.match(html,/439.50<\/strong> à programmer/);
  ctx.scheduleView='plan';
  assert.match(ctx.scheduleReadView(finance(ctx),true),/Déjà payé<\/span><strong>100.00/);
  ctx.scheduleView='next';
  line.paid=539.5;
  assert.match(ctx.scheduleReadView(finance(ctx),true),/Solde SEPA entièrement programmé/);
  line.paid=1079;
  assert.match(ctx.scheduleReadView(finance(ctx),true),/<strong>539.50<\/strong> programmés en trop/);
  ctx.bankError='Lecture Qonto indisponible';
  assert.match(ctx.scheduleReadView(finance(ctx),true),/Programmation indisponible/);
});

test('a later SEPA series covers the current invoice even after the initial plan was paid',()=>{
  const ctx=ui();
  const original=['05','06','07'].map(month=>({date:'2026-'+month+'-10',amount:475}));
  const line={id:'L',financingType:'PERSONNEL',invoiceStatus:'external_generated',amountTTC:3800,
    paid:1425,qontoCollectedAmountCents:142500,initialDebitSchedule:original};
  ctx.currentLines=[line,{id:'CPF',financingType:'CPF',amountTTC:500}];
  ctx.currentFinancialSummary={by_financer:{PERSONNEL:{remaining_amount_cents:237500},AUTRE:{remaining_amount_cents:0}}};
  const series={id:'series',date:'2027-02-11',end_date:'2027-03-11',frequency:'monthly',status:'scheduled',
    amount_cents:118750,remaining_count:2,remaining_cents:237500};
  ctx.bankSnapshot={checked_at:'2026-11-07',upcoming:[series],
    history:original.map(row=>({date:row.date,status:'completed',amount_cents:47500}))};
  const totals={objectifFacturation:3800,totalFacture:3800,resteAFacturer:0,totalPaye:1425,resteAPayer:2375,
    prixFormation:4300,montantCpf:500,personalFundingPlanned:3800,otherFundingPlanned:0,cashPaid:0,
    qontoPaymentEntries:[{source:'qonto_direct_debit',paid_amount_cents:142500}]};
  for(const view of ['next','summary']){
    ctx.scheduleView=view;
    const html=ctx.scheduleReadView(totals,true);
    assert.match(html,/Solde SEPA entièrement programmé/);
    assert.doesNotMatch(html,/programmés en trop|à programmer|data-add-qonto-debit/);
  }
  ctx.scheduleView='plan';
  assert.match(ctx.scheduleReadView(totals,true),/3 échéances · 1425.00 au plan initial/);
  assert.match(ctx.initialScheduleSummary([line],original),/Total prévu<\/span><strong>1425.00/);
  ctx.scheduleView='next';
  series.remaining_cents=237502;
  assert.match(ctx.scheduleReadView(totals,true),/0\.02<\/strong> programmés en trop/);
  series.remaining_count=1;
  series.remaining_cents=118750;
  assert.match(ctx.scheduleReadView(totals,true),/1187\.50<\/strong> à programmer/);
  Object.assign(series,{amount_cents:100000,remaining_count:2,remaining_cents:200000});
  line.directDebitInstallments=[{qonto_schedule_bounded:true},{qonto_schedule_bounded:true}];
  for(const view of ['next','summary']){
    ctx.scheduleView=view;
    const html=ctx.scheduleReadView(totals,true);
    assert.match(html,/375\.00<\/strong> hors échéancier SEPA/);
    assert.doesNotMatch(html,/à programmer|data-add-qonto-debit|programmés en trop/);
  }
});

test('SEPA coverage respects the current invoice, payer balance and outstanding cash reservation',()=>{
  const ctx=ui();
  ctx.scheduleView='next';
  ctx.currentLines=[{id:'P',financingType:'PERSONNEL',amountTTC:1000,qonto_invoice:{total_amount_cents:60000},
    initialDebitSchedule:[{amount:200,date:'2026-11-01'}],paid:100},
    {id:'other',financingType:'AUTRE',amountTTC:400}];
  const personal={remaining_amount_cents:90000};
  ctx.currentFinancialSummary={by_financer:{PERSONNEL:personal,AUTRE:{remaining_amount_cents:40000}}};
  ctx.bankSnapshot={history:[],upcoming:[{status:'scheduled',frequency:'one_off',date:'2027-02-11',
    amount_cents:50000,remaining_cents:50000,remaining_count:1}]};
  const totals={objectifFacturation:1400,totalPaye:100,resteAPayer:1300,cashPaid:0};
  assert.match(ctx.scheduleReadView(totals,true),/Solde SEPA entièrement programmé/);
  personal.remaining_amount_cents=45000;
  Object.assign(totals,{totalPaye:550,resteAPayer:850,cashPaymentEnabled:true,cashPlanned:550,cashPaid:450});
  assert.match(ctx.scheduleReadView(totals,true),/150\.00<\/strong> programmés en trop/);
});

test('one remaining monthly debit covers one installment in both the next view and the summary',()=>{
  const ctx=ui();
  ctx.currentLines=[{id:'L',paymentMode:'sepa_direct_debit',amountTTC:150}];
  const pending={id:'issued',subscription_id:'series',frequency:'one_off',date:'2026-12-03',status:'pending',amount_cents:7500};
  const series={id:'series',frequency:'monthly',date:pending.date,end_date:pending.date,status:'scheduled',
    amount_cents:7500,remaining_count:1,remaining_cents:7500,open_collections:[pending]};
  ctx.bankSnapshot={checked_at:'2026-11-07',upcoming:[series],history:[]};
  const totals={...finance(ctx),qontoPaymentEntries:[],prixFormation:150,montantCpf:0,personalFundingPlanned:150,
    otherFundingPlanned:0,totalFacture:150,resteAFacturer:0};
  const next=ctx.nextBankOperations([series],'2026-11-07');
  assert.equal(next.length,1);
  assert.equal(next[0].date,pending.date);
  assert.equal(next[0].frequency,'monthly');
  for (const view of ['next','summary']) {
    ctx.scheduleView=view;
    const html=ctx.scheduleReadView(totals,false);
    assert.match(html,/Reste à payer<\/span><strong>150.00/);
    assert.match(html,/Programmé chez Qonto<\/span><strong>75.00/);
    assert.match(html,/75.00<\/strong> à programmer/);
    assert.doesNotMatch(html,/entièrement programmé|2 échéances restantes/);
  }
  series.remaining_cents=null; series.confirmed_cents=7500;
  series.amount_cents=10000;
  const uncertain=ctx.scheduleReadView(totals,false);
  assert.match(uncertain,/Au moins 75.00/);
  assert.doesNotMatch(uncertain,/à programmer|entièrement programmé/);
});

test('six tabs share the hors-CPF balance, including cash and transfers without a SEPA plan',()=>{
  const ctx=ui();
  ctx.currentLines=[{id:'L',financingType:'PERSONNEL',qontoBankTransferPaidCents:10000,qontoBankTransfers:[
    {id:'TR',amount_cents:10000,paid_at:'2026-11-04',status:'completed',payer_name:'Payeur A'},
    {id:'TR',amount_cents:10000,paid_at:'2026-11-04',status:'completed',payer_name:'Payeur A'},
    {id:'REV',amount_cents:30000,paid_at:'2026-11-02',status:'reversed',payer_name:'Payeur B'}]}];
  const c={objectifFacturation:1000,totalPaye:150,resteAPayer:850,progressPaiement:15,
    prixFormation:4000,montantCpf:3000,personalFundingPlanned:1000,otherFundingPlanned:0,
    totalFacture:1000,resteAFacturer:0,cashPaid:50,qontoPaymentEntries:[{source:'qonto_bank_transfer',paid_amount_cents:10000}]};
  const keys=['plan','past','next','history','transfers','summary'];
  for(const key of keys){
    ctx.scheduleView=key;
    const html=ctx.scheduleReadView(c,true);
    assert.deepEqual([...html.matchAll(/data-schedule-view="([^"]+)"/g)].map(m=>m[1]),keys);
    assert.match(html,/Total prévu<\/span><strong>1000.00/);
    assert.match(html,/Déjà payé<\/span><strong>150.00/);
    assert.match(html,/Reste à payer<\/span><strong>850.00/);
    if(key==='transfers'||key==='history'){
      assert.equal((html.match(/Payeur A/g)||[]).length,1);
      assert.match(html,/Annulé par la banque/);
    }
    if(key==='history')assert.match(html,/Règlement en espèces/);
    if(key==='transfers')assert.match(html,/Rattacher un virement/);
    if(key==='summary')assert.match(html,/Espèces<\/dt><dd>50.00/);
  }
  ctx.scheduleView='transfers'; ctx.readOnly=true;
  assert.doesNotMatch(ctx.scheduleReadView(c,false),/data-schedule-transfer/);
});

test('past, due today, upcoming and cancelled records remain distinct and matched local rows do not repeat',()=>{
  const ctx=ui();
  ctx.currentLines=[{id:'L',financingType:'PERSONNEL',initialDebitSchedule:[{date:'2026-11-04',amount:100}],
    directDebitInstallments:[{date:'2026-11-04',amount:100,status:'declined',qonto_direct_debit_collection_id:'collection-A'}]}];
  ctx.bankSnapshot={checked_at:'2026-11-07',history:[{id:'collection-A',date:'2026-11-04',status:'declined',amount_cents:10000}],
    changes:[{id:'cancel',kind:'subscription',date:'2026-11-05',planned_date:'2026-12-12',amount_cents:10000}],
    upcoming:[{id:'today',date:'2026-11-07',status:'scheduled',amount_cents:2000},
      {id:'future',date:'2026-11-15',status:'scheduled',amount_cents:3000,open_collections:[
        {id:'in-flight',subscription_id:'future',date:'2026-11-03',status:'processing',amount_cents:3000}]}]};
  ctx.scheduleView='past';
  let html=ctx.scheduleReadView(finance(ctx),true);
  assert.equal((html.match(/collection-A<\/span>/g)||[]).length,1);
  assert.match(html,/2026-11-03/);
  assert.doesNotMatch(html,/2026-11-15|2026-12-12|Programmation annulée/);
  ctx.scheduleView='next';html=ctx.scheduleReadView(finance(ctx),true);
  assert.match(html,/2026-11-07/);assert.match(html,/2026-11-15/);assert.doesNotMatch(html,/collection-A|in-flight/);
  ctx.scheduleView='history';html=ctx.scheduleReadView(finance(ctx),true);
  assert.match(html,/Programmation annulée/);assert.match(html,/2026-12-12/);
});


test('add-Qonto-installment action is visible for a 539.50 € gap despite stale local status flags',()=>{
  const ctx=ui();
  ctx.scheduleView='next';
  ctx.currentLines=[{
    id:'PERSONAL',financingType:'PERSONNEL',invoiceStatus:'unpaid',
    qonto_mandate_status:'pending_signature',financial_tracking_override:{enabled:true},
    initialDebitSchedule:[{date:'2026-10-11',amount:539.5},{date:'2026-12-11',amount:539.5}]
  }];
  ctx.bankSnapshot={
    checked_at:'2026-11-21T17:18:00Z',
    history:[],upcoming:[{
      id:'QONTO-MONTHLY',date:'2026-12-11',frequency:'monthly',
      status:'scheduled',amount_cents:53950,remaining_count:1,remaining_cents:53950
    }]
  };
  const html=ctx.scheduleReadView(finance(ctx),true);
  assert.match(html,/539\.50<\/strong> à programmer/);
  assert.match(html,/data-add-qonto-debit/);
  assert.match(html,/Programmer une nouvelle échéance/);
  ctx.readOnly=true;
  assert.doesNotMatch(ctx.scheduleReadView(finance(ctx),false),/data-add-qonto-debit/);
  ctx.readOnly=false;
  ctx.bankError='Lecture Qonto indisponible';
  assert.doesNotMatch(ctx.scheduleReadView(finance(ctx),true),/data-add-qonto-debit/);
});


test('a monthly Qonto subscription with two pending collections covers all 1079 euros',()=>{
  const ctx=ui();
  ctx.scheduleView='next';
  ctx.currentLines=[{
    id:'PERSONAL',financingType:'PERSONNEL',invoiceStatus:'unpaid',
    initialDebitSchedule:[
      {date:'2026-11-11',amount:539.5},
      {date:'2026-12-11',amount:539.5}
    ]
  }];
  ctx.bankSnapshot={checked_at:'2026-11-21T18:38:00Z',history:[],upcoming:[{
    id:'QONTO-RECURRENT',date:'2026-12-11',frequency:'monthly',
    status:'scheduled',amount_cents:53950,remaining_count:2,remaining_cents:107900
  }]};
  const html=ctx.scheduleReadView(finance(ctx),true);
  assert.match(html,/Programmé chez Qonto<\/span><strong>1079.00<\/strong>/);
  assert.match(html,/Solde SEPA entièrement programmé/);
  // The compact test fixture replaces the HTML bank table with its dates.
  // Check the recurring metadata on the underlying bank operations as well.
  const upcoming=ctx.nextBankOperations(ctx.bankSnapshot.upcoming,'2026-11-21');
  assert.equal(upcoming[0].remaining_count,2);
  assert.equal(upcoming[0].remaining_cents,107900);
  assert.doesNotMatch(html,/à programmer|data-add-qonto-debit/);
});

test('read-only coverage modal never offers a confirmation when Qonto already covers the invoice',()=>{
  assert.match(source,/function renderCovered\(\)/);
  assert.match(source,/result\.covered\|\|result\.canSchedule===false/);
  assert.match(source,/Aucun nouveau prélèvement à créer\./);
  assert.match(source,/Actualiser et revérifier Qonto/);
  assert.match(source,/bankChecked=0/);
});

test('a calendar projection is not a second payment in history',()=>{
  const ctx=ui();
  ctx.currentLines=[{id:'L',financingType:'PERSONNEL',directDebitInstallments:[
    {date:'2026-08-13',amount:380,status:'completed',qonto_projection_only:true},
    {date:'2026-08-14',amount:380,status:'completed',qonto_direct_debit_collection_id:'receipt'}]}];
  ctx.bankSnapshot={checked_at:'2026-11-07',upcoming:[],history:[
    {id:'receipt',date:'2026-08-14',transaction_date:'2026-08-18',amount_cents:38000,status:'completed'}]};
  ctx.scheduleView='history';
  const html=ctx.scheduleReadView(finance(ctx),true);
  assert.match(html,/2026-08-18/);
  assert.doesNotMatch(html,/2026-08-13/);
});
