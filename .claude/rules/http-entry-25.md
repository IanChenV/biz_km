---
paths:
  - "tests/test_api_audit.py"
  - "frontend/src/api/envelope.ts"
  - "tests/test_api_qa_sessions.py"
  - "tests/test_frontend_stub_contract.py"
---
# http-entry · 第 25 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **它是第一枚设角色闸的「非管理面」读端，也因此否证了本节此前那条口径**。
  「文档读端一族」那条「读端与写端的角色闸刻意不对称」立的规矩是**读端不设角色闸，只到租户边界**
  （理由：排队的人正是普通上传者，
  给读端加管理员闸等于让最需要那句话的人拿不到它），且明写「**与三枚授权端点刻意相反**」。
  审计这一族是那条规矩的**第一个反例**，而且反得对：它读的是**别人的**操作历史，
  租户边界在这里挡不住「同租户里一个 `member` 看老板做了什么」这种损害。
  所以那句「读端不设角色闸」从今天起要读成「**读自己那一份的**端点不设闸」——
  别把它当成「所有 GET 都不设闸」拿去否证新闸，也别反过来把问答历史升出一道闸。
  两枚闸的分别由用例钉住：`tests/test_api_audit.py::test_an_insufficient_role_never_reads_the_audit_table`
  （不该读的连表都不碰）与
  `tests/test_api_qa_sessions.py::test_the_same_coordinate_gives_two_roles_the_byte_identical_answer`
  （同一坐标、两种角色、逐字相同的响应——那才是「不设闸」的样子）。
- **角色闸不在本层**：`require_audit_reader` 调在 `reads.py` 两支读端的第一句，端点侧
  按调用式扫**零命中**。这是上一条「闸住服务层」的又一次兑现，也是本模块 docstring 第五条说的
  「这一格的风险是反向的」——端点作者若以为「反正服务层会挡」而自拼一次 select，
  漏闸报 200 而不是 403 且零痕迹，所以承重用例长的那样而不是这样。
- **规矩 11 那一族在本面不可达**，理由是 `audit_log` **没有 ENUM 列**：
  脏值、空串折叠、`cast(..., String())`、deferred 后 setattr 搬炸点，这一族四件事在这里都没有载体。
  但同一条「不许整实体读」在这里换了理由成立——窄列是因为 `detail` 是 JSON 列且**读不出要交 `null`**，
  不是因为枚举方言。**别把「本表无 ENUM」抄成「审计面不需要窄读」**，那两个理由是两件事。
- **`meta` 键全集没变**（五枚），两枚端点各只发其中两枚（`has_more` + `next_before_id` /
  `next_after_id`）。因此 `frontend/src/api/envelope.ts` 一字不改，
  而这条「不改」由 `tests/test_frontend_stub_contract.py::test_the_meta_interface_matches_the_backend_meta_universe`
  反向守着：**新加一枚游标键必须同时改前端类型**，那发闸按 AST 现量后端发射点，不按常量。
  两枚端点的**方向刻意相反**（列表 DESC、轨迹 ASC），与前一条「问答历史读端一族」同一条理由，
  别顺手统一。
- **`created_at` 不是时间序**，且这是对外承诺不是内部注脚：排序键 = 游标键 = `id`，
  而 `id` 序在并发写下是「拿到自增值的次序」。后果写在 `docs/api.md` 与本模块 docstring——
  **界面文案不许说「按时间倒序」**。这一条在格 4-B 是实测（漏行反例 `[2,1,3]`），在 HTTP 面是用例
  （`tests/test_api_audit.py::test_the_page_is_in_id_order_even_when_time_says_otherwise`）。
- **三种越界走三条路，合并任一条都会把客户端笔误说成业务事实**：
  非整数游标 / `page_size < 1` ⇒ 裸 `ValueError` ⇒ 500（规矩 21，本面**刻意不糖**）；
  整数游标越界 ⇒ `_clamp_cursor` **夹取**后照发谓词；等值过滤坐标 `actor_id` 越界**或非整数** ⇒
  空页且**不触库**。而 `request_id` 的「全是空白」在 HTTP 面被 `pattern=r"\S"` 提前挡成 422——
  不挡就撞上上面那条裸 `ValueError`。这一族与「文档读端一族」第四条（三向越界各走各的）同形，
  差别只在**第一条经 HTTP 到不了**：pydantic 的 `int` 转换先把它挡成 422，
  那条裸 `ValueError` ⇒ 500 是**留给直调服务层的人**的下场（与「问答历史读端一族」第四条同一分工——
  「服务层那几枚 `ValueError` 走不到 HTTP」）。真从 HTTP 打出 500 只有两种可能：
  有人绕开 pydantic 加了个不做形状判定的入口，或 `AuditRow` 造出了 `None` 的 `created_at`
  （`_audit_row` 无条件 `.isoformat()`）——**后者是刻意不留兜底**，那种行意味着写者坏了，
  沉默渲染成空串比 500 更难查（规矩 10）。
- **串坐标不 strip、不做长度早退**：前导空白原值进谓词 ⇒ 200 空页，而不是 422。
  这不是漏挡而是 `reads.py` 口径五那条纪律（判空白用 strip、进谓词用原值）的对外后果，
  用例把它钉成 200 而不是 422（`test_a_coordinate_with_leading_space_is_matched_verbatim`），
  因为 strip 会**改写真正进谓词的值**——那是两个真值来源。
- **空轨迹是 200 + `[]`，本面没有 404 也没有 409**：三种成因（这次请求走固定管线没产生账 /
  `request_id` 落成 NULL / 客户端编的 id）在库里不可区分，报 404 等于让界面说一句假话。
  与「作业进度读端」那一节把四种读不到的下场并成同一句 404 是**同一条不可枚举性、不同一档答案**——
  那边有坐标可判存在性，这边没有。**别为了"更像 REST"给这两枚端点补 404**。
