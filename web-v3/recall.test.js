import test from 'node:test';
import assert from 'node:assert/strict';
import { recallProjection, colorsFor } from './recall.js';
const nodes=['a','b','c','d'].map(id=>({id,status:id==='d'?'stale':'current'}));
const links=[{source:'a',target:'b',relation:'supports'},{source:'b',target:'c',relation:'related'},{source:'a',target:'d',relation:'supports'}];
test('activation excludes stale and scores two hops',()=>{
 const r=recallProjection({nodes,links},'a',2);
 assert.equal(r.scores.get('a'),1);assert.equal(r.scores.get('b'),.8);assert.ok(Math.abs(r.scores.get('c')-.44)<1e-9);assert.equal(r.scores.has('d'),false);
 assert.equal(colorsFor(nodes,r.scores,'a').length,16);
 assert.throws(()=>recallProjection({nodes,links},'d'));
});
test('partial projection and result cap propagate',()=>{
 assert.equal(recallProjection({nodes,links,truncated:true},'a').partial,true);
 assert.equal(recallProjection({nodes,links},'a',2,1).partial,true);
});
