const test = require('node:test');
const assert = require('node:assert/strict');
const {related, localIntent, followup, citation, proposals} = require('../../frontend/product-links.js');

test('use new + old wording, distinguish versions, de-duplicate by asset kind and id',()=>{
  const changes=[{path:'PRD.md',before:'整单退款',after:'部分退款退回优惠券'}];
  const story={kind:'stories',id:7,title:'优惠券回退',version:'V2'};
  const testCase={kind:'cases',id:7,title:'整单退款',version:'V2'};
  const assets=[story,story,testCase,{...story,id:8,version:'V1'},
    {kind:'tasks',id:9,title:'库存查询'},{kind:'knowledge',id:11,title:'退款规则'}];
  const hits=related(changes,assets,'V2');
  assert.deepEqual(hits.map(x=>x.kind).sort(),['cases','knowledge','stories']);
  assert.ok(hits.every(x=>x.reason.length));
  assert.equal(related([],assets).length,0);
  assert.equal(related([{text:'订单管理产品文档'}],[{kind:'cases',id:1,title:'产品文档'}]).length,0);
  assert.ok(related([{text:'RefundManager.validateRefund()'}],[{kind:'tasks',id:3,title:'RefundManager 接口检查'}]).length);
});
test('explicit local lookup keeps private questions away from generic assistant; no change to ordinary commands',()=>{
  assert.ok(localIntent('查本机文档',false));
  assert.ok(!localIntent('我的 Bug',false));
  assert.ok(!localIntent('编写用例，重点验证退款',true));
  assert.ok(!localIntent('分析禅道 #4482',true));
  assert.ok(localIntent('部分退款有哪些限制',true));
  assert.equal(followup('它有哪些风险','退票限制'),'退票限制 它有哪些风险');
  assert.equal(followup('新建订单','退款'),'新建订单');
});
test('citations and proposed checks preserve the local evidence and role',()=>{
  const row={root:'产品',path:'退款.md',version:'abc12345678',locator:'第7行',text:'限额'};
  assert.match(citation(row),/退款.md.*第7行.*abc1/);
  assert.match(proposals(['测试'],[row])[0],/回归/);
  assert.match(proposals(['后端'],[row])[0],/接口/);
  assert.match(proposals(['产品'],[row])[0],/验收/);
});
test('show a contiguous matching phrase, avoid made-up word fragments',()=>{
  const [pair]=related([{text:'退款后退回优惠券，仅限未核销'}],
    [{kind:'cases',id:1,title:'优惠券退款回归用例'}]);
  assert.match(pair.reason,/优惠券/);
  assert.ok(!pair.reason.includes('、惠券'));
});
test('active task stays in its existing product until explicit local selection',()=>{
  assert.equal(localIntent('还要验证什么',true,true),false);
  assert.equal(localIntent('在本机查退票规则',true,true),true);
});
