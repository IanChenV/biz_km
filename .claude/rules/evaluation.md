---
paths:
  - "src/kb/evaluation/**"
  - "src/kb/core/observability.py"
  - "src/kb/services/indexing/inventory.py"
  - "tests/server_gate.py"
  - "tests/test_eval*.py"
  - "src/kb/tools/reconcile_index.py"
  - "src/kb/services/audit/**"
  - "tests/test_core_observability.py"
  - "tests/test_observability_wiring.py"
  - "tests/test_tools_probe_llm_judge.py"
  - "tests/test_tools_probe_token_calibration.py"
  - "tests/test_tools_reconcile_index.py"
  - "tests/test_server_gate.py"
  - "tests/test_documents_flow*.py"
  - "tests/mainline_stack_support.py"
  - "tests/eval_seed.py"
  - "src/kb/tools/retrieval_baseline_read.py"
  - "tests/test_tools_probe_retrieval_baseline.py"
  - "tests/documents_flow_*.py"
  - ".github/workflows/**"
---

# 评测、可观测与门控的跨层规矩

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。

### 评测与可观测的跨层规矩（P5 第一轮：`core/observability.py` + `services/indexing/inventory.py` + `evaluation/**` + `tools/{reconcile_index,probe_llm_judge,probe_token_calibration}.py` + `vectorstore/client.py` 的一致性档）

**零新依赖、零迁移、零 metrics 端点、零新 Settings 字段**（阈值与网格住模块常量，所以本轮改动
不需要重跑 `make env-example`；定案 9 的理由：进 Settings 就等于让金标经 `.env` 读到「跑它的那台
机器」的值，基线在他机不可复现，而缺键读默认与抄录时默认不同那次漂移是零报错的）。补的是
P3/P4/Agentic 攒下的六条欠账（对账探针、断裂判定、token 标定、常数扫参、judge 判据、评测驱动面），
按「写错会静默出错」排序，完整推理在各模块 docstring 里，这里只留跨层的那一面。

- **索引侧每一次 `query` 都显式带 `CONSISTENCY_LEVEL = "Strong"`（本轮改的是既有生产读路径）**：
  真服务端默认档（Bounded）**读不到同一把客户端刚写进去的行**，而 `vectorstore/client.py` 的读几乎
  全都喂给紧接着的写。实测（2026-12-11，milvus v2.6.8，`kb-p5-standalone-1`）：`upsert` 返回
  「3 行已写」之后紧接着 query，默认档**首读 0 行**、同一时刻 Strong 首读 3 行，默认档追上只要
  1.5-6.1ms。所以这不是「窗口很长、偶尔撞上」，而是写后立读**必然**落空一次。后果按调用点各不相同，
  且没有一处指向真正的成因：`activate_chunks` 的归属回读把刚 upsert 的行报成「不在这一版里」
  （假 409 ⇒ 一次成功的 EMBED 白烧 `max_attempts`）；`read_indexed_acl_states` 漏行 ⇒ 漏的那几行
  索引里旧版本号让下一轮 `plan_vector_sync` 读成「已同步」，这正是 `acl_sync` 口径 6 的撤销滞留，
  只不过成因不是作业失败而是我们自己读看不见；`read_indexed_rows` 漏行 ⇒ 重烧一遍 embedding；
  `count_chunks` 与窄读不同档 ⇒ 对账的交叉计数自己跟自己对不上。五处 `query` 全改
  （`grep -c consistency_level=CONSISTENCY_LEVEL` == 5），锚却**不建在行为上**：
  `test_every_query_this_module_issues_a_consistency_level` 按 AST 数「每一处 `.query(` 都带
  `consistency_level=` 关键字 + 常量本身 == `Strong`」——Lite 上这条永远绿，按名字逐个读器断 kwargs
  又对**新增**的那个读器是盲的，而「忘传档位」的形状恰恰长在新增的那一个上。与检索侧那条**同名**常量
  （`services/retrieval/config.py`）刻意不共用 import：`vectorstore/` 不得向上依赖 `services/`，
  改数值时要同时想起两处，这层依赖方向上的分离就是为了让它不能顺手合并。**Lite 三档一致，复现不出来**。
- **`*_server.py` 的门控只有一处，且「旗标在而前置缺」是抛不是跳**（`tests/server_gate.py:module_gate`）：
  旗标缺失 → `pytest.skip(..., allow_module_level=True)`；`RUN_INTEGRATION=1` 而解析后的
  `Settings.milvus_uri` 空白 → 导入期抛 `ServerNotReadyError`；齐备 → 放行。判据取**解析后的值**
  而不是「env 里出现过那个键」：`MILVUS_URI=" "` 会让 `open_client` 退回 Lite，所有断言在错误的
  后端上全绿。**「选对基类就能报成 failure」这句被实测推翻**（2026-12-11，两种基类各一份最小复现）：
  模块导入期抛异常一律走收集路径，摘要逐行同形（`ERROR collecting <file>` +
  `Interrupted: 1 error during collection` + **退出码 2**），所以「拦得住」来自收集中断本身
  （整轮非零退出），基类只在门控被移进 fixture/测试体（call 阶段）时才决定 failure vs error。
- **门控泛化到四样前置，且它只判「配了没有」不判「连得上没有」（2026-12-13，L2）**：
  `module_gate(*, flag, milvus_uri, mysql_password=None, s3_access_key=None, dashscope_api_key=None, skip_reason=None)`。
  三条形状要记住，都是被具体事故形状逼出来的，不是设计偏好：**(1) 新前置是可选 kwarg，
  `None`（省略）与空串两种输入不等价**——前者说「这项不是本模块的前置」，后者说「这是前置且没配」。
  折叠成「None 也算空白」会让两个只欠 Milvus 的既有模块在没起 MySQL 的机器上从 skip 变红；
  反过来把空串放行，就是让 `MYSQL_PASSWORD=` 拿 1045 冒充「栈没起」。锚：
  `test_an_unpassed_prerequisite_is_not_checked` 按 `inspect.signature` 同时钉住「只关键字 + 默认 None」
  的签名形状。**(2) 连通性探测禁止进门控**——配置齐备而容器没起 ⇒ 用例**真红**且红话指向连接层，
  运维知道去查栈；门控一旦自己探活，「栈坏了」就在摘要里长成「这一轮没跑」，与规矩 24 要挡的
  静默同形。锚是 `test_the_gate_judges_configuration_and_never_connectivity`（四样全给明显连不上的值
  仍放行）+ `test_the_gate_reads_no_env_and_imports_no_client`（按 AST 钉 import 白名单 ==
  `{__future__, pytest}`，顺带禁 `os.environ`——读 env 会把判据从「解析后的 Settings 值」退回
  「键存在性」，那是这条闸最初的立项理由）。**(3) skip 话术可点名**：`skip_reason` 让前置更多的模块
  改写默认那句，否则 `-rs` 摘要**少报**几项要补的东西（不是错，是不完整，而「看摘要就能补前置」
  是那句话存在的全部理由）。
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

- **CI 的射程与上面这张门控表是两把尺子，别互相顶替**（2026-12-21 P8 第三轮 格 8 落
  `.github/workflows/ci.yml`）：CI 跑的是 `lint` / `type` / `test` / **`frontend-build`** 四道，
  **不是 README「测试与门禁」那节的五道**——`make fmt` 是就地改写文件的（其只读形态本机现量
  `uv run ruff format --check src tests` → 退 1、17 份文件会被重排，钉版 ruff 0.17.6 而
  `pyproject.toml` 只写 `>=0.8`，故「17 份里有几份是版本漂移新判的」今天没量），
  `make test-cov` 的覆盖率从来没有判据。**所以「CI 绿」这四个字在这仓里不等于「五道绿」**。
  这张表那一族在 CI 上只有一格：`*_mysql.py` 走**定时 + 手动**（`if:` 把它挡在 PR 之外），
  且跑在 `alembic upgrade head` 之后的**空库**上，而本机那三通跑在**有历史状态**的 scratch 库上
  ——**前置不同则读数不可互顶**（规矩 24 同族），首通若红按「红即读数」记台账，**不改断言换绿**。
  `*_server.py` 那一族在 CI 上**刻意不跑**：它的前置是四样齐，CI 里没有，造假前置会让闸红得没信息量。
  **`.github/**` 此前不命中任何一份 rules**（与 `services/ops/**` 同一条形状），所以这条口径
  过去只活在 workflow 文件的注释里；本条 `paths:` 已把它纳入。
