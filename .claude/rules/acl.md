---
paths:
  - "src/kb/services/acl/**"
  - "src/kb/vectorstore/filters.py"
  - "src/kb/workers/dispatch.py"
  - "src/kb/core/crypto.py"
  - "tests/test_mainline_lite.py"
  - "tests/test_db_identity.py"
  - "tests/test_acl_*.py"
  - "tests/test_services_acl_*.py"
  - "tests/acl_materialize_support.py"
---
# ACL 物化的跨层规矩


> **本文件已于 2026-12-22 做分片**：正文逐字搬进同目录 `acl-NN.md`，
> 分片理由与验证见 `docs/progress/context-optimization-2026-12-22.md`。**没有一句规矩被删除**，
> 只做「哪一片在什么路径命中时才进上下文」的切分。别处按小节名引用本模块时，按下表回到对应片。
> 重跑分片用 `.claude/tools/context_rules_split.py`，校验用 `.claude/tools/context_rules_check.py`。

## 分片索引

> 每行是「片名（字节，命中路径）→ 该片内的小节名」。小节名**逐字留在本文件**，
> 所以按小节名引用本模块的指针仍指得到这里；正文在箭头指到的那片，没有一句被删。
> 路径只列前 3 枚（那是该片最贴的几枚），全量以片内 `paths:` 为准。

- `acl-01.md`（4855 字节，命中 `tests/factories.py`, `tests/test_db_acl.py`）
  → ACL 物化的跨层规矩 / ACL 判定只有一处（口径与范围） / 本项目自己维护的自建组织树 / Core `insert()` / 从来没有过写端 / 这段沿革与逐格读数在 `docs/progress/rules-readings/acl.md`「2026-12-15 / 2026-12-16 步 C' 复跑 / 复跑时逐条点名命中在哪个函数，别只报数——`DepartmentClosure(` 那个 2 是同一函数里的
- `acl-02.md`（5870 字节，命中 `src/kb/api/identity.py`, `src/kb/db/models/acl.py`, `src/kb/workers/handlers.py`，另 8 枚见片内）
  → 一条否定读数值得记 / ACL 物化的跨层规矩（P3-3 第一轮：`services/acl/{principals,materialize,index_state}.py` + `services/indexing/acl_sync.py` + `workers/{dispatch,handlers}.py` + `vectorstore/client.py`） / 主体标识只收规范化十进制正整数（定案 2） / `document_acl` 是投影不是真相（定案 4）
- `acl-03.md`（5333 字节，命中 `tests/test_mainline_lite.py`, `src/kb/evaluation/reconcile.py`, `src/kb/tools/reconcile_index.py`）
  → 空主体集是裁决不是错误（定案 5） / 索引重写覆盖该文档全部版本的行（定案 3） / 「已是目标版本就跳过」只在指纹语义下成立 / 主体集以索引写入那一刻为准，不以作业开始那一刻为准（`vectorize.py` 口径 9） / 角色不进主体集（定案 6）
- `acl-04.md`（6019 字节，命中 `src/kb/api/roster.py`, `src/kb/workers/hop_index.py`, `src/kb/services/acl/grants.py`，另 4 枚见片内）
  → 派发只在 `dispatch_acl_change` 判一次「要不要排队」 / 四个组织事件：定案不改，但 2026-12-15 改口时它自己那半句是假的
- `acl-05.md`（6287 字节，命中 `src/kb/api/roster.py`, `src/kb/workers/dispatch.py`, `tests/test_mainline_lite.py`，另 3 枚见片内）
  → handler 是一条自愈合投影，不看 trigger / 主链路端到端（本轮第一验收项） / 本轮仍没有的（不是遗漏，是范围） / 名册写端不派发（P7 第二轮 步 C'：`services/roster/` + `api/roster.py`） / 判定与理由
- `acl-06.md`（4789 字节，命中 `src/kb/workers/hop_index.py`, `src/kb/services/acl/grants.py`, `src/kb/services/roster/users.py`，另 2 枚见片内）
  → 派发点在步 C' 之后仍是四处三文件 / 抄错方向的两种下场 / 两档停用与「同批撤票」是这一节唯一的 fail-closed 写侧动作 / `dept_admin` 那笔债不因名册落地而减少
