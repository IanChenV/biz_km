---
name: kb-round-closure
description: 一轮交付收尾时使用。规定代码之后的文档闭环顺序（progress / rules / api.md / env-example / 金标修订号），以及每类改动「必须连带改哪份、有哪条门禁会红」。提交前读这份。
---

# 一轮交付的文档闭环（顺序）

原则：**同一个口径只有一处真值**。`.claude/rules/<模块>.md` 是该模块口径的 canonical，
`CLAUDE.md` 只放跨模块硬规矩与索引，`docs/` 放对外契约与进度。新写的句子如果已在别处成立，
改成指针而不是复述。

## 1. 先判本轮动了哪类「连带必改项」

| 本轮动了 | 必须连带 | 会红的门禁 |
|---|---|---|
| `Settings` 字段 | `make env-example`（模板禁手工维护） | `test_env_example.py` 三条：照模板冷构造 / 入库那份 == 生成器输出 / 模板经真 env 文件加载 |
| 对外端点或响应字段 | `docs/api.md` 同步 | `tests/test_api_docs.py`（14 条，按运行时路由树 + 依赖树 + 真响应键集 + 真响应状态码 + AST 错误码对拍） |
| 新的**写端点**（带请求体） | 文档写「成功状态码」那一行 + `tests/test_api_docs.py` 的 `_CALLS` 补一发请求形状 | 形状表键集与路由树同集那条（漏补即红，不是静默跳过）+ 成功码对拍 |
| ORM 模型 | 迁移（见 `kb-migration-change`） | `tests/test_migrations.py` 双 DDL 流离线比对 |
| 分块/渲染/合并规则 | `CHUNK_RULES_REVISION`、可能 `ESTIMATOR_VERSION` | `test_chunking_engine.py` 金标准指纹（炸一次要**人审**后重抄字面值） |
| 新模块/新目录 | 对应 `.claude/rules/*.md` 回填 | 层界门禁（`test_eval_layering.py`、`workers/*.py` 的 Settings 禁 import、事务配额表） |
| 归一化 / 错误分类 / 降级链 | 只改一处入口 | `llm/` 那张分区表相关的用例 |

`.env*` 对代理禁写：需要新配置项时改 `Settings` 后跑 `make env-example`，不要试图编辑模板。

## 2. 收尾顺序

1. `make lint && make type && make test`（再 `make test-cov` 看新模块逐文件覆盖）。
2. 更新 `docs/progress/` 里**当前轮**那一份（轮次结构变了才动 `docs/progress.md` 索引）：**已交付**与**已真跑**分两栏写，基线数（passed/skipped/覆盖率）
   取本次真实输出。
3. 回填 `.claude/rules/<模块>.md`：只写「写错会静默出错」的口径 + 实测出处（日期 + 量具名）。
   跨模块的那一条才进 `CLAUDE.md` 的硬规矩清单。
4. 新对外语义 → `docs/api.md`；新依赖 → README 技术栈行 + `pyproject.toml`。
5. 提交信息四段：摘要 / 本次修改 / 已实测 / 未验证。

## 3. 回填口径时的三条格式

- 每条带**日期与量具**：「2026-12-11 在 milvus v2.6.8 实测，`tests/test_x.py`」。裸断言不算。
- 区分**实测到的是**与**被告知的是**（平台侧口径要标出来源），两者不写成同一级。
- 有损项要写明「这是范围不是遗漏」，并指名它属于哪一轮。

## 4. 不要做的三件事

- 不要把 `docs/api.md` 的字段表抄进 rules（会漂，门禁只比对代码与 api.md）。
- 不要在 rules 里重述 `Makefile` 命令清单（`CLAUDE.md` 已有一张）。
- 不要写没有轮次锚点的「本轮」：既有段落靠小节标题里的轮次定位（如「P3-2 第一轮」），
  新增内容要带上同一种锚点或日期，否则半年后没人分不清是哪一批口径。