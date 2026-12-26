// Exercise the actual Vue app. The HTTP fixture deliberately delays old results.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const root = path.resolve(__dirname,'../../frontend');

(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page=await browser.newPage({viewport:{width:1366,height:840}});
    page.setDefaultTimeout(6000);
    const errors=[], writes=[], previews=[];
    let hold, announce;
    const pending=new Promise(resolve=>{announce=resolve;});
    page.on('pageerror',e=>errors.push(e.message));
    await page.route('**/*', async route=>{
      const req=route.request(), p=new URL(req.url()).pathname;
      if(p==='/' || p.startsWith('/static/'))
        return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      if(p==='/api/imports/excel'){
        const body=req.postDataBuffer().toString('utf8');
        const name=body.match(/filename="([^"]+)"/)[1];
        const fields=Object.fromEntries([...body.matchAll(/name="(\w+)"\r\n\r\n([^\r]*)/g)].map(m=>[m[1],m[2]]));
        const dry=fields.dry_run==='true';
        const row={name,...fields};
        (dry?previews:writes).push(row);
        if(name==='slow.csv') await new Promise(resolve=>{hold=resolve;announce();});
        if(name==='bad.csv'||fields.sheet==='空表')return route.fulfill({status:422,json:{detail:'工作表缺少数据行'}});
        if(!dry && name==='conflict.csv')return route.fulfill({status:409,json:{detail:'库内用例已变化，请重新分析后确认'}});
        const questions=[];
        const columns=JSON.parse(fields.columns||'{}');
        if(name==='multi.xlsx') {
          if(!fields.sheet) questions.push({key:'sheet',label:'请选择工作表'});
          else if(columns.title==null) questions.push({key:'title',label:'哪一列是用例名称？'});
          else if(fields.source==='auto') questions.push({key:'source',label:'请确认数据来源'});
        }
        if(['multi.xlsx','folder.csv'].includes(name) && !fields.module_id) {
          questions.push({key:'module_id',label:'没有模块的用例放在哪里？'});
        }
        const blocked=name==='invalid.csv';
        return route.fulfill({json:{
          created:blocked?0:1,updated:0,skipped:blocked?1:0,total:1,
          errors:blocked?['第 2 行缺少标题']:[],warnings:[{row:2,issues:['步骤为空']}],
          preview:[{title:'预览 '+name,steps:[],tags:[],projects:[],action:'created'}],
          analysis:{ready:!questions.length,token:'token-'+previews.length,source:fields.source==='zentao'?'zentao':'import',
            reason:'按表头识别',header_row:1,sheets:['查询','退单','空表'],sheet:fields.sheet||'查询',
            columns:{title:0,steps:2,...columns},headers:['场景','用例名称','操作步骤'],
            fields:[{key:'title',label:'用例名称'},{key:'steps',label:'操作步骤'}],
            missing_module:['multi.xlsx','folder.csv'].includes(name)?1:0,questions,notes:[]}}});
      }
      const fixture={
        '/api/auth/me':{username:'tester'}, '/api/libraries':[{id:1,name:'主用例库'},{id:2,name:'另一个用例库'}],
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/libraries/1/modules':[{id:5,name:'订单',children:[{id:6,name:'退款',children:[]}]}],
        '/api/libraries/2/modules':[{id:7,name:'其他',children:[]}],
        '/api/libraries/1/scope':{projects:[],customers:[],tags:[],environments:[]}, '/api/cases':{items:[],total:0}
      };
      await route.fulfill({json:fixture[p]||{}});
    });
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    await page.goto('http://fixture.test/');
    const open=page.getByRole('button',{name:'智能导入',exact:true});
    await open.click();
    const dialog=page.locator('.smart-import:visible');
    const select=name=>dialog.locator('input[type=file]').setInputFiles({name,mimeType:'text/csv',
      buffer:Buffer.from('用例名称,步骤,预期\n'+name+',打开,成功')});
    const confirm=dialog.getByRole('button',{name:'确认导入',exact:true});
    const shown=name=>dialog.getByText('预览 '+name,{exact:true}).first();
    const ready=async name=>{
      await shown(name).waitFor();
      assert.ok(await confirm.isEnabled());
    };
    const verifyLayout=async()=>{
      assert.ok(await dialog.evaluate(d=>{
        const b=d.querySelector('.el-dialog__body'),f=d.querySelector('.el-dialog__footer');
        return d.clientWidth<=innerWidth && b.scrollWidth<=b.clientWidth+2 && f.getBoundingClientRect().bottom<=innerHeight;
      }));
    };
    const shot=async name=>{
      if(process.env.PROOF_DIR)await dialog.screenshot({path:path.join(process.env.PROOF_DIR,name+'.png')});
    };
    await dialog.waitFor();
    assert.equal(await dialog.getByText('默认路径').count(),0);
    await verifyLayout(); await shot('blank');
    await select('bad.txt');
    await dialog.getByRole('alert').waitFor();
    assert.equal(previews.length,0);
    await select('bad.csv'); await dialog.getByText('工作表缺少数据行').waitFor();
    await select('invalid.csv'); await dialog.getByText('第 2 行缺少标题').waitFor();
    assert.ok(await confirm.isDisabled());
    const drop=await page.evaluateHandle(()=>{
      const data=new DataTransfer();
      data.items.add(new File(['用例名称,步骤,预期\nA,打开,成功'],'A.csv',{type:'text/csv'}));
      return data;
    });
    await dialog.locator('.si-drop').dispatchEvent('drop',{dataTransfer:drop});
    await drop.dispose();
    await ready('A.csv');
    assert.equal(previews.at(-1).smart,'true');
    assert.equal(previews.at(-1).source,'auto');
    await dialog.getByText('导入设置',{exact:true}).click();
    const change=async (label,value)=>{
      await Promise.all([page.waitForResponse('**/api/imports/excel'),
        dialog.getByLabel(label,{exact:true}).selectOption(value)]);
    };
    await change('数据来源','zentao'); await ready('A.csv');
    assert.equal(previews.at(-1).source,'zentao');
    await change('入库状态','draft'); await ready('A.csv');
    assert.equal(previews.at(-1).status,'draft');
    await select('multi.xlsx');
    await dialog.getByText('请选择工作表',{exact:true}).first().waitFor();
    assert.ok(await confirm.isDisabled());
    assert.equal(await dialog.locator('.si-question').count(),1,'先选择工作表，再按该表确认其他字段');
    await change('请选择工作表','空表');
    await dialog.getByText('工作表缺少数据行',{exact:false}).waitFor();
    await change('工作表','退单');
    await change('哪一列是用例名称？','1');
    await change('请确认数据来源','import');
    await dialog.getByText('没有模块的用例放在哪里？',{exact:true}).first().waitFor();
    await verifyLayout(); await shot('questions');
    await change('没有模块的用例放在哪里？','6'); await ready('multi.xlsx');
    assert.equal(JSON.parse(previews.at(-1).columns).title,1);
    assert.equal(previews.at(-1).module_id,'6');
    assert.equal(previews.at(-1).status,'draft','换文件仍应遵循用户选择的草稿状态');
    assert.equal(previews.at(-1).sheet,'退单');
    await change('导入到','2');
    await dialog.getByText('没有模块的用例放在哪里？',{exact:true}).first().waitFor();
    assert.ok(!previews.at(-1).module_id);
    assert.ok(await confirm.isDisabled());
    await dialog.getByRole('button',{name:'暂不分模块'}).click(); await ready('multi.xlsx');
    assert.equal(previews.at(-1).module_id,'0');
    await select('slow.csv'); await pending;
    assert.ok(await confirm.isDisabled());
    assert.equal(await shown('multi.xlsx').isVisible(),false);
    await select('C.csv'); await ready('C.csv');
    hold(); await page.waitForLoadState('networkidle');
    assert.ok(await shown('C.csv').isVisible());
    assert.equal(await shown('slow.csv').isVisible(),false);
    await verifyLayout(); await shot('preview');
    await confirm.click();
    await page.locator('.write-confirm').getByText(/C\.csv/).waitFor();
    await page.locator('.write-confirm').getByRole('button',{name:'取消',exact:true}).click();
    await ready('C.csv');
    assert.deepEqual(writes,[]);
    await confirm.click();
    await page.getByRole('button',{name:'确认执行',exact:true}).click();
    await dialog.getByText(/导入完成/).first().waitFor();
    assert.deepEqual(writes.map(x=>x.name),['C.csv']);
    assert.equal(writes[0].library_id,'2');
    assert.equal(writes[0].token,'token-'+previews.length);
    assert.equal(await confirm.count(),0);
    await page.keyboard.press('Escape'); await dialog.waitFor({state:'hidden'});
    await open.click(); await dialog.waitFor();
    assert.ok(!await shown('C.csv').isVisible());
    await page.setViewportSize({width:375,height:680});
    await select('folder.csv');
    await dialog.getByText('没有模块的用例放在哪里？',{exact:true}).first().waitFor();
    await verifyLayout(); await shot('mobile');
    await select('conflict.csv'); await ready('conflict.csv');
    await confirm.click();
    await page.getByRole('button',{name:'确认执行',exact:true}).click();
    await dialog.getByText(/库内用例已变化/).waitFor();
    assert.ok(await confirm.isDisabled());
    await dialog.getByRole('button',{name:'重新分析',exact:true}).click(); await ready('conflict.csv');
    assert.equal(writes.length,2);
    assert.deepEqual(errors,[]);
    console.log('PASS smart import, prompts, sheet, source, column, module, library switch, stale response, cancellation, conflict, narrow screen');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
