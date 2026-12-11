"""接线半边：生产的账本对象交出去，回来的行是不是采集侧能查的那张表。

① 的 `test_core_observability.py` 只证明「发射器自己正确」——它吃的是测试手写的 mapping。
本文件证的是另一半，三件事只有把真账本接上才看得见：

1. **投影里不许有嵌套值**。`emit` 对 dict/list 是**整条拒发且不抛异常**（只留一行
   `observability_rejected`），所以「`AclSyncResult.rewritten_chunk_ids` 原样带出去」这种写法，
   在只断 `as_event()` 键名的用例里是绿的，在线上是「这次同步一条账都没有」。因此下面每条
   投影用例都**真发一遍再解析 stdout**，不是读那个 mapping。
2. **答案账的键集与 `qa_message` 的列要双向对上**（定案 6）。单向包含挡不住两种相反的漂移：
   少一列（P6 落库时才发现日志里没有）与多一列（把正文列一起带了出去，定案 7）。
3. **四条缝发的是同一个 `request_id`**。跨账本对齐一次问答全靠 `merge_contextvars`；把
   `on_drop` 接成 `sink_for(EventName.ANSWER)` 当场不报错，要等到有人按
   `event == "citation_drop"` 查出空结果才暴露。所以事件名、次序与数量一起断。

夹具与 `tests/test_generation_answer.py` 同形而**不外提**：那边的预算常量依赖它自己的
`_text()`，抽出来会造出「改 A 文件的正文长度就把 B 文件的预算断言弄红」的隐式耦合
（`test_agent_kb_search.py` 的模块 docstring 记的是同一条取舍）。agent 侧三条缝的用例住在
`test_agent_graph.py` / `test_agent_kb_search.py`，理由相同——那两处已各有完整夹具。
"""

from __future__ import annotations

import contextlib
import io
import json
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import openai
import pytest
from sqlalchemy.orm import Session

from kb.core.logging import bind_request_context, clear_request_context
from kb.core.observability import EventName, SupportsEvent, sink_for
from kb.db.models.enums import PrincipalType
from kb.domain.model_profile import ModelProfile
from kb.llm.call import CallReport
from kb.llm.embeddings import BatchReport
from kb.llm.policy import Action, FailureKind, RetryPolicy, TimeoutPolicy
from kb.services.agent.outcome import ToolTrace
from kb.services.generation import answer
from kb.services.generation.outcome import (
    EVENT_READOUT_COLUMNS,
    PRODUCED_COLUMNS,
    AnswerCitation,
    AnswerOutcome,
    RefusalReason,
)
from kb.services.indexing.acl_sync import (
    ACL_SYNC_OUTCOMES,
    AclSyncOutcome,
    AclSyncResult,
)
from kb.services.retrieval.citations import Dropped, DropReason, text_digest
from kb.services.retrieval.config import RetrievalConfig
from kb.services.retrieval.principals import PrincipalView
from stubs import (
    DIM,
    MODEL,
    ChatChunk,
    ChatStub,
    SearchStub,
    StubEmbedder,
    embedding_spec,
    identity_reranker,
    plant_vectorizable,
    search_hit,
    two_step_clock,
)

QUESTION = "差旅报销要什么材料"
#: 主体集合要与 `plant_vectorizable` 的授权对得上，否则第二道闸就把召回摘干净了
REFS = ("department:3", "everyone:*")
PRIMARY = "qwen-max"
FALLBACK = "qwen-plus"
#: 装得下五条来源的预算。这里要的只是「丢弃数量不被提示预算截断」，精确值不参与任何断言。
ROOMY_BUDGET = 8192
#: 一次问答的关联键。事件必须带上它，否则调用账与答案账是两堆互不相干的行。
REQUEST_ID = "req-4242"
#: 种五块、撤四块：恰好四条丢弃，且剩一条让答案仍能出（「全丢」是另一条用例的事）。
PLANTED = 5
REVOKED = 4

#: 处理器链自己写的三个键（保留名，见 `core/observability.py` 的 `_RESERVED_KEYS`）。
#: 泄漏扫描要跳过它们：`timestamp` 本身就是当前时刻，任何形如 `YYYY-MM` 的参数值都会与它撞。
RENDERER_KEYS = frozenset({"event", "level", "timestamp"})

