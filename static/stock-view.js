export const hasStock=s=>(s.quantity_mg||0)+(s.overfill_mg||0)>0;
let expandedStockCoffee=null;

export function bindStockView(draw){
  document.querySelectorAll('[data-stock-coffee]').forEach(button=>button.onclick=()=>{
    const id=button.dataset.stockCoffee;
    expandedStockCoffee=expandedStockCoffee===id?null:id;
    draw();
    document.querySelector(`[data-stock-coffee="${CSS.escape(id)}"]`)?.focus({preventScroll:true});
    document.getElementById('stock-coffee-detail')?.scrollIntoView({block:'nearest'});
  });
  document.querySelector('[data-close-stock-coffee]')?.addEventListener('click',()=>{
    const id=expandedStockCoffee;
    expandedStockCoffee=null;
    draw();
    document.querySelector(`[data-stock-coffee="${CSS.escape(id)}"]`)?.focus();
  });
}

export function compareStockAge(a,b){
  // Unknown roast dates remain visible but never jump ahead of dated batches.
  return (a.roasted_at||'9999').localeCompare(b.roasted_at||'9999')||String(a.code||'').localeCompare(String(b.code||''))||String(a.id).localeCompare(String(b.id));
}
export function selectStocks(stocks,f={},localInput=s=>s?s.slice(0,10):''){
  return stocks.filter(s=>(f.balance==='all'||hasStock(s))&&
    (!f.coffee||s.coffee_id===f.coffee)&&(!f.location||s.location_id===f.location)&&
    (!f.form||(f.form==='bulk'?s.package_id==='bulk':s.package_id!=='bulk'))&&
    (!f.reservation||(f.reservation==='reserved'?s.reserved_mg>0:s.free_mg>0))&&
    (!f.readiness||(f.readiness==='ready'?s.readiness[f.use||'brew'].eligible:!s.readiness[f.use||'brew'].eligible))&&
    (!f.date||localInput(s.roasted_at).slice(0,10)===f.date)).sort(compareStockAge);
}
export function stockActions(s,batch={},admin=false){
  const actions=[];
  if(s.free_mg>0){
    actions.push(['transfer','Transfer']);
    actions.push(s.package_id==='bulk'?['pack','Pack bags']:['unpack','Open bags into bulk']);
    if(s.package_id==='bulk'&&s.readiness.brew.eligible)actions.push(['consume','Café consumption']);
    if(s.package_id!=='bulk'&&s.readiness.retail.eligible)actions.push(['sale','Retail sale']);
    actions.push(['waste','Waste / samples']);
    if(s.roasted_at&&!s.held&&!s.archived)actions.push(['reserve','Reserve to demand']);
  }
  actions.push(['count','Count remaining']);
  if(batch.history_only&&!batch.stock_only&&!batch.mixed_sources?.length)actions.push(['opening','Historical opening count']);
  if(admin&&s.held)actions.push(['return','Confirmed physical return']);
  return actions;
}

function stockTotals(scopes){
  return scopes.reduce((totals,s)=>({
    onHand:totals.onHand+s.quantity_mg+(s.overfill_mg||0),
    reserved:totals.reserved+s.reserved_mg,
    free:totals.free+s.free_mg,
  }),{onHand:0,reserved:0,free:0});
}

function stockCoffees(scopes){
  const groups=new Map();
  for(const s of scopes){
    if(!groups.has(s.coffee_id))groups.set(s.coffee_id,{id:s.coffee_id,name:s.coffee,profile:s.profile,scopes:[],batches:new Map()});
    const coffee=groups.get(s.coffee_id);
    coffee.scopes.push(s);
    if(!coffee.batches.has(s.batch_id))coffee.batches.set(s.batch_id,[]);
    coffee.batches.get(s.batch_id).push(s);
  }
  return [...groups.values()].sort((a,b)=>a.name.localeCompare(b.name)||a.profile.localeCompare(b.profile));
}

