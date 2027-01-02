// Exercise the production Vue component without modifying anyone's server settings.
const assert = require('node:assert/strict')
const path = require('node:path')
const {chromium} = require('playwright')
const asset = file => path.resolve(__dirname, '../../frontend', file)

;(async () => {
  const browser = await chromium.launch({headless: true, executablePath: process.env.CHROMIUM_EXECUTABLE})
  try {
    const page = await browser.newPage({viewport: {width: 960, height: 580}})
    page.setDefaultTimeout(3000)
    const errors = []
    page.on('pageerror', err => errors.push(err.message))
    await page.setContent('<div id="app"></div>')
    await page.addScriptTag({path: asset('vendor/vue.global.prod.js')})
    await page.addScriptTag({path: asset('context-policy.js')})
    await page.addStyleTag({path: asset('context-policy.css')})
    await page.evaluate(() => {
      window.policy = {active_days: 180, history_days: 365, knowledge_days: 0, experience_days: 0, revision: 0}
      window.calls = []
      const api = async (url, options = {}) => {
        window.calls.push([url, options.method || 'GET'])
        if (options.method === 'PUT') {
          if (options.json.revision !== window.policy.revision) {
            throw Object.assign(new Error('其他管理员已更新策略'), {status: 409})
          }
          window.policy = {...options.json, revision: window.policy.revision + 1}
        }
        return {...window.policy}
      }
      Vue.createApp(window.ContextPolicy, {api, onSaved: value => { window.saved = value }}).mount('#app')
    })
    const active = page.locator('[name="active_days"]')
    const save = page.getByRole('button', {name: '保存策略'})
    assert.ok(await page.getByText(/最近.*最长支持一年/).isVisible())
    assert.ok(await page.getByText(/完整历史.*较短.*按.*完整历史/).isVisible())
    assert.equal(await active.inputValue(), '180')
    assert.ok(await save.isDisabled())
    await active.fill('366')
    assert.match(await page.getByRole('alert').textContent(), /完整历史/)
    assert.ok(await save.isDisabled())
    await active.fill('120')
    const history = page.locator('[name="history_days"]')
    await history.fill('180')
    assert.ok(await page.getByText(/无法恢复/).isVisible())
    await history.fill('365')
    assert.ok(await page.getByText(/无法恢复/).isHidden())
    await page.locator('[name="knowledge_days"]').fill('90')
    await save.click()
    await page.getByText('策略已保存').waitFor()
    assert.deepEqual(await page.evaluate(() => window.saved), {
      active_days: 120, history_days: 365, knowledge_days: 90, experience_days: 0, revision: 1
    })
    assert.deepEqual(await page.evaluate(() => window.calls), [
      ['/api/home/context-policy', 'GET'], ['/api/home/context-policy', 'PUT']
    ])
    await page.getByRole('button', {name: '恢复默认'}).click()
    assert.equal(await active.inputValue(), '180')
    assert.equal(await page.evaluate(() => window.policy.active_days), 120)
    await page.evaluate(() => { window.policy.revision++; window.policy.active_days = 150 })
    await save.click()
    assert.match(await page.getByRole('alert').textContent(), /其他管理员/)
    assert.ok(await save.isDisabled())
    await page.getByRole('button', {name: '重新加载'}).click()
    assert.equal(await active.inputValue(), '150')
    await page.setViewportSize({width: 360, height: 760})
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    assert.deepEqual(errors, [])
    console.log('Context policy form, validation, restore, conflict and narrow viewport passed')
  } finally {
    await browser.close()
  }
})().catch(error => { console.error(error); process.exitCode = 1 })