#: `qa_message` 里**能原样进事件**的那半（正文列 `content` / `citations` 换成读数）。
#: 写成字面量清单而不是从 `PRODUCED_COLUMNS` 推导：推导式挡不住「新加一列就自动进日志」，
#: 而那一列是什么形状没人看过。加列必须在这里多一行，那才是一次显式动作。
ANSWER_SCALAR_COLUMNS = [
    "model",
    "requested_model",
    "is_degraded",
    "refusal_reason",
    "tokens_input",
    "tokens_output",
    "latency_ms",
]


@pytest.fixture(autouse=True)
def _clean_request_context() -> Iterator[None]:
    """`merge_contextvars` 读的是**全局** contextvars。

    不清的话本文件某条用例绑进去的 `request_id` 会流进后面每一条事件——那时
    「这一行没有 request_id」一类的负断言就永远绿得没有理由。
    """
    clear_request_context()
    yield
    clear_request_context()


def _raw(*actions: Callable[[], object]) -> str:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        for action in actions:
            action()
    return buffer.getvalue()


def _emitted(*actions: Callable[[], object]) -> list[dict[str, Any]]:
    """跑一段动作，把 stdout 里每一行**真解析**成 dict。

    解析放在这里而不是让用例读原始串：非法 JSON 要在这一步就炸，而不是等某个 `in` 判定
    给出一个反直觉的 False（`test_core_observability.py` 同一口径）。
    """
    rows: list[dict[str, Any]] = []
    for line in _raw(*actions).splitlines():
        if line.strip():
            value = json.loads(line)
            assert isinstance(value, dict)
            rows.append(value)
    return rows


def _rendered(event: EventName, account: SupportsEvent) -> dict[str, Any]:
    """把一张真账本对象发出去，返回那一行。

    **先断这一族只有一行、事件名对得上**：拒发路径产出的是一条完全不同的
    `observability_rejected` 行，只读 `as_event()` 的写法看不见它。
    """
    rows = _emitted(lambda: sink_for(event)(account))
    assert [row["event"] for row in rows] == [event.value], rows
    return rows[0]


# ---------------------------------------------------------- 生产侧夹具（见模块 docstring）


def _text(index: int) -> str:
    return f"差旅报销规则第{index}条：" + "需要提供发票原件与审批单据。" * 2


def _profile(**overrides: object) -> ModelProfile:
    values: dict[str, object] = {
        "profile_id": "p5",
        "display_name": "接线用例档位",
        "llm_model": PRIMARY,
        "rerank_model": "gte-rerank-v2",
        "max_context_tokens": ROOMY_BUDGET + 512,
        "max_output_tokens": 512,
        "fallback_llm_model": FALLBACK,
        # 显式给 5：被撤的块若先被 top_n 截一刀就永远到不了引用闸，那四条丢弃会静默消失而
        # 「发了四行」那条断言仍然是绿的——断数量必须同时保证数量不是别处冒出来的
        "rerank_top_n": PLANTED,
    }
    values.update(overrides)
    return ModelProfile(**values)  # type: ignore[arg-type]


def _plant(session: Session, count: int = 2, *, revoke_tail: int = 0) -> Any:
    """种一个「检索得到、引用也认」的世界（姿态修正的口径同 `test_generation_answer._plant`）。

    `revoke_tail` 撤掉末尾那几块：索引里**仍有它们的行**（`SearchStub` 照回），是 MySQL 的
    `is_active` 把它们摘掉，于是丢弃原因是 `chunk_inactive`——「索引与真相源不一致」的真实
    形状，而不是「召回里压根没有」。
    """
    world = plant_vectorizable(
        session,
        texts=tuple(_text(index) for index in range(1, count + 1)),
        grants=((PrincipalType.DEPARTMENT, "3"),),
    )
    world.version.is_active = True
    for row in world.chunks:
        row.is_active = True
        row.text_sha256 = text_digest(row.text)
    for row in world.chunks[count - revoke_tail :] if revoke_tail else ():
        row.is_active = False
    session.flush()
    return world


