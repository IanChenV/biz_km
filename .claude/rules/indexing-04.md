---
paths:
  - "src/kb/workers/*.py"
  - "src/kb/api/wiring.py"
  - "src/kb/llm/wiring.py"
  - "src/kb/workers/hop_embed.py"
  - "src/kb/services/retrieval/ask.py"
---
# indexing · 第 04 片（自动分片，内容逐字搬自 `indexing.md`）

> 母文件 `indexing.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **结算不信任 rowcount**：本格原先那句「MySQL(pymysql) 的 UPDATE rowcount 是**改变**行数、
  SQLite 的是**匹配**行数，上线第一次『值本来就都对』的重放（改变 0 行）就报结算没落上」
  **半对半错，2026-12-16 步 C' 改口**：括号里那个 `pymysql` 报改变数是对的，
  但**生产通路不经过裸 `pymysql`**——SQLAlchemy 的 MySQL dialect 在连接期硬 OR 进
  `CLIENT.FOUND_ROWS`（`sqlalchemy/dialects/mysql/base.py` 的「rowcount Support」一节自陈
  「standardizes … number of rows matched」「This setting is currently hardcoded」，
  `connect_args` 摘不掉），两侧报的都是**匹配数**，所以那一次重放在本仓通路上报 1 而不是 0。
  **处置不变、理由换成三条**：`rowcount` 答的是「匹配了几行」而不是「本轮做了多少事」；
  它是逐语句的，bulk UPDATE 之后还要自己拼归属；而同一台库上裸 `pymysql` 与 mysql 命令行
  报的是**改变**数——照它记账的实现在排障现场复现不出那个数。
  所以 `synchronize_session=False` 的 bulk UPDATE 之后必须回读一次再判定。`plan_vector_sync` 是
  纯函数且**不看 `is_active`**（可见性归翻列结算，拿它当重嵌依据等于每次中断都重烧整版）。
- **`read_indexed_rows` 的 `DEFAULT_QUERY_PAGE_LIMIT = 16_384` 是数据丢失哨件**：返回条数等于上限
  就抛 409，因为静默截断会让编排把「没读到的行」当成「索引里没有的行」，于是边重嵌边把还活着的行
  判成 stale 删掉。`activate_chunks` / `delete_chunk_ids` 用同一个常量挡单次入参规模。服务端 `query`
  的分端口径**未实测**，这个数只是防御性的。
- **409 一族走哪条结算通道不由本模块决定**：「永久失败立即判死」的通道已在 P6 第二轮步 F 落地
  （`settle.abandon` → `JobStatus.REJECTED`，判据挂在 `AppError.is_permanent` 而不是 `http_status`），
  本模块只管抛对错误类，逐类该判死还是退避重跑由结算侧统一裁决。通道本身、永久集合的哨兵
  （「`ConflictError` 等不许挂标记」）与本模块那几条 409 的归类，见 `.claude/rules/workers.md`
  的「结算有四条通道」一节，本文件不重抄。
- `workers/hop_embed.py` 落在事务配额表的默认 `(0, 0)` 上（不 commit / 不 rollback），也落在
  `workers/*.py` 的 Settings 禁 import glob 里——所以 `build_embed_handler` 收标量参数
  （`collection` / `embedding_model` / `embedding_dim` / `retry`），把 Settings 翻成标量是注册点
  （P6 入口脚本）的事。handler 只读 job 的三个坐标（tenant / document / version），**业务事实取自库
  不取自 payload**（排队之后分块可能被重切、授权可能被改）；`payload` 里的 `expected_chunks` 只用于
  对账留痕，走注入的 `on_drift`，不参与判定，也不在本模块 import logging。
### 读侧的预算与档位（P6 第三轮 步 O：`llm/wiring.py:read_retry_policy_from_settings` + `api/wiring.py`）

写侧那套值对象不能直接搬到读路径，两条都是「漏了不报错、只是变慢或变多」的形状：
- **读侧必须用 `read_retry_policy_from_settings`，不复用 `embedding_retry_policy_from_settings`**。
  后者是 `max_attempts=3`，读侧现值钉 **1**（模块级 `_READ_MAX_ATTEMPTS`，**刻意不新增 Settings 键**：
  这个数的正确取值不按部署而按「有没有人在等」，做成可覆盖等于给一个能把 `/search` 从
  60s 拉到 180s 的旋钮，而没有任何文档说得清「什么时候调到 3 是对的」）。等待上界的算术是
  `spec.timeout_seconds × max_attempts + 退避`，按写侧现值约 180 秒才落到 BM25 兜底——那句命令
  住在 `services/retrieval/ask.py` 的模块 docstring。**`max_attempts=1` 时退避曲线走不到**，
  仍然把 `llm_retry_base_ms/cap_ms` 传进来是为了「有人抬次数时曲线跟着现有那套」，不在读侧另发明一条。
  入口级 deadline 今天做不了：`TimeoutPolicy.total_budget_seconds` 全仓零消费者。
- **重排也走这一条**（`api/wiring.py:make_reranker`）。`rerank_retry_policy_from_settings` 的默认
  2 跳对写侧仍是对的——读路径上重排是可选修饰，失败退回融合序，多烧一跳是把答案推后 8 秒。
- **`profile` 只能由 `api/wiring.py:resolve_profile` 显式传给 `retrieve_by_text(profile=...)`**。
  漏传不报错，表现是「某个库把最终条数调成 3，线上仍交 5 条」，且全程没有一处会说这件事
  （`ask.py` 那句「P5 评测与压测按全局默认跑是特权」是反向的许可，端点照抄就是 bug）。
  三件已定的口径带 `resolve_profile` 的 docstring：带 `tenant_id` 谓词（读的是配置，索引表达式
  挡不住）、多库取**最宽**而非平均或「先写先用」（后者随 `kb_ids` 顺序变，违反检索层确定性）、
  档位行缺失回落默认而不是抛（SQLite 默认不强制外键）。**只选 `profile_id` 一列**是规矩 11：
  `knowledge_base` 有 `status` 枚举列，整实体加载会在行加载期先撞上规矩 11 那一支
  （SQLite 裸 `LookupError` ⇒ 500，MySQL 静默空串 ⇒ 判不到档位且零报错）。
  `ModelProfileRecord.is_enabled` **今天不判**——它全仓零写入点，所以「停用的档位仍生效」在生产上
  不可达；接档位写端那天必须回来判，并一起决定「停用是回落默认还是 409」。
- **`resolve_profile` 住 `api/` 不住 `services/`**：`ask.py` 刻意不收 `Session`（那层的 `profile`
  是调用方已解析好的值对象），把解析塞进去等于给检索入口开一条通往 ORM 的路。
