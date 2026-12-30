// node --test tests/product-document.test.cjs，使用脱敏的归档结构，不依赖线上文件。
const {test}=require('node:test')
const assert=require('node:assert/strict')
const {parse}=require('../../frontend/product-document.js')

test('表格里的空行、跨行说明和末尾空列都保留，原始行号对应完整行',()=>{
  const body=['# 使用方案','','## Sheet1','| |A | B | C | D |','|--- |--- |--- |--- |---|',
    '| 1 | 权益 | 备注 | 实现 |  |','| 2 | 赠票 | 1.激活','2.到账','','下个周期 | 每季度',
    '调整一次 |  |','| 3 |','跨行标题 |  |  |  |','','说明文字'].join('\r\n')
  const blocks=parse(body)
  const t=blocks.find(b=>b.type==='table')
  assert.ok(t.sheet)
  assert.deepEqual(t.header,['','A','B','C','D'])
  assert.deepEqual(t.rows.map(r=>[r.start,r.end]),[[6,6],[7,11],[12,13]])
  assert.deepEqual(t.rows[1].cells,['2','赠票','1.激活\n2.到账\n\n下个周期','每季度\n调整一次',''])
  assert.equal(t.rows[2].cells[1],'跨行标题')
  assert.equal(blocks.at(-1).text,'说明文字')
  assert.equal(blocks.at(-1).start,15)
  assert.equal(parse(body,9).find(b=>b.type==='table').rows[1].column,2)
  assert.equal(parse(body,11).find(b=>b.type==='table').rows[1].column,3)
})
test('普通表支持对齐分隔符、转义竖线和可选边框，不把下一段吞进表格',()=>{
  const blocks=parse('字段 | 变更\n:--- | ---:\n名称 | A\\|B\n状态 | **启用**\n后续说明\n\n|名称|范围|\n|---|---|\n|退款|跨行\n描述|')
  assert.equal(blocks[0].sheet,false)
  assert.deepEqual(blocks[0].rows.map(r=>r.cells),[['名称','A|B'],['状态','**启用**']])
  assert.equal(blocks[1].text,'后续说明')
  assert.deepEqual(blocks.at(-1).rows[0].cells,['退款','跨行\n描述'])
})
test('残缺的单元格不破坏下一行或下一节，重复表头分开处理',()=>{
  const blocks=parse('| |A|B|\n|---|---|---|\n| 2 | 残缺\n| 3 | 新数据 | 0 |\n| 4 | 未结束\n\n## 下一节\n|字段|值|\n|---|---|\n|编号|42|')
  const tables=blocks.filter(b=>b.type==='table')
  assert.equal(tables.length,2)
  assert.deepEqual(tables[0].rows.map(r=>r.cells[0]),['2','3','4'])
  assert.deepEqual(tables[1].rows[0].cells,['编号','42'])
  assert.equal(tables[0].end,5)
})
test('问答切片重复的 Excel 表头不需要分隔行，普通文字和代码块里的竖线保持原样',()=>{
  assert.equal(parse('| |A|B|\n| 4 | 内容 | 说明 |')[0].type,'table')
  const blocks=parse('选项 A | B\n\n```\n|字段|含义|\n|---|---|\n|x|y|\n```')
  assert.ok(!blocks.some(b=>b.type==='table'))
})
const {imageParts}=require('../../frontend/product-document.js')
test('支持 Mermaid 围栏、原生图和独立流程图，跨行引用保留源行号',()=>{
  const body=['## 会员开卡','```mermaid','flowchart LR','A[开卡] -->|成功| B[生效]','```','',
    'graph TD','A --> B','','~~~mermaid','flowchart LR','%% @kone-diagram {"nodes":[],"edges":[]}','~~~',
    '## 说明','```txt','flowchart LR','A-->B','```'].join('\n')
  const blocks=parse(body,4)
  const charts=blocks.filter(b=>b.type==='diagram')
  assert.deepEqual(charts.map(b=>[b.start,b.end]),[[2,5],[7,8],[10,13]])
  assert.equal(charts[0].text,'flowchart LR\nA[开卡] -->|成功| B[生效]')
  assert.match(charts[2].text,/@kone-diagram/)
  assert.equal(blocks.find(b=>b.text==='说明').start,14)
  assert.equal(blocks.filter(b=>b.type==='table').length,0)
})
test('图片按文中顺序拆分，混排、同格多图、HTML 图片及语雀 bin 引用可识别',()=>{
  const text='步骤 ![表单](./files/a.png "标题")<br><img alt="示例" src="./img/p.bin" width="20" onerror="x"> 完成'
  const parts=imageParts(text)
  assert.deepEqual(parts.filter(p=>p.ref),[{ref:'./files/a.png',alt:'表单'},{ref:'./img/p.bin',alt:'示例'}])
  assert.equal(parts[0].text,'步骤 ')
  assert.equal(parts.at(-1).text,' 完成')
  assert.equal(imageParts('`![代码](a.png)` <img data-src="a.png">').some(p=>p.ref),false)
  assert.equal(imageParts('![图注](citation-media/123)').at(0).ref,'citation-media/123')
  assert.deepEqual(imageParts('![电话[已脱敏]示例](citation-media/a)'),[{ref:'citation-media/a',alt:'电话[已脱敏]示例'}])
})
