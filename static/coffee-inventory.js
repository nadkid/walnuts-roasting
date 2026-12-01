const $=id=>document.getElementById(id);
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const format=mg=>new Intl.NumberFormat('en',{maximumFractionDigits:3}).format(mg/1000)+' g';
const transfer={
 en:'This coffee needs to be transferred from the roastery to the café. Please contact your manager.',
 ja:'このコーヒーは焙煎所からカフェへの在庫移動が必要です。店長に連絡してください。'
};
const entries=new Map();
let coffees=[],csrf='',retry,busy=false;

async function request(path='',data,key){
 const response=await fetch('/api/coffee-inventory'+path,{
  ...(data?{method:'POST',body:JSON.stringify(data)}:{}),
  headers:{...(data?{'Content-Type':'application/json'}:{}),...(csrf?{'X-CSRF-Token':csrf}:{}),...(key?{'Idempotency-Key':key}:{})}
 });
 const result=await response.json();
 if(!response.ok)throw Object.assign(Error(result.error),{status:response.status,errors:result.errors});
 return result;
}

function message(en='',ja='',tone=''){
 const el=$('inventory-message');el.className='inventory-message '+tone;
 el.innerHTML=en?`<p>${esc(en)}</p>${ja?`<p lang="ja">${esc(ja)}</p>`:''}`:'';
}

function drawRows(){
 const missing=coffees.filter(c=>!entries.has(c.id));
 $('inventory-coffee').innerHTML='<option value="">Select coffee / コーヒーを選択</option>'+missing.map(c=>
  `<option value="${esc(c.id)}">${esc(c.name)} · ${esc(c.profile)}</option>`).join('');
 $('inventory-add-coffee').disabled=true;
 $('inventory-coffee').disabled=!missing.length;
 $('inventory-rows').innerHTML=[...entries].map(([id,item])=>{
  const coffee=coffees.find(c=>c.id===id);
  const blocked=!coffee?.cafe_mg;
  const issue=item.issue||(blocked?transfer:null);
  return `<section class="inventory-row${issue?' inventory-row-review':''}" data-coffee="${esc(id)}">
   <div class="inventory-row-head"><div><h2>${esc(coffee?.name||item.name)}</h2><small>${esc(coffee?.profile||item.profile)} · Café recorded ${format(coffee?.cafe_mg||0)}</small></div>
    <button type="button" class="secondary" data-remove-coffee aria-label="Remove ${esc(coffee?.name||item.name)}">Remove</button></div>
   ${blocked?'':`<label class="field">Weight (g) / 重量
    <input name="grams" type="number" inputmode="decimal" min="0" step="0.001" value="${esc(item.grams)}" aria-label="Weight in grams for ${esc(coffee.name)}"${issue?' aria-invalid="true"':''}></label>`}
   ${issue?`<div class="inventory-row-message"><p>${esc(issue.en)}</p><p lang="ja">${esc(issue.ja)}</p></div>`:''}
  </section>`;
 }).join('')||'<p class="muted">Select a coffee to start the count.</p>';
 updateSave();
}

function updateSave(){
 $('inventory-save').disabled=busy||!coffees.some(c=>c.cafe_mg&&entries.get(c.id)?.grams);
}

async function loadInventory(initial=false){
 const state=await request();
 csrf=state.csrf;coffees=state.coffees;
 if(initial)for(const c of coffees.filter(c=>c.cafe_mg>0))entries.set(c.id,{...c,grams:''});
 drawRows();
 $('inventory-access').hidden=true;
 $('inventory-loading').hidden=true;
 $('inventory-count').hidden=false;
}

function showAccess(){
 $('inventory-loading').hidden=true;
 $('inventory-count').hidden=true;
 $('inventory-access').hidden=false;
}

async function unlock(key){
 await request('/access',{key});
 await loadInventory(true);
}

$('inventory-coffee').onchange=event=>{$('inventory-add-coffee').disabled=!event.target.value};
$('inventory-add-coffee').onclick=()=>{
 const coffee=coffees.find(c=>c.id===$('inventory-coffee').value);
 if(!coffee)return;
 entries.set(coffee.id,{...coffee,grams:''});
 drawRows();
 const added=$('inventory-rows').lastElementChild;
 added?.scrollIntoView({block:'nearest'});
 added?.querySelector('input, button')?.focus();
};
$('inventory-rows').oninput=event=>{
 if(event.target.name!=='grams')return;
 const item=entries.get(event.target.closest('[data-coffee]').dataset.coffee);
 item.grams=event.target.value;
 updateSave();
};
$('inventory-rows').onclick=event=>{
 const remove=event.target.closest('[data-remove-coffee]');
 if(!remove)return;
 entries.delete(remove.closest('[data-coffee]').dataset.coffee);
 drawRows();
 $('inventory-coffee').focus();
};

$('inventory-refresh').onclick=async ()=>{
 if(busy)return;
 try{
  await loadInventory();
  for(const item of entries.values())delete item.issue;
  drawRows();
  message('Stock refreshed. Recheck your weights before saving.','在庫を更新しました。保存する前に、入力した重量を確認してください。');
 }catch(error){if(error.status===401)showAccess();message(error.message,'ページを開き直してください。','review')}
};

$('inventory-count').onsubmit=async event=>{
 event.preventDefault();
 if(busy)return;
 const counts=coffees.flatMap(c=>{
  const item=entries.get(c.id);
  return c.cafe_mg&&item?.grams?[{coffee_id:c.id,grams:item.grams,revision:c.revision}]:[];
 });
 if(!counts.length)return;
 const payload={counts};
 const signature=JSON.stringify(payload);
 if(!retry||retry.signature!==signature)retry={signature,key:crypto.randomUUID()};
 busy=true;
 const fields=$('inventory-count').querySelectorAll('input,select,button');
 fields.forEach(el=>{if(!el.disabled){el.dataset.sending='true';el.disabled=true}});
 message('Saving count…','在庫を保存中です。');
 try{
  const result=await request('/count',payload,retry.key);
  retry=null;
  for(const item of counts)entries.delete(item.coffee_id);
  message(`Saved the café count for ${result.counted} ${result.counted===1?'coffee':'coffees'}.`,
   `${result.counted}種類のコーヒーの在庫を保存しました。`,'success');
  try{await loadInventory()}
  catch{drawRows()}
 }catch(error){
  if(error.status===401)showAccess();
  if(error.errors){
   for(const [id,issue] of Object.entries(error.errors))if(entries.has(id))entries.get(id).issue=issue;
   drawRows();
   $('inventory-rows').querySelector('.inventory-row-message')?.scrollIntoView({block:'nearest'});
  }
  message(error.message,'入力内容を確認して、もう一度お試しください。','review');
 }finally{
  busy=false;
  $('inventory-count').querySelectorAll('[data-sending]').forEach(el=>{delete el.dataset.sending;el.disabled=false});
  updateSave();
 }
};

async function start(){
 const key=new URLSearchParams(location.hash.slice(1)).get('access');
 if(key)history.replaceState(null,'',location.pathname);
 try{
  if(key)await unlock(key);
  else await loadInventory(true);
 }catch(error){
  showAccess();
  if(key||error.status!==401)message(error.message,'店長に在庫入力用リンクを確認してください。','review');
 }
}
start();
