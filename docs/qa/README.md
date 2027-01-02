# KASI ONE 自身质量保证与测试用例库（QA Index）

> **定位**：用 KOne 管 KOne（Dogfooding）。本目录将 `docs/prd/` 中的每条产品规则与自动化测试文件、人工/真实联调回归用例以及 AI 离线评测集打通，防止迭代回归并持续度量 AI 生成质量。

## 三层测试资产结构

| 层级 | 文件 / 位置 | 解决什么问题 | 运行 / 使用方式 |
|---|---|---|---|
| **L1 自动化契约与 UI 回归** | `backend/tests/test_*.py`<br>`backend/tests/*.cjs` | 保障接口、权限、事务、调度、状态机与前端交互不退化（使用独立临时 SQLite 与模拟外部响应） | 见下方命令；详细映射见 [rule-coverage-matrix.md](rule-coverage-matrix.md) |
| **L2 平台功能与真实联调回归库** | [regression-cases.md](regression-cases.md)<br>[kasi-one-regression-cases.xlsx](kasi-one-regression-cases.xlsx) | 覆盖 Mock 测不到的真实禅道、Chrome 语雀扩展 1.5.1、Ollama、DeepSeek 与 OpenAI 的模式切换和场景联调、并发冲突、重启恢复与迁移验收 | 可直接通过 KOne 界面「导入 → Excel 导入」导入到独立的 `KASI ONE 平台测试用例库` 中日常维护与回归 |
| **L3 AI 质量离线评测集（Eval Set）** | [eval-set-guide.md](eval-set-guide.md)<br>`backend/scripts/evaluate_history.py` | 每次改 Prompt、换模型（Qwen / DeepSeek / GPT）或泛化精简规则时，量化对比规则遗漏率、误复用率、引文支持度与改稿率 | 结合脱敏黄金样本与离线评测脚本执行 |

## 隔离测试安全运行命令

首页「我的项目」用例 `KONE-REG-285` 至 `KONE-REG-290` 使用独立测试库。创建未关联研发项目的「会员卡相关」，准备两份可以单独选择的样例文件、一个不选的同级文件和两个互不包含的临时目录。分别写入可核对的虚构规则。自动化用模拟的系统选择和模型响应，另在个人测试设备核验系统多选、浏览器本地网络权限和本地助手升级。禁止使用业务目录或把实际文件发送给模型。

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_home_local.py tests/test_workspace_index.py tests/test_workspace_device.py tests/test_home_context.py tests/test_operation_guide.py tests/test_guide_updates.py)
env -u DATABASE_URL KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/home-local.cjs
node backend/tests/home-context.cjs
node backend/tests/operation-guide.cjs
```

首页通用技能用例 `KONE-REG-297` 至 `KONE-REG-305` 验证推荐、选择、任务隔离、模型授权和委派。第 297 条区分浏览器本地匹配技能与工作台查找参考资料的请求。第 304 条同时核对混合模式下的交互路由、流式进度、停止、超时后手动重试及账号额度。第 305 条沿用上面的「会员卡相关」样例，核对点击「确认发送给 AI」之前没有模型请求。用 `KONE-REG-28`、`KONE-REG-29` 核对 14 个模型场景的默认值、推荐搭配及重置。与 `KONE-REG-108`、`KONE-REG-236` 一起复核个人指令和纯研发账号的入口。请从仓库根目录运行，使用临时库、虚构资料和模拟模型。真实模型能否按步骤回答需在获准环境单独核对。

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_work_skills.py tests/test_work_skills_handoff.py tests/test_product_workspace.py tests/test_operation_guide.py tests/test_guide_updates.py tests/test_guide_impact.py)
env -u DATABASE_URL KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/home-skills.cjs
```