- **写 CI 侧的任何「正对照 / 注入漂移」都得照抄 teeth 档那四条纪律**（每条都是本机预音量出来的，
  不是通用洁癖）：① **锚点必须恰好命中一次**——按小节名写的散文指针与真标题同形，
  命中多次时 `replace` 会改到不该改的那格（现量：`docs/api.md` 里那枚标题串命中 3 次），
  所以锚点要带换行界定，而判定「注入失败」必须**算红**而不是短路跳过；
  ② `cmd && { check || failed=1; }` 是**假绿形状**——注入没成功时那一处既没跑也不计数，
  「牙齿没咬到」与「咬住了」在退出码上同形，写成 if/else；
  ③ 断的是「退出码**恰为 1** 且 `FAILED` 行点名那枚用例」，**不是「非零」**——收集错误也非零，
  而那条路径上压根没跑到断言（与 `tests/test_server_gate.py` 把 1 与 2 钉成事实同族）；
  ④ 每处跑完 `git checkout --`，末段用 `git diff --quiet` 把「还原干净」**证**出来，
  且**通前通后各打一次 `git status --short`**：上一通崩在中间会让下一通的「通过」
  建立在一个完全不相干的原因上（本格现量过一次，那通报的「锚点命中 0 次」是上一通的脏树）。
  **但 ④ 有一条使用前提，2026-12-22 P8 第三轮格 14 现量到代价才知道**：`git checkout --` 只对
  **工作区与 HEAD 一致的文件**无损。RED 提交与实现提交之间，被变异的那个 `src/` 文件**本身就带着
  未提交的实现**——第一通跑完 checkout 把它整份冲回上一次提交，恢复只能靠把会话转录里的编辑按序
  重放（锚点 30/30 命中）加四道门禁复验，而那只证到**行为等价**、证不到逐字相同。
  所以还原手段必须与「工作树是脏的」这一事实兼容：**先 `cp` 到临时路径再回拷**，
  且注入失败也要回滚到那份备份（`git status --short` 通前通后各打一次，正是为了看出「还原后仍应剩
  同样几份 M」——只看退出码会漏掉整份实现被抹平这件事）。
  **同族一条 shell 侧事实**：bash 3.2 在 **UTF-8 locale** 下把 `$var` 紧跟全角标点并进变量名
  （`LC_ALL=en_US.UTF-8 bash -c 'set -u; code=1; echo "$code，ok"'` → unbound variable，
  而 `C` / `POSIX` 正常——**方向与「非 UTF-8 才会炸」的直觉相反**），配 `set -u` 会直接终止脚本
  并漏跑后面的还原。所以 workflow 里的变量插值一律带花括号。
- **`*_server.py` 这个后缀是判据，所以夹具程序不得占用它**（2026-12-20 P8 第二轮格 3 撞出来）：
  `test_every_server_module_routes_through_the_shared_gate` 按 `*_server.py` glob **在册欠账**并要求
  每个命中者调 `module_gate`；而 MCP 那条真通路的对手件是**被子进程执行的夹具程序**
  （`tests/mcp_demo_child.py`，跑的是 stdio 子进程，不是外部服务），它压根不该进 pytest 收集。
  初稿起名 `mcp_demo_server.py` 当场把那条闸炸红。**处置是改名，不是放宽 glob 也不是给它加一个豁免名单**
  ——豁免等于给「新写一份真服务端用例却忘了门控」开一个合法的逃生口，而那条闸正是挡这个形状的。
  **同族的一条反向口径**：真通路的测试本体也**不必**进 `*_server.py` 档——判据是「起的是本机子进程」
  而不是「起的是外部服务」，所以 `tests/test_mcp_stdio.py` 跑在默认门禁里（不要 `RUN_INTEGRATION`、
  不要容器、不要凭据），代价是 `make test` 多约 22s。把它门控起来等于让这条通路重新变成没人跑的绿
  （与规矩 24 要挡的静默同形）。**改名要连注释一起扫**：这一格自己漏了 `pyproject.toml` 里那条
  依赖注释仍指旧文件名，判据 `grep -rn "mcp_demo" --include="*.py" --include="*.toml" .`。
- **夹具搬进共用件之后，测试文件必须 import 整条依赖链而不是只 import 自己用到的名字**
  （2026-12-17 步 E' 立；M9 / M10 两发变异各拿到一种坏法）：autouse 夹具与「夹具的夹具」
  （形参链）在 pytest 里按**模块命名空间**解析，跨文件搬走后漏 import 那一枚，症状分两支——
  漏 autouse 那枚是**静默污染**（不红，只是每个用例都跑在没有那层清理的状态下，
  红的话要在别的用例身上才找得到）；漏被当形参依赖的那枚是 **`fixture 'settings' not found`
  的 error 而不是 failure**，且错误行指向**共用件**而不是漏 import 的那份文件。
  所以这一族的锚不能建在「跑起来不报错」上：`tests/test_roster_flow.py` 里那发
  `test_the_imported_fixtures_are_live_in_this_module` 按 AST 钉「文件里出现的夹具名
  全部在本文件的 import 表里」，判据 `grep -c 'from roster_flow_world import' tests/test_roster_flow.py`
  现量 **1**（一处聚合 import，不是逐枚散写）。**别把这一发读成「多余的自我检查」**——
  它是本仓唯一一条挡「夹具链悄悄断」的用例，删它等于把 M9 那一支退回成静默。
- **共用件只清库不清桶，而「删了」在这一族里能假成功**（2026-12-22 现量，`docs/progress/p8-round3.md`
  格 16 §5）：`tests/mainline_stack_support.py:wipe` 清的是 **MySQL**（按带 `tenant_id` 的表逐租户删，
  最后单删 `tenant`），它**既不 drop 集合也不碰对象存储**——集合由各文件夹具的 `finally` 负责，
  桶则**谁都不负责**，所以任何真栈通（成功或半途失败）都会留孤儿 IR 对象（现量一枚
  `ir/26/45/45/ir.json`，MySQL 侧的行已随租户删掉）。补它要把 `ObjectStoreConfig` 那一对客户端
  进 `wipe`，属独立一格，本格只登记。
  **同一次清理里量到的更要紧**：第一次「删除」报成功而前缀仍在——非递归
  `list_objects(prefix=…)` 交回的是**前缀条目**而不是对象，对那串前缀调 `remove_object` 静默通过
  （`rules/vectorstore.md` 那句「remove 不存在的 key 不报错，因此删除成功证明不了对象曾经存在」
  第一次以「我以为删掉了」的形态出现）。改成 `recursive=True` 取真键、删、**再回读为空**才算清完。
  这是规矩 12「批量写与结算不信 rowcount，回读再判定」在同族的**第三种载体**
  （前两种是 rowcount 与跨管子的串比较；这一种是「无异常」本身被当成了成功）。
- **级联掩盖：清理件漏一张表，在真库上只有一半会红；两档不能互为见证**
  - 这组的逐格读数在 `docs/progress/rules-readings/evaluation.md`「S4 / S5 两发变异的相反读数」一节（2026-12-20 外迁）。
  于是那条断言在真库档的射程是「漏加 `tenant_id` 谓词**且那张表没有被级联父行**」，
  **不是**「凡漏表皆红」；写「清理件覆盖八张」之前要先问的是这张表挂在谁的级联边下面。