def _index(world: Any) -> SearchStub:
    hits = [
        search_hit(
            row.id,
            document_id=world.document.id,
            version_id=world.version.id,
            text=row.text,
            text_sha256=row.text_sha256,
        )
        for row in world.chunks
    ]
    return SearchStub(dense=hits, sparse=hits[::-1])


def _answer(
    session: Session,
    world: Any,
    *,
    chat: ChatStub,
    index: SearchStub | None = None,
    on_call: Callable[[CallReport], None] | None = None,
    on_answer: Callable[[AnswerOutcome], None] | None = None,
    on_drop: Callable[[Dropped], None] | None = None,
    on_embed: Callable[[BatchReport], None] | None = None,
) -> AnswerOutcome:
    """把 `answer()` 的十余个必填参数收在一处，用例只写它要注入的那几条缝。"""
    return answer(
        QUESTION,
        session=session,
        index=index if index is not None else _index(world),
        embedder=StubEmbedder(spec=embedding_spec(), log=[]),
        chat=chat,
        profile=_profile(),
        principal_view=PrincipalView(user_id=9, refs=REFS, dept_ids=(3,), label_ids=()),
        tenant_id=world.tenant.id,
        config=RetrievalConfig(expected_vector_dim=DIM, embedding_model=MODEL),
        retry=RetryPolicy(max_attempts=2),
        embed_retry=RetryPolicy(max_attempts=1),
        timeout=TimeoutPolicy(
            connect_seconds=5.0,
            first_token_seconds=15.0,
            inter_chunk_seconds=10.0,
            total_budget_seconds=45.0,
        ),
        reranker=identity_reranker(),
        clock=two_step_clock(),
        sleeper=lambda _: None,
        rng=lambda: 0.5,
        on_call=on_call,
        on_answer=on_answer,
        on_drop=on_drop,
        on_embed=on_embed,
    )


def _status_error(cls: type[openai.APIStatusError], status: int) -> openai.APIStatusError:
    response = httpx.Response(
        status,
        request=httpx.Request("POST", "https://example.test/chat/completions"),
        json={"error": {"message": "upstream said"}},
    )
    return cls("upstream said", response=response, body=None)


def _citations(count: int) -> tuple[AnswerCitation, ...]:
    """编号稠密 1..k 的引用集——`AnswerOutcome` 构造期就要求这一点，凑数不行。"""
    return tuple(
        AnswerCitation(
            number=index,
            chunk_id=100 + index,
            document_id=7,
            version_id=8,
            ordinal=index - 1,
            title=f"报销制度第{index}条",
            kind="text",
        )
        for index in range(1, count + 1)
    )


def _outcome(**overrides: object) -> AnswerOutcome:
    values: dict[str, object] = {
        "content": "差旅报销需要提供发票原件与审批单据 [1]。",
        "citations": _citations(2),
        "requested_model": PRIMARY,
        "model": FALLBACK,
        "refusal_reason": None,
        "degraded_codes": ("model_fallback", "rerank_unavailable"),
        "tokens_input": 620,
        "tokens_output": 48,
        "latency_ms": 2000,
    }
    values.update(overrides)
    return AnswerOutcome(**values)  # type: ignore[arg-type]


# ---------------------------------------------------------------- 1. 六张投影各自成行


def test_the_call_account_projects_five_scalars_and_no_success_flag() -> None:
    """`model_call` 的键集是字面量序，且**没有** `is_success`。

    那个布尔由 `kind is None and action is None` 算出；投进事件就是两个真值来源——
    投影将来加一列而忘改 property 时，一行里会同时有一个真一个假。
    """
    report = CallReport(
        model=PRIMARY,
        attempt=2,
        kind=FailureKind.RATE_LIMITED,
        action=Action.RETRY_SAME_MODEL,
        waited_ms=480,
    )

    row = _rendered(EventName.MODEL_CALL, report)

    assert list(row.keys()) == [
        "model",
        "attempt",
        "kind",
        "action",
        "waited_ms",
        "event",
        "level",
        "timestamp",
    ]
    assert (row["kind"], row["action"]) == ("rate_limited", "retry_same_model")


