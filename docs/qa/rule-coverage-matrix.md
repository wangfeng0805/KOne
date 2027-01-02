# PRD 规则 ↔ 测试覆盖追溯矩阵（Rule Coverage Matrix）

> **基线**：2026-12-21（后端 `pytest` 73 文件 **886 passed**；前端 Playwright 47 个 `.cjs`）。
> **说明**：`真实联调缺口` 列标明哪些验证因依赖外部服务、真实浏览器登录态或生产部署拓扑，无法仅靠 Mock 自动化替代，必须由 L2 回归用例在发版/迁移前实测。

## 01 · 首页、导航与多角色权限（`R-WS-*`）

| PRD 规则 | 后端自动化（`backend/tests/`） | 浏览器自动化（`backend/tests/`） | L2 回归用例 | 真实联调 / 覆盖缺口 |
|---|---|---|---|---|
| `R-WS-01` 首页、个人设置与双风格分流 | `test_platform.py`, `test_workbench_roles.py`, `test_personal_story.py`, `test_operation_guide.py` | `ai-home-source.cjs`, `zentao-input.cjs`, `p0-workbench.cjs`, `home-parallel.cjs`, `home-queue-flow.cjs`, `navigation.cjs`, `lan-workspace.cjs` | `KONE-REG-01`, `KONE-REG-212`, `KONE-REG-213`, `KONE-REG-233` | 核对两种风格下的返回路径、个人菜单、三项工具下载、缺包提示及自测与授权委派 |
| `R-WS-02` 用户与角色、账号权限 | `test_workbench_roles.py`, `test_role_context.py` | `p0-workbench.cjs`, `navigation.cjs` | `KONE-REG-02`, `KONE-REG-234` | 新建用户并修改岗位后刷新回读，核对管理权限未变化 |
| `R-WS-03` 服务端权限隔离 | `test_platform.py`, `test_workbench_roles.py`, `test_support.py` | `ai-role-preferences.cjs`, `navigation.cjs` | `KONE-REG-02`, `KONE-REG-234`, `KONE-REG-235`, `KONE-REG-236` | 核对菜单、命令与接口权限，普通账号仅看本人统计 |
| `R-WS-04` 只读 Agent 工具拦截 | `test_platform.py`, `test_product_eval.py` | `p0-workbench.cjs` | `KONE-REG-25` | 无显著缺口 |
| `R-WS-05` 测试助手布局与页签隔离 | `test_jobs.py`, `test_fair_dispatch.py`, `test_operation_guide.py` | `virtual-employees.cjs`, `job-list.cjs`, `home-parallel.cjs`, `chat-layout.cjs`, `zentao-task-read.cjs` | `KONE-REG-03`, `KONE-REG-211`, `KONE-REG-332`, `KONE-REG-338` | 核对普通和全域视图、窄屏导航、复用空白助手、保留未发输入和附件，真实模型长回复乱序另验。核对后台关联任务与其他助手草稿隔离 |
| `R-WS-06` 分栏与小卡悬浮入口 | — | `layout-panes.cjs`, `xiaoka-launcher.cjs` | `KONE-REG-04` | 手机真机触屏拖拽未测（当前为 Chromium 模拟） |
| `R-WS-07` 登录与密码重置 | `test_core.py`, `test_isolation.py` | — | `KONE-REG-05` | 重置管理员密码后旧 72h JWT 失效策略待加固 |
| `R-WS-08` 演示态强隔离 | — | `p0-workbench.cjs` | `KONE-REG-04` | 无显著缺口 |
| `R-WS-09` 文档澄清 | `test_home_documents.py` | `home-files.cjs` | `KONE-REG-105` | 核对真实模板的标题和章节识别 |
| `R-WS-10` 文档模型分析 | `test_home_documents.py`、`test_work_skills_handoff.py`、`test_activity_sources.py` | `home-skills.cjs` | `KONE-REG-106`、`KONE-REG-301`、`KONE-REG-325` | 模型调用只登记类型和行范围，另验真实模型费用与引用质量 |
| `R-WS-11` 常用提问与个人技能 | `test_home_shelf.py`、`test_home_documents.py` | `home-files.cjs` | `KONE-REG-108` | 切换浏览器后核对同一账号的收藏与技能 |
| `R-WS-12` 历史与权限 | `test_home_shelf.py`、`test_home_context.py`、`test_workbench_roles.py`、`test_operation_guide.py` | `home-files.cjs`、`home-context.cjs`、`home-recent.cjs` | `KONE-REG-109` | 核对首页对话统一从「最近」打开、超过 100 条可继续滚动、详情内回看、置顶与换号撤权。 |
| `R-WS-13` 首页分流、消歧和模型建议 | `test_workspace_assistant.py` | `workspace-assistant.cjs` | `KONE-REG-116`、`KONE-REG-117` | 真实模型建议的准确性及费用需按当前模式另测 |
| `R-WS-14` 进度、发版、缺陷和待办 | `test_desk_delivery.py`、`test_workspace_assistant.py` | `desk-delivery.cjs`、`workspace-assistant.cjs` | `KONE-REG-118`、`KONE-REG-119`、`KONE-REG-120`、`KONE-REG-121`、`KONE-REG-122` | 对照同一批隔离数据核实日期边界和跳转对象 |
| `R-WS-15` 新建 PRD 与组织用例评审 | `test_workspace_assistant.py` | `workspace-assistant.cjs` | `KONE-REG-123` | 分别用产品和测试账号核对目标表单和取消行为 |
| `R-WS-16` 首页卡片关闭、追问与权限 | `test_workspace_assistant.py`、`test_desk_delivery.py` | `workspace-assistant.cjs`、`desk-delivery.cjs`、`desk-context.cjs` | `KONE-REG-124` | 复核多窗口撤权后的后续查询 |
| `R-WS-17` 预览与启动 | `test_collaboration.py` | `workspace-collaboration.cjs`、`collaboration-live.cjs` | `KONE-REG-125`、`KONE-REG-126` | 核对自然语言入口、取消、两窗口同时发起和停止后旧预览失效 |
| `R-WS-18` 权限与接续 | `test_collaboration.py` | `workspace-collaboration.cjs` | `KONE-REG-127` | 切换成员权限、撤出团队，复核原发起人权限 |
| `R-WS-19` 跨角色交接 | `test_collaboration_rules.py`、`test_collaboration.py` | `collaboration-live.cjs`, `next-work.cjs` | `KONE-REG-128`、`KONE-REG-129`、`KONE-REG-136`、`KONE-REG-250` | 设计确认、迭代 Bug、测试计划和发布条件 |
| `R-WS-20` 任务执行 | `test_collaboration.py`、`test_collaboration_rules.py` | `workspace-collaboration.cjs`、`collaboration-live.cjs` | `KONE-REG-130`、`KONE-REG-131` | 真实业务页回读，核对越权、旧版本和重复提交 |
| `R-WS-21` 站内消息和催办 | `test_collaboration.py` | `workspace-collaboration.cjs`、`collaboration-live.cjs` | `KONE-REG-132`、`KONE-REG-133`、`KONE-REG-134` | 团队动态摘要与个人消息权限，同项目跨协作手动和定时催办去重、跨日和重启 |
| `R-WS-22` 协作结束 | `test_collaboration.py`、`test_collaboration_rules.py` | `workspace-collaboration.cjs`、`collaboration-live.cjs` | `KONE-REG-135` | 停止与自动完成均不回滚业务、不再催办 |
| `R-WS-23` 首页快捷入口与岗位提示 | `test_workbench_roles.py`、`test_operation_guide.py` | `home-shortcuts.cjs`、`simple-workspace.cjs`、`workspace-assistant.cjs`、`navigation.cjs`、`home-files.cjs` | `KONE-REG-149` | 核对桌面和手机上继续对话、需求池、用例库、知识库、更多操作同排，查研发进度为快捷提问首项。验证常用页面仅含研发决策驾驶舱、草稿保留、对话与附件状态，以及多岗位、无岗位和权限受限时的提示与入口。 |
| `R-WS-24` 继续上次、今日待办和进度 | `test_work_report.py`, `test_home_progress.py`, `test_operation_guide.py`, `test_collaboration.py`, `test_desk_delivery.py`, `test_personal_inbox.py`, `test_qa_inbox.py`, `test_support.py` | `next-work.cjs`, `ai-work-report.cjs`, `home-parallel.cjs`, `home-queue-flow.cjs`, `plans-and-reviews.cjs`, `execution-center.cjs` | `KONE-REG-150`, `KONE-REG-214`, `KONE-REG-248`, `KONE-REG-249`, `KONE-REG-250`, `KONE-REG-251`, `KONE-REG-252`, `KONE-REG-253`, `KONE-REG-254`, `KONE-REG-255`, `KONE-REG-256` | 核对两种首页入口、来源筛选、权限回收及跨库隔离。验证查看待办不会提交审批、入库或发布 |
| `R-WS-25` 全部功能与快捷键 | `test_workbench_roles.py`, `test_operation_guide.py` | `simple-workspace.cjs`, `navigation.cjs` | `KONE-REG-151`, `KONE-REG-236`, `KONE-REG-257` | 核对新旧名称、子项、规划项与换号过滤。各角色均无独立首页历史弹窗入口。纯研发可使用工作方法，文档与个人技能仍按权限隐藏。检查驾驶舱、效能评估、业务规则、产品问答弹窗、测试执行中心及测试看板、测试报告和测试资产等搜索别名，复核 macOS 与 Windows 的快捷键及编辑器焦点 |
| `R-WS-26` 上下文与补全 | — | `assist-memory.cjs`、`simple-workspace.cjs` | `KONE-REG-152` | 用真实中文输入法核对组合键、选区和长文本滚动 |
| `R-WS-27` 本地记忆与隔离 | `test_operation_guide.py` | `assist-memory.cjs`, `navigation.cjs` | `KONE-REG-153`, `KONE-REG-233` | 核对个人设置中的两类记忆、共享浏览器换号、存储禁用与过期清理 |
| `R-WS-28` 本地需求全景 | `test_story_desk.py`, `test_operation_guide.py` | `story-desk.cjs`, `p0-workbench.cjs` | `KONE-REG-168`, `KONE-REG-169` | 真实需求优先，显式切换流程演示。同号禅道、同名跨团队和访问权变更分别核对 |
| `R-WS-29` 岗位视角与原单 | `test_story_desk.py`, `test_operation_guide.py` | `story-desk.cjs` | `KONE-REG-170` | 切换七个岗位视角，核对原单、发布范围和授权 |
| `R-WS-30` 研发决策驾驶舱 | `test_insights.py`, `test_operation_guide.py` | `insights.cjs`、`home-shortcuts.cjs` | `KONE-REG-203`, `KONE-REG-233` | 核对从「更多操作 → 常用页面」进入、团队筛选、版本风险、证据缺口和原单跳转，个人委派待办与团队筛选独立 |
| `R-WS-31` 首页写用例 | `test_home_prd_job.py`, `test_home_documents.py`, `test_operation_guide.py` | `ai-home-source.cjs`, `home-prd-upload.cjs`, `workspace-assistant.cjs` | `KONE-REG-219` | 核对缺号弹窗、取消留稿、补号后保留原要求、已有编号直接选择处理方式及单份 PRD 提交确认，真实禅道权限另验 |
| `R-WS-32` 首页写 PRD 与查版本状态 | `test_home_requests.py`, `test_workspace_assistant.py`, `test_operation_guide.py` | `product-flows.cjs`, `workspace-assistant.cjs` | `KONE-REG-220` | 核对可见项目、选材、取消、空白创建、跨周版本和评估跳转 |
| `R-WS-33` 岗位及文件授权 | `test_transfer_permissions.py`, `test_platform.py`, `test_operation_guide.py`, `test_execution_reports.py`, `test_report_archive.py` | `transfer-permissions.cjs`, `step-files.cjs`, `archive-knowledge.cjs`, `client-excel.cjs` | `KONE-REG-221`, `KONE-REG-222`, `KONE-REG-223`, `KONE-REG-234`, `KONE-REG-236`, `KONE-REG-262`, `KONE-REG-263` | 报告下载、归档须同时具备下载原件与导出用例权限。升级前清点无岗位账号及旧的下载链接。移除测试岗位后重新分配，核对下载和导出权限均未恢复 |
| `R-WS-34` 跨来源需求全景 | `test_panorama.py`, `test_panorama_external.py`, `test_operation_guide.py` | `unified-panorama.cjs`, `story-desk.cjs` | `KONE-REG-237`, `KONE-REG-238` | 核对分页、账号和库隔离、关联资料及本地发版与禅道快照。 |
| `R-WS-35` 本地与禅道需求关联 | `test_panorama.py`, `test_panorama_external.py`, `test_operation_guide.py` | `unified-panorama.cjs`, `story-desk.cjs` | `KONE-REG-239`, `KONE-REG-240` | 验证人工确认、取消、同类型与同库约束、冲突和权限回收。 |
| `R-WS-36` 个人工作侧栏 | `test_home_context.py`、`test_operation_guide.py` | `home-context.cjs`、`home-recent.cjs`、`home-width.cjs` | `KONE-REG-269`、`KONE-REG-270`、`KONE-REG-290` | 核对桌面侧栏收起后首页加宽和手机抽屉布局、收起时查找任务并聚焦搜索框、「最近」标题同排的期限和刷新按钮、按 30 条滚动追加、失败重试、标题版本搜索与项目筛选、置顶和右键菜单，验证删除分组时保留旧任务并拦截越权。 |
| `R-WS-37` 继续原任务 | `test_home_context.py`、`test_home_shelf.py`、`test_operation_guide.py` | `home-context.cjs` | `KONE-REG-271`、`KONE-REG-272`、`KONE-REG-304` | 核对详情的活动时间、临时附件对切换任务的限制，按来源验证工作方法恢复、续接、重查、摘要与撤权后的隔离。 |
| `R-WS-38` 以此新建 | `test_home_context.py`、`test_operation_guide.py` | `home-context.cjs` | `KONE-REG-273` | 核对新目标与复用方法，旧证据、结论、对话及授权均不带入。 |
| `R-WS-39` 个人项目本地授权 | `test_home_local.py`、`test_workspace_desktop.py`、`test_workspace_device.py`、`test_workspace_index.py`、`test_operation_guide.py`、`test_lan_binding.py`、`test_workspace_lan.py`、`test_workspace_update.py`、`test_workspace_release.py` | `home-local.cjs`、`lan-workspace.cjs` | `KONE-REG-335`、`KONE-REG-336`、`KONE-REG-285`、`KONE-REG-286`、`KONE-REG-287`、`KONE-REG-341`、`KONE-REG-342`、`KONE-REG-343`、`KONE-REG-344`、`KONE-REG-345`、`KONE-REG-346` | 实机复核多选与取消、受限文件、切换账号及资料库、换设备、撤权与旧凭证。在Windows x64 与 Apple M 系列 Mac上复核系统安装、重新登录与站点确认。  内网核对两种读取模式、浏览器隔离、升级及在途撤权，核对两种连接的更新、重连和失败回退。 |
| `R-WS-40` 项目内对话自动检索 | `test_home_local.py`、`test_workspace_index.py`、`test_operation_guide.py`、`test_lan_binding.py`、`test_workspace_lan.py` | `home-local.cjs`、`lan-workspace.cjs` | `KONE-REG-287`、`KONE-REG-288`、`KONE-REG-289`、`KONE-REG-305`、`KONE-REG-325`、`KONE-REG-342`、`KONE-REG-343`、`KONE-REG-344` | 核对重查新版、无权与离线状态、引文范围及历史回读。模型使用模拟响应，真实云端发送另行验证。  内网核对两种读取模式、浏览器隔离、升级及在途撤权，直连回归保持原行为。 |
| `R-WS-41` 新任务自动推荐 | `test_context_suggestions.py`、`test_operation_guide.py` | `context-suggestions.cjs` | `KONE-REG-291` 至 `KONE-REG-293` | 核对分组与版本、相似任务来源、推荐理由、权限与保留期限。快速改写目标后复查。 |
| `R-WS-42` 确认复用 | `test_context_suggestions.py`、`test_operation_guide.py` | `context-suggestions.cjs` | `KONE-REG-294` 至 `KONE-REG-296` | 对照预览、确认、插入和发送，复查清空、资料变化和撤权后的处理。 |
| `R-WS-43` 通用技能选择 | `test_work_skills.py`、`test_operation_guide.py` | `home-skills.cjs`、`navigation.cjs` | `KONE-REG-297`、`KONE-REG-298`、`KONE-REG-299` | 区分技能推荐与参考资料复用。核对本地匹配、主动采纳、组合上限、步骤、直接处理、追问和跨任务隔离。切换资料库与岗位复核。 |
| `R-WS-44` 通用技能的应用与授权 | `test_work_skills.py`、`test_work_skills_handoff.py`、`test_product_workspace.py`、`test_home_local.py`、`test_operation_guide.py`、`test_interactive.py` | `home-skills.cjs`、`ai-process.cjs` | `KONE-REG-300`、`KONE-REG-301`、`KONE-REG-302`、`KONE-REG-303`、`KONE-REG-304`、`KONE-REG-305`、`KONE-REG-325` | 核对停止、超时重试、流式输出、原始提问、本机命中与片段确认、模型与直答标识、异常输入和委派审核。真实模型对步骤的遵循情况需在获准环境复核。 |

