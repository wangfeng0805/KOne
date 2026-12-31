# KASI ONE 产品需求规格总纲（PRD Index）

> **定位**：本目录是 **KASI ONE（仓库 `KOne`，当前基线 `v1.2.0`）** 的**当前态唯一产品真相源（Current-State SSOT）**。
> - **与操作指引的分工**：`backend/app/services/operation_guide.py` 面向最终用户说明“怎么点、报错怎么办”；本目录面向产品、研发、测试及 AI 协作者定义**业务规则编号、状态机不变量、权限红线与验收标准（AC）**。
> - **与 Obsidian 架构笔记的分工**：OB 笔记保留战略方向、中台定位、容量压测与业务复盘；本目录随代码同仓迭代，变更业务规则时须同次提交更新对应规则条目（见根目录 `AGENTS.md`）。

**接下来致力于做一个「AI Native 交互简化」版本**。

本阶段优先简化首页、知识检索与用例导入。系统可建议下一步、恢复上次范围或补全输入，涉及写入的操作仍由用户发起并按原权限确认。

## 模块索引与状态

| 文档 | 覆盖域 | 规则编号前缀 | 落地状态 |
|---|---|---|---|
| [01-workspace-and-rbac.md](01-workspace-and-rbac.md) | 双风格首页、通用技能、工作侧栏与任务复用、个人项目本地资料、新任务参考推荐、导航和个人设置、多角色分流与追问、跨角色任务协作、研发决策驾驶舱、权限和演示态边界 | `R-WS-*` | 已实现（首页可查真实交付记录，标有演示的页面仍使用样例） |
| [02-case-library-and-search.md](02-case-library-and-search.md) | 四级目录、用例资产、版本回退、三类检索、客户导出、计划与执行批次、证据、禅道缺陷与复测、测试看板、报告签核与归档、测试资产复用 | `R-CASE-*` | 已实现（浏览器与接口实测限会员卡次卡转赠试点） |
| [03-test-design-and-matrix.md](03-test-design-and-matrix.md) | 禅道/语雀/飞书/Figma 接入、研发评审资料、覆盖矩阵、归并澄清、五层精简漏斗与 Bug 回归 | `R-MAT-*` | 已实现（五层精简待泛化至非停车域） |
| [04-digital-workforce-and-autonomy.md](04-digital-workforce-and-autonomy.md) | 禅道与研发需求委派、双审自动入队、数字员工编制、弹性公平调度、委派自主澄清与独立自检 | `R-WF-*` | 已实现 |
| [05-enterprise-knowledge-and-product-qa.md](05-enterprise-knowledge-and-product-qa.md) | AnTank 企业知识授权、业务规则与版本、PRD 编辑与预检规则来源、Figma 快照和归档、只读产品知识助手与需求池 | `R-EK-*` | 已实现 |
| [06-ai-governance-and-ops.md](06-ai-governance-and-ops.md) | 本地、混合、云端、ChatGPT 四种模式与场景推荐搭配、模型对比评测、计费、AI 执行追踪、上下文保留策略、效能评估与矩阵样本评测、评分、意见、私有对象存储与历史文件迁移、操作指引 | `R-GOV-*` | 已实现 |
| [07-roadmap-and-non-goals.md](07-roadmap-and-non-goals.md) | 在线评审、自动执行试点边界、评测样本回放与后续计划 | `R-PLAN-*` | 分项标明已实现、部分实现或规划中 |
| [08-delivery.md](08-delivery.md) | 产品研发与项目交付、团队权限、需求和工单、评审版本与 AI 预检、技术设计、迭代、版本、任务、Bug、验收依据与人工发布 | `R-RD-*` | 已实现（在平台内记录发布，不执行部署） |

## 规则编号与状态约定

- **规则编号**：格式 `R-<域>-<两位序号>`，编号一经分配不复用；废弃规则标注 `[已废弃]` 并保留原号。
- **状态标签**：`[已实现]`（前后端完整落库）、`[模拟/演示]`（仅前端会话或内置样例，不写正式库）、`[规划中]`（仅预留禁用入口或待立项）。
- **测试追溯**：每条规则在 [docs/qa/rule-coverage-matrix.md](../qa/rule-coverage-matrix.md) 中映射到自动化测试文件及人工/真实联调回归用例。
