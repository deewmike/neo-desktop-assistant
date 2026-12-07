'use strict';
(() => {
 let timers=[], refreshed=0;
 const byId=id=>document.getElementById(id);
 const node=(tag,text)=>{const e=document.createElement(tag);e.textContent=text;return e};
 const action=(label,fn)=>{const e=node('button',label);e.type='button';e.onclick=()=>safe(fn);return e};
 function draw(){
  if(document.hidden||byId('timersPanel').hidden)return;
  const box=byId('timersList');box.replaceChildren();
  for(const t of timers){
   const remaining=Math.max(0,t.remaining-(t.status==='running'?(performance.now()-refreshed)/1000:0));
   const row=document.createElement('div');row.className='row';
   row.append(node('strong',t.name),node('p',t.status==='expired'?'Expired':`${Math.floor(remaining/60)}:${String(Math.floor(remaining%60)).padStart(2,'0')} · ${t.status==='paused'?'paused':'running'}`));
   const bar=document.createElement('progress');bar.max=t.duration||1;bar.value=Math.min(bar.max,remaining);row.append(bar);
   const change=async(op,seconds=0)=>{await api('timers/'+encodeURIComponent(t.id)+'/'+op,'POST',{seconds});await load()};
   if(t.status==='running')row.append(action('Pause',()=>change('pause')));
   if(t.status==='paused')row.append(action('Resume',()=>change('resume')));
   if(t.status==='running'||t.status==='paused')row.append(action('+5 minutes',()=>change('add',300)));
   if(t.status==='running'||t.status==='paused')row.append(action('Link routine',async()=>{
    const list=await api('routines');const enabled=list.filter(r=>r.enabled);
    if(!enabled.length)throw Error('No enabled routines available.');
    const names=enabled.map((r,i)=>`${i+1}: ${r.name}`).join('\n');
    const selected=prompt('Choose the number of the routine to run when the timer expires:\n'+names);
    if(selected===null)return;const index=Number(selected)-1;if(!Number.isInteger(index)||index<0||index>=enabled.length)throw Error('Invalid number.');
    const routine=enabled[index];if(!confirm(`Run routine "${routine.name}" when timer "${t.name}" expires?`))return;
    await api('timers/'+encodeURIComponent(t.id)+'/association','POST',{confirm:true,binding:{type:'routine',id:routine.id}});await load();
   }));
   if(t.status==='expired')row.append(action('Snooze 5 minutes',()=>change('snooze',300)));
   row.append(action('Delete',()=>change('delete')));box.append(row);
  }
  if(!timers.length)box.append(node('p','No timers.'));
 }
 async function load(){
  if(document.hidden)return;
  timers=await api('timers');refreshed=performance.now();
  byId('timerIndicator').hidden=!timers.some(t=>t.status==='running'||t.status==='paused');
  draw();
 }
 byId('timerForm').onsubmit=e=>{e.preventDefault();safe(async()=>{let f=e.target;await api('timers','POST',{seconds:Number(f.elements.minutes.value)*60,name:f.elements.name.value,message:f.elements.message.value});f.reset();await load()})};
 byId('timerTab').onclick=()=>{location.hash='timers'};
 const refreshOnView=()=>{
  if(!document.hidden){draw();safe(load)}
 };
 window.addEventListener('hashchange',()=>{if(!byId('timersPanel').hidden)refreshOnView()});
 document.addEventListener('visibilitychange',refreshOnView);
 safe(load);setInterval(draw,1000);setInterval(()=>safe(load),5000);
})();
