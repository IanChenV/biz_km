---
paths:
  - "tests/roster_support.py"
  - "tests/test_server_gate.py"
  - "tests/test_documents_flow.py"
  - "tests/documents_flow_support.py"
  - "tests/mainline_stack_support.py"
---
# evaluation · 第 02 片（自动分片，内容逐字搬自 `evaluation.md`）

> 母文件 `evaluation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **测试后缀 ↔ 前置环境 ↔ 门控的对照表**（新后缀本轮起用）。`tests/test_server_gate.py` 用两条结构
  断言兜住这张表：按后缀 glob 钉「登记过的后缀真有文件」（后缀登记了却没有文件 = 有人删了服务端用例
  而文档还写着「已跑」），以及钉「每个 `*_server.py` 都调 `module_gate` 且**不得自带 skip**」
  ——有人在新文件里自己拼一句 `if RUN_INTEGRATION != 1: pytest.skip(...)`，就把「旗标在而前置缺」
  那一档悄悄退回成静默跳，而表上那一格正是本轮加闸要挡的形状：

  | 后缀 / 文件 | 前置 | 门控变量 | 缺前置时的形状 |
  |---|---|---|---|
  | 无后缀 | SQLite + Milvus Lite | 无 | `make test` 全跑 |
  | `*_mysql.py` | 真 MySQL 8.4 | `RUN_INTEGRATION=1` + 可达 `MYSQL_*` | module-level skip（文件级 `skipif`） |
  | `*_server.py` | 真 Milvus standalone（步 L 的整链那条另加 MySQL + RustFS + 真百炼 key） | `RUN_INTEGRATION=1` + 非空 `MILVUS_URI`，另可点名 `MYSQL_PASSWORD` / `S3_ACCESS_KEY` / `DASHSCOPE_API_KEY` | 旗标缺 → skip；**旗标在而任一「已传」前置空白 → 导入期抛** |
  | `test_storage_rustfs.py` | 真 RustFS | `RUN_INTEGRATION=1` + 四个 `s3_*` | module-level skip（沿用旧形状） |
  | `test_mainline_stack_server.py` | 四样齐备：真 MySQL 8.4 + 真 RustFS + 真 Milvus standalone + 真百炼 key（`make up-local-stack` 的一次性隔离栈） | `RUN_INTEGRATION=1` + 上面那四个 Settings 值全非空 | 旗标缺 → skip（`skip_reason` 点名四样）；任一空白 → 导入期抛 |
  | `test_documents_flow_server.py` | 同上四样，跑的是**端到端串链**（上传 → 六 kind 作业 → 激活 → 引用 → 软删）；同一份共用件 `tests/documents_flow_support.py` 也被 Lite 档 `tests/test_documents_flow.py` 用 | 同上，另需空栈先 `alembic upgrade head` | 同上（skip 话术点名四样） |
  | `test_roster_flow_server.py` | 同上四样，跑的是**名册与会话那条串链**（引导 CLI → 登录 → 建树建人 → 手种一行 `knowledge_base` → 上传 → 授权 → 召回 → 停权撤票 → 登出与撤权）；共用件三份（`roster_flow_support` / `roster_flow_reads` / `roster_flow_world`）各自的用户现量 **3 / 3 / 1**，判据 `for m in roster_flow_support roster_flow_reads roster_flow_world; do printf "%s:%s\n" "$m" "$(grep -rl "^import $m\b\|^from $m import" tests/*.py \| wc -l \| tr -d ' ')"; done`，另有一份 `tests/roster_support.py` 名册夹具用户 **7** 份（同一条换 `$m`）——**夹具跨档复用 ⇒ 改共用件一次要两档加拆件全量**，见下面那条 import 口径 | 同上，另需空栈先 `alembic upgrade head`，且**不建也不删库**（夹具只升库，`test_bootstrap_mysql.py` 那条口径同一族） | 同上（skip 话术点名四样） |
  | `test_agent_flow_server.py` | 同上四样，跑的是**agent 相对固定管线的对跑**：同一枚 `POST /v1/chat/stream`、同问句同身份两条链（`mode` 是逐请求体字段，不是 Settings 开关），真百炼既做决策也做生成、真 standalone 承载检索集合，另含局外人档与「同一会话先 fixed 后 agent」的混档那一发。共用件 `tests/mainline_stack_support.py`；租户 slug 与集合名是本模块自己的（前缀 `l1agentflow`，集合名走那份 `Settings.model_copy`，不进 `.env`），teardown 只掀自己这些 | 同上，另需空栈先 `alembic upgrade head`，且**不建也不删库** | 同上（skip 话术点名四样） |

  这张表的真跑背书按日期点名（不是靠一个「几次」的数——它每加一档就静默旧一格）：
  2026-12-13 步 L 的 L1 `4 passed`；2026-12-15 步 AD 真栈 `3 passed`、复跑一次，默认门禁那边
  `1 skipped` 且理由把那四样前置写全；2026-12-19 P8 第一轮格 6-B `6 passed`；2026-12-22 P8 第三轮 格 16 在 格 11 翻向之后
  `7 passed in 27.11s`（同一棵树上**首通也是唯一一通**绿：判据修正后没有再复跑过全档，因为复跑要重灌
  语料，而当天下午 embedding 通路被账号侧挡住——**别把这一通读成「已复现」**，成因与三通对照在
  `docs/progress/p8-round3.md` 格 16 §4 与下面「共用件只清库不清桶」那条）。同一通还补上一条
  **量具限制**：`TestClient` 返回的是整截响应体，所以这一档**给不出 TTFB**，两行墙钟只是读数，
  把墙钟写成断言就是让契约依赖整链时序（见该模块 docstring）。原句在这里还叠过一条关于
  agent 那一档中间帧的说法——**它自 2026-12-21 任务 2 接线起为假**（两档帧形从此逐字同形，
  分档读 `meta.chain`），而 TTFB 那句结论不变，换的只是支撑。更正按转述写、不抄原句字面量。
  **表与 `EXPECTED_SERVER_MODULES` 那个字面量是同一个口径的两半**：表说「哪些欠账在册」，
  字面量说「被删掉要看得见」，改一处必须改另一处——**两处都点名、都不写条数**。
