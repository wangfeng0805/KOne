# PRD 规则 ↔ 测试覆盖追溯矩阵（Rule Coverage Matrix）

> **基线**：2026-12-21（后端 `pytest` 73 文件 **886 passed**；前端 Playwright 47 个 `.cjs`）。
> **说明**：`真实联调缺口` 列标明哪些验证因依赖外部服务、真实浏览器登录态或生产部署拓扑，无法仅靠 Mock 自动化替代，必须由 L2 回归用例在发版/迁移前实测。

## 01 · 工作台、导航与多角色权限（`R-WS-*`）

| PRD 规则 | 后端自动化（`backend/tests/`） | 浏览器自动化（`backend/tests/`） | L2 回归用例 | 真实联调 / 覆盖缺口 |
|---|---|---|---|---|
| `R-WS-01` 双风格与 AI 首页分流 | `test_platform.py`, `test_workbench_roles.py` | `ai-home-source.cjs`, `zentao-input.cjs`, `p0-workbench.cjs` | `KONE-REG-01` | 无显著缺口 |
| `R-WS-02` 账号多角色解耦 | `test_workbench_roles.py`, `test_role_context.py` | `p0-workbench.cjs` | `KONE-REG-02` | 无显著缺口 |
| `R-WS-03` 服务端权限隔离 | `test_platform.py`, `test_workbench_roles.py`, `test_support.py` | `ai-role-preferences.cjs` | `KONE-REG-02` | 无显著缺口 |
| `R-WS-04` 只读 Agent 工具拦截 | `test_platform.py`, `test_product_eval.py` | `p0-workbench.cjs` | `KONE-REG-25` | 无显著缺口 |
| `R-WS-05` 多虚拟测试助手隔离 | `test_jobs.py` | `virtual-employees.cjs`, `job-list.cjs` | `KONE-REG-03` | 真实在线模型并发长回复乱序验证 |
| `R-WS-06` 分栏与小卡悬浮入口 | — | `layout-panes.cjs`, `xiaoka-launcher.cjs` | `KONE-REG-04` | 手机真机触屏拖拽未测（当前为 Chromium 模拟） |
| `R-WS-07` 登录与密码重置 | `test_core.py`, `test_isolation.py` | — | `KONE-REG-05` | 重置管理员密码后旧 72h JWT 失效策略待加固 |
| `R-WS-08` 演示态强隔离 | — | `p0-workbench.cjs` | `KONE-REG-04` | 无显著缺口 |

## 02 · 用例资产管理、检索与交付（`R-CASE-*`）

| PRD 规则 | 后端自动化（`backend/tests/`） | 浏览器自动化（`backend/tests/`） | L2 回归用例 | 真实联调 / 覆盖缺口 |
|---|---|---|---|---|
| `R-CASE-01` 四级目录同源与迁移 | `test_directory_changes.py`, `test_directory_filters.py` | `directory-move.cjs`, `directory-filters.cjs` | `KONE-REG-06` | 无显著缺口 |
| `R-CASE-02` 10 字段与文档引用 | `test_core.py`, `test_document_references.py`, `test_step_files.py` | `document-references.cjs` | `KONE-REG-07` | 无显著缺口 |
| `R-CASE-03` 步骤级附件与调序 | `test_step_files.py` | `step-files.cjs` | `KONE-REG-08` | 跨成员物理删盘权限建议收敛 |
| `R-CASE-04` 乐观锁与版本回退 | `test_audit_history.py`, `test_case_activity.py` | `case-activity.cjs` | `KONE-REG-09` | 双浏览器真实多人并发编辑压测 |
| `R-CASE-05` 项目范围、标签与步骤完整性 | `test_scope.py`, `test_step_quality_filter.py`, `test_batch_regressions.py` | `test_scope_ui.cjs` | `KONE-REG-10` | `requirement_ids` 精确筛选与 `#` 前缀互认已对齐 |
| `R-CASE-06` 三类检索模式 | `test_field_search.py`, `test_core.py`, `test_mode_embedding.py` | `directory-filters.cjs` | `KONE-REG-11` | PostgreSQL `pg_trgm` + 万级真实数据 P95 延迟 |
| `R-CASE-07` 统一查重与质量提示 | `test_p0.py`, `test_quality_numbers.py` | `p0-workbench.cjs` | `KONE-REG-12` | 真实业务样本长用例截断召回抽查 |
| `R-CASE-08` 导入与客户 Excel 模板 | `test_client_excel.py`, `test_core.py` | `client-excel.cjs` | `KONE-REG-13` | 1–2 份真实客户样表人工验收待补 |
| `R-CASE-09` 操作日志与批量回退 | `test_audit_history.py`, `test_deletions.py` | `case-activity.cjs` | `KONE-REG-14` | 无显著缺口 |
| `R-CASE-10` 软删除与自定义列 | `test_deletions.py` | `column-visibility.cjs` | `KONE-REG-10` | 无显著缺口 |
| `R-CASE-11` 用例在线评审与修改跟踪 | `test_plans_and_reviews.py` | `plans-and-reviews.cjs` | `KONE-REG-09` | 无显著缺口 |
| `R-CASE-12` 多测试计划引用与独立执行 | `test_plans_and_reviews.py` | `plans-and-reviews.cjs` | `KONE-REG-10` | 无显著缺口 |
| `R-CASE-13` 版本/模块/执行人多维统计 | `test_plans_and_reviews.py` | `plans-and-reviews.cjs` | `KONE-REG-10` | 无显著缺口 |
| `R-CASE-14` 用例活性监测与自动提醒复核 | `test_plans_and_reviews.py` | `plans-and-reviews.cjs` | `KONE-REG-14` | 无显著缺口 |

