import assert from 'node:assert/strict';
import {hasStock,compareStockAge,selectStocks,stockActions,stockPage,bindStockView} from '../static/stock-view.js';
const ready={brew:{eligible:true},dispatch:{eligible:true},retail:{eligible:true}};
const scope=(id,extra={})=>({id,code:id,coffee_id:'c',quantity_mg:100000,overfill_mg:0,free_mg:100000,reserved_mg:0,location_id:'roastery',package_id:'bulk',roasted_at:'2026-11-01T01:00:00Z',readiness:ready,...extra});
const stocks=[scope('empty',{quantity_mg:0,free_mg:0}),scope('reserved',{free_mg:0,reserved_mg:100000}),scope('packed',{package_id:'p',location_id:'wall'}),scope('old',{roasted_at:'2026-10-01T01:00:00Z'}),scope('unknown',{roasted_at:null}),scope('overfill',{quantity_mg:0,overfill_mg:1000,free_mg:0})];
const before=JSON.stringify(stocks);
assert.equal(hasStock(stocks[0]),false);assert.equal(hasStock(stocks[1]),true);assert.equal(hasStock(stocks[5]),true);
assert.equal(selectStocks(stocks).length,5);
assert.equal(selectStocks(stocks,{balance:'all'}).length,6);
assert.equal(selectStocks(stocks)[0].id,'old');assert.equal(selectStocks(stocks).at(-1).id,'unknown');
assert.deepEqual(selectStocks(stocks,{form:'bags',location:'wall'}).map(s=>s.id),['packed']);
assert.deepEqual(selectStocks(stocks,{reservation:'reserved'}).map(s=>s.id),['reserved']);
assert(!selectStocks(stocks,{reservation:'free'}).some(s=>s.id==='reserved'));
assert.equal(selectStocks(stocks,{date:'2026-11-01'}).length,3);
assert.equal(selectStocks(stocks,{coffee:'absent'}).length,0);
assert.equal(JSON.stringify(stocks),before);
assert.deepEqual(stockActions(stocks[0]).map(a=>a[0]),['count']);
assert.deepEqual(stockActions(stocks[1]).map(a=>a[0]),['count']);
const bulk=stockActions(stocks[3]).map(a=>a[0]);assert(bulk.includes('pack')&&bulk.includes('consume')&&!bulk.includes('sale')&&!bulk.includes('unpack'));
const packed=stockActions(stocks[2]).map(a=>a[0]);assert(packed.includes('sale')&&packed.includes('unpack')&&!packed.includes('pack')&&!packed.includes('consume'));
const held=stockActions(scope('held',{held:1,readiness:{brew:{eligible:false},dispatch:{eligible:false},retail:{eligible:false}}}),{},true).map(a=>a[0]);
assert(held.includes('return')&&!held.includes('reserve')&&!held.includes('consume'));
assert(stockActions(stocks[0],{history_only:1}).some(a=>a[0]==='opening'));
assert(!stockActions(stocks[0],{history_only:1,stock_only:true}).some(a=>a[0]==='opening'));
// A complete pack hides the source balance while retaining the bag row. Recounts
// or reversals naturally make the same source row reappear without a deletion.
const transfer=[scope('source'),scope('destination',{quantity_mg:0,free_mg:0,package_id:'p'})];
transfer[0].quantity_mg=0;transfer[0].free_mg=0;transfer[1].quantity_mg=100000;transfer[1].free_mg=100000;
assert.deepEqual(selectStocks(transfer).map(s=>s.id),['destination']);
transfer[0].quantity_mg=1000;transfer[0].free_mg=1000;
assert.equal(selectStocks(transfer).length,2);
const resting={eligible:false,label:'Resting',ready_at:'2026-11-30T10:00:00Z'};
const completeReady={eligible:true,label:'Ready'};
const beans=[
  scope('bulk',{coffee:'Test & Blend',profile:'Espresso',batch_id:'old',code:'OLDER',location:'Roastery',form:'Bulk',readiness:{brew:completeReady,dispatch:completeReady}}),
  scope('bags',{coffee:'Test & Blend',profile:'Espresso',batch_id:'old',code:'OLDER',location:'Retail wall',location_id:'wall',form:'100 g',package_id:'p',package_mg:100000,readiness:{brew:completeReady,dispatch:completeReady}}),
  scope('rest',{coffee:'Test & Blend',profile:'Espresso',batch_id:'new',code:'NEWER',location:'Roastery',form:'Bulk',roasted_at:'2026-11-02T01:00:00Z',readiness:{brew:resting,dispatch:completeReady}}),
];
const esc=v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;');
const h={heading:()=>'',btn:(label,action)=>`<button data-action="${action}">${label}</button>`,
  options:()=>'',esc,date:v=>v,grams:v=>v/1000+' g',badge:label=>label,
  empty:title=>title,localInput:v=>v||'',readyLabel:()=> 'Ready in 1d'};
const state={stocks:beans,batches:[],coffees:[],locations:[]};
let filters={use:'brew'};
let html=stockPage(state,h,filters);
const draw=()=>{html=stockPage(state,h,filters)};
assert.match(html,/Test &amp; Blend/);
assert.match(html,/300 g/);
assert.match(html,/1 ready · 1 resting/);
assert.equal((html.match(/data-stock-coffee=/g)||[]).length,1);
assert(!html.includes('OLDER'));
const tile={dataset:{stockCoffee:'c'},focus:()=>{}};
const close={addEventListener:(_,fn)=>{close.click=fn}};
globalThis.CSS={escape:x=>x};
globalThis.document={querySelectorAll:()=>[tile],querySelector:s=>s==='[data-close-stock-coffee]'?close:tile,getElementById:()=>null};
bindStockView(draw);tile.onclick();
assert.match(html,/aria-expanded="true"/);
assert.equal((html.match(/OLDER/g)||[]).length,1,'one batch heading for multiple stock scopes');
assert(html.indexOf('OLDER')<html.indexOf('NEWER'));
assert.match(html,/Ready in 1d · 2026-11-30T10:00:00Z JST/);
assert.match(html,/Retail wall/);
filters={use:'dispatch',location:'roastery'};draw();
assert.match(html,/2 ready/);
assert(!html.includes('Retail wall'));
assert(!html.includes('Ready in 1d'));
bindStockView(draw);close.click();
assert.match(html,/aria-expanded="false"/);
assert(!html.includes('OLDER'));
console.log('Stock view: empty/overfill/reserved balances, combined filters, unknown dates, pack/recount visibility and appropriate actions passed.');
