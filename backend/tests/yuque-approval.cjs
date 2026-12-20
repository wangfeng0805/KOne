// A previously hovered toolbar must never cause a click on an unselected file.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const worker=fs.readFileSync('chrome-yuque/workbench.js','utf8')+fs.readFileSync('chrome-yuque/worker.js','utf8');
const ctx={URL,chrome:{runtime:{onMessage:{addListener(){}}}}};
vm.createContext(ctx);vm.runInContext(worker,ctx);
vm.runInContext(worker.slice(worker.indexOf('function forSelectedCard'),worker.indexOf('// Only act on the selected')),ctx);
const own={},other={};
const el={closest:()=>own};
const button=card=>({closest:()=>card});
const stale=button(null),fresh=button(null);
assert.equal(ctx.forSelectedCard(el,button(own),new Set()),true);
assert.equal(ctx.forSelectedCard(el,button(other),new Set()),false);
assert.equal(ctx.forSelectedCard(el,stale,new Set([stale])),false);
assert.equal(ctx.forSelectedCard(el,fresh,new Set([stale])),true);
assert.equal(ctx.sameFileName('接口(1) (2).doc','接口(1).doc'),true);
assert.equal(ctx.sameFileName('其他文档.doc','接口(1).doc'),false);
assert.equal(ctx.sameFileName('接口(1) (2).pdf','接口(1).doc'),false);
console.log('PASS file card selection and duplicate name handling');

(async()=>{
  let listener,reads=0,granted=false;
  const origin='http://fixture.invalid:8000';
  const state={trustedOrigins:[origin],fileOrigins:[]};
  const env={URL,chrome:{
    permissions:{contains:async()=>granted},
    storage:{local:{get:async()=>state}},
    runtime:{getManifest:()=>({version:'1.5.0',optional_permissions:['downloads','webRequest']}),
      onMessage:{addListener:fn=>listener=fn}}
  }};
  vm.createContext(env);
  vm.runInContext(worker+';read=async (url,file)=>({text:file?"attachment":"list"});',env);
  const request=(payload,site=origin)=>new Promise(ok=>listener(payload,
    {origin:site,frameId:0,tab:{id:1,url:site+'/'}},ok));
  const file={file:{index:0}};
  assert.equal((await request({op:'status'})).files,false);
  assert.equal((await request({})).text,'list');
  assert.ok((await request(file)).error);
  state.fileOrigins.push(origin);
  assert.ok((await request(file)).error);
  granted=true;
  assert.equal((await request({op:'status'})).files,true);
  assert.equal((await request(file)).text,'attachment');
  assert.ok((await request(file,'http://fixture.invalid:8001')).error);
  state.fileOrigins.length=0;
  assert.ok((await request(file)).error);
  console.log('PASS optional file access, origin, revocation and list-only');
})().catch(e=>{console.error(e);process.exitCode=1});
