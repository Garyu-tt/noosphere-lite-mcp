import { Graph } from '@cosmos.gl/graph';
const $=id=>document.getElementById(id);
let data=null, graph=null, generation=0;
function validate(d){
 if(d?.schema!=='noosphere.graph.v3'||!Array.isArray(d.nodes)||!Array.isArray(d.links)||d.nodes.length>10000||d.links.length>40000)throw Error('Некорректная проекция');
 const ids=new Set();
 for(const n of d.nodes){if(typeof n.id!=='string'||typeof n.title!=='string'||ids.has(n.id))throw Error('Некорректный узел');ids.add(n.id)}
 for(const l of d.links)if(!ids.has(l.source)||!ids.has(l.target)||typeof l.relation!=='string')throw Error('Некорректная связь');
 return d;
}
async function draw(){
 const current=++generation;
 if(graph){await graph.ready;graph.destroy();graph=null}
 if(current!==generation||!data)return;
 const nodes=data.nodes, links=data.links.filter(l=>!$('relation').value||l.relation===$('relation').value), idx=new Map(nodes.map((n,i)=>[n.id,i]));
 $('status').textContent=nodes.length+' узлов · '+links.length+' связей'+(data.truncated?' · неполная проекция':'');
 if(!nodes.length)return;
 const g=new Graph($('graph'),{spaceSize:4096,fitViewOnInit:true,fitViewPadding:.2,enableDrag:true,curvedLinks:true,onClick:i=>{const n=nodes[i];if(n)$('details').textContent=n.title+'\n'+n.kind+' · '+n.status+'\nID: '+n.id+'\n'+links.filter(l=>l.source===n.id||l.target===n.id).slice(0,20).map(l=>l.relation+' · '+(l.source===n.id?l.target:l.source)).join('\n')}});
 graph=g;
 await g.ready;
 if(current!==generation)return;
 const positions=new Float32Array(nodes.flatMap((n,i)=>[2048+Math.sqrt(i+1)*12*Math.cos(i*2.399963),2048+Math.sqrt(i+1)*12*Math.sin(i*2.399963)]));
 g.setPointPositions(positions);
 g.setLinks(new Float32Array(links.flatMap(l=>[idx.get(l.source),idx.get(l.target)])));
 g.setPointColors(new Float32Array(nodes.flatMap(n=>n.status==='stale'?[1,.56,.25,1]:[.3,.85,.75,1])));
 g.render();
}
$('file').onchange=async()=>{try{let f=$('file').files[0];if(!f)return;if(f.size>16*1024*1024)throw Error('Файл слишком большой');data=validate(JSON.parse(await f.text()));$('relation').replaceChildren(new Option('Все',''),...[...new Set(data.links.map(l=>l.relation))].sort().map(r=>new Option(r,r)));await draw()}catch(e){$('status').textContent=String(e.message||e)}};
$('relation').onchange=()=>draw().catch(e=>{$('status').textContent=String(e.message||e)});