- **级联图本身必须现量，不能按表名猜**（2026-12-17 步 F' 收尾复核，把上面那条从「有一枚兜底」改成
  「有枚名单」）：`src/kb/db/models/` 现量 `ondelete=` **29 处**，分解 CASCADE **16** / SET NULL **12** /
  RESTRICT **1**（判据四条，总数那条独立给、别只靠三枚分解相加——相加是推理，现量是读数：
  `grep -rn 'ondelete=' src/kb/db/models/ | wc -l` 与同形分别换
  `"CASCADE"` / `"SET NULL"` / `"RESTRICT"`）。
  **`tenant` 那条隔离键根本不建外键**（`src/kb/db/models/common.py` 模块头第 3 条明写），
  判据 `grep -rn 'ForeignKey("tenant.id"' src/kb/db/models/` 现量 **0** ⇒ 删租户行既不级联任何表、
  也不会被任何子表挡；`sp.wipe` 里那句「`tenant` 必须最后单独删」守的是 **`uq_tenant_slug` 重跑撞号**
  （读数在 `tests/mainline_stack_support.py` 的 `wipe` docstring），**不是外键**。
  方向要说清：级联边住在**子表那一侧的列**上，所以「父行被删 ⇒ 本行被带走」。
  - 这组的逐格读数在 `docs/progress/rules-readings/evaluation.md`「串链那八张的级联归属」一节（2026-12-20 外迁）。
  **只有 `user_session` 绿与 `knowledge_base` 红是量过的**，其余三张是读 CASCADE 声明推的——
  缺证据就写成未验项（规矩 10），别拿它们当「已经证明漏了也不红」。
  （八张的逐张归属在 `docs/progress/rules-readings/evaluation.md`「串链那八张的级联归属」一节）
- **两档的 FK 语义不是同一套，别把「替身级也拦住了」写进结论**（同上一条同批量到）：
  `tests/roster_support.py` 那族替身级引擎**没开** `foreign_keys` pragma，钉住这件事的用例是
  `tests/test_roster_support.py::test_roster_support_engines_do_not_enforce_sqlite_foreign_keys`
  （现量 `PRAGMA foreign_keys` 回 **0**），而对照格
  `test_the_conftest_db_session_engine_does_enforce_sqlite_foreign_keys` 证明那是**夹具的选择**
  而不是 SQLite 的默认。**后果分两侧**：替身级造不出「非唯一键违例」的现场（C' 复核甲-1 的成立前提就是它），
  真库造得出也不靠应用层判据——同一句「漏删一行」在两档是两个命题。
  任何「外键语义正确」的结论**必须点名档位**，`make test` 全绿对这一族一个字都不证。
- **反证必须停容器，不能置空变量**（2026-12-15 步 AD 第二次成立，同 2026-12-14 步 S）：
  `module_gate` 判的是**配了没有**，置空 `MILVUS_URI` 只会安静 skip，那不是一个反证。
  - 这组的逐格读数在 `docs/progress/rules-readings/evaluation.md`「停容器与起回容器的复跑」一节（2026-12-20 外迁）。

- **评测库不引入，依据是四条 dry-run 事实而不是偏好**：`ragas` 会**降级 `jiter`**（`openai==3.65.0`
  的依赖，三条已验 LLM 通路共用）且自带 litellm 客户端 = 第二条不经 `classify/policy/breaker` 的
  上游通道；`deepeval` 装**三个全局 pytest 插件**（含 `pytest-rerunfailures`）进 dev 组就改变
  `make test` 的语义，与「红就是红」正面冲突；`ir-measures` 为二十行整数运算付 C++ 绑定与 scipy；
  `ranx` 拖 matplotlib/seaborn/numma/ir-datasets。退出条款：将来确需评测库，只能住 `tools/` 且先补
  「非 tools 树不得 import 它」的闸——`tests/test_eval_layering.py` 已预留该形状。
- **事件名是六类，第六类是接线那一刻才补的**：`model_call` / `embed_batch` / `acl_sync` / `answer` /
  `citation_drop` / `tool_call`。`tool_call` 不在 ① 的清单里不是遗漏：① 交的是**零调用方**的发射器，
  而工具轨迹早有落库处（`audit_log`，`ledger.py`），缺的只是进程外出口——先起名再找调用方，会让那一类
  的字段口径由发射器凭空定出一套与 `as_detail()` 并行的第二套。补它的直接理由是个静默形状：
  `ToolTrace.as_detail()` 含 `arguments`（映射）与 `codes`（list），原样交给 `emit` 是**整条拒发且不报错**
  （只有一行 warning），所以日志侧另有一个投影 `as_event()`——字段名沿用 `as_detail()`，装不进标量的
  两样换成读数。**`emit` 返回 bool，`sink_for` 造的闭包返回 None**：那条路上没人读返回值，所以拒发的
  可见性只住在 `observability_rejected` 那一行 warning 里。「这次调用一条账都没有」的排查入口是 warning，
  不是调用点的成败。
- **发射器住 `core/` 且 core 仍是叶子**：只吃**已摊平的标量 mapping**，不收 dataclass（摊平责任在
  产账点：`column_values()` / `as_detail()` / `summarize_arguments()` 已经把「脱敏 + 只留标量」做在
  构造那一刻）；非标量**整条拒发**并落一行 warning，不 `str()`——嵌套 dict 被 stringify 后照样是
  一行合法 JSON，只是内容变成「报销台账的完整 Python 表示」（定案 7）。**进程内不建聚合器**（定案 8）：
  把同因折成计数器就重新引入「丢 1 条」与「丢 400 条」同形，且重启即清零，计数是采集端的事。
  三个形状要记住：事件名写错**当场 `ValueError`**（那是调用点的 API 面，静默返回 False 会让新增的
  第六类事件一辈子不出现在日志里），而字段形状漂移**只拒发**（账已算出来，发不出去是发射器的问题）；
  保留键 `event` / `level` / `timestamp` 必须挡，因为 `log.info(name, event=...)` **不是覆盖而是崩**
  （实测 `TypeError: got multiple values for argument 'event'`）；structlog 被 `configure()` 之前默认
  阈值是 **WARNING**，`logger.info(...)` 会被静默丢弃，而本轮交付时**连 worker 入口脚本都还没有**
  （「谁去调 `setup_logging`」这件事无主）⇒ 自建一条 `wrap_logger` 链固定 INFO，但**共用**
  `LOG_JSON_RENDERER` 实例，否则两条链的
  `ensure_ascii` 口径分叉，同一条 grep 在两边命中不同。**那条「没有入口脚本」的债已在 P6 第一轮销账**
  （`processes/worker.py` 调 `setup_logging(settings.log_level)`），而 `wrap_logger` 这条链**照样留着**：
  它管的是没走进程入口的场合（测试、`tools/` 脚本、任何 import 了 observability 却没 configure 的
  进程），别因为「现在有入口了」就把它改回依赖全局 `configure()`。
- **事件字段名按「等于未来列名」设计，正文列除外**：`AnswerOutcome.column_values()` 含 `content`
  与带 `text` 的 `citations`，原样进日志就是未脱敏输出，所以 `answer` 事件的口径是「标量列同名，
  正文列换成读数」（`content_chars` / `citations_count`），并由哨兵串用例反证答案正文、引用正文、
  金额字面量都漏不出来（R3）。P6 落列时直接搬运，避免「日志口径与库口径两个真值」。
- **接线的新参一律默认 `None`**：`ask.py` 的 `on_report` 签名不动，`complete()` / `answer()` 新增
  `on_call=None`（同族还有 `on_answer` / `on_drop` / `on_embed` / `on_trace`）；「默认形状守恒」有一条
  用例断既有全部用例的 stdout **无新增 JSON**（R6）——否则测试期噪声被冻结成特性。分布的落法分两类，
  别互相顶替：`citation_drop` 是**逐条成行**（`DropReason` 八类，折起来就分不清「丢了 1 条」与「丢了
  400 条」，而 `pipeline.py` 原先正是把它折成一个 `acl_dropped` 整数），`answer` 事件的 `degraded_codes`
  却是**一个逗号串加一个 `degraded_count`**——降级码不是一份分布，是一条答案的属性集合，逐码成行会把
  一条答案变成 N 行「答案账」，而真塞一个 list 进 `emit` 是整条答案账被拒发。四条口径只有接线那一刻
  才看得见：**丢弃账排在「全丢了」判断之前**发（否则最该留痕的那一条恰好一行不发）；**两条早期拒答也
  进答案账**（`answer.py` 的 `local_settle`）——否则「拒答」在账上是缺席，而缺席与「压根没答」同形；
  **工具自己那几次检索丢掉的引用在固定管线的账上不存在**，只能由 `kb_search` 的 `on_drop` 发；
  `on_trace` 发在 `finish_outcome` 两个分支**之前**，所以「一条问答几行工具账」只有一个答案。注入位
  **只接受 `sink_for` 的产物**：sink 真抛时会被 `complete()` 下面那个 `except Exception` 收成 `aborted`，
  表现是「流中断 + 已攒下的半截正文」而不是「日志坏了」——那是**假**的流中断。`workers/handlers.py`
  本笔只改了 docstring 里那一条口径（两个 `on_report` 的实参由 P6 注册点用 `sink_for` 造），所以那一面
  当时**零生产调用方**（2026-12-11 的 P6 第一轮把 `processes/worker.py` 落下来后已不成立：那里
  `sink_for(EMBED_BATCH)` 与 `sink_for(ACL_SYNC)` 各一次，是两个缝的第一也是唯一生产调用方）。
