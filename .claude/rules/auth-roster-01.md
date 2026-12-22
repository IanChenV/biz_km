---
paths:
  - "src/kb/api/auth.py"
  - "src/kb/api/identity.py"
  - "src/kb/db/models/auth.py"
  - "src/kb/core/credentials.py"
  - "src/kb/services/acl/guards.py"
  - "tests/test_core_credentials.py"
  - "src/kb/services/retrieval/principals.py"
---
# auth-roster · 第 01 片（自动分片，内容逐字搬自 `auth-roster.md`）

> 母文件 `auth-roster.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


# 身份与名册：登录、会话、名册写端

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。
> 本文件 2026-12-20 由 `rules/http-entry.md` 整节切出（切的是「自建登录与服务端会话」与「名册写端
> 一族」两节，正文逐字保留）；信封、错误码表、进程入口、静态挂载与其余读端一族仍在
> `rules/http-entry.md`，两层的分界写在下面第一节的开头那句。`rules/acl.md` 管的是「他能看什么」，
> 与本文件的「进来的这个人是谁」不是同一层。
### 自建登录与服务端会话（P7 第二轮 步 B'：`core/credentials.py` + `services/auth/` + `api/auth.py` + `db/models/auth.py` + 迁移 `0007_auth_session`）

这一节管的是「**进来的这个人是谁**」，与 `rules/acl.md` 那六条定案（「他能看什么」）是两层。
分层判据是一句话：**登录只判「进不进得来」，从不判「够不够格」**——`user.role` 不在这一层读
（读它的唯一生产通路是 `services/acl/guards.py:require_grant_admin`），把角色读进登录就是
第二份真值来源。B' 兑现的是**凭据来源**：`api/identity.py` 接缝、`ActorContext` 装配、
`_unknown_user` 那句不可枚举防线、既有端点门禁全部原样复用，一行语义都没换。
- **登录期与运行期的判据故意不对称**，两半各自对应一种写歪：运行期**绝不**重复查询层裁决
  （定案 3——接缝不判存在性、不判离职、不判租户归属，那些住在 `services/acl`），
  登录期**必须**判口令与「这行还能不能用」。写歪的形状是把接缝扩成第二份 ACL：
  一张现役票 + 一个已离职的人，走的是 `principals_for_user` 那句 **403**，不是 401。
  403 说「身份清楚了但无权」，把这条压成 401 就是宣布「票本身无效」，而下一次登录照样成功。
- **六支凭据拒登逐字同句**（租户查无 / 租户状态认不出 / 租户停用 / 用户查无 / 有账号无凭据 /
  口令不对）。措辞里**不含租户字样**——把「租户」写进文案等于宣布「这一支是租户那一半错了」，
  而六支合并的全部意义就是让客户端分不出是哪一支。**别照任何一句话数枚数**，判据是量具：
  `grep -oE 'reason="[a-z_]+"' src/kb/services/auth/login.py | sort -u`
  （数的是 `_deny` / `_deny_refused` 的入参，`_stop_reason` 那五档走的是另一条 `return` 分支，
  不在这条 grep 里，也不该在）。
- **每一次拒登恰好跑一次 scrypt**，含「用户查无」那一支（拿 `DUMMY_PASSWORD_HASH` 兜）。
  钉法是数 `verify_password` 的调用次数而不是断状态码——**断状态码挡不住「少算一次」**，
  而少算一次的症状不是报错，是「不存在的账号快、存在的账号慢」，响应时间本身成了账号枚举器。
  `DUMMY_PASSWORD_HASH` 必须是**合法的现行串形**（写成垃圾串 ⇒ 那一支悄悄变快，
  而只有 `tests/test_core_credentials.py` 拦得住）。
  参数（`SCRYPT_N=2**15, R=8, P=1, DKLEN=32, SALT_BYTES=16, MAXMEM=128MiB`）**不许为迁就测试调小**：
  本机单次 0.074s，**生产机未量**；默认 `maxmem` 32MB 会被 OpenSSL 当场拒绝，这是参数表里
  唯一一个「不写就静默起不来」的项。串形自描述（`scrypt$n$r$p$salt$hash`），所以旧参数串
  仍可验——轮换的前提是这个，不是「以后加一列」。
- **停权那一支是全仓唯一一支故意不同句的 401**（`account_stopped`），且**排在口令校验之后**。
  它与上一条看着矛盾，是一件事的两半：只有已经证明自己知道口令的人才听得到「账号已停用」——
  他不属于枚举者，是本人或已沦陷的凭据，而后一种情况下运维要给出的恰好是「找管理员」而不是
  「再试一次」。判据是**五档**：`deleted_at` / `left_at` / `status=left` / `status=disabled`
  四条账面痕迹，加一档「`status` 的值认不出」的兜底（真 MySQL 上 `mysql.ENUM` 把成员外的值
  静默折成空串，空串正好落进这一支）。优先级是刻意的（`deleted_at > left_at > status`），
  成因不同：删除是墓碑、离职是时间戳、停用是档位，运维要看「这行被谁怎么停的」；
  对客户端五者共用一句话，所以这里不需要为不可枚举做任何折让。**两侧都是「四条痕迹 + 一档兜底」**——
  读侧 `services/retrieval/principals.py` 那句「四条痕迹」数的也是账面写法，别把「四」读成上限。
