---
paths:
  - "tests/factories.py"
  - "tests/test_db_acl.py"
---
# acl · 第 01 片（自动分片，内容逐字搬自 `acl.md`）

> 母文件 `acl.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


# ACL 物化的跨层规矩

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。
### ACL 判定只有一处（口径与范围）

权限判定逻辑只允许存在于 `src/kb/services/acl`，检索、问答、后台一律调用它，
不得各自实现过滤条件。曾出现的风险是同一套权限在多处拼装 filter 表达式，改动漏掉一处即
造成越权可见。检索结果必须严格过滤，无「管理员调试绕过」路径进生产。
- 这段沿革与逐格读数在 `docs/progress/rules-readings/acl.md`「沿革：那句里原本列着的「机器人入口」随三家 IM 作废摘掉」一节（2026-12-20 外迁）。

权限来源是**本项目自己维护的自建组织树**（`user` / `department` / `department_closure` /
`department_membership`）+ 导入时打的标签，而不是第三方文档平台的文档级权限。
2026-12-15 之前这里写的是「**企业微信通讯录**同步下来的组织树」，裁定把来源换掉了一次；
**换来源不换结论**：外部文档导入仍在范围外，但依据改成「外部平台的 ACL 没有通路映射进自建名册」，
不再是「三家均不提供企业内全量文档 ACL」。

**2026-12-16 步 C' 起组织那半有了生产者，标签那半没有**——两半的坏法不同，别一并写成「都通了」：
- 组织那半：四张表各有且仅有一个生产写者，全住在 `services/roster/`
  （`users.py:_insert_user` 写 `user`；`departments.py:create_department` 写 `department`；
  `departments.py:_write_closure` 两处写 `department_closure`；
  `memberships.py:_apply_edges` 经 **Core `insert()`** 写 `department_membership`）。
  `user.password_hash` 的第一个写者是 `POST /v1/users`（步 B' 只加了列与读者，没人能填它）。
  - 这段沿革与逐格读数在 `docs/progress/rules-readings/acl.md`「沿革：2026-12-15 之前四张表「零生产写者、四处读」的形状」一节（2026-12-20 外迁）。
  **但「有了写者」不等于「有了可信身份」**：登录只兑现「进来的 id 是谁」，
  而 C' 那一刻第一个能登录的账号仍要有人先建——`super_admin` 建不出来（见下「冷启动」那条在册），
  所以规矩 19 注册期那道闸的唯一兑现方当时仍是步 D'。
  - 这段沿革与逐格读数在 `docs/progress/rules-readings/acl.md`「沿革：C’ 那一刻 super_admin 建不出来与 D’ 兑现那枚兑现方」一节（2026-12-20 外迁）。
- 标签那半：`label` 与 `label_assignment` **仍然**零 ORM 写者——`Label(` 与 `LabelAssignment(`
  在 `src/` 里只出现在类声明处，构造点只在 `tests/factories.py` 与 `tests/test_db_acl.py`。
  所以「导入时打的标签」这一半不是「IM 撤了才悬空」，它**从来没有过写端**；
  步 C' 拟做的是七枚名册端点，标签写端不在其中（在册未落，
  与 `label` 主体那条通路同批，见下一节的「本轮仍没有的」）。

判据（口径是「ORM 构造点」，所以先滤掉类声明、注释、`Mapped[...]` 与外键行）：

```bash
for s in "User(" "Department(" "DepartmentClosure(" "DepartmentMembership(" "Label(" "LabelAssignment("; do
  echo "$s $(grep -rn -- "$s" src/ | grep -v 'class \|Mapped\[\|ForeignKey\|#' | wc -l | tr -d ' ')"
done
grep -rn "insert(" src/ | grep -icE "user|depart|label"   # 绕开构造器的批量写那一族
```
- 这段沿革与逐格读数在 `docs/progress/rules-readings/acl.md`「2026-12-15 ORM 构造点判据读数（六行全 0）」一节（2026-12-20 外迁）。
- **2026-12-16 步 C' 复跑**：`User( 1`、`Department( 1`、`DepartmentClosure( 2`、
  `DepartmentMembership( 0`、`Label( 0`、`LabelAssignment( 0`，`insert(` 兜查 **1**。
  **`DepartmentMembership` 那一行仍报 0，而那张表今天有写者**——写它的语句是 Core 侧
  `insert(DepartmentMembership).values(...)`（`memberships.py:_apply_edges`），不是 ORM 构造器。
  这条量具因此**结构上看不见 Core 侧 INSERT**，只看构造器；两个数必须一起读，
  单读六行会把「归属边没人写」判成事实。**这是本仓第二条「量具按形状漏内容」的读数**
  （第一条是台账 A'-3f 那三把正则）。
- 复跑时逐条点名命中在哪个函数，别只报数——`DepartmentClosure(` 那个 2 是同一函数里的
  自重行与祖先行，读成「两处写者」就是错的。