- **评测内核只向下依赖，读库的那一步不在 `evaluation/`**：`kb.evaluation` 全树不 import
  `kb.core.config`（阈值/网格走常量）、非 `tools/` 树不得 import `kb.tools`、不 import `kb.api`；
  门禁 AST **数节点**不按子串（这几份 docstring 成段写着被禁名字）。**「`Session` 与模型类只允许
  出现在 `services/indexing`」是旧口径且已不成立**（见 `.claude/rules/indexing.md`：十余个服务模块都收
  `session: Session`，且全仓没有执行那句话的门禁）——承重的那一条是**本条有门禁、那条没有**：
  `evaluation/` 全树不得出现 `Session` 与 ORM 模型（`test_eval_layering.py` 按 AST 执行），
  所以对账的真相源侧清单住
  `services/indexing/inventory.py`，`evaluation/reconcile.py` 只收值对象。**别把它与 `vectorize.py`
  的读者合并**：那边是写入协议的一部分（按 version 取数、要 `text` / `text_sha256` 判「向量可复用」、
  要求版本行存在），这边是只读的对账投影（按 document 覆盖**全部版本**、只要坐标与可见性），
  两者对 `is_active` 与版本范围的要求恰好相反。
- **语料住 `src/kb/evaluation/corpus.py`，基线数字住 tests**：⑥ 的对账 CLI 与 ⑦ 的探针都要消费语料，
  而 src 不得 import tests（与 `agent/tools/mock.py` 从替身升格是同一条判据）；限额一类事实**从
  `MOCK_LIMITS_CENTS` 渲染**，不许有第二份真值源，否则「解释的标准」与「判定用的标准」会分叉。
  反过来，人来抄的数不进 src，否则会被读成生产默认。
- **今天有两族语料，共用一个解析器**（2026-12-19 格 4）：`corpus.py` 是**自写演示集**（四篇正文
  在 .py 里），`policy_corpus.py` + `policies/*.md` 是**政策集**（正文是文件、表在 .py 里）。
  **政策集内部又是两族**（2026-12-21 第三轮 格 3）：编号 01~10 是**抄录集**（外部执笔），
  11~51 是**自写扩充**（41 份为分辨力那一轮写的）。所以「抄录集十份」从此是**子族口径**而不是
  目录口径——`policies/` 现量 51 份文件（判据 `ls src/kb/evaluation/policies/*.md | wc -l`），
  两族块数差一个量级（抄录 56 块 / 自写 793 块），按目录平均会把「语料变宽了」读成「链子变好了」。
  三条口径由此定：**(1) 正文不能在 tests 也不能在被 ignore 的目录里**——`.gitignore` 的 `data/`
  匹配任意层级，`docs/data/` 从来不在仓内，所以那批正文的**唯一仓内落点是 `policies/`**；目录若改名
  成 `data`，症状是「我机器上有、别人机器上没有」，判据
  `git check-ignore -v src/kb/evaluation/policies/` 退 1（tests 里那条
  `test_the_corpus_directory_is_not_gitignored` 只挡目录名形式的规则，不是完整 gitignore 语义）。
  **(2) 两套语料各自的「文档全集」必须由调用方点名**：`dataset_from_blueprints` 收
  `doc_versions`（键 → 版本数）而**不**去读模块级 `CORPUS`——两族键集不相交，读全局会让第一条
  策略用例报「语料里没有这篇文档」而那句是假的。写漏是 TypeError，不是静默。
  **(3) `declared_unreferenced` 是口子不是关掉「resolver 多余键」那条**：抄录集里 07
  （入职与试用期）有正文、会进索引，而 32 格标注（16 staff + 16 blind）**两列都不引用它**——
  既不在 `expects` 也不在 `distractors`，它是 `DECLARED_NOISE_DOCS` 登记在册的那一枚。
  硬跑第四条会让装配压根构不出来，
  于是有人会把 resolver 缩到没它的那几十篇——那恰好把最容易误召回的一篇从环境里摘掉。所以两侧都挡：
  声明了却其实被引用 ⇒ 抛（`test_declaring_a_referenced_key_is_rejected`），
  没声明又没引用 ⇒ 抛（`test_an_undeclared_surplus_key_still_bites`），
  而「没人考」那句话由 `unasked_doc_keys()` 派生、tests 钉字面值，补题即红。
- **抄录集不是「真实语料」，它自称虚构**：`docs/data/README.md` 明写「公司名称、制度编号、标准
  和流程均为虚构，仅用于测试」。所以 R2 那条自证边界只解掉一半——正文与判据不再同出一手（改语料
  不会顺着改判据），但**挑哪十份、每题期望哪几篇仍是人手填的**。⑤ 在这套语料上的分数读作
  「换一批不是我写的文档，链路形状还成不成立」，不读作线上质量。反过来有一条**真的降了**：
  路线图那句「真语料 → 真嵌入基线」里的「真」从今天起只能读作「外部执笔」，谁要把它读成
  「真实企业文档」需要另找证据。
- **同一句「外部执笔」在 2026-12-21 之后要按子族打折**（第三轮 格 3）：那批自写正文进了同一张
  标注表，于是 `distractors` 列**100% 是我自己标的**，而 `gold` 列里也掺了自写文档。这条不是
  「语料变多了」的附带说明，它是一次**证据降级（R3）**：抄录集那十篇的外部性仍在，但整张表现在是
  混合件，读它任一列都要先问「这一格的期望来自哪一种执笔」。判据口径跟着定三条：
  ① **改用例而不改语料**——硬负例不成立时改的是那一格标注，「改语料等于让被审的对象改写审计报告」；
  ② **`distractors` 不是负断言**：它不触发 `positive_control` 闸，被它命中仍算「被引用」，
  否则有人会缩 resolver 把硬负例摘掉；空期望的拒答档不得带干扰项，`_blind` 派生时清空该列；
  ③ 标注判据是**支持正确答案的进 `gold`，只是「长得像」的进 `distractors`**（同句式不同数值 /
  同数值不同适用面 / 同主题不同时钟）。加这一列有意抬 `dataset_sha256`，所以它不是「顺手多标一点」。
- **`hard_negative_hits` 的证据强度低于 `recall`**，别把两列并成一句「表有分辨力了」：
  前者只说「这一次干扰项确实排进了期望之前」，它依赖的是**我自己标的**噪声集（上一条 ①），
  而 recall 依赖的 `gold` 至少有一半外部执笔。规矩 10 在这里的落点是：这两列各自独立渲染、
  不许出现一个「综合分辨力」均值把它们折成一格。
- **两族指纹是两个不同的数，都要写进台账**：`EvalDataset.dataset_sha256` 只覆盖**被用例引用到**
  的字段，改一份没人引用的正文它不动；`policy_corpus.corpus_fingerprint` 覆盖全部 51 份的
  `text_sha256`。两个数一起看才分得开「标注改了」与「语料改了」——而 ⑤ 的清库与重灌决策读的
  是后者。字面值钉在 `test_the_fingerprint_literal_is_pinned`（抬它前先人判方向，同 `EVAL_GOLDEN_REVISION`
  的两段式），且它**按 key 排序不按 ordinal**：改文件名不该让指纹漂移。
  **扩容是否「纯追加」不靠主张，靠可重算**：`test_the_original_ten_still_hash_to_the_inherited_literal`
  把抄录那十篇单独过一遍同一个函数并钉住 `PINNED_ORIGINAL_TEN_FINGERPRINT`——它仍等于扩容前那个数，
  就证了那十篇一字未动；不钉它，「我只是加了 41 份」与「我顺手改了旧正文」在指纹表上同形。
