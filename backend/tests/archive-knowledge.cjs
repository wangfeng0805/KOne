// Browser verification for Archive Knowledge Search & Purification Center and Requirement Pool filters.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const root = path.resolve(__dirname, '../../frontend');

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_EXECUTABLE });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));

    const user = {
      id: 1,
      username: 'admin',
      display_name: '管理员',
      role: 'admin',
      agents: { kasiqa: { name: '测试 Agent' }, product: { name: '产品 Agent', readonly: true } },
    };

    const docs = [
      {
        id: 101, library_id: 1, source_key: 'yuque:prod:v2', source_type: 'yuque',
        repo: 'Antank产品文档', doc_type: 'PRD', is_release_log: false,
        title: '次卡转赠规则 V2', folder_path: '标准产品PRD / 会员卡', slug: 'v2', url: '',
        product: '会员卡', project: '', doc_updated_at: '2026-04-15T12:30:00+00:00',
        status: 'unverified', status_label: '待核验', deprecation_note: '',
        replaced_by_id: null, promoted_source_id: null, suspect_deprecated: false,
        linked_stories: [{ id: '6100', title: '次卡转赠升级', year: '2026', product: '【标准产品】会员卡', status: 'active', status_label: '激活', url: 'https://example.org/story-view-6100.html' }],
        snippet: '每张次卡只能转赠一次，24 小时前免手续费。', body_text: '每张次卡只能转赠一次，24 小时前免手续费。', char_count: 22,
      },
      {
        id: 102, library_id: 1, source_key: 'yuque:prod:v1', source_type: 'yuque',
        repo: 'Antank产品文档', doc_type: 'PRD', is_release_log: false,
        title: '次卡转赠规则 V1', folder_path: '标准产品PRD / 会员卡', slug: 'v1', url: '',
        product: '会员卡', project: '', doc_updated_at: '2024-05-10T10:00:00+00:00',
        status: 'partial_deprecated', status_label: '部分废弃', deprecation_note: '第 2 条手续费比例已废弃',
        replaced_by_id: null, promoted_source_id: null, suspect_deprecated: false,
        linked_stories: [], snippet: '每人只能转赠一次，固定扣 20% 手续费。', body_text: '每人只能转赠一次，固定扣 20% 手续费。', char_count: 19,
      },
    ];

    const poolQueries = [];
    let analyzePayload = null;
    let statusPatch = null, readingRequest;

    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      const p = url.pathname;
      const method = route.request().method();
      if (p === '/' || p.startsWith('/static/')) {
        return route.fulfill({ path: path.join(root, p === '/' ? 'index.html' : p.slice(8)) });
      }
      if (p === '/api/auth/me') return route.fulfill({ json: user });
      if (p === '/api/libraries') return route.fulfill({ json: [{ id: 1, name: '测试组标准产品测试用例库' }] });
      if (p === '/api/platform') return route.fulfill({ json: { agents: user.agents, spaces: [] } });
      if (p === '/api/meta') return route.fulfill({ json: { case_types: [], stages: [], statuses: { active: '正常' }, sources: {} } });
      if (p === '/api/libraries/1/modules') return route.fulfill({ json: [] });
      if (p === '/api/libraries/1/scope') return route.fulfill({ json: { projects: [], customers: [], tags: [] } });
      if (p === '/api/cases') return route.fulfill({ json: { items: [], total: 0 } });
      if (p === '/api/jobs') return route.fulfill({ json: [] });
      if (p === '/api/knowledge/search') {
        return route.fulfill({json:{items:[{kind:'image',attachment_id:77,title:'测试截图',score:1}]}});
      }
      if (p === '/api/enterprise/sources') return route.fulfill({ json: { can_manage: true, items: [], active: 0, options: {} } });
      if (p === '/api/enterprise/archive/stats') {
        return route.fulfill({
          json: {
            total: 2,
            by_status: { unverified: 1, verified: 0, partial_deprecated: 1, deprecated: 0 },
            release_logs: 10, suspect_deprecated: 0, promoted: 0,
            repos: [{ name: 'Antank产品文档', count: 2 }],
            doc_types: [{ name: 'PRD', count: 2 }],
            products: ['会员卡'], projects: [],
          },
        });
      }
      if (p === '/api/enterprise/archive/search') {
        return route.fulfill({ json: { items: docs, total: docs.length, page: 1, size: 15 } });
      }
      if (p === '/api/enterprise/archive/batch-reading') {
        readingRequest = route.request().postDataJSON();
        return route.fulfill({json:{queued:1,skipped:1,budget:0,batch:'fixture-batch'}});
      }
      if (p === '/api/enterprise/archive/batch-reading/fixture-batch') {
        return route.fulfill({json:{pending:0,failed:[],used:0,budget:0}});
      }
      if (p === '/api/enterprise/archive/101/reading') {
        return route.fulfill({json:{selected:'k',native:{edges:[],nodes:[],warnings:[]},design:{},
          images:[{key:'k',label:'转赠流程图',url:'/api/enterprise/archive/101/asset?ref=flow.png&library_id=1',
            graph:{text:'请核对转赠次数'},revision:1,status:'ready'}]}});
      }
      if (p === '/api/enterprise/archive/101' && method === 'GET') {
        return route.fulfill({
          json: {
            ...docs[0],
            body_text: '# 次卡转赠规则 V2\n\n![转赠流程图](./img/flow.png)\n\n每张次卡只能转赠一次。',
            local_images: [{ ref: './img/flow.png', alt: '转赠流程图', exists: true }],
            image_notes: '',
            replaced_by: null,
            promoted_source: null,
          },
        });
      }
      if (p === '/api/enterprise/archive/102' && method === 'GET') {
        return route.fulfill({json:{...docs[1],local_images:[]}});
      }
      if (p === '/api/enterprise/archive/101/asset' || p === '/api/attachments/77/file') {
        assert.equal(new URL(route.request().url()).searchParams.has('token'),false);
        assert.equal(route.request().headers().authorization,'Bearer fixture');
        // 1x1 valid transparent PNG
        const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64');
        return route.fulfill({ status: 200, contentType: 'image/png', body: png });
      }
      if (p === '/api/enterprise/features/file-options') {
        return route.fulfill({json:{product_groups:{标准产品:['会员卡']},product_modules:{会员卡:['次卡']}}});
      }
      if (p === '/api/enterprise/features/tree') {
        return route.fulfill({
          json: {
            products: [
              {
                product: '会员卡', category: '标准产品', module_id: 1, feature_count: 1, verified_count: 0, doc_count: 2, has_prd: true, spec_id: 501, direct_features: [],
                modules: [
                  {
                    module_name: '次卡', module_id: 2, doc_count: 2, has_prd: true, spec_id: 501,
                    features: [{ id: 501, name: '次卡', product: '会员卡', module_name: '次卡', status: 'draft', status_label: '待澄清', doc_count: 1, has_prd: true, prd_chars: 30 }],
                  },
                ],
              },
            ],
            feature_total: 1, verified_total: 0, archive_total: 2,
          },
        });
      }
      if (p === '/api/enterprise/features' && method === 'GET') {
        return route.fulfill({
          json: {
            items: [{ id: 501, name: '次卡', product: '会员卡', module_name: '次卡', status: 'draft', status_label: '待澄清', doc_count: 1, has_prd: true, prd_chars: 30 }],
          },
        });
      }
      if ((p === '/api/enterprise/features/501' && method === 'GET') || (p === '/api/enterprise/features/ensure-scope' && method === 'POST')) {
        return route.fulfill({
          json: {
            id: 501, library_id: 1, product: '会员卡', module_name: '次卡', name: '次卡',
            project: '', version: 'V2.0', status: 'draft', status_label: '待澄清',
            summary: '每张次卡仅限转赠一次', current_prd: '## 1. 规则\n每张次卡只能转赠一次。',
            clarification_notes: '', promoted_source: null, doc_count: 1,
            docs: [{ ...docs[0], relation: 'primary', relation_note: '', has_image_notes: false }],
            suggested_docs: [],
            stories: [{ external: '6100', title: '次卡转赠升级', kind: 'SR', project: '2026', product: '【标准产品】会员卡', status: 'active', opened_date: '2026-12-01', url: 'https://example.org/story-view-6100.html' }],
            cases: [{ id: 88, title: '次卡转赠后原持有人无法核销', priority: 1, status: 'active', product: '会员卡', module_name: '次卡', requirement_ids: '6100' }],
          },
        });
      }
      if (p === '/api/enterprise/features/501/synthesize' && method === 'POST') {
        return route.fulfill({json:{
          docs:[{index:1, id:101, title:docs[0].title, doc_updated_at:docs[0].doc_updated_at}],
          prior_prd:{kind:'prd', title:'次卡', location:'合成前的现行稿', usage:'context'},
          draft_prd:'每张次卡只能转赠一次 [文档1]。', warnings:[]
        }});
      }
      if (p === '/api/enterprise/archive/101/status' && method === 'PATCH') {
        statusPatch = route.request().postDataJSON();
        docs[0].status = statusPatch.status;
        return route.fulfill({ json: { ...docs[0], replaced_by: null, promoted_source: null } });
      }
      if (p === '/api/enterprise/archive/analyze' && method === 'POST') {
        analyzePayload = route.request().postDataJSON();
        return route.fulfill({
          json: {
            mode: analyzePayload.mode,
            question: analyzePayload.question || '',
            answer: 'V2 已将限制从「每人一次」调整为「每张次卡一次」[文档1][文档2]。',
            docs: docs.map((d, i) => ({ index: i + 1, id: d.id, title: d.title, doc_updated_at: d.doc_updated_at, status: d.status })),
            warnings: ['[文档1]《次卡转赠规则 V1》标记为部分废弃，已自动注入废弃批注'],
          },
        });
      }
      if (p === '/api/platform/requirement-pool') {
        poolQueries.push(Object.fromEntries(url.searchParams.entries()));
        return route.fulfill({
          json: {
            items: [
              {
                key: 'req:6004', external: '6004', kind: 'SR', title: '渠道分销批量导入导出',
                product: '【标准产品】营销百宝箱', project: '2026', executions: '924:营销百宝箱v2.5.4',
                story_status: 'reviewing', analysis: '', case_count: 0, job_count: 0,
                task_count: 0, done_count: 0, doc_count: 0, file_count: 0, pending_files: 0,
                doc_link_count: 1, updated_at: '2026-12-22T09:09:19',
              },
            ],
            total: 1, statuses: ['reviewing'], analyses: ['none'],
            projects: ['2026', '2025'], products: ['【标准产品】营销百宝箱'],
          },
        });
      }
      if (p === '/api/platform/requirement-pool/detail') {
        return route.fulfill({
          json: {
            key: 'req:6004', external: '6004', kind: 'SR', title: '渠道分销批量导入导出',
            product: '【标准产品】营销百宝箱', product_line: '【标准】会员营销', project: '2026',
            executions: '924:营销百宝箱v2.5.4', story_status: 'reviewing', stage: 'projected',
            priority: 3, opened_by: '郑赢营', opened_date: '2026-12-22 09:09:19', assigned_to: '叶且年',
            story_url: 'https://lengliwh.chandao.net/story-view-6004.html',
            description: '支持批量导入导出优惠规则', acceptance: '导出字段完整',
            external_links: { yuque: ['https://www.yuque.com/gebiao/kmdpen/abc'], feishu: [], figma: [], other: [] },
            imported_at: '2026-12-23T10:00:00', updated_at: '2026-12-22T09:09:19',
            case_count: 0, job_count: 0, cases: [], jobs: [], tasks: [], sources: [], files: [],
          },
        });
      }
      return route.fulfill({ json: {} });
    });

    await page.addInitScript(() => localStorage.setItem('tc_token', 'fixture'));
    await page.goto('http://fixture.test/');

    // 1. Navigate to 企业知识中心 and verify ArchiveKnowledge panel
    await page.locator('.workspace-nav').getByText('企业知识中心', { exact: true }).click();
    if(await page.getByRole('dialog',{name:'产品知识问答'}).isVisible()) await page.keyboard.press('Escape');
    const panel = page.locator('.ak-panel');
    await panel.getByText('历史文档搜索与纯化中心').waitFor();
    await panel.getByRole('button', { name: '次卡转赠规则 V2' }).waitFor();
    await panel.getByText('第 2 条手续费比例已废弃').waitFor();
    const query = page.getByPlaceholder(/输入关键词搜历史文档/);
    await query.fill('次卡');
    await query.press('Enter');
    const hit = page.locator('.knowledge-hit');
    await hit.locator('img[src^="blob:"]').waitFor();
    assert.equal(await hit.getByText(/打开原件/).getAttribute('href'),'#step-file/77');
    assert.equal(await hit.locator('[href*="token="],[src*="token="]').count(),0);
    await query.fill('');

    // Check two docs and invoke manual AI multi-version compare
    await panel.locator('.ak-card .el-checkbox').nth(0).click();
    await panel.locator('.ak-card .el-checkbox').nth(1).click();
    await panel.getByRole('button', {name:'批量解析'}).click();
    const reading = page.locator('.vr-modal:visible');
    await reading.getByRole('button', {name:'开始解析'}).click();
    await reading.getByText(/处理结束/).waitFor();
    assert.deepEqual(readingRequest,{ids:[101,102],library_id:1,budget:0});
    await page.keyboard.press('Escape');
    await reading.waitFor({state:'hidden'});
    await panel.getByRole('button', { name: '送入 AI 对比版本差异' }).click();
    await page.getByText('每张次卡一次').waitFor();
    assert.deepEqual(analyzePayload.doc_ids.sort(), [101, 102]);
    const receipt = page.locator('.aia-receipt:visible');
    await receipt.locator('summary').click();
    await receipt.getByText(/\[文档2\] 次卡转赠规则 V1/).waitFor();
    await page.keyboard.press('Escape');

    // A previously selected archive was replaced by its reviewed PRD while the list was open.
    Object.assign(docs[1], {retired_by_prd:true, status:'deprecated', deprecation_note:'仅保留历史记录'});
    // Quick mark V2 as verified
    const more = panel.locator('.ak-card').first().getByRole('button', { name: '更多', exact:true });
    await more.click();
    await page.getByRole('menuitem', { name: '标为现行' }).click();
    await page.waitForTimeout(200);
    assert.equal(statusPatch?.status, 'verified');
    const retired=panel.locator('.ak-card').filter({hasText:'次卡转赠规则 V1'});
    await retired.getByText('仅保留历史记录').waitFor();
    assert.match(await retired.innerText(),/已由评审版 PRD 取代/);
    assert.ok(await retired.getByRole('checkbox').isDisabled());
    await panel.locator('.ak-pickbar').getByText(/次卡转赠规则 V1/).waitFor({state:'hidden'});
    assert.match(await panel.locator('.ak-pickbar').innerText(),/已勾选 1 \/ 50/);
    await retired.getByRole('button',{name:'查看全文'}).click();
    const oldDetail=page.locator('.ak-detail:visible');
    await oldDetail.locator('.ak-detail-body').getByText(/固定扣 20% 手续费/).waitFor();
    assert.match(await oldDetail.innerText(),/已由评审版 PRD 取代/);
    assert.doesNotMatch(await oldDetail.innerText(),/保存纯化标定|勾选喂 AI|进入AI知识库/);
    assert.equal(await oldDetail.locator('.vr-open').count(),0);
    await page.keyboard.press('Escape');
    await oldDetail.waitFor({state:'hidden'});

    // Open V2 rich image detail drawer and verify local image tag + vision parse button
    await panel.getByRole('button', { name: '次卡转赠规则 V2' }).click();
    await page.getByText('视觉解析图片与流程图').waitFor();
    await page.locator('.ak-md-view img[src^="blob:"]').first().waitFor();
    assert.equal(await page.locator('.ak-md-view [href*="token="], .ak-md-view [src*="token="]').count(),0);
    await page.locator('.ak-detail-body .vr-open').click();
    await reading.locator('.vr-canvas img').waitFor();
    assert.equal(await reading.getByLabel('图片说明与业务规则').inputValue(),'请核对转赠次数');
    await page.keyboard.press('Escape');
    await reading.waitFor({state:'hidden'});
    await page.locator('.ak-detail-body').getByRole('button', {name:'编辑为 PRD'}).click();
    const copyDialog = page.getByRole('dialog', {name:'编辑为 PRD'});
    assert.equal(await copyDialog.getByLabel('文档标题').inputValue(), '次卡转赠规则 V2');
    await copyDialog.getByText('会员卡',{exact:true}).waitFor();
    await copyDialog.getByRole('button', {name:'取消'}).click();
    await page.keyboard.press('Escape');

    // Verify "进入AI知识库" button and bidirectional Product link on document card
    await more.click();
    await page.getByRole('menuitem', { name: '进入AI知识库' }).waitFor();
    await page.keyboard.press('Escape');
    await panel.getByRole('button', { name: '产品：会员卡' }).first().click();

    // Expand/click left Product -> Module node "次卡", verify scope bar + docs underneath, then open 4-tab Module PRD workspace
    await page.locator('.ft-nav').getByRole('button', { name: /次卡/ }).click();
    const fw = page.locator('.fw-panel');
    await fw.getByRole('heading', { name: '次卡' }).waitFor();
    await panel.getByRole('button', { name: '次卡转赠规则 V2' }).waitFor();
    await fw.getByRole('button', { name: /查看 \/ 编辑现行 PRD|维护 \/ AI 合成现行 PRD/ }).click();
    await fw.getByRole('button', { name:'AI 合成现行 PRD', exact:true }).click();
    const syn = page.getByRole('dialog', {name:/合成现行 PRD 初稿/});
    await syn.getByRole('button', {name:'开始合成初稿'}).click();
    await syn.locator('.aia-receipt summary').click();
    await syn.getByText(/\[文档1\] 次卡转赠规则 V2/).waitFor();
    await syn.getByText(/次卡 · 合成前的现行稿/).waitFor();
    assert.equal(await syn.locator('.aia-chip').count(), 2);
    await page.keyboard.press('Escape');
    await syn.waitFor({state:'hidden'});
    await fw.getByRole('tab', { name: /关联文档 \(1\)/ }).click();
    await fw.getByText('次卡转赠规则 V2').waitFor();
    await fw.getByRole('tab', { name: /关联禅道需求 \(1\)/ }).click();
    await fw.getByText('#6100 次卡转赠升级').waitFor();
    await fw.getByRole('tab', { name: /关联测试用例 \(1\)/ }).click();
    await fw.getByText('#88 次卡转赠后原持有人无法核销').waitFor();

    // 2. Navigate to 需求中心 and verify server-side SR filter & detail drawer external links
    await page.locator('.workspace-nav').getByText('需求中心', { exact: true }).click();
    await page.getByText('渠道分销批量导入导出').waitFor();
    await page.getByRole('button', { name: '研发需求', exact: true }).click();
    await page.waitForTimeout(200);
    assert.ok(poolQueries.some(q => q.kind === 'SR'), 'expected server-side kind=SR query');

    await page.getByRole('button', { name: '查看详情' }).first().click();
    await page.getByText('关联外部文档').waitFor();
    await page.getByText('https://www.yuque.com/gebiao/kmdpen/abc').waitFor();

    assert.deepEqual(errors, [], 'unexpected console/page errors: ' + errors.join('; '));
    console.log('archive-knowledge.cjs PASSED');
  } finally {
    await browser.close();
  }
})();