def test_a_successful_call_reports_both_enums_as_none() -> None:
    """成功那一行的 `kind` / `action` 是 `null` 而不是字符串 `"None"`。

    「两列都为 None 就是成功」是 `is_success` 的同义替换。若投影写成 `str(kind)`，
    采集侧按 `kind IS NULL` 查成功会查出零条，而按 `kind == "None"` 查反而全中——
    一个把结论整个反过来的形状。
    """
    row = _rendered(
        EventName.MODEL_CALL,
        CallReport(model=PRIMARY, attempt=1, kind=None, action=None, waited_ms=0),
    )

    assert row["kind"] is None
    assert row["action"] is None


def test_the_batch_account_flattens_the_call_instead_of_nesting_it() -> None:
    """`embed_batch` 摊平批号与那一跳的账，**每批恰好一行**。

    嵌套一个 `call` 子对象会让整条被拒发（`non_scalar_field`），那批 embedding 的账就永远
    不在日志里；另发一条 `model_call` 则让「跑了几次上游」有两个数。两条都在这里断。
    """
    report = BatchReport(
        batch_index=2,
        batch_size=10,
        call=CallReport(model=MODEL, attempt=1, kind=None, action=None, waited_ms=0),
    )

    rows = _emitted(lambda: sink_for(EventName.EMBED_BATCH)(report))
    row = rows[0]

    assert len(rows) == 1
    assert list(row.keys()) == [
        "batch_index",
        "batch_size",
        "model",
        "attempt",
        "kind",
        "action",
        "waited_ms",
        "event",
        "level",
        "timestamp",
    ]
    assert row["batch_index"] == 2 and row["model"] == MODEL


def test_the_drop_account_is_three_scalars() -> None:
    """`citation_drop` 带的是**坐标**不是正文：`chunk_id` / 码 / `document_id`。

    `reason` 取 `.value`——与 `column_values()` 里 `refusal_reason.value` 同一套串，
    否则按码查日志查不到库里的值。
    """
    row = _rendered(
        EventName.CITATION_DROP,
        Dropped(chunk_id=421, reason=DropReason.ACL_REVOKED, document_id=7),
    )

    assert list(row.keys()) == [
        "chunk_id",
        "reason",
        "document_id",
        "event",
        "level",
        "timestamp",
    ]
    assert row["reason"] == "acl_revoked"


def test_the_acl_account_carries_both_coordinates_and_a_count_not_a_list() -> None:
    """`rewritten_chunk_ids` 折成 `rewritten_count`：一个 int 列表会让整条被拒发。

    两件事各挡一种错法：**带列表** → 这条事件在线上从来不存在（拒发不报错）；
    **只带 document_id** → 采集侧唯一的隔离维度（租户）缺失，跨租户的账对不上号。
    """
    result = AclSyncResult(
        tenant_id=3,
        document_id=7,
        outcome=AclSyncOutcome.REWRITTEN,
        rewritten_chunk_ids=(11, 12, 13),
        skipped_current=2,
        index_rows_read=5,
        deleted_index_rows=0,
        batch_count=1,
    )

    row = _rendered(EventName.ACL_SYNC, result)

    assert list(row.keys()) == [
        "tenant_id",
        "document_id",
        "outcome",
        "rewritten_count",
        "skipped_current",
        "index_rows_read",
        "deleted_index_rows",
        "batch_count",
        "event",
        "level",
        "timestamp",
    ]
    assert row["rewritten_count"] == 3
    assert "rewritten_chunk_ids" not in row
    # 类 docstring 那条不变式在日志侧同样能核
    assert row["index_rows_read"] == row["skipped_current"] + row["rewritten_count"]


def test_acl_outcome_literals_are_the_emitted_values() -> None:
    """五个分支名逐个钉死，并与枚举**双向**对上。

    只 `== {e.value for e in AclSyncOutcome}` 挡不住「枚举里少了一员」——那是恒等式。
    这些串进采集查询（`outcome == "emptied"` 是「为什么整篇文档失踪」的第一问），
    改名等于清空这个查询维度。
    """
    assert (
        frozenset(
            {
                "rewritten",
                "already_current",
                "nothing_indexed",
                "emptied",
                "index_absent",
            }
        )
        == ACL_SYNC_OUTCOMES
    )
    assert frozenset(member.value for member in AclSyncOutcome) == ACL_SYNC_OUTCOMES