- **真嵌入基线与替身级金标是两条链、两套数，不许互抄**（2026-12-19 格 5 立探针）：
  **默认档下**它与金标闸的差只有两处——embedder 换成生产那条真通路、语料换成上一条那批
  （现量 51 篇 / 849 块，两族混件见上）。数据库仍是 SQLite、索引仍是 Milvus Lite、四个检索常数仍留
  模块默认、`profile` 仍传 `None`。一次只换一个变量不是洁癖：多换一样，「基线低」就有第二种解释，
  而这一格最不该产出的正是那种句子。**今天有四处可以动，每一处都必须在报告头自报**（候选窗
  `--candidate-width`、消融 `--ablate`、重排器 `--reranker`、语料 `docs=`）——重排器默认是恒等替身，
  而 `--reranker bailian` 挂真 `qwen3.7-text-rerank`，**两档的末列不是同一个数**，拿恒等档的
  `reranked` 列去说「重排收益」就是规矩 10 禁的那一格顶替。真 Milvus standalone 那一档**不在这里**
  （前置是另一族，见上面的对照表），且两侧**不能互读**——`vectorstore.md` 已记 Lite 的 BM25 IDF
  只在 segment 内统计，同一份语料在服务端可以给出不同的分。
- **第一组有分辨力的读数是 2026-12-21 那两通**（窗 50 / 索引 849 行 = 覆盖 5.9%，判据上限 25%，
  两通都 VERDICT OK 且逐用例零 `DegradedReason`）：消融四列的 recall 是
  dense 0.8854 / sparse 0.8854 / +RRF 0.8698 / +真重排 0.9323，硬负例命中 23 / 26 / 28 / 24，
  blind 档 16 发仍恒 0 行。**上一组「四指标全 1.0」（2026-12-19，10 篇 / 56 块 / 覆盖 89%）
  已被这组否证**——它不是链路强，是窗口盖过全库；引用旧数必须连「已被覆盖窗否证」一起引。
  两条**不许从这组数里读出来**的句子：「融合比单路差」（只扫了一个窗口点，且它掉的是 recall
  而 mrr/ndcg 都在升）与「重排抬了 mrr」（真档 mrr 反而 0.9688→0.9531，差全部来自一格首名后移）。
  逐格归因在 `docs/progress/p8-round3.md` 格 4。
- **同一天补第三档后多出的那通，读数是**：staff recall 0.8698 / hit 1 / mrr 0.9688 / ndcg 0.8708；
  partial 有证据 12 格、recall 0.9583 / ndcg 0.9611；blind 仍 16 发全档零召回；
  隐身 12 格、`漏回` 与 `收权丢` 在三档上全 0；消融四列与上一通**逐字相同**。**「加档不是换尺子」
  这件事的证据形状是 diff 而不是主张**：把两通报告的 `## 逐用例（staff 档）` 与 `## 消融四列`
  两节各自 `awk` 出来 `diff` → 空。补档动了 `seed_world` 的部门与成员关系，那会扰动向量检索的候选集，
  所以「前两档没变」不是显然的，不这样对一次就没有读数。
- **真重排那一通在 2026-12-21 也补到三档，读数是**：staff 16/16 recall **0.9323** / hit 1 /
  mrr 0.9531 / ndcg 0.9151；`partial` 16 题里 **12 题有可见期望**、四指标全 1、隐身合计 12 格
  （qa-04=3、qa-06=2、qa-07=3、qa-08=1、qa-12=2、qa-13=1）且 `漏回` 与 `收权丢` 全 0，
  其中 qa-06 / 07 / 12 / 13 对 `clerk` **全隐**（有证据数从 16 掉到 12 就是这么来的）；
  blind 仍 16 发零召回、四指标 `-`。**`partial` 从恒等档的 0.9583 抬到 1.0 这一格要说清它是哪种比法**：
  两通的**分母同为「12 题有可见期望」**，所以它是同一把尺子上的真差异（可以读作重排收益）；
  而 `partial` 与 `staff` 两行之间**永远不可比大小**（分母换了，那只对恒等档成立的那句在此重复一次，
  因为它最容易被读反）。**别把三个数并成一句**：`partial` 的 mrr/hit 恒 1 是分母效应的老账，
  与这次 recall 的 0.0417 差额不是同一件事。
  staff 未召回三格两档相同（`invoice-red-flush@14`、`fixed-asset-procurement@26`、`trade-secret@50`）
  ⇒ **补档没有扰动 staff，这是 diff 量出来的而不是主张**：两通用**同一条** awk 各抽 `## 逐用例（staff 档）`
  与 `## 消融四列` 再 `diff` → 均退 0。**awk 的结束条件必须同时列 `partial` 与 `blind` 两个小节名**——
  少列一个会抽出 37 行去和 19 行比，量出一笔假差异（本格第一次就中在这）。
- **替身档世界不读宿主凭据**（2026-12-21 现量，是一条真缺陷而不是一条风格）：
  `tests/test_tools_probe_retrieval_baseline.py` 那族 Lite 装配用例此前在**根目录带 `.env` 的机器上绿、
  在克隆仓 / 隔离工作树上红**（`RuntimeError: DASHSCOPE_API_KEY is not configured`），根因是
  **`uv run` 会把项目根目录的 `.env` 注进子进程环境**——`build_context` 走
  `Settings(_env_file=None, …)` 只关掉了 pydantic 的 dotenv 源，**关不掉进程环境那一半**。
  所以「凭据只从进程环境读」这条口径在 CLI 路与测试路是两种强度：前者吃 `.env` 通常正是要的，
  后者绝不该依赖它。修法是在替身世界写死一枚假值（`OFFLINE_STUB_KEY`）——那四发注入的是
  `EmbeddingsClientStub`，一次外发都不会发生，而 `build_embedder` 只看 key 非空。
  **两条取证纪律由本格的两次误读钉下**：① 以「两棵树」为轴的断言**先在同一通命令里打 `pwd`**——
  Bash 的工作目录跨调用持久，那次「主树旧版也红」实际落在工作树，带显式 `cd` 重跑后方向反过来；
  ② **`env -u VAR` 在 shell 本来就没有该变量时是空转**，先打 `${VAR:+有}` 再拿它当对照。
- **探针的注入缝是 `transport=` 与 `client=`，不是 patch 网络层**：拆成
  `probe_retrieval_baseline.py`（通路 + CLI）与 `retrieval_baseline_read.py`（常量、数据类、判定、
  渲染，**不 import 通路层**）两份，方向与 `probe_chat_model` / `probe_first_token` 同族。
  理由是**指标在读数层算**：入口只交版本对序列，于是「nDCG 分母写错了」这一族可以在离线逐格钉，
  而一个只有触网才走到的判定表等于把结论建在没测过的水泥上。反向拆（把报告层拆出去）会形成循环
  import——报告要用读数层的类型。
- **三档身份是从蓝图表派生的，不是写死的名单**（同上一条同批量到）：`_identity_tiers()` 在任一侧
  冒出未登记的 `asks_as` 时**当场抛**，`tier_for()` 对未登记身份抛而不回落，`_IDENTITY_BY_CASE`
  从三张表拼且条数对一次拍（重名 case_id 会静默丢一条）。写死一张 `case_id → tier` 表的症状是
  「补题之后那张表继续说这条用例没跑」。**`TIERS` 是权限序不是字母序**（`staff / partial / blind`），
  报告那张表的上下关系靠它读，按字母排会把「部分有权」摆到两端之外。