## 02 · 用例资产管理、检索与交付（`R-CASE-*`）

| PRD 规则 | 后端自动化（`backend/tests/`） | 浏览器自动化（`backend/tests/`） | L2 回归用例 | 真实联调 / 覆盖缺口 |
|---|---|---|---|---|
| `R-CASE-01` 四级目录同源与迁移 | `test_directory_changes.py`, `test_directory_filters.py` | `directory-move.cjs`, `directory-filters.cjs` | `KONE-REG-06` | 无显著缺口 |
| `R-CASE-02` 10 字段与文档引用 | `test_core.py`, `test_document_references.py`, `test_step_files.py` | `document-references.cjs` | `KONE-REG-07` | 无显著缺口 |
| `R-CASE-03` 步骤级附件、调序及跨页面查看 | `test_step_files.py`, `test_attachment_objects.py` | `step-files.cjs`, `plans-and-reviews.cjs` | `KONE-REG-08`, `KONE-REG-94`, `KONE-REG-190` | 预览和下载原件均须独立授权，跨成员物理删除权限另行复核 |
| `R-CASE-04` 乐观锁与版本回退 | `test_audit_history.py`, `test_case_activity.py` | `case-activity.cjs` | `KONE-REG-09` | 双浏览器真实多人并发编辑压测 |
| `R-CASE-05` 项目范围、标签与步骤完整性 | `test_scope.py`, `test_step_quality_filter.py`, `test_batch_regressions.py` | `test_scope_ui.cjs` | `KONE-REG-10` | `requirement_ids` 精确筛选与 `#` 前缀互认已对齐 |
| `R-CASE-06` 三类检索模式 | `test_field_search.py`, `test_core.py`, `test_mode_embedding.py` | `directory-filters.cjs` | `KONE-REG-11` | PostgreSQL `pg_trgm` + 万级真实数据 P95 延迟 |
| `R-CASE-07` 统一查重与质量提示 | `test_p0.py`, `test_quality_numbers.py`, `test_scope_advice.py` | `p0-workbench.cjs`, `env-case-ui.cjs` | `KONE-REG-12` | 真实业务样本长用例截断召回抽查 |
| `R-CASE-08` 导入与客户 Excel 模板 | `test_client_excel.py`, `test_core.py`, `test_import_overrides.py` | `client-excel.cjs`, `import-preview.cjs` | `KONE-REG-13` | 模板预览和导出均须具备「导出用例」权限。真实客户样表另验 |
| `R-CASE-09` 操作日志与批量回退 | `test_audit_history.py`, `test_deletions.py` | `case-activity.cjs` | `KONE-REG-14` | 无显著缺口 |
| `R-CASE-10` 软删除与自定义列 | `test_deletions.py` | `column-visibility.cjs` | `KONE-REG-10` | 无显著缺口 |
| `R-CASE-11` 用例在线评审与修改跟踪 | `test_plans_and_reviews.py`, `test_review_guard.py`, `test_step_files.py`, `test_work_report.py`, `test_qa_inbox.py` | `plans-and-reviews.cjs`, `ai-work-report.cjs` | `KONE-REG-09`, `KONE-REG-94`, `KONE-REG-248`, `KONE-REG-254` | 核对同名账号、库切换及改派后的个人待办 |
| `R-CASE-12` 多测试计划引用与独立执行 | `test_plans_and_reviews.py`, `test_delivery_plan_binding.py`, `test_execution_retention.py`, `test_step_files.py`, `test_qa_inbox.py` | `plans-and-reviews.cjs` | `KONE-REG-10`, `KONE-REG-51`, `KONE-REG-94`, `KONE-REG-253` | 未发布需求引用时拒绝删除 |
| `R-CASE-13` 版本/模块/执行人多维统计 | `test_plans_and_reviews.py`, `test_execution_retention.py` | `plans-and-reviews.cjs` | `KONE-REG-10` | 无显著缺口 |
| `R-CASE-14` 用例活性监测与自动提醒复核 | `test_plans_and_reviews.py`, `test_execution_retention.py`, `test_qa_inbox.py` | `plans-and-reviews.cjs` | `KONE-REG-14`, `KONE-REG-254` | 无显著缺口 |
| `R-CASE-15` 适用环境、步骤定制预期、计划匹配与历史快照 | `test_expectations.py`、`test_env_excel.py`、`test_plan_expectations.py`、`test_operation_guide.py`、`test_import_overrides.py` | `env-case-ui.cjs`、`plans-and-reviews.cjs`、`import-preview.cjs` | — | 旧执行记录无快照时不补算 |
| `R-CASE-16` 表格识别与模块选择 | `test_smart_import.py` | `home-files.cjs`、`import-preview.cjs`、`smart-import.cjs` | `KONE-REG-103` | 复查多语言表头和同名模块，确认首页导入结果可在「最近」回看。 |
| `R-CASE-17` 歧义与过期预览 | `test_smart_import.py` | `import-preview.cjs` | `KONE-REG-104` | 在多人并行维护时核对实际冲突提示 |
| `R-CASE-18` 文档用例转换 | `test_home_documents.py`、`test_smart_import.py` | `home-files.cjs` | `KONE-REG-107` | 检查业务 Word 复杂表格是否需要先整理 |
| `R-CASE-19` 沿用当前目录 | — | `simple-workspace.cjs` | `KONE-REG-158` | 核对产品重名、路径层级差异及已移除的目录 |
| `R-CASE-20` 推荐缺失归属 | `test_smart_import.py` | `simple-workspace.cjs`、`smart-import.cjs` | `KONE-REG-159` | 验证跨库、切文件、目录被删除和过期预览的处理 |
| `R-CASE-21` 简化选择与后续操作 | `test_smart_import.py` | `simple-workspace.cjs` | `KONE-REG-160` | 复核多个导入入口、收起前后实际设置与结果跳转 |
| `R-CASE-22` 计划预填与主动引用 | `test_plans_and_reviews.py` | `plan-defaults.cjs`、`plans-and-reviews.cjs` | `KONE-REG-161` | 核对已执行计划的范围锁定及批量引用的实际条数 |
| `R-CASE-23` 执行批次与修订快照 | `test_execution_center.py`、`test_operation_guide.py`、`test_qa_inbox.py` | `execution-center.cjs` | `KONE-REG-242`, `KONE-REG-253`, `KONE-REG-255` | 切账号及计划，核对风险选取、原修订与计划范围 |
| `R-CASE-24` 手工记录、转赠实测和模拟隔离 | `test_execution_center.py`、`test_execution_runner.py` | `execution-center.cjs`、`../runner/transfer.test.cjs`、`../runner/cli.test.cjs` | `KONE-REG-243`、`KONE-REG-244`、`KONE-REG-245`、`KONE-REG-327` | 授权测试站校对登录、提交次数、语言、宽度、业务码、本次提示、同卡回读与截图遮挡。离线验证旧提示、缺失、取证中断及旧执行器上报 |
| `R-CASE-25` 证据、进度、实际验证覆盖与按需同步 | `test_execution_center.py`、`test_operation_guide.py`、`test_qa_inbox.py` | `execution-center.cjs` | `KONE-REG-243`、`KONE-REG-245`、`KONE-REG-255` | 核对确认前后统计和计划并发变更，无权账号不可回查 |
| `R-CASE-26` 失败证据、禅道缺陷与复测 | `test_execution_center.py`、`test_pilot_defects.py`、`test_operation_guide.py`、`test_qa_inbox.py` | `execution-center.cjs` | `KONE-REG-246`、`KONE-REG-247`、`KONE-REG-255` | 隔离禅道产品核对读写账号、超时查重、跨产品拦截与已修复版本 |
| `R-CASE-27` 看板范围与实际验证覆盖 | `test_execution_scope.py`、`test_execution_reports.py`、`test_operation_guide.py` | `execution-reports.cjs` | `KONE-REG-257`、`KONE-REG-258` | 核对未入批、跨批重复、模拟成功、旧修订和账号、客户、项目、环境隔离。删除计划后同编号重建不继承原记录 |
| `R-CASE-28` 失败与最新复测 | `test_execution_scope.py`、`test_execution_reports.py`、`test_pilot_defects.py` | `execution-center.cjs` | `KONE-REG-259` | 对照原版和修复版，核对历史失败与未解决项 |
| `R-CASE-29` 报告快照与人工签核 | `test_execution_reports.py`、`test_operation_guide.py` | `execution-reports.cjs` | `KONE-REG-260`、`KONE-REG-261` | 签核前结果变化须重生成，未验证项限制发布建议，签核不修改发版状态 |
| `R-CASE-30` 报告证据包 | `test_execution_reports.py`、`test_operation_guide.py` | `execution-reports.cjs` | `KONE-REG-262` | 撤销任一文件权限后重试，检查原版 ZIP、截图及账号隔离 |
| `R-CASE-31` 飞书授权归档和回读 | `test_report_archive.py`、`test_operation_guide.py` | `execution-reports.cjs`（未配置） | `KONE-REG-263`、`KONE-REG-264` | 授权测试目录核对成员可见性、上传和回执。用模拟响应验证超时、大小超限、回读不符和不重复上传 |
| `R-CASE-32` 规则与整卡转赠脚本草稿 | `test_execution_assets.py`、`test_execution_runner.py`、`test_operation_guide.py` | `execution-reports.cjs` | `KONE-REG-265`、`KONE-REG-266`、`KONE-REG-327` | 对照手工、实测和模拟，核对本地建议失效与固定脚本边界。旧记录缺提示或回读不能沉淀复用，真实转赠仅用授权测试站 |
| `R-CASE-33` 资产审核、归档与复用 | `test_execution_assets.py`、`test_operation_guide.py` | `execution-reports.cjs` | `KONE-REG-267`、`KONE-REG-268` | 双页核对修订冲突、匹配条件、跨版本确认、旧批次快照及失效拦截 |

