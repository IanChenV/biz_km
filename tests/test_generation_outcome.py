"""答案值对象到 `qa_message` 列的形状，以及三套原因码不许互相顶名。

本轮不落库（属 P6），所以这里钉的是**契约**而不是 INSERT：`db/models/qa.py:QaMessage` 早在
P1 就建好了 `model / requested_model / is_degraded / refusal_reason / citations / tokens_* /
latency_ms` 整套列——输出契约先于产出它的代码存在。等 P6 写仓储时再定形状，就会变成
「先写一份插入代码，再回头改生成层」。

四条要守住的：

- 列名集合必须**恰好**是本层负责的那些（多一列 = 越权，少一列 = P6 得自己补默认值）；
- 拒答码、生成层降级码与 `DegradedReason` / `DropReason` 四套值集互斥，逐条落在 `String(64)`
  里，且生成层那一份的成员清单按字面量钉住（超宽在 MySQL 是 1406 而不是报错提示，
  SQLite 上根本不拦；Agentic 轮往两套里各加了码，
  见 `test_the_generation_code_roster_is_an_explicit_list`）；
- `is_degraded` 只有一个真值来源，构造期不接受它；
- 引用 JSON 里不带 `text` / `text_sha256`（内部身份不该进响应体）。
"""

from __future__ import annotations

import dataclasses

import pytest

from kb.db.models import QaMessage
from kb.services.generation.outcome import (
    PRODUCED_COLUMNS,
    SPOKEN_REFUSALS,
    AnswerCitation,
    AnswerOutcome,
    GenerationCode,
    RefusalReason,
)
from kb.services.retrieval.citations import Citation, DropReason
from kb.services.retrieval.query import DegradedReason


def _citation(number: int, *, chunk_id: int | None = None) -> AnswerCitation:
    return AnswerCitation(
        number=number,
        chunk_id=100 + number if chunk_id is None else chunk_id,
        document_id=11,
        version_id=21,
        ordinal=number - 1,
        title=f"文档{number}",
        kind="text",
        heading="报销 > 差旅",
        section_path="报销/差旅",
        page_start=3,
        page_end=4,
    )


def _source(text: str = "差旅报销需提供发票原件。", **kwargs: object) -> Citation:
    payload: dict[str, object] = {
        "chunk_id": 101,
        "document_id": 11,
        "version_id": 21,
        "ordinal": 0,
        "title": "差旅制度",
        "text": text,
        "kind": "text",
        "text_sha256": "a" * 64,
    }
    payload.update(kwargs)
    return Citation(**payload)  # type: ignore[arg-type]


def test_the_produced_columns_are_exactly_the_declared_ones() -> None:
    """键集与 `QaMessage` 的交集**恰好**等于 `PRODUCED_COLUMNS`。

    两个方向都要钉：多了名字会在插入时报「未知关键字」，而少了名字会让 P6 在仓储里补一个
    默认值——那等于把「模型没跑成时 model 该写 NULL」这条决定挪到别处去定。
    """
    declared = {column.name for column in QaMessage.__table__.columns}

    assert declared >= PRODUCED_COLUMNS, PRODUCED_COLUMNS - declared
    # 反向对照：会话与租户那一族列刻意不归本层，出现即说明有人把职责搬错了地方
    assert not PRODUCED_COLUMNS & {"role", "session_id", "ordinal", "tenant_id", "created_at"}
    assert {"id", "updated_at"} <= declared - PRODUCED_COLUMNS
    # **闭合**方向：只钉「本层负责的列都在表里」会让「模型加了列但没人写它」全绿——那正是
    # 欠账 2 的形状（`degraded_codes` 有值、有事件口径，就是没有列）。因此表侧列集合必须
    # 等于「本层产出的」并上「不归本层的那八个」，一份清单而不是两条单向包含。
    # `request_id`（0009 起在场）归后者而不进 `column_values()`：那一格是**调用方从身份层带来**的
    # 请求账，不是「模型这一跳花掉什么」的产物——`AnswerOutcome` 里没有它，把它塞进那份键集
    # 等于让生成层宣称自己知道请求 id。写它的两处是 `services/qanswer/records.py` 的
    # `record_question` / `record_answer` 形参，钉它的是 `tests/test_qa_trace_persistence.py`。
    unowned = {
        "id",
        "session_id",
        "ordinal",
        "role",
        "tenant_id",
        "created_at",
        "updated_at",
        "request_id",
    }
    assert declared == PRODUCED_COLUMNS | unowned, declared ^ (PRODUCED_COLUMNS | unowned)