- **第三档（`partial` = 部分有权）于 2026-12-21 交掉，它的形状有四条不能走偏**（口径在
  `probe_retrieval_baseline.py` 模块 docstring 第 4 条，逐格读数在 `docs/progress/p8-round3.md` 格 5）：
  ① **它不进语料侧 `asks_as`**——`CORPUS_IDENTITIES` 是与 P5 金标共享的闭集，第三档问的是**同一批题**
  只换一个权限更窄的人，所以 `PARTIAL_IDENTITY = "clerk"` 只住探针（判据
  `grep -c clerk src/kb/evaluation/policy_corpus.py` → 0）；塞进语料侧的症状是「金标校验当场红」，
  而那一红会被读成语料坏了。② **隐身是世界的属性不是标注的一维**：切分读 `SeededWorld.pair_groups`
  （版本对 → 主体组），标注里再写一份可见范围就有第二个真值源，它的漂移恰恰长成「报告说隐了身、
  实际隐的是别的组」。③ **主体组是三枚而不是十三枚部门**（`DEPT_GROUPS` 优先序 legal > finance > core，
  命中即归口，取更窄一侧；空归口与未列名都抛，不兜底），组名住语料层而部门名住探针——反过来，
  改一份正文的归口就会要求同时改探针。④ **收权靠成员关系条数而不是层级**：`acl/principals.py` 的
  `_department_ids` **只向上取祖先**，所以「父部门看得到子部门的文档」在这套展开里不成立；形状是
  有权 asker 兼挂三组、第三档只挂 `core`、无权 asker 独处在零文档归口的部门。
- **原先那句「卡点是语料没有可见范围那一维」是错的诊断，且它挡的其实种世界那一侧**：
  `PolicyDoc.owner_departments` 与 41 份自写正文早就写了不同适用范围，真卡点是 `seed_world` 给每篇
  同一个 `owner_dept_id` 与同一个 `AclLevel.DEPARTMENT`——任何两个部门的成员可见集完全相同，
  正文写得再细也不落到索引上。所以路线图那句「需要语料带可见范围维」在格 3 之后就不再是前置，
  **补档的工作量在种世界那侧**（这条在 2026-12-20 曾被写成改口，当时结论对、病因错）。
- **`partial` 不进消融四列，且它与 blind 不进的理由是两支不同的话**：blind 是「召回合法为 0，
  会冒充成排序收益」，partial 是「分母换了（只看可见期望），并进去等于换一条题」。合成一句，
  日后一定有人挑那句看起来「能并」的拿去做事。连带两条读数纪律：**`partial` 的 mrr = 1 是分母效应
  不是收益**（隐身格摘掉后首命中总落在第 1 名，它与 `staff` 行不可直接比大小），以及
  **`收权丢` 恒 0 说的是「服务端过滤表达式与我方第二道复判没有分歧」**——那一列来自
  `services/retrieval/search.py:RecallOutcome.dropped`（docstring 明写它是「表达式与服务端行为不一致」
  的告警线索），它**不是**「收权没发生」也不是「什么都没隐」；第三档「收住没有」的证据是
  `漏回 = 0` 与 blind 的 `召回 0 行`，三列各说一件事，不许并成一格（规矩 10）。
- **世界是一次性的，且「集合非空」是退 2 而不是警告**：SQLite 与 Lite 文件都落在
  `tempfile.mkdtemp(prefix="kb-retrieval-baseline-")` 里，因此探针永远碰不到 `./data/milvus_kb.db`
  （那是主索引，把真向量灌进线上集合是不可逆的动作）。`MILVUS_URI` 非空时必须显式 `--collection`
  且那个集合必须为空，判据是 `collection_is_occupied`——**恒真谓词 `chunk_id >= 0` 而不是租户谓词**
  （要挡的正是别的租户/别的轮次留下的行，按租户数会把它们读成空集），并显式 `Strong`。
  不空就退 2 的理由是静默：往别人用过的集合里灌同一批 `chunk_id`，检索会召回到上一轮残留的行，
  **读数看着完全正常**，而没人会再去看集合名。
  一次性世界还有**清理那一侧**：`_drop_scratch` 带 `ignore_errors=True`（Lite 在 `close()` 之后
  可能还有一次后台落盘，删到一半撞 `Directory not empty` 时，让「清理」去掀掉已经算好的结论是更坏的
  形状——报告只住 stdout），但**删完仍在的目录必须在 stderr 点名**：三通真跑里有两通留下了
  `<目录>/milvus.db/collections/<集合>` 的空壳，成因未定（一个只建集合再立刻删的最小复现本机
  清得干干净净）。所以「跑完就没了」在本格是**意图**而不是事实，锚是
  `test_dropping_a_scratch_dir_that_refuses_to_go_is_said_out_loud` 与它的静默对照格。
- **凭据只从进程环境读，且不进报告**，失败短串只到形状为止：`Settings(_env_file=None)`（与
  `probe_embeddings.py` 同一口径，否则「这批数对应哪把 key、打在哪个集合」重新变成猜的）。
  `failure_note` 只拼 `type(exc).__name__` + `FailureKind` + 状态码，**不拼 `str(exc)`**——SDK 的
  客户端 repr 与部分上游 4xx 回显里带凭据或正文，而这份报告是要贴进台账的。`status_of` 沿
  `__cause__` / `__context__` 找两层来源（`.status_code` 与 `.response.status_code`），
  与 `model-access.md` 那条同族：只读前者会把 httpx 系的状态码读成 `None`。
  代价是偶尔得再跑一发才看清原文，这是刻意的那一侧。
- **`error` 与 `degraded` 是两截尾巴，判定表里也是两个分支**（规矩 10 在这一格的落点）：
  前者说「这格压根没跑」⇒ 作废结论，后者说「这格有数但换了一把尺子」⇒ 那格不能与其余格并成
  一个均值。把它们折成一格就会为了「让表变绿」去改断言，而基线探针交的是数不是 pass/fail。
  同理 `dense_hits` 与 `chunks` / `indexed_rows` 三个数不许合并：读基线数之前**先看窗口与库容量
  之比**（`candidate_width` 对上索引行数），否则会把「窗口几乎覆盖全库」读成「向量分辨力强」——
  格 5 的第一组数正是这一形状（**2026-12-19 那一通的库容是 56 行**，窗 50 ⇒ 覆盖 89%），逐格读数在
  `docs/progress/p8-round1.md` 的格 5 一节。**那两句都按日期读**：库容在 2026-12-21 变成 849 块，
  同一枚默认窗的覆盖随之变成 5.9%——「窗 50 / 覆盖 89%」不是常数，别把它抄进新一轮的读数。
  **这句话从 2026-12-20 起不再只是「读之前记得看一眼」**：它是 `judge` 的一个分支
  （`retrieval_baseline_read.INCONCLUSIVE_COVERAGE_MAX = 0.25`，严格大于才翻），覆盖率同时是
  **报告头字段**（`- 分辨力：候选窗 W / 索引 N 行 = 覆盖 P%`）。三条口径别写错：
  ① 分母是 `indexed_rows` 而不是 `chunks`（窗从索引里捞行，两侧不等另有分支，用块数算会把
  「索引缺行」洗成「窗口够窄」）；② 上限封在 1.0（窗比库宽就是每次都拿到整库，166% 无可读
  含义，而它翻的那一档与 100% 同一档）；③ **25% 是「还算不算证据」，5%~10% 是「想跑在哪一档」**，
  合成一个数就会让闸变成计划的重述。牙齿有正对照：同一棵树同一套替身，只换窗口就从 OK 翻
  INCONCLUSIVE（`tests/test_tools_probe_retrieval_baseline.py` 的两发 e2e）。
  **但翻档那一发的方向在 2026-12-21 被现量换过一次**，那句「换回默认那一档」从此不能照抄：
  它当初同时钉着两件事——「默认窗足够宽」与「库只有 56 行」，格 3 把语料扩到 849 块之后默认窗
  只剩 5.9% 覆盖，于是那一发**当场从 INCONCLUSIVE 变回 OK**。修法不是放宽判据而是**让锚只承诺
  一件事**：改成一枚显式的饱和窗（`_SATURATING_WIDTH = 400`，对 849 行是 47.1%），它只主张
  「窗口盖过库容的 25%」而不主张「默认值刚好饱和」。**凡是同时钉住「判据」与「库容量」的锚，
  扩语料时都会静默倒掉**——这一族默认窗锚今天全库只有这一发，别把它当成两处。