产品工作空间用例 `KONE-REG-277` 至 `KONE-REG-284` 只用隔离测试库和本机临时资料。产品、研发、测试各用独立账号，沿用同一「订单管理」产品。浏览器自动化用临时目录代替系统选择器。真实系统文件夹授权、浏览器本地网络权限与云端发送须单独复核，使用脱敏样本，未联调时明确标注。仓库根目录运行以下命令。

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_workspace_index.py tests/test_workspace_device.py tests/test_product_workspace.py)
node --test backend/tests/product-workspace.test.cjs
env -u DATABASE_URL KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/product-workspace.cjs
```

测试执行试点覆盖 `KONE-REG-35` 和 `KONE-REG-242` 至 `KONE-REG-247`。在仓库根目录用独立测试库运行以下回归。自动化只使用模拟站点和模拟外部响应。正式联调前按[执行器说明](../transfer-runner.md)和[禅道缺陷说明](../pilot-defects.md)准备专用测试环境、虚构账号和隔离测试产品。手工验证时分别保留批次、证据、原计划状态和 Bug 编号。未接入获准测试站或禅道测试产品时，分别标明未验证的环节，模拟记录不能替代实测。

`KONE-REG-257` 至 `KONE-REG-268` 覆盖测试看板、报告签核、证据导出、飞书归档及资产复用。用不同账号和资料库准备同范围的重叠批次，核对计划中尚未入批和修订变化的用例。用旧版报告核对 ZIP 与脱敏截图，分别撤销「下载原件」和「导出用例」权限。真实归档仅用[获准的飞书测试文件夹](../report-archive.md)，记下核验结果。超时和回读不符用模拟响应测试。按[测试资产说明](../execution-assets.md)核对规则审核与受控脚本复用。没有外部联调条件时注明对应未验证项。

```bash
unset DATABASE_URL
KASIQA_TEST_MODE=1 .venv/bin/python -B -m pytest -q backend/tests/test_execution_center.py backend/tests/test_execution_runner.py backend/tests/test_pilot_defects.py backend/tests/test_execution_scope.py backend/tests/test_execution_reports.py backend/tests/test_report_archive.py backend/tests/test_execution_assets.py backend/tests/test_operation_guide.py backend/tests/test_guide_updates.py
node --test backend/runner/transfer.test.cjs backend/runner/cli.test.cjs
KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/execution-center.cjs
KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/execution-reports.cjs
```

独立演示站回归覆盖 `R-GOV-19` 和 `KONE-REG-241`。在仓库根目录执行 `KASIQA_TEST_MODE=1 .venv/bin/python -B -m pytest -q backend/tests/test_demo*.py`，再用 `node backend/tests/demo-workspace.cjs` 验证两个独立会话。浏览器测试会启动仅本机可访问的随机端口，核对五个角色、三个首页入口、管理员取消和确认清理、重新启动及前一场口令失效。每个会话均使用新建临时目录。

> 严禁在设置业务 `DATABASE_URL` 的环境下运行自动化测试（`config.py` 与 `db.py` 已内置硬拦截）。

```bash
# 1. 全量后端 pytest 回归（独立临时 SQLite，约 34 秒）
cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q

# 2. 操作指引专项回归（按 AGENTS.md 要求每次用户可见改动必跑）
cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_operation_guide.py tests/test_guide_updates.py tests/test_guide_impact.py

# 3. 单个 Playwright 浏览器回归示例（指定本机 Chrome）
KASI_PYTHON="$PWD/.venv/bin/python" \
CHROMIUM_EXECUTABLE='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' \
node backend/tests/p0-workbench.cjs
```

## 模型切换与对比评测

`KONE-REG-28`、`KONE-REG-29` 和 `KONE-REG-32` 覆盖本地、混合、云端和 ChatGPT 四种模式。用管理员和普通成员分别验证配置权限、推荐搭配、场景改选与重置。用不同的模拟密钥和同一份脱敏样本核对评测请求、返回结果、用量和费用。取消评测后检查没有后续调用，评测前后核对业务任务和路由配置未变化。

再按 `KONE-REG-227` 和 `KONE-REG-228` 分别核对云端传输、任务图片和操作指引截图的授权。关闭云端传输后，单次同意不能使截图、评测样本或远程向量请求发往外部。

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_chatgpt_runtime.py tests/test_model_settings.py tests/test_model_evaluation.py tests/test_model_billing.py tests/test_gateway_safety.py)
node backend/tests/model-modes.cjs
node backend/tests/model-settings.cjs
node backend/tests/model-metrics.cjs
node backend/tests/operation-guide.cjs
```

## 一期真实资料试点的 P0 复验

请按[回归用例](regression-cases.md)的步骤逐项保留版本、操作、返回码和脱敏结果。三组模拟都在隔离库中执行。模拟通过不能代替业务验收。缺少同版资料、签认、测试授权或必要回读时，记为阻塞。

- `KONE-REG-326` 用 #4482 邮件配置的结构构造虚构字段。分别核对请求、工具回显、旧附件与矩阵拦截、用例详情和导出。存量检查只记录命中范围，不尝试登录、发送邮件或打印凭据。
- `KONE-REG-327` 结合 `KONE-REG-244`、`KONE-REG-266` 区分保存前旧提示、本次成功提示和重开后提示。缺提示与取证中断分别判失败与阻塞。实测只用授权站点和专用测试卡，人工确认保存一次，缺证先核查记录。
- `KONE-REG-328` 结合 `KONE-REG-316` 用 #1225 博思高 T04 分别核对无标题引文和明示验收条款。另测错误条件、同义改写及修订失效。其他供应商须独立核验。
- `KONE-REG-329` 用虚构配置核对旧用例与知识检索。检查查询词、文件尾部、来源链接及已缓存片段，同时保留无敏感值的对照文档。记录是否发起向量化，勿记录字段原值。
- `KONE-REG-330` 仿 #1225 附件 7 和 190 准备合并单元格、截断预览及登记字数。区分已核实的同版正文、未核对的内嵌图片与尚未读全的尾部。保留旧审核快照。
- `KONE-REG-331` 固定同一份脱敏输入、模型和审核阶段，分别核对两组配置、同编号缴费规则和成功记录。按来源及条件、结果核对引文，勿按测试点编号配对。待确认、回退和缺引文项单列，模型提取与人工补齐分开统计。

