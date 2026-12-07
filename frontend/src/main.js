import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import '../../productivity/web/design-system.css';
import './style.css';
const $=id=>document.getElementById(id), view=$('viewport');
let generation=0, cleanup=()=>{}, reset=()=>{}, latest=null, reconnect;
const status=s=>$('status').textContent=s;
function dispose(root){root.traverse(o=>{if(o.geometry)o.geometry.dispose();if(o.material){for(const m of (Array.isArray(o.material)?o.material:[o.material])){for(const v of Object.values(m))if(v?.isTexture)v.dispose();m.dispose();}}});}
function show3d(doc,seq){
  const scene=new THREE.Scene();scene.background=new THREE.Color(0x050805);
  const camera=new THREE.PerspectiveCamera(45,1,.05,500);camera.position.set(5,4,7);
  const renderer=new THREE.WebGLRenderer({antialias:true});renderer.setPixelRatio(Math.min(window.devicePixelRatio,1.5));view.append(renderer.domElement);
  const controls=new OrbitControls(camera,renderer.domElement);controls.enableDamping=true;controls.target.set(0,.6,0);
  scene.add(new THREE.HemisphereLight(0xdceeff,0x40516a,2.4));const light=new THREE.DirectionalLight(0xffffff,3);light.position.set(4,8,5);scene.add(light);scene.add(new THREE.GridHelper(16,32,0x008f11,0x153d22));
  const objects=[]; const loader=new GLTFLoader(); let frame=0;let alive=true;
  const resize=()=>{const w=view.clientWidth,h=view.clientHeight;if(!w||!h)return;camera.aspect=w/h;camera.updateProjectionMatrix();renderer.setSize(w,h,false)};
  const observer=new ResizeObserver(resize);observer.observe(view);resize();
  function fit(){const box=new THREE.Box3();for(const {group} of objects)box.expandByObject(group);if(box.isEmpty())return;const center=box.getCenter(new THREE.Vector3()), size=box.getSize(new THREE.Vector3());const d=Math.max(2,size.length());controls.target.copy(center);camera.position.copy(center).add(new THREE.Vector3(d*.95,d*.7,d*1.25));controls.update();}
  reset=fit;
  cleanup=()=>{alive=false;cancelAnimationFrame(frame);observer.disconnect();controls.dispose();dispose(scene);renderer.dispose();renderer.forceContextLoss();};
  const geometry={box:()=>new THREE.BoxGeometry(1,1,1),sphere:()=>new THREE.SphereGeometry(.5,32,20),cylinder:()=>new THREE.CylinderGeometry(.5,.5,1,40),cone:()=>new THREE.ConeGeometry(.5,1,40),torus:()=>new THREE.TorusGeometry(.35,.15,18,40),plane:()=>{const p=new THREE.PlaneGeometry(1,1);p.rotateX(-Math.PI/2);return p;}};
  const pending=[];
  for(const spec of doc.objects){const group=new THREE.Group();group.position.fromArray(spec.position);group.rotation.fromArray([...spec.rotation,'XYZ']);group.scale.fromArray(spec.size);scene.add(group);objects.push({group,spin:spec.spin});
    if(spec.geometry==='asset'){
      pending.push(loader.loadAsync(spec.asset_url).then(gltf=>{if(!alive||seq!==generation){dispose(gltf.scene);return}const model=gltf.scene;const box=new THREE.Box3().setFromObject(model);const s=box.getSize(new THREE.Vector3()),c=box.getCenter(new THREE.Vector3());const factor=1/Math.max(.0001,s.x,s.y,s.z);model.position.sub(c);const wrapper=new THREE.Group();wrapper.scale.setScalar(factor);wrapper.add(model);if(spec.color)model.traverse(o=>{if(o.isMesh){for(const m of (Array.isArray(o.material)?o.material:[o.material]))if(m.color)m.color.set(spec.color)}});group.add(wrapper);}).catch(e=>{if(alive)$('info').textContent='Model could not be loaded: '+spec.asset_id;}));
    }else{group.add(new THREE.Mesh(geometry[spec.geometry](),new THREE.MeshStandardMaterial({color:spec.color||'#47c5d9',roughness:.5,metalness:.18,side:THREE.DoubleSide})));}
  }
  fit();Promise.allSettled(pending).then(()=>{if(alive&&seq===generation)fit()});let prev=performance.now();
  function animate(now){if(!alive)return;const dt=Math.min(.05,(now-prev)/1000);prev=now;for(const o of objects)o.group.rotation.y+=o.spin*dt;controls.update();renderer.render(scene,camera);frame=requestAnimationFrame(animate)}frame=requestAnimationFrame(animate);
  $('info').textContent='Drag to rotate · scroll or pinch to zoom · '+doc.objects.filter(o=>o.asset_credit).map(o=>o.asset_credit).join(' | ');
}
async function render(doc){const seq=++generation;cleanup();cleanup=()=>{};reset=()=>{};view.replaceChildren();$('title').textContent=doc.title;$('info').textContent='';try{
 if(doc.kind==='3d'){show3d(doc,seq);return;}
 if(doc.kind==='empty'){view.innerHTML='<div class="empty">Waiting for a request from NEO.</div>';return;}
 if(doc.kind==='chart'){const {default:Plotly}=await import('plotly.js-basic-dist-min');if(seq!==generation)return;const el=document.createElement('div');el.className='plot';view.append(el);cleanup=()=>Plotly.purge(el);await Plotly.newPlot(el,doc.series.map(s=>({name:s.name,x:s.x,y:s.y,type:doc.chart_type==='bar'?'bar':'scatter',mode:doc.chart_type==='line'?'lines+markers':'markers'})),{paper_bgcolor:'#050805',plot_bgcolor:'#050805',font:{color:'#d1f7d6'},margin:{l:55,r:20,t:24,b:55},autosize:true},{responsive:true,displaylogo:false});return;}
 if(doc.kind==='formula'){const {default:katex}=await import('katex');await import('katex/dist/katex.min.css');if(seq!==generation)return;const el=document.createElement('div');el.className='formula';view.append(el);katex.render(doc.source,el,{displayMode:true,throwOnError:true,trust:false,maxExpand:100,maxSize:10});return;}
 if(doc.kind==='diagram'){const {default:mermaid}=await import('mermaid');if(seq!==generation)return;mermaid.initialize({startOnLoad:false,securityLevel:'strict',theme:'dark',maxTextSize:4000,maxEdges:100,flowchart:{htmlLabels:false}});const result=await mermaid.render('neo-diagram-'+seq,doc.source);if(seq!==generation)return;view.innerHTML=result.svg;return;}
 }catch(e){if(seq===generation){view.replaceChildren();const el=document.createElement('div');el.className='empty';el.textContent='Renderer error: '+e.message;view.append(el);}}}
