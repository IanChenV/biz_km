"""`kb_search`：交回的是**来源**而不是结论，以及两条「没给来源」为什么必须逐字同形。

这个工具与 `expense.py` / `order.py` 是**反面**形状：那两个的 `facts` 是结论而 `citations`
恒空（定案 9，业务结论不可角标化），这一个的 `citations` 是产物而 `facts` 恒空。所以本文件
头两条断的就是这两个键的方向没写反——`ToolResult` 允许两边都填，一旦有人把检索正文也塞进
`facts`，它就会以「不可引用的业务事实」进最终提示，那段库里真实存在的正文从此带不上角标。

四条会写歪的口径，各有用例：

1. **零命中与引用全被摘必须说同一句话**（用例 6）。分开说的那一句「召回 N 条但被权限复核
   摘掉」是一个**文档存在性 oracle**：模型一轮能换几个问题问下去，从码与文本的差别里读出
   「这份文档存在但我看不见」。与 `mock.py` 破口 B（别人的订单号返回未命中而非报错）同族
   推理。两条分支因此只有**码**不同（`kb_no_hits` 该查库里有没有内容，`kb_citations_dropped`
   该查授权与 `is_active`，处置人不同），文本逐字相同。
2. **只把「索引挂了」折成上游失败**（用例 8 / 9）。`RetrievalConfigError` 照冒——那是装配
   错（运维该改配置），折进 `tool_unavailable` 就是让回灌话术替它撒谎，一条配置错永远查不出来。
3. **`profile` 传到检索入口要能在结果上看出来**（用例 13）。`ask.py` 写明生产读路径漏传
   **不报错**，表现是某个库把条数调成 3 而线上仍交 5 条——只断「参数传了」挡不住漏传。
4. **正文里的换行不能伪造出一条额外记录**（用例 16）。`Citation.text` 与 `title` 都是用户
   上传的内容（R8），而「头部两行 + 一条来源一行」这个形状是 ⑤ 与人都要读的。同一个形状还有
   两侧：正文自带的 `【来源】` 要去毒（计数按**出现次数**、不只是行首），头部两行自己不许带记号
   或分隔符——否则那句讲格式的话就在给自己数出一条证据。

夹具与 `tests/test_generation_answer.py` 同形（真检索 + 真 `load_citations`，替身只顶在
`search` 那一面），但 `_plant` 与预算**不外提**：那边两个预算常量依赖它自己的 `_text()`，
抽出来会造出「改 A 文件的正文长度就把 B 文件的预算断言弄红」的隐式耦合。稀疏路与稠密路这里
给的是**同序**命中（那边刻意给反序以驱动 RRF）——本文件断的是「记录序 == 引用序」，两条路
给反序会让候选序变成融合层的平局裁决，而那不是本轮的被测物。
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.orm import Session

from kb.db.models.enums import PrincipalType
from kb.domain.model_profile import ModelProfile
from kb.llm.policy import RetryPolicy
from kb.services.agent.context import ActorContext
from kb.services.agent.tool import ToolArgumentError, ToolExecutionError, ToolRegistry
from kb.services.agent.tools.clamp import CLAMP_NOTE
from kb.services.agent.tools.kb_search import MAX_QUERY_CHARS, KbSearchTool
from kb.services.retrieval.citations import DropReason, text_digest
from kb.services.retrieval.config import RetrievalConfig
from kb.services.retrieval.errors import RetrievalConfigError
from kb.services.retrieval.principals import PrincipalView
from stubs import (
    DIM,
    MODEL,
    SearchStub,
    StubEmbedder,
    embedding_spec,
    identity_reranker,
    plant_vectorizable,
    search_hit,
)

QUERY = "差旅报销要什么材料"
#: 与 `plant_vectorizable` 的授权对得上，否则第一道闸就把召回摘干净了
REFS = ("department:3", "everyone:*")
USER = 9
TITLE = "报销制度"
#: 三句会被逐字比对的话术：两条零证据分支共用同一句，所以只在常量处写一次
NO_EVIDENCE = "知识库检索：没有可用于回答这个问题的内容"
NO_HITS = "kb_no_hits"
CITATIONS_DROPPED = "kb_citations_dropped"
RERANK_UNAVAILABLE = "rerank_unavailable"
DENSE_UNAVAILABLE = "dense_unavailable"
TRUNCATED = "tool_output_truncated"


def _text(index: int) -> str:
    return f"差旅报销规则第{index}条：" + "需要提供发票原件与审批单据。" * 2


def _plant(session: Session, count: int = 2, **kwargs: object) -> Any:
    """种一个「检索得到、引用也认」的世界（`plant_vectorizable` 造的是写块时的姿态）。"""
    world = plant_vectorizable(
        session,
        texts=tuple(_text(index) for index in range(1, count + 1)),
        grants=((PrincipalType.DEPARTMENT, "3"),),
        **kwargs,  # type: ignore[arg-type]
    )
    world.version.is_active = True
    for row in world.chunks:
        row.is_active = True
        row.text_sha256 = text_digest(row.text)
    session.flush()
    return world


def _rows(world: Any, order: list[Any] | None = None) -> list[dict[str, Any]]:
    """与真源对齐的命中：同一批 `chunk.id`、同一份正文、同一个摘要。"""
    return [
        search_hit(
            row.id,
            document_id=world.document.id,
            version_id=world.version.id,
            text=row.text,
            text_sha256=row.text_sha256,
        )
        for row in (world.chunks if order is None else order)
    ]


def _index(world: Any, rows: list[dict[str, Any]] | None = None) -> SearchStub:
    """两路**同序**（理由见模块 docstring 末段）。传 `[]` 即空召回。"""
    resolved = _rows(world) if rows is None else rows
    return SearchStub(dense=resolved, sparse=resolved)


def _profile(**overrides: object) -> ModelProfile:
    values: dict[str, object] = {
        "profile_id": "p4",
        "display_name": "工具用例档位",
        "llm_model": "qwen-max",
        "rerank_model": "gte-rerank-v2",
        "max_context_tokens": 4096,
        "max_output_tokens": 512,
    }
    values.update(overrides)
    return ModelProfile(**values)  # type: ignore[arg-type]


def _tool(index: SearchStub, **overrides: object) -> KbSearchTool:
    """构造一个够用的工具实例（不跑），给装配用例与只关心构造期的用例用。"""
    values: dict[str, object] = {
        "index": index,
        "embedder": StubEmbedder(spec=embedding_spec(), log=[]),
        "retry": RetryPolicy(max_attempts=1),
        "config": RetrievalConfig(expected_vector_dim=DIM, embedding_model=MODEL),
        "profile": _profile(),
        "max_chars": 4096,
        "reranker": identity_reranker(),
        "sleeper": lambda _: None,
        "rng": lambda: 0.5,
    }
    values.update(overrides)
    return KbSearchTool(**values)  # type: ignore[arg-type]


def _actor(session: Session, world: Any) -> ActorContext:
    return ActorContext(
        tenant_id=world.tenant.id,
        actor_user_id=USER,
        principal_view=PrincipalView(user_id=USER, refs=REFS, dept_ids=(3,), label_ids=()),
        request_id="req-1",
        session=session,
    )


def _searched(
    session: Session,
    world: Any,
    index: SearchStub,
    arguments: dict[str, Any],
    **overrides: object,
) -> Any:
    """跑一次工具，返回 `(ToolInvocation, SearchStub)`。

    过 `ToolRegistry` 而不是直调 `run`：`select` 那道运行期身份闸只在这条路上存在，
    绕过它就等于把用例 11 断的东西从被测面里拿掉。
    """
    resolved = ToolRegistry([_tool(index, **overrides)]).resolve("kb_search")
    assert resolved is not None
    return resolved.call(arguments, _actor(session, world)), index


def _result(
    session: Session,
    world: Any,
    index: SearchStub,
    arguments: dict[str, Any] | None = None,
    **overrides: object,
):
    """问一次，只返回 `ToolResult`。"""
    return _searched(session, world, index, arguments or {"query": QUERY}, **overrides)[0].result


# ------------------------------------------------------------------ 正常路径


def test_a_hit_ends_as_citable_rows_and_a_readable_record(db_session: Session) -> None:
    """两条命中 → 两条 `Citation`；文本是「两行头部 + 每条一行」，且零降级码。

    头部两行必须**在场且在最前**：`clamp_model_text` 砍尾，⑤ 与人都按这个前提读。
    """
    world = _plant(db_session)
    result = _result(db_session, world, _index(world))

    assert result.ok is True
    assert [item.chunk_id for item in result.citations] == [row.id for row in world.chunks]
    assert result.codes == ()
    lines = result.model_text.splitlines()
    assert lines[0] == "知识库检索：2 条来源"
    assert lines[1].startswith("以下是知识库原文")
    assert lines[2:] == [
        f"【来源】{TITLE}|{_text(1)}",
        f"【来源】{TITLE}|{_text(2)}",
    ]


def test_the_two_routes_are_what_asked_and_carry_the_tenant(db_session: Session) -> None:
    """一次问答 = 恰好两跳检索，两跳都带着这次查询的租户谓词。

    断的是**装配**而不是检索语义：工具若「顺手」为每条引用再回查一次索引，用户侧时延当场
    翻倍而答案完全正确，只有调用记录能看出来。第三条断言是租户边界——表达式里的 id 必须是
    actor 那个租户，写死成别的值在这份数据上是静默的（seeded 只有一个租户）。
    """
    world = _plant(db_session)
    invocation, index = _searched(db_session, world, _index(world), {"query": QUERY})

    assert invocation.result.ok is True
    assert index.calls == ["dense", "sparse"]
    for kwargs in index.kwargs:
        assert kwargs["filter"].startswith(f"tenant_id == {world.tenant.id}")
        assert "department:3" in kwargs["filter"]
    assert len({kwargs["limit"] for kwargs in index.kwargs}) == 1


def test_the_tool_hands_over_no_business_facts(db_session: Session) -> None:
    """`facts` 恒空而 `citations` 非空——方向写反就是一次静默的降级。

    把检索正文也塞进 `facts`，它就会以「不可引用的业务事实」进最终提示（定案 9 的那一栏），
    库里真实存在的正文从此带不上角标，而答案看起来完全正常。
    """
    world = _plant(db_session)
    result = _result(db_session, world, _index(world))

    assert result.facts == ()
    assert len(result.citations) == 2


def test_the_record_lines_are_ordered_as_the_citations_came_back(
    db_session: Session,
) -> None:
    """次序是检索给的次序，本层不重排也不编号。

    定案 1：决策步的文本**不带**角标编号——编号只由最终装配产生（`build_prompt`）。两处各排
    一次就会出现「模型说的 [2] 与答案里的 [2] 不是同一条」。这里把「进来的次序」写成断言，
    否则下一次「顺手按标题排个序」无人发现。
    """
    world = _plant(db_session)
    result = _result(db_session, world, _index(world, _rows(world, list(reversed(world.chunks)))))

    assert [item.chunk_id for item in result.citations] == [
        row.id for row in reversed(world.chunks)
    ]
    assert result.model_text.splitlines()[2:] == [
        f"【来源】{TITLE}|{_text(2)}",
        f"【来源】{TITLE}|{_text(1)}",
    ]
    assert "[1]" not in result.model_text


# ------------------------------------------------------------------ 两条「没给来源」


def test_a_zero_hit_search_reports_the_miss_and_stops_being_ok(db_session: Session) -> None:
    """空召回：`ok=False` + `kb_no_hits` + 一句中性话术，且不谎称「检索坏了」。

    正对照是同用例内的非空——把空集写成 `ok=True`，⑤ 就分不清「这条路没证据」与
    「这条路有证据」，而它据此决定要不要再规划一轮。
    """
    world = _plant(db_session)
    empty = _result(db_session, world, _index(world, []))
    full = _result(db_session, world, _index(world))

    assert empty.ok is False
    assert empty.codes == (NO_HITS,)
    assert empty.citations == ()
    assert empty.model_text == NO_EVIDENCE
    assert full.ok is True and full.codes == ()  # 正对照


def test_revoked_citations_say_exactly_what_a_miss_says(db_session: Session) -> None:
    """引用全被摘与零命中**逐字同形**，只有码不同。

    差异化的那句「召回 2 条但被权限复核摘掉」是一个文档存在性 oracle：它告诉模型「这里有
    一份文档，只是你不该看」。撤销用 `chunk.is_active=False` 制造（引用闸的第三道）。
    最后那条断言是这句话术的**内容**判据：文本里不许出现召回条数。
    """
    world = _plant(db_session)
    for row in world.chunks:
        row.is_active = False
    db_session.flush()

    revoked = _result(db_session, world, _index(world))
    empty = _result(db_session, world, _index(world, []))

    assert revoked.codes == (CITATIONS_DROPPED,)
    assert revoked.model_text == empty.model_text
    assert revoked.model_text == NO_EVIDENCE
    assert revoked.ok is False
    assert "2" not in revoked.model_text


def test_a_partly_revoked_batch_keeps_the_survivors_and_stays_ok(db_session: Session) -> None:
    """摘掉一条不等于「这条路没证据」：留下的照常交出去，且**不发**零证据码。

    全摘那一支在同用例里作反向对照，否则「只要 dropped 非空就发 `kb_citations_dropped`」
    这种写法也能过——而它把一半可用证据说成了零。
    """
    world = _plant(db_session)
    world.chunks[0].is_active = False
    db_session.flush()

    result = _result(db_session, world, _index(world))
    for row in world.chunks:
        row.is_active = False
    db_session.flush()
    gone = _result(db_session, world, _index(world))

    assert result.ok is True
    assert [item.ordinal for item in result.citations] == [1]
    assert result.codes == ()
    assert gone.codes == (CITATIONS_DROPPED,)  # 反向对照


# ------------------------------------------------------------------ 失败分派


def test_an_index_that_cannot_answer_becomes_an_upstream_failure(
    db_session: Session,
) -> None:
    """双路全挂 → `ToolExecutionError`（502 一族），由 ⑤ 的 tools 节点回灌固定话术。

    断的是**抛**而不是返回 `ok=False`：知识库不可用与「没查到」是两件事，折成一个形状就把
    基础设施故障说成了内容缺失——那是 `pipeline.py` 与 `answer.py` 一路在挡的错。
    注入的是 `MilvusException`：`search.py` 只翻译索引侧异常，塞一个裸 `RuntimeError` 会
    照冒，那条测的是「我们自己的 TypeError 不被披上上游外衣」，不是这一条。
    """
    from pymilvus.exceptions import MilvusException

    world = _plant(db_session)
    broken = SearchStub(dense=MilvusException(code=101), sparse=MilvusException(code=101))

    with pytest.raises(ToolExecutionError):
        _result(db_session, world, broken)

    # 正对照：同一份替身换成能答的，问题照旧跑通（否则「恒抛」也能过上面那两条）
    assert _result(db_session, world, _index(world)).ok is True


def test_a_misassembled_config_is_not_folded_into_a_tool_failure(
    db_session: Session,
) -> None:
    """维度对不上 → `RetrievalConfigError` **照冒**，不折进 `tool_unavailable`。

    `_reconcile` 挡的是装配错误（运维该改配置），回灌话术说的是「内部系统暂时没回」——
    把前者折进后者，一条配置错就永远查不出来，而模型还会礼貌地重试三次。
    `calls == []` 是这一条的第二半：对账排在任何一跳之前，坏配置不该先烧一次 embedding。
    """
    world = _plant(db_session)
    index = _index(world)

    with pytest.raises(RetrievalConfigError):
        _result(
            db_session,
            world,
            index,
            config=RetrievalConfig(expected_vector_dim=DIM + 2, embedding_model=MODEL),
        )
    assert index.calls == []


# ------------------------------------------------------------------ 参数闸（触网之前）


def test_an_overlong_query_is_refused_before_the_first_rpc(db_session: Session) -> None:
    """超长问题在**任何一跳之前**被拒：`RetrievalQuery` 对 text 没有长度上限。

    无界串会进 embedding RPC、进 BM25 表达式、进模型文本、进 `audit_log.detail`。判据是
    `>` 而不是 `>=`——「恰好等于上限」那条正对照是这条用例唯一说得清这个的地方。
    """
    world = _plant(db_session)

    over = _index(world)
    with pytest.raises(ToolArgumentError, match="过长"):
        _searched(db_session, world, over, {"query": "甲" * (MAX_QUERY_CHARS + 1)})
    assert over.calls == []

    edge = _index(world)
    assert _searched(db_session, world, edge, {"query": "甲" * MAX_QUERY_CHARS})[0].result.ok
    assert len(edge.calls) == 2


def test_a_blank_query_or_a_borrowed_identity_never_reaches_the_tool(
    db_session: Session,
) -> None:
    """空白问题、模型塞进来的 `user_id`、类型不对的值，三种都停在 `select` 且零次 RPC。

    定案 7 的运行期那一半：schema 里只有一个 `query`，所以身份**没有通道**；而通道被硬塞时
    必须拒而不是静默忽略——忽略就是一次「成功」的越权尝试。
    """
    world = _plant(db_session)
    index = _index(world)

    for arguments in ({"query": "   "}, {"query": QUERY, "user_id": USER}, {"query": 7}):
        with pytest.raises(ToolArgumentError):
            _searched(db_session, world, index, arguments)

    assert index.calls == []
    assert _searched(db_session, world, index, {"query": QUERY})[0].result.ok  # 正对照
    assert len(index.calls) == 2


def test_the_recorded_query_is_the_one_that_was_actually_searched(
    db_session: Session,
) -> None:
    """首尾空白折掉之后才限量、才进审计。

    `RetrievalQuery.create` 自己也会 strip，但那是**检索层**的规整；工具若不先 strip，
    长度闸与 `resolved_arguments` 读的就是模型写的那份带空白的串——一条审计行记着两个空格、
    一个刚好超限的问题被放行。
    """
    world = _plant(db_session)
    invocation = _searched(db_session, world, _index(world), {"query": f"  {QUERY}  "})[0]

    assert invocation.arguments == {"query": QUERY}
    assert invocation.result.resolved_arguments == {"query": QUERY}


# ------------------------------------------------------------------ 档位与降级透传


def test_the_profile_actually_narrows_the_rows_that_come_back(
    db_session: Session,
) -> None:
    """`profile` 真传到检索入口的证据：`rerank_top_n=1` 把两条引用压成一条。

    只断「参数传了」挡不住漏传（`ask.py` 写明漏传不报错），所以断结果条数与账目行。
    正对照是同用例内默认档位的 2 条。
    """
    world = _plant(db_session)

    narrowed = _result(db_session, world, _index(world), profile=_profile(rerank_top_n=1))
    default = _result(db_session, world, _index(world))

    assert [item.ordinal for item in narrowed.citations] == [0]
    assert narrowed.model_text.splitlines()[0] == "知识库检索：1 条来源"
    assert len(default.citations) == 2  # 正对照


def test_retrieval_degradations_pass_through_ahead_of_the_tools_own(
    db_session: Session,
) -> None:
    """检索层的 `DegradedReason` 原值透传，且排在本层自己的码**之前**。

    「本层没多加降级码」要有正对照，所以同一用例里先跑一条全绿的（`reranker` 在场）。
    次序不是美学：⑤ 把各工具的 codes 汇成一条 `degraded_codes`，运维读的是前几个。
    """
    world = _plant(db_session)
    plain = _result(db_session, world, _index(world))
    rerankless = _result(db_session, world, _index(world), reranker=None)

    assert plain.codes == ()  # 正对照
    assert rerankless.codes == (RERANK_UNAVAILABLE,)
    assert rerankless.ok is True  # 排序退回融合序不等于没证据


def test_a_degraded_path_keeps_both_codes_in_order(db_session: Session) -> None:
    """两条码都在，检索层那条排在**本层那条零证据码之前**。

    上一条例子只有一条码，写 `codes = (本层码,)` 的覆盖式赋值照样过。这条把两支同时拧坏，
    「透传」与「追加」才各自有反例。

    两种零证据形状各配一个**检索层真能产出上游码**的成因，这不是夹具偷懒，是被测的既有口径：
    `rerank_visible` 对空候选集**不发 RPC**（一次无意义的往返换不回任何次序，见该函数第一分支），
    所以「空召回 + 没配 reranker」只有一条码，拿它当「两条码」的反例会钉住一个不成立的形状。

    - 稠密路挂了、稀疏路空手 → `dense_unavailable` 在前，`kb_no_hits` 在后；
    - 召回了两条、引用全被摘 → `rerank_unavailable` 在前，`kb_citations_dropped` 在后。
    """
    from pymilvus.exceptions import MilvusException

    world = _plant(db_session)
    half = _result(db_session, world, SearchStub(dense=MilvusException(code=101), sparse=[]))
    assert half.codes == (DENSE_UNAVAILABLE, NO_HITS)
    assert half.ok is False

    for row in world.chunks:
        row.is_active = False
    db_session.flush()
    revoked = _result(db_session, world, _index(world), reranker=None)

    assert revoked.codes == (RERANK_UNAVAILABLE, CITATIONS_DROPPED)
    assert revoked.ok is False


# ------------------------------------------------------------------ 截断与不可信内容


def test_a_truncated_text_still_carries_every_citation(db_session: Session) -> None:
    """截的是**给模型的文本**，结构化 citations 恒完整，且必须发 `tool_output_truncated`。

    两件事各挡一种错：静默截断让模型用「我没看到」的语气回答一个「你没给它看」的问题；
    连 `citations` 一起截，最终装配就会引用一条模型从没见过的块。头部两行要仍在场。
    """
    world = _plant(db_session)
    result = _result(db_session, world, _index(world), max_chars=120)

    assert result.codes == (TRUNCATED,)
    assert len(result.citations) == 2
    assert result.model_text.endswith(CLAMP_NOTE)
    assert result.model_text.startswith("知识库检索：2 条来源")


def test_a_newline_in_the_source_cannot_forge_an_extra_record(db_session: Session) -> None:
    """正文与标题里的换行折成空格：一条来源恒占一行。

    `Citation.text` / `title` 都是用户上传的内容（R8）。不折的话，一个带空行的段落会让
    「一条记录」在文本里长成三条，而 `【来源】` 的行数就是模型与 ⑤ 数到的证据条数。
    标题里的 `|` 也折——它坐在分隔符**之前**，是这一行的主语；正文里的 `|` 原样保留，
    它在分隔符之后且不参与任何切分（改写正文比折掉标题一个字符更糟）。
    """
    world = _plant(db_session)
    body = "第一条\n\n第二行  还有一行 x|y"
    world.chunks[0].text = body
    world.chunks[0].text_sha256 = text_digest(body)
    world.document.title = f"报销|制度\n{2026}"
    db_session.flush()

    result = _result(db_session, world, _index(world, _rows(world, world.chunks[:1])))
    lines = result.model_text.splitlines()

    assert result.model_text.count("【来源】") == 1
    assert lines[2] == "【来源】报销 制度 2026|第一条 第二行 还有一行 x|y"
    # 结构化产物不受渲染影响：那才是进答案的引用，正文必须逐字是库里那份
    assert result.citations[0].text == body


def test_a_body_that_already_quotes_the_mark_forges_no_extra_record(
    db_session: Session,
) -> None:
    """正文写着 `【来源】` 时，文本里仍然只有我们发的那一个记号。

    计数按的是**出现次数**而不只是行首，所以一份写着「本制度按【来源】分级归档」的知识库正文，
    不去毒就凭空多出一条证据。这一支比零命中那条更坏：撒谎的方向是「有」，答案看起来更充实，
    因此没有任何一侧觉得不对。去毒是**替换而不是删除**——`【重要】` 是库里正常的中文排版，
    删括号会改写用户正文，而这一层需要的只是「没有东西可能被数成一条记录」。
    """
    world = _plant(db_session)
    body = "本制度按【来源】分级归档。【重要】附件另存。"
    world.chunks[0].text = body
    world.chunks[0].text_sha256 = text_digest(body)
    db_session.flush()

    result = _result(db_session, world, _index(world, _rows(world, world.chunks[:1])))

    assert result.model_text.count("【来源】") == 1
    assert result.model_text.splitlines()[2] == (
        f"【来源】{TITLE}|本制度按[来源]分级归档。[重要]附件另存。"
    )
    # 正对照：同一次问答里另一条正文没有记号，它一个字符都不该被改写
    clean = _result(db_session, world, _index(world, _rows(world, world.chunks[1:])))
    assert clean.model_text.splitlines()[2] == f"【来源】{TITLE}|{_text(2)}"
    # 结构化产物照旧是库里那份：去毒只管「给模型的文本」，引用正文不许被改写
    assert result.citations[0].text == body


def test_the_two_head_lines_do_not_themselves_look_like_a_record(db_session: Session) -> None:
    """头部两行里既没有行记号也没有分隔符：数行数的那把尺子不能量到自己。

    第二行讲的是「竖线之前是标题」这套格式，它自己要带着符号，一条来源就说明成两条——正是这个
    工具在挡的那类形状（模块 docstring 第 6 条）。所以那句话用的是「竖线」这个**词**。
    第一行是条数锚点，带竖线会让按 `|` 切字段的下游多切出一段。
    """
    world = _plant(db_session)
    result = _result(db_session, world, _index(world))
    head = result.model_text.splitlines()[:2]

    assert head[0] == "知识库检索：2 条来源"
    assert head[1].startswith("以下是知识库原文")
    for line in head:
        assert "|" not in line
        assert "【" not in line
        assert "】" not in line
    # 正对照：记号只在记录行首出现，条数与 citations 因此对得上
    assert result.model_text.count("【来源】") == len(result.citations)


# ------------------------------------------------------------------ 观测缝（P5-②）


def test_the_tool_fans_drops_and_embeds_out_one_event_apiece(db_session: Session) -> None:
    """三块里撤一块 → 每次调用发**一条**丢弃账与一条批账，两次调用累计成两条。

    `kb_search` 与 `generation.answer` 是同一个 `load_citations` 产出的**两个消费者**，
    而 agent 轮里 `kb_search` 常常是唯一那条检索路。只接 answer 侧的话，问答的丢弃分布
    整个消失而答案照出——看起来像「没有权限问题」，实际是没人发。

    两次调用是刻意要的：`on_drop` 若被写成「首个非空就缓存下来」（`self._dropped or=` 一类），
    单次调用完全正确，一个会话跑多次检索才会少发。累计而非重置也在这里断——
    折成 set 的话「丢了 1 条」与「丢了 400 条」在出口上同形（定案 8）。
    """
    world = _plant(db_session, count=3)
    revoked = world.chunks[2]
    revoked.is_active = False
    db_session.flush()
    dropped: list[Any] = []
    batches: list[Any] = []
    tool = _tool(
        _index(world),
        on_drop=dropped.append,
        on_embed=batches.append,
    )
    resolved = ToolRegistry([tool]).resolve("kb_search")
    assert resolved is not None

    for _ in range(2):
        assert resolved.call({"query": QUERY}, _actor(db_session, world)).result.ok is True

    assert [(item.chunk_id, item.reason) for item in dropped] == [
        (revoked.id, DropReason.CHUNK_INACTIVE),
        (revoked.id, DropReason.CHUNK_INACTIVE),
    ]
    assert [item.batch_index for item in batches] == [0, 0]
    assert [item.batch_size for item in batches] == [1, 1]


def test_an_unwired_tool_writes_nothing(
    db_session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    """不注入缝时一个字都不往外写（清单 5）。

    本轮改的是「能不能拿到账」，不是「默认就发」。测试期的 stdout 混进账行之后，采集端接上
    就再没人分得清哪一行的出处是生产——`test_observability_wiring.py` 在 answer 侧钉的是
    同一件事，这里钉的是工具侧，因为两处是各自独立的注入点。
    """
    world = _plant(db_session, count=3)
    world.chunks[2].is_active = False
    db_session.flush()

    result = _result(db_session, world, _index(world))

    assert result.ok is True
    assert capsys.readouterr().out == ""


# ------------------------------------------------------------------ 声明与构造期


def test_the_tool_declares_one_query_and_no_identity_field(db_session: Session) -> None:
    """schema 只有一个 `query`（定案 7），且注册期闸门认它。

    多给一个 `kb_ids` 就是把租户与授权边界交给模型填。注册本身是正对照：身份闸若写坏了，
    「这个工具注册不上」与「这个工具不越权」在只查拒的那几条用例里长得一样。
    """
    registry = ToolRegistry([_tool(SearchStub(dense=[], sparse=[]))])
    resolved = registry.resolve("kb_search")
    assert resolved is not None

    assert resolved.spec.name == "kb_search"
    assert tuple(resolved.spec.parameters) == ("query",)
    assert resolved.spec.required == ("query",)
    assert len(registry) == 1
    assert registry.payloads() == [resolved.spec.payload()]


def test_a_budget_below_the_note_is_refused_at_construction() -> None:
    """限量小到装不下截断话术时在构造期就拒（`clamp.py` 的下限）。

    放行它的下场是「每条工具结果都只剩同一句话」——看起来像知识库空了，成因是一行配置。
    另外 `config` / `profile` 是必填：给它们默认值就是留了「忘传也能跑」的形状，
    而 `ask.py` 写明漏传 `profile` **不报错**。
    """
    import inspect

    with pytest.raises(ValueError, match="agent_tool_result_max_chars"):
        _tool(SearchStub(dense=[], sparse=[]), max_chars=8)

    required = {
        name
        for name, parameter in inspect.signature(KbSearchTool.__init__).parameters.items()
        if parameter.default is inspect.Parameter.empty
    }
    assert {"config", "profile", "max_chars"} <= required