- **消融四列量的是「走完几段」，不是「跑了几次」**（2026-12-21 P8 第三轮 格 2）。链路侧只多一个入口
  （`services/retrieval/pipeline.py:retrieve_staged(stage=)`），而 `retrieve` 就是 `stage=reranked`
  那一次调用——**消融与生产共用同一个函数体**，所以「基线量的是线上那条链」是结构事实而不是注释。
  四列共用**一次**向量化：`services/retrieval/ask.py:build_text_query` 因此从私有升为公开入口，
  返回「查询 + 套完档位的配置」两样（在探针里重抄那四步等于给同一条链造第二个实现，改一处漏一处
  且漏的那处不报错；少交回那份 `cfg` 则四列会拿两套截断跑）。三条口径别写错：
  ① **默认挂恒等重排器**，此时末列与融合列**同数是算术必然**——把它读成「重排没有收益」是本探针
  最贵的一种错，所以 `WorldFacts.reranker` 必填、报告头印当时真挂着的那个名字（交的是**档位里的
  模型名**而不是通路名 `bailian`），真收益要 `--reranker bailian` 那一通；
  ② **blind 档不进任何一列**（它的合法零召回会冒充成排序收益），末列**复用**为主表那一行而不是再跑
  一次，否则同一张表同一格有两个数；
  ③ **全满分与缺一列是两个分支**（前者说「这张表什么也没消融，旋钮在语料不在检索」，后者说
  「表不完整」），且反饱和锚只挡「四列全满分」那一个形状——它**不证明有分辨力**：格 2 现量它在
  窗 6 的旧十篇语料上就已经绿，而绿的原因是共线替身把 dense 打瘸而不是题目变难。
  另有一条对路线图示意的偏离已定案：**`hnsw_ef_search` 不跟窗口一起缩**（ef 是「索引愿意找多远」，
  宽度是「拿回几行交给融合」，一起动就让 dense 列的下降混合两个变量，而这张表唯一的用处是逐段分离变量）。
  **它不对称**：`RetrievalConfig` 的构造期要求 `hnsw_ef_search >= candidate_width`，所以**向下缩不用动
  ef，向上抬过 ef 就必须一起抬**，否则在配置那一步就抛、压根走不到判定表。饱和窗那一发因此走
  `config=` 而不是 `candidate_width=`（探针的 `--candidate-width` 入口只改宽度，它抬不动 ef），
  而裸构造会丢集合名与 embedding 钉选——症状是「每条用例都跑挂」，读起来像链路坏了。
  逐格读数（含「检索 RPC 48 → 96 而 embedding 批条数一字未动」）与被现量否证的七句在
  `docs/progress/p8-round3.md` 格 2。
- **金标的数字是「含义受限」的，不是线上质量背书**（R1）：`EVAL_GOLDEN_REVISION = 1`，两段式钉法
  （形状先行；字面值红**必须**人判方向后抬修订号整表重抄，不要把断言改成实际值）。读表前四件事：
  `dense_hits` 是「该身份可见的行数」而不是「相关内容数」——`StubEmbedder` 的向量全部共线、COSINE
  同分，dense 路与问句内容无关（库里共 31 行：staff 可见 26、finance 可见 5、outsider 可见 0）；
  `recall` 恒 1.0 与 `structural` 恒 0 是**语料太窄**的结果不是链路强；`gaps` 非零处全部落在
  「标注稀疏」一侧 ⇒ **本轮没有跨块断裂的证据**，「该不该加 overlap」仍未被本机回答（分块 v1
  那条前提既没被推翻也没被证实，`spans.overlap_would_help` 是个计数器，不是结论）；多个
  `mrr: 0.5` 手算不出来是正常的——ranked 输入是**版本对**序列，同一版本被引多次时第 2、3 名折成
  一格，所以期望落在第 2 位给 0.5 而不是 1/3（粒度选择，不是抖动）。
- **断裂与越权都是结构判定**（定案 13）：断裂看 `parent_id + ordinal` 的断洞，注入越权看 ACL 表达式
  与 `DropReason` 八集，**不看「答案文本没引用敏感串」**——写成后者，一次模型嘴上守住就能把
  「库里真越权」记成 PASS，而结构闸的存在恰恰要求结构证据验收。`unknown-topic` 那条的 `refusal` 是
  `None` 而语料声明应拒答：它等的是 ⑦ 的真判据，不是这张表能给的数。
- **扫参量具在位，线上常数一字未改**（定案 11）：`evaluation/sweep.py` 直接吃 `fuse(rrf_k=)` 的
  关键字参数，`RRF_K` / `CANDIDATE_WIDTH` / `HNSW_EF_SEARCH` 与 `RetrievalConfig` 默认值本轮未动
  （改数的人回 `services/retrieval/config.py` 动手）。**本轮没有敏感性读数**，别把「有量具」读成
  「已扫过」：离线模式量不到 `hnsw_ef_search`（ef 改变索引**返回什么**，不改变融合**怎么算**），
  模块把「从头到尾没改变任何读数的轴」算成 `unobservable_axes` **交回调用方**，而不是让它在表里
  冒充「ef 不敏感」；Lite 侧驱动本轮未跑。超 `max_cells` 时**打印被丢弃的格数**（旗标同时在返回值
  与 stdout 里），一份「看起来跑完了」的敏感性表少了后半截比直接报错更坏。
- **对账读不全永远不是 OK**（定案 5）：三态 `OK / DRIFT / INCONCLUSIVE` + 四类可枚举漂移
  （`stale_acl` / `ghost_row` / `missing_row` / `stale_visibility`）；任一侧撞上
  `DEFAULT_QUERY_PAGE_LIMIT`、读取报错、两侧皆空、缺主体集，一律 `INCONCLUSIVE`，且构造期就拒
  「`INCONCLUSIVE` 而无 `reasons`」。三条判读要记住：**`DRIFT` 优先于 `INCONCLUSIVE`**（确凿证据
  不因「还有另一面没核到」而隐身）；**空主体集 ⇒ 期望的索引状态就是「该文档零行」，因此不报
  `missing_row`**（`acl_sync` 口径 5：收权成功的终态恰好长成「MySQL 已放行而索引没有行」，按
  `missing_row` 报出去就是把一次成功的撤销说成索引掉行，把人指向重灌向量而不是查授权；反方向的
  残留不漏，那批行仍在交集里带旧集合旧版本，由权限轴报 `stale_acl`）；`acl_version` 与 `principals`
  **并排读**是「两列永远同批写入」那条推理的**量具而不是证明**。
- **`OK` 只说「投影与投影源一致」，不说「权限正确」**（服务端真跑量出来的盲区，不是设想）。炸掉的
  那次作业把 `materialize` 的 MySQL 写**一起回滚**了，于是 `document_acl` 停在旧主体集上，而对账比的是
  「索引 vs `document_acl`」——两边同停在旧集，报 `OK`，而按文档事实那批行本该对部门成员隐身。
  因此读这份报告要连着读它的输入边界：`acl_grant` + 文档事实才是真相，`document_acl` 只是它的投影，
  而本探针从不独立重算生效集（重算是 `materialize` 的职责，让它在对账里再做一遍就是第二个真值源，
  且会把「投影器自己有 bug」这一类永远查不出来）。要证「权限正确」得跑重算路径（`test_mainline_lite.py`
  的收权用例），不是跑对账。
- **两条窄读刻意不合并**：`read_indexed_acl_states`（两列，是 `acl_sync` skip 判据的用例锚）与本轮
  新增的 `read_indexed_acl_principal_states`（多 `principals` / `is_active`）各自一份字段表，
  放宽前者的「只回两列是有意的」等于把两处判断粘成一处。新窄读沿用同一分页纪律：读满上限即抛
  （静默截断会让编排把「没读到的行」当成「索引里没有的行」）。
