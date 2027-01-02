// Regression: clicking other jobs in the sidebar while the current job is running
// (e.g. downloading/parsing attachments or streaming) opens the other job in an idle/new
// assistant tab while keeping the running job alive in its original assistant tab.
const assert = require('node:assert/strict')
const path = require('node:path')
const { chromium } = require('playwright')

const ui = path.resolve(__dirname, '../../frontend')
const storyCard = {
  job_id: 'job-a',
  type: 'zentao_story',
  _phase: 'done',
  story: { id: 1225, title: '南天荟停车场对接', product: '停车系统' },
  tasks: [],
  sources: [
    {
      title: '禅道需求 #1225',
      url: 'https://fixture.test/story/1225',
      source_type: 'zentao_story',
      status: 'ok',
      chars: 500,
      files: [
        {
          key: 'z1',
          name: '富士智能云平台第三方对接文档V2.1.2.docx',
          size: '10.1 MB',
          bytes: 10590617,
          status: 'pending',
        },
      ],
    },
  ],
  taskSources: [],
  attachment_ids: [1],
  meta: {},
}
const jobA = {
  id: 'job-a',
  title: '#1225 南天荟停车场对接',
  status: 'tasks',
  updated_at: '2027-01-02T18:20:00',
  messages: [{ role: 'bot', text: '已读取需求', cards: [storyCard] }],
}
const jobB = {
  id: 'job-b',
  title: '#4482 西九邮件对接',
  status: 'decision',
  updated_at: '2027-01-02T16:19:00',
  messages: [{ role: 'bot', text: '西九邮件对接已就绪', cards: [] }],
}

;(async () => {
  const browser = await chromium.launch({ headless: true, executablePath: process.env.CHROMIUM_EXECUTABLE })
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 920 } })
    page.setDefaultTimeout(6000)
    const errors = []
    page.on('pageerror', e => errors.push(e.message))

    let finishDownload
    await page.route('**/*', async route => {
      const req = route.request()
      const { pathname } = new URL(req.url())
      if (pathname === '/' || pathname.startsWith('/static/')) {
        return route.fulfill({ path: path.join(ui, pathname === '/' ? 'index.html' : pathname.slice(8)) })
      }
      if (pathname === '/api/jobs/job-a/review-files' && req.method() === 'POST') {
        await new Promise(resolve => { finishDownload = resolve })
        return route.fulfill({
          json: {
            sources: [
              {
                ...storyCard.sources[0],
                files: [{ ...storyCard.sources[0].files[0], status: 'ok', chars: 4200 }],
              },
            ],
            taskSources: [],
            attachment_ids: [1, 2],
          },
        })
      }
      const replies = {
        '/api/auth/me': { id: 1, username: 'qa', agents: { kasiqa: { name: '测试助手' } } },
        '/api/libraries': [{ id: 1 }],
        '/api/meta': {},
        '/api/libraries/1/modules': [],
        '/api/integrations/status': { zentao: true },
        '/api/cases': { items: [], total: 0 },
        '/api/jobs': [jobA, jobB],
        '/api/jobs/job-a': jobA,
        '/api/jobs/job-b': jobB,
      }
      return route.fulfill({ json: replies[pathname] || {} })
    })

    await page.addInitScript(() => {
      localStorage.setItem('tc_token', 'fixture')
      localStorage.setItem('kasi.uiStyle', 'ai')
    })

    await page.goto('http://fixture.test/')
    await page.getByRole('button', { name: '打开小卡助手', exact: true }).click()
    const rowA = page.locator('.job-row').filter({ hasText: '#1225' })
    const rowB = page.locator('.job-row').filter({ hasText: '#4482' })
    await rowA.click()
    await page.getByText('富士智能云平台第三方对接文档V2.1.2.docx', { exact: true }).waitFor()
    await page.locator('#review-files-job-a input[type=checkbox]').first().check()

    // Start downloading attachment in Job A (remains in-flight until finishDownload is called).
    await page.getByRole('button', { name: '下载并解析所选禅道附件' }).click()
    await page.locator('.el-message-box__btns .el-button--primary').click()
    await page.waitForFunction(() => document.querySelectorAll('.employee-select').length === 1)

    // While Job A is running, Job B in the sidebar and "+ 添加助手" MUST remain clickable.
    assert.equal(await rowB.isDisabled(), false)
    assert.equal(await page.getByRole('button', { name: /添加助手/ }).isDisabled(), false)
    await page.locator('.employee-select').first().filter({ hasText: '工作中' }).waitFor()

    // Click Job B while Job A is still downloading: opens Job B in a second assistant tab.
    await rowB.click()
    await page.getByText('西九邮件对接已就绪', { exact: true }).waitFor()
    assert.equal(await page.locator('.employee-select').count(), 2)
    assert.equal(await rowB.evaluate(el => el.classList.contains('current')), true)

    // Resolve Job A's attachment download in the background while viewing Job B.
    finishDownload()
    await page.waitForFunction(() => !document.querySelector('.employee-select')?.innerText.includes('工作中'))
    // Job B stays visible and undisturbed.
    assert.equal(await page.getByText('西九邮件对接已就绪', { exact: true }).isVisible(), true)

    // Clicking Job A in the sidebar switches back to Assistant 1 with the parsed attachment!
    await rowA.click()
    await page.getByText('已处理', { exact: true }).waitFor()
    assert.equal(await page.locator('.employee-select').count(), 2)
    assert.deepEqual(errors, [])
    console.log('PASS switching to other jobs while current job is running preserves background work')
  } finally {
    await browser.close()
  }
})().catch(e => {
  console.error(e)
  process.exitCode = 1
})