## 03 · 需求分析、覆盖矩阵与五层精简漏斗（`R-MAT-*`）

| PRD 规则 | 后端自动化（`backend/tests/`） | 浏览器自动化（`backend/tests/`） | L2 回归用例 | 真实联调 / 覆盖缺口 |
|---|---|---|---|---|
| `R-MAT-01` 禅道需求与任务去重 | `test_doc_links.py`, `test_zentao_inline.py` | `zentao-input.cjs` | `KONE-REG-15` | 真实内网禅道权限/内嵌图读取验收 |
| `R-MAT-02` Chrome 语雀助手 1.5.1 | `test_yuque_agent.py` | `yuque-approval.cjs`, `yuque-extension.cjs`, `lan-reader.cjs` | `KONE-REG-16` | 同事真实 Chrome 私有语雀文档与跨机局域网连通验收 |
| `R-MAT-03` 语雀手动上传与显式跳过 | `test_file_review.py` | `yuque-roundtrip.cjs`, `file-review.cjs` | `KONE-REG-17` | 真实大附件（如 40+ MB PDF）解析与超时验收 |
| `R-MAT-04` 决策确认卡与忽略范围 | `test_decision_exclusions.py`, `test_jobs.py` | `decision-exclusions.cjs` | `KONE-REG-18` | 真实模型对近义忽略词的遵循度需人工抽查 |
| `R-MAT-05` 自动分批分析与用量 | `test_matrix_batches.py`, `test_coverage_matrix.py` | `matrix-analysis.cjs`, `matrix-batch-workbench.cjs` | `KONE-REG-19` | 长文档真实分批重启恢复实测 |
| `R-MAT-06` 覆盖矩阵与逐点引用 | `test_p0.py`, `test_coverage_matrix.py` | `matrix-review.cjs`, `matrix-selection.cjs` | `KONE-REG-19` | 无显著缺口 |
| `R-MAT-07` 五层无损可逆精简漏斗 | `test_point_evaluation.py`, `test_refinement_api.py`, `test_business_scenarios.py`, `test_scenarios_api.py`, `test_business_flows.py`, `test_flows_api.py`, `test_risk_scope.py`, `test_risk_api.py`, `test_change_impact.py`, `test_impact_api.py` | `matrix-refine.cjs`, `matrix-scenarios.cjs`, `matrix-flows.cjs`, `matrix-risk.cjs`, `matrix-impact.cjs` | `KONE-REG-20` | **缺口**：非停车业务（票务/退票/会员）场景与流程聚合退化为单点 |
| `R-MAT-08` 分批生成与采纳追溯 | `test_jobs.py`, `test_p0.py`, `test_batch_regressions.py` | `p0-workbench.cjs` | `KONE-REG-21` | `jobs.py` 会话内存键清理泄漏已修复 |
| `R-MAT-09` 禅道 Bug 转回归用例 | `test_bugs.py`, `test_bug_regression.py` | `test_bugs_ui.cjs` | `KONE-REG-22` | 真实线上漏测 Bug 端到端验收样本仍为 0 |
| `R-MAT-10` 辅助设计来源（模拟） | `test_design_assist.py` | `p0-workbench.cjs` | `KONE-REG-18` | 真实代码仓与知识库接入待定 |
| `R-MAT-11` 脱敏占位符与 OCR 地址 | `test_self_review.py`, `test_fact_check.py`, `test_zentao_inline.py` | `self-review.cjs` | `KONE-REG-24` | 真实截图 OCR 域名误识拦截抽检 |
| `R-MAT-12` 单文件上传上限统一 | `test_upload_parameters.py`, `test_batch_regressions.py` | — | `KONE-REG-33` | 三处限额口径已统一至 `max_upload_mb`（默认 10 MiB） |

