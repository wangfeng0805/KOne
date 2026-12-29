const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const source=fs.readFileSync(require('node:path').join(__dirname,'../../frontend/app.js'),'utf8');
const context={URL};vm.createContext(context);
vm.runInContext(source.match(/function parseTestSource\(text\) \{[\s\S]*?\n    \}/)[0],context);
const sourceOf=text=>context.parseTestSource(text)?.url || '';
for (const text of ['用例编写 禅道号4482', '禅道号：＃4482', '禅道 号 # 4482', '禅道需求号 4482，重点测退款', '禅道研发需求号:4482',
  '用例编写 禅道号４４８２', '用例编写 禅道号\u200b44\u206082', '禅\u200d道号44８２', '禅道号44\ufeff82']) {
  const result = context.parseTestSource(text);
  assert.equal(result?.kind, 'story', text);
  assert.equal(result.url, '4482', text);
  assert.equal(result.note, text);
}
for (const text of ['禅道号', '禅道号0', '用例编写 4482', '用例编写 禅道任务号4482', '禅道任务号 #4482 生成用例', '用例号 #4482 生成用例']) {
  assert.equal(context.parseTestSource(text), null, text);
}
for(const input of ['分析禅道需求：#4482，编写测试用例','分析禅道需求: #4482','禅道需求 #4482','禅道需求编号：4482','chandao story ID: #4482','zentao需求：＃4482'])assert.equal(sourceOf(input),'4482',input);
assert.equal(sourceOf('https://lengliwh.chandao.net/story-view-4482.html 编写测试用例'),'https://lengliwh.chandao.net/story-view-4482.html');
assert.equal(sourceOf('帮我写测试用例'),'');
assert.equal(sourceOf('排查 BUG-13，生成回归用例'),'BUG-13');
assert.equal(sourceOf('分析需求 #4482，生成测试用例'),'4482');
assert.equal(sourceOf('查询用例 #23'),'');
assert.equal(sourceOf('禅道需求 #4482 创建用例'),'4482');
assert.equal(sourceOf('查询产品退票规则'),'');
assert.equal(sourceOf('产品需求2026年有哪些变化？'),'');
assert.equal(sourceOf('需求4482 生成用例'),'4482');
assert.equal(sourceOf('https://test.chandao.net/index.php?m=story&f=view&storyID=19'),'https://test.chandao.net/index.php?m=story&f=view&storyID=19');
const link='https://test.chandao.net/execution-storyView-4482-30.html';
assert.equal(sourceOf(link+'编写测试用例'),link);
assert.equal(sourceOf(link+',编写测试用例'),link);
assert.equal(sourceOf('https://test.chandao.net/bug-view-78.html'),'https://test.chandao.net/bug-view-78.html');
assert.equal(sourceOf('（'+link+'），重点测试退款'),link);
assert.equal(sourceOf('https://test.chandao.net/index.php?m=task&taskID=12&storyID=19'),'');
assert.equal(sourceOf('https://test.chandao.net/product-view-4482.html'),'');
assert.equal(sourceOf('参考用例 #23 编写测试用例'),'');
assert.equal(context.parseTestSource('BUG-19').kind,'bug');
assert.equal(context.parseTestSource(link).note,'');
assert.equal(context.parseTestSource(link+' 编写测试用例').note,link+' 编写测试用例');
console.log('PASS: source recognition for Story, Bug, plain questions and test case IDs');
