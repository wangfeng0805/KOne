# KasiQA · 卡司测试 Agent 平台（智能测试助手：小卡）

替代禅道用例库，实现用例的集中维护、混合检索，以及 AI 辅助生成与查找用例。架构参考西岸生活小梦 V2：自己编写的 ReAct 主循环、以 `final_answer` 收尾，再由 Composer 统一出卡。

## 快速开始

```bash
./run.sh                      # 首次自动建 venv、装依赖、复制 .env
# 浏览器打开 http://<服务器IP>:8000/   默认账号 admin / admin123（在 .env 中修改）
```

在 `.env` 中填写 `CHAT_API_KEY`（DeepSeek）和 `EMBED_API_KEY`（OpenAI）后，可开启 AI 助手和语义检索。不填也能运行：此时只有关键词检索，AI 助手退化为直接检索。

演示数据：`python backend/scripts/make_sample.py` 生成 `data/sample_zentao.xlsx`，在界面「导入」中选择「禅道导出」即可导入。

## 功能（一期）

| 模块 | 能力 |
|---|---|
| 禅道需求生成用例（首选入口） | 粘贴禅道需求地址 → 自动读取需求描述/验收标准/正文图片/附件，以及其中的语雀、飞书、Figma 链接内容 → 列出关联研发任务，**测试人员确认后**再读取任务描述与设计文档 → 决策卡片确认归属 → 批量生成草稿，并附「本次引用的任务与文档」清单。账号与 Token 见 `.env.example` |
| 用例维护 | 完整覆盖 10 类用例关键信息：**产品-模块-一级菜单-二级菜单**（4 级层级联动并自动同步左侧树）、**前置条件**、**用例类型**、**适用阶段**、**优先级**、**关键字**、**用例步骤**（支持子级步骤与预期）、**版本**、**研发需求 ID / Prod 文档 / 研发设计文档**、**图片与附件**（支持新建保存前上传与缩略图预览）；记录修改历史和变更版本；软删除（废弃）与批量操作 |
| 检索 | 列表上方统一搜索栏（支持 **语义模糊 / 精确匹配** 一键切换，⌘K 聚焦）：语义模糊走向量语义 + 全文关键词混合检索，精确匹配做多词必含筛选。结果直接呈现在主列表并展示匹配度与命中摘要，支持多选与一键导出搜索结果 Excel |
| PRD / UI 多模态批量生成 | 支持上传 **Prod 文档（.docx / .pdf / .md）**、**研发设计文档** 与 **UI 原型图 / 截图**（内置 macOS Vision 中英文离线 OCR + 可选视觉模型）。当产品/模块/一二级菜单归属、版本号或业务边界存在不确定项时，Agent 自动弹出交互式 **决策确认卡片**（`decision_card`），测试人员勾选/补全后一键批量生成完整 10 字段用例草稿卡片，支持勾选采纳并自动关联上传附件 |
| 防重复 | 新建用例输入标题或 AI 生成草稿时，自动检索提示相似历史用例 |
| 导入导出 | Excel/CSV 导入（兼容禅道导出格式，模块路径自动建树并回填 4 级菜单字段，按禅道编号去重，支持先预览）；全字段导出 Excel |

## 目录

```text
backend/app
├─ main.py               FastAPI 入口，启动时建表、建管理员、构建检索索引
├─ config.py             配置（对话/向量/视觉模型分开配置）
├─ models.py             数据模型：Library / Module / TestCase / CaseHistory / Attachment / User
├─ api/                  auth · catalog(库与模块) · cases(用例/检索/导入/附件/草稿) · chat(SSE)
├─ services/
│  ├─ search_index.py    内存混合检索索引（BM25 + 向量 + RRF）
│  ├─ cases.py           用例增改、历史、索引同步、后台补算向量
│  ├─ importer.py        Excel 解析、步骤编号拆分、导出
│  ├─ modules.py         模块树与路径
│  └─ llm.py             DeepSeek / OpenAI 客户端，向量与图片描述
└─ agent/
   ├─ tools.py           工具 Schema 与实现（search_cases / get_case / list_modules / propose_cases / final_answer）
   ├─ prompt.py          系统提示词与用例编写规范
   └─ loop.py            ReAct 主循环 + 出卡 + 会话记忆
frontend/                Vue3 + Element Plus（已下载到本地 vendor，可离线使用），无需构建
```

## 存储与向量技术栈（对齐小梦 V2）

- **向量库**：**Qdrant**（`qdrant-client`）。本地无需安装服务，自动落盘到 `data/qdrant`；生产环境在 `.env` 配置 `QDRANT_URL=http://127.0.0.1:6333` 即可连接独立 Qdrant 服务（与小梦 V2 部署包一致）。
- **向量模型**：默认启用本地开源中文向量模型 `BAAI/bge-small-zh-v1.5`（`sentence-transformers`，离线零费用）；也可在 `.env` 切换为 `BAAI/bge-m3` 或填 `EMBED_API_KEY` 切换 OpenAI `text-embedding-3-small`。
- **关系型数据库**：SQLAlchemy 2.0 + `psycopg`，同时兼容 SQLite 与 **PostgreSQL**。本地开发默认 `data/testcase.db`（SQLite WAL）；服务器部署将 `.env` 的 `DATABASE_URL` 改为 `postgresql+psycopg://user:pwd@host:5432/testcase` 即切到 PostgreSQL，无需改代码。
- **AI 草稿必须人工采纳才入库**，避免低质量用例污染用例库。

## 测试

```bash
cd backend && ../.venv/bin/python -m pytest -q
```

## 后续计划（二期 / 三期）

1. 需求文档（Word/PDF）入库与需求点拆分，生成用例时自动引用。
2. 需求覆盖缺口检查（需求点 ↔ 用例追溯矩阵）。
3. 用例评审助手（检查缺失预期、模糊措辞、优先级）。
4. 回归集推荐、Bug 反哺用例、XMind 导出。
5. 用 Alembic 管理数据库迁移；接入公司 SSO。
