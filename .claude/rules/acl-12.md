---
paths:
  - "src/kb/api/audit.py"
  - "tests/test_api_acl.py"
  - "tests/test_api_audit.py"
  - "tests/roster_support.py"
  - "src/kb/db/models/enums.py"
  - "tests/test_roster_users.py"
  - "tests/test_acl_role_gates.py"
  - "src/kb/services/acl/guards.py"
  - "src/kb/services/audit/reads.py"
---
# acl · 第 12 片（自动分片，内容逐字搬自 `acl.md`）

> 母文件 `acl.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


### 第六枚角色闸与审计账的读端（2026-12-20 P8 第二轮 格 4-A / 格 5-A：`services/acl/guards.py` + `services/audit/` + `api/audit.py`）

> **本节是回填件的一半。** 格 4-A 交付当天（`e77a524`）只改了 `guards.py` 与测试，
> 而台账那句「口径 canonical 在 `.claude/rules/acl.md`」在写下时**为假**——本文件当时没有这一节。
> 它于 2026-12-20 格 5-A 收口时补上，逐条判据是同一天在终树重跑的读数（不是抄 `e77a524` 的提交信息）。
- **全仓第一枚不为管理面的闸**：`require_audit_reader` 放行的是「看得着证据」而不是「改得动东西」。
  前五枚（`require_grant_admin` / `require_kb_admin` 等）都服务管理面，共同的失效形状是「放行集太宽 ⇒
  越权改数据」；这一枚的失效形状是「放行集太宽 ⇒ **把别人的操作历史交给不该看的人**」，
  两者不是同一件事，因此**不复用 `_ADMIN_ROLES`，也不把它扩宽**。
- **放行集 `_AUDIT_READER_ROLES = {auditor, super_admin}` 与 `_ADMIN_ROLES = {kb_admin, super_admin}`
  互不包含**，交集恰为 `super_admin` 一枚。后果要两侧都念：`kb_admin` **读不到审计账**
  （管知识库不等于管证据），`auditor` **改不动任何东西**（看证据不等于有权）。
  把两集合并成一枚「管理员」是本项目最容易被顺手做出的越权面，所以字面值有独立锚
  （`tests/test_acl_role_gates.py` 里那条按常量说话的字面值锚含交集那一格）。
  上一条「共用要显式」的另一半在这里同样成立：**不共用同样是显式的**，改哪一侧都要过 review。
- **`auditor` 这一档从此第一次改变任何判定**：交付前现量 `grep -rn "AUDITOR" src/kb/` 只命中
  `db/models/enums.py` 那一行声明——它自落形起在枚举里躺了十几轮而从没进过任何判据。
  连带一句诚实话：本枚闸上线**没有给系统增加新角色**，只是让一个早已存在的取值开始有语义。
- **话术逐字 `该用户无权查看审计记录`，且不新增 `detail.reason` 词汇**：失败词表守恒由 AST 锚钉住
  （detail 构造点恰一处、reason 恰三词），所以「加一枚闸」在结构上不许顺手长出第四种失败词。
  它与身份层那句「用户不存在或不属于当前租户」**仍然分开**——同上一条「你是不是本租户的人」
  与「你够不够格」是两件事；三种闸内下场共用这一句的分工不变。
- **闸调在服务层第一句**（`services/audit/reads.py` 两支读端各一枚），早于空页早退、早于任何一次读。
  因此承重的用例**不是**「够格的人读得到」而是
  `tests/test_api_audit.py::test_an_insufficient_role_never_reads_the_audit_table`：
  三档不够格的角色打两枚端点各 403，**且审计表一次都没被读**（量具是 `before_cursor_execute` 事件，
  caplog 在本仓恒空）。「忘接线」在这条通路上报 200 而不是 403、零痕迹，这就是它必须住在服务层的原因。
- **取样表要按闸 keyed**：`tests/test_acl_role_gates.py::INSUFFICIENT_ROLE_SAMPLE` 把「哪一档算不够格」
  从写死 `auditor` 改成按闸名取样（`audit_reader` 换 `kb_admin`）。不这么做的话新闸会拿旧闸的
  「不够格样本」过关——而那个样本恰好就是新闸放行的人，断言恒绿。
- **判据按调用式扫，别按裸名扫**（同一课第四次犯）：
  `grep -rnE "require_audit_reader\(" src/ --include="*.py"` → **3**（1 处 def + 2 处调用），
  而裸名扫 `grep -rn "require_audit_reader" src/` → **9**，多出的六处是 `__all__` 与三处散文——
  其中一枚就在 `api/audit.py` 解释「端点侧不写角色闸」的那段话里，
  于是「端点侧漏接线」这条判据用裸名扫会**读到 1 而以为已经接上了**。
  同族先例：`password_length_issue`、`run_tool_attempt`、`services.audit`（格 4-B §4）。
- **本枚不改名册写端，也不新增角色**：`auditor` 早就在名册种子与写端用例里（`tests/roster_support.py`
  的世界给每档角色各一枚人，`tests/test_roster_users.py` 有把某人改成 `auditor` 的用例），
  缺的从来不是「能不能把一个人设成 auditor」，而是「这一档到底意味着什么」。
  一条被本枚**兑现而不是新造**的旧说法：`tests/test_api_acl.py` 里那句
  「`auditor` 的既有语义是读审计，从没承诺过读授权账面」在交付前是**对未来的假设**——
  当时没有任何一支读端用它做过判定，这句话没有兑现方。今天它有了一枚，
  而那句「从没承诺过读授权账面」仍为真（`require_grant_admin` 的放行集不含它）。
- **仍未收口**：`auditor` 今天只有「能读审计」这一格语义，**没有任何界面把它显示成一种身份**，
  也没有「谁是 auditor」的清单端点（要查得人肉读名册）；名册侧没有为「升为 auditor」写过
  与审计读端联动的用例（两族各自测过，跨族的往返没有）；真 MySQL 上 `user.role` 脏值折空串
  那一支与既有五枚同一限定（规矩 11 的方言差），仍未量。
