import {compareStockAge} from './stock-view.js';

function previewDialog(h,{title,body,submit,read,previewPath,savePath,render,bind,saved,reset}){
 let preview,snapshot,timer,revision=0,requestSent=false;
 h.modal(title,body,
  async(_,key)=>{
   const data=read(new FormData(form));
   if(!preview||JSON.stringify(data)!==snapshot)throw Error('Refresh the picks before confirming.');
   requestSent=true;
   try{
    const response=await h.api(savePath,{...data,expected:preview},key);
    return {successMessage:saved?.(response)};
   }
   catch(error){refresh.hidden=false;throw error}
   finally{requestSent=false}
  },submit,'packing-dialog');
 const form=document.querySelector('#modal form'), output=form.querySelector('[data-pick-preview]');
 const refresh=form.querySelector('[data-refresh-picks]');
 const confirm=form.querySelector('[type=submit]');
 const update=()=>{
  const current=++revision;
  clearTimeout(timer);
  confirm.disabled=true;preview=null;
  reset?.(form);
  refresh.hidden=true;
  if(!form.checkValidity()){output.textContent='Enter a valid weight to preview your picks.';return}
  let data;
  try{data=read(new FormData(form))}
  catch(error){output.textContent=error.message;return}
  if(!data){output.textContent='Select at least one request.';return}
  output.textContent='Checking stock…';
  timer=setTimeout(async()=>{
   try{
    const plan=await h.api(previewPath,data);
    if(current!==revision||!form.isConnected||!form.closest('dialog').open)return;
    const result=render(plan,form);
    output.innerHTML=result.html;
    if(result.canConfirm){
     preview=plan;snapshot=JSON.stringify(data);
     confirm.disabled=false;
    }
   }catch(error){
    if(current===revision){output.textContent=error.message;refresh.hidden=false}
   }
  },150);
 };
 form.addEventListener('input',()=>{if(!requestSent)update()});
 refresh.onclick=()=>{if(!requestSent)update()};
 bind?.(form,update);
 update();
}

export const restUseLabels={brew:'Café brewing',dispatch:'Online dispatch',retail:'Retail sale'};

export function roastPicker({title,context,rows,footer='',attrs=''},h){
 return `<section class="packing-picker wide"${attrs}>
  <div class="packing-picker-head"><h3>${title}</h3>${context?`<small>${h.esc(context)}</small>`:''}</div>
  <div class="packing-roasts" role="group" aria-label="Roast batches">${rows||'<p>No matching coffee on hand.</p>'}</div>
  ${footer?`<div class="packing-picker-foot">${footer}</div>`:''}
 </section>`;
}

export function roastCard(s,{use,choice='',note='',amount,caption='Available',showForm=false,showCoffee=false,extra='',take=false},h){
 const {esc,grams,date,badge}=h;
 const readiness=s.readiness[use];
 const resting=readiness.label==='Resting';
 const tone=readiness.eligible?'ready':resting?'resting':'unavailable';
 const status=readiness.eligible?'Rested':resting?'Resting':readiness.label;
 const description=[showCoffee?s.coffee:'',s.roasted_at?'Roasted '+date(s.roasted_at):'',s.location,showForm?s.form:''].filter(Boolean).join(' · ');
 return `<label class="packing-roast${extra?' roast-with-amount':''}" data-rest="${tone}">${choice}
  <span class="packing-roast-main">
   <span class="packing-roast-title"><strong>${esc(s.code)}</strong>${badge(status,readiness.eligible?'green':resting?'amber':'outline')}</span>
   <small>${esc(description)}</small>
   ${resting?`<small class="packing-ready-date">Ready ${date(readiness.ready_at,true)} JST</small>`:''}
   ${note?`<small>${esc(note)}</small>`:''}
  </span>
  <span class="packing-roast-weight"><strong>${grams(amount)}</strong>
   <small>${caption} · ${grams(s.quantity_mg+(s.overfill_mg||0))} on hand</small>
   ${take?'<span class="packing-used" data-packed-weight></span>':''}
  </span>${extra}
 </label>`;
}

