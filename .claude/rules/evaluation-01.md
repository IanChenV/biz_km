---
paths:
  - "tests/server_gate.py"
  - "src/kb/evaluation/**"
  - "src/kb/vectorstore/client.py"
  - "src/kb/core/observability.py"
  - "src/kb/tools/probe_llm_judge.py"
  - "src/kb/tools/reconcile_index.py"
  - "src/kb/services/retrieval/config.py"
  - "src/kb/services/indexing/inventory.py"
  - "src/kb/tools/probe_token_calibration.py"
---
# evaluation · 第 01 片（自动分片，内容逐字搬自 `evaluation.md`）

> 母文件 `evaluation.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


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