def test_the_degraded_codes_column_is_a_json_list_not_a_comma_string() -> None:
    """库侧与日志侧对同一份降级码是**两个投影**，别互相顶替（定案 9）。

    `as_event()` 用逗号串是被 `emit` 只吃标量逼的；库里没有那条约束，而 `JSON_CONTAINS` 可查、
    `LIKE '%code%'` 不可查（它会命中 `not_model_fallback` 这类子串）。所以本层交出去的必须是
    `list`，且空集是 `[]` 而不是 `None`——`None` 与「这列没写」同形，而 `is_degraded=False`
    说的恰恰是「确实一个都没有」。列本身必须是 NOT NULL 且**没有** `server_default`：
    MySQL 8.4 的 JSON 列拒绝字面量 DEFAULT，默认值只能落在 Python 侧。
    """
    column = QaMessage.__table__.columns["degraded_codes"]
    assert type(column.type).__name__ == "JSON"
    assert column.nullable is False
    assert column.server_default is None
    # 默认值是 **callable**（`default=list`）而不是 `default=[]`：后者会被 SQLAlchemy 当字面量
    # 复用同一个 list 对象，第一行写过的内容在下一行还挂着。形状同 `qa_session.kb_ids`。
    assert column.default is not None and column.default.is_callable  # type: ignore[union-attr]
    # `arg` **不是**那个 builtin：SQLAlchemy 把 callable 默认值包成一个接受 ctx 的函数，而
    # `functools.wraps` 抄走了 `__name__` / `__qualname__` / `__module__`，所以 `repr(arg)` 打印
    # 出来仍是 `<function list at 0x…>`——看着像恒等，`arg is list` 却恒为 False，裸调它则是
    # `TypeError: list() missing 1 required positional argument: 'ctx'`。原函数只挂在
    # `__wrapped__` 上（本机实测，`qa_session.kb_ids` 同一形状）。不改成「调一次看返回什么」：
    # 那会把断言耦到那个 ctx 包装的签名上，而它不是公开契约。
    assert column.default.arg.__wrapped__ is list  # type: ignore[attr-defined,union-attr]

    empty = AnswerOutcome(content="答案").column_values()
    assert empty["degraded_codes"] == []
    assert type(empty["degraded_codes"]) is list

    filled = AnswerOutcome(
        content="答案", degraded_codes=("model_fallback", "facts_truncated")
    ).column_values()
    assert filled["degraded_codes"] == ["model_fallback", "facts_truncated"]


def test_the_column_payload_matches_the_column_names_verbatim() -> None:
    outcome = AnswerOutcome(
        content="答案",
        citations=(_citation(1),),
        requested_model="qwen-max",
        model="qwen-plus",
        degraded_codes=("model_fallback",),
        tokens_input=11,
        tokens_output=7,
        latency_ms=250,
    )

    assert set(outcome.column_values()) == PRODUCED_COLUMNS


def test_refusal_codes_do_not_collide_with_the_other_two_code_sets() -> None:
    """三套码会一起进同一个响应的不同字段，撞名让同一个字符串在两处指两件事。

    `degraded_codes` 里透传的是 `DegradedReason` 的原值，而 `refusal_reason` 与它同属一条
    记录的证据；两个集合相交时，P6 的分派（「看哪个码决定要不要展示来源」）就只能猜。
    """
    refusal = {reason.value for reason in RefusalReason}
    generation = {code.value for code in GenerationCode}
    degraded = {reason.value for reason in DegradedReason}
    dropped = {reason.value for reason in DropReason}

    assert refusal & (degraded | dropped) == set()
    assert generation & (degraded | dropped) == set()
    assert refusal & generation == set()
    # 反向对照：四套码都非空，否则上面三条断言会因空集而恒真
    assert len(refusal) == 6 and len(generation) == 17 and degraded and dropped


