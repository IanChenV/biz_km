"""运维出口的读端：把八张表里已经躺着的账读成一次五区快照。

2026-12-20 之前本包不存在，不是因为没人记账——`ingest_job` / `qa_message` / `audit_log` 三张表
自 `0001_initial` 起就在写行，而 `src/` 里**一条把它们聚合起来的语句都没有**（现量
`grep -rn "group_by" src/kb --include="*.py"` 在本格交付前为 0）。
「有账」与「看得见账」差的就是这一层，路线图阶段 3 第 9 项要补的是它。

为什么单开一包而不是并进 `services/audit/`：那一包读的是**一次请求的留痕**（分页、游标、按
`request_id` 聚成轨迹），本包读的是**一段时间的总体**（聚合、不分页、无游标）。两者的形状相反——
审计那一族刻意不做聚合，因为「把 action 数一遍」会替读者决定哪个 action 重要；而运维出口正是要
数一遍。共用一包的结果是任一侧的口径都要给另一侧让路，而让路的方向看不出来。
也不是 `services/acl/`：那里住的是**权限判定**（规矩 2），本包调 `acl.guards.require_ops_reader`
而不复制它的放行集。

三条边界（与 `services/audit/__init__.py` 同形，各有一条自己的兑现方）：

- **只读，零提交。** 本包出现 `session.commit()` 会当场红在
  `tests/test_app.py:test_the_commit_sites_are_exactly_the_four_adjudicated_ones`——
  它按 `_SRC_ROOT.rglob("*.py")` 逐文件比对一张配额表，**新文件不在表里就是 0**。
  这是本格唯一一处「既有闸自动覆盖新代码」的形状，别往配额表加键。
- **不写任何一张被读的表。** 八张表各有既存写者（作业链、问答落库、审计两族、会话），
  本包一条 UPDATE / INSERT 都不发。特别是 `stale_running` 那一格：它读的就是「该被回收的行」，
  而回收是 `workers/settle.reclaim_stale` 的活——读端顺手改状态会把一次查看变成一次干预。
- **闸在服务层，不在端点。** 失效形状与理由 canonical 在 `.claude/rules/acl.md`
  「角色闸住服务层，不住端点」那一节，本包 `reads.py` 口径一是它在第七枚闸上的兑现。

今天没有的格子，逐格给归属（别读成已做）：**Prometheus 文本出口**（统一信封是规矩 20，
而未认证的聚合数撞规矩 2——真要它得先裁「谁能在不登录的情况下读到队列长度」）、**告警**
（路线图本项明写「不做告警，先把数出来」）、**跨进程熔断视图**（`CircuitBreaker` 是进程内的，
HTTP 进程装配的是它自己那一份而非全局那一份，见 `reads.py` 第⑤区）、**按小时的时序曲线**、
**保留期与清理**、
**看板导出**（无图表库，也不打算为一个页面引入一枚）。
"""

from .reads import (
    DEFAULT_OPS_WINDOW_HOURS,
    MAX_OPS_LATENCY_ROWS,
    MAX_OPS_WINDOW_HOURS,
    ActivityZone,
    AnswerZone,
    ContentZone,
    OpsSnapshot,
    QueueZone,
    Tally,
    UpstreamZone,
    read_ops_snapshot,
)

__all__ = [
    "DEFAULT_OPS_WINDOW_HOURS",
    "MAX_OPS_LATENCY_ROWS",
    "MAX_OPS_WINDOW_HOURS",
    "ActivityZone",
    "AnswerZone",
    "ContentZone",
    "OpsSnapshot",
    "QueueZone",
    "Tally",
    "UpstreamZone",
    "read_ops_snapshot",
]