function stockDetail(coffee,batches,use,h){
  const {esc,date,grams,badge,btn,readyLabel}=h;
  return `<section id="stock-coffee-detail" class="coffee-roast-detail stock-coffee-detail" aria-label="${esc(coffee.name+' '+coffee.profile+' batch details')}">
    <div class="coffee-roast-detail-heading"><div><h3>${esc(coffee.name)} <span>${esc(coffee.profile)}</span></h3><p>Oldest roast first</p></div><button type="button" class="icon-btn" data-close-stock-coffee aria-label="Close batch details">×</button></div>
    ${[...coffee.batches.values()].map(scopes=>{
      const s=scopes[0],r=s.readiness[use];
      return `<article class="stock-batch"><header class="stock-batch-heading">
        <div><button type="button" class="coffee-order-link" data-action="batch-detail" data-id="${esc(s.batch_id)}">${esc(s.code)}</button>${batches.get(s.batch_id)?.mixed_sources?.length?badge('Mixed lot','outline'):batches.get(s.batch_id)?.stock_only?badge('Stock adjustment','outline'):''}
        <small>${s.roasted_at?'Roasted '+date(s.roasted_at,true)+' JST':'Roast date unknown'}</small></div>
        <div class="stock-batch-readiness">${badge(r.label,r.eligible?'green':s.held?'red':'amber')}${r.label==='Resting'?'<small>'+readyLabel(r)+' · '+date(r.ready_at,true)+' JST</small>':''}</div></header>
        ${scopes.map(scope=>`<div class="stock-batch-scope">
          <div><b>${esc(scope.location)}</b><small>${esc(scope.form)}${scope.package_mg?' · '+scope.quantity_mg/scope.package_mg+' bags':''}</small></div>
          <div><small>On hand</small><b>${grams(scope.quantity_mg+(scope.overfill_mg||0))}</b>${scope.overfill_mg?'<small>Includes '+grams(scope.overfill_mg)+' overfill</small>':''}</div>
          <div><small>Reserved</small><b>${grams(scope.reserved_mg)}</b></div>
          <div><small>Free</small><b>${grams(scope.free_mg)}</b></div>
          ${btn('Actions','stock-action',{id:scope.id},'small-btn')}
        </div>`).join('')}
      </article>`;
    }).join('')}
  </section>`;
}

function stockTile(coffee,batches,use,h){
  const {esc,grams}=h;
  const active=coffee.id===expandedStockCoffee;
  const totals=stockTotals(coffee.scopes);
  const statuses=[...coffee.batches.values()].filter(scopes=>scopes.some(hasStock)).map(scopes=>scopes[0].readiness[use]);
  const ready=statuses.filter(r=>r.eligible).length;
  const resting=statuses.filter(r=>r.label==='Resting').length;
  const review=statuses.length-ready-resting;
  const state=[ready&&`${ready} ready`,resting&&`${resting} resting`,review&&`${review} to review`].filter(Boolean).join(' · ')||'Empty';
  const tone=review&&!ready&&!resting?'red':resting||review||!ready?'yellow':'green';
  const count=coffee.batches.size;
  return `<button type="button" class="coffee-roast-tile ${active?'is-expanded':''}" data-stock-coffee="${esc(coffee.id)}" aria-expanded="${active}" ${active?'aria-controls="stock-coffee-detail"':''}>
    <span class="coffee-roast-tile-header status-${tone}"><span class="coffee-roast-name">${esc(coffee.name)}<small>${esc(coffee.profile)}</small></span><span class="coffee-roast-state">${esc(state)}</span></span>
    <span class="coffee-roast-tile-body"><span class="coffee-roast-weight">${grams(totals.onHand)}</span><span class="coffee-roast-weight-label">on hand</span>
    <span class="coffee-roast-deadline">${grams(totals.free)} free · ${grams(totals.reserved)} reserved</span>
    <span class="coffee-roast-tile-footer"><span>${count} ${count===1?'batch':'batches'}</span><span>${active?'Hide':'View'} batches <span class="coffee-roast-chevron" aria-hidden="true">${active?'−':'+'}</span></span></span></span>
  </button>${active?stockDetail(coffee,batches,use,h):''}`;
}

