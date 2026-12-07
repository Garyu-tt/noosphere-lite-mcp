// Independent local recall over a loaded projection, never a full-vault query.
const weights={derived_from:.85,supports:.8,related:.55,blocks:.45};
export function recallProjection(data,seed,depth=3,limit=100){
 if(!Number.isInteger(depth)||depth<0||depth>5||!Number.isInteger(limit)||limit<1||limit>100)throw Error('Invalid recall bounds');
 const nodes=new Map(data.nodes.filter(n=>n.status!=='stale').map(n=>[n.id,n]));
 if(!nodes.has(seed))throw Error('Seed unavailable');
 const adj=new Map();
 const add=(a,b,w)=>{if(!adj.has(a))adj.set(a,[]);adj.get(a).push([b,w])};
 for(const l of data.links){if(!nodes.has(l.source)||!nodes.has(l.target))continue;
 const w=Object.hasOwn(weights,l.relation)?weights[l.relation]:.35;add(l.source,l.target,w);add(l.target,l.source,w*.8)}
 const best=new Map([[seed,1]]);let frontier=new Map(best),count=0,partial=false;
 for(let h=0;h<depth&&frontier.size;h++){
  const next=new Map();
  outer:for(const [src,score] of frontier){for(const [dst,w] of adj.get(src)||[]){
   if(count>=100000){partial=true;break outer}
   count++;const v=score*w;if(v>(next.get(dst)||0))next.set(dst,v);
  }}
  for(const [id,v] of next)if(v>(best.get(id)||0))best.set(id,v);
  frontier=next;if(partial)break;
 }
 const ranked=[...best].sort((a,b)=>b[1]-a[1]||(a[0]<b[0]?-1:a[0]>b[0]?1:0));
 return {scores:new Map(ranked.slice(0,limit)),partial:partial||!!data.truncated||ranked.length>limit,transitions:count};
}
export function colorsFor(nodes,scores,seed){
 return new Float32Array(nodes.flatMap(n=>{
 if(n.status==='stale')return [.7,.35,.17,.65];
 if(!scores)return [.3,.85,.75,1];
 if(n.id===seed)return [1,.85,.35,1];
 const s=scores.get(n.id)||0;
 return s?[.24+s*.4,.45+s*.5,.8+s*.2,1]:[.14,.2,.26,.25];
 }));
}
