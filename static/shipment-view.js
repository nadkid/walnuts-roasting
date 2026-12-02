import {physicalPickDialog} from './picking-view.js';

export function orderShipmentPicks(order,S,h){
 const shipments=(S.fulfillments||[]).filter(f=>f.order_id===order.id).sort((a,b)=>Date.parse(a.at)-Date.parse(b.at));
 if(!shipments.length)return '';
 const {esc,date,btn,admin}=h;
 const rows=shipments.map(f=>`<li class="order-pick-row">
  <div>
   ${shipments.length===1?'<h3>Shipment stock pick</h3>':''}
   <span>${f.replacement_options?'Shopify fulfillment':'Shipped'} <time datetime="${esc(f.at)}">${esc(date(f.at,true))} JST</time></span>
  </div>
  ${f.replacement_options
    ? (f.replacement_options.length&&admin()?btn('Mark duplicate','shipment-replace',{id:f.id},'secondary'):'')
    : btn('Review pick','fulfillment',{id:f.id},'secondary')}
 </li>`).join('');
 return `<section class="order-stock-picks" aria-label="Shipment stock pick">
  ${shipments.length>1?'<h3>Shipment stock pick</h3>':''}
  ${shipments.some(f=>f.replacement_options)
   ? '<p class="order-pick-overlap">Shopify fulfillments overlap. '+(admin()
     ? 'Mark a matching record as duplicate, or check Shopify if the items differ.'
     : 'Ask a dashboard admin to review the fulfillment records.')+'</p>' : ''}
  <ul role="list">${rows}</ul>
 </section>`;
}

export function shipmentHistory(order,h){
 const records=order.shipment_reconciliations||[];
 if(!records.length)return '';
 const {esc,date,btn,admin}=h;
 return `<details class="panel"><summary>Pre-dashboard stock · ${records.length} shipment${records.length===1?'':'s'}</summary>${records.map(r=>`<div class="list-row"><div><b>Shipped ${date(r.shipment_at,true)} JST</b><small>${esc(r.reason)}<br>Recorded by ${esc(r.actor)} · ${date(r.at,true)} JST · No stock deducted</small></div>${admin()?btn('Reopen stock pick','shipment-reopen',{id:r.fulfillment_id},'small-btn'):''}</div>`).join('')}</details>`;
}

export function reopenShipmentForm(record,S,h){
 const order=S.orders.find(o=>o.id===record.order_id);
 const {esc,date,modal,notice,area,api}=h;
 return modal('Reopen shipment stock pick',
  notice(`<b>${esc(order?.number)}</b> · Shipped ${date(record.shipment_at,true)} JST<br>Return this shipment to the stock-pick reminders.`)+
  area('Reason for reopening','reason','','required maxlength="2000"'),
  (x,key)=>api('fulfillment-reconcile',{fulfillment_id:record.fulfillment_id,action:'reopen',reason:x.reason},key),
  'Reopen stock pick');
}

export function replaceShipmentForm(event,h){
 const {esc,date,modal,notice,select,options,api}=h;
 const label=f=>date(f.at,true)+' JST'+(f.recorded?' · stock already recorded':'');
 return modal('Mark duplicate fulfillment',
  notice(`Mark the <b>${esc(label(event))}</b> record as duplicate. Choose the record that represents the actual shipment.`)+
  select('Fulfillment to keep', 'kept_id', options(event.replacement_options.map(f=>[f.id,label(f)]),'',true)),
  (x,key)=>{
   if(!x.kept_id)throw Error('Choose the fulfillment to keep.');
   return api('fulfillment-replace',{fulfillment_id:event.id,kept_id:x.kept_id},key);
  },
  'Mark duplicate');
}


export function shipmentCorrections(order,h){
 const corrections=order.shipment_pick_corrections||[];
 if(!corrections.length)return '';
 const {esc,date,btn}=h;
 return `<section class="order-stock-picks" aria-label="Shipment picks to correct">
  <h3>Shipment picks to correct</h3>
  <ul role="list">${corrections.map(line=>`<li class="order-pick-row">
   <div><strong>${esc(line.title)}</strong><span>Shipped ${date(line.at,true)} JST</span></div>
   ${btn('Correct pick','shipment-correct',{id:line.fulfillment_id,line:line.line_id},'secondary')}
  </li>`).join('')}</ul>
 </section>`;
}

export async function shipmentCorrectionForm(fulfillmentId,lineId,h){
 const identity={fulfillment_id:fulfillmentId,line_id:lineId};
 const {at,previous,items}=await h.api('fulfillment-correction-options',identity);
 const originals=previous.map(p=>`${h.esc(p.coffee)} · ${h.esc(p.code)} · ${h.grams(p.quantity_mg+p.overfill_mg)}`).join('<br>');
 physicalPickDialog({
  title:'Correct posted shipment pick',
  intro:h.notice(`Shipped ${h.date(at,true)} JST<br><b>Stock to restore</b><br>${originals}<br>Enter the batches that actually shipped.`),
  items,exact:true,emptyMessage:'No matching bags or roastery / packing-area bulk remain on hand for this coffee.',
  after:h.area('Correction reason','reason','','required maxlength="2000"'),
  submit:'Confirm pick correction',
  save:(picks,key,x)=>h.api('fulfillment-correction',{
   ...identity,picks,reason:x.reason,previous_pick_ids:previous.map(p=>p.id)
  },key)
 },h);
}
