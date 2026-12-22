---
paths:
  - "tests/test_app.py"
  - "src/kb/api/audit.py"
  - "tests/test_api_docs.py"
  - "src/kb/api/qa_sessions.py"
  - "tests/test_api_qa_sessions.py"
  - "src/kb/services/audit/reads.py"
  - "src/kb/services/qanswer/reads.py"
  - "tests/test_api_qa_sessions_mysql.py"
---
# http-entry · 第 24 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **两枚游标不共用封装，且停不停只判 `has_more`**。会话是 `next_before_id`（DESC），消息是
  `next_after_ordinal`（ASC 但**序标键不是 id**，全序由 `uq_qa_message_session_ordinal` 保证）。
  契约与前一条「文档读端」那一节逐字相同：空页 ⇒ null，非空页 ⇒ 本页末项，**末页也给数**，
  所以 null 说的是「这一页一条都没有」而不是「后面没有更多」。`after_ordinal` 的下界是 `ge=0`
  而不是 `gt=0`（`ordinal` 从 0 起），照抄 `before_id` 那族会把第二页永远 422 掉且看着像正常边界校验。
  界面侧的后果在 `rules/web.md`「契约里挑出来的、界面最容易写歪的九格」里游标那一格。
- **排序键是 `qa_session.id` DESC，不是 `last_message_at`**。这一条否证了 `records.py:touch_qa_session`
  原句里那句「历史会话列表的排序键」（它从写下到 2026-12-18 没有读者，因此没有反例，本步是第一次有人
  拿它当排序键）——已就地收窄，列仍刷新，因为它是将来「活跃序」那一格的输入，停止刷新会让补做时的
  历史读数回不来。现存的后果如实写：一个很久以前开、今天还在用的会话会排在列表后面。
- **今天恒定的两格照样交，因为它们是账面事实而不是派生判断**。`is_closed` 恒 `false`（现量
  `grep -rn "is_closed" src/kb/`：唯一写点是 `records.py` 里 `open_qa_session` 的 `is_closed=False`，
  另有两处是读侧的列选择与写侧的 `is_(False)` 谓词，**零写者把它改成 true**）；`channel` 恒 `"web"`
  （`SessionChannel.ROBOT` 随三家 IM 入口作废，无生产者）。行里**没有 `message_count`**：那是聚合，
  逐行现算会把一次浏览变成 N 条 `COUNT`。所以界面不许显示「这一场有多少条」也不许显示「共 N 场会话」
  （两枚端点都不交 `total`）。
- **加一枚端点的连带必改那七件，本格的落点里有两件是「没有目标」**。已落四件：`docs/api.md` 两个
  `###` 小节、文首那句话改口、`tests/test_api_docs.py::_CALLS` 两发、`live` 夹具的 seed。
  **第 3 与第 6 件经现量没有对象**——`docs/api.md` 文末「本轮未交付」清单里从来没有「问答历史无读端」
  那一行（那句从未写过，因此不是「改口」而是无处落），别为了让清单好看而先写一行再划掉它。
  第 7 件（两张错误码表不互顶）本格**零新码**：复用 `not_found` / `validation_error`，其中
  `not_found` 那一行同步过，且同步时第一次改口只核了 HTTP 可达性、没读 `_require_own_session` 的
  docstring，第二次才定稿为「枚数是四、成员不是原来写的那四个」。
- **零新提交点，且新文件不在配额表里正是想要的行为**。`tests/test_app.py::_COMMIT_QUOTA` 按
  `.get(relative, 0)` 取值，`api/qa_sessions.py` 与 `services/qanswer/reads.py` 都不在表内因此配额恒 0；
  谁把 `.commit()` 加进这两份文件，那发闸当场红。**别给它们补表项**（补表项=批准，读端不需要批准）。
- **状态：替身级 + 真 MySQL 两档已跑**。`tests/test_api_qa_sessions.py` 现量 **50 passed**
  （36 发函数经参数化展开）；`tests/test_api_qa_sessions_mysql.py` 现量 **16 passed**（2026-12-18，
  主栈 `kb_p7r3`，`alembic_version` = head）。逐格读数与被它否证的两句原话在
  `docs/progress/p8-round1.md`「问答历史读端的真 MySQL 读数」一节。未收口且已在注释点名：
  活跃序 + 「时间 + id」复合游标、「跳到最新」的反向消息游标、`message_count` 聚合、`feedback` 零写者、
  JSON 列脏值不修不报警。**「同一组用户动作」那句已失效**——这一档不需要 `make bootstrap` 也不需要
  新建库，它跑在既有 scratch 库上；仍欠的是**真浏览器**与**真进程栈**那两档，不是这一档。
- **真库那一档新增一条跨模块的库侧事实**：`information_schema.columns.column_default` 回 NULL
  **不等于**「这列没有默认值」。NOT NULL 的 ENUM 列即使 DDL 里没有 DEFAULT 子句，也有**隐式默认 =
  成员表第一个**，且 `STRICT_TRANS_TABLES` 下省略它**不退 1364、零 warning**（`role` → `'user'`、
  `channel` → `'web'`，序号都是 1）。撞 1364 的是同表里非 ENUM 的那些列（`tenant_id` / `ordinal` /
  0004 那枚 `degraded_codes`）。后果按通路分：写方没填与写方填了首档在库里**同形**，
  所以「ORM 显式给值」是唯一的**意图**来源而不是防线——库不拦这一格。
### 审计账的 HTTP 读端（2026-12-20 P8 第二轮 格 5-A：`api/audit.py`）

两枚只读端点：`GET /v1/audit`（租户内列账，降序）与 `GET /v1/audit/requests/{request_id}`
（一次请求的轨迹，升序）。`audit_log` 自迁移 `0001_initial` 就有、写者两族（登录那一族
`record_auth_event` 与工具轨迹那一族 `record_tool_traces`），而 HTTP 面此前**一条读端都没有**——
「有审计」与「审计可查」差的就是本文件这一节。服务层口径（排序键、空页成因、越界分治、
`detail` 不重做脱敏）canonical 在 `services/audit/reads.py` 模块头与 `rules/acl.md`「第六枚角色闸」，
本节只收跨层、写错会静默出错的那几件。
