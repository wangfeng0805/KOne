'use strict';
// Exercise the real cursor API and the sidebar. Only the first failed page is synthetic.
const assert = require('node:assert/strict');
const path = require('node:path');
const {runHomeTest} = require('./home-context.cjs');

const titles = Array.from({length:65}, (_,i) => [
  '次卡转赠后如何撤销', '核对退票规则与退款时间', '会员卡到期提醒', '补充优惠券叠加用例',
  '西九邮件对接', '订单中心回归计划', '分析支付超时的影响', '多端登录的权限边界',
][i] || '版本回归任务 '+(i+1));
titles[64]='核销异常提醒';
const seed = `
    folder=HomeFolder(id=1, owner_id=owner, library_id=1, name='会员卡')
    db.add(folder)
    db.flush()
    for i, title in enumerate(${JSON.stringify(titles)}, 1):
        days=364 if i==65 else (i-1)*5+1
        db.add(HomeTask(id=i, owner_id=owner, library_id=1, title=title,
                        folder_id=folder.id if i<=33 else None, pinned=i==65,
                        version='V1.8' if i<=33 else 'V2.1' if i<=64 else '',
                        turns=[dict(role='user', text=title)], updated=now()-timedelta(days=days)))
    for i, days in [(66, 3), (67, 366)]:
        db.add(HomeTask(id=i, owner_id=owner, library_id=1, title=f'隐藏记录{i}', pinned=True,
                        pruned=i==66, updated=now()-timedelta(days=days)))
`;