const previewFooter='<div class="packing-progress" data-pick-preview aria-live="polite"></div><button type="button" class="secondary" data-refresh-picks hidden>Refresh preview</button>';
const resetPicks=form=>form.querySelectorAll('[data-packed-weight]').forEach(el=>{el.textContent=''});

function allocationNote(s,line,clock){
 if(s.location_id!=='roastery')return 'Move to Roastery to allocate here';
 if(s.free_mg<line.weight_mg)return s.free_mg?'Less than one bag available':'No unreserved stock';
 const ready=s.readiness[line.use];
 if(!ready.eligible&&ready.label!=='Resting')return ready.label;
 if(!line.due_at)return 'Set an order deadline';
 const at=Math.max(Date.parse(clock),Date.parse(line.due_at));
 const policy=JSON.parse(s.policy);
 const fresh=policy.fresh_at?Date.parse(policy.fresh_at):Date.parse(s.roasted_at)+policy.fresh_days*86400000;
 if(Date.parse(ready.ready_at)>at)return 'Still resting at the deadline';
 return Number.isFinite(fresh)&&fresh<at?'Outside freshness at the deadline':'';
}

export function allocationForm(lines,S,h){
 const {esc,date,grams,field}=h;
 const single=lines.length===1;
 const manual=new Set();
 const targetWeight=single?field('Weight to reserve (g)','grams','number',lines[0].missing_mg/1000,
  'required min="0.001" step="0.001" max="'+lines[0].missing_mg/1000+'"'):'';
 const panels=lines.map(line=>{
  const candidates=S.stocks.filter(s=>s.coffee_id===line.coffee_id&&s.quantity_mg>0&&['bulk',line.package_id].includes(s.package_id))
   .sort((a,b)=>Number(b.location_id==='roastery')-Number(a.location_id==='roastery')||
    Number(a.package_id==='bulk')-Number(b.package_id==='bulk')||compareStockAge(a,b));
  const context=[restUseLabels[line.use],line.due_at?'Due '+date(line.due_at,true)+' JST':'Deadline needed'].join(' · ');
  const title=single?esc(line.title):`<label class="pick-request"><input type="checkbox" name="line" value="${esc(line.id)}" checked><span>${esc(line.number+' · '+line.title)}</span></label>`;
  const rows=candidates.map(s=>{
   const note=allocationNote(s,line,S.clock);
   return roastCard(s,{use:line.use,amount:s.free_mg,showForm:true,note,take:true,
    choice:`<input type="checkbox" name="allocation_stock" value="${esc(s.id)}" aria-label="Allocate batch ${esc(s.code)} · ${esc(s.form)} · ${esc(s.location)}"${note?' disabled':''}>`},h);
  }).join('');
  return roastPicker({title,context,rows,attrs:' data-allocation-line="'+esc(line.id)+'"',
   footer:'<div class="packing-progress" data-allocation-progress></div><button type="button" class="secondary" data-auto-allocate>Auto-fill</button>'},h);
 }).join('');
 previewDialog(h,{
  title:single?'Allocate · '+lines[0].number:'Allocate café requests',
  body:targetWeight+panels+'<div class="allocation-feedback wide">'+previewFooter+'</div>',
  submit:'Reserve stock',previewPath:'allocation-preview',savePath:'allocate-stock',
  read:form=>{
   const selected=single?[lines[0].id]:form.getAll('line');
   const targets=selected.map(line_id=>{
    const target=single?{line_id,grams:form.get('grams')}:{line_id};
    if(manual.has(line_id)){
     const panel=document.querySelector(`#modal [data-allocation-line="${CSS.escape(line_id)}"]`);
     target.stock_ids=[...panel.querySelectorAll('[name=allocation_stock]:checked')].map(el=>el.value);
    }
    return target;
   });
   return targets.length?{targets}:null;
  },
  render:(plan,form)=>{
   let requested=0,reserved=0;
   const linesById=new Map(plan.lines.map(line=>[line.id,line]));
   const picksByLine=new Map();
   for(const pick of plan.picks){
    if(!picksByLine.has(pick.line_id))picksByLine.set(pick.line_id,new Map());
    picksByLine.get(pick.line_id).set(pick.stock_id,pick.quantity_mg);
   }
   for(const panel of form.querySelectorAll('[data-allocation-line]')){
    const id=panel.dataset.allocationLine;
    const line=linesById.get(id),picks=picksByLine.get(id);
    const progress=panel.querySelector('[data-allocation-progress]');
    progress.textContent=line?grams(line.requested_mg-line.short_mg)+' of '+grams(line.requested_mg)+' covered':'Request skipped';
    if(line){requested+=line.requested_mg;reserved+=line.requested_mg-line.short_mg}
    for(const input of panel.querySelectorAll('[name=allocation_stock]')){
     const amount=picks?.get(input.value)||0;
     if(!manual.has(id))input.checked=amount>0;
     input.closest('.packing-roast').querySelector('[data-packed-weight]').textContent=amount?'Reserve '+grams(amount):'';
    }
   }
   return {canConfirm:reserved>0,html:requested>reserved?`<span>${grams(requested-reserved)} will stay unallocated.</span>`:''};
  },
  bind:(form,update)=>{
   form.addEventListener('input',event=>{
    if(event.target.name==='allocation_stock')manual.add(event.target.closest('[data-allocation-line]').dataset.allocationLine);
   },true);
   for(const button of form.querySelectorAll('[data-auto-allocate]')){
    button.onclick=()=>{manual.delete(button.closest('[data-allocation-line]').dataset.allocationLine);update()};
   }
  },
  reset:form=>{
   resetPicks(form);
   for(const output of form.querySelectorAll('[data-allocation-progress]'))output.textContent='';
  }
 });
}