## 04 · 数字员工编制、弹性调度与自主自检（`R-WF-*`）

| PRD 规则 | 后端自动化（`backend/tests/`） | 浏览器自动化（`backend/tests/`） | L2 回归用例 | 真实联调 / 覆盖缺口 |
|---|---|---|---|---|
| `R-WF-01` 委派显式授权与幂等 | `test_delegate.py`, `test_delegated_sources.py` | `delegate-flow.cjs` | `KONE-REG-23` | 无显著缺口 |
| `R-WF-02` 常驻与弹性临时员工 | `test_workforce.py`, `test_elastic_dispatch.py`, `test_employee_metrics.py` | `employee-roster.cjs`, `elastic-home.cjs` | `KONE-REG-23` | 无显著缺口 |
| `R-WF-03` 公平调度与空闲回收 | `test_dispatch.py`, `test_fair_dispatch.py`, `test_scheduler_admin.py` | `scheduler-admin.cjs`, `scheduler-workbench.cjs` | `KONE-REG-24` | 多人同时满负载压测下的 PostgreSQL 连接池表现 |
| `R-WF-04` 四级优先级与老化 | `test_fair_dispatch.py`, `test_mode_dispatch.py` | `scheduler-admin.cjs` | `KONE-REG-24` | 无显著缺口 |
| `R-WF-05` 释放员工与任务转派 | `test_job_worker.py`, `test_dispatch.py` | `employee-roster.cjs` | `KONE-REG-23` | 无显著缺口 |
| `R-WF-06` 自主澄清与证据护栏 | `test_autonomy.py`, `test_resolution.py`, `test_fact_check.py` | `delegate-flow.cjs` | `KONE-REG-24` | 真实在线模型澄清准确率需 L3 Eval 量化 |
| `R-WF-07` 独立上下文草稿自检 | `test_self_review.py`, `test_review_groups.py`, `test_qa_model.py` | `self-review.cjs`, `review-groups.cjs` | `KONE-REG-24` | 真实大模型自检误报/漏报率需 L3 Eval 量化 |
| `R-WF-08` 受控修复与二次盲审 | `test_draft_repair.py`, `test_self_review.py` | `self-review.cjs` | `KONE-REG-24` | 同上 |
| `R-WF-09` 自检问题核对门禁 | `test_self_review.py`, `test_review_groups.py` | `self-review.cjs`, `review-groups.cjs` | `KONE-REG-24` | 无显著缺口 |
| `R-WF-10` 今日工作概览与重启恢复 | `test_work_report.py`, `test_job_worker.py` | `ai-work-report.cjs` | `KONE-REG-34` | 真实进程 `SIGTERM` 重启后断点续跑实测 |

## 05 · 企业知识服务、产品问答与需求池（`R-EK-*`）

| PRD 规则 | 后端自动化（`backend/tests/`） | 浏览器自动化（`backend/tests/`） | L2 回归用例 | 真实联调 / 覆盖缺口 |
|---|---|---|---|---|
| `R-EK-01` 三级独立授权模型 | `test_enterprise.py`, `test_platform.py` | `p0-workbench.cjs` | `KONE-REG-25` | 正式已授权语雀/飞书产品文档库尚待填充 |
| `R-EK-02` 规范链接与元数据 | `test_enterprise.py`, `test_knowledge.py` | `p0-workbench.cjs` | `KONE-REG-25` | 无显著缺口 |
| `R-EK-03` 分段索引与撤回清理 | `test_enterprise.py` | `p0-workbench.cjs` | `KONE-REG-26` | 大规模文档库（千篇级）同步耗时与内存占用 |
| `R-EK-04` 引用前实时修订复核 | `test_enterprise.py`, `test_p0.py`, `test_resolution.py` | `p0-workbench.cjs` | `KONE-REG-26` | 无显著缺口 |
| `R-EK-05` 产品问答默认范围与筛选 | `test_platform.py`, `test_product_eval.py` | `p0-workbench.cjs` | `KONE-REG-25` | 真实业务规则文档多轮追问质量验收 |
| `R-EK-06` 防幻觉降级原文 | `test_platform.py`, `test_product_eval.py` | `p0-workbench.cjs` | `KONE-REG-25` | 无显著缺口 |
| `R-EK-07` 需求池聚合与批量入库 | `test_pool.py`, `test_archive_knowledge.py` | `p0-workbench.cjs`, `archive-knowledge.cjs` | `KONE-REG-27` | 已接入 2025/2026 真实禅道 2,793 条需求 |
| `R-EK-08` 测试用例关联追溯 | `test_platform.py`, `test_pool.py` | `p0-workbench.cjs` | `KONE-REG-27` | 无显著缺口 |
| `R-EK-09` 历史文档搜索纯化中心与地址入库 | `test_archive_knowledge.py`, `test_feature_specs.py` | `archive-knowledge.cjs` | `KONE-REG-26` | 支持禅道/飞书/语雀地址自动拉取入库、多模块归属、原图预览及一键进入/移出 AI 知识库 |
| `R-EK-10` 统一产品-模块目录树与现行 PRD 工作区 | `test_feature_specs.py` | `archive-knowledge.cjs` | `KONE-REG-26` | 统一研发大盘 105 产品 + 禅道官方模块字典（两级树），支持产品/模块现行 PRD 幂等初始化与同步 AI 知识库 |

