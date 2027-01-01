const assert = require('node:assert/strict');
global.window = {};
global.Vue = {ref:value=>({value}),computed:fn=>({get value(){return fn()}}),watch(){},onBeforeUnmount(){}};
global.ElementPlus = {ElMessage:{warning(){},success(){}}};
require('../../frontend/matrix.js');
const items = Array.from({length:24},(_,i)=>({
  id:'T'+i, point:'核对配置项'+i, action:i===0?'新增':'待确认',
  unclear:i!==0, selected:i===0, exclusion:i>20?'忽略':''
}));
const card={items};
const review = window.CoverageReview.setup({card},{});
review.active.value='待确认';
review.toggleBatch(true);
review.marked.value=review.visible.value.map(p=>p.id);
review.applyBatch('新增');
assert.equal(review.selection.value.length,21);
assert.equal(review.review.value.blockers.length,0);
// A batch selection cannot resolve a missing assertion in the server's saved matrix.
card.required_coverage={total:3,covered:2,missing:[{id:'balance',text:'剩余次数不变',part_index:0}]};
assert.ok(review.review.value.blockers.some(issue=>issue.required));
card.required_coverage={total:3,covered:3,missing:[]};
assert.equal(review.review.value.blockers.length,0);
assert.ok(items.slice(1,21).every(p=>p.action==='新增' && p.selected));
assert.ok(items.slice(21).every(p=>!p.selected));
review.changeAction(items[1],'待确认');
assert.equal(items[1].selected,false);
review.changeAction(items[1],'新增');
assert.equal(items[1].selected,true);
review.edit(items[1]);
assert.equal(review.canSelect(items[1]),false);