## 03 · 需求分析、覆盖矩阵与五层精简漏斗（`R-MAT-*`）

| PRD 规则 | 后端自动化（`backend/tests/`） | 浏览器自动化（`backend/tests/`） | L2 回归用例 | 真实联调 / 覆盖缺口 |
|---|---|---|---|---|
| `R-MAT-01` 禅道号识别、旧页恢复、需求读取与任务去重 | `test_workspace_assistant.py`, `test_jobs.py`, `test_doc_links.py`, `test_zentao_inline.py`, `test_operation_guide.py`, `test_personal_story.py`, `test_zentao_task_client.py`, `test_zentao_task_read.py`, `test_zentao_task_access.py` | `ai-home-source.cjs`, `workspace-assistant.cjs`, `zentao-input.cjs`, `home-parallel.cjs`, `home-queue-flow.cjs`, `p0-workbench.cjs`, `zentao-task-read.cjs`, `zentao-task-read-http.cjs` | `KONE-REG-15`, `KONE-REG-212`, `KONE-REG-337` | 核对小卡空白对话补号后直接确认读取、首页后台读取失败重试和资料确认，真实内网禅道权限及内嵌图另验。任务详情容错与重试见 R-MAT-22 |
| `R-MAT-02` Chrome 语雀助手 1.5.1 | `test_yuque_agent.py` | `yuque-approval.cjs`, `yuque-extension.cjs`, `lan-reader.cjs` | `KONE-REG-16` | 同事真实 Chrome 私有语雀文档与跨机局域网连通验收 |
| `R-MAT-03` 语雀手动上传与显式跳过 | `test_file_review.py` | `yuque-roundtrip.cjs`, `file-review.cjs` | `KONE-REG-17` | 真实大附件（如 40+ MB PDF）解析与超时验收 |
| `R-MAT-04` 决策确认卡与忽略范围 | `test_decision_exclusions.py`, `test_jobs.py` | `decision-exclusions.cjs` | `KONE-REG-18` | 真实模型对近义忽略词的遵循度需人工抽查 |
| `R-MAT-05` 自动分批分析与用量 | `test_matrix_batches.py`, `test_coverage_matrix.py`, `test_evidence_extraction.py` | `matrix-analysis.cjs`, `matrix-batch-workbench.cjs` | `KONE-REG-19`, `KONE-REG-331` | 核对表头与引用行归属、同编号规则、成功记录和空候选回退。长文分批与重启恢复另行实测 |
| `R-MAT-06` 覆盖矩阵与逐点引用 | `test_p0.py`, `test_coverage_matrix.py` | `matrix-review.cjs`, `matrix-selection.cjs` | `KONE-REG-19` | 无显著缺口 |
| `R-MAT-07` 五层无损可逆精简漏斗 | `test_point_evaluation.py`, `test_refinement_api.py`, `test_business_scenarios.py`, `test_scenarios_api.py`, `test_business_flows.py`, `test_flows_api.py`, `test_risk_scope.py`, `test_risk_api.py`, `test_change_impact.py`, `test_impact_api.py`, `test_ticketing_matrix.py` | `matrix-refine.cjs`, `matrix-scenarios.cjs`, `matrix-flows.cjs`, `matrix-risk.cjs`, `matrix-impact.cjs` | `KONE-REG-20`, `KONE-REG-186`, `KONE-REG-187` | 按已有步骤聚合，区分场次、金额归属和上下限。并发锁座、退票驳回和时间边界单列，原标准中的票务异常和边界不因外围描述暂缓 |
| `R-MAT-08` 分批生成与采纳追溯 | `test_jobs.py`, `test_p0.py`, `test_batch_regressions.py` | `p0-workbench.cjs` | `KONE-REG-21` | `jobs.py` 会话内存键清理泄漏已修复 |
| `R-MAT-09` 禅道 Bug 转回归用例 | `test_bugs.py`, `test_bug_regression.py` | `test_bugs_ui.cjs` | `KONE-REG-22` | 真实线上漏测 Bug 端到端验收样本仍为 0 |
| `R-MAT-10` 辅助设计来源与权限 | `test_design_assist.py`, `test_operation_guide.py`, `test_process_sources.py`, `test_source_reader.py` | `p0-workbench.cjs`, `zentao-input.cjs`, `ai-source-flow.cjs`, `source-reader.cjs` | `KONE-REG-18`, `KONE-REG-321`, `KONE-REG-334` | 核对资料选项、候选与复用的区别，重试时复核原资料权限与版本 |
| `R-MAT-11` 脱敏占位符与 OCR 地址 | `test_self_review.py`, `test_fact_check.py`, `test_zentao_inline.py` | `self-review.cjs` | `KONE-REG-24` | 真实截图 OCR 域名误识拦截抽检 |
| `R-MAT-12` 单文件上传上限统一 | `test_upload_parameters.py`, `test_batch_regressions.py` | — | `KONE-REG-33` | 三处限额口径已统一至 `max_upload_mb`（默认 10 MiB） |
| `R-MAT-13` 需求与所选任务中的 Figma 资料 | `test_figma.py`, `test_core.py`, `test_operation_guide.py` | `zentao-input.cjs`（任务选择） | `KONE-REG-88` | 用授权样稿核对文件目录、节点截图与未选任务隔离 |
| `R-MAT-14` 按评审轮次分析测试点和覆盖矩阵 | `test_delivery_delegate.py`, `test_operation_guide.py`, `test_review_dispatch.py` | `delivery-review.cjs`, `delivery-review-http.cjs`, `matrix-review.cjs` | `KONE-REG-101`, `KONE-REG-102`, `KONE-REG-139`, `KONE-REG-192` | 按本轮资料分析，快照强制核对。规则清晰可自主生成草稿，人工确认后才入库 |
| `R-MAT-15` 流程分支覆盖 | `test_document_flow.py`, `test_regression_suggestions.py` | `matrix-regression.cjs` | `KONE-REG-147` | 确认分支条件不会跨测试点拼接、重复引用只计一次，区分流程缺口和实际执行结果 |
| `R-MAT-16` 回归建议人工纳入 | `test_regression_suggestions.py`, `test_design_graph.py` | `matrix-regression.cjs` | `KONE-REG-148` | 按授权复核来源、跨模块关联与历史用例，勾选后待确认，撤权不再使用，评审委派不扩充资料 |
| `R-MAT-17` 同范围同主题归并澄清 | `test_group_decisions.py`, `test_operation_guide.py` | `insights.cjs`, `decision-exclusions.cjs` | `KONE-REG-196` | 核对相同问题只同步未答待决项，仍须手动确认。归并澄清仅选中项重新匹配，冲突、核图、跨厂商、旧修订和重复提交被拒绝，不提交范围或入库 |
| `R-MAT-18` 明示验收条款逐项核对 | `test_required_coverage.py` | `matrix-required.cjs` | `KONE-REG-306`, `KONE-REG-307`, `KONE-REG-308` | AC01 核对分段与条款两种计数、错误及过宽引文、补录重匹配、旧修订和未勾选项。真实文档的同义改写仍需人工核对 |
| `R-MAT-19` 回退核对和单段重试 | `test_matrix_recovery.py`, `test_matrix_batches.py`, `test_operation_guide.py` | `matrix-recovery.cjs`, `matrix-analysis.cjs` | `KONE-REG-309`, `KONE-REG-310`, `KONE-REG-311` | AC05 首批与续批四类原因、无结果不推进、按段预览与重试、修改保存、人工核对与刷新回读。使用隔离资料和模拟模型 |
| `R-MAT-20` 资料补读与分段定位 | `test_source_reading.py`, `test_source_windows.py`, `test_task_materials.py`, `test_operation_guide.py`, `test_word_snapshot.py` | `task-materials.cjs` | `KONE-REG-313`, `KONE-REG-314`, `KONE-REG-330` | AC02、03 核对原件摘要、旧版与现版 Word 解析、预览和全长、缺页及尾部隔离。保留跨段条件、引文归属和忽略项检查。真实飞书权限、复杂表格及扫描页另验 |
| `R-MAT-21` 逐点依据与逐条断言 | `test_generation_evidence.py`, `test_cited_assertions.py`, `test_operation_guide.py` | `task-materials.cjs`, `decision-exclusions.cjs` | `KONE-REG-316`, `KONE-REG-328` | AC07 核对分批依据、跨文档限制、缺失预期、伪造覆盖和编辑采纳。复测 #1225 无标题引文、等义核准、条件改动和答复列为必测。真实版本和业务例外另行签认 |
| `R-MAT-22` 关联任务读取、容错与恢复 | `test_zentao_task_client.py`, `test_zentao_task_read.py`, `test_zentao_task_access.py`, `test_delegate.py`, `test_operation_guide.py` | `zentao-task-read.cjs`, `zentao-task-read-http.cjs`, `operation-guide.cjs` | `KONE-REG-337`, `KONE-REG-338`, `KONE-REG-339`, `KONE-REG-340` | 模拟 #1225 的 12 项关联任务、慢响应、站点加载页限次重试、缺图保留正文、无效响应、单项和批量重试、取消和重启。核对资料去重及权限。真实禅道与语雀授权、响应时长需另测 |