def test_the_tool_account_renders_a_mapping_free_shape_off_the_audit_names() -> None:
    """`tool_call` 沿用 `as_detail()` 的键名，装不进标量的两样换成**读数**。

    这条真发一遍，理由比别的投影用例更硬：`arguments` 本身就是映射（脱敏后的），原样带上
    不报错、只是整条被拒发——「工具账一条都没有」与「这轮没跑工具」在日志里同形。
    三件事各自挡一种接法：**键集字面量序**（改名会给采集侧第二个查询维度，而审计行那边
    已经在按旧名查）；**参数值一个都不出现**（含月份与整数分，定案 7 的读者是
    `audit_log` 不是日志）；**codes 是逗号串**（list 同 `arguments` 一样是拒发形状）。
    """
    trace = ToolTrace(
        step=2,
        call_id="call-9",
        tool="expense_overruns",
        arguments={"period": "2026-12", "used_cents": 1234567},
        ok=False,
        codes=("tool_unavailable", "facts_truncated"),
        elapsed_ms=41,
    )

    row = _rendered(EventName.TOOL_CALL, trace)

    assert list(row.keys()) == [
        "tool",
        "step",
        "call_id",
        "ok",
        "elapsed_ms",
        "arg_count",
        "codes",
        "code_count",
        "event",
        "level",
        "timestamp",
    ]
    assert row["arg_count"] == 2
    assert row["codes"] == "tool_unavailable,facts_truncated"
    assert row["code_count"] == 2
    assert not row["ok"]
    # 只扫投影自己带出去的键：`timestamp` 由处理器链后写、本身就是今天的日期，把它算进
    # 「参数值漏没漏」会让这条每月红一次，而漏检的还是同一件事（参数值）。
    for name, value in row.items():
        if name in RENDERER_KEYS:
            continue
        assert "2026-12" not in str(value)
        assert "1234567" not in str(value)

    detail = trace.as_detail()
    assert set(detail) & set(row) == {"step", "call_id", "ok", "elapsed_ms", "codes"}
    assert set(detail) - set(row) == {"arguments"}


def test_a_tool_call_with_no_codes_renders_an_empty_string_not_none() -> None:
    """无降级码时 `codes` 是空串、`code_count` 是 0，与答案账的 `degraded_codes` 同一口径。

    `None` 会让「没有码」与「投影忘了带这一列」在采集侧同形，于是按 `codes is null`
    筛挂掉的调用永远查不到东西；空串 + 一个 0 才是可筛的形状。
    """
    row = _rendered(EventName.TOOL_CALL, ToolTrace(step=1, call_id="call-1", tool="kb_search"))

    assert row["codes"] == ""
    assert row["code_count"] == 0
    assert row["arg_count"] == 0
    assert row["ok"] is True


# ---------------------------------------------------------------- 2. 答案账与列口径对齐


def test_the_answer_event_is_the_scalar_columns_plus_the_readouts() -> None:
    """键集与 `(列 - 正文列) | 读数列` **双向等值**。

    两个方向各挡一半：只断「事件里每列都在那个集合里」，漏一列没人知道（P6 落库时才发现
    日志里没有 `latency_ms`）；只断反向，多出来的列也没人知道——而多出来的最可能是正文列。
    """
    row = _rendered(EventName.ANSWER, _outcome())
    expected = (PRODUCED_COLUMNS - {"content", "citations"}) | EVENT_READOUT_COLUMNS

    assert set(row) - {"event", "level", "timestamp"} == expected


def test_the_answer_event_drops_the_body_columns_and_keeps_their_readouts() -> None:
    """正文列换读数（定案 7）。

    `content` / `citations` 缺席 + 两个读数在场，必须**同时**断：只断缺席，「压根没算读数」
    也算通过；只断读数在场，「正文和读数都带」那种最坏的写法反而是绿的。
    """
    content = "差旅报销需要提供发票原件与审批单据 [1]。"
    row = _rendered(EventName.ANSWER, _outcome(content=content))

    assert "content" not in row and "citations" not in row
    assert row["content_chars"] == len(content)
    assert row["citations_count"] == 2