## 06 · 模型治理、执行追踪与运维反馈（`R-GOV-*`）

| PRD 规则 | 后端自动化（`backend/tests/`） | 浏览器自动化（`backend/tests/`） | L2 回归用例 | 真实联调 / 覆盖缺口 |
|---|---|---|---|---|
| `R-GOV-01` 三模推理与本地强制锁 | `test_model_modes.py`, `test_mode_dispatch.py`, `test_mode_embedding.py` | `model-modes.cjs` | `KONE-REG-28` | 真实本机 Ollama `qwen3.8:27b` 队列并发等待与超时实测 |
| `R-GOV-02` 11 场景路由与降级 | `test_model_settings.py`, `test_cloud_retry.py` | `model-settings.cjs` | `KONE-REG-28` | 独立云端视觉模型（`VISION_API_KEY`）真实联调未测 |
| `R-GOV-03` Fernet 密钥加密与 HTTPS | `test_model_settings.py` | `model-settings.cjs` | `KONE-REG-29` | 反向代理 HTTPS 环境下密钥修改与备份恢复演练 |
| `R-GOV-04` 调用计量与计费日历 | `test_model_billing.py`, `test_platform.py`, `test_runtime_logs.py` | `model-metrics.cjs` | `KONE-REG-29` | 真实 DeepSeek 账单与估算费用抽样核对 |
| `R-GOV-05` AI 执行追踪（仅管理员） | `test_execution_trace.py`, `test_trace_feedback.py` | `execution-trace.cjs`, `trace-feedback.cjs` | `KONE-REG-30` | 无显著缺口 |
| `R-GOV-06` 追踪脱敏与保留清理 | `test_trace_privacy.py`, `test_execution_trace.py` | `execution-trace.cjs` | `KONE-REG-30` | 无显著缺口 |
| `R-GOV-07` 对话评分与图文评价 | `test_trace_feedback.py`, `test_support.py` | `trace-feedback.cjs` | `KONE-REG-31` | 无显著缺口 |
| `R-GOV-08` 顶栏意见反馈工单 | `test_support.py`, `test_trace_feedback.py` | `support-flow.cjs` | `KONE-REG-31` | 无显著缺口 |
| `R-GOV-09` 操作指引与 4ms 直答 | `test_operation_guide.py`, `test_guide_updates.py` | `operation-guide.cjs` | `KONE-REG-32` | 真实截图问答在本地 Qwen 下的响应质量抽检 |
| `R-GOV-10` 提示词版本指纹 | `test_platform.py`, `test_execution_trace.py` | — | `KONE-REG-30` | 无显著缺口 |

## 07 · 预留边界与部署验收（`R-PLAN-*`）

| PRD 规则 | 后端自动化 | 浏览器自动化 | L2 回归用例 | 真实联调 / 覆盖缺口 |
|---|---|---|---|---|
| `R-PLAN-05` 自动执行禁用预留 | `test_step_files.py`, `test_core.py` | `p0-workbench.cjs` | `KONE-REG-35` | 确认生产无误开放按钮 |
| `R-PLAN-06` 独立服务器迁移基线 | `test_isolation.py` | `lan-reader.cjs` | `KONE-REG-36` | Linux OCR / `.doc` 解析、HTTPS + WSS 反代与全量备份恢复演练 |