## 04 · 数字员工编制、弹性调度与自主自检（`R-WF-*`）

| PRD 规则 | 后端自动化（`backend/tests/`） | 浏览器自动化（`backend/tests/`） | L2 回归用例 | 真实联调 / 覆盖缺口 |
|---|---|---|---|---|
| `R-WF-01` 委派显式授权与幂等 | `test_delegate.py`, `test_delegated_sources.py`, `test_zentao_task_read.py`, `test_zentao_task_access.py`, `test_operation_guide.py` | `delegate-flow.cjs`, `home-parallel.cjs`, `home-queue-flow.cjs` | `KONE-REG-23`, `KONE-REG-213`, `KONE-REG-337`, `KONE-REG-340` | 核对单项失败后继续读取其他项，缺图时保留正文。委派暂停后在原范围内重试或补充资料，人工确认分析 |
| `R-WF-02` 常驻与弹性临时员工 | `test_workforce.py`, `test_elastic_dispatch.py`, `test_employee_metrics.py` | `employee-roster.cjs`, `elastic-home.cjs`, `home-parallel.cjs`, `home-queue-flow.cjs` | `KONE-REG-23`, `KONE-REG-213` | 无显著缺口 |
| `R-WF-03` 公平调度与空闲回收 | `test_dispatch.py`, `test_fair_dispatch.py`, `test_scheduler_admin.py`, `test_personal_story.py` | `scheduler-admin.cjs`, `scheduler-workbench.cjs`, `home-parallel.cjs`, `home-queue-flow.cjs` | `KONE-REG-24`, `KONE-REG-213` | 多人同时满负载压测下的 PostgreSQL 连接池表现 |
| `R-WF-04` 四级优先级与老化 | `test_fair_dispatch.py`, `test_mode_dispatch.py`, `test_personal_story.py` | `scheduler-admin.cjs` | `KONE-REG-24`, `KONE-REG-213` | 无显著缺口 |
| `R-WF-05` 释放员工与任务转派 | `test_job_worker.py`, `test_dispatch.py` | `employee-roster.cjs` | `KONE-REG-23` | 无显著缺口 |
| `R-WF-06` 自主澄清与证据护栏 | `test_autonomy.py`, `test_resolution.py`, `test_fact_check.py` | `delegate-flow.cjs` | `KONE-REG-24` | 真实在线模型澄清准确率需 L3 Eval 量化 |
| `R-WF-07` 独立上下文草稿自检 | `test_self_review.py`, `test_review_groups.py`, `test_qa_model.py` | `self-review.cjs`, `review-groups.cjs` | `KONE-REG-24` | 真实大模型自检误报/漏报率需 L3 Eval 量化 |
| `R-WF-08` 受控修复与二次盲审 | `test_draft_repair.py`, `test_self_review.py` | `self-review.cjs` | `KONE-REG-24` | 同上 |
| `R-WF-09` 自检问题核对门禁 | `test_self_review.py`, `test_review_groups.py`, `test_review_recovery.py` | `self-review.cjs`, `review-groups.cjs` | `KONE-REG-24`, `KONE-REG-312` | 核对后原文变化、模型自检不可用及重复采纳 |
| `R-WF-10` 今日工作概览与重启恢复 | `test_work_report.py`, `test_home_progress.py`, `test_job_worker.py`, `test_personal_story.py` | `ai-work-report.cjs`, `home-parallel.cjs`, `home-queue-flow.cjs`, `next-work.cjs` | `KONE-REG-34`, `KONE-REG-214`, `KONE-REG-248`, `KONE-REG-249` | 真实进程 `SIGTERM` 重启后断点续跑实测 |
| `R-WF-11` 研发评审委派与草稿自检 | `test_delivery_delegate.py`, `test_delivery_review_privacy.py`, `test_review_dispatch.py`, `test_operation_guide.py` | `delivery-review.cjs`, `delivery-review-http.cjs` | `KONE-REG-100`, `KONE-REG-192` | 同一账号同轮复用，不同账号或轮次独立，删除后可重新委派，撤权后不可见。仅按本轮资料生成并自检，示例快照需核图，人工采纳后入库。真实模型质量另行抽检 |
| `R-WF-12` 双审后自动委派小卡 | `test_review_dispatch.py`, `test_operation_guide.py`, `test_personal_inbox.py` | `delivery-review.cjs`, `next-work.cjs` | `KONE-REG-193`, `KONE-REG-194`, `KONE-REG-251` | 个人确认本团队订阅，核对同轮去重、模型与权限变化、未入队提示和补派，不回退评审 |
| `R-WF-13` 研发委派脱敏追踪 | `test_review_dispatch.py`, `test_execution_trace.py`, `test_operation_guide.py` | `execution-trace.cjs` | `KONE-REG-195` | 核对 SR 与同号禅道需求隔离，管理员仅见研发任务元数据，不展示评审原文和模型输入输出 |
| `R-WF-14` 中断与继续 | `test_job_interrupt.py`, `test_operation_guide.py`, `test_zentao_task_read.py`, `test_zentao_task_access.py` | `job-interrupt.cjs`, `zentao-task-read.cjs` | `KONE-REG-215`, `KONE-REG-338`, `KONE-REG-340` | 核对排队移除、运行中停止、刷新后继续、权限与旧轮次隔离。外部模型在途请求的返回时间另测。区分委派中断与手动读取时取消 |
| `R-WF-15` 漏提与回退暂停委派 | `test_required_coverage.py`, `test_review_dispatch.py` | `matrix-required.cjs` | `KONE-REG-306`, `KONE-REG-307`, `KONE-REG-308` | 两类委派检查缺项暂停、空候选回退、补齐后单次续办与完整放行。浏览器回归走禅道委派，研发双审使用隔离数据，真实模型效果待验证 |
| `R-WF-16` 暂停与恢复校验 | `test_matrix_recovery.py`, `test_review_recovery.py`, `test_delivery_delegate.py`, `test_required_coverage.py`, `test_review_dispatch.py`, `test_delegate.py` | `matrix-recovery.cjs`, `matrix-required.cjs` | `KONE-REG-309`, `KONE-REG-310`, `KONE-REG-311`, `KONE-REG-312` | AC06 未核对、补齐、来源失效与重放。自检问题、不可用及人工采纳由服务端回归覆盖。真实委派与模型联调另验 |
| `R-WF-17` 资料隔离与过期回调 | `test_task_materials.py`, `test_delivery_delegate.py`, `test_late_turn.py`, `test_matrix_batches.py`, `test_trace_feedback.py` | `matrix-analysis.cjs` | `KONE-REG-317`, `KONE-REG-318` | AC08、09 核对授权、锁定版本、图片地址、旧评价、暂停恢复、迟到回调和并发采纳。真实客户及跨进程切换另验 |

## 05 · 企业知识服务、产品问答与需求池（`R-EK-*`）