def test_the_scalar_half_of_the_answer_event_is_exactly_seven_columns() -> None:
    """事件里「与列同名**且值也原样**」的那一半是一个闭集，逐字钉住。

    上面那条是从 `PRODUCED_COLUMNS` 推的，所以**新加一列会自动进日志**——而那一列是什么
    形状没人看过。这条把推导拆掉：加列必须在这里多写一行，才是一次显式动作。

    「且值也原样」这四个字不是修辞：`degraded_codes` 两边**同名**，但列里是 `list`、事件里是
    逗号串，所以它归 `EVENT_READOUT_COLUMNS` 而不是这里。把它加进这七个会让上面那条
    （键集 == `(PRODUCED_COLUMNS - 正文列) | 读数`）与这条互相矛盾——两个集合按定义不相交。
    """
    row = _rendered(EventName.ANSWER, _outcome())
    keys = set(row) - {"event", "level", "timestamp"}

    assert sorted(keys - EVENT_READOUT_COLUMNS) == sorted(ANSWER_SCALAR_COLUMNS)


def test_the_degraded_codes_travel_as_one_comma_string() -> None:
    """降级码是逗号串而不是 list：list 会让整条答案账被拒发。

    与定案 8 不冲突——禁的是把**多个事件**折成进程内计数器，而降级码不是一份分布，
    是一条答案的属性集合。空时是空串而非 `None`：`None` 在采集侧与「这列没写」同形。
    """
    degraded = _rendered(EventName.ANSWER, _outcome())
    clean = _rendered(
        EventName.ANSWER,
        _outcome(model=PRIMARY, requested_model=PRIMARY, degraded_codes=()),
    )

    assert degraded["degraded_codes"] == "model_fallback,rerank_unavailable"
    assert degraded["degraded_count"] == 2
    assert clean["degraded_codes"] == ""
    assert clean["degraded_count"] == 0
    assert clean["is_degraded"] is False


def test_a_refusal_still_produces_an_answer_row_with_its_reason() -> None:
    """拒答也进答案账，否则看板算出「问答数 > 答案数」且差额恰好是最该看的那批样本。

    `refusal_reason` 取 `.value`，而 `model` 为 `None` 是**合法取值**（列可空）：整条链没跑成
    时它就是 None，拿链首顶替正是两列要分开的理由。
    """
    row = _rendered(
        EventName.ANSWER,
        _outcome(
            content="",
            citations=(),
            model=None,
            refusal_reason=RefusalReason.MODEL_EXHAUSTED,
            degraded_codes=(),
            tokens_input=None,
            tokens_output=None,
        ),
    )

    assert row["refusal_reason"] == "model_exhausted"
    assert row["model"] is None
    assert row["content_chars"] == 0 and row["citations_count"] == 0
    # 有拒答原因就算降级，即使一个码都没有（口径由 `is_degraded` 那个 property 定）
    assert row["is_degraded"] is True


def _assert_projections_agree(outcome: AnswerOutcome) -> None:
    """比一个 `AnswerOutcome` 的两个投影：键集差集 + 共享键**逐字比值**。

    定案 6 的「事件字段名等于未来列名」在这里变成可执行的判据：交集恰是那七个标量列名，
    于是「日志另起一套名」与「把正文带进日志」同时被挡。投影住在 `AnswerOutcome` 旁边
    而不是发射器里，正是为了让这条差集能被一行断言核出来。

    `0004` 给 `degraded_codes` 补上列之后，键名两侧**相同**（那正是定案 6 想要的终点），
    但它是唯一「同名而不同形」的一格：列里是 `list`、事件里是逗号串——后者被 `emit` 只吃
    标量逼出来的。因此光比键集不够（它现在恰好看不出这件事），要**逐键比值**：除那一格外
    每个共享键的值必须逐字相等。否则「日志悄悄把值改了个形状」在这条门禁上是隐形的。

    唯一的换形格在这里被**按名字**豁免，不是一串豁免名单：多一格想分叉就得改这个函数体，
    而 `degraded_codes` 的替身级口径另有 `test_the_degraded_codes_travel_as_one_comma_string`。
    """
    row = outcome.column_values()
    event = outcome.as_event()

    columns, keys = set(row), set(event)
    assert columns - keys == {"content", "citations"}
    assert keys - columns == set(EVENT_READOUT_COLUMNS) - {"degraded_codes"}
    assert columns & keys == set(ANSWER_SCALAR_COLUMNS) | {"degraded_codes"}

    for key in columns & keys:
        if key == "degraded_codes":
            assert event[key] == ",".join(row[key])
        else:
            assert event[key] == row[key], key