在仓库根目录使用 Node.js 20 或更高版本运行。

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_configuration_credentials.py tests/test_credential_quarantine.py tests/test_cited_assertions.py tests/test_generation_evidence.py tests/test_execution_runner.py tests/test_execution_center.py tests/test_execution_assets.py)
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_legacy_app_tokens.py tests/test_knowledge.py tests/test_word_snapshot.py tests/test_evidence_extraction.py)
node --test backend/runner/*.test.cjs
env -u DATABASE_URL KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/execution-center.cjs
env -u DATABASE_URL KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/task-materials.cjs
env -u DATABASE_URL KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/decision-exclusions.cjs
```

## AI 安全与知识访问

`KONE-REG-221` 至 `KONE-REG-232` 覆盖岗位、下载与导出、业务范围、指令干扰、工具权限、模型脱敏、云端传输、安全事件和知识策略。使用临时库中的模拟资料和虚构身份。用仅问答成员和获原文权限的成员对照，验证更换文档修订和撤回授权后重新提问、重新打开引用和模型重试。切勿用真实密钥、客户截图或真实全库导出验证。

复测既有用例时，先为执行导出的测试账号授予「导出用例」。预览、下载步骤附件和查看归档配图的测试账号须获「下载原件」，涉及项目资料的账号还须获该项目的原文权限。撤权后用原会话和旧链接再次核对。

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_ai_safety.py tests/test_knowledge_acl.py tests/test_gateway_safety.py tests/test_transfer_permissions.py tests/test_enterprise.py tests/test_product_citations.py tests/test_operation_guide.py tests/test_guide_updates.py)
node backend/tests/ai-security.cjs
node backend/tests/knowledge-access.cjs
node backend/tests/transfer-permissions.cjs
node backend/tests/operation-guide.cjs
```

## 首页工作侧栏、上下文保留与推荐参考

`KONE-REG-109`、`KONE-REG-269` 至 `KONE-REG-276`、`KONE-REG-290` 覆盖左侧「最近」、任务详情、个人项目、续接、复用和管理员策略。检查首页输入区、「常用工具」与「全部功能」均无独立历史弹窗入口。「最近」标题右侧同一行显示「最长支持一年」及刷新按钮。固定时间核对 365 天边界和较短的完整历史期限，准备跨三批的记录验证滚动追加、失败重试和筛选。用独立测试库准备两个成员、两个管理员、可撤权的研发项目、不同活动时间的任务及已审核与待审核的测试资产。仅使用虚构材料，不调真实模型。分别检查原业务记录、历史索引和可续接内容，变更保留天数后复查推荐与原始资料。

新增的 `KONE-REG-291` 至 `KONE-REG-296` 核对新任务推荐与确认复用。准备同名跨项目任务、不同版本的测试经验和 30 天前的项目知识，检查初次预览、确认后重开、失效重选和手动插入。用模拟请求核对发送内容，分开记录任务数量、草稿编号、引用及原记录。

在仓库根目录运行以下隔离测试。

```bash
(
  set -e
  (cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_home_context.py tests/test_context_policy.py tests/test_context_suggestions.py tests/test_operation_guide.py)
  for scenario in home-context home-recent home-width context-policy context-suggestions operation-guide
  do
    env -u DATABASE_URL KASIQA_TEST_MODE=1 KASI_PYTHON="$PWD/.venv/bin/python" node "backend/tests/$scenario.cjs"
  done
)
```

## 首页常用操作与产品知识问答

`KONE-REG-149` 用测试账号在桌面和 360 像素宽的手机上核对「继续对话」「需求池」「用例库」「知识库」「更多操作」同排显示，分别验证跳转。纯产品账号只显示「需求池」「知识库」「更多操作」，纯研发账号只显示「更多操作」。展开菜单，核对「快捷提问」首项为「查研发进度」，「常用页面」只提供研发决策驾驶舱。选择预设问题只提交该问题，草稿保留。有对话卡片、附件或选用文档技能时，整组快捷提问隐藏，直达按钮和常用页面仍可用。

`KONE-REG-216` 至 `KONE-REG-220` 使用隔离库、不同岗位的账号、模拟禅道和私有对象存储。选用无客户项目的标准产品资料，把当前修订设为公开并授权 AI 和产品助手。保留未公开、仅一项授权、未分类、定制和已撤权样本作对照。单独检查云端传输授权和仅问答账号的摘要范围。延迟模型响应，核对回答前的步骤、引用本地原文与来源，检查写用例和写 PRD 的确认点、项目隔离和跨周版本。

`KONE-REG-218` 用宽表格和多行单元格复现原文排版问题。引用落在单元格第二行时，检查「定位引用」能否高亮正确的表格行，并对照「原文」。在引用和本地原文分别检查可用的禅道原链接，另测只有编号、占位链接和仅问答账号。外部链接用模拟页面核对新窗口和目标地址，真实源站的登录与访问权限另验。

为同一引用准备含本地配图的正文与表格，分别核对私有 OSS 和未迁移的存储。用不同图片区分锁定的 PRD 评审版、新草稿和评论，验证只显示所引版本的正文配图。点击图片、原生流程图和支持的 Mermaid 流程图，检查缩放和 Esc 返回。缺图或外链不能妨碍阅读正文，不支持的流程图可回查源码。模拟仅有摘要、撤权和换版，复查旧预览地址无法复用。另用 `KONE-REG-216` 验证上传附件仍只用提取的文字，回填历史问题不带附件。

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_product_stream.py tests/test_product_citations.py tests/test_prd_publication.py tests/test_home_prd_job.py tests/test_home_requests.py tests/test_operation_guide.py tests/test_guide_updates.py)
env -u DATABASE_URL KASIQA_TEST_MODE=1 KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/home-shortcuts.cjs
node backend/tests/home-prd-upload.cjs
node --test backend/tests/product-document.test.cjs
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_svg_preview.py)
node backend/tests/product-flows.cjs
node backend/tests/workspace-assistant.cjs
node backend/tests/operation-guide.cjs
```

## 首页、平台管理与全部功能

`KONE-REG-233` 至 `KONE-REG-236` 覆盖两种风格下返回首页、个人设置、用户与角色、权限管理、安全事件、AI 调用与反馈、AI 效能评估，以及按新旧名称搜索入口。按[回归步骤](regression-cases.md)在同一浏览器切换管理员、测试、纯产品和纯研发账号，逐一核对菜单、需求中心的默认页面、可用操作和数据范围。在隔离库运行 `backend/tests/navigation.cjs`，配合 `simple-workspace.cjs`、`model-metrics.cjs` 和 `test_workbench_roles.py` 验证搜索、统计及服务端鉴权。

## 统一需求全景

`KONE-REG-237` 至 `KONE-REG-240` 对应 `R-WS-34`、`R-WS-35`。在隔离库准备同号本地与禅道需求、不同库同号记录、未编号的本人分析、跨团队成员和不同岗位账号。核对列表与首页问句、资料权限、发版依据、手动关联与解除。确认取消、冲突或权限收回时不会修改关系。禅道使用已保存的测试快照。

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_panorama.py tests/test_panorama_external.py tests/test_story_desk.py tests/test_operation_guide.py)
node backend/tests/unified-panorama.cjs
node backend/tests/story-desk.cjs
```

## 首页指派与审核

[回归用例](regression-cases.md) `KONE-REG-248` 至 `KONE-REG-256` 覆盖在线评审、两种首页入口和来源筛选、研发交接与协作去重、变更复核、补派与验收依据、计划执行、用例活性、缺陷跟进和意见处理。准备同名不同账号、不同岗位、两个用例库和两个项目。核对跨日保留、已读消息、角色变更、失权、完成退出和旧链接。手动确认前原记录状态不变。缺陷测试仅用模拟响应或隔离测试产品。

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_work_report.py tests/test_qa_inbox.py tests/test_personal_inbox.py tests/test_desk_delivery.py tests/test_collaboration.py tests/test_support.py)
node backend/tests/next-work.cjs
env -u DATABASE_URL KASIQA_TEST_MODE=1 KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/plans-and-reviews.cjs
env -u DATABASE_URL KASIQA_TEST_MODE=1 KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/execution-center.cjs
```

## 首页多任务与调度

`KONE-REG-211` 至 `KONE-REG-214` 核对空白助手复用、并发回复归属、自己测试后台读取和失败重试、委派分配、排队优先级与本人进度。用隔离测试库、两个账号和模拟禅道、模型响应，保留一项慢请求观察其他任务。区分工作概览「刷新」与重新加载网页，临时提问依赖当前连接。用例详情见[回归库](regression-cases.md)。

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_personal_story.py tests/test_fair_dispatch.py tests/test_home_progress.py tests/test_work_report.py tests/test_operation_guide.py tests/test_guide_updates.py)
node backend/tests/home-parallel.cjs
env -u DATABASE_URL KASIQA_TEST_MODE=1 KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/home-queue-flow.cjs
node backend/tests/operation-guide.cjs
```

## AI 处理过程

`KONE-REG-207` 至 `KONE-REG-210` 覆盖个人调用、权限隔离以及小卡的实时步骤和历史回看。在隔离库使用两个测试账号与模拟模型，分别执行 `test_ai_activity.py`、`test_job_process.py`、`test_matrix_batches.py` 和浏览器脚本 `ai-activity.cjs`、`job-process.cjs`、`matrix-batch-workbench.cjs`。搭配 `home-parallel.cjs` 核对并行提问，切换助手检查步骤和回复的归属。任务自动更新后，同一助手内的临时追问仍可见，重新打开任务后不保留。另需核对请求被拒绝时显示「处理失败」、未上报用量和长任务省略提示。

用 `KONE-REG-321` 至 `KONE-REG-325` 核对来源。准备两条可区分的历史用例、一份退款 PRD 和可撤权的知识库文档，比较检索命中、生成参考、实际引用及复用结果。模拟版本变化、撤权、无明细的旧任务和只有摘要权限的账号。用两个账号交叉检查个人调用与任务权限。个人项目和产品工作空间各用独立授权的虚构文件。

用 `KONE-REG-332` 至 `KONE-REG-334` 复核小卡在宽屏、窄屏与全域下的可操作性。逐步比对导航、同名内容和已完成数，覆盖等待确认、跳过、重试与生成后待审核。打开文档核对记录版本和位置。保持来源标签打开，模拟撤权或换版后再次点击，检查服务端拒绝返回正文。

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_activity_sources.py tests/test_process_sources.py tests/test_source_reader.py tests/test_operation_guide.py tests/test_guide_updates.py)
node backend/tests/ai-process.cjs
node backend/tests/chat-layout.cjs
node backend/tests/case-progress.cjs
node backend/tests/source-reader.cjs
KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/ai-source-flow.cjs
node backend/tests/archive-knowledge.cjs
node backend/tests/operation-guide.cjs
```

### 禅道关联任务读取

用 `KONE-REG-337` 至 `KONE-REG-340` 复现 #1225 的 12 项任务和一份待选 Word 附件。在隔离库用模拟禅道分别覆盖慢请求、HTTP 200 返回站点加载页或登录页、单项超时、取消、服务重启、旧轮次结果、跨账号拦截及委派授权。核对第 2 步和顶栏「AI 处理过程」。处理 12 项、成功 11 项时，单独重试只应再请求失败的那一项。混合失败与未完成项时，分别核对「重试失败项」和「继续读取」的请求范围。真实禅道的授权和响应时间另行只读核实。

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_zentao_task_client.py tests/test_zentao_task_read.py tests/test_zentao_task_access.py tests/test_delegate.py tests/test_operation_guide.py)
node backend/tests/zentao-task-read.cjs
env -u DATABASE_URL KASIQA_TEST_MODE=1 KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/zentao-task-read-http.cjs
```

## 小卡中断与继续

`KONE-REG-215` 覆盖小卡中断与继续。在隔离库运行 `test_job_interrupt.py` 和浏览器脚本 `job-interrupt.cjs`，模拟排队、「自己测试」后台读取、分段分析和草稿自检。在第 2 段等待时中断，刷新原对话后继续，核对从第 2 段重做，已保存的第 1 段只处理一次。确认其他助手、其他账号和新轮次不受影响。

## 从评审委派到人工发布

`KONE-REG-192` 至 `KONE-REG-206` 覆盖双审后委派、相同问题同步和同组澄清、自检和采纳、验收证据、巡检与人工发版、业务规则与禅道委派引用、研发决策驾驶舱及 AI 效能评估。使用隔离测试库、脱敏资料、模拟模型和本地浏览器。评测可使用 [退款规则](examples/refund-rules.json)、[优化前矩阵](examples/refund-before.json) 和 [优化后矩阵](examples/refund-after.json)。对调前后矩阵可验证回退提示。

从仓库根目录执行这些专项回归。使用本机 Chrome 时按上例设置 `CHROMIUM_EXECUTABLE`。

```bash
(
  cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q \
    tests/test_review_dispatch.py tests/test_delivery_delegate.py tests/test_review_projection.py \
    tests/test_group_decisions.py tests/test_delivery_evidence.py tests/test_delivery_plan_binding.py \
    tests/test_delivery_risk.py tests/test_delivery_patrol.py tests/test_risk_followup.py \
    tests/test_collaboration_rules.py tests/test_business_rules.py tests/test_insights.py \
    tests/test_operation_guide.py tests/test_guide_updates.py tests/test_guide_impact.py
)
(
  set -e
  for scenario in delivery-review execution-trace story-desk delivery-patrol delivery-cycle delivery-trio business-rules insights simple-workspace p0-workbench decision-exclusions
  do
    env -u DATABASE_URL KASIQA_TEST_MODE=1 KASI_PYTHON="$PWD/.venv/bin/python" node "backend/tests/$scenario.cjs"
  done
)
```

复测原有发布场景时，先为每项验收标准登记对应执行记录或人工核验依据。仅考察日期或计划状态时，保持其他依据有效。即使评估就绪，仍由指定发版人填写说明、核对风险并勾选确认。缺口例外仅在隔离版本中按 `KONE-REG-200` 复测。核对小卡任务时，生成草稿、自检与人工采纳分别验收。自动化回归不向业务用例库写入，也不执行实际部署。

## 票务测试范围审核

`KONE-REG-186` 和 `KONE-REG-187` 用虚构票务资料核对五层审核。原检查点编号、要求和勾选应可回读，异常及时间边界单列，不能从其他业务借用支付步骤。执行 `(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_ticketing_matrix.py)`。真实脱敏样本和人工标注仍按 Eval-04 另行验证。

## 多角色首页与侧栏追问

`KONE-REG-116` 至 `KONE-REG-124` 对应 `R-WS-13` 至 `R-WS-16`。准备两个隔离团队、一个跨团队成员和不同岗位账号，按回归库的前置条件核对意图选择、七类业务入口、追问范围与撤权。测试时使用模拟模型响应，不发送真实业务资料。

从仓库根目录执行。已安装 Playwright 的 Chromium 时可直接运行，使用本机 Chrome 时按上例设置 `CHROMIUM_EXECUTABLE`。

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_workspace_assistant.py tests/test_desk_delivery.py)
node backend/tests/desk-context.cjs
node backend/tests/desk-delivery.cjs
env -u DATABASE_URL KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/workspace-assistant.cjs
```

## 跨角色任务协作

`KONE-REG-125` 至 `KONE-REG-136` 对应 `R-WS-17` 至 `R-WS-22` 和 `R-RD-22`。隔离库内准备两支团队、开发与 UI 并行任务、独立的产品和测试账号、待复测的迭代 Bug、已排期和未排期事项。同时跟踪同一项目的需求和版本，核对相同步骤与执行人的每日催办上限、团队动态摘要和个人消息权限。对照研发管理记录确认成功提交只生效一次，协作停止后旧预览不能再次启动。使用测试时钟覆盖北京时间 9 点前后、跨日和重复检查，不改系统时间，不向真实同事发消息。

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_collaboration.py tests/test_collaboration_rules.py)
node backend/tests/workspace-collaboration.cjs
env -u DATABASE_URL KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/collaboration-live.cjs
```

## 私有对象存储、历史文件迁移与访问权限

`KONE-REG-189` 至 `KONE-REG-191` 覆盖 `R-GOV-11`，复核 PRD 图片、Figma 快照、两类反馈截图、归档原件和配图、任务与用例附件的原有权限。使用独立临时库、合成图片和模拟的存储与 Figma 服务，不连接真实存储桶，不加载真实凭据。在 `backend` 目录执行以下命令。

```bash
env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_object_storage.py tests/test_object_images.py tests/test_attachment_objects.py tests/test_archive_objects.py tests/test_legacy_objects.py tests/test_migrate_objects.py
```

先保存数据库旧图，再启用模拟存储。检查旧图与新图能否在同一文档回读，未授权请求是否在读取对象之前被拒绝。模拟读写失败时，确认未自动切换存储、未误删原图、未向客户端暴露存储地址或凭据。

参照[历史文件迁移](../plans/legacy-objects.md)核对旧图、归档原件、正文引用的本地配图与普通附件。检查源文件和回读副本摘要、成功与异常数量，模拟重复执行和内容损坏。用原链接核验权限、预览、下载、识别和归档转 PRD。确认未请求外部图片，保留源文件供回退。 对语雀归档分别使用误标 `.bin` 的 PNG 和普通二进制文件，核对只有已验证、归属明确的原图可读，转义示例和外部地址不计入本地缺图。

参照[换桶步骤](../plans/object-migration.md)，在两个模拟桶之间按原键复制并校验。默认只盘点有对象键的记录，核对目标时不覆盖冲突对象，未迁移到对象存储的文件不参加跨桶复制。模拟目标忽略写入条件时，默认停止复制，独占写入模式仍须拒绝已有内容冲突。部署前的存储配置与恢复检查见[运维指南](../plans/object-storage.md)。

## Figma 读取与快照回归

先在独立测试库执行 `test_figma.py`、`test_figma_archive.py` 和操作指引专项。浏览器回归从仓库根目录运行 `node backend/tests/prd-figma.cjs` 和 `node backend/tests/figma-archive.cjs`。这些检查使用模拟数据。

`KONE-REG-88` 至 `KONE-REG-93` 覆盖禅道任务范围、PRD 快照和历史修订、图片权限、归档去重与版本核验。真实联调只使用获准共享的脱敏样稿及隔离库。记录节点、版本和核验结果，勿复制令牌。拒绝访问、渲染失败和限流用模拟响应验证，避免向真实服务反复发请求。

## 研发管理回归

[研发管理规则](../prd/08-delivery.md)对应 `KONE-REG-39` 至 `KONE-REG-68`、`KONE-REG-70` 至 `KONE-REG-77`、`KONE-REG-79` 至 `KONE-REG-87`、`KONE-REG-95` 至 `KONE-REG-102`、`KONE-REG-110` 至 `KONE-REG-115`、`KONE-REG-162` 至 `KONE-REG-185`、`KONE-REG-188`。其中 `70–73` 覆盖产品创建和团队、跨产品交付、独立迭代和版本调整、进度与发版范围。`74–77` 覆盖三人协作、迭代 Bug 的版本与测试包号、并发回归和发布追溯。`79–81` 覆盖旧交付项目有同号版本时从产品直接升级、版本归属与返回路径、导出文件的团队区分。`82–87` 覆盖交付项目状态与筛选、执行总览、需求跟踪矩阵、测试总览、提前跟踪与正式绑定计划。`110–115` 覆盖大盘权限和统计、版本风险与发布条件、巡检触发、待办分派及再次提醒。只在隔离环境中操作虚构项目和账号，登记发布不连接生产环境。接口和浏览器脚本从仓库根目录执行。浏览器检查沿用仓库的 Playwright 与可用 Chromium 配置。

`KONE-REG-95` 至 `KONE-REG-102` 串联产品选定 PRD 修订、设计快照、技术评审和委派小卡。用同一需求的多个轮次和两名测试账号核对历史保留、访问权限和重复委派。使用隔离队列和模拟模型，验证小卡直接生成覆盖矩阵、快照本地文字识别、矩阵内澄清和重新匹配。再核对删除任务后重新委派、撤销项目权限后的任务与追溯隔离。核对委派不会改动正式用例库，也不改变产品评审已发布的知识。

`KONE-REG-162` 至 `KONE-REG-167` 覆盖 `R-RD-61`、`R-EK-25` 至 `R-EK-27`。在独立库准备已选版与未选版的需求、同一 PRD 的不同版本、归档副本和同模块参考文档。分别核对审批时选定的内容、草稿隔离、旧版归档、旧引用失效、过期送审拦截、授权恢复和多篇同步失败后重试。在评审历史和 PRD 版本历史核实状态，使用模拟模型和隔离索引。

`KONE-REG-181` 至 `KONE-REG-185` 覆盖送审与编辑器两处 AI 预检。用隔离库和模拟模型准备同一篇退款 PRD 的 7 天生效版、14 天送审版及 30 天最新草稿。分别验证脱敏节选、权限、规则冲突的双边引文、需求漏项、异常边界及修改建议。再检查撤权、跳过、过期和降级。只有人工确认送审才应产生评审轮次。

`KONE-REG-188` 覆盖 `R-RD-71`。在隔离库准备同篇 PRD 的生效版、送审版和未选中的新稿，替换一处 Figma 快照引用。用 `test_review_diff.py` 和 `delivery-review-http.cjs` 核对选版、评审和历次评审的对比方向、正文行号、快照引用、长文摘要与整轮权限。另查尚无发布版及已撤回时的提示。无需连接真实 Figma 或模型服务。

`test_delivery_release_owner.py` 检查版本移交和代发限制。`delivery-todos.cjs` 核对健康度和待办抽屉的交接提示。`delivery-cycle.cjs` 使用独立临时数据库和两个普通账号，覆盖从建版到登记发布的流程、验收退回、复测、切回标签页刷新及并发提交保护。

`delivery-trio.cjs` 在旧交付项目已有同号版本的隔离环境中从「我的产品」直接规划版本，将产品团队的测试交给独立账号，验证升级版本、提交迭代 Bug、回归失败退回、再修复后自动关闭、测试完成、产品验收与发布，核对交付项目数量和历史未变。另用 `test_delivery_bugs.py`、`delivery-bugs.cjs` 和 `delivery-release.cjs` 核对版本归属、并发提交和版本记录反查。

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_delivery.py tests/test_delivery_bugs.py tests/test_delivery_intake.py tests/test_delivery_review.py tests/test_review_diff.py tests/test_prd_publication.py tests/test_prd_precheck.py tests/test_prd_precheck_engine.py tests/test_prd_archive_retirement.py tests/test_delivery_delegate.py tests/test_delivery_review_privacy.py tests/test_delivery_plan_binding.py tests/test_delivery_directory.py tests/test_delivery_products.py tests/test_delivery_start.py tests/test_delivery_release_owner.py tests/test_delivery_portfolio.py tests/test_delivery_project_tracking.py tests/test_delivery_sprint.py tests/test_delivery_risk.py tests/test_delivery_patrol.py tests/test_operation_guide.py tests/test_guide_updates.py tests/test_guide_impact.py)
node backend/tests/delivery-reports.cjs
node backend/tests/delivery-reports.cjs --browser
node backend/tests/delivery-work.cjs
node backend/tests/delivery-review.cjs
node backend/tests/prd-editor.cjs
KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/delivery-review-http.cjs
node backend/tests/delivery-todos.cjs
node backend/tests/delivery-bugs.cjs
node backend/tests/delivery.cjs
node backend/tests/delivery-project-tracking.cjs
node backend/tests/delivery-execution.cjs
node backend/tests/delivery-trace.cjs
node backend/tests/delivery-overview.cjs
KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/delivery-patrol.cjs
node backend/tests/ai-work-report.cjs
node backend/tests/delivery-guide.cjs
node backend/tests/delivery-dispatch.cjs
node backend/tests/delivery-release.cjs
KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/delivery-http.cjs
KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/delivery-cycle.cjs
KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/delivery-trio.cjs
```

## 智能导入与首页对话回归

`KONE-REG-103` 至 `KONE-REG-109` 覆盖两个入口共用预览、模块归属、过期确认、文档澄清、模型调用、文档转用例、常用提问、个人技能、「最近」内置顶和历史记录隔离。使用独立测试库和虚构文件。模型测试使用模拟响应，真实服务需另行核对。

### 退款申请示例

用测试账号在独立测试库中逐份上传以下文件。保留「自动识别」，无需开启模型分析。

| 文件 | 预期结果 |
| --- | --- |
| [产品需求](examples/refund-prd.md) | 在首页提示补充验收标准、异常与边界。 |
| [设计文档](examples/refund-design.md) | 已提取流程和接口信息，只追问异常与边界。 |
| [离线用例](examples/refund-cases.csv) | 在首页或用例库选择「暂不分模块」后，预览显示预计新增 2 条。取消预览，确认用例库数量不变。 |

### 运行回归

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_home_documents.py tests/test_smart_import.py tests/test_home_shelf.py tests/test_workbench_roles.py)
KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/smart-import.cjs
node backend/tests/import-preview.cjs
KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/home-files.cjs
```

## AI Native 交互简化回归

`KONE-REG-149` 至 `KONE-REG-161` 覆盖首页快捷入口、继续任务、三项待办、全局命令、Tab 补全、记忆隔离、知识检索和归档、用例归属、导入后查看和新建测试计划。详见[步骤与预期](regression-cases.md)与[规则映射](rule-coverage-matrix.md)。

在隔离库中准备测试、产品和管理员账号、两个产品和同名模块。用同一浏览器切换账号和库，核对权限与本地记忆，再检查清空、关闭和重新开启。另用真实中文输入法复核组词和焦点移动，并在网络面板检查补全不额外发起模型请求。

```bash
KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/assist-memory.cjs
KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/next-work.cjs
KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/simple-workspace.cjs
KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/plan-defaults.cjs
```

## V2.4 需求全景与巡检复核

[回归用例](regression-cases.md) `KONE-REG-168` 至 `170` 核对本地研发需求、团队范围和七个岗位视角。`171` 至 `175` 覆盖巡检决策后的执行、复核及关联协作。`176` 至 `180` 核对评审差异、逐条验收依据和本人复核待办。

请用隔离团队模拟同名需求、资料变更和权限撤回。只用模拟模型核对智能评审的调用条件、输入节选和引用。查询、预览、取消和复核不得改写原评审、测试或发布状态。分别在系统操作指引中查询「需求全景」「变更与评审」「协同复核」「执行与复核」并与界面对照。

```bash
(cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_story_desk.py tests/test_story_impact.py tests/test_risk_followup.py tests/test_operation_guide.py)
env -u DATABASE_URL KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/story-desk.cjs
env -u DATABASE_URL KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/delivery-patrol.cjs
env -u DATABASE_URL KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/operation-guide.cjs
```

### 本地助手安装与恢复

用 `KONE-REG-335` 和 `KONE-REG-336` 验证 Windows x64 和 Apple M 系列 Mac 安装及重新登录。运行 `test_workspace_desktop.py`、`test_workspace_index.py`、`test_workspace_device.py`、`home-local.cjs` 和 `product-workspace.cjs`。最后两项使用独立回环端口，不停止个人助手。构建与包内检索自检不能代替真实的系统登录、签名策略、原生授权和浏览器访问权限测试。

### 内网设备绑定与权限

`KONE-REG-341`、`KONE-REG-342` 覆盖内网安装、自动重连与在途撤权。运行 `test_workspace_lan.py`、`test_lan_binding.py` 和 `lan-workspace.cjs`。后者使用独立测试库和 HTTP 测试域名，模拟内网解析、系统选择器与电脑端确认。两个平台仍需在独立系统用户中实测登录项、断网恢复、剪贴板和签名策略。

### 本地助手读取方式

`KONE-REG-343`、`KONE-REG-344` 覆盖内网持续授权与每次确认。使用 `test_workspace_lan.py`、`test_lan_binding.py`、`lan-workspace.cjs` 核对浏览器范围、授权切换、在途撤销和拒绝发送给模型。两个平台实际更新时记录版本、登录项、原绑定保留情况和电脑弹窗次数。另用 `KONE-REG-342` 回归每次确认。

### 本地助手一键更新

`KONE-REG-345`、`KONE-REG-346` 覆盖内网和直连升级。运行 `test_workspace_update.py`、`test_workspace_release.py`、`test_lan_binding.py`、`lan-workspace.cjs` 和 `home-local.cjs`。构建任务另用 `smoke_workspace_upgrade.py` 在一次性用户目录验证实际打包程序的替换、启动和直连。发版核对两份签名清单，另用独立设备复测系统登录、真实内网断连恢复、读取权限及人工拒绝发送。