| PRD 规则 | 后端自动化（`backend/tests/`） | 浏览器自动化（`backend/tests/`） | L2 回归用例 | 真实联调 / 覆盖缺口 |
|---|---|---|---|---|
| `R-EK-01` 三级独立授权模型 | `test_enterprise.py`, `test_platform.py` | `p0-workbench.cjs` | `KONE-REG-25` | 正式已授权语雀/飞书产品文档库尚待填充 |
| `R-EK-02` 规范链接与元数据 | `test_enterprise.py`, `test_knowledge.py` | `p0-workbench.cjs` | `KONE-REG-25` | 无显著缺口 |
| `R-EK-03` 分段索引与撤回清理 | `test_enterprise.py` | `p0-workbench.cjs` | `KONE-REG-26` | 大规模文档库（千篇级）同步耗时与内存占用 |
| `R-EK-04` 引用前实时修订复核 | `test_enterprise.py`, `test_p0.py`, `test_resolution.py`, `test_prd_publication.py` | `p0-workbench.cjs` | `KONE-REG-26`, `KONE-REG-163` | 新版生效后，旧引用失效且不会静默改为新正文 |
| `R-EK-05` 产品问答默认范围与筛选 | `test_platform.py`, `test_product_eval.py` | `p0-workbench.cjs` | `KONE-REG-25` | 真实业务规则文档多轮追问质量验收 |
| `R-EK-06` 问答降级按权限展示摘要或原文 | `test_platform.py`, `test_product_eval.py` | `p0-workbench.cjs` | `KONE-REG-25` | 无显著缺口 |
| `R-EK-07` 需求池聚合与批量入库 | `test_pool.py`, `test_archive_knowledge.py` | `p0-workbench.cjs`, `archive-knowledge.cjs` | `KONE-REG-27` | 已接入 2025/2026 真实禅道 2,793 条需求 |
| `R-EK-08` 测试用例关联追溯 | `test_platform.py`, `test_pool.py` | `p0-workbench.cjs` | `KONE-REG-27` | 无显著缺口 |
| `R-EK-09` 历史文档搜索纯化中心与地址入库 | `test_archive_knowledge.py`, `test_feature_specs.py`, `test_archive_objects.py`, `test_legacy_objects.py`, `test_operation_guide.py`, `test_activity_sources.py` | `archive-knowledge.cjs`, `figma-archive.cjs` | `KONE-REG-26`, `KONE-REG-91`, `KONE-REG-190`, `KONE-REG-191`, `KONE-REG-323` | 核对归档文档分析时的来源与修订、禅道/飞书/语雀/Figma 地址入库、多模块归属、原图预览与缺图核对及一键进入/移出 AI 知识库 |
| `R-EK-10` 统一产品-模块目录树与现行 PRD 工作区 | `test_feature_specs.py`, `test_activity_sources.py`, `test_operation_guide.py` | `archive-knowledge.cjs` | `KONE-REG-26`, `KONE-REG-323` | 核对归档文档编号、增量合成的现行稿和换版后回看。统一研发大盘 105 产品 + 禅道官方模块字典（两级树），支持产品/模块现行 PRD 幂等初始化与同步 AI 知识库 |
| `R-EK-11` 现行 PRD 编辑与图片 | `test_feature_specs.py`, `test_object_images.py`, `test_operation_guide.py` | `prd-editor.cjs` | `KONE-REG-37`, `KONE-REG-90`, `KONE-REG-137`, `KONE-REG-189` | 用实际浏览器粘贴截图，核对表格、流程图保存回读与图片权限 |
| `R-EK-12` 正文历史与同步 | `test_feature_specs.py`, `test_delivery_review.py`, `test_operation_guide.py` | `prd-editor.cjs` | `KONE-REG-38`, `KONE-REG-98`, `KONE-REG-139`, `KONE-REG-163` | 核对多窗口冲突、恢复后再保存、手动同步限制、评审发布状态和受评审引用的 PRD 禁删 |
| `R-EK-13` 独立 PRD 文件 | `test_feature_specs.py`, `test_object_images.py`, `test_archive_objects.py`, `test_operation_guide.py` | `prd-editor.cjs`, `archive-knowledge.cjs` | `KONE-REG-69`, `KONE-REG-189`, `KONE-REG-190` | 核对产品与模块联动下拉、本人权限及副本与目录现行 PRD 隔离。复制归档和查看副本配图均须具备原文与下载权限 |
| `R-EK-14` PRD 模板管理 | `test_feature_specs.py`, `test_operation_guide.py` | `prd-editor.cjs`, `prd-templates.cjs` | `KONE-REG-78` | 核对表格回读、默认模板、替换确认及管理权限 |
| `R-EK-15` Figma 快照与 PRD 修订 | `test_figma.py`, `test_object_images.py`, `test_feature_specs.py`, `test_operation_guide.py` | `prd-figma.cjs` | `KONE-REG-89`, `KONE-REG-90`, `KONE-REG-93`, `KONE-REG-189` | 核对选框、仅插链接、历史图、跨库权限、拒绝授权与限流 |
| `R-EK-16` Figma 设计稿归档与核验 | `test_figma_archive.py`, `test_operation_guide.py` | `figma-archive.cjs` | `KONE-REG-91`, `KONE-REG-92`, `KONE-REG-93` | 核对同版多来源、新版待核验、显式授权替换及缺图重试 |
| `R-EK-17` 大图解析与证据校准 | `test_visual_engine.py`, `test_visual_review.py` | `visual-review.cjs` | `KONE-REG-137`, `KONE-REG-138` | 用本机 OCR 核对图中原文和位置，模拟视觉服务预算不足、数字冲突及跨区连线 |
| `R-EK-18` 图文复核和批量解析 | `test_visual_review.py`, `test_archive_reading.py` | `visual-review.cjs`, `archive-knowledge.cjs` | `KONE-REG-139`, `KONE-REG-140` | 核对旧页面冲突、图片确认不触发发布、排队去重、失败重试、批次预算和跨库权限 |
| `R-EK-19` 文档流程、表格和插图 | `test_document_flow.py` | `visual-review.cjs` | `KONE-REG-141`, `KONE-REG-142`, `KONE-REG-143` | 对照扫描 PDF、含图 Word、Excel 合并单元格、原生图和 Mermaid，检查页码、条件、表头及识别限制 |
| `R-EK-20` Figma 跨模块影响 | `test_design_graph.py`, `test_figma.py` | `visual-review.cjs`, `matrix-regression.cjs` | `KONE-REG-144`, `KONE-REG-145`, `KONE-REG-146` | 核对画框归属、新旧跳转、组件引用证据、缺失目标与撤权边界 |
| `R-EK-21` 筛选记忆与建议 | — | `simple-workspace.cjs`、`assist-memory.cjs` | `KONE-REG-154` | 验证目录删改后不恢复失效选项，关键词不跨产品误用 |
| `R-EK-22` 文档主操作与更多 | `test_archive_knowledge.py` | `next-work.cjs`、`archive-knowledge.cjs` | `KONE-REG-155` | 核对不同权限下的核验、废弃、知识库同步与取消 |
| `R-EK-23` 空结果与加载失败 | `test_archive_knowledge.py` | `next-work.cjs` | `KONE-REG-156` | 实测慢网络、切换产品和无权读取时的恢复路径 |
| `R-EK-24` 继承归档范围 | `test_archive_knowledge.py` | `next-work.cjs` | `KONE-REG-157` | 核对同名模块无法误挂到其他产品 |
| `R-EK-25` 评审发布和旧版归档 | `test_published_regression.py`, `test_prd_publication.py`, `test_operation_guide.py` | `prd-editor.cjs`, `delivery-review-http.cjs` | `KONE-REG-162`, `KONE-REG-163`, `KONE-REG-164`, `KONE-REG-166`, `KONE-REG-167` | 只发布锁定的正文与已确认说明，旧版留痕、引用失效，源归档和其他同模块参考资料分别处理 |
| `R-EK-26` 评审发布授权 | `test_prd_publication.py`, `test_operation_guide.py`, `test_activity_sources.py` | `prd-editor.cjs`, `delivery-review-http.cjs` | `KONE-REG-162`, `KONE-REG-165`, `KONE-REG-166`, `KONE-REG-324` | 新来源不自动授权产品助手，PRD 问答区分编辑草稿和可见知识，废弃后不再引用 |
| `R-EK-27` 原归档停用 | `test_prd_archive_retirement.py`, `test_operation_guide.py` | `archive-knowledge.cjs` | `KONE-REG-167` | 隔离同模块或共享来源的其他文档，停用原归档后只供回查，不得重新启用或覆盖 |
| `R-EK-28` 预检与现行规则来源 | `test_prd_precheck.py`, `test_prd_precheck_engine.py`, `test_operation_guide.py` | `prd-editor.cjs`, `delivery-review-http.cjs` | `KONE-REG-181`, `KONE-REG-182`, `KONE-REG-183`, `KONE-REG-184` | 核实单篇保存、同篇生效版、角色授权、范围隔离与多产品缺少依据时的提示 |
| `R-EK-29` 业务规则版本与授权 | `test_business_rules.py`, `test_operation_guide.py` | `business-rules.cjs`, `simple-workspace.cjs` | `KONE-REG-201` | 核对草稿隔离、批准设计、上线凭据、修订与停用历史，切换文档和业务规则入口 |
| `R-EK-30` 规则适用范围与引用 | `test_business_rules.py`, `test_operation_guide.py` | `business-rules.cjs`, `p0-workbench.cjs` | `KONE-REG-202` | 核对客户优先、范围冲突、批准设计与已上线引用分离、敏感范围禁止回退及响应前撤权。真实问答质量另行抽检 |
| `R-EK-31` 委派测试点引用已批准设计 | `test_business_rules.py`, `test_operation_guide.py` | `business-rules.cjs` | `KONE-REG-206` | 禅道委派须显式勾选知识库。核对同库、AI 授权、客户覆盖、版本、厂商及撤权重检，个人和双审任务均不取独立规则，禁止替换旧引用和自动入库 |
| `R-EK-32` 标准产品学习 | `test_product_stream.py`, `test_product_citations.py`, `test_operation_guide.py` | `product-flows.cjs`, `zentao-input.cjs` | `KONE-REG-216` | 复核岗位、当前修订公开、双重引用授权、标准产品、项目和对话边界、附件提取及历史回填 |
| `R-EK-33` 问答处理过程 | `test_product_stream.py`, `test_ai_activity.py`, `test_activity_sources.py` | `product-flows.cjs`, `ai-process.cjs` | `KONE-REG-217`, `KONE-REG-324` | 核对引用编号、来源定位、仅有摘要和无模型回退，部署后复核代理不缓冲事件 |
| `R-EK-34` 本地引用与外部参考 | `test_product_citations.py`, `test_prd_publication.py`, `test_operation_guide.py`, `product-document.test.cjs` | `product-flows.cjs` | `KONE-REG-218` | 本地原件和快照、宽表与多行单元格、定位高亮、原文切换、归档与评审版配图、表格内图、流程图缩放与源码、缺图与外链、禅道原链接及语雀飞书参考、仅问答、撤权和换版。真实源站权限另验 |
| `R-EK-35` 项目授权和文档分级 | `test_knowledge_acl.py`, `test_product_citations.py`, `test_product_stream.py`, `test_archive_objects.py`, `test_figma.py` | `knowledge-access.cjs`, `product-flows.cjs` | `KONE-REG-230`, `KONE-REG-231`, `KONE-REG-232` | 核对历史客户项目归属、公开学习与云端传输分别按当前修订授权 |

## 06 · 模型治理、执行追踪与运维反馈（`R-GOV-*`）

