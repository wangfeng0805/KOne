// Exercise the real workspace with a stubbed list of repeated Story reads. No server or real data.
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');
const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=','base64');
const root = path.resolve(__dirname, '../../frontend');
const jobs = [1,2,3].map(i=>({
  id:String(i).repeat(32), title:i===3?'BUG-123 模拟问题':'#4482 模拟消息通知', status:'completed',
  updated_at:'2026-12-20T12:0'+i+':00'
}));

(async()=>{
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:900},serviceWorkers:'block'});
    const errors=[], tickets=[];
    page.setDefaultTimeout(5500);
    page.on('pageerror',error=>errors.push(error.message));
    await page.route('**/*',async route=>{
      const req=route.request(), p=new URL(req.url()).pathname;
      if (p==='/' || p.startsWith('/static/')) return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      if (p==='/api/jobs/'+jobs[0].id+'/rating' && req.method()==='PUT') {
        const {rating,rating_comment}=req.postDataJSON();
        if (rating_comment!==undefined) {
          assert.equal(rating,undefined);
          if(rating_comment==='暂存草稿') return route.fulfill({status:503,json:{detail:'offline'}});
          jobs[0].rating_comment=rating_comment;
          return route.fulfill({json:{rating_comment}});
        }
        if(rating===3) return route.fulfill({status:503,json:{detail:'offline'}});
        jobs[0].rating=rating;
        return route.fulfill({json:{rating}});
      }
      const pathImages='/api/jobs/'+jobs[0].id+'/rating/images';
      if(p===pathImages && req.method()==='PUT') {
        const form=await new Response(req.postDataBuffer(),{headers:{'content-type':req.headers()['content-type']}}).formData();
        if(form.has('removed')) {
          assert.deepEqual(form.getAll('removed'),['7']);
          jobs[0].rating_images=[];
        } else {
          assert.equal(form.getAll('images').length,1);
          if(form.get('rating_comment')==='保存失败')return route.fulfill({status:422,json:{detail:'图片无法读取'}});
          assert.equal(form.get('rating_comment'),'附图说明');
          jobs[0].rating_images=[7];
        }
        jobs[0].rating_comment=form.has('clear_comment')?'':form.get('rating_comment');
        return route.fulfill({json:{rating_images:jobs[0].rating_images,rating_comment:jobs[0].rating_comment}});
      }
      if(p===pathImages+'/7'){
        assert.ok(req.headers().authorization);
        return route.fulfill({contentType:'image/png',body:png});
      }
      if (p==='/api/support' && req.method()==='POST') {
        const form=await new Response(req.postDataBuffer(),{headers:{'content-type':req.headers()['content-type']}}).formData();
        const job_id=form.get('job_id');
        tickets.unshift({id:tickets.length+1,content:form.get('content'),status:'processing',images:[],reply:'',
          created_at:jobs[0].updated_at,...(job_id?{job_id,story_id:'4482'}:{})});
        return route.fulfill({json:tickets[0]});
      }
      const data={
        '/api/auth/me':{id:1,username:'qa',agents:{kasiqa:{name:'测试 Agent'}}},
        '/api/libraries':[{id:1}], '/api/libraries/1/modules':[],
        '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/cases':{items:[],total:0}, '/api/jobs':jobs,
        ['/api/jobs/'+jobs[1].id]:{...jobs[1],messages:[{role:'bot',text:'另一条分析',cards:[]}]},
        ['/api/jobs/'+jobs[0].id]:{...jobs[0],messages:[{role:'bot',text:'当前分析',cards:[]}]},
        '/api/support':{total:tickets.length,items:tickets}
      };
      return route.fulfill({json:data[p]||{}});
    });
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    await page.goto('http://fixture.test/');
    await page.locator('.ks-qa:visible').getByText('AI对话',{exact:true}).click();
    await page.locator('.job-row').filter({hasText:'12:01'}).click();
    await page.locator('.job-row.current').waitFor();
    const rating=page.getByRole('group',{name:'对话结果评分'});
    const openRating=async()=>{
      await rating.waitFor();
      if(!(await rating.evaluate(el=>el.open)))await rating.locator(':scope > summary').click();
    };
    const score=n=>rating.getByRole('button',{name:n+' 分',exact:true});
    const clear=rating.getByRole('button',{name:'清空评分'});
    const check=async n=>{
      await rating.getByText(n?n+' 分':'未评分',{exact:true}).waitFor();
      await openRating();
      assert.equal(await rating.locator('.filled').count(),n);
      assert.equal(await clear.isDisabled(),!n);
    };
    assert.equal(await rating.evaluate(el=>el.open),false);
    await check(0);
    await score(5).click();
    await check(5);
    await page.locator('.job-row').filter({hasText:'12:02'}).click();
    await check(0);
    await page.locator('.job-row').filter({hasText:'12:01'}).click();
    await check(5);
    await score(3).click();
    await page.getByText('评分保存失败，请重试。').waitFor();
    await check(5);
    await score(2).press('Enter');
    await check(2);
    const comment=rating.getByLabel('评价内容',{exact:true});
    const save=rating.getByRole('button',{name:'保存评价'});
    assert.match(await comment.getAttribute('placeholder'),/不满意/);
    await comment.fill('暂存草稿');
    await save.click();
    await page.getByText('评价保存失败，请重试。').waitFor();
    assert.equal(await comment.inputValue(),'暂存草稿');
    await page.locator('.job-row').filter({hasText:'12:02'}).click();
    await check(0);
    assert.equal(await comment.inputValue(),'');
    await page.locator('.job-row').filter({hasText:'12:01'}).click();
    await check(2);
    assert.equal(await comment.inputValue(),'暂存草稿');
    await comment.fill('漏测重试\n应该校验幂等');
    await save.click();
    await rating.getByText('评价已保存').waitFor();
    await clear.click();
    await check(0);
    assert.equal(await comment.inputValue(),'漏测重试\n应该校验幂等');
    await comment.fill('');
    await rating.getByRole('button',{name:'清空评价'}).click();
    await save.waitFor();
    assert.equal(jobs[0].rating_comment,'');
    const file={name:'shot.png',mimeType:'image/png',buffer:png};
    const choosePhoto=page.waitForEvent('filechooser');
    await rating.getByRole('button',{name:/上传图片/}).click();
    await (await choosePhoto).setFiles(file);
    const photo=rating.getByAltText('评价图片 1');
    await photo.waitFor();
    await page.locator('.job-row').filter({hasText:'12:02'}).click();
    await page.locator('.job-row.current').filter({hasText:'12:02'}).waitFor();
    await check(0);
    assert.equal(await rating.locator('.rating-gallery img').count(),0);
    await page.locator('.job-row').filter({hasText:'12:01'}).click();
    await page.locator('.job-row.current').filter({hasText:'12:01'}).waitFor();
    await openRating();
    await photo.waitFor();
    for (const event of ['paste','drop']) {
      await comment.evaluate((el,{event,bytes})=>{
        const transfer=new DataTransfer();
        transfer.items.add(new File([new Uint8Array(bytes)],'shot.png',{type:'image/png'}));
        el.dispatchEvent(event==='paste'?new ClipboardEvent('paste',{bubbles:true,clipboardData:transfer}):
          new DragEvent('drop',{bubbles:true,dataTransfer:transfer}));
      },{event,bytes:[...png]});
      await rating.getByRole('button',{name:'移除评价图片 2'}).click();
    }
    await comment.fill('保存失败');
    await save.click();
    await page.getByText('图片无法读取',{exact:true}).waitFor();
    await photo.waitFor();
    await comment.fill('附图说明');
    await save.click();
    await rating.getByText('评价已保存').waitFor();
    if (process.env.KASI_SHOTS) await rating.screenshot({path:path.join(process.env.KASI_SHOTS,'rating.png')});
    await photo.click();
    await page.locator('.el-image-viewer__close').click();
    await rating.getByRole('button',{name:'移除评价图片 1'}).click();
    await comment.fill('');
    await rating.getByRole('button',{name:'清空评价'}).click();
    await save.waitFor();
    assert.deepEqual(jobs[0].rating_images,[]);
    await page.locator('.topbar .support-trigger').click();
    const dialog=page.locator('.support-center:visible');
    const chooser=dialog.getByLabel('关联分析任务',{exact:true});
    assert.equal(await chooser.inputValue(),jobs[0].id);
    assert.equal(await chooser.locator('option').count(),3);
    assert.doesNotMatch(await chooser.innerText(),/BUG-123/);
    await chooser.selectOption(jobs[1].id);
    await dialog.getByLabel('意见内容').fill('漏测一项');
    await dialog.getByRole('button',{name:'提交意见'}).click();
    await dialog.locator('.support-detail').waitFor();
    assert.equal(tickets[0].job_id,jobs[1].id);
    assert.match(await dialog.innerText(),/#4482/);
    assert.ok((await dialog.innerText()).includes(jobs[1].id));
    await page.setViewportSize({width:390,height:844});
    assert.ok(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await dialog.getByRole('button',{name:'提意见',exact:true}).click();
    await chooser.selectOption('');
    await dialog.getByLabel('意见内容').fill('通用建议');
    await dialog.getByRole('button',{name:'提交意见'}).click();
    await dialog.locator('.support-detail').waitFor();
    assert.equal(tickets.length,2);
    assert.ok(!tickets[0].job_id);
    assert.deepEqual(errors,[]);
    console.log('PASS: feedback preselect, switch same Story, no link, responsive layout');
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