function packRoast(s,{use,location,line,reserved,source},h){
 const {esc}=h;
 const atLocation=s.location_id===location.id;
 const amount=line?(reserved.get(s.id)||0):s.free_mg;
 const allowed=atLocation&&amount>0&&Object.values(s.readiness).some(r=>r.eligible||r.label==='Resting');
 const note=!atLocation?'Move to '+location.name+' to pack here':line&&!amount?'Not allocated to this order':'';
 return roastCard(s,{use,amount,caption:line?'Allocated':'Available',note,take:true,
  choice:`<input type="checkbox" name="pack_stock" value="${esc(s.id)}" aria-label="Use batch ${esc(s.code)} at ${esc(s.location)}"${allowed?'':' disabled'}${allowed&&source?.id===s.id?' checked':''}>`},h);
}

function renderPacking(plan,form,h){
 const used=new Map();
 let packed=0,mixed=0;
 for(const group of plan.groups){
  packed+=group.units;
  if(group.parts.length>1)mixed+=group.units;
  for(const part of group.parts)used.set(part.stock_id,(used.get(part.stock_id)||0)+part.quantity_mg);
 }
 const variance=plan.loss_mg+plan.overfill_mg;
 for(const row of form.querySelectorAll('.packing-roast')){
  const choice=row.querySelector('input');
  if(!choice.checked)continue;
  const amount=used.get(choice.value)||0;
  row.querySelector('[data-packed-weight]').textContent=amount?'Use '+h.grams(amount+variance):'';
 }
 const target=Math.round(Number(form.elements.namedItem('packing_grams').value)*1000);
 const selected=Math.min(target,plan.selected_mg),short=target-selected;
 const amount=h.grams(selected),goal=h.grams(target);
 const status=short?`${h.grams(short)} still needed`:plan.short_units?`Choose compatible roasts for ${plan.short_units} more ${plan.short_units===1?'bag':'bags'}`:
  `${packed} ${packed===1?'bag':'bags'} ready to pack${mixed?' · '+mixed+' mixed':''}`;
 return {canConfirm:!plan.short_units,html:`<strong>${amount} of ${goal}</strong><span>${status}</span>`};
}

