// Exercise the current account's routing, without relying on stored role preferences.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../../frontend/app.js'),'utf8');
const deps=vm.createContext({URL});
for(const name of ['parseTestSource','dispatchEmployee']){
  const fn=source.match(new RegExp('function '+name+'\\([^)]*\\)\\s*\\{[\\s\\S]*?\\n    \\}'));
  assert.ok(fn,name+' missing');
  vm.runInContext(fn[0],deps);
}
const route=(text,enabled)=>deps.dispatchEmployee(text,enabled,deps.parseTestSource(text));
const both=['product','kasiqa'];
for(const task of ['分析禅道需求 #4482','禅道需求 #4482 创建用例','BUG-9','怎么测退款？','查储值卡用例']){
  assert.equal(route(task,both),'kasiqa',task);
  assert.equal(route(task,['kasiqa']),'kasiqa');
  assert.equal(route(task,['product']),'');
  assert.equal(route(task,[]),'');
}
for(const question of ['次卡转赠规则是什么？','退款手续费是多少？']){
  assert.equal(route(question,both),'product');
  assert.equal(route(question,['product']),'product');
  assert.equal(route(question,['kasiqa']),'kasiqa');
  assert.equal(route(question,[]),'');
}
console.log('PASS: route by intent and active roles only');
