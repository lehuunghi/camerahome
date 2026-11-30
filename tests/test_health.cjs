const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const html=fs.readFileSync(require('node:path').join(__dirname,'../web/index.html'),'utf8');
const start=html.indexOf('async function loadPipelineHealth(){'),end=html.indexOf("el('onvif-check').onclick",start);
const source=html.slice(start,end);
function setup(fetch){
 let timeout,rendered=0;
 const context=vm.createContext({fetch,AbortController,setTimeout:fn=>{timeout=fn;return 1},clearTimeout:()=>{},renderHealth:()=>rendered++});
 vm.runInContext("let pipelineBusy=false,pipelineUnavailable=false,pipelineHealth={bep:{steps:{image:{level:'ok'}}}};"+source,context);
 return {context,expire:()=>timeout(),state:()=>vm.runInContext('({pipelineBusy,pipelineUnavailable,pipelineHealth})',context),rendered:()=>rendered};
}
test('a stalled health request clears old healthy evidence and allows the next poll',async()=>{
 const h=setup((_url,{signal})=>new Promise((_resolve,reject)=>signal.addEventListener('abort',()=>reject(new Error('aborted')))));
 const pending=vm.runInContext('loadPipelineHealth()',h.context);h.expire();await pending;
 assert.equal(h.state().pipelineUnavailable,true);assert.equal(h.state().pipelineBusy,false);assert.equal(Object.keys(h.state().pipelineHealth).length,0);assert.equal(h.rendered(),1);
});
test('HTTP errors cannot preserve a previous green camera status',async()=>{
 const h=setup(async()=>({ok:false}));await vm.runInContext('loadPipelineHealth()',h.context);
 assert.equal(h.state().pipelineUnavailable,true);assert.equal(Object.keys(h.state().pipelineHealth).length,0);
});
test('a fresh response restores the individual camera states',async()=>{
 const h=setup(async()=>({ok:true,json:async()=>({cameras:{bep:{steps:{recording:{level:'warning'}}}}})}));await vm.runInContext('loadPipelineHealth()',h.context);
 assert.equal(h.state().pipelineUnavailable,false);assert.equal(h.state().pipelineHealth.bep.steps.recording.level,'warning');
});
