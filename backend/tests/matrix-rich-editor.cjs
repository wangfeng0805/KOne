// Regression: product rules render formatted Markdown (headings, tables, images without raw <font>),
// manual points can be deleted (not only excluded), and the modal editor supports multi-line steps
// with screenshot/attachment upload, preview and copy.
const assert = require('node:assert/strict')
const path = require('node:path')
const { chromium } = require('playwright')

const ui = path.resolve(__dirname, '../../frontend')
const pngBytes = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
  'base64',
)

;(async () => {
  const browser = await chromium.launch({ headless: true, executablePath: process.env.CHROMIUM_EXECUTABLE })
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 920 } })
    page.setDefaultTimeout(6000)
    const errors = []
    page.on('pageerror', e => errors.push(e.message))

    const coverage = {
      job_id: 'm1',
      type: 'coverage',
      revision: 1,
      cursor: 2,
      total_parts: 2,
      analysis: { status: 'completed', batches: 1 },
      items: [
        {
          id: 'T01',
          rule_id: 'R01',
          dimension: '功能',
          source: '需求原文',
          point: '深富士停车场系统对接',
          action: '新增',
          selected: true,
          candidates: [],
          case_ids: [],
          evidence_ids: [],
          sources: [
            {
              id: 'ek:219:1:173',
              title: '219 停车系统V2.0',
              location: '第 173 行',
              revision: 1,
              local_url: '/api/enterprise/product-citations/ek:219:1:173',
              images: [
                {
                  ref: 'citation-media/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
                  alt: '车道管理截图',
                  url: '/api/enterprise/product-citations/ek:219:1:173/images/0123456789abcdef0123456789abcdef',
                },
              ],
              text: [
                '## 停车系统',
                '![车道管理截图](citation-media/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa)',
                '| 字段名称 | 字段类型 | 说明 |',
                '| --- | --- | --- |',
                '| <font style="color:#101010;">供应商的停车场编号</font> | 文本 | 必填 |',
                '',
                '| | A | B | C | D | E |',
                '| 12 | 停车场管理 | 位置调换 | | | |',
                '',
                'klsm@2024 | 刘彬 | 待修改 | 接口需要配置权限',
              ].join('\n'),
            },
          ],
        },
        {
          id: 'T02',
          rule_id: 'R02',
          dimension: '人工补录',
          source: '人工补录',
          manual: true,
          point: '已保存的补录测试点',
          action: '新增',
          selected: true,
          candidates: [],
          case_ids: [],
          evidence_ids: [],
          sources: [],
        },
      ],
    }

    const job = {
      id: 'm1',
      title: '#1225 停车场系统对接',
      status: 'coverage',
      messages: [
        { role: 'bot', text: '请确认范围', cards: [coverage] },
      ],
    }

    await page.route('**/*', route => {
      const req = route.request()
      const { pathname } = new URL(req.url())
      if (pathname === '/' || pathname.startsWith('/static/')) {
        return route.fulfill({ path: path.join(ui, pathname === '/' ? 'index.html' : pathname.slice(8)) })
      }
      if (pathname === '/api/enterprise/product-citations/ek:219:1:173/images/0123456789abcdef0123456789abcdef') {
        return route.fulfill({ body: pngBytes, contentType: 'image/png' })
      }
      if (pathname === '/api/attachments' && req.method() === 'POST') {
        return route.fulfill({
          json: { id: 88, filename: 'step-shot.png', mime_type: 'image/png', size_bytes: pngBytes.length },
        })
      }
      if (pathname === '/api/attachments/88/file') {
        return route.fulfill({ body: pngBytes, contentType: 'image/png' })
      }
      if (pathname === '/api/jobs/m1/matrix/elaborate' && req.method() === 'POST') {
        return route.fulfill({
          json: {
            business_object: '停车场车道配置',
            precondition: '已开通车道管理权限',
            operation: '1. 打开停车场管理\n2. 核对车道配置',
            expected: '1. 页面正常展示车道配置\n2. 保存后刷新回显一致',
            clarification: '',
            steps: [
              { step: '打开停车场管理', expected: '页面正常展示车道配置' },
              { step: '核对车道配置', expected: '保存后刷新回显一致' },
            ],
          },
        })
      }
      const replies = {
        '/api/auth/me': { id: 1, username: 'qa', role: 'admin', transfer: { download: true }, agents: { kasiqa: { name: '测试助手' } } },
        '/api/libraries': [{ id: 1 }],
        '/api/libraries/1/modules': [],
        '/api/libraries/1/scope': { projects: [], customers: [], tags: [] },
        '/api/meta': { case_types: [], stages: [], statuses: { active: '正常' }, sources: {} },
        '/api/integrations/status': { zentao: true },
        '/api/cases': { items: [], total: 0 },
        '/api/jobs': [job],
        '/api/jobs/m1': job,
      }
      return route.fulfill({ json: replies[pathname] || {} })
    })

    await page.addInitScript(() => {
      localStorage.setItem('tc_token', 'fixture')
      localStorage.setItem('kasi.uiStyle', 'ai')
    })

    await page.goto('http://fixture.test/')
    await page.getByRole('button', { name: '打开小卡助手', exact: true }).click()
    await page.locator('.job-row').filter({ hasText: '#1225' }).click()

    // 1. Product rules format headings, tables, images and strip <font>.
    const row1 = page.locator('.cr-row[data-point="T01"]')
    await row1.waitFor()
    await row1.getByText(/产品规则 1 条/).click()
    const rich = row1.locator('.cr-rich')
    await rich.locator('h2').getByText('停车系统', { exact: true }).waitFor()
    await rich.locator('table td').getByText('供应商的停车场编号', { exact: true }).waitFor()
    await rich.locator('table td').getByText('接口需要配置权限', { exact: true }).waitFor()
    assert.equal(await rich.locator('table.pq-sheet thead th').count(), 3)
    assert.doesNotMatch(await rich.innerText(), /##|<font|\|\s*---|klsm@2024\s*\|/)
    await rich.locator('img').waitFor()

    // 2. Saved manual point T02 has a direct Delete button and removes the row.
    const row2 = page.locator('.cr-row[data-point="T02"]')
    await row2.getByRole('button', { name: '删除', exact: true }).click()
    assert.equal(await page.locator('.cr-row[data-point="T02"]').count(), 0)

    // 3. Friendly Zentao-style "细化测试点" modal editor supports AI auto-elaboration, multi-row steps + attachments with copy & preview.
    await row1.getByRole('button', { name: '弹窗细化' }).click()
    const dlg = page.locator('.cr-editor-dialog:visible')
    await dlg.waitFor()
    await dlg.getByRole('button', { name: /AI 自动细化/ }).click()
    await page.waitForFunction(() => document.querySelectorAll('.cr-editor-dialog .zt-steps-row').length === 2)
    assert.equal(await dlg.locator('.zt-steps-row textarea').first().inputValue(), '打开停车场管理')
    assert.equal(await dlg.locator('.zt-steps-row textarea').nth(1).inputValue(), '页面正常展示车道配置')
    await dlg.locator('.zt-step-btn[aria-label="新增步骤"]').first().click()
    assert.equal(await dlg.locator('.zt-steps-row').count(), 3)
    const [chooser] = await Promise.all([
      page.waitForEvent('filechooser'),
      dlg.locator('.zt-dropzone').click(),
    ])
    await chooser.setFiles({ name: 'step-shot.png', mimeType: 'image/png', buffer: pngBytes })
    await dlg.getByText('step-shot.png', { exact: true }).waitFor()
    await dlg.locator('img').waitFor()
    await dlg.getByRole('button', { name: '保存并返回' }).click()
    await dlg.waitFor({ state: 'hidden' })
    assert.deepEqual(errors, [])
    console.log('PASS product rule markdown/tables/images, manual point deletion, and modal step editor with attachments')
  } finally {
    await browser.close()
  }
})().catch(e => {
  console.error(e)
  process.exitCode = 1
})