def test_the_two_projections_differ_by_the_body_columns_and_one_encoding() -> None:
    """正常答案与拒答**两份**都要过比值，一份不够。

    两份的差别只在「哪些共享键带非默认值」：`_outcome()` 的 `refusal_reason` 是 `None`，
    所以把事件侧那格改成 `self.refusal_reason.name` 时，光跑它是全绿的（真跑过：命中的是
    下面 `test_a_refusal_still_produces_an_answer_row_with_its_reason` 那条，不是本条）。
    拿一份带拒答的再跑一遍，就把这个洞填上——**比值循环的强度等于夹具里非默认值的覆盖面**，
    而那句话没人替你验，所以写成两份而不是注释。
    """
    _assert_projections_agree(_outcome())
    _assert_projections_agree(
        _outcome(
            content="",
            model=None,
            refusal_reason=RefusalReason.MODEL_EXHAUSTED,
            tokens_input=None,
            tokens_output=None,
        )
    )


def test_the_empty_requested_model_diverges_on_purpose_between_the_two() -> None:
    """`requested_model` 为空时两个投影**故意**不同值，这一格要单独钉住。

    上面那条比值用的是非空的 `requested_model`：空串下列里收成 NULL、事件里留空串说
    「没走降级链」（见 `as_event` 的 docstring）。所以这里不给循环加「跳过这格」，而是让
    每一次换形都有一次显式命名——否则「同名不同值」从两格长到三格时不会有任何断言会红。
    """
    outcome = _outcome(requested_model="")

    assert outcome.column_values()["requested_model"] is None
    assert outcome.as_event()["requested_model"] == ""


# ---------------------------------------------------------------- 3. 一次问答成套发出来


def test_one_question_emits_every_account_under_one_request_id(db_session: Session) -> None:
    """四条缝 + 同一个 `request_id`：一次问答在日志里是一组，不是一堆散行。

    断的是**次序与数量**，不是「有没有这一族」：丢弃账必须排在答案账之前（它也排在
    「全丢了」那个判断之前发），而 `embed_batch` 排在最前对应「查询向量是链路第一步」。
    次序塌了不报错，只让人按时间窗查不到因果。四条缝全部走 `sink_for`，与将来的装配点
    同形——调用点没有第二次决定事件名的机会。
    """
    world = _plant(db_session, count=PLANTED, revoke_tail=REVOKED)
    chat = ChatStub({PRIMARY: [[ChatChunk("报销需要发票原件 [1]。")]]})
    bind_request_context(REQUEST_ID)

    rows = _emitted(
        lambda: _answer(
            db_session,
            world,
            chat=chat,
            on_call=sink_for(EventName.MODEL_CALL),
            on_answer=sink_for(EventName.ANSWER),
            on_drop=sink_for(EventName.CITATION_DROP),
            on_embed=sink_for(EventName.EMBED_BATCH),
        )
    )

    assert [row["event"] for row in rows] == [
        "embed_batch",
        "citation_drop",
        "citation_drop",
        "citation_drop",
        "citation_drop",
        "model_call",
        "answer",
    ]
    assert {row["request_id"] for row in rows} == {REQUEST_ID}
    assert rows[-1]["model"] == PRIMARY


def test_four_drops_are_four_rows_not_one_aggregate(db_session: Session) -> None:
    """同因四条 → 四行（定案 8，清单 6）。

    折成 set 或折成一个计数，「丢了 1 条」与「丢了 400 条」在出口上同形，而后者才是
    「授权同步整批没跑」的告警依据。四条**同因**是刻意选的：只有同因才能证明聚合发生在
    我们这侧，而不是采集侧的 group by。
    """
    world = _plant(db_session, count=PLANTED, revoke_tail=REVOKED)
    chat = ChatStub({PRIMARY: [[ChatChunk("报销需要发票原件 [1]。")]]})

    rows = _emitted(
        lambda: _answer(db_session, world, chat=chat, on_drop=sink_for(EventName.CITATION_DROP))
    )

    drops = [row for row in rows if row["event"] == "citation_drop"]
    assert len(drops) == REVOKED
    assert [row["reason"] for row in drops] == ["chunk_inactive"] * REVOKED
    assert len({row["chunk_id"] for row in drops}) == REVOKED


