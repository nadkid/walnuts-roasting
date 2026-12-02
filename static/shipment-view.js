export function orderShipmentPicks(order,S,h){
 const shipments=(S.fulfillments||[]).filter(f=>f.order_id===order.id).sort((a,b)=>Date.parse(a.at)-Date.parse(b.at));
 if(!shipments.length)return '';
 const {esc,date,btn}=h;
 const rows=shipments.map(f=>`<li class="order-pick-row">
  <div>
   ${shipments.length===1?'<h3>Shipment stock pick</h3>':''}
   <span>Shipped <time datetime="${esc(f.at)}">${esc(date(f.at,true))} JST</time></span>
  </div>
  ${btn('Review pick','fulfillment',{id:f.id},'secondary')}
 </li>`).join('');
 return `<section class="order-stock-picks" aria-label="Shipment stock pick">
  ${shipments.length>1?'<h3>Shipment stock pick</h3>':''}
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