export function packingForm(S,h,{source,line,use=line?.use||'brew'}){
 const {esc,grams,options,select,field,area}=h;
 const reserved=new Map();
 if(line)for(const r of S.reservations.filter(r=>r.line_id===line.id)){
  reserved.set(r.stock_id,(reserved.get(r.stock_id)||0)+r.quantity_mg);
 }
 const coffee=S.coffees.find(c=>c.id===(line?.coffee_id||source.coffee_id));
 const location=S.locations.find(loc=>loc.id===(source?.location_id||'roastery'));
 const packages=line?S.packages.filter(p=>p.id===line.package_id):S.packages;
 const size=packages[0];
 if(!size)return h.modal('Pack bags',h.notice('Add a package size in Settings before packing.'),null);

 const roasts=S.stocks.filter(s=>s.coffee_id===coffee.id&&s.package_id==='bulk'&&s.quantity_mg>0);
 roasts.sort((a,b)=>Number(b.id===source?.id)-Number(a.id===source?.id)||
  Number(b.location_id===location.id)-Number(a.location_id===location.id)||compareStockAge(a,b));
 const reservedBulk=roasts.filter(s=>s.location_id===location.id).reduce((sum,s)=>sum+(reserved.get(s.id)||0),0);
 const defaultGrams=(line?Math.max(1,Math.floor(reservedBulk/size.weight_mg)):1)*size.weight_mg/1000;
 const weightLabel=field('Total to pack (g)','packing_grams','number',defaultGrams,'required min="0.001" step="0.001"');
 const controls=`<div class="packing-controls wide">
  ${line?`<div class="packing-fixed-size"><small>Package size</small><strong>${grams(size.weight_mg)}</strong></div>`:select('Package','package_id',options(packages.map(p=>[p.id,p.name+' · '+grams(p.weight_mg)])))}
  ${weightLabel}
  ${line?'':select('Pack into','location_id',options(S.locations.map(l=>[l.id,l.name]),'packing'))}
 </div>`;
 const picker=roastPicker({title:'Select roasts',context:location.name+' · '+restUseLabels[use],footer:previewFooter,
  rows:roasts.map(s=>packRoast(s,{use,location,line,reserved,source},h)).join('')},h);
 const variance=line?'':'<details class="packing-adjustments wide"><summary>Packing adjustments</summary><div class="pack-variance">'+
  field('Packaging loss (g)','loss_g','number','0','min="0" step="0.001"')+
  field('Total overfill (g)','overfill_g','number','0','min="0" step="0.001"')+area('Packing note','reason')+'</div></details>';
 previewDialog(h,{
  title:(line?'Pack allocated coffee · ':'Pack bags · ')+coffee.name,
  body:controls+picker+variance,submit:'Confirm packing',previewPath:'packing-preview',savePath:'pack-batches',
  read:form=>{
   const selected=packages.find(p=>p.id===form.get('package_id'))||size;
   const quantity=Math.round(Number(form.get('packing_grams'))*1000);
   if(!Number.isSafeInteger(quantity)||quantity<=0||quantity%selected.weight_mg)throw Error('Enter a multiple of '+grams(selected.weight_mg)+' to pack whole bags.');
   const stock_ids=form.getAll('pack_stock');
   if(!stock_ids.length)throw Error('Select roasts to fill '+grams(quantity)+'.');
   const units=String(quantity/selected.weight_mg);
   return line?{line_id:line.id,units,stock_ids}:{
    stock_id:source.id,units,stock_ids,package_id:selected.id,location_id:form.get('location_id'),
    loss_g:form.get('loss_g'),overfill_g:form.get('overfill_g'),reason:form.get('reason')};
  },
  bind:form=>{
   const packageField=form.elements.namedItem('package_id'),weight=form.elements.namedItem('packing_grams');
   if(packageField)packageField.addEventListener('input',()=>{
    if(!weight.dataset.edited){
     weight.value=packages.find(p=>p.id===packageField.value).weight_mg/1000;
    }
   });
   weight.addEventListener('input',()=>{weight.dataset.edited='true'});
  },
  reset:resetPicks,
  render:(plan,form)=>renderPacking(plan,form,h),
  saved:result=>result.mixed_lots?.length?'Packed. Label mixed lot'+(result.mixed_lots.length>1?'s ':' ')+result.mixed_lots.join(', ')+'.':null
 });
}