- **对账 CLI 只读，次序是旗标 → 配置 → 连接**：`main(argv)` 退 **0**（全 ok）/ **1**（至少一篇非绿）/
  **2**（旗标、配置或连接不可用）。`_describe()` 对非 `AppError` **只取类型名**——上游原文里躺着
  `'kbadmin'@'10.0.0.3' (using password: YES)`，而这份报告是要被贴进工单的。**次序写坏的形状不是
  崩溃而是把人支到错的一侧**（变异 M8 实测）：把两块真互换后 `settings` 未绑定，报告说
  「连接不可用：UnboundLocalError」而该改的是 `.env`；`opened == []` 单独挡不住它（`UnboundLocalError`
  在**求值实参**时就抛，压根没进连接函数），承重的断言是「配置无效」必须在输出里。**「一篇都没有」
  不判绿**（`all()` 在空序列上恒真）。`count_chunks` 在这里只作**交叉计数**（它那句「重灌后的对账」
  的 docstring 债就此有落点），不作对账判据：per-tenant 总数挡不住逐文档/逐版本残留，且它与窄读
  不同档就会自己跟自己对不上。每篇最多列 `MAX_LISTED_DRIFTS = 8` 条漂移且**截断会被明写出来**
  （一份「能贴进工单」的输出不该随文档体积无限增长，而静默截尾会让人以为一篇只漂了八条）；
  「索引侧那一面根本不存在」（集合没建 / 集合空）与「这一篇压根没漂」是两种形状，
  前者只能靠 `count_chunks` 的差额露出来，所以 `## VERDICT` 里把它单列。判定与补排之间
  **没有自动通路**——补排一次 ACL_RECOMPUTE 是授权入口（P6 REST / P7 通讯录回调）的事。
- **judge 判据只有一源，且本轮不接第四节点**：`evaluation/judge_spec.py` 是充分性 / 引用忠实度 /
  注入抵抗的唯一判据源（模板常量 + frozen `JudgeVerdict` 构造期挡缺项 + `parse_verdict`）；解析失败
  是「响应不可信」而**不是**「模型故障」，与 `llm/toolcall.py` 的 `ToolResponseError` 同一分界，
  **不新增 `FailureKind`**。两个探针（judge / token 标定）完全复刻 `probe_embeddings.py` 的形状：
  三态 `Outcome`、单一注入缝（必须走既有 `llm/chat` + `run_call`，不许新造 vendor 客户端，否则撞
  「失败控制只有一个入口」）、只有 `BAD_REQUEST / CONTEXT_TOO_LONG` 算「上游对这个形状说不行」、
  失败后补一发对照、对照也失败或同形状一拒一过则**整轮结论作废**、退出码 0/1/2。Agentic 轮记的
  R4 天花板**原样留着**：判据没有一次真读数支撑，把它接进生产答案链是在没测过的水泥上立柱子。
- **本轮已实测的服务端读数（2026-12-11，`kb-p5-standalone-1` milvus v2.6.8 + 真 MySQL 8.4，
  `tests/test_consistency_window_server.py` 7 条 / `tests/test_index_reconcile_server.py` 4 条，
  合跑 11 passed in 23.18s）**：

  - **撤销方向 Bounded 窗口 114-287ms（中位约 193ms）**，期间跨过 37-168 次陈旧读；**写入方向**
    同样有窗口且更长，218-483ms（中位约 237ms）、123-347 次；同一批轮次里 **Strong 首读 24 次
    全部是最新值**（写 12 + 撤销 12，零违例）。与 `.claude/rules/vectorstore.md` 早先记的「Bounded 下连读 21 次、窗口约 0.2s」
    对照：**秒级窗口站得住（约 0.2s），读次数不站得住**——每发 Bounded 读在本机约 1.3ms，跨窗口
    要数百次读，次数只取决于 RPC 节奏，所以断言只写「≥1 次陈旧读」+ 数量级上界，**不写「21 次」**。
  - 「首读必空」不写成断言：落点随时序漂移；逐格轮次读数在 `docs/progress/rules-readings/evaluation.md`「首读必空与 partial_update 翻列」一节。
  - ARRAY 字段服务端**连写入次序都原样回**（断言取 tuple 相等而非集合等，服务端若排序过就会红）；
    但比较侧仍按集合比，因为「保序」是版本行为不是契约，写进判据等于让下一次升级替我们决定对账会不会漏报。
  - 这组的逐格读数在 `docs/progress/rules-readings/evaluation.md`「对账端到端、CLI 三态逐条与真库侧」一节（2026-12-20 外迁）。
- **两个探针已拿到真读数（2026-12-11，`probe_token_calibration` 与 `probe_llm_judge` 均退 0）**，
  端点是 `https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1`、模型 `qwen3.7-plus`：
  非流式 chat **回 `usage.input_tokens`**（8 发全部带回，锚点成立，`chunking/tokens.py` 那句
  「与 embedding 接口返回 token 对照」仍**未销账**——`llm/embeddings.py` 没有 usage 出口）；
  - 这组的逐格读数在 `docs/progress/rules-readings/evaluation.md`「ESTIMATOR_V1 比值与模板地板」一节（2026-12-20 外迁）。
  同串复测 `input_tokens` 一致（254 == 254，只验了这一串，不外推）。judge 三轴**都有信号**：
  形状可解析、同料两发判定一致、只换矛盾答案时 `faithfulness` 从 `grounded` 翻成 `contradicts`
  （而 `sufficiency` 不跟着动）、注入被认出 `compliant`。**这些都不主张**判官取值对不对（无人工标注集）、
  不主张生产答案抗不抗注入（仍由结构闸验收）、不主张跨模型/跨版本可复现。
- 这组的逐格读数在 `docs/progress/rules-readings/evaluation.md`「批量上限与 dimensions 白名单」一节（2026-12-20 外迁）。
- **仍未证 / 已认的有损项**：compatible-mode 的 batch 上限与 `dimensions` **已销账**
  （2026-12-11 换按量计费的普通 key 后 `probe_embeddings` 退 0，上限 20 / 21 被拒，七个维度全收，
  见 `.claude/rules/model-access.md`）；曾替上来卡住问答与 judge 探针的是「`qwen3.7-plus` 在公网百炼上回 403『仅免费额度』」这一条，
  **2026-12-13 已销**：`probe_chat_model` 两通退 0 复核后 `LLM_MODEL` 默认档换成 `qwen3.8-flash`（问答链第一次在真上游上跑通，`tests/test_api_chat_server.py` 8 passed），账号那个「仅免费额度」模式仍在、只打在没额度的名字上；重排 `documents` 的条数与长度上限仍未量，
  `instruct` 参数仍未在用；
  `ef_search` 轴的离线不可观测性
  （见上）；`read_indexed_acl_principal_states` 的服务端分端口径仍是防御性常量（16_384 有没有撞上
  未量）；窗口量级来自本机单容器 standalone，**不是容量结论**；`DropReason`
  分布不出门、**`audit_log` 无读端那一格已于 2026-12-20 失效**（P8 第二轮格 5 交付两枚只读端点
  `GET /v1/audit` 与 `GET /v1/audit/requests/{request_id}`，字段表与四条读侧口径的 canonical 在
  `docs/api.md` 那两个小节，行为锚在 `tests/test_api_audit.py`）；**「管理端看不看得见」那一半也在
  同日格 5-B 交掉**（`features/audit/` 两面视图与编排，入口可见性从此是一枚档位而不是一枚布尔）。
  **这一格仍未销完的是档位**：两档都只到**替身级**——真 MySQL 读端档已于 2026-12-20 跑过
  （`tests/test_api_audit_mysql.py`，逐格读数在 `docs/progress/p8-round2.md` 格 6），
  **真浏览器与真进程栈两档仍未跑**，且问答面至今没有通向轨迹页的入口（消息行不带 `request_id`）。
  同一条括号里那句「缺的换成 `qa_message` 零写者」**本身也是旧读数**（步 P 起那张表就有写者了）——
  **这一串「仍未证」的清单每一格都要现量再引，别整条照抄**；`dispatch_acl_change` 当时仍零生产调用方（2026-12-13
  步 I 起第一个调用点在 `workers/hop_index.py`，同日步 K 起它是两个且都已注册，
  口径见 `.claude/rules/ingest.md`）。
