import { Graph } from '@cosmos.gl/graph';
import { recallProjection, colorsFor } from './recall.js';
const $=id=>document.getElementById(id);
let data=null, graph=null, seed=null, queue=Promise.resolve(), generation=0, loadGeneration=0, displayed=null;
function validate(d){
 if(d?.schema!=='noosphere.graph.v3'||!Array.isArray(d.nodes)||!Array.isArray(d.links)||d.nodes.length>10000||d.links.length>40000)throw Error('Некорректная проекция');
 const ids=new Set();
 for(const n of d.nodes){if(!n||typeof n.id!=='string'||typeof n.title!=='string'||ids.has(n.id))throw Error('Некорректный узел');ids.add(n.id)}
 for(const l of d.links)if(!l||!ids.has(l.source)||!ids.has(l.target)||typeof l.relation!=='string')throw Error('Некорректная связь');
 return d;
}
function filtered(){return {...data,links:data.links.filter(l=>!$('relation').value||l.relation===$('relation').value)}}
function select(id){
 if(!data||!graph||displayed!==data)return;
 const n=data.nodes.find(n=>n.id===id);if(!n)return;
 $('details').textContent=n.title+'\n'+n.kind+' · '+n.status+'\nID: '+n.id+'\n'+filtered().links.filter(l=>l.source===id||l.target===id).slice(0,20).map(l=>l.relation+' · '+(l.source===id?l.target:l.source)).join('\n');
 if(n.status==='stale'){clear();$('activation').textContent='Устаревшее воспоминание не активируется.';return}
 seed=id;refresh();
}
function clear(){
 seed=null;$('ranked').replaceChildren();$('activation').textContent='Ассоциативный режим: выбери узел.';
 if(graph&&data&&displayed===data){graph.setPointColors(colorsFor(data.nodes,null,null));graph.render()}
}
function refresh(){
 if(!graph||!data||!seed||displayed!==data)return;
 const out=recallProjection(filtered(),seed,Number($('depth').value));
 graph.setPointColors(colorsFor(data.nodes,out.scores,seed));graph.render();
 $('activation').textContent='Локальная активация · '+out.scores.size+' узлов'+(out.partial?' · неполный результат':'');
 const labels=new Map(data.nodes.map(n=>[n.id,n.title]));
 $('ranked').replaceChildren(...[...out.scores].slice(0,20).map(([id,v])=>{const li=document.createElement('li'),b=document.createElement('button');b.textContent=labels.get(id)+' · '+v.toFixed(3);b.onclick=()=>select(id);li.append(b);return li}));
}
function schedule(){
 const current=++generation;
 queue=queue.catch(()=>{}).then(async()=>{
  if(current!==generation)return;
  if(graph){await graph.ready;graph.destroy();graph=null;displayed=null}
  if(!data)return;
  const {nodes,links}=filtered(),idx=new Map(nodes.map((n,i)=>[n.id,i]));
  $('status').textContent=nodes.length+' узлов · '+links.length+' связей'+(data.truncated?' · неполная проекция':'');
  if(!nodes.length)return;
  const g=new Graph($('graph'),{spaceSize:4096,fitViewOnInit:true,fitViewPadding:.2,enableDrag:true,curvedLinks:true,onClick:i=>{if(current===generation&&nodes[i])select(nodes[i].id)}});
  await g.ready;if(current!==generation){g.destroy();return}
  graph=g;displayed=data;
  g.setPointPositions(new Float32Array(nodes.flatMap((n,i)=>[2048+Math.sqrt(i+1)*12*Math.cos(i*2.399963),2048+Math.sqrt(i+1)*12*Math.sin(i*2.399963)])));
  g.setLinks(new Float32Array(links.flatMap(l=>[idx.get(l.source),idx.get(l.target)])));
  g.setPointColors(colorsFor(nodes,null,null));g.render();
  if(seed)refresh();
 }).catch(e=>{$('status').textContent=String(e.message||e)});
 return queue;
}
$('file').onchange=async()=>{const load=++loadGeneration;try{const f=$('file').files[0];if(!f)return;if(f.size>16*1024*1024)throw Error('Файл слишком большой');const next=validate(JSON.parse(await f.text()));if(load!==loadGeneration)return;seed=null;data=next;$('ranked').replaceChildren();$('activation').textContent='Ассоциативный режим: выбери узел.';$('relation').replaceChildren(new Option('Все',''),...[...new Set(data.links.map(l=>l.relation))].sort().map(r=>new Option(r,r)));await schedule();if(next.seed&&load===loadGeneration)select(next.seed)}catch(e){if(load===loadGeneration)$('status').textContent=String(e.message||e)}};
$('relation').onchange=()=>schedule();
$('depth').onchange=()=>refresh();
$('clear').onclick=()=>clear();
$('query').onchange=()=>{if(!data||!graph)return;const q=$('query').value.trim().toLowerCase();if(!q)return;const n=data.nodes.find(n=>n.id.toLowerCase()===q)||data.nodes.find(n=>n.title.toLowerCase().includes(q));if(n)select(n.id);else $('activation').textContent='В загруженной проекции не найдено.'};