def test_the_answer_row_names_the_model_that_actually_ran(db_session: Session) -> None:
    """成功模型只能从**最后一条 success 账**取，不能按链首猜。

    这条是那条分派在事件侧的镜像：库里两列分开（`requested_model` / `model`）的全部意义
    就是让「降级到 B」可读，而日志侧若写回链首，同一件事在两个出口上说法相反，排查时会
    先怀疑日志采集而不是代码。
    """
    world = _plant(db_session)
    chat = ChatStub(
        {
            PRIMARY: [[_status_error(openai.InternalServerError, 500)]],
            FALLBACK: [[ChatChunk("报销需要发票原件 [1]。")]],
        }
    )
    calls: list[CallReport] = []
    answers: list[AnswerOutcome] = []

    _answer(db_session, world, chat=chat, on_call=calls.append, on_answer=answers.append)

    successes = [report for report in calls if report.is_success]
    assert [report.model for report in successes] == [FALLBACK]
    assert len(answers) == 1
    row = _rendered(EventName.ANSWER, answers[0])
    assert (row["requested_model"], row["model"]) == (PRIMARY, FALLBACK)


def test_an_early_refusal_still_emits_exactly_one_answer_row(db_session: Session) -> None:
    """空召回这条**触网前**的出口也走 `on_answer`，且只发一次。

    只测正常路径的话，「把 sink 只接在 `complete()` 里」就是绿的——那正好漏掉两个早期拒答
    分支，而它们是最该进答案账的样本。反向的「只发一次」挡的是「`local_settle` 与
    `complete.settle` 各发一次」：一次问答两条答案账，问答数从此对不上答案数。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[ChatChunk("不该被调用")]]})
    answers: list[AnswerOutcome] = []

    _answer(
        db_session,
        world,
        chat=chat,
        index=SearchStub(),  # 两路都零命中 ⇒ `no_relevant_sources`
        on_answer=answers.append,
    )

    assert len(answers) == 1
    assert answers[0].refusal_reason is RefusalReason.NO_RELEVANT_SOURCES
    assert chat.calls == []


# ---------------------------------------------------------------- 4. 默认形状守恒


def test_an_unwired_question_writes_nothing_to_stdout(db_session: Session) -> None:
    """**不注入缝时一个字都不往外写**（R6，清单 5）。

    本轮改的是「能不能拿到账」，不是「默认就发」。若默认装配就会喷 JSON，测试期的 stdout
    会混进账行——而采集端接上之后没人分得清哪一行的出处是生产。
    """
    world = _plant(db_session, count=PLANTED, revoke_tail=REVOKED)
    chat = ChatStub({PRIMARY: [[ChatChunk("报销需要发票原件 [1]。")]]})

    raw = _raw(lambda: _answer(db_session, world, chat=chat))

    assert raw == ""


def test_the_seams_do_not_change_the_answer(db_session: Session) -> None:
    """同一个现场跑两遍：带缝与不带缝，账目逐字段相同。

    `on_*` 只做旁路观测。若哪天有人把「发事件」写成「结算完就地补一改」（例如顺手把
    `model` 改成链首好让日志「好看一点」），这条会红，而只看 stdout 的那条看不见
    ——它只证「什么都没写」，不证「写出去的还是原样」。
    两遍跑的是**同一个 world** 而不是两份现场：那样比的是同一份数据下的产出，
    否则主键差异会先于被测形状把断言弄红。
    """
    world = _plant(db_session)
    script = {PRIMARY: [[ChatChunk("报销需要发票原件 [1]。")]]}
    bare = _answer(db_session, world, chat=ChatStub(script))
    wired = _answer(
        db_session,
        world,
        chat=ChatStub(script),
        on_call=sink_for(EventName.MODEL_CALL),
        on_answer=sink_for(EventName.ANSWER),
        on_drop=sink_for(EventName.CITATION_DROP),
        on_embed=sink_for(EventName.EMBED_BATCH),
    )

    assert wired.column_values() == bare.column_values()
    assert wired.degraded_codes == bare.degraded_codes
