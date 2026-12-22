---
paths:
  - "src/kb/api/fields.py"
  - "src/kb/core/errors.py"
  - "tests/test_api_docs.py"
  - "src/kb/api/documents.py"
  - "frontend/src/api/envelope.ts"
  - "tests/test_api_documents_list.py"
  - "src/kb/services/documents/reads.py"
  - "src/kb/services/documents/removal.py"
  - "tests/test_frontend_stub_contract.py"
---
# http-entry · 第 20 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **仍未收口（范围，不是遗漏）**：`last_error` 不进契约 ⇒ 「作业为什么判死」在本端点上问到
  `status="rejected"` 为止，要放开得先给 `workers/runner._failure_text` 补一个码（规矩 10 那一族）；
  ~~只有读没有出口~~（**2026-12-14 步 AC 起要分两半读**：`rejected` 从此有了 HTTP 侧的生产者
  ——`DELETE /v1/documents/{document_id}`，见下一节；重排 / 取消确实仍然没有，且本端点照旧只读）；
  `canceled` 一档零生产者；per-owner 可见性；
  替身级 27 条不因真库那 6 格改口径——那些证的是语句形状，这些证的是方言。
### 文档读端一族与软删（P6 第五轮 步 AA / AB / AC：`api/{documents,fields}.py` + `services/documents/{reads,removal}.py`）

零迁移、零新依赖、零新配置、**零新提交点**（三枚全走 `get_session`；`_COMMIT_QUOTA` 与
`_TRANSACTION_QUOTA` 两张表**一字未动**——这是判定不是遗漏，`api/documents.py` 与
`api/fields.py` 都不在表里，`services/documents/**` 只 flush）。对外字段表在 `docs/api.md` 的三枚小节
（详情十四键、列表元素五列 + `meta` 两键，键集由 `tests/test_api_docs.py` 双向对拍），服务层的完整推理
在 `services/documents/{reads,removal}.py` 两份模块 docstring。本节只收「跨层、写错会静默出错」的那几件。
- **列表是全仓第一枚带查询参数的端点，分页的六条口径是它立下来的，别在下一枚上重写一遍**：
  1. **游标而不是页码**：`before_id` + `document.id`（BigIntPK 自增，单调即时间序）。页码在并发写下
     会重漏，且它需要一个全仓没人核对过的 `count(*)`。
  2. **不交 `total`**：同一条理由。`meta` 在这一族只有 `has_more` 与 `next_before_id` 两键——这是
     **全仓第一个带 `meta` 的成功体**，而信封那层的闸（`error_envelope()` 构造点全仓唯一）因此没有
     第二处真值：`meta` 是成功体的一部分，不进 `core/errors.py`。
     全仓 `meta` 的键全集到 2026-12-18 为止是五枚：`has_more` /
     `next_before_id`（本族与问答会话列表的降序方向）/
     `next_after_id`（知识库与名册那一族的升序方向）/
     `next_after_ordinal`（问答消息那一族——升序，但**序标键不是 id** 而是会话内 `ordinal`）/
     `problems`（422 那一族，逐条两键 `field` 与 `reason`）。
     **那句「键全集是四枚」被历史读端两枚当场否证**（2026-12-18）：它不是写错，而是在只有四枚的那段
     时间里为真——因此**这一句现在是「当场改口」的样本而不是旧读数**。它的连带是三层一致的：
     `frontend/src/api/envelope.ts` 的 `Meta` 与 `rules/web.md` 那句「`meta` 只有四枚键」同步改，
     而钉住它的只有 `test_the_meta_interface_matches_the_backend_meta_universe` 那一发（按 AST 现量
     后端发射点，不按常量），所以新加一枚游标键时**类型侧不补就红，补了不改文档不红**——
     那正是这句要写在这里的原因。**三枚游标键不许合并成一个通用封装**，方向与序标键名都不同。
     **本条曾写作「`meta` 只有 `page_size` 与 …」，那句从写下那天起就没被代码兑现过**：
     `page_size` 是**入参**（收它的列表端点在 `src/kb/api/` 下按 `page_size: Annotated` 现量，
     不写枚数——它是唯一一个随每枚新列表端点自增的计数），后端**从不回显**它，也从不调 `total`——判据
     `grep -rnE '"page_size":' src/` 与 `grep -rnE '"total"' src/` 现量各 0，
     `git log --oneline -S '"page_size":'` 全仓零命中（不是「删掉了」而是「没写过」）。
     那句假话顺着「活文档 → 替身应答 → TS 类型」长成了三层一致，只有对着运行时读才看得出来，
     故现已由 `tests/test_frontend_stub_contract.py` 的
     `test_the_backend_emits_neither_page_size_nor_total` 与
     `test_the_meta_interface_matches_the_backend_meta_universe` 钉成断言。
     **界面因此不许显示「共 N 条」，也不许回显「每页 N 条」。**
  3. **`has_more` 由多取一行判**（`limit(page_size + 1)`，截断交在 Python 侧），不数第二遍库。
     这与规矩 12「不信 rowcount」同族：第二遍读会与第一遍看到不同的库。
  4. **三向越界各走各的**：等值坐标（`kb_id`）越界 ⇒ 空页且**不触库**；游标上溢 ⇒ **夹取**到
     `BIGINT_SIGNED_MAX` 谓词照发；游标下溢 ⇒ 谓词照发、自然空页（「翻过头」如实回空，回首页才是
     撒谎）。合并成「一律夹取」会把等值坐标的垃圾读成一个合法坐标（夹到上界去匹配那一行）。
  5. **软删谓词是 `deleted_at.is_(None)`，不是 `is_(False)`**：MySQL 拿 `IS 0` 与可空时间戳比
     **恒不成立** ⇒ 「SQLite 全绿、真库永远空列表」的假绿族。这是规矩 13 的同族，正对照格两档都有
     （`tests/test_api_documents_list.py` 与 `..._mysql.py`）。
  6. **页大小上界由 pydantic 报 422，不夹取**：夹取会让 `has_more` 与 `next_before_id` 跟着实际条数走，
     客户端按上界记账、按上界的一半收到，**游标推进的步长就成了两套数**。
