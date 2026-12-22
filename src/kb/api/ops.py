r"""运维出口的 HTTP 面：一枚只读端点，把五区快照渲染成统一信封。

业务判断全在 `services/ops/reads.py`（窗口折哪两区、脏值下场、分位数怎么算、有界读上界），
这里只做三件事：把查询串翻成参数、把值对象翻成键映射、把形状挡在 pydantic 里。
抄的是 `api/audit.py` 的**形状**（同为只读、同为裸 dict 成功体、同样不在端点侧写角色闸），
不是它的判据——那一族的分页、游标、`meta` 键在本面**一概没有**（本端点不分页，见第四条）。

五条只在端点成立的口径。

**一、`window_hours` 的下界与上界都住在这一层，且越界是 422 不是夹取。**
`reads.py` 的 `_window_hours_or_raise` 也判同一对边界，两侧**不互相顶替**（与
`api/acl.py` 那条「上界是形状、两侧各挡一次」同一分工）：HTTP 侧由 pydantic 挡成 422 带
`meta.problems`，是给客户端笔误的；服务层那一支是给绕开 pydantic 的直调方的，且它把「类型不对」
抛成裸 `ValueError`（⇒ 500）而把「取值越界」翻成 422——**两支不同码是显式的**。
不夹取的理由与 `api/audit.py` 第一条同源：夹取会让「窗口」这一格在客户端与响应里是两套数，
而本端点唯一的入参就是它。

**二、第⑤区读的是 `app.state.breaker`，而 `snapshot()` 必须是只读的。**
`create_app` 装配期挂的那一张进程级熔断器（`app.state.breaker`，与 `LLMClient` 同生命周期）
从这里交出去，于是第⑤区从此是真读数而不是 `instrumented is False`。这条口径的**承重部分在
`llm/breaker.py:snapshot()` 那句「一条副作用都不许有」**：它只走 `_view` 不走 `allow()`，
所以一次运维页刷新不会把半开探测额度吃光。拿 `allow()` 逐桶探一遍来实现快照是这一格最省字的
写法，也是错的——**读端把线上行为改了**，而日志里看不见（规矩 10）。它由
`tests/test_api_ops_metrics.py` 里那发「冷却到点后反复刷运维页」的用例钉住。
`reads.py` 的 `breaker` 仍是注入缝（直调方不传就是 `instrumented is False`），缝留在那儿的理由
没变：让「读哪一枚熔断器」这个决定落在调用点而不是落在读端。
另一句仍然成立且更要紧：**这是每副本各一份的读数**，不是集群健康度——`CircuitBreaker`
的注释自己就写着「非分布式」。界面不许把它渲染成「上游整体状态」。

**三、`actor` 的两枚坐标翻成关键字往下传，端点侧不写角色闸。**
`require_ops_reader` 调在服务层第一句（`.claude/rules/acl.md`「角色闸住服务层，不住端点」）。
本模块因此按调用式扫应**零命中**枚角色闸——而风险是反向的：端点作者若以为「反正服务层会挡」
而在这里自拼一次 select，漏闸报 200 而不是 403 且零痕迹。承重的用例不是「够格的人读得到」，
而是**不够格的人打这枚端点得 403 且八张表一次都没被读**（量具 `before_cursor_execute`）。

**四、成功体没有 `meta`：不分页，因此没有游标可交。**
`meta` 键全集仍是五枚（`has_more` / `next_before_id` / `next_after_id` / `next_after_ordinal` /
`problems`），本端点一枚都不发，`frontend/src/api/envelope.ts` 因此一字不改——而这条「不改」由
`tests/test_frontend_stub_contract.py::test_the_meta_interface_matches_the_backend_meta_universe`
**反向**守着：按 AST 现量后端发射点，谁在这里加一枚 `meta` 键而前端类型不补，那发当场红。

**五、五区键名与 `docs/api.md` 的字段表逐字对拍，且 `data` 顶层键集是双向的。**
`tests/test_api_docs.py` 那条按真响应键集与文档表双向比对的闸只到 `data` **顶层**（七枚：
`generated_at` / `window_hours` / 五区名），**区内部的键没有机器闸**——所以逐键显式渲染而不是
`dataclasses.asdict` 直出（里面有 tuple，且 `asdict` 会把「服务层多取一列」静默变成
「对外多承诺一列」，与 `api/audit.py:_audit_row` 同一条理由）。
各区内部键的取舍以 `docs/api.md` 那张表为准。

`generated_at` 与各时间是 naive UTC 的 ISO 串，不带 `Z` 也不带 `+00:00`（库里存的就是裸值）——
界面侧只许走 `frontend/src/api/time.ts` 那一根管子。
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query, Request

from ..core.db_sync import SessionDep
from ..services.ops import (
    DEFAULT_OPS_WINDOW_HOURS,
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
from .identity import ActorDep

router = APIRouter(tags=["ops"])

#: 窗口查询参数。**只有值域没有别名**：这一枚参数的名字与 `docs/api.md` 的字段表同源，
#: 起第二个名字（`window` / `hours`）会让同一份文档描述两个端点参数。
_WindowHoursQuery = Annotated[int, Query(ge=1, le=MAX_OPS_WINDOW_HOURS)]


@router.get("/v1/ops/metrics")
def read_ops_metrics(
    request: Request,
    actor: ActorDep,
    session: SessionDep,
    window_hours: _WindowHoursQuery = DEFAULT_OPS_WINDOW_HOURS,
) -> dict[str, Any]:
    """一次五区运维快照：队列存量、内容账面、窗口内问答、窗口内活动、本进程熔断。

    **`window_hours` 只作用在第③④区**（口径三）：第①②区是状态存量，把「积压多少」折进 24 小时
    会让一条排了三天的作业从视图里消失，而运维恰恰是要看它；第⑤区是进程内状态。因此界面
    不许把五区笼统说成「最近 N 小时」，也不许把 `window_hours` 显示成全局标题。

    **空库也是 200 且五区键齐**，不是 404 也不是空体：这一枚端点没有坐标，「库里一条都没有」
    是它能给出的最完整的一个答案。`SUM()` 在空集上返回 NULL 已由服务层翻成 0，
    而**分位数在无样本时交 `null` 而不是 0**——「没有样本」与「样本说 0 毫秒」相反（规矩 10）。

    字段里三枚带**估算**语义，对外文案不得去掉那个词：`chunk_tokens_estimate`（分块层的估算器写下，
    与上游 tokenizer 不同源，规矩 18）、`latency_p50_ms` / `latency_p95_ms`（nearest-rank 现算，
    且样本上界由 `MAX_OPS_LATENCY_ROWS` 兜，读满即 422 而不是截断）。

    **五区读的是同一批行，但不是同一瞬间**（口径六，2026-12-21 现量后改口，canonical 在
    `services/ops/reads.py` 口径六）：一致性读视图冻在角色闸那条不带 `FOR UPDATE` 的窄读上，
    所以「我们自己读到半程」那种形状在这条通路上结构上不存在——原先那句「十五次聚合读之间作业
    正在被领走」的理由已被否证。不闭合的是**视图与 `now` 之间**（`now` 取在锚定之后，而
    `deferred` / `stale_running` / `active_sessions` 拿它比锚定之前读到的行）。响应因此仍只能读成
    **一组读数**，不许读成一次对账——它说的是锚定那一刻的库，不是读它的那一刻；做对账的是
    `evaluation/reconcile.py` 那一族。
    """
    snapshot = read_ops_snapshot(
        session,
        tenant_id=actor.tenant_id,
        operator_id=actor.actor_user_id,
        window_hours=window_hours,
        # 口径二：只读那一枚（`snapshot()` 走 `_view` 不走 `allow()`），刷页面不烧探测额度
        breaker=request.app.state.breaker,
    )
    return {"success": True, "data": _snapshot_body(snapshot)}


def _snapshot_body(snapshot: OpsSnapshot) -> dict[str, Any]:
    """`OpsSnapshot` → 对外七键。次序即 `docs/api.md` 那张表的次序。"""
    return {
        "generated_at": snapshot.generated_at.isoformat(),
        "window_hours": snapshot.window_hours,
        "queue": _queue_zone(snapshot.queue),
        "content": _content_zone(snapshot.content),
        "answer": _answer_zone(snapshot.answer),
        "activity": _activity_zone(snapshot.activity),
        "upstream": _upstream_zone(snapshot.upstream),
    }


def _tally(tally: Tally) -> dict[str, Any]:
    """一族取值计数 → `{entries, unrecognized}`。

    `entries` 是**数组不是对象**：`{键: 数}` 的 JSON 对象会把服务层钉好的次序交给客户端的哈希序，
    而那一列次序有语义（枚举行按声明序且零计数档在场，开放集按 `-count` 排——见 `Tally` 的说明）。
    `unrecognized` 交 `null` 与交 `0` 是两件事：前者说「这一集不适用」（自由串列没有枚举基线），
    后者说「一条脏值都没有」，界面必须分开渲染（规矩 10）。
    """
    return {
        "entries": [{"key": key, "count": count} for key, count in tally.entries],
        "unrecognized": tally.unrecognized,
    }


def _queue_zone(zone: QueueZone) -> dict[str, Any]:
    """第①区。六档状态逐个点名而不出现在一个 tally 里——「队列多长」是本出口第一个被看的格子，
    键名要稳定、要能被界面直接点名；`unrecognized_status_rows` 是那一族的兜底格。

    `stale_running` **不是**「僵尸作业数」：它与 `running` 是包含关系，且真正该由
    `workers/settle.reclaim_stale` 回收的那个数不在这里——本层一条也不改，
    口径在 `services/ops/` 的包头。
    """
    return {
        "pending": zone.pending,
        "running": zone.running,
        "succeeded": zone.succeeded,
        "failed": zone.failed,
        "canceled": zone.canceled,
        "rejected": zone.rejected,
        "unrecognized_status_rows": zone.unrecognized_status_rows,
        "by_kind": _tally(zone.by_kind),
        "deferred": zone.deferred,
        "oldest_pending_at": zone.oldest_pending_at.isoformat() if zone.oldest_pending_at else None,
        "stale_running": zone.stale_running,
        "closed_in_window": zone.closed_in_window,
    }


def _content_zone(zone: ContentZone) -> dict[str, Any]:
    """第②区。墓碑单独成格而不混进状态 tally：软删不是一个状态档位，
    混进去会让界面把「已删」显示成一种状态。"""
    return {
        "knowledge_bases": _tally(zone.knowledge_bases),
        "knowledge_base_soft_deleted": zone.knowledge_base_soft_deleted,
        "documents": _tally(zone.documents),
        "document_soft_deleted": zone.document_soft_deleted,
        "versions": _tally(zone.versions),
        "active_versions": zone.active_versions,
        "chunk_rows": zone.chunk_rows,
        "chunk_visible_rows": zone.chunk_visible_rows,
        "chunk_tokens_estimate": zone.chunk_tokens_estimate,
    }


def _answer_zone(zone: AnswerZone) -> dict[str, Any]:
    """第③区。三枚分位数可空（无样本 ⇒ `null`），两枚计数恒有值。

    `latency_samples` 与 `answers - latency_missing` 恒等——两条都给是因为它们**各能独立崩**：
    只给前者看不出「有多少行压根没写耗时」，只给后者看不出分位数是按几个样本算的。
    `degraded_codes` 是逐行 Python 侧数出来的（JSON 列在两种方言上都不是可分组标量）。
    """
    return {
        "questions": zone.questions,
        "answers": zone.answers,
        "degraded_answers": zone.degraded_answers,
        "refused_answers": zone.refused_answers,
        "refusal_reasons": _tally(zone.refusal_reasons),
        "latency_samples": zone.latency_samples,
        "latency_missing": zone.latency_missing,
        "latency_p50_ms": zone.latency_p50_ms,
        "latency_p95_ms": zone.latency_p95_ms,
        "latency_max_ms": zone.latency_max_ms,
        "tokens_input": zone.tokens_input,
        "tokens_output": zone.tokens_output,
        "tokens_unaccounted": zone.tokens_unaccounted,
        "degraded_codes": _tally(zone.degraded_codes),
        "degraded_codes_unreadable": zone.degraded_codes_unreadable,
    }


def _activity_zone(zone: ActivityZone) -> dict[str, Any]:
    """第④区。`active_sessions` 说的是「发出去多少张还活着的票」不是「几个人在线」——
    同一人多端登录就是多行，界面文案不得写「在线人数」。"""
    return {
        "audit_rows": zone.audit_rows,
        "audit_actions": _tally(zone.audit_actions),
        "distinct_actors": zone.distinct_actors,
        "active_sessions": zone.active_sessions,
    }


def _upstream_zone(zone: UpstreamZone) -> dict[str, Any]:
    """第⑤区。`instrumented` 是这一区第一个键，也是唯一一枚**否定事实**：它为假时 `buckets` 恒空，
    而那句话是「本进程未装配熔断器」，**不是**「上游都没问题」。

    桶不带 `opened_at`（那是 `time.monotonic()` 的浮点，跨进程与跨重启无意义，
    「开了多久」会算成负数），只带 `open_for_seconds`（冷却窗口本身，配置量）与
    `state`（已按 `_view` 渲染，回答的是「现在会不会放行」）。
    """
    return {
        "instrumented": zone.instrumented,
        "buckets": [
            {
                "model": bucket.model,
                "group": bucket.group,
                "state": bucket.state.value,
                "consecutive_failures": bucket.consecutive_failures,
                "total_calls": bucket.total_calls,
                "probes_in_flight": bucket.probes_in_flight,
                "open_for_seconds": bucket.open_for_seconds,
            }
            for bucket in zone.buckets
        ],
    }


__all__ = ["read_ops_metrics", "router"]