export function stockPage(S,h,f){
  const {heading,btn,options,esc,grams,empty,localInput}=h;
  const ss=selectStocks(S.stocks,f,localInput),emptyCount=selectStocks(S.stocks,{...f,balance:'all'},localInput).filter(s=>!hasStock(s)).length;
  const coffees=stockCoffees(ss),use=f.use||'brew';
  const batches=new Map(S.batches.map(b=>[b.id,b]));
  return heading('BATCH BY BATCH','Stock you can account for.','Open a coffee to see its batches, stock balances and resting status.',btn('Count stock','count-stock-page')+btn('+ Add roasted stock','add-roasted-stock')+btn('+ Record a roast','new-batch',{},'primary'))+
  `<section class="panel"><div class="filters"><label>Balances<select data-filter="balance">${options([['on-hand','On hand only'],['all','Show empty too']],f.balance||'on-hand')}</select></label><label>Readiness for<select data-filter="use">${options([['brew','Café brewing'],['dispatch','Online dispatch'],['retail','Retail sale']],f.use)}</select></label><label>Coffee<select data-filter="coffee">${options([['','All coffees'],...S.coffees.map(c=>[c.id,c.name])],f.coffee)}</select></label><label>Location<select data-filter="location">${options([['','All locations'],...S.locations.map(l=>[l.id,l.name])],f.location)}</select></label><label>Form<select data-filter="form">${options([['','All forms'],['bulk','Bulk'],['bags','Packaged']],f.form)}</select></label><label>Allocation<select data-filter="reservation">${options([['','All stock'],['reserved','Reserved'],['free','Free available']],f.reservation)}</select></label><label>Readiness<select data-filter="readiness">${options([['','Any readiness'],['ready','Ready'],['other','Resting / held / exception']],f.readiness)}</select></label><label>Roast date<input type="date" data-filter="date" value="${esc(f.date)}"></label>${btn('Clear filters','clear-stock-filters',{},'small-btn')}</div>
  ${coffees.length?`<div class="coffee-roast-grid stock-coffee-grid">${coffees.map(c=>stockTile(c,batches,use,h)).join('')}</div>`:empty('No matching stock','Add roasted stock, record a roast, or change the filters. Empty balances are available under “Show empty too”.')}
  <div class="table-foot">${coffees.length} ${coffees.length===1?'coffee':'coffees'} · ${grams(stockTotals(ss).onHand)} on hand · ${f.balance==='all'?'Empty balances included':emptyCount+' empty '+(emptyCount===1?'balance':'balances')+' hidden'}</div></section>`;
}

export function addRoastedStockForm(S,h){
  const {modal,notice,select,field,area,options,esc,grams,date,localInput,iso,api}=h;
  if(!S.coffees.some(c=>!c.archived))return modal('Set up coffees first',notice('Add your coffee profiles and rest policies in Settings before adding roasted stock.'),null);
  const batches=S.batches.filter(b=>!b.archived&&!b.mixed_sources?.length);
  const batchOptions=[['','New / unrecorded batch'],...batches.map(b=>[b.id,`${b.code} · ${b.coffee} · ${date(b.roasted_at)} · ${grams(b.remaining_mg)} on hand`])];
  modal('Add roasted stock',notice('Record coffee that is already roasted. This adds to roasted inventory without recording production or deducting green beans. For a recount of stock already listed, use Count stock and enter its actual total instead.')+
    select('Batch','batch_id',options(batchOptions))+'<div class="stock-add-fields wide" id="stock-add-batch"></div>'+
    select('Location','location_id',options(S.locations.map(l=>[l.id,l.name]),'roastery'))+
    select('Stock form','package_id',options([['bulk','Bulk'],...S.packages.map(p=>[p.id,p.name+' · '+grams(p.weight_mg)])],'bulk'))+
    '<div class="stock-add-fields wide" id="stock-add-quantity"></div>'+area('Reason for adding stock (required)','reason','','required'),async(d,key)=>{
      const quantity=d.package_id==='bulk'?{grams:d.grams}:{units:d.units,overfill_g:d.overfill_g||0};
      const identity=d.batch_id?{batch_id:d.batch_id}:{coffee_id:d.coffee_id,code:d.code,roasted_at:iso(d.roasted_at)};
      await api('roasted-stock',{...identity,...quantity,location_id:d.location_id,package_id:d.package_id,reason:d.reason},key);
    },'Add to roasted stock');
  const dialog=document.querySelector('#modal'),batch=dialog.querySelector('[name=batch_id]'),form=dialog.querySelector('[name=package_id]');
  function renderBatch(){
    const b=batches.find(b=>b.id===batch.value);
    dialog.querySelector('#stock-add-batch').innerHTML=b?notice(`<b>${esc(b.coffee)} · ${esc(b.profile)}</b><br>Roasted ${b.roasted_at?date(b.roasted_at,true)+' JST':'date unknown'}. This keeps the existing batch’s rest rules${b.held?' and quality hold':''}.`):
      select('Coffee / profile','coffee_id',options(S.coffees.filter(c=>!c.archived).map(c=>[c.id,c.name+' · '+c.profile])))+
      field('Original roast date (JST, if known)','roasted_at','datetime-local','','max="'+localInput(S.clock)+'"')+
      field('Batch code (optional)','code')+notice('Leave the roast date blank if unknown. This stock will remain unavailable for brewing or dispatch until an administrator sets the date in the batch details.');
  }
  function renderQuantity(){
    dialog.querySelector('#stock-add-quantity').innerHTML=form.value==='bulk'?field('Additional roasted coffee found (g)','grams','number','','required min="0.001" step="0.001"'):
      field('Additional whole bags found','units','number','','required min="1" step="1"')+field('Total measured overfill in these bags (g, optional)','overfill_g','number','','min="0" step="0.001"');
  }
  batch.onchange=renderBatch;form.onchange=renderQuantity;renderBatch();renderQuantity();
}
