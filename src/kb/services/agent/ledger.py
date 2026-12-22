"""`ToolTrace → audit_log` 行：本轮给这张表的第一个生产者。

`audit_log` 此前**全仓零写入点**（唯一的构造出现在 `tests/test_db_ops.py` 的断言里），所以
这三列的语义是本轮定的而不是沿用来的：

- `action` = 常量 `"agent_tool_call"`。它进的是 `String(64)` 并且**建了索引**
  （`ix_audit_log_action`），所以它是一个查询维度，不是自由文本——将来加第二种工具动作
  （`agent_tool_rejected` 之类）要连带动看板与合规查询，本轮不预判。
- `target_type` = `"tool"`，`target_id` = 工具名。这一对是 `ix_audit_log_target` 的两列，
  合规查询「这个人用过哪些工具」正好走它。`target_id` **没有 FK**，这是那张表的第 2 条设计
  （被审计对象可能已不存在，带 FK 等于把证据一起删掉），所以工具被下线不会带走历史行。
- `detail` = `ToolTrace.as_detail()`：只有步序、`call_id`、ok、耗时、脱敏后的参数摘要、码。
  **没有报销金额、没有知识库正文、没有用户问题**——`summarize_arguments` 在轨迹构造那一刻
  就把过不了 `_is_safely_recordable` 那道白名单的串（判据是 `[A-Za-z0-9_-]{1,32}` 的 fullmatch，
  所以一句话、一个中文词、一段超长值都走这一支）遮成了 `<masked:N chars>`，这里不需要再判一次
  「这个能不能记」。这条脱敏不变式的位置是刻意的：**轨迹的构造点就是 sanitise 点**。

两个容易被写歪的落库事实：

1. **`created_at` 排不出轨迹序。** 它是 `server_default=func.now()`，而 `now()` 不带 fsp
   参数 ⇒ 默认值只有**秒**精度（CLAUDE.md 已实测）。一次问答串行跑三个工具落在同一秒是常态，
   照 `created_at` 读轨迹会得到随机序。唯一的定序依据是 `detail["step"]` 那个整数，
   所以它必须在 `as_detail()` 里在场——少这一个键，这张表就退化成「一堆工具调用，顺序未知」。
2. **`actor_id` 是一个 FK 而不是工号。** 列定义是 `BigInteger, FK("user.id"), ON DELETE SET NULL`，
   而 `tests/conftest.py` 的 `db_session` 开着 FK PRAGMA，所以塞一个字符串或外部 id 会当场
   `IntegrityError`。`ActorContext.actor_user_id` 构造期就要求正整数，且它是
   `principal_view.user_id` 的等值（口径 1），因此这里传下去的**必然是**一个真实 `user.id`——
   传不动的那种装配错误在 `ActorContext` 就红了，不留到 INSERT。

事务边界仍归调用方：**只 flush，不 commit**。flush 的意义是把「这行装不进列」从
「请求尾部」挪到「发出去之前」。commit 时点今天有且只有两个兑现者（`core/db.py` 的
`session_scope` 已在 P6 第一轮删掉，它当时零消费者）：HTTP 侧是
`core/db_sync.py:get_session`（正常返回前 commit），worker 侧是
`workers/loop.py:run_once`（每条 job 一处）。**2026-12-19 起本函数有 HTTP 侧那一个调用方**：
`api/chat.py` 在 `mode="agent"` 那一档调它，于是「commit 时点归调用方」不再是无主的契约——
接线那侧的裁决是**审计行随那次 `session.commit()` 一起提交，随 `_run_turn` 的回滚一起消失**，
也就是「一次落库失败的问答不留任何工具轨迹」。取舍的理由不变：留一份「答案没发出去而审计说
发出去了」的孤儿行，比留一份「查不到这次工具调用」更糟，因为前者让合规查询说假话。
钉它的是 `tests/test_api_agent.py` 那发「答案行 INSERT 失败」（它断 `audit_log` 归零，
不是断「有回滚调用」）；`tests/test_api_agent_mysql.py` 在真 InnoDB 上读到同一形状
——未提交的审计行在第二根连接上看不见。canonical 口径句在 `.claude/rules/agent.md`。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from kb.db.models.audit import AuditLog

from .reflow import trace_name

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .context import ActorContext
    from .outcome import ToolTrace

#: `audit_log.action` 的字面值。**改名等于清空看板的这个查询维度**，所以它是要进 CLAUDE.md 的
#: 对外形状，而不是一个内部常量名。长度由用例钉（`String(64)`，超了是 MySQL 1406 而不是报错）。
AUDIT_ACTION = "agent_tool_call"

#: `audit_log.target_type` 的字面值。与 `AUDIT_ACTION` 同一族理由。
AUDIT_TARGET_TYPE = "tool"


def record_tool_traces(actor: ActorContext, traces: Sequence[ToolTrace]) -> int:
    """把这一批轨迹写成审计行，返回写了几条。

    收**新到的那一段**而不是整个 `state.trace`：`tools` 节点每轮都要落一次，传全量会写出
    重复行（这张表没有去重键，`dedupe_key` 是 `ingest_job` 那边的东西）。调用点是
    `nodes.py`，它手里正好有本轮的 `CallOutcome` 列表——这个参数形状就是按它定的。

    返回条数而不是 `None`，是为了让调用方能把「审计落了几条」与「执行了几条」对上账
    （对不上说明有人在中间吞了轨迹）。空批次直接返回 0 且**不 flush**：为一个空的
    `add_all` 花一次往返，会让「这一轮模型没发工具调用」在数据库侧留下不必要的活动。

    `target_id` 再走一次 `reflow.trace_name`：那是唯一一份「什么算一个合法工具名」的判据
    （复用 `gate.NAME_PATTERN`），而 `ToolTrace.tool` 的类型只是 `str`。生产路径上进来的
    名字已经过一次这道闸（`_executed` / `_refused` 都调它），所以这一句对现网是幂等的；
    它挡的是**绕过 `reflow` 直接构造轨迹**的形状——那种行如果原样落库，超长的名字会在真库
    撞 1406，而报错发生在审计上而不是问答上，正是这张表最难查的一类故障。
    """
    if not traces:
        return 0
    actor.session.add_all(
        [
            AuditLog(
                tenant_id=actor.tenant_id,
                actor_id=actor.actor_user_id,
                request_id=actor.request_id,
                action=AUDIT_ACTION,
                target_type=AUDIT_TARGET_TYPE,
                target_id=trace_name(entry.tool),
                detail=entry.as_detail(),
            )
            for entry in traces
        ]
    )
    actor.session.flush()
    return len(traces)


__all__ = ["AUDIT_ACTION", "AUDIT_TARGET_TYPE", "record_tool_traces"]
