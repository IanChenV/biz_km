---
paths:
  - "src/kb/api/acl.py"
  - "src/kb/services/acl/grants.py"
  - "tests/test_job_chain_closed.py"
  - "tests/test_acl_layer_boundaries.py"
---
# acl · 第 10 片（自动分片，内容逐字搬自 `acl.md`）

> 母文件 `acl.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **`grants` 不在本包 re-export 清单里，不是漏写**：它顶层 import `kb.workers.dispatch`，而
  `dispatch` 顶层 import 本包。挂进 `__init__` 的下场**按插入位置分两种**（2026-12-13 各复现一次，
  改回后两条 import 通路各退 0）：按字母序插 → 装应用期 `ImportError: cannot import name
  'AclTrigger' from partially initialized module 'kb.services.acl'`；追加到文件末尾 →
  `import kb.main` **仍然绿的**，只有先 import `kb.workers.dispatch` 的通路报 `dispatch_acl_change`
  同名错误——「这次改动坏没坏」变成取决于测试收集先后。钉它的是
  `tests/test_acl_layer_boundaries.py::test_the_acl_package_does_not_reexport_the_grants_module`
  （按 AST 折算绝对名，两种插法都拦：前者红在收集期，后者红在断言）。用 `grants` 一律走全路径。
- **两条写入点 AST 闸**（`tests/test_acl_layer_boundaries.py`，步 Q 加第二条）：`DocumentAcl` 的
  构造点只许在 `materialize.py`（扫 `services/acl`），`AclGrant` 的构造点全仓只许一个且在
  `grants.py`（**扫 `src/kb` 全体**——两条挡的是相反方向的漏水：投影怕的是本层再冒写者，
  真相怕的是有人绕过本层直改，那种代码天然长在别处）。探测器**解析绑定而不是匹配字面量**：
  第一版按 `"AclGrant"` 子串判，`from kb.db.models import AclGrant as _AG` 之后 `_AG(...)` 绕得过去
  而门禁仍绿（2026-12-13 实测报 passed），现已连同三种绕法固化成用例（别名 import、文件内再赋值、
  全限定属性），并断 `select(...)` / `session.get(...)` 不算写入点。同一轮里 `tests/test_job_chain_closed.py`
  跟着改了两处口径：派发调用点清单两格→四处，以及 `_ENTRY_FILES` 新增 `api/acl.py` 作为**端点型根**
  （它自己不排 job，排点在被它调的 `grants.py` 里）——根落在端点而不是服务层，才会让「端点断开与派发
  之间那一行」变红。这条已按变异复验（断 `add_grant(...)` 那一行 → `test_no_enqueue_site_hangs_off_the_call_graph`
  点名 `services/acl/grants.py:add_grant`，复原 12 passed）。
