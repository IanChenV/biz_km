---
paths:
  - "src/kb/core/credentials.py"
  - "src/kb/services/auth/**"
  - "src/kb/services/roster/**"
  - "src/kb/api/auth.py"
  - "src/kb/api/roster.py"
  - "src/kb/processes/bootstrap.py"
  - "src/kb/db/models/auth.py"
  - "tests/test_auth*.py"
  - "tests/test_roster*.py"
  - "tests/test_bootstrap*.py"
  - "tests/test_core_credentials.py"
  - "tests/roster_support.py"
  - "tests/roster_flow_*.py"
  - "tests/test_process_bootstrap.py"
---
# 身份与名册：登录、会话、名册写端


> **本文件已于 2026-12-22 做分片**：正文逐字搬进同目录 `auth-roster-NN.md`，
> 分片理由与验证见 `docs/progress/context-optimization-2026-12-22.md`。**没有一句规矩被删除**，
> 只做「哪一片在什么路径命中时才进上下文」的切分。别处按小节名引用本模块时，按下表回到对应片。
> 重跑分片用 `.claude/tools/context_rules_split.py`，校验用 `.claude/tools/context_rules_check.py`。

## 分片索引

> 每行是「片名（字节，命中路径）→ 该片内的小节名」。小节名**逐字留在本文件**，
> 所以按小节名引用本模块的指针仍指得到这里；正文在箭头指到的那片，没有一句被删。
> 路径只列前 3 枚（那是该片最贴的几枚），全量以片内 `paths:` 为准。

- `auth-roster-01.md`（5188 字节，命中 `src/kb/api/auth.py`, `src/kb/api/identity.py`, `src/kb/db/models/auth.py`，另 4 枚见片内）
  → 身份与名册：登录、会话、名册写端 / 自建登录与服务端会话（P7 第二轮 步 B'：`core/credentials.py` + `services/auth/` + `api/auth.py` + `db/models/auth.py` + 迁移 `0007_auth_session`） / 登录期与运行期的判据故意不对称 / 六支凭据拒登逐字同句 / 每一次拒登恰好跑一次 scrypt / 停权那一支是全仓唯一一支故意不同句的 401
- `auth-roster-02.md`（5752 字节，命中 `src/kb/core/db_sync.py`, `src/kb/api/identity.py`, `tests/test_core_db_sync.py`，另 2 枚见片内）
  → 裁定是「拒登 + 撤销现役会话」，后半句的实现位置被挪了，这一句必须写明否则后来人会以为它在跑 / Cookie 五格属性里两格不可关 / `kb_session` 出现多次一律 422，且判据只有一份 / 库里只有摘要 / `UserSession` 不带 `SoftDeleteMixin`
- `auth-roster-03.md`（5208 字节，命中 `tests/test_app.py`, `src/kb/api/deps.py`, `src/kb/core/errors.py`，另 4 枚见片内）
  → 用户名大小写折叠：那条唯一键在 MySQL 上不分大小写，两侧 `func.lower()` 是必需的。 / 零新提交点、零新行锁，且这两条各自有机器钉 / 登出的 CSRF 次序是一处「两处独立机制」，不是一个顺序 bug / 加一枚错误码的连带，与「加一枚端点的连带」是两条轴，别并进同一张清单。 / `_CALLS` 那两发的夹具接函数而不是字面 raw token
- `auth-roster-04.md`（5509 字节，命中 `tests/test_app.py`, `src/kb/api/auth.py`, `tests/test_api_docs.py`，另 4 枚见片内）
  → 配置面三项的形状各有理由，且 / 本步新引入一条量具限制 / 仍未收口 / 未验（范围，不是遗漏） / 限流落在登录面（2026-12-22 P8 第三轮 任务 5：`core/rate_limit.py` + `api/auth.py` 那一跳 + `main.py` 的把手）
- `auth-roster-05.md`（5810 字节，命中 `src/kb/main.py`, `tests/test_app.py`, `src/kb/api/auth.py`，另 4 枚见片内）
  → 位置是承重的：次序 422 形状 → 429 限流 → 401 scrypt。 / 机制不住 `llm/`，且这一点由 AST 锚钉，不靠人记。 / 键的归一化住在调用方，机制层的键是字节精确的。 / 它是进程把手，不是注入缝 / 留痕不许静默，也不许回显提交值。 / `retry_after_seconds` 不进响应体，也没有 `Retry-After` 头。
- `auth-roster-06.md`（6128 字节，命中 `src/kb/api/auth.py`, `src/kb/api/roster.py`, `src/kb/api/identity.py`，另 1 枚见片内）
  → 配成 0 或负数在构造期就拒，不读成「关掉限流」。 / 滑动窗与「每 N 秒对齐清零」在这一族里分得开，而只有一发钉得住它。 / 公开面四枚，其中两枚今天零生产消费者 / 三条逃逸段是射程不是缺陷 / 状态：替身级。 / 名册写端一族（P7 第二轮 步 C'：`api/roster.py` + `services/roster/`） / 成功码恒 200，本模块不出现 201 / `PUT /v1/users/{user_id}` 的 `role` 与 `status` 是必填体字段，没有默认值 / 操作人只来自 `ActorDep`，请求体里不开 `operator_id` 这一格
- `auth-roster-07.md`（6203 字节，命中 `tests/test_app.py`, `tests/test_roster_users.py`, `src/kb/core/credentials.py`，另 4 枚见片内）
  → 本族给全仓添了第一枚名册侧行锁，而它不在任何配额表的射程里 / 三枚读端刻意不设角色闸
- `auth-roster-08.md`（5990 字节，命中 `tests/test_app.py`, `src/kb/api/acl.py`, `src/kb/api/auth.py`，另 6 枚见片内）
  → 分页与文档列表是两套常量 / `PUT .../departments` 的体是裸数组且有上界 / 步 C' 交付态那四枚 reason 码是这一族的全部 409 语义 / 「零新提交点」在这里是被钉住的，不是自觉 / 名册不在 `test_job_chain_closed.py` 的根集里 / CSRF 不覆盖这一族 / 冷启动在这里是死锁的

- 别处按名指过来、而不在任何片首行的块内引导句：「2026-12-16 在 kb_p7r3 的现量（1062 那格）与判 `LOWER()` 的依据」→ `auth-roster-03.md`、「成功码 grep 的交付前复核（判据自污染，2026-12-16）」→ `auth-roster-06.md`、「步 B' 的端点那七件落点与七件清单的沿革算账」→ `auth-roster-03.md`、「登出 CSRF 次序的变异复验 T1（2026-12-16）」→ `auth-roster-03.md`、「第四枚 reason 码是交付前复核补的，不是原设计」→ `auth-roster-08.md`。
