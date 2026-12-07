'use strict';
(() => {
  let catalog=[], editing=null, steps=[], routines=[];
  const val=(id)=>document.getElementById(id);
  const mk=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e};
  const btn=(text,fn)=>{const b=mk('button',text);b.type='button';b.onclick=()=>safe(fn);return b};
  const actionLabels = {
    desktop_open_app: ['Open application', 'Launch an allowed application.'],
    desktop_list_folder: ['List folder', 'List files and folders in a selected location.'],
    desktop_open_folder: ['Open folder', 'Open a folder in the file manager.'],
    desktop_write_document: ['Create document', 'Create a new document without overwriting an existing file.'],
    timer_create: ['Start timer', 'Start a timer without waiting for it to finish.']
  };
  const parameterLabels = {application:'Application',root:'Folder',path:'Path',content:'Document text',seconds:'Duration in seconds',name:'Timer name',message:'Message'};
  const actionName = a => actionLabels[a.id]?.[0] || a.id;
  const actionDescription = a => actionLabels[a.id]?.[1] || '';
  const actionFor=id=>catalog.find(a=>a.id===id);
  function reset(){
    editing=null;steps=[];val('routineForm').reset();val('routineEditTitle').textContent='New routine';
    val('routinePreviewResult').replaceChildren();renderSteps();
  }
  function formData(){const f=val('routineForm');return {
    name:f.elements.name.value.trim(),description:f.elements.description.value.trim(),
    triggers:f.elements.triggers.value.split('\n').map(s=>s.trim()).filter(Boolean),
    enabled:f.elements.enabled.checked,error_policy:f.elements.error_policy.value,
    actions:steps.map(s=>({action:s.action,params:{...s.params},delay:Number(s.delay)||0}))
  }}
  function renderSteps(){
    const container=val('routineSteps');container.replaceChildren();
    steps.forEach((step,index)=>{
      const wrap=mk('div',undefined,'row');wrap.append(mk('strong',`Action ${index+1}`));
      const select=mk('select');select.setAttribute('aria-label','Action');
      const blank=mk('option','Select an action');blank.value='';select.append(blank);
      for(const a of catalog){const option=mk('option',actionName(a));option.value=a.id;select.append(option)}
      select.value=step.action;select.onchange=()=>{step.action=select.value;step.params={};renderSteps()};wrap.append(select);
      const def=actionFor(step.action);if(def){
        wrap.append(mk('p',actionDescription(def)));const schema=def.parameters||{}, required=schema.required||[];
        for(const [key,spec] of Object.entries(schema.properties||{})){
          const label=mk('label',(parameterLabels[key]||key)+(required.includes(key)?' *':''));
          let input;if(spec.enum){input=mk('select');const empty=mk('option','Select');empty.value='';input.append(empty);for(const choice of spec.enum){let o=mk('option',String(choice));o.value=String(choice);input.append(o)}}
          else if(spec.type==='boolean'){input=mk('input');input.type='checkbox'}
          else if(key==='content'||key==='body'){input=mk('textarea')}
          else{input=mk('input');input.type=spec.type==='integer'||spec.type==='number'?'number':'text';if(spec.minimum!==undefined)input.min=spec.minimum;if(spec.maximum!==undefined)input.max=spec.maximum}
          if(input.type==='checkbox')input.checked=Boolean(step.params[key]);else input.value=step.params[key]??'';
          input.required=required.includes(key);input.oninput=()=>{if(input.type==='checkbox')step.params[key]=input.checked;else if(input.value==='')delete step.params[key];else step.params[key]=input.type==='number'?Number(input.value):input.value};
          label.append(input);wrap.append(label);
        }
      }
      const delay=mk('label','Delay before action (seconds)');const field=mk('input');field.type='number';field.min='0';field.max='300';field.step='0.1';field.value=step.delay||0;field.oninput=()=>{step.delay=Number(field.value)};delay.append(field);wrap.append(delay);
      wrap.append(btn('↑',()=>{if(index){[steps[index-1],steps[index]]=[steps[index],steps[index-1]];renderSteps()}}),btn('↓',()=>{if(index<steps.length-1){[steps[index+1],steps[index]]=[steps[index],steps[index+1]];renderSteps()}}),btn('Remove',()=>{steps.splice(index,1);renderSteps()}));container.append(wrap);
    });
  }
  function edit(r){
    editing=r.id;const f=val('routineForm');f.elements.name.value=r.name;f.elements.description.value=r.description||'';
    f.elements.triggers.value=(r.triggers||[]).join('\n');f.elements.enabled.checked=!!r.enabled;f.elements.error_policy.value=r.error_policy||'stop';
    steps=(r.actions||[]).map(s=>({action:s.action,params:{...s.params},delay:s.delay||0}));val('routineEditTitle').textContent='Edit routine';renderSteps();
  }
  async function load(){
    [catalog,routines]=await Promise.all([api('routine-actions'),api('routines')]);
    const list=val('routineList');list.replaceChildren();
    for(const routine of routines){const row=mk('div',undefined,'row');row.append(mk('strong',routine.name),mk('p',routine.enabled?'Enabled':'Disabled'),mk('p',(routine.triggers||[]).join(' · ')));
      row.append(btn('Edit',()=>edit(routine)),btn('Duplicate',async()=>{await api('routines/'+encodeURIComponent(routine.id)+'/duplicate','POST',{});await load()}),
        btn(routine.enabled?'Disable':'Enable',async()=>{await api('routines/'+encodeURIComponent(routine.id),'PUT',{...routine,enabled:!routine.enabled});await load()}),
        btn('Run',async()=>{if(!confirm('Runre la routine «'+routine.name+'" on this computer?'))return;await api('routines/'+encodeURIComponent(routine.id)+'/run','POST',{confirm:true});await history()}),
        btn('Delete',async()=>{if(!confirm('Delete routine "'+routine.name+'"?'))return;await api('routines/'+encodeURIComponent(routine.id),'DELETE',{});if(editing===routine.id)reset();await load()}));list.append(row)}
    if(!routines.length)list.append(mk('p','No routines saved.'));
    renderSteps();await history();
  }
  async function history(){const runs=await api('routine-runs');const list=val('routineRuns');list.replaceChildren();
    for(const run of runs){const row=mk('div',undefined,'row');row.append(mk('strong',run.routine_name||run.routine_id),mk('p',`${run.status} · ${run.progress}/${run.total} · ${run.started ? new Date(run.started*1000).toLocaleString('en-GB') : ''}`));
      if(['pending','running'].includes(run.status))row.append(btn('Stop',async()=>{await api('routine-runs/'+encodeURIComponent(run.id)+'/cancel','POST',{});await history()}));list.append(row)}
    if(!runs.length)list.append(mk('p','No runs yet.'));
  }
  val('routineNew').onclick=reset;val('routineReset').onclick=reset;
  val('routineAddStep').onclick=()=>{steps.push({action:'',params:{},delay:0});renderSteps()};
  val('routinePreview').onclick=()=>{const d=formData(),box=val('routinePreviewResult');box.replaceChildren(mk('strong','Preview only'),mk('p',d.name));for(const s of d.actions)box.append(mk('p',`${(actionFor(s.action) ? actionName(actionFor(s.action)) : 'Select an action')} · delay ${s.delay} s · ${JSON.stringify(s.params)}`))};
  val('routineForm').onsubmit=e=>{e.preventDefault();safe(async()=>{const d=formData();if(!d.actions.length||d.actions.some(s=>!s.action))throw Error('Add at least one valid action.');await api('routines'+(editing?'/'+encodeURIComponent(editing):''),editing?'PUT':'POST',d);reset();await load()})};
  window.refreshRoutines=load;window.refreshRoutineRuns=history;
})();