- `acl-07.md`（11069 字节，命中 `src/kb/core/crypto.py`, `src/kb/db/models/auth.py`, `tests/test_api_roster.py`，另 7 枚见片内）
  → 未收口 / 在册（步 C' 交付时成立，别读成已做）
- `acl-08.md`（6407 字节，命中 `src/kb/api/acl.py`, `src/kb/api/chat.py`, `tests/test_acl_role_gates.py`，另 5 枚见片内）
  → 文档授权的写侧（P6 第三轮 步 Q：`services/acl/{grants,guards}.py` + `api/acl.py`） / 角色闸住服务层，不住端点 / 全仓第一次读 `user.role`，因此必须走窄列 / 闸内三种失败共用一句话，但不与身份层同句——承重的是次序 / 写侧不看 `principal_type`，读侧看
- `acl-09.md`（6251 字节，命中 `tests/test_api_acl.py`, `src/kb/workers/dispatch.py`, `src/kb/db/models/common.py`，另 3 枚见片内）
  → 两张表存的是原始标识，不是索引侧那个复合串 / `result` 说的是 grant 行的 / `batch` 用可复算串 `grant:{grant_id}`，不用 uuid4 / 。
  代价是一条只在真库上成立的口径： / 预检带 `with_for_update()`，而 SQLite 上它是 no-op / 那两层保护 2026-12-14 步 V 各有了一条真库读数，两层都成立 / **`guards.positive_id` 自带 `> BIGINT_SIGNED_MAX`，不依赖 pydantic
- `acl-10.md`（2562 字节，命中 `src/kb/api/acl.py`, `src/kb/services/acl/grants.py`, `tests/test_job_chain_closed.py`，另 1 枚见片内）
  → `grants` 不在本包 re-export 清单里，不是漏写 / 两条写入点 AST 闸
- `acl-11.md`（8532 字节，命中 `tests/test_api_acl_server.py`, `src/kb/services/auth/login.py`）
  → 未收口 / 仍未落的
- `acl-12.md`（5785 字节，命中 `src/kb/api/audit.py`, `tests/test_api_acl.py`, `tests/test_api_audit.py`，另 6 枚见片内）
  → 第六枚角色闸与审计账的读端（2026-12-20 P8 第二轮 格 4-A / 格 5-A：`services/acl/guards.py` + `services/audit/` + `api/audit.py`） / 全仓第一枚不为管理面的闸 / ，交集恰为 `super_admin` 一枚。后果要两侧都念：`kb_admin` / `auditor` 这一档从此第一次改变任何判定 / 话术逐字 `该用户无权查看审计记录`，且不新增 `detail.reason` 词汇 / 闸调在服务层第一句 / 取样表要按闸 keyed / 判据按调用式扫，别按裸名扫 / 本枚不改名册写端，也不新增角色 / 仍未收口
- `acl-13.md`（5135 字节，命中 `src/kb/core/crypto.py`, `src/kb/core/config.py`, `tests/test_db_identity.py`，另 2 枚见片内）
  → PII 只落摘要（`core/crypto.py`；2026-12-12 归口、2026-12-15 改口、2026-12-16 再改口） / pepper 空白即 `RuntimeError`，绝不退化成无密钥哈希 / 今天零生产调用方 / 摘要前必须归一化 / 等长，零余量

- 别处按名指过来、而不在任何片首行的块内引导句：「2026-12-14 步 S 真栈：RELEASE SAVEPOINT 后外层事务仍在的读数」→ `acl-09.md`、「2026-12-14 步 S 脏 principal_ref 不对称用例的替身级读数」→ `acl-11.md`、「2026-12-14 步 V 两层保护的逐格真库读数」→ `acl-09.md`、「2026-12-15 ORM 构造点判据读数（六行全 0）」→ `acl-01.md`、「2026-12-17 步 D’ 构造点判据复跑逐行读数」→ `acl-02.md`、「最后一个超管」（族内未寻得）、「沿革：C’ 那一刻 super_admin 建不出来与 D’ 兑现那枚兑现方」→ `acl-01.md`。
