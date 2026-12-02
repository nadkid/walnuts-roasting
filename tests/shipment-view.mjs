import assert from 'node:assert/strict';
import {orderShipmentPicks,shipmentHistory,reopenShipmentForm,replaceShipmentForm} from '../static/shipment-view.js';
import {orderHealth} from '../static/status-view.js';
const esc=v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;');
let admin=true,dialog,submitted;
const h={esc,date:s=>esc(s),admin:()=>admin,btn:(label,action,data)=>`<button data-action="${action}" data-id="${esc(data.id)}">${label}</button>`,notice:s=>`<p>${s}</p>`,area:(label,name,value,attrs)=>`<label>${label}<textarea name="${name}" ${attrs}></textarea></label>`,modal:(title,body,save,label)=>{dialog={title,body,save,label}},api:(path,data,key)=>{submitted={path,data,key}}};
const f={id:'shipment',order_id:'order',at:'2026-11-03T03:00:00Z'};
const order={id:'order',number:'<order>',fulfillment:'FULFILLED',lines:[{unfulfilled:0}]},S={orders:[order],clock:'2026-11-20T03:00:00Z',fulfillments:[f]};
assert.equal(orderShipmentPicks({id:'other'},S,h),'');
let html=orderShipmentPicks(order,S,h);
assert.match(html,/<h3>Shipment stock pick<\/h3>/);
assert.match(html,/<time datetime="2026-11-03T03:00:00Z">/);
assert.match(html,/Review pick/);
assert.doesNotMatch(html,/pre-dashboard|shipment-historical/);
const later={...f,id:'later',at:'2026-11-04T03:00:00Z'};
S.fulfillments=[later,f];
html=orderShipmentPicks(order,S,h);
assert.equal((html.match(/<h3>/g)||[]).length,1);
assert.equal((html.match(/Review pick/g)||[]).length,2);
assert.ok(html.indexOf('data-id="shipment"')<html.indexOf('data-id="later"'));
S.fulfillments=[f];
const overlap={...f,replacement_options:[later]};
S.fulfillments=[overlap,{...later,replacement_options:[f]}];
assert.match(orderShipmentPicks(order,S,h),/Mark duplicate/);
assert.doesNotMatch(orderShipmentPicks(order,S,h),/Review pick/);
admin=false;
assert.match(orderShipmentPicks(order,S,h),/Ask a dashboard admin/);
assert.doesNotMatch(orderShipmentPicks(order,S,h),/Mark duplicate/);
admin=true;
replaceShipmentForm(overlap,{...h,select:(label,name,opts)=>`<label>${label}<select name="${name}">${opts}</select></label>`,options:opts=>opts.map(([value,label])=>`<option value="${value}">${label}</option>`).join('')});
assert.match(dialog.body,/Fulfillment to keep/);
assert.throws(()=>dialog.save({kept_id:''},'duplicate-choice'),/Choose the fulfillment/);
await dialog.save({kept_id:later.id},'duplicate-choice');
assert.deepEqual(submitted,{path:'fulfillment-replace',data:{fulfillment_id:f.id,kept_id:later.id},key:'duplicate-choice'});
S.fulfillments=[f];
const r={id:'record',fulfillment_id:'shipment',order_id:'order',shipment_at:f.at,at:S.clock,actor:'<admin>',reason:'<note>'};
assert.equal(shipmentHistory(order,h),'');order.shipment_reconciliations=[r];html=shipmentHistory(order,h);assert.match(html,/Pre-dashboard stock · 1 shipment/);assert.match(html,/&lt;note>/);assert.match(html,/Reopen stock pick/);assert.match(html,/No stock deducted/);
admin=false;assert.doesNotMatch(shipmentHistory(order,h),/shipment-reopen/);admin=true;
reopenShipmentForm(r,S,h);await dialog.save({reason:'Wrong shipment'},'reopen-request');assert.equal(submitted.data.fulfillment_id,'shipment');assert.equal(submitted.data.action,'reopen');assert.match(dialog.body,/required maxlength="2000"/);
assert.equal(orderHealth(order,S).tone,'yellow');S.fulfillments=[];assert.equal(orderHealth(order,S).label,'Fulfilled');S.fulfillments=[f];assert.equal(orderHealth(order,S).tone,'yellow');

const {physicalPickDialog}=await import('../static/picking-view.js');
const submitButton={}, progress=[{},{}], values=new Map();
let update, saved;
const form={
 querySelector(selector){return selector==='[type=submit]'?submitButton:progress[Number(selector.match(/"(\d+)"/)[1])]},
 checkValidity:()=>true,
 addEventListener(event,handler){if(event==='input')update=handler}
};
globalThis.document={querySelector:()=>form};
globalThis.FormData=class{constructor(){return new Map(values)}};
const source=(id,bags)=>({bags,available:100000,stock:{id,code:id,location:'Roastery',quantity_mg:100000,
 readiness:{dispatch:{eligible:true,label:'Ready'}}}});
const bulk=source('bulk',false), packed=source('packed',true);
const first={line_id:'a',index:0,title:'Test',target_mg:150000,unit_mg:100000,use:'dispatch',stocks:[{...bulk,initial:50},{...packed,initial:1}]};
const second={...first,line_id:'b',index:1,target_mg:100000,stocks:[bulk]};
values.set('picked_0','50');values.set('picked_1','1');
physicalPickDialog({title:'Pick',intro:'',items:[first,second],exact:true,submit:'Confirm',
 save:picks=>{saved=picks}}, {...h,grams:mg=>(mg/1000)+' g',badge:esc});
assert.match(dialog.body,/step="0.001" inputmode="decimal" aria-label="Grams picked from bulk/);
assert.match(dialog.body,/step="1" inputmode="numeric" aria-label="Bags picked from packed/);
assert.match(dialog.body,/name="picked_0" value="50"/);
assert.match(dialog.body,/name="picked_1" value="1"/);
values.set('picked_2','100');update();
assert.equal(submitButton.disabled,true);assert.match(progress[0].textContent,/exceeds available/);
bulk.available=150000;first.stocks[0].available=150000;update();assert.equal(submitButton.disabled,false);
await dialog.save(Object.fromEntries(values),'key');
assert.deepEqual(saved,[{line_id:'a',stock_id:'bulk',grams:50},{line_id:'a',stock_id:'packed',grams:100},{line_id:'b',stock_id:'bulk',grams:100}]);
console.log('Shipment cards, history, suggested quantities, overcommit checks and submitted picks passed.');
