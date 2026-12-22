---
paths:
  - "src/kb/api/auth.py"
  - "src/kb/api/roster.py"
  - "src/kb/api/identity.py"
  - "tests/test_core_rate_limit.py"
---
# auth-roster · 第 06 片（自动分片，内容逐字搬自 `auth-roster.md`）

> 母文件 `auth-roster.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **配成 0 或负数在构造期就拒，不读成「关掉限流」。** 三档各有静默坏法：窗为 0 ⇒ 每笔立刻过期
  （永不拦人）；额度为 0 ⇒ 所有人都被拦（登录端点下线）；桶上界为 0 ⇒ 写完就淘汰（永不拦人）。
  首尾两种在响应上都是「一切正常」，所以**两侧都要**：`Settings` 的 `gt=0` / `le=…` 管 env 来的值，
  `RateLimitPolicy.__post_init__` 管直构造（测试与将来的调用方）。锚
  `tests/test_core_rate_limit.py::test_policy_refuses_numbers_that_would_disable_it_silently`（四发参数化）。
  `rate_limit_policy_from_settings` **不做清洗也不兜默认**：把脏值折成「安全默认」正是上面那三档的同一种静默。
- **滑动窗与「每 N 秒对齐清零」在这一族里分得开，而只有一发钉得住它。** 时间轴写在
  `test_the_window_is_sliding_not_a_fixed_bucket` 的 docstring 里（窗 10s、上限 2，t=9/t=10 各消耗，
  t=11 必须拒）。变异复验那一通否证了「只有这一发分得开」：只换 `recorded` 的谓词时红**两发**
  （另一发是 `test_a_denied_attempt_neither_extends_the_lockout_nor_the_count`，它断窗内计数，
  清零同样打乱它）；**而第一版变异把 `cutoff` 一起改进了 `_reclaim`，红十发且归因不干净**——
  红因从「固定窗」变成「过期口径也换了」。处方同格 20 那条：变异只许改**一个**事实，
  否则红数说明不了牙齿在哪。
- **公开面四枚，其中两枚今天零生产消费者**（格 10 那笔 `allow()` 的账同形，2026-12-22 现量）：
  `consume` 的生产调用点恰好一处（判据 `grep -rn "\.consume(" src/` → `api/auth.py` 那一枚），
  而 `attempts()` 与 `tracked_principals()` 在 `src/` **零命中**（判据
  `grep -rnE "\.(attempts|tracked_principals)\(" src/` → 0，`tests/` 侧另有若干）。
  **别把这读成「有观测面」**：运维快照五区里没有它，`GET /v1/ops/metrics` 读不到「本进程拒了几发登录」，
  被拦次数今天**只在日志里**（上面那条 `auth_login_rate_limited`）。清单一发
  `test_the_verdict_is_a_value_object_and_the_store_is_not_exposed` 按名字集合钉住这四枚，
  所以日后想加 `reset()` 之类的旁路会先被问「这条通路生产里谁调」。
- **三条逃逸段是射程不是缺陷**，它们合起来说的是「本件没有全局 CPU 上界」：
  ① **键随用户名变**——攻击者轮换用户名，每枚新名字都是满额度，撞上桶表上界后**淘汰是失败开**的
  （被挤掉的人重新拿满，锚 `test_the_bucket_store_is_bounded_and_eviction_fails_open`），
  所以「用户名喷洒」这条路本件**挡不住**；上界挡的是「一枚键一份无界内存」这个第二 DoS，
  不是挡喷洒本身。② **每副本各一份**，n 个副本 = n× 额度。③ **重启清空窗**（进程内字典，无持久化）。
  锚 `test_a_second_process_starts_with_an_empty_window`。
  **本节那句部署硬要求因此换了分工而不是被撤销**：「界面与进程不得直接暴露公网」从「唯一的兜法」
  降为**第二层兜法**——挡喷洒、挡全局 CPU 上界仍然只有网关那一层（载体是
  `api/identity.py:warn_identity_source` 的 `session` 那一句与 `docs/api.md` 的「身份来源」一节，
  两处都写着「每副本各一份且重启清空」）。
- **状态：替身级。** 十二通变异复验各退 1 且点名预期用例（逐通红数在
  `docs/progress/p8-round3.md` 格 21）；**真栈、多副本、生产机 scrypt 耗时三样都没量**——
  那个 0.074s 是本机数，而「十几个 QPS 吃满一核」是从它算出来的，生产机数字未量。
  按规矩 24，本节任何一条都只到替身级；并发那一发的锚是
  `test_concurrent_attempts_cannot_overshoot_the_cap`（二十四根线程，放行总数**恰好**等于上限）。
### 名册写端一族（P7 第二轮 步 C'：`api/roster.py` + `services/roster/`）

零迁移、零新配置、零新依赖。七枚端点：`POST|GET /v1/departments`、`GET|POST /v1/users`、
`PUT /v1/users/{user_id}`、`GET|PUT /v1/users/{user_id}/departments`。
**业务判据的 canonical 在 `services/roster/` 三份模块头，对外字段表在 `docs/api.md`，
本节只写跨层的那一面**（三处各管一层，别互相抄——步 AA/AB/AC 立的分界）。
- **成功码恒 200，本模块不出现 201**。现量：`grep -rn "status_code" src/kb/api/` 只有 `health.py` 一处。
  - 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/auth-roster.md`「成功码 grep 的交付前复核（判据自污染，2026-12-16）」一节（2026-12-20 外迁）。
  理由不是「保持一致」而是幂等语义：`created` 与 `already`、`replaced` 与 `unchanged`
  对客户端的下一步动作是同一件事，分到 201/200 会让重放的客户端必须写两个分支。
- **`PUT /v1/users/{user_id}` 的 `role` 与 `status` 是必填体字段，没有默认值**——
  给它们任何默认，PUT 就在语法上仍是 PUT、在语义上退成 PATCH，而下场是一发只带
  `{"display_name": …}` 的请求把这个人**静默降成 member 并静默激活**。
  「不改」在这一形状里不存在；两枚可选格省略与显式 `null` 同义。
- **操作人只来自 `ActorDep`，请求体里不开 `operator_id` 这一格**。本包是 `user.role` 的第一个写者，
  而「谁设的角色」是角色闸将来唯一能追溯到的东西；更要紧的是**今天没有审计表承接它**
  （`audit_log.target_type` 冻结为 `"session"`，`user` 表没有 `created_by`，补它要一枚迁移）。