def test_the_generation_code_roster_is_an_explicit_list() -> None:
    """降级码清单按**字面量**钉住，而不是只数个数。

    上一条码只挡「撞名」，这一条挡「悄悄多了一个」：`GenerationCode` 的每一个成员都对应
    一个看板上的曲线与一个运维该认的成因，加一个是一次显式的责任扩大，不该是顺手改枚举的
    副产品（`PRODUCED_COLUMNS` 同一 doctrine：能在字面量上钉住的事，别交给反射或计数）。

    `facts_truncated` 与 `facts_dropped` **必须都在**：前者是工具侧自己截了结论
    （`agent_tool_result_max_chars` / `agent_facts_max_chars`），后者是 prompt 预算把它挤掉
    （`chat_token_budget`）。合成一个码，运维看到的只是一句「被截断了」，不知道该动哪个旋钮。

    `kb_no_hits` 与 `kb_citations_dropped` 同族但**不是**重复：它们说的是 `no_relevant_sources`
    与 `all_citations_dropped` 那两件事，而那两个值是 `RefusalReason` 的成员、落
    `qa_message.refusal_reason`。工具侧的「知识库这条路没给证据」不是一条拒答——另外两个工具
    可能正好给得出答案，图要继续跑。若直接复用同一串，`degraded_codes` 里就会出现一个同时是
    「整条答案的拒答原因」的字符串，而上一条的互断言（`refusal & generation == set()`）正是为
    挡这个而写的。带 `kb_` 前缀另起两值，同时保住「零命中」与「命中全被摘」的**分码**：
    前者该去查库里有没有内容，后者该去查授权与 `is_active`，处置人不同。

    `history_dropped` 与 `history_truncated`（记忆甲 L0）同族且**同样不合并**，理由是它们的
    修复动作相反：前者说「一轮都没进提示」——上下文形状与没传历史逐字相同，该动的是读侧轮数
    `HISTORY_MAX_TURNS` 或 lane 上限 `_HISTORY_TOKEN_CAP`；后者说「进了一半」——模型看到的是
    被我们截过的旧答案，该动的是截半额度 `_HISTORY_CLIP_TOKENS`。合成一个码，「关联性为 0」
    与「关联性只到上一轮的前半段」在看板上就是同一条曲线，而这两种坏法一个要加预算一个要减。

    `tool_timed_out` 与 `tool_unavailable` **同族且不合并**（P8 第二轮格 2 新增，是这一格唯一的
    新降级码）：后者说「上游回了一个错」，处置人去查网关日志；前者说「上游没回，我们不等了」，
    处置人要动 `agent_tool_timeout_seconds` 或去看那条 RPC 自己的传输超时。顶替成任何一个都把
    「一次挂起」与「一次报错」折成同一条曲线，而这两件事的修复动作毫无交集。
    `steps_exhausted` 是第三个近邻也不并进来——那一格是我们自己收尾的，旋钮在
    `agent_max_tool_calls`（`nodes.py` 的 `_TOOL_CODES` 那节写的正是这条分界）。

    `mcp_server_unavailable`（P8 第三轮 任务 6）是**第四个近邻，同样不并进来**，而且它和上面三枚
    不同轴：那三枚说的都是「某一跳的结果」，这一枚说的是「那一跳根本没发生」——
    配置里声明了这台 server 而它没连上，于是 `AGENT_MCP_ALLOWED_TOOLS` 里以它开头的那 N 行
    **全部空转**，模型连「有这枚工具」都不知道，因此永远不会产 `tool_unavailable`。
    处置人也换一个：`tool_unavailable` 查网关，这一枚查 `AGENT_MCP_SERVERS` 与那台进程还活着吗。
    顶替成 `tool_unavailable` 的代价是把「压根没接上」画进「接上了但上游报错」那条曲线，
    而后者是运维唯一还能从工具账里翻页核对的码（`rules/agent.md`「两闸两码」同一族）。
    """
    assert {code.value for code in GenerationCode} == {
        "model_fallback",
        "context_shrunk",
        "citation_marker_dangling",
        "tool_unavailable",
        "tool_timed_out",
        "tool_arguments_rejected",
        "tool_output_truncated",
        "duplicate_tool_call",
        "steps_exhausted",
        "business_data_simulated",
        "facts_truncated",
        "facts_dropped",
        "kb_no_hits",
        "kb_citations_dropped",
        "history_dropped",
        "history_truncated",
        "mcp_server_unavailable",
    }


