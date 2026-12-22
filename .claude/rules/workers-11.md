---
paths:
  - "src/kb/workers/*.py"
---
# workers · 第 11 片（自动分片，内容逐字搬自 `workers.md`）

> 母文件 `workers.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


### 一跳一份的拆法（2026-12-12 步 H 落地）

`handlers.py` 在步 G 末涨到 695 行（house 建议 200–400，上限 800），CHUNK 再进来就非拆不可。**按跳切**
（`build_*` 每跳一份）而不是按「入口 / 私有件」切——一跳的窄读、写入、留痕在同一个文件里从上往下读得完。
现状：`handlers.py` 只放**两跳以上共用**的东西（六条口径 + `require_filled` /
`require_job_id` / `resolve_document_id` 三个坐标守卫 + `EXPECTED_CHUNKS_KEY`），
`hop_parse.py` 356 / `hop_chunk.py` 372 / `hop_embed.py` 167 / `hop_acl.py` 177 /
`hop_index.py` 137（步 I 起）。行数只作量级参考：`handlers.py` 每轮被口径回填，别照抄这里的数。
两条让拆变安全的既有门禁：事务配额表按 `workers/*.py` **非递归 glob** 用 AST 数调用，新文件自动落进
默认 `(0, 0)`（不必加键，加提交就红）；Settings 禁 import 那道同样按 glob。共享件此前叫
`_require_id` / `_resolve_document`，拆的时候一并去掉下划线（跨模块用就不是私有件了）。

**「按跳切」让四跳的入口判定无处安放，这件事到 2026-12-14 步 AC 才被迫回答，答案是 C1。**
`handlers.py` 从此有第四个共用件 `require_document_alive`（PARSE / CHUNK / EMBED / INDEX 四跳
**函数体第一句**都调它，住在 `handlers.py` 而非任一份 `hop_*.py`）：判定跨四跳，落任一跳等于
给另外三跳留一条「已删文档照样跑完」的通路——那是**写错不报错**，不是风格问题。
三份文件从此互相 import，`handlers.py` 因此**不能再被任何 `hop_*.py` import**（循环 import），
本文件上面那句「只放两跳以上共用的东西」从此是**硬约束而不是整理建议**。
其余四件同样只在共用件这一层成立，各自写错的形状不同：
- 两个 `hop_*.py` 此前各自内联的那段「行读不到 ⇒ `JobStateError`」从此收敛到一个名字，
  **两种事实第一次分得开**：读不到 document 行（可能正在提交，可重试）与读到墓碑（永不再跑，
  判死）。并成一支就是「该重试的不重试 / 不该重试的烧满 `max_attempts`」那一族老错的新实例。
  所以它抛的 `JobDocumentDeletedError` **必须与 `JobStateError` 分码**（规矩 10），且分码的依据
  写在错误类上而不是状态码上——两枚都是 409。
- **`ACL_RECOMPUTE` 那一跳刻意不接**（与 `rules/acl.md` 那条「永久通道这一支不走」同一裁决）：
  它读到的墓碑已经被 `materialize._read_document_facts` 的 `deleted_at IS NULL` 折进
  「不存在 / 跨租户 / 已软删」那同一句 409，再判一次等于给同一件事第二个真值来源。
  代价说白：已删文档的 ACL 作业会烧到 `max_attempts` 落 `failed` 而不是第一轮 `rejected`，
  **结果 fail-closed、留痕分叉**（`rejected` = 无人跑、`failed` = 跑过且每次 409）。
- 墓碑的读法走**窄读 `(Document.id, Document.deleted_at)` + `.first()`**，不碰那三枚枚举列
  （规矩 11 的两种坏法因此不在射程内）；行不在**仍走既有 `JobStateError`**，不改既有 hop 用例的口径。
- **这一道入口判定不取 `FOR UPDATE`，是决定不是遗漏**：判据是「这篇还在不在」，锁它等于让
  每跳去与 HTTP 删除抢同一把 `document` 行锁，而一次导入排四跳——**把读路径挂在写锁上**。
  后果要写明白：入口放行后并发来的删除由**下一跳的入口判定**接住，本跳半途的写入仍在，
  所以它是「尽量早停」而不是「原子上线」；真要做到原子得让 handler 在持锁下重读，属另一族。
