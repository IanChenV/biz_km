---
paths:
  - "src/kb/api/acl.py"
  - "src/kb/api/fields.py"
  - "src/kb/processes/bootstrap.py"
  - "src/kb/services/acl/grants.py"
  - "tests/test_job_chain_closed.py"
  - "src/kb/services/roster/users.py"
  - "src/kb/services/ingest/intake.py"
---
# http-entry · 第 16 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **路径参数不带 `strict=True`，但双界照给**（`DocumentIdPath` / `GrantIdPath`）。
  2026-12-13 本机实测（fastapi 0.165.2）：把 `api/fields.py:RequestId`（带 `strict=True`，
  那是给 JSON / 表单里的整数用的）放到路径参数上，端点**恒不可用**——路径值永远是字符串，
  pydantic 直接 422「Input should be a valid integer（input_type 'str'，input `'7'`）」，
  红话看着像客户端写错了。另写一个不带 strict 的注解，**同一对边界、同一个理由、不同的标记**：
  下界 `gt=0` 挡服务层的 422，上界 `le=BIGINT_SIGNED_MAX` 挡「`2**70` 在 SQLite 绑定参数期抛
  `OverflowError` → 用户侧 500」那条既有实测。真 MySQL 上越界是哪种下场仍未验（同上面步 E 那条）。
  **2026-12-13 步 Q 收尾时 `guards.positive_id` 也补了同一条上界**，于是这件事两侧都有——与下面那条
  「`everyone` 只在服务层判」不矛盾，别看成一处漏改：上界是**形状**（哪一层先看到越界值就该由谁挡，
  绕开端点的调用方根本没有 pydantic 那道），`everyone` 是**业务语义**（判据只许有一份）。
  两侧各钉一条用例：`test_path_coordinates_are_422_not_500` 打端点（`2**70` 那一档），
  `test_an_out_of_range_id_is_422_at_the_service_layer_too` 直调 `add_grant`。
- **`everyone` 走 pydantic 放行、走服务层 422**，别把它挡在请求形状里。它是合法枚举值，
  FastAPI 按取值校验会放过；把「`everyone` 不该走 grant」再写进 pydantic 就有**两份判据**，
  而**不走 pydantic 的那条通路始终存在**（2026-12-15 之前这里点名「P7 通讯录回调」，
  回调一族已随三家 IM 作废；今天的候选是尚未落地的步 C' 名册写端、步 D' 的
  `processes/bootstrap.py`，以及绕过 `ActorDep` 直调服务层的运维脚本——仓内**没有** `scripts/`
  目录，`ls -d scripts` 退 1，所以最后那一支今天只是口头在册。
  **2026-12-16 步 C' 落地后从候选里划掉名册那一枚**：名册七枚端点自己带全套 `Body` / `Query` 标注，
  它是「过 pydantic 的一方」而不是绕过它的一方，剩下的候选是步 D' 的 CLI 与运维脚本）。同理 `principal_id` 的 `strict=True` 是承重的
  （JSON 里的 `true` 宽松模式静默变 `1`），**与上一条的枚举刻意相反**——一个是形状，一个是语义。
- **四种 `result` 全 200，`absent` 不是 404**。幂等是这里的主要用途：一次网络重试、一个跑第二遍的
  收权脚本、~~一次重放的名册变更~~（2026-12-15 之前这里写的是「一次回调重放」，回调一族已作废，
  而幂等要挡的形状没变。**但换进去的那半句是错的，2026-12-16 步 C' 落地后当场否证**：
  名册变更根本不产 grant——`services/roster/users.py` 被一枚 AST 闸禁止 import
  `add_grant` / `revoke_grant`（判据与三枚禁用集的差别见 `.claude/rules/acl.md`「名册写端不派发」）。
  第三个例子换回它本来该说的形状：**同一发授权请求被重放**，那是本端点幂等真正服务的对象），
  都不该逼调用方接一个错误分支。404 只留给「这个坐标根本不属于你」，
  即 `document_id` 那一级；`grant_id` 属于另一篇文档也按 `absent` 处理（谓词带 `document_id`），
  否则端点就成了跨文档的 id 探测口。`conflict`（409）从「已定义但尚未对外」那表**搬进**可达表，
  唯一产点是 GET 的脏 `principal_type`。

**门禁扩了一格，扩的是「带路径参数的端点怎么真打一发」**：`_Call` 加
`path_args: Callable[[_Live], Mapping[str, object]] | None`，`_send` 按 `{...}` 段
`str.format` 替换后再发——**不引入第二套路由解析**（键名格式已由前提 8 核实：`_route_key` 就是
`f"{method} {route.path}"`，路径参数逐字带花括号进键名，文档小节标题同步）。
`path_args` 是**可调用**而不是常量：`document_id` 得从 `_Live` 里拿（同一份活数据供 GET→POST→DELETE
闭环），而门禁只允许一处真值来源。三条 `_CALLS` 的键集对拍仍与运行时路由树同集——漏补是红不是静默跳过。

**另一处门禁改动不在本文件射程内但必须在这里点名，因为它改了根集的形状**：
`tests/test_job_chain_closed.py` 的 `_ENTRY_FILES` 从此有两类根——直接排点的服务文件
（`services/ingest/intake.py`，拓扑闭包那条要拿它当种子）与**框架调用的端点文件**
（`api/acl.py`，它自己不排 job，排点在它调的 `services/acl/grants.py` 里）。落在端点而不是服务层
是有意的：落服务层等于宣布「这两个函数有人调」不需要证。已按变异复验（2026-12-13）：把
`create_document_grant` 里那一行 `add_grant(...)` 断开，`test_no_enqueue_site_hangs_off_the_call_graph`
红并点名 `services/acl/grants.py:add_grant`，复原后 12 passed。派发调用点那张清单也从两格改成
四格三文件——它是按 AST 数 `(文件, 函数)` 的，不改会红。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/http-entry.md`「步 Q 的真栈用例已跑绿、首跑炸出三处与反证（2026-12-14 步 S）」一节（2026-12-20 外迁）。
不主张：`document_acl` 投影的行数（只断那一支主体在不在）、撤销后索引残留的**上界**
（只断「下一次读读不到」，不主张第几毫秒）、`absent` 档（真 InnoDB 上仍未落）、
`dept_admin`、标签主体通路、并发族整族。