| PRD 规则 | 后端自动化（`backend/tests/`） | 浏览器自动化（`backend/tests/`） | L2 回归用例 | 真实联调 / 覆盖缺口 |
|---|---|---|---|---|
| `R-GOV-01` 四种模式、旧版后端升级提示、账号权限与云端推理和向量限制 | `test_model_settings.py`, `test_model_modes.py`, `test_mode_dispatch.py`, `test_mode_embedding.py`, `test_chatgpt_runtime.py` | `model-modes.cjs`, `model-settings.cjs` | `KONE-REG-28` | 真实本机 Ollama `qwen3.8:27b` 队列并发等待与超时实测 |
| `R-GOV-02` 密钥解密检查、Sol / Astra 工具结果回传、ChatGPT 首次切换与恢复时按场景使用 GPT-6、手选 GPT-5.4、保存选择、推荐搭配双服务校验与整批应用、图片外发与降级 | `test_model_settings.py`, `test_chatgpt_runtime.py`, `test_model_evaluation.py`, `test_cloud_retry.py`, `test_workspace_assistant.py`, `test_work_skills.py`, `test_story_impact.py`, `test_prd_precheck_engine.py`、`test_interactive.py`、`test_activity_sources.py` | `model-settings.cjs`, `prd-editor.cjs`, `delivery-review.cjs` | `KONE-REG-28`、`KONE-REG-29`、`KONE-REG-117`、`KONE-REG-177`、`KONE-REG-182`、`KONE-REG-184`、`KONE-REG-185`、`KONE-REG-304`、`KONE-REG-324` | 核对 ChatGPT 模式下首页工作方法默认及推荐搭配均用 Luna，混合模式下验证 Flash、手选覆盖与禁云，检查单次上限、同账号并发预扣和结算。抽检 GPT 图文请求，核对小卡对话和首页意图识别在默认、推荐、重置后依次调用 Luna、DeepSeek Flash、Luna，另验独立云端视觉模型（`VISION_API_KEY`） |
| `R-GOV-03` OpenAI 独立密钥与视觉密钥区分、配置引导、DeepSeek 防误填与历史误配拦截、自定义域名兼容、Fernet 加密与 HTTPS | `test_model_settings.py`, `test_chatgpt_runtime.py`, `test_model_evaluation.py` | `model-settings.cjs` | `KONE-REG-29` | 反向代理 HTTPS 环境下密钥修改与备份恢复演练 |
| `R-GOV-04` AI 调用与反馈、模型对比评测、用量、计费日历、GPT 缓存与长输入计价 | `test_model_billing.py`, `test_chatgpt_runtime.py`, `test_model_evaluation.py`, `test_platform.py`, `test_runtime_logs.py`, `test_operation_guide.py` | `model-settings.cjs`, `model-metrics.cjs`, `navigation.cjs` | `KONE-REG-29`, `KONE-REG-235` | 核对页内四个视图的个人和团队范围，抽查真实模型权限、API 账单与额度。用脱敏样本人工复核误判与遗漏 |
| `R-GOV-05` AI 执行追踪（仅管理员） | `test_execution_trace.py`, `test_trace_feedback.py`, `test_review_dispatch.py` | `execution-trace.cjs`, `trace-feedback.cjs` | `KONE-REG-30`, `KONE-REG-195` | 核对普通任务追踪与内部研发任务的敏感字段隔离 |
| `R-GOV-06` 追踪脱敏与保留清理 | `test_trace_privacy.py`, `test_execution_trace.py` | `execution-trace.cjs` | `KONE-REG-30` | 无显著缺口 |
| `R-GOV-07` 对话评分与图文评价 | `test_trace_feedback.py`, `test_support.py`, `test_object_images.py` | `trace-feedback.cjs` | `KONE-REG-31`, `KONE-REG-189` | 核对截图可见范围和保存失败后原评价的完整性 |
| `R-GOV-08` 提意见、我的意见与意见管理 | `test_support.py`, `test_trace_feedback.py`, `test_object_images.py`, `test_operation_guide.py` | `support-flow.cjs`, `navigation.cjs`, `next-work.cjs` | `KONE-REG-31`, `KONE-REG-189`, `KONE-REG-233`, `KONE-REG-256` | 核对本人回复、截图可见范围、撤销写入和删除时的图片保留情况 |
| `R-GOV-09` 操作指引每章均有问答、点击直读与草稿保留、四种模式的三级回答、截图逐次授权与暂缓明细 | `test_operation_guide.py`, `test_guide_updates.py`, `test_guide_impact.py`, `test_chatgpt_runtime.py`, `test_activity_sources.py` | `operation-guide.cjs`, `matrix-impact.cjs` | `KONE-REG-32`, `KONE-REG-324` | 核对生成参考与回答标注的章节，抽查本地与云端的截图问答质量 |
| `R-GOV-10` 提示词版本指纹 | `test_platform.py`, `test_execution_trace.py` | — | `KONE-REG-30` | 无显著缺口 |
| `R-GOV-11` 私有对象存储与历史文件迁移 | `test_object_storage.py`, `test_object_images.py`, `test_attachment_objects.py`, `test_archive_objects.py`, `test_legacy_objects.py`, `test_migrate_objects.py`, `test_operation_guide.py` | `operation-guide.cjs`（指引交互） | `KONE-REG-189`, `KONE-REG-190`, `KONE-REG-191` | 模拟存储验证新旧文件、权限、语雀归档 PNG 内容校验、回读校验、异常保留与跨桶复制。部署后核验原链接、私有桶权限和恢复能力 |
| `R-GOV-12` AI 效能评估与周期对比 | `test_insights.py`, `test_operation_guide.py` | `insights.cjs` | `KONE-REG-204`, `KONE-REG-235` | 复核本人活动、管理员全平台、可见团队交付、等长上期、无样本与未计价调用 |
| `R-GOV-13` 矩阵样本评测与基线对比 | `test_insights.py`, `test_operation_guide.py` | `insights.cjs` | `KONE-REG-205` | 核对无基线与前后互换、漏测、错误复用、回退与修复、管理员权限和最近三十次摘要 |
| `R-GOV-14` 本人调用与权限隔离 | `test_ai_activity.py`, `test_operation_guide.py`, `test_activity_sources.py`, `test_source_reader.py`, `test_zentao_task_read.py`, `test_zentao_task_access.py` | `ai-activity.cjs`, `operation-guide.cjs`, `ai-process.cjs`, `source-reader.cjs`, `zentao-task-read.cjs`, `zentao-task-read-http.cjs` | `KONE-REG-207`, `KONE-REG-208`, `KONE-REG-323`, `KONE-REG-334`, `KONE-REG-337`, `KONE-REG-339` | 核对运行中与已完成调用、查看本人来源、撤权与修订变化、摘要隔离、失败重试和用量。运行中记录仅覆盖当前进程。当前对话的读取记录独立于模型调用，按任务归属限制访问 |
| `R-GOV-15` 测试助手处理步骤、分段原文与阻塞定位 | `test_job_process.py`, `test_matrix_batches.py`, `test_operation_guide.py`, `test_process_sources.py`, `test_source_reader.py`, `test_zentao_task_read.py`, `test_zentao_task_access.py` | `case-progress.cjs`, `source-reader.cjs`, `job-process.cjs`, `zentao-input.cjs`, `home-parallel.cjs`, `matrix-analysis.cjs`, `matrix-batch-workbench.cjs`, `operation-guide.cjs`, `ai-process.cjs`, `ai-source-flow.cjs`, `zentao-task-read.cjs`, `zentao-task-read-http.cjs` | `KONE-REG-209`, `KONE-REG-210`, `KONE-REG-321`, `KONE-REG-322`, `KONE-REG-333`, `KONE-REG-334`, `KONE-REG-337`, `KONE-REG-338` | 核对六步状态、定位、整步折叠、文档复核、「只看来源」、检索候选、生成参考、引文和复用，旧版用例不被新修订替换。并行任务、追问、重试与分阶段回看按原权限隔离。第 2 步展示关联任务完成数、失败原因与单项重试入口 |
| `R-GOV-16` 对话与工具授权 | `test_ai_safety.py`, `test_core.py`, `test_delegated_sources.py` | `workspace-assistant.cjs`, `job-process.cjs` | `KONE-REG-224`, `KONE-REG-225`, `KONE-REG-226` | 使用脱敏业务语料复核误拦及漏检 |
| `R-GOV-17` 模型传输和脱敏 | `test_gateway_safety.py`, `test_operation_guide.py`, `test_execution_trace.py` | `operation-guide.cjs`, `p0-workbench.cjs` | `KONE-REG-227`, `KONE-REG-228` | 模拟模型及切换授权，部署前另用虚构资料核对实际出口 |
| `R-GOV-18` 安全事件 | `test_ai_safety.py`, `test_transfer_permissions.py`, `test_knowledge_acl.py` | `ai-security.cjs` | `KONE-REG-229`, `KONE-REG-234` | 事件含固定原因，不含对话原文。核对筛选、分页及配置入口 |
| `R-GOV-19` 独立演示站和整场清理 | `test_demo_server.py`, `test_demo_delivery.py`, `test_demo_product.py`, `test_demo_testing.py`、`test_operation_guide.py` | `demo-workspace.cjs` | `KONE-REG-241` | 核对五种账号、快捷提问中的研发进度和发版风险，以及常用页面中的驾驶舱，验证普通成员、未确认或过期批次无法清理，确认后只清除本场 |
| `R-GOV-20` 上下文保留策略 | `test_context_policy.py`、`test_home_context.py`、`test_context_suggestions.py`、`test_operation_guide.py` | `context-policy.cjs`、`home-context.cjs`、`home-recent.cjs`、`context-suggestions.cjs` | `KONE-REG-274` 至 `KONE-REG-276`、`KONE-REG-293`、`KONE-REG-296` | 核对标题旁的查看期限、跨活跃期仍可见、365 天边界和较短完整历史期限、仅摘要排除、置顶不续期、管理冲突及原记录和推荐期限。 |
| `R-GOV-21` 完整请求容量 | `test_request_budget.py`, `test_task_materials.py`, `test_source_windows.py`, `test_generation_evidence.py`, `test_gateway_safety.py`, `test_operation_guide.py` | — | `KONE-REG-315` | AC04 本机 32K 模拟输入、缩批及路由拦截。真实模型词表、图像用量和模板开销需按部署核实 |
| `R-GOV-22` 任务计量与分组 | `test_request_budget.py`, `test_task_materials.py`, `test_interactive.py`, `test_operation_guide.py`, `test_insights.py`, `test_ai_activity.py` | `task-materials.cjs` | `KONE-REG-319` | AC10 比较分词估算、输出预留、已知与未知、回执去重及首页已有额度。服务商账单与真实观察期另验 |
| `R-GOV-23` 离线对照与业务核验 | `test_reliability.py` | — | `KONE-REG-320` | AC11 合成回放验证对照条件、覆盖、执行及成本判定。独立人工标注、真实执行回读与审核证据另验 |
| `R-GOV-24` 配置凭据脱敏与旧资料隔离 | `test_configuration_credentials.py`, `test_credential_quarantine.py`, `test_legacy_app_tokens.py`, `test_knowledge.py` | — | `KONE-REG-326`, `KONE-REG-329` | 模拟 #4482 跨行配置、嵌套回显和 AppKey、Token。核对附件、矩阵、导出、复用、知识检索、向量化与旧缓存。历史资料只读，不试用凭据 |

## 07 · 预留边界与部署验收（`R-PLAN-*`）

| PRD 规则 | 后端自动化 | 浏览器自动化 | L2 回归用例 | 真实联调 / 覆盖缺口 |
|---|---|---|---|---|
| `R-PLAN-02` 非停车业务场景与流程 | `test_ticketing_matrix.py`, `test_operation_guide.py` | `operation-guide.cjs` | `KONE-REG-186`, `KONE-REG-187` | 首批虚构票务样例，仍需脱敏实际需求和人工标注验证。会员次卡、财务报表尚未接入 |
| `R-PLAN-03` 跨岗位业务接入 | `test_story_desk.py`, `test_operation_guide.py` | `story-desk.cjs` | `KONE-REG-168`, `KONE-REG-170`, `KONE-REG-180` | 本地需求与演示分开，手动关联见 R-WS-35，未接入写回禅道和双向同步 |
| `R-PLAN-04` 离线矩阵评测 | `test_evaluate_matrix.py` | — | [L3 退款样例](eval-set-guide.md) | 固定规则对齐、必测及 P0 遗漏、误复用、空分母、回归退出码。仅验证脚本与合成样例，真实黄金集待标注 |
| `R-PLAN-05` 自动执行试点边界 | `test_execution_assets.py`、`test_execution_center.py`、`test_guide_updates.py`、`test_step_files.py` | `execution-center.cjs`、`step-files.cjs`、`p0-workbench.cjs`、`plans-and-reviews.cjs` | `KONE-REG-35`、`KONE-REG-266` | 测试工作台开放执行中心，用例详情、批量操作与复用脚本不直接启动实测，不触及业务 SQL、消息或日志 |
| `R-PLAN-06` 独立服务器迁移基线 | `test_isolation.py` | `lan-reader.cjs` | `KONE-REG-36` | Linux OCR / `.doc` 解析、HTTPS + WSS 反代与全量备份恢复演练 |
| `R-PLAN-07` 研发评审关联指定 PRD 修订 | `test_delivery_review.py`, `test_delivery_delegate.py`, `test_review_dispatch.py` | `delivery-review.cjs`, `delivery-review-http.cjs` | `KONE-REG-89`, `KONE-REG-95`, `KONE-REG-193` | 核对评审快照和委派范围。仅对开启后关联 PRD 的新双审通过轮次自动委派 |