export function orderStockAvailable(S,line,s,own=true){
 return s.free_mg+(own?(S.reservations||[]).filter(r=>r.line_id===line.id&&r.stock_id===s.id)
  .reduce((total,r)=>total+r.quantity_mg,0):0);
}

export function physicalPickDialog({title,intro,items,submit,save,exact=false,emptyMessage,after=''},h){
 const fields=[];
 const panels=items.map(item=>{
  const rows=item.stocks.map(({stock,available,initial=0,bags=item.bags})=>{
   const unit=bags?item.unit_mg:1000;
   const name='picked_'+fields.length;
   fields.push({name,item,stock,unit});
   const limit=Math.min(available,item.target_mg);
   const max=bags?Math.floor(limit/unit):limit/unit;
   const disabled=!max||!stock.readiness[item.use].eligible;
   const qty=bags?'Bags':'Grams';
   const input=`<span class="roast-pick-amount"><small>${qty} picked</small><input type="number" name="${name}" value="${initial}" min="0" max="${max}" step="${bags?'1':'0.001'}" inputmode="${bags?'numeric':'decimal'}" aria-label="${qty} picked from ${h.esc(stock.code)} at ${h.esc(stock.location)}"${disabled?' disabled':''}></span>`;
   return roastCard(stock,{use:item.use,amount:available,showForm:true,note:exact&&stock.reserved_mg?h.grams(stock.reserved_mg)+' reserved':'',extra:input},h);
  }).join('');
  return roastPicker({title:h.esc(item.title),context:restUseLabels[item.use],rows:rows||(emptyMessage&&'<p>'+h.esc(emptyMessage)+'</p>'),
   footer:`<div class="packing-progress" aria-live="polite" data-pick-total="${item.index}"></div>`},h);
 }).join('');

 const read=x=>fields.flatMap(({name,item,stock,unit})=>{
  const count=Number(x[name]||0);
  return count?[{line_id:item.line_id,stock_id:stock.id,grams:Math.round(count*unit)/1000}]:[];
 });
 h.modal(title,intro+panels+after,async(x,key)=>{
  await save(read(x),key,x);
 },submit,'packing-dialog');
 const form=document.querySelector('#modal form');
 const confirm=form.querySelector('[type=submit]');
 const update=()=>{
  const picks=read(Object.fromEntries(new FormData(form)));
  const amounts=new Map();
  const byStock=new Map();
  for(const pick of picks){
   const mg=Math.round(pick.grams*1000);
   byStock.set(pick.stock_id,(byStock.get(pick.stock_id)||0)+mg);
   amounts.set(pick.line_id,(amounts.get(pick.line_id)||0)+mg);
  }
  let valid=exact||picks.length>0;
  for(const item of items){
   const picked=amounts.get(item.line_id)||0;
   const progress=form.querySelector(`[data-pick-total="${item.index}"]`);
   progress.textContent=h.grams(picked)+' of '+h.grams(item.target_mg)+' picked';
   if(exact&&item.stocks.some(row=>(byStock.get(row.stock.id)||0)>row.available)){
    progress.textContent+=' · Selected across lines exceeds available stock';valid=false;
   }
   if(picked>item.target_mg||(exact&&picked!==item.target_mg))valid=false;
  }
  confirm.disabled=!valid||!form.checkValidity();
 };
 form.addEventListener('input',update);
 update();
}
