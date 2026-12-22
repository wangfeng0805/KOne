# KASI ONE 自身质量保证与测试用例库（QA Index）

> **定位**：用 KOne 管 KOne（Dogfooding）。本目录将 `docs/prd/` 中的每条产品规则与现有 119 个自动化测试文件、人工/真实联调回归用例以及 AI 离线评测集打通，防止迭代回归并持续度量 AI 生成质量。

## 三层测试资产结构

| 层级 | 文件 / 位置 | 解决什么问题 | 运行 / 使用方式 |
|---|---|---|---|
| **L1 自动化契约与 UI 回归** | `backend/tests/test_*.py`（72 文件，865 项）<br>`backend/tests/*.cjs`（47 文件） | 保障接口、权限、事务、调度、状态机与前端交互不退化（使用独立临时 SQLite 与模拟外部响应） | 见下方命令；详细映射见 [rule-coverage-matrix.md](rule-coverage-matrix.md) |
| **L2 平台功能与真实联调回归库** | [regression-cases.md](regression-cases.md)<br>[kasi-one-regression-cases.xlsx](kasi-one-regression-cases.xlsx) | 覆盖 Mock 测不到的真实禅道、Chrome 语雀扩展 1.5.1、真实 Ollama/DeepSeek 混合切换、并发冲突、重启恢复与迁移验收 | 可直接通过 KOne 界面「导入 → Excel 导入」导入到独立的 `KASI ONE 平台测试用例库` 中日常维护与回归 |
| **L3 AI 质量离线评测集（Eval Set）** | [eval-set-guide.md](eval-set-guide.md)<br>`backend/scripts/evaluate_history.py` | 每次改 Prompt、换模型（Qwen / DeepSeek）或泛化精简规则时，量化对比规则遗漏率、误复用率、引文支持度与改稿率 | 结合脱敏黄金样本与离线评测脚本执行 |

## 隔离测试安全运行命令

> 严禁在设置业务 `DATABASE_URL` 的环境下运行自动化测试（`config.py` 与 `db.py` 已内置硬拦截）。

```bash
# 1. 全量后端 pytest 回归（独立临时 SQLite，约 34 秒）
cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q

# 2. 操作指引专项回归（按 AGENTS.md 要求每次用户可见改动必跑）
cd backend && env -u DATABASE_URL KASIQA_TEST_MODE=1 ../.venv/bin/python -B -m pytest -q tests/test_operation_guide.py tests/test_guide_updates.py

# 3. 单个 Playwright 浏览器回归示例（指定本机 Chrome）
KASI_PYTHON="$PWD/.venv/bin/python" \
CHROMIUM_EXECUTABLE='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' \
node backend/tests/p0-workbench.cjs
```
