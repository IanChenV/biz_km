"""审计日志的读端：把 `audit_log` 里已经躺着两族的账读回给管理面。

2026-12-20 之前本包不存在，不是因为没人写审计——`audit_log` 自 `0001_initial` 起有表有形，
写者两族（登录/登出、agent 工具轨迹），而 `src/` 里**一条读回来的语句都没有**。
「有审计」与「审计可查」差的就是这一层，路线图阶段 2 第 6 项要补的是它。

为什么不并进既有的包：`services/auth/audit.py` 与 `services/agent/ledger.py` 是两族**写者**，
各自知道自己那几列该填什么；把它们共用的那一列（`request_id`）的读法塞进任意一族，
就是让另一族来迁就一个不属于它的模块名，而第三族（探针、运维脚本直调）根本不 import 它们。
也不是 `services/acl/`：那里住的是**权限判定**（规矩 2），审计行是判定留下的**账**，
本包读账而不再判一次权限——它调 `acl.guards.require_audit_reader`，不复制它的放行集。

三条边界：

- **只读，零提交。** 本包出现 `session.commit()` 会当场红在
  `tests/test_app.py:test_the_commit_sites_are_exactly_the_four_adjudicated_ones`——
  它按 `_SRC_ROOT.rglob("*.py")` 逐文件比对一张配额表，**新文件不在表里就是 0**
  （规矩 5 的三张配额表同一族）。这是本格唯一一处「既有闸自动覆盖新代码」的形状。
  同一条纪律在 `tests/test_api_audit.py` 里按文件再说一次是**补射程而不是补漏**：
  全局那道按目录扫、红话只说「哪个文件超了」，这一发钉的是「端点与本包两处都不出现
  `commit` / `begin` / `rollback` 三种调用」——qa 那一族的
  `test_the_read_path_opens_no_commit_anywhere_it_touches` 就是这个集合，形状照抄。
  **按 AST 数节点，不按子串**：本包的注释里成段写着被数的那几个词。
- **不开第二个写者。** `AuditLog(...)` 的构造点全仓仍只许在两族写者原地；本包只 `select`。
  审计表没有 `updated_at`、没有软删列（`db/models/audit.py` 模块头三条），
  任何「读端顺手补一列」的冲动在这张表上都是漏洞形状，不是便利。
- **闸在服务层，不在端点。** 失效形状与理由 canonical 在 `.claude/rules/acl.md`
  「角色闸住服务层，不住端点」那一节，本包的 `reads.py` 口径一是它在第六枚闸上的兑现。

今天没有的格子，逐格给归属（别读成已做）：**按时间范围查**（那才用得上
`ix_audit_log_tenant_created_at`，未交付，且它要先回答「naive UTC 串在两方言上怎么比」）、
**导出**、**保留期清理**（按模型模块头归运维层）、**跨面跳到某次问答**（缺的是读端不是列：
自 `0009_qa_message_request_id` 起 `qa_message.request_id` 有列有索引、一次问答的两行都盖它，
所以按一枚请求 id **能**从本表落到那一次问答的消息行；仍无列的是 `qa_session` 那一侧，
故「按请求 id 找到会话」今天 JOIN 不出来。两侧不许并成一句「都没有这一列」——`docs/api.md`
「关联 id」一节记的是现量）。
"""

from .reads import (
    AuditPage,
    AuditRow,
    AuditTrailPage,
    list_audit_log,
    read_request_trail,
)

__all__ = [
    "AuditPage",
    "AuditRow",
    "AuditTrailPage",
    "list_audit_log",
    "read_request_trail",
]