## 08 · 研发管理（`R-RD-*`）

下表对应[研发管理规格](../prd/08-delivery.md)。浏览器与接口回归均使用隔离项目。发布和线上验证只登记状态与说明，测试不操作实际生产系统。

| PRD 规则 | 后端自动化（`backend/tests/`） | 前端检查（`backend/tests/`） | L2 回归用例 | 人工复核重点 |
|---|---|---|---|---|
| `R-RD-01` 团队与角色 | `test_delivery.py` | `delivery.cjs` | `KONE-REG-39` | 非项目成员、项目管理员和平台管理员的权限差异 |
| `R-RD-02` 修订与历史 | `test_delivery.py` | `delivery.cjs` | `KONE-REG-39` | 双窗口过期提交、跨项目评论及刷新后的待办 |
| `R-RD-03` 用户需求与工单 | `test_delivery.py`, `test_delivery_intake.py` | `delivery-work.cjs` | `KONE-REG-40` | 公共账号待认领、同一需求拆分、工单独立结束 |
| `R-RD-04` 产品和技术评审 | `test_delivery.py`, `test_delivery_intake.py`, `test_delivery_review.py` | `delivery-work.cjs`, `delivery-review.cjs`, `delivery-cycle.cjs`, `delivery-trio.cjs` | `KONE-REG-40`, `KONE-REG-99`, `KONE-REG-162`, `KONE-REG-181`, `KONE-REG-185` | 预检或跳过后另行送审，只填正文或链接可评审但不发布、退回重提、修改后留痕、未评审不允许拆任务 |
| `R-RD-05` 任务与工时 | `test_delivery.py` | `delivery-work.cjs` | `KONE-REG-41` | 人员与角色匹配、UI 退回、验收任务唯一 |
| `R-RD-06` 测试与产品验收 | `test_delivery.py`, `test_delivery_bugs.py`, `test_delivery_plan_binding.py` | `delivery-work.cjs` | `KONE-REG-41`, `KONE-REG-42`, `KONE-REG-51` | 有效用例非空且全部通过、退回后重新测试、计划删除保护 |
| `R-RD-07` 迭代与版本 | `test_delivery.py`, `test_delivery_plan_binding.py`, `test_delivery_evidence.py` | `delivery.cjs` | `KONE-REG-42`, `KONE-REG-199` | 核对多迭代、发版人显式确认、风险变化和重复发布拦截 |
| `R-RD-08` Bug 经办权限 | `test_delivery_bugs.py` | `delivery-bugs.cjs` | `KONE-REG-43`, `KONE-REG-44` | 修复人与测试人员分离、失败后回原修复人 |
| `R-RD-09` 生产 Bug | `test_delivery_bugs.py` | `delivery-bugs.cjs` | `KONE-REG-43` | 项目组与产品两条路径，含免发版分支 |
| `R-RD-10` 非生产及迭代 Bug | `test_delivery_bugs.py` | `delivery-bugs.cjs` | `KONE-REG-44` | 验证环境、任务绑定及未关闭时的验收限制 |
| `R-RD-11` 健康度与协同 | — | `delivery-reports.cjs` | `KONE-REG-45` | 空项目、逾期与连续 30 天未更新的日期边界 |
| `R-RD-12` 月度任务与当前负载 | — | `delivery-reports.cjs` | `KONE-REG-46` | 跨月、兼任角色、个人关联 Bug 去重、导出一致 |
| `R-RD-13` 迭代燃尽图 | — | `delivery-reports.cjs` | `KONE-REG-45` | 同日多条日志、任务中途加入、未来不补实际值 |
| `R-RD-14` 评估和分流 | `test_delivery_intake.py`, `test_delivery_bugs.py` | `delivery-work.cjs`, `delivery-bugs.cjs` | `KONE-REG-47` | 评审日期不顺延、回复后重新分流、转换前后关联完整 |
| `R-RD-15` Bug 增减和每日交接 | — | `delivery-reports.cjs`, `delivery-bugs.cjs` | `KONE-REG-48` | 未关严重程度、昨日完成、前后端联调、测试与验收条件 |
| `R-RD-16` 成员排期 | — | `delivery-reports.cjs` | `KONE-REG-49` | 跨周排期、无日期工单、超出窗口的任务工时 |
| `R-RD-17` 分流、计划及待发版 | `test_delivery.py`, `test_delivery_bugs.py` | `delivery.cjs` | `KONE-REG-50` | 计划与承诺日期、发布前核对及历史追溯 |
| `R-RD-18` 岗位指南 | `test_operation_guide.py` | `delivery-guide.cjs`, `delivery-http.cjs` | `KONE-REG-52` | 六岗位流程和生产问题的分支 |
| `R-RD-19` 名单比对 | `test_delivery_directory.py` | `delivery-guide.cjs`, `delivery.cjs` | `KONE-REG-53` | 名单建议、隔离和账号权限 |
| `R-RD-20` 共享需求 | `test_delivery_intake.py` | `delivery-work.cjs`, `delivery-guide.cjs` | `KONE-REG-54` | 多条用户需求复用研发需求及发布进度 |
| `R-RD-21` 岗位拆分 | `test_delivery_directory.py` | `delivery-dispatch.cjs`, `delivery-reports.cjs` | `KONE-REG-55` | 缺岗、自动识别与普通成员去重 |
| `R-RD-22` 分流标记 | `test_delivery_directory.py`、`test_collaboration_rules.py` | `delivery-dispatch.cjs` | `KONE-REG-56`、`KONE-REG-136` | 分流标记可恢复，协作暂停跟进时仍保留验收条件 |
| `R-RD-23` 迭代澄清 | `test_delivery_bugs.py` | `delivery-bugs.cjs` | `KONE-REG-57` | 产品确认、原修复人和独立回归 |
| `R-RD-24` 质量分析 | `test_delivery_bugs.py` | `delivery-bugs.cjs` | `KONE-REG-58` | 首次修复耗时、数据核对和导出范围 |
| `R-RD-25` 容量与月度贡献 | `test_delivery_directory.py` | `delivery-reports.cjs` | `KONE-REG-59` | 容量阈值、按月去重和导出 |
| `R-RD-26` 交接与验收 | — | `delivery-reports.cjs` | `KONE-REG-60` | 待验收单列及个人交接复制 |
| `R-RD-27` 发布追溯 | `test_delivery_intake.py` | `delivery-release.cjs` | `KONE-REG-61` | 可发比例、筛选去重与版本反查 |
| `R-RD-28` 筛选与超期 | `test_delivery_intake.py` | `delivery-work.cjs` | `KONE-REG-62` | 实际提出人、状态分布与到期日 |
| `R-RD-29` 交付项目的产品目录 | `test_delivery_products.py` | `delivery.cjs` | `KONE-REG-63` | 所属产品下拉与历史记录兼容 |
| `R-RD-30` 按产品建版本 | `test_delivery_start.py`, `test_delivery_portfolio.py` | `delivery-http.cjs` | `KONE-REG-64` | 产品首版、连续升级与角色权限 |
| `R-RD-31` 两人协作 | `test_delivery_start.py` | `delivery-cycle.cjs` | `KONE-REG-65` | 新建产品可选两人协作，默认分工不变 |
| `R-RD-32` 交接待办 | `test_desk_delivery.py` | `delivery-todos.cjs`, `next-work.cjs` | `KONE-REG-66`, `KONE-REG-250` | 按进度交接待办并核对两个入口 |
| `R-RD-33` 发版人移交 | `test_delivery_release_owner.py` | `delivery-work.cjs` | `KONE-REG-67` | 仅指定发版人可发布，交接保留历史 |
| `R-RD-34` 双账号交付 | `test_delivery.py` | `delivery-cycle.cjs` | `KONE-REG-68` | 双账号交付、验收退回及并发保护 |
| `R-RD-35` 新建产品 | `test_delivery_portfolio.py`, `test_operation_guide.py` | `delivery-work.cjs`, `delivery-http.cjs` | `KONE-REG-70` | 非测试产品角色仅能查看本人 PRD，目录新增、旧「日常研发」团队和需求来源 |
| `R-RD-36` 跨产品交付 | `test_delivery_portfolio.py` | `delivery.cjs`, `delivery-http.cjs` | `KONE-REG-71` | 多产品交付、验收资料及双向成员隔离 |
| `R-RD-37` 迭代独立排期 | `test_delivery_sprint.py`, `test_operation_guide.py` | `delivery-work.cjs`, `delivery-guide.cjs` | `KONE-REG-72` | 无版本验收和复盘、调整历史、已发布锁定 |
| `R-RD-38` 进度与发版范围 | `test_delivery_portfolio.py`, `test_delivery_sprint.py` | `delivery-http.cjs`, `delivery-release.cjs` | `KONE-REG-73` | 产品与交付项目分别统计，未关联项不进发版清单 |
| `R-RD-39` 三人协作 | `test_delivery_bugs.py` | `delivery-trio.cjs` | `KONE-REG-74` | 产品、研发和测试在同一团队升级版本并关闭迭代 Bug |
| `R-RD-40` 迭代版本 | `test_delivery_bugs.py` | `delivery-bugs.cjs` | `KONE-REG-75` | 提迭代 Bug 时区分目标版本和实际测试包号 |
| `R-RD-41` 并发回归 | `test_delivery_bugs.py` | `delivery-bugs.cjs` | `KONE-REG-76` | 并发提交保留 Bug 草稿并拦截上一轮验证结论 |
| `R-RD-42` 迭代缺陷追溯 | `test_delivery_bugs.py` | `delivery-release.cjs` | `KONE-REG-77` | 按 Bug 编号反查随版本交付的迭代缺陷 |
| `R-RD-43` 产品版本升级 | `test_delivery_portfolio.py` | `delivery-trio.cjs` | `KONE-REG-79` | 旧交付项目有同号版本时从订单管理产品直接升级 |
| `R-RD-44` 版本归属与返回路径 | — | `delivery-http.cjs`、`delivery-work.cjs` | `KONE-REG-80` | 规划和发布时核对归属，切换团队后返回对应列表 |
| `R-RD-45` 产品和项目导出 | — | `delivery-release.cjs`、`delivery-bugs.cjs`、`delivery-reports.cjs` | `KONE-REG-81` | 导出文件名和发版清单区分产品与交付项目 |
| `R-RD-46` 项目状态与计划 | `test_delivery_project_tracking.py` | `delivery-project-tracking.cjs` | `KONE-REG-82` | 维护权限、起止日边界、旧项目和挂起项目逾期 |
| `R-RD-47` 交付项目筛选 | `test_delivery_project_tracking.py`, `test_operation_guide.py` | `delivery-project-tracking.cjs`, `delivery-guide.cjs` | `KONE-REG-83` | 两个入口组合筛选、重置及参与和可见范围 |
| `R-RD-48` 执行总览 | `test_operation_guide.py` | `delivery-execution.cjs`, `delivery-guide.cjs` | `KONE-REG-84` | 按迭代核对工时、延期天数、未关缺陷、明细和动态 |
| `R-RD-49` 需求跟踪矩阵 | `test_operation_guide.py` | `delivery-trace.cjs`, `delivery-guide.cjs` | `KONE-REG-85` | 多来源去重、未拆分需求、跟进筛选和 CSV 范围 |
| `R-RD-50` 测试总览 | `test_delivery_plan_binding.py`, `test_operation_guide.py` | `delivery-trace.cjs`, `delivery-http.cjs` | `KONE-REG-86` | 任务筛选、计划去重、非测试账号和用例删除 |
| `R-RD-51` 跟踪计划与正式绑定 | `test_delivery_plan_binding.py`, `test_operation_guide.py` | `delivery-trace.cjs`, `delivery-guide.cjs` | `KONE-REG-87` | 执行人与改派权限、变更记录脱敏、跟踪与取消、提交时核对结果、绑定后不可替换 |
| `R-RD-52` 关联 PRD 评审版本 | `test_delivery_review.py`, `test_operation_guide.py` | `delivery-review.cjs`, `delivery-review-http.cjs` | `KONE-REG-95`, `KONE-REG-96`, `KONE-REG-139`, `KONE-REG-181` | 多篇 PRD 的选择顺序、归属、权限、正文、数量、并发编辑、设计快照与提交时锁定的图文说明 |
| `R-RD-53` 留存评审轮次和技术设计 | `test_delivery_review.py`, `test_operation_guide.py` | `delivery-review.cjs` | `KONE-REG-98` | 技术退回后重提、变更后重审、追溯旧轮次与文档删除保护 |
| `R-RD-54` 资料访问和委派条件 | `test_delivery_review.py`, `test_delivery_delegate.py`, `test_delivery_review_privacy.py`, `test_operation_guide.py` | `delivery-review.cjs` | `KONE-REG-97`, `KONE-REG-99` | 离开项目后不能借原任务、测试点或采纳结果查看资料，资料不可见时只可退回，旧式评审和未通过技术评审的轮次不可委派 |
| `R-RD-55` 跨项目研发大盘 | `test_delivery_risk.py`, `test_operation_guide.py` | `delivery-overview.cjs` | `KONE-REG-110` | 跨产品去重、范围、分组计数及跳转 |
| `R-RD-56` 版本发布风险评估 | `test_delivery_risk.py`, `test_operation_guide.py`, `test_delivery_evidence.py` | `delivery-overview.cjs`, `delivery-patrol.cjs` | `KONE-REG-111`, `KONE-REG-198` | 核对日期边界、阻断优先级、证据变化和发布前复核 |
| `R-RD-57` 发布风险中的测试计划 | `test_delivery_risk.py`, `test_delivery_patrol.py` | `delivery-trace.cjs` | `KONE-REG-112` | 正式绑定、提前跟踪、无计划及权限隔离 |
| `R-RD-58` 小卡自动巡检 | `test_delivery_patrol.py` | `delivery-overview.cjs`, `delivery-patrol.cjs` | `KONE-REG-113` | 后台触发、立即巡检、去重、已关闭项目 |
| `R-RD-59` 巡检决策分派 | `test_delivery_patrol.py`, `test_delivery_evidence.py` | `delivery-overview.cjs`, `delivery-patrol.cjs`, `ai-work-report.cjs` | `KONE-REG-114`, `KONE-REG-198` | 按岗位分配、临期与过期、同源问题去重及证据失效即时提醒 |
| `R-RD-60` 巡检决策记录与再提醒 | `test_delivery_patrol.py`, `test_operation_guide.py` | `delivery-patrol.cjs`, `delivery-guide.cjs` | `KONE-REG-115` | 权限、说明校验、记录回读、自然日提醒、证据变化、改派及复现 |
| `R-RD-61` 产品评审通过与知识同步 | `test_prd_publication.py`, `test_delivery_review.py`, `test_operation_guide.py` | `delivery-review.cjs`, `delivery-review-http.cjs`, `delivery-guide.cjs` | `KONE-REG-162`, `KONE-REG-163`, `KONE-REG-164`, `KONE-REG-165`, `KONE-REG-167` | 核对多篇同步、旧评审不补发、退回与技术评审不发布、旧版送审拦截、失败时整轮回滚与重试 |
| `R-RD-62` 决策后执行与复核 | `test_risk_followup.py`, `test_operation_guide.py`, `test_delivery_evidence.py` | `delivery-patrol.cjs` | `KONE-REG-171`, `KONE-REG-172`, `KONE-REG-173`, `KONE-REG-200` | 复核生产缺陷、版本、延期与风险重现。例外发布单列，改期不算完成 |
| `R-RD-63` 巡检决策关联协作 | `test_risk_followup.py`, `test_operation_guide.py` | `delivery-patrol.cjs` | `KONE-REG-173`, `KONE-REG-174`, `KONE-REG-175` | 核对已有协作、重复确认、过期预览和公共账号 |
| `R-RD-64` 评审版本差异与本地检查 | `test_story_impact.py`, `test_operation_guide.py` | `story-desk.cjs` | `KONE-REG-176` | 正文、设计快照与岗位影响只读，未授权资料不可见 |
| `R-RD-65` PRD 智能评审 | `test_story_impact.py`, `test_operation_guide.py` | `story-desk.cjs` | `KONE-REG-177` | 模拟模型，核实授权、确认、原文依据与失败处理 |
| `R-RD-66` 逐条验收依据 | `test_story_impact.py`, `test_operation_guide.py`, `test_delivery_evidence.py` | `story-desk.cjs` | `KONE-REG-178`, `KONE-REG-197` | 区分候选匹配和已登记依据，核实计划、缺陷和测试权限 |
| `R-RD-67` 协同复核发起 | `test_story_impact.py`, `test_operation_guide.py` | `story-desk.cjs` | `KONE-REG-179` | 有效责任人、二次确认、资料权限与待办去重 |
| `R-RD-68` 复核待办与历史 | `test_story_impact.py`, `test_operation_guide.py`, `test_personal_inbox.py` | `story-desk.cjs`, `next-work.cjs` | `KONE-REG-180`, `KONE-REG-251` | 本人回复一次，来源或分工变化后旧待办失效 |
| `R-RD-69` 送审前 AI 预检 | `test_prd_precheck.py`, `test_operation_guide.py` | `delivery-review.cjs`, `delivery-review-http.cjs`, `delivery-guide.cjs`, `delivery-cycle.cjs`, `delivery-trio.cjs` | `KONE-REG-181`, `KONE-REG-183`, `KONE-REG-184`, `KONE-REG-185` | 核对选定版本与输入变化、授权、跳过与另行确认，确保不改稿、不自动送审或发布 |
| `R-RD-70` 预检建议与依据 | `test_prd_precheck_engine.py`, `test_prd_precheck.py`, `test_operation_guide.py` | `delivery-review.cjs`, `prd-editor.cjs` | `KONE-REG-181`, `KONE-REG-182`, `KONE-REG-184`, `KONE-REG-323` | 模拟模型验证脱敏节选、双边引文、已引用规则、三类建议与本地检查。真实模型建议质量需另行抽检 |
| `R-RD-71` 评审版本对比生效版 | `test_review_diff.py`, `test_operation_guide.py` | `delivery-review-http.cjs` | `KONE-REG-188` | 从打开时的同篇生效版对比到所选版或该轮锁定版，核对增删行号、快照引用、长文摘要、工作稿隔离、撤回及整轮权限 |
| `R-RD-72` 逐项登记验收依据 | `test_delivery_evidence.py`, `test_operation_guide.py`, `test_desk_delivery.py` | `story-desk.cjs`, `next-work.cjs` | `KONE-REG-197`, `KONE-REG-252` | 仅本人可从本轮打开原任务，采纳测试点只标在原修订有效执行。仅当前测试执行人登记，核对本轮、计划、修订和最新通过执行，人工核验须有凭据和结果，候选不计入有效数 |
| `R-RD-73` 验收依据失效与巡检 | `test_delivery_evidence.py`, `test_delivery_risk.py`, `test_risk_followup.py`, `test_operation_guide.py`, `test_desk_delivery.py` | `story-desk.cjs`, `delivery-patrol.cjs`, `next-work.cjs` | `KONE-REG-198`, `KONE-REG-252` | 缺失临期提示、失效立即提示。用例升版、重新执行和测试退回须重新登记，按版本核对覆盖范围 |
| `R-RD-74` 人工确认与例外发布 | `test_delivery_evidence.py`, `test_delivery_plan_binding.py`, `test_collaboration_rules.py`, `test_risk_followup.py`, `test_operation_guide.py` | `delivery-cycle.cjs`, `delivery-trio.cjs` | `KONE-REG-199`, `KONE-REG-200` | 复核指定发版人、显式勾选、过期风险拦截、例外理由、硬性条件、发布快照与巡检跟进 |
| `R-RD-75` 产品入口与个人授权 | `test_workspace_desktop.py`、`test_workspace_device.py`, `test_product_workspace.py`, `test_operation_guide.py`、`test_lan_binding.py`、`test_workspace_lan.py`、`test_workspace_update.py`、`test_workspace_release.py` | `product-workspace.cjs`、`lan-workspace.cjs` | `KONE-REG-335`、`KONE-REG-336`、`KONE-REG-277`, `KONE-REG-278`, `KONE-REG-284`、`KONE-REG-341`、`KONE-REG-342`、`KONE-REG-343`、`KONE-REG-344`、`KONE-REG-345`、`KONE-REG-346` | 单独复核系统目录选择器、本站连接、权限回收与浏览器网络授权。在Windows x64 与 Apple M 系列 Mac上复核系统安装、重新登录与站点确认。  内网核对两种读取模式、浏览器隔离、升级及在途撤权，核对两种连接的更新、重连和失败回退。 |
| `R-RD-76` 本机检索与记忆 | `test_workspace_index.py`, `test_workspace_device.py`, `test_operation_guide.py`、`test_lan_binding.py`、`test_workspace_lan.py` | `product-workspace.cjs`、`lan-workspace.cjs` | `KONE-REG-277`, `KONE-REG-278`, `KONE-REG-279`, `KONE-REG-280`, `KONE-REG-283`, `KONE-REG-284`, `KONE-REG-286`、`KONE-REG-342` | 首页首次选择、常用来源、重启、同名文件、越界链接、过期引用与撤权清理  内网核对授权和回传范围，直连回归保持原行为。 |
| `R-RD-77` 变化与影响 | `test_workspace_index.py`, `test_product_workspace.py`, `test_operation_guide.py`、`test_lan_binding.py`、`test_workspace_lan.py` | `product-workspace.test.cjs`, `product-workspace.cjs`、`lan-workspace.cjs` | `KONE-REG-280`, `KONE-REG-281`, `KONE-REG-283`、`KONE-REG-342` | 相关本机资料、变更差异和查阅范围、按岗位匹配可见资产、手工核对关联准确性  内网核对授权和回传范围，直连回归保持原行为。 |
| `R-RD-78` 单次分析确认 | `test_product_workspace.py`, `test_operation_guide.py`、`test_lan_binding.py`、`test_workspace_lan.py` | `product-workspace.cjs`、`lan-workspace.cjs` | `KONE-REG-282`, `KONE-REG-325`、`KONE-REG-342`、`KONE-REG-344` | 模型模拟验证授权、载荷范围与失败处理。真实模型和云端转发另行核验  内网核对两种读取模式、浏览器隔离、升级及在途撤权，直连回归保持原行为。 |