async function main({page,origin,token,errors}) {
  const rail=page.locator('.hcx-rail');
  const scroll=rail.locator('.hcx-scroll');
  const search=rail.getByLabel('搜索任务标题或版本');
  const button=name=>rail.getByRole('button',{name,exact:true});
  const rows=rail.locator('.hcx-task b');
  const expectRows=async expected=>{
    await page.waitForFunction(n=>document.querySelectorAll('.hcx-rail .hcx-task').length===n,expected.length);
    assert.deepEqual(await rows.allTextContents(),expected);
  };
  const capture=async name=>{
    if(process.env.KONE_UI_OUTPUT)await page.screenshot({animations:'disabled',
      path:path.join(process.env.KONE_UI_OUTPUT,'recent-'+name+'.png')});
  };
  const bottom=()=>scroll.evaluate(el=>{el.scrollTop=el.scrollHeight});
  const settle=()=>page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const calls=[];
  let intercept;
  await page.route('**/api/home/contexts?*',route=>{
    const params=Object.fromEntries(new URL(route.request().url()).searchParams);
    calls.push(params);
    if(params.after && intercept){
      const pause=intercept;
      intercept=null;
      pause(route);
      return;
    }
    return route.continue();
  });
  const pauseLoad=async()=>{
    const sent=page.waitForRequest(r=>new URL(r.url()).searchParams.has('after'));
    const pending=new Promise(resolve=>{intercept=resolve});
    await bottom();
    await sent;
    return pending;
  };

  const firstBatch=page.waitForResponse(r=>new URL(r.url()).pathname==='/api/home/contexts');
  await page.goto(origin);
  await rows.first().waitFor();
  assert.equal(calls.at(-1).scope,'recent');
  const ordered=[titles.at(-1),...titles.slice(0,-1)];
  await expectRows(ordered.slice(0,30));
  assert.equal(await rail.getByRole('button',{name:/^(上一页|下一页)$/}).count(),0);
  assert.equal(await rail.locator('.hcx-row.pinned .hcx-task b').textContent(),titles.at(-1));
  const {items}=await (await firstBatch).json();
  const pinnedYear=new Date(items[0].updated).getFullYear();
  if(pinnedYear!==new Date().getFullYear()){
    assert.ok((await rail.locator('.hcx-row.pinned small').innerText()).includes(pinnedYear),'跨年的任务应显示年份');
  }
  assert.deepEqual(await rail.locator('h3').allTextContents(),['我的项目','最近']);
  await capture('desktop');

  // Repeated bottom events must not issue overlapping requests or lose loaded rows on failure.
  const failed=await pauseLoad();
  assert.equal(calls.at(-1).after,'task:29');
  await scroll.evaluate(el=>{for(let i=0;i<5;i++)el.dispatchEvent(new Event('scroll'))});
  await settle();
  assert.equal(calls.filter(c=>c.after).length,1);
  await failed.fulfill({status:503,json:{detail:'测试续载失败'}});
  const retry=rail.getByRole('button',{name:/重试/});
  await retry.waitFor();
  await expectRows(ordered.slice(0,30));
  await retry.click();
  await expectRows(ordered.slice(0,60));
  assert.ok(await scroll.evaluate(el=>el.scrollTop>0),'续载应保留阅读位置');
  await bottom();
  await expectRows(ordered);
  await bottom();
  await settle();
  assert.deepEqual(calls.filter(c=>c.after).map(c=>c.after),['task:29','task:29','task:59']);

  // Switch filters while the final version match is in flight. Its late result must be discarded.
  await search.fill('v2.1');
  await expectRows(titles.slice(33,63));
  assert.ok(!calls.at(-1).after);
  assert.equal(await scroll.evaluate(el=>el.scrollTop),0);
  const late=await pauseLoad();
  assert.equal(calls.at(-1).after,'task:63');
  await search.fill(titles.at(-1));
  await expectRows([titles.at(-1)]);
  const delivered=page.waitForResponse(late.request().url());
  await late.continue();
  await (await delivered).finished();
  await settle();
  await expectRows([titles.at(-1)]);
  await search.fill('隐藏记录');
  await rail.getByText(/没有找到匹配/).waitFor();
  await expectRows([]);

  // A project resets the search and cursor. Expand and paginate the rail on a narrow screen.
  await button('会员卡').click();
  await expectRows(titles.slice(0,30));
  assert.equal(await search.inputValue(),'');
  assert.ok(!calls.at(-1).after);
  assert.equal(calls.at(-1).folder_id,'1');
  await page.setViewportSize({width:390,height:830});
  await button('展开侧栏').click();
  assert.ok(await rail.evaluate(el=>el.scrollWidth<=el.clientWidth+2));
  await bottom();
  await expectRows(titles.slice(0,33));
  assert.equal(calls.at(-1).after,'task:30');
  await button('全部任务').click();
  await expectRows(ordered.slice(0,30));
  await capture('mobile');

  // Another tab pins the last loaded item. The next batch now overlaps the first.
  const headers={Authorization:'Bearer '+token};
  const pin=await page.request.put(origin+'/api/home/contexts/task:29?library_id=1',{
    headers,data:{revision:1,pinned:true}});
  assert.ok(pin.ok());
  const beforePin=calls.length;
  const reordered=await pauseLoad();
  intercept=route=>route.abort(); // Stop a broken implementation from retrying the same cursor forever.
  await reordered.continue();
  await rail.locator('.hcx-row.pinned').filter({hasText:titles[28]}).waitFor();
  const afterPin=[titles[28],titles.at(-1),...titles.slice(0,28)];
  await expectRows(afterPin);
  assert.deepEqual(calls.slice(beforePin).map(c=>c.after),['task:29',undefined]);
  assert.equal(await scroll.evaluate(el=>el.scrollTop),0);
  intercept=null;

  // Removing a visible non-cursor row leaves the anchor valid but decreases the total.
  const removed=items.find(item=>!item.pinned);
  const deletion=await page.request.delete(origin+'/api/home/contexts/'+removed.key,
    {headers,params:{library_id:1,revision:removed.revision}});
  assert.ok(deletion.ok());
  const beforeDelete=calls.length;
  await bottom();
  await rows.filter({hasText:titles[29]}).waitFor();
  await expectRows([...afterPin.filter(t=>t!==removed.title),titles[29]]);
  assert.deepEqual(calls.slice(beforeDelete).map(c=>c.after),['task:28',undefined]);
  assert.equal(await scroll.evaluate(el=>el.scrollTop),0);

  // A policy change expires the current cursor. The real 409 must restart at the first batch.
  const policy=await page.request.put(origin+'/api/home/context-policy',{
    headers,data:{revision:0,active_days:30,history_days:90,experience_days:0,knowledge_days:0}});
  assert.ok(policy.ok());
  const before=calls.length;
  await bottom();
  await rail.locator('footer').getByText(/90\s*天/).waitFor();
  await expectRows(titles.slice(0,18).filter(t=>t!==removed.title));
  assert.deepEqual(calls.slice(before).map(c=>c.after),['task:30',undefined]);
  assert.equal(await scroll.evaluate(el=>el.scrollTop),0);
  assert.ok(calls.every(c=>c.scope==='recent' && c.page_size==='30'));
  assert.deepEqual(errors,['503 /api/home/contexts','409 /api/home/contexts']);
  console.log('PASS recent sidebar, 30/30/5 pages, retry, stale responses, filters, narrow layout, external pin/deletion and expired cursor recovery');
}

runHomeTest(seed,main).catch(e=>{console.error(e);process.exitCode=1});