function connect(){const socket=new WebSocket(`ws://${location.host}/ws`);socket.onopen=()=>status('● ONLINE · LOCAL');socket.onmessage=e=>{latest=JSON.parse(e.data);render(latest.document)};socket.onclose=()=>{status('OFFLINE · reconnecting');reconnect=setTimeout(connect,1000)};socket.onerror=()=>socket.close();}
async function catalog(){try{const r=await fetch('/api/catalog?q='+encodeURIComponent($('search').value));const items=await r.json();$('catalog').replaceChildren();for(const item of items){const b=document.createElement('button');b.className='model';b.textContent=item.name;const label=document.createElement('small');label.textContent=item.license+' · '+item.id;b.append(label);b.onclick=()=>render({kind:'3d',title:item.name,objects:[{id:'preview',geometry:'asset',asset_id:item.id,asset_url:'/models/'+item.file,asset_credit:item.source+' · '+item.license,position:[0,.6,0],rotation:[0,0,0],size:[2,2,2],spin:0}]});$('catalog').append(b);}}catch(e){$('catalog').textContent='Catalog unavailable';}}
let timer;$('search').oninput=()=>{clearTimeout(timer);timer=setTimeout(catalog,200)};$('reset').onclick=()=>{if(latest)render(latest.document);else reset()};catalog();connect();

// The two local services can use different configured ports.
async function configureHomeLink(){
 try {
  const response = await fetch('/api/config');
  if (!response.ok) return;
  const config = await response.json();
  if (!Number.isInteger(config.productivity_port) || config.productivity_port < 1 || config.productivity_port > 65535) return;
  const target = new URL(location.href);
  target.port = String(config.productivity_port);
  target.pathname = '/'; target.search = ''; target.hash = 'home';
  $('homeLink').href = target.href;
 } catch (_) { /* Keep the default local address when configuration is unavailable. */ }
}
configureHomeLink();