def test_an_unresolved_internal_query_is_still_a_spoken_refusal() -> None:
    """`tool_queries_unresolved` 进 `SPOKEN_REFUSALS`：它的正文是我们写的话术，不是半截答案。

    它与 `stream_aborted` 落在分界的两侧——后者带的是模型真吐出来的那半截（往往正是答案），
    前者一个字都没有。分错侧的两种坏法对称：把半截当话术整条丢掉，或把话术当正文渲染成
    「看起来是模型答的」，后者还会让降级痕迹在答案里消失。
    """
    reason = RefusalReason.TOOL_QUERIES_UNRESOLVED

    assert reason in SPOKEN_REFUSALS
    outcome = AnswerOutcome(content="内部系统查询没有及时返回。", refusal_reason=reason)
    assert outcome.is_refusal is True
    assert outcome.is_degraded is True


def test_every_code_fits_the_refusal_column() -> None:
    """`refusal_reason` 是 `String(64)`：超宽在 MySQL 上是 1406，在 SQLite 上**什么都不发生**。

    后者才是这条用例存在的理由——测试全绿而上线第一次落库就炸，故障还会指向插入语句而不是
    那个新加的枚举成员。
    """
    column = QaMessage.__table__.columns["refusal_reason"]

    assert column.type.length == 64
    for reason in RefusalReason:
        assert len(reason.value) <= 64, reason
    for code in GenerationCode:
        assert len(code.value) <= 64, code


def test_only_the_spoken_codes_render_as_a_refusal() -> None:
    """`stream_aborted` 带的是模型**真吐出来**的半截正文，不能按拒答渲染。

    把它并进那一组，前端的选项就只剩「整条丢掉」；而丢掉的那半截往往是问题真正的答案。
    正对照是同一批里其余五条——证明分界不是「恒真」。
    """
    aborted = AnswerOutcome(
        content="报销需要发票，另外", refusal_reason=RefusalReason.STREAM_ABORTED
    )
    exhausted = AnswerOutcome(
        content="生成服务暂时不可用。", refusal_reason=RefusalReason.MODEL_EXHAUSTED
    )

    assert aborted.is_refusal is False
    assert aborted.content == "报销需要发票，另外"
    assert exhausted.is_refusal is True
    assert frozenset(set(RefusalReason) - {RefusalReason.STREAM_ABORTED}) == SPOKEN_REFUSALS


def test_being_degraded_has_exactly_one_source_of_truth() -> None:
    """`is_degraded` 是派生的，构造期不接受它。

    两个字段（布尔 + 码元组）迟早出现「codes 非空而 is_degraded=False」——那是看板上一条
    永远不会亮的降级曲线。反向对照：一条码都没有、也没拒答时它必须是 False，
    否则「degraded 恒真」同样能通过前一半断言。
    """
    assert "is_degraded" not in {item.name for item in dataclasses.fields(AnswerOutcome)}
    with pytest.raises(TypeError, match="is_degraded"):
        AnswerOutcome(content="答案", is_degraded=True)  # type: ignore[call-arg]

    assert AnswerOutcome(content="答案").is_degraded is False
    assert AnswerOutcome(content="答案", degraded_codes=("context_shrunk",)).is_degraded is True
    assert (
        AnswerOutcome(content="答案", refusal_reason=RefusalReason.NO_RELEVANT_SOURCES).is_degraded
        is True
    )


def test_citation_numbers_have_to_be_dense_from_one() -> None:
    """编号断档就是「角标指向一个不存在的来源」，而那是答案里唯一可数的东西。

    这条不变式由循环装配产出（`prompt.build_prompt`），正是下一次改动最容易破掉的形状：
    留原号（跳过被裁的那条）在结构上完全自洽，只有这个构造期闸门看得见它。
    """
    AnswerOutcome(content="答案", citations=(_citation(1), _citation(2)))  # 正对照
    with pytest.raises(ValueError, match="稠密"):
        AnswerOutcome(content="答案", citations=(_citation(1), _citation(3)))
    with pytest.raises(ValueError, match="稠密"):
        AnswerOutcome(content="答案", citations=(_citation(2), _citation(3)))


