const test = require('node:test');
const assert = require('node:assert/strict');
const {compareCRM, csvCell, parseCSV} = require('../static/js/quality.js');
const list = [{ref:'001',tid:'local',sid:'S',sale:165000}];

test('conversions exactes seulement, sans rattachement par nom',()=>{
  const report=compareCRM('\uFEFFid;statut;prix_vente;converted_at\r\n001;Converti;1 650,00 €;2026-03-19\n1;Converti;110,05;\n005;Nouveau;90;',list);
  assert.equal(report.matched,1);
  assert.deepEqual(report.result.map(x=>[x.name,x.amount]),[['Piste 1',11005]]);
});
test('différence en centimes et référence répétée',()=>{
  const data='id,statut,prix_vente\n001,Converti,1650.05';
  assert.equal(compareCRM(data,list).result[0].amount,5);
  assert.match(compareCRM(data+'\n001,Converti,100',list).result[0].title,/multiple/);
});
test('cellules protégées et champs contenant un saut de ligne',()=>{
  assert.equal(csvCell(' =1+1'),'"\' =1+1"');
  assert.equal(parseCSV('id,nom\n1,"a,\n""b"""')[1][1],'a,\n"b"');
  assert.throws(()=>compareCRM('name,first\nx,y',list));
});
test('les montants illisibles ne deviennent pas des zéros',()=>{
  const r=compareCRM('id,statut,prix_vente\n001,Converti,-\n001,Converti,',list);
  assert.equal(r.skipped,2);
  assert.equal(r.result.length,0);
});

test('un CSV ambigu ne rapproche jamais un prix pris au hasard',()=>{
  assert.throws(()=>compareCRM('id,statut,prix_vente,prix_vente\n001,Converti,1650,1800',list));
});

test('la gratuité saisie reste différente d’un prix absent',()=>{
  assert.equal(compareCRM('id,statut,prix_vente\n001,Converti,0',[{...list[0],sale:0}]).matched,1);
  assert.match(compareCRM('id,statut,prix_vente\n001,Converti,0',[{...list[0],sale:null}]).result[0].title,/absent/);
});
