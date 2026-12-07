'use strict';
const $=id=>document.getElementById(id); let zone='Europe/Rome',selected,month,items=[],editing=null,baseline={},refreshVersion=0,retry=null;
const el=(tag,text,cls)=>{let e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e};
const button=(text,fn)=>{const e=el('button',text);e.type='button';e.onclick=()=>safe(fn);return e};
async function api(path,method='GET',body={}){const r=await fetch('/api/'+path,method==='GET'?{}:{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const d=await r.json();if(!r.ok)throw Error(typeof d.detail==='string'?d.detail:'Invalid request');return d}
async function safe(fn){try{$('error').textContent='';await fn()}catch(e){$('error').textContent=e.message}}
function local(iso){if(!iso)return '';const parts=new Intl.DateTimeFormat('sv-SE',{timeZone:zone,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(iso));return parts.replace(' ','T')}
function today(){return local(new Date().toISOString()).slice(0,10)}
function dateKey(d){return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`}
function parseDay(k){return new Date(k+'T12:00:00')}
function shift(d,n){let x=new Date(d);x.setDate(x.getDate()+n);return x}
function monthStart(){return new Date(month.getFullYear(),month.getMonth(),1,12)}
function bounds(){const first=monthStart(),a=shift(first,-((first.getDay()+6)%7));return [a,shift(a,42)]}
function forDay(k){return items.filter(x=>local(x.start).slice(0,10)<=k&&(local(x.start).slice(0,10)===k||(x.end&&local(x.end)>k+'T00:00')))}
function describeRule(rule){
  const fields=Object.fromEntries(rule.split(';').map(part=>part.split('=')));
  const frequency={DAILY:'days',WEEKLY:'weeks',MONTHLY:'months',YEARLY:'years'}[fields.FREQ];
  const days={MO:'Mon',TU:'Tue',WE:'Wed',TH:'Thu',FR:'Fri',SA:'Sat',SU:'Sun'};
  const untilISO=fields.UNTIL?.replace(/^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z$/,'$1-$2-$3T$4:$5:$6Z');
  const until=untilISO&&local(untilISO).slice(0,10).split('-').reverse().join('/');
  return ['Every '+(fields.INTERVAL||'1')+' '+frequency,
    fields.BYDAY?.split(',').map(x=>days[x]||x).join(', '),
    fields.COUNT&&fields.COUNT+' occurrences',until&&'until '+until].filter(Boolean).join(' · ');
}
function render(){
  const [a]=bounds();
  $('month').textContent=month.toLocaleDateString('en-GB',{month:'long',year:'numeric'});
  $('grid').replaceChildren();
  for(let i=0;i<42;i++){
    const d=shift(a,i),k=dateKey(d),b=button('',()=>{selected=k;reset();render()});
    b.className='day'+(d.getMonth()!==month.getMonth()?' out':'')+(k===selected?' selected':'')+(k===today()?' current':'');
    b.append(el('strong',d.getDate()));
    const all=forDay(k);
    for(const x of all.slice(0,3))b.append(el('span',local(x.start).slice(11)+' '+x.title,'chip '+x.kind));
    if(all.length>3)b.append(el('span','+'+(all.length-3)));
    $('grid').append(b);
  }
  $('selected').textContent=parseDay(selected).toLocaleDateString('en-GB',{weekday:'long',day:'numeric',month:'long'});
  const list=$('dayItems');list.replaceChildren();
  for(const x of forDay(selected)){
    const row=el('div',undefined,'row');
    row.append(el('strong',x.title),el('p',local(x.start).replace('T',' ')+' · '+(x.kind==='event'?'Event':'Reminder')));
    if(x.rrule){
      const rule=el('p',describeRule(x.rrule)+(x.exception?' · Edited occurrence':''));
      rule.title=x.rrule;
      row.append(rule,button('Exceptions',()=>showExceptions(x.series_id)));
    }
    row.append(button('Edit',()=>edit(x)),button(x.rrule?'Delete occurrence':'Delete',()=>remove(x,'single')));
    if(x.rrule)row.append(button('Delete this and future',()=>remove(x,'future')),button('Delete series',()=>remove(x,'series')));
    list.append(row);
  }
  if(!list.children.length)list.append(el('p','No events.'));
}
async function refresh(){
  const [a,b]=bounds(),version=++refreshVersion;
  const result=await api('items?'+new URLSearchParams({start:dateKey(a)+'T00:00',end:dateKey(b)+'T00:00'}));
  if(version===refreshVersion){items=result;render()}
}
function fields(){return Object.fromEntries(new FormData($('eventForm')))}
function reset(){
  editing=null;baseline={};retry=null;
  $('eventForm').reset();
  $('eventForm').elements.start.value=selected+'T09:00';
  $('scopeRow').hidden=true;
  $('recurrenceFields').hidden=false;
  resetQuick();
  $('exceptionsPanel').hidden=true;
  $('editTitle').textContent='New event';
}
function fill(x,scope){
  const form=$('eventForm');
  for(const k of ['kind','title','notes','rrule','notify_minutes'])form.elements[k].value=x[k]??'';
  for(const k of ['start','end','notify'])form.elements[k].value=local(x[k]);
  resetQuick();
  $('recurrenceFields').hidden=Boolean(x.rrule&&scope==='single');
  $('scopeRow').hidden=!x.rrule;
  $('editTitle').textContent=x.rrule?'Edit recurrence':'Edit event';
  baseline=fields();
}
function edit(x){
  editing=x;retry=null;$('editScope').value='single';
  fill(x,'single');
}
$('editScope').onchange=()=>safe(async()=>{
  if(!editing)return;
  const scope=$('editScope').value;
  const item=scope==='series'?await api('items/'+encodeURIComponent(editing.series_id)):editing;
  if(scope===$('editScope').value)fill(item,scope);
});
function resetQuick(){
  $('repeatPreset').value='';
  $('repeatInterval').value='1';
  $('repeatCount').value='';
  $('repeatUntil').value='';
  for(const day of $('repeatDays').options)day.selected=false;
  $('repeatQuick').hidden=true;
}
function buildRule(){
  const frequency=$('repeatPreset').value;
  $('repeatQuick').hidden=!frequency;
  $('repeatDaysRow').hidden=frequency!=='WEEKLY';
  if(!frequency)return;
  const rule=['FREQ='+frequency];
  const interval=$('repeatInterval').value;
  if(interval&&interval!=='1')rule.push('INTERVAL='+interval);
  const days=Array.from($('repeatDays').selectedOptions,day=>day.value);
  if(frequency==='WEEKLY'&&days.length)rule.push('BYDAY='+days.join(','));
  if($('repeatUntil').value)rule.push('UNTIL='+$('repeatUntil').value.replaceAll('-',''));
  if($('repeatCount').value)rule.push('COUNT='+$('repeatCount').value);
  $('eventForm').elements.rrule.value=rule.join(';');
}
$('repeatPreset').onchange=buildRule;
$('repeatInterval').oninput=buildRule;
$('repeatDays').onchange=buildRule;
$('repeatUntil').oninput=()=>{if($('repeatUntil').value)$('repeatCount').value='';buildRule()};
$('repeatCount').oninput=()=>{if($('repeatCount').value)$('repeatUntil').value='';buildRule()};
async function showExceptions(id){
  const data=await api('items/'+encodeURIComponent(id)+'/exceptions');
  const container=$('exceptions');container.replaceChildren();
  for(const change of data){
    const original=local(change.occurrence).replace('T',' ');
    const text=change.cancelled?'cancelled':('edited: '+local(change.replacement.start).replace('T',' ')+' · '+change.replacement.title);
    container.append(el('p',original+' · '+text));
  }
  if(!data.length)container.append(el('p','No exceptions recorded.'));
  $('exceptionsPanel').hidden=false;
}
async function remove(item,scope){
  const labels={single:'this event',future:'this and future occurrences',series:'the entire series'};
  if(!confirm('Delete '+labels[scope]+' of +item.title+?'))return;
  const id=scope==='series'?item.series_id:item.id;
  await api('items/'+encodeURIComponent(id),'DELETE',{scope,confirm:true,operation_key:crypto.randomUUID()});
  reset();$('agendaResult').textContent='Deleted.';await refresh();
}
async function save(){
  const values=fields(),scope=editing&&editing.rrule?$('editScope').value:'single';
  const data=editing?Object.fromEntries(Object.entries(values).filter(([key,val])=>baseline[key]!==val)):values;
  if(data.notify_minutes!==undefined)data.notify_minutes=data.notify_minutes===''?null:Number(data.notify_minutes);
  if(editing&&scope==='single'&&editing.rrule)delete data.rrule;
  if(editing&&!Object.keys(data).length)return;
  if(scope!=='single'&&!confirm(scope==='series'?'Modificare the entire series?':'Modificare this and future occurrences?'))return;
  if(editing){data.scope=scope;data.confirm=scope!=='single'}
  const id=editing&&(scope==='series'?editing.series_id:editing.id);
  const method=editing?'PUT':'POST';
  const fingerprint=JSON.stringify([id,method,data]);
  if(retry?.fingerprint!==fingerprint)retry={fingerprint,key:crypto.randomUUID()};
  data.operation_key=retry.key;
  const result=await api('items'+(id?'/'+encodeURIComponent(id):''),method,data);
  selected=local(result.start).slice(0,10);
  month=parseDay(selected);reset();
  $('agendaResult').textContent=result.conflicts?.length
    ?'Saved. Conflicts: '+result.conflicts.map(x=>x.title).join(', ')
    :'Event saved.';
  if(result.exceptions_removed)$('agendaResult').textContent+=' Exceptions removed: '+result.exceptions_removed+'.';
  await refresh();
}
async function notifications(){const data=await api('notifications');$('notifications').replaceChildren();for(const n of data){const r=el('div',undefined,'row');r.append(el('span',n.text+' · '+local(n.created).replace('T',' ')),button('Dismiss',async()=>{await api('notifications/'+n.id+'/dismiss','POST');await notifications()}));$('notifications').append(r)}if(!data.length)$('notifications').append(el('p','No pending notifications.'))}
async function searchMail(){const q=$('searchForm').elements.q.value;const data=await api('mail?'+new URLSearchParams({q}));$('messages').replaceChildren();for(const m of data){const r=el('div',undefined,'row');r.append(el('strong',m.subject||'(No subject)'),el('p',m.from+' · '+m.date),button('Read',async()=>{const d=await api('mail/'+encodeURIComponent(m.id));$('message').replaceChildren(el('h2',d.subject),el('p',d.from),el('p',d.body,'body'))}));$('messages').append(r)}if(!data.length)$('messages').append(el('p','No messages found.'))}
async function drafts(){const data=await api('drafts');$('drafts').replaceChildren();for(const d of data){const r=el('div',undefined,'row');r.append(el('strong',d.subject),el('p',d.recipient+' · '+d.status),el('p',d.body,'body'));if(d.status==='pending'){let b=button('Confirm and send',async()=>{if(!confirm('Send this draft to '+d.recipient+'?'))return;b.disabled=true;try{await api('drafts/'+d.id+'/send','POST',{confirm:true})}finally{await drafts()}});r.append(b)}$('drafts').append(r)}}
function show(){
 if(!location.hash)location.hash='home';
 const screen=location.hash.slice(1).split('/')[0];
 document.body.dataset.screen=screen;
 const tabs={home:'homeTab',timers:'timerTab',calendar:'calendarTab',mail:'mailTab',
             routines:'routinesTab',clipboard:'clipboardTab',finance:'financeTab'};
 for(const [name,id] of Object.entries(tabs)){
  if(name===screen)$(id).setAttribute('aria-current','page');
  else $(id).removeAttribute('aria-current');
 }
 $('neoHome').hidden=screen!=='home';
 $('calendar').hidden=screen!=='calendar';
 $('mail').hidden=screen!=='mail';
 $('routines').hidden=screen!=='routines';
 $('timersPanel').hidden=screen!=='timers';
 $('clipboardPanel').hidden=screen!=='clipboard';
 $('financePanel').hidden=screen!=='finance';
 if(screen==='finance'&&window.refreshFinance)window.refreshFinance();
 else window.hideFinance?.();
 if(screen!=='home')window.hideHome?.();
 if(screen==='home'&&window.refreshHome)safe(window.refreshHome);
 else if(screen==='routines')safe(window.refreshRoutines);
 else if(screen==='mail')safe(drafts);
 else if(screen==='calendar')safe(refresh);
 else if(screen==='clipboard'&&window.refreshClipboard)safe(window.refreshClipboard);
}
$('homeTab').onclick=()=>{location.hash='home'};$('routinesTab').onclick=()=>{location.hash='routines'};$('calendarTab').onclick=()=>{location.hash='calendar'};$('mailTab').onclick=()=>{location.hash='mail'};$('clipboardTab').onclick=()=>{location.hash='clipboard'};$('financeTab').onclick=()=>{location.hash='finance'};window.addEventListener('hashchange',show);
$('prev').onclick=()=>safe(async()=>{month=new Date(month.getFullYear(),month.getMonth()-1,1,12);selected=dateKey(month);reset();await refresh()});$('next').onclick=()=>safe(async()=>{month=new Date(month.getFullYear(),month.getMonth()+1,1,12);selected=dateKey(month);reset();await refresh()});$('today').onclick=()=>safe(async()=>{selected=today();month=parseDay(selected);reset();await refresh()});$('clearEvent').onclick=reset;
$('eventForm').onsubmit=e=>{e.preventDefault();safe(save)};$('searchForm').onsubmit=e=>{e.preventDefault();safe(searchMail)};$('draftForm').onsubmit=e=>{e.preventDefault();safe(async()=>{await api('drafts','POST',Object.fromEntries(new FormData(e.target)));e.target.reset();await drafts()})};
safe(async()=>{const c=await api('config');if(Number.isInteger(c.render_port)&&c.render_port>0&&c.render_port<=65535){const u=new URL(location.href);u.port=String(c.render_port);u.pathname='/';u.search='';u.hash='';$('renderLink').href=u.href}$('financeTab').hidden=!c.finance_enabled;zone=c.timezone;$('status').textContent='Local database · '+zone;$('mailStatus').textContent=c.gmail_configured?'OAuth account configured. Search your messages.':'Authorize Gmail in the terminal: python -m productivity.gmail';selected=today();month=parseDay(selected);for(const w of ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'])$('week').append(el('div',w));reset();show();await notifications();setInterval(()=>{if(!$('calendar').hidden){safe(refresh);safe(notifications)}else if(!$('mail').hidden)safe(drafts);else if(!$('routines').hidden)safe(window.refreshRoutineRuns)},5000)});