def test_the_citation_payload_keeps_the_display_columns_and_drops_the_digest() -> None:
    """展示列齐备（引用要能答「跳到第几页」），内部身份列不进响应体。

    `text_sha256` 是引用闸的判据；把它抄进 `citations` JSON 等于让响应体携带一行数据的
    内部指纹，而 P6 从来不需要它。`text` 同理——答案正文已经是模型的话，不带原文。
    """
    row = AnswerCitation.numbered(_source(section_path="报销/差旅", page_start=3, page_end=4), 3)

    assert row.number == 3
    assert row.chunk_id == 101 and row.document_id == 11 and row.version_id == 21
    assert row.title == "差旅制度" and row.page_start == 3 and row.page_end == 4
    assert row.as_row()["section_path"] == "报销/差旅"
    assert "text" not in row.as_row()
    assert "text_sha256" not in row.as_row()


def test_unmeasured_counts_stay_none_instead_of_becoming_zero() -> None:
    """`tokens_*` 与 `latency_ms` 三列都可空，「没记到」写 `None`。

    写 0 会把「上游没回 usage」伪装成「这次调用免费」——账单对不上时最先被排除的假设正是
    它。正对照是给了数就照原样落列，证明不是恒为 None。
    """
    blank = AnswerOutcome(content="答案", requested_model="qwen-max").column_values()
    counted = AnswerOutcome(
        content="答案", tokens_input=11, tokens_output=7, latency_ms=1
    ).column_values()

    assert blank["tokens_input"] is None
    assert blank["tokens_output"] is None
    assert blank["latency_ms"] is None
    assert (counted["tokens_input"], counted["tokens_output"], counted["latency_ms"]) == (11, 7, 1)


def test_the_model_that_answered_is_recorded_separately_from_the_one_requested() -> None:
    """两列分开是为了「降级」这件事在库里可见；拿链首顶替 `model` 就把它抹掉了。

    整条链没跑成时两列各是「以为在用谁 / 实际谁都没跑」，所以 `model` 仍是 `None`。
    `requested_model` 为空串时落 `None` 而不是空串：那一列是 `String(128)` 可空，
    空串会让后台的筛选条件多出一个「既不是任何模型、也不是没记到」的第三种状态。
    """
    settled = AnswerOutcome(
        content="答案", requested_model="qwen-max", model="qwen-plus"
    ).column_values()
    refused = AnswerOutcome(content="答案", requested_model="qwen-max").column_values()
    unknown = AnswerOutcome(content="答案").column_values()

    assert (settled["requested_model"], settled["model"]) == ("qwen-max", "qwen-plus")
    assert (refused["requested_model"], refused["model"]) == ("qwen-max", None)
    assert (unknown["requested_model"], unknown["model"]) == (None, None)


def test_the_citations_column_gets_a_plain_list_of_dicts() -> None:
    """`citations` 交出去的是 `list[dict]`，不是元组套对象。

    那一列是 JSON：`tuple` 在 pymysql 的 JSON 编码器里不是合法输入形状，而 dataclass 实例
    会被整个 `str()` 进去——落进去的是一行 `<AnswerCitation object at 0x…>`，读的时候才炸。
    元组那半边也有代价：JSON 里没有元组，序列化成数组后再也认不出它原本是哪种。
    """
    rows = AnswerOutcome(content="答案", citations=(_citation(1), _citation(2))).column_values()[
        "citations"
    ]

    assert isinstance(rows, list)
    assert all(isinstance(row, dict) for row in rows)
    assert [row["number"] for row in rows] == [1, 2]
    assert rows[0]["chunk_id"] == 101


def test_the_outcome_is_immutable_and_carries_no_session_knowledge() -> None:
    """frozen 且没有会话字段：本层不知道会话存在（落库与归属属 P6）。

    可变会让 `settle` 交出去之后仍被下游改写，而 `latency_ms` / `is_degraded` 这套账
    必须在结算那一刻定格。`test_the_produced_columns_...` 已断过列，这条断的是**属性面**——
    有人加一个 `session_id` 字段而忘了加列，只查列名集合的那条看不见。
    """
    outcome = AnswerOutcome(content="答案")

    with pytest.raises(dataclasses.FrozenInstanceError):
        outcome.content = "改了"  # type: ignore[misc]
    for stray in ("session_id", "tenant_id", "role", "created_at"):
        assert not hasattr(outcome, stray), stray
