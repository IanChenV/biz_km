"""问答编排：哪些失败变成拒答、哪些必须上抛，以及那条账怎么结。

`answer()` 是拒答分支表的**唯一**执行点，所以这个文件表里的每一行都得有一条用例。
表里最容易塌在一起的是前三行——「没召回到」「引用被摘掉」「索引挂了」在响应体上是三种
完全不同的东西（200 无来源 / 200 带降级 / 502），而它们的**代码形状**都是「提前返回」。
把 `RetrievalUnavailableError` 并进拒答，测试仍然全绿，用户读到的是「知识库里没有这篇」，
运维看到的是零告警。下面每条负断言都配一个同用例内的正对照，挡的就是这种「恒走那一支」。

三层真跑，只有最后一跳是替身：检索走真的 `retrieve_by_text`（`SearchStub` 顶在 Milvus 的
`search` 面上），引用走真的 `load_citations`（断言打在 SQLite 的 `chunk` / `document_acl` 行上），
提示装配走真的 `build_prompt`。因此夹具里 `search_hit` 的 `text` 与 `text_sha256` 必须**对齐到
库里那一行**——不对齐的话引用闸第一步就把每条召回摘掉，`all_citations_dropped` 会变成每条
用例的下场，那正是「测试替身造出一个假世界」的形状。
"""

from __future__ import annotations

import ast
from importlib import import_module
from pathlib import Path

import httpx
import openai
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kb.db.models import QaMessage
from kb.db.models.enums import PrincipalType
from kb.domain.model_profile import ModelProfile
from kb.llm.call import ModelCallError
from kb.llm.policy import Action, RetryPolicy, TimeoutPolicy
from kb.services.generation import (
    GenerationCode,
    GenerationUnavailableError,
    RefusalReason,
    answer,
)
from kb.services.generation.outcome import PRODUCED_COLUMNS, AnswerOutcome
from kb.services.generation.prompt import PriorTurn
from kb.services.retrieval.citations import text_digest
from kb.services.retrieval.config import RetrievalConfig
from kb.services.retrieval.errors import RetrievalUnavailableError
from kb.services.retrieval.principals import PrincipalView
from kb.services.retrieval.trace import (
    Attribution,
    RetrievalTrace,
    TraceStage,
    attribute_chunk,
)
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

#: 要往**模块命名空间**上换 `stream_chat`（见用它的那条用例），而 `from kb.services.generation
#: import answer` 拿到的是函数——`__init__.py` 把子模块名 `answer` 重新绑定成了那个出口函数，
#: `import kb.services.generation.answer as m` 走 `getattr` 也拿到函数。只有 `import_module`
#: 返回 `sys.modules` 里的那个模块对象。
#: 定案 2 之后那个名字住在 `complete` 上（分派表搬过去了），补丁跟着搬家。
#: `test_generation_complete.py` 有一条用例断 `answer` 模块**不再**持有它，
#: 挡的就是「打在旧模块上、静默失效」的错法。
complete_module = import_module("kb.services.generation.complete")

QUESTION = "差旅报销要什么材料"
#: 主体集合与 `plant_vectorizable` 的授权要对得上，否则第二道闸就把召回摘干净了
REFS = ("department:3", "everyone:*")
PRIMARY = "qwen-max"
FALLBACK = "qwen-plus"

#: 指令 + 问题 + 封装 ≈ 206 token，一条 68 字的正文块 ≈ 60 token（实测值，见 CLAUDE.md 的
#: 估算口径）。下面的预算都按这个量级取整，图的是「一眼看得出留了几条的位置」，不是精确复算。
#: 取 295 的判据是 `206 + 60 <= 295 < 206 + 60 + 60`：装得下第 1 条、装不下第 2 条。
#: Agentic 轮改了 `_INSTRUCTION`（加了「业务事实」那一句），指令从 134 涨到 189；
#: 这个数跟着从 240 抬到 295，抬的是指令的涨幅，不是重新选一个预算。
TIGHT_BUDGET = 295
ROOMY_BUDGET = 4096


def _text(index: int) -> str:
    return f"差旅报销规则第{index}条：" + "需要提供发票原件与审批单据。" * 2


def _profile(budget: int = ROOMY_BUDGET, **overrides: object) -> ModelProfile:
    """`chat_token_budget` 是派生属性，所以预算要靠两个上限凑出来。

    不直接给 `chat_token_budget`：那个「字段」不存在，写出来就是往档位上发明一个入口，
    而预算的正确读法只有一处（`max_context_tokens - max_output_tokens`）。
    """
    values: dict[str, object] = {
        "profile_id": "p4",
        "display_name": "生成用例档位",
        "llm_model": PRIMARY,
        "rerank_model": "gte-rerank-v2",
        "max_context_tokens": budget + 512,
        "max_output_tokens": 512,
        "fallback_llm_model": FALLBACK,
    }
    values.update(overrides)
    return ModelProfile(**values)  # type: ignore[arg-type]


def _view(refs: tuple[str, ...] = REFS) -> PrincipalView:
    return PrincipalView(user_id=9, refs=refs, dept_ids=(3,), label_ids=())


def _plant(session: Session, count: int = 2, **kwargs: object) -> object:
    """种一个「检索得到、引用也认」的世界。

    `plant_vectorizable` 造出的是**写块的姿态**（`chunk.is_active=False`、摘要为占位串、
    版本行也未生效），不是**可召回的姿态**。引用闸的第三、四、七道分别盯这三件事，
    少修一处就按 `chunk_inactive` / `version_inactive` / `text_drift` 把每一条召回摘掉，
    于是本文件每条用例都落到 `all_citations_dropped` 那一支上——那一支是有的（见
    `test_citations_the_truth_source_rejected_are_a_different_refusal`），但它必须是**一次
    刻意制造的撤销**，而不是夹具忘了对齐。
    """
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


def _index(world: object, *, active: bool = True, **kwargs: object) -> SearchStub:
    """召回结果与真源对齐：同一批 `chunk.id`、同一份正文、同一个摘要。"""
    if not active:
        return SearchStub(dense=[], sparse=[])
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
    return SearchStub(dense=hits, sparse=hits[::-1], **kwargs)  # type: ignore[arg-type]


def _answer(
    session: Session,
    world: object,
    *,
    chat: ChatStub,
    index: SearchStub | None = None,
    profile: ModelProfile | None = None,
    reranker: object = None,
    **kwargs: object,
) -> object:
    """把 `answer` 的十余个必填参数收在一处，好让每条用例只写它要偏离的那一项。"""
    timeout = kwargs.pop("timeout", None) or TimeoutPolicy(
        connect_seconds=5.0,
        first_token_seconds=15.0,
        inter_chunk_seconds=10.0,
        total_budget_seconds=45.0,
    )
    clock = two_step_clock()
    return answer(
        str(kwargs.pop("question", QUESTION)),
        session=session,
        index=index if index is not None else _index(world),
        embedder=StubEmbedder(spec=embedding_spec(), log=[]),
        chat=chat,
        profile=profile if profile is not None else _profile(),
        principal_view=_view(),
        tenant_id=world.tenant.id,
        config=RetrievalConfig(expected_vector_dim=DIM, embedding_model=MODEL),
        retry=kwargs.pop("retry", None) or RetryPolicy(max_attempts=2),
        embed_retry=kwargs.pop("embed_retry", None) or RetryPolicy(max_attempts=1),
        timeout=timeout,  # type: ignore[arg-type]
        reranker=reranker,  # type: ignore[arg-type]
        clock=clock,  # type: ignore[arg-type]
        sleeper=lambda _: None,
        rng=lambda: 0.5,
        **kwargs,  # type: ignore[arg-type]
    )


def _status_error(cls: type[openai.APIStatusError], status: int) -> openai.APIStatusError:
    response = httpx.Response(
        status,
        request=httpx.Request("POST", "https://example.test/chat/completions"),
        json={"error": {"message": "upstream said"}},
    )
    return cls("upstream said", response=response, body=None)


# ------------------------------------------------------------------ 正常路径


def test_a_question_ends_as_a_cited_answer(db_session: Session) -> None:
    """一条正常答案该有的东西：稠密编号、实际模型、计费数、 latency，以及**零降级**。

    这是全文件的正对照——`reranker` 给了就不带 `rerank_unavailable`，因此「降级码只来自
    真实发生的降级」这件事在这一条上第一次成立。`qa_message` 表必须还是空的：本轮不落库，
    谁在这里顺手 `session.add(QaMessage(...))` 就越了 P6 的界（而这条断言是唯一会当场
    发现它的地方）。
    """
    world = _plant(db_session)
    chat = ChatStub(
        {
            PRIMARY: [
                [
                    ChatChunk(usage_metadata={"input_tokens": 11, "output_tokens": 7}),
                    ChatChunk("报销需要发票原件 [1]，"),
                    ChatChunk("时限见第 1 条 [2]。"),
                ]
            ]
        }
    )

    outcome = _answer(db_session, world, chat=chat, reranker=identity_reranker())

    assert outcome.content == "报销需要发票原件 [1]，时限见第 1 条 [2]。"
    assert outcome.is_refusal is False
    assert outcome.is_degraded is False
    assert outcome.degraded_codes == ()
    assert outcome.refusal_reason is None
    assert [item.number for item in outcome.citations] == [1, 2]
    assert [item.chunk_id for item in outcome.citations] == [row.id for row in world.chunks]
    assert (outcome.requested_model, outcome.model) == (PRIMARY, PRIMARY)
    assert (outcome.tokens_input, outcome.tokens_output) == (11, 7)
    assert outcome.latency_ms == 2000
    assert chat.opens == 1

    assert outcome.column_values().keys() == PRODUCED_COLUMNS
    assert db_session.scalar(select(func.count()).select_from(QaMessage)) == 0


def test_the_prompt_hands_the_model_the_rows_the_citations_point_at(db_session: Session) -> None:
    """提示里的 `[n]` 与交回去的 `citations[n]` 必须是同一次装配的产物。

    断在开流那一刻的 messages 上而不是断在 `build_prompt` 的返回值上：编排完全可以拼完一份
    提示、又交出另一份来源列表（两处各 `enumerate` 一遍），那在两边各自都自洽，而用户在答案里
    点 [2] 打开的是第 3 篇。同时断正文逐字进提示——引用闸刚验过的身份不该在装配时被改写。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[ChatChunk("按制度走 [1]。")]]})

    outcome = _answer(db_session, world, chat=chat, reranker=identity_reranker())
    model, messages = chat.calls[0]
    system = messages[0].content

    assert model == PRIMARY
    assert messages[1].content == QUESTION
    assert "[1] 来源：" in system and "[2] 来源：" in system
    for row, citation in zip(world.chunks, outcome.citations, strict=True):
        assert row.text in system
        assert f"[{citation.number}] 来源：" in system
    assert world.document.title in system


# ------------------------------------------------------------------ 拒答分支表


def test_a_prior_turn_reaches_the_model_as_its_own_pair_of_messages(
    db_session: Session,
) -> None:
    """记忆甲的贯通性：读回来的那一轮以**两条真消息**进模型，并落在本轮问题之前。

    断在开流那一刻的 messages 上（与上面那条同法）：`answer()` 到 `build_prompt()` 之间隔着
    `complete()`，中间任何一处漏传参都是默认值 `()`，测试若只断 `build_prompt` 自己会全绿
    而线上一个字的历史都没给——那正是本轮立项要修的形状。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[ChatChunk("八百元 [1]。")]]})
    history = (PriorTurn(question="报销上限多少", answer="上限是八百元。"),)

    outcome = _answer(db_session, world, chat=chat, reranker=identity_reranker(), history=history)
    _, messages = chat.calls[0]

    assert [message.role.value for message in messages] == [
        "system",
        "user",
        "assistant",
        "user",
    ]
    assert messages[1].content == "报销上限多少"
    assert messages[2].content == "上限是八百元。"
    assert messages[3].content == QUESTION
    # 给到了历史就不该有留痕：`history_dropped` 只在真丢了那一轮时发
    assert outcome.degraded_codes == ()


def test_the_prompt_without_history_is_byte_identical_to_the_lane_before_it(
    db_session: Session,
) -> None:
    """不传历史时提示形状必须与加这一族之前**逐字节相同**（默认形状守恒）。

    这一发的价值不在「历史为空也能跑」，而在挡住「装配处顺手往 system 里加一句历史说明」——
    那会让每一发问答的提示都变，而 `make test` 里没有别的用例会注意到。断的是消息条数与
    逐条正文，不是估算 token：后者会随指令文案变，而这条要挡的恰恰是文案之外的形状改动。
    """
    world = _plant(db_session)
    bare = ChatStub({PRIMARY: [[ChatChunk("按制度走 [1]。")]]})
    empty = ChatStub({PRIMARY: [[ChatChunk("按制度走 [1]。")]]})

    _answer(db_session, world, chat=bare, reranker=identity_reranker())
    _answer(db_session, world, chat=empty, reranker=identity_reranker(), history=())

    assert [(message.role.value, message.content) for message in empty.calls[0][1]] == [
        (message.role.value, message.content) for message in bare.calls[0][1]
    ]
    assert [message.role.value for message in bare.calls[0][1]] == ["system", "user"]


def test_a_history_turn_that_could_not_fit_is_said_on_the_answer(
    db_session: Session,
) -> None:
    """历史被挤掉必须在 `degraded_codes` 里留痕，且**不顶替** `context_shrunk`。

    「关联性为 0」是用户报的症状，而它在库里的唯一去处就是这一格。没有码，替身级全绿与线上
    从未回灌历史是同一个读数。预算取 `TIGHT_BUDGET`（装得下第一条来源、装不下别的），
    历史给一条超长答案——截半兜底在余量不足 `_HISTORY_CLIP_TOKENS` 时按丢弃处理，
    于是这一发的读数应当只有 `history_dropped`。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[ChatChunk("按制度走 [1]。")]]})
    history = (PriorTurn(question="上一问", answer="很长的旧答案。" * 900),)

    outcome = _answer(
        db_session,
        world,
        chat=chat,
        profile=_profile(budget=TIGHT_BUDGET),
        reranker=identity_reranker(),
        history=history,
    )

    assert "history_dropped" in outcome.degraded_codes
    assert "history_truncated" not in outcome.degraded_codes


def test_a_clipped_history_turn_reports_the_clip_and_not_the_drop(
    db_session: Session,
) -> None:
    """截半进场那一支必须发 `history_truncated` 而**不发** `history_dropped`。

    上一发只断丢弃码，于是「截半码有没有人发」在全仓零证据（变异复验 C1：把两枚并成一枚
    `history_dropped`，两发现有的用例逐字绿，2026-12-18）。合并的代价是丢旋钮——丢弃指向
    `HISTORY_MAX_TURNS` 与 `_HISTORY_TOKEN_CAP`，截半指向 `_HISTORY_CLIP_TOKENS`，而规矩 10
    要的是「码能指出该动哪个旋钮」。

    断的不只是码：还要模型**真收到了半截正文**——若「截半」实为「截成空」，两枚码的读数
    与上一发完全相同，而那恰恰是这一支该被分开的原因。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[ChatChunk("按制度走 [1]。")]]})
    long_answer = "很长的旧答案。" * 900
    history = (PriorTurn(question="上一问", answer=long_answer),)

    outcome = _answer(db_session, world, chat=chat, reranker=identity_reranker(), history=history)
    _, messages = chat.calls[0]

    assert "history_truncated" in outcome.degraded_codes
    assert "history_dropped" not in outcome.degraded_codes
    assistant = next(message for message in messages if message.role.value == "assistant")
    assert assistant.content.startswith("很长的旧答案。")
    assert len(assistant.content) < len(long_answer)


def test_an_empty_recall_refuses_without_burning_a_model_call(db_session: Session) -> None:
    """空召回不是错误：话术 + `no_relevant_sources`，且不碰模型。

    正对照在 `test_the_profile_decides_how_many_sources_the_answer_gets`（同一份空索引换成
    有召回的世界就会开流）。这一条挡的是「把空召回也喂给模型」——那会让模型在零来源下照常
    作答，而指令刚说过「只能依据来源」。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[ChatChunk("编造的答案")]]})

    outcome = _answer(db_session, world, chat=chat, index=_index(world, active=False))

    assert outcome.refusal_reason is RefusalReason.NO_RELEVANT_SOURCES
    assert "没有找到" in outcome.content
    assert outcome.citations == ()
    assert outcome.model is None
    assert outcome.tokens_input is None
    assert chat.calls == []


def test_citations_the_truth_source_rejected_are_a_different_refusal(
    db_session: Session,
) -> None:
    """召回非空而引用全被摘掉 ⇒ `all_citations_dropped`，**不是** `no_relevant_sources`。

    两者的处置人不同：这一条要去查 ACL 与索引，那一条要去查知识库里到底有没有内容。
    世界是「索引里有行、真源里那行 `is_active=False`」——撤销窗口最日常的形状。
    """
    world = _plant(db_session)
    for row in world.chunks:
        row.is_active = False
    db_session.flush()
    chat = ChatStub({PRIMARY: [[ChatChunk("不该被调用")]]})

    outcome = _answer(db_session, world, chat=chat, reranker=identity_reranker())

    assert outcome.refusal_reason is RefusalReason.ALL_CITATIONS_DROPPED
    assert "权限" in outcome.content
    assert outcome.is_degraded is True
    assert chat.calls == []


def test_a_dead_index_propagates_instead_of_looking_like_no_answers(
    db_session: Session,
) -> None:
    """双路全挂是 502，不是「知识库里没有」。这是本文件最该存在的一条。"""
    world = _plant(db_session)
    index = SearchStub(
        dense=RetrievalUnavailableError("稠密挂了"),
        sparse=RetrievalUnavailableError("稀疏挂了"),
    )
    chat = ChatStub({PRIMARY: [[ChatChunk("不该被调用")]]})

    with pytest.raises(RetrievalUnavailableError):
        _answer(db_session, world, chat=chat, index=index)

    assert chat.calls == []


def test_a_question_over_budget_refuses_before_the_model_runs(
    db_session: Session,
) -> None:
    """脚手架本身装不下 ⇒ `context_overflow`，且**不**开流。

    与下一条共用一个「预算很紧」的世界，区别只在紧到什么程度：那一条还装得下一条来源，
    于是照常作答并带一个降级码。合成一支的话，「一次都没开流」这个断言就永远断不到装配
    把问题截半的那种误修——而那种实现照样能答出一段通顺的话。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[ChatChunk("不该被调用")]]})
    question = "这" * 4000

    outcome = _answer(
        db_session,
        world,
        chat=chat,
        question=question,
        profile=_profile(budget=TIGHT_BUDGET),
        reranker=identity_reranker(),
    )

    assert outcome.refusal_reason is RefusalReason.CONTEXT_OVERFLOW
    assert "超出生成时可用的上下文预算" in outcome.content
    assert chat.calls == []


def test_a_budget_that_still_fits_one_source_answers_and_says_it_shrank(
    db_session: Session,
) -> None:
    """装得下第 1 条、装不下第 2 条 ⇒ 作答 + `context_shrunk`，编号仍是稠密的 [1]。

    截断后留原号（第 2 条被丢掉但第 1 条仍标 [1]，而后面还有 [3]）在这一条上会直接炸：
    `AnswerOutcome` 的稠密不变式是最后一道闸。正对照是「没裁就不带这个码」——见
    `test_a_question_ends_as_a_cited_answer` 的 `degraded_codes == ()`。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[ChatChunk("报销需要发票原件 [1]。")]]})

    outcome = _answer(
        db_session,
        world,
        chat=chat,
        profile=_profile(budget=TIGHT_BUDGET),
        reranker=identity_reranker(),
    )

    assert [item.number for item in outcome.citations] == [1]
    assert GenerationCode.CONTEXT_SHRUNK.value in outcome.degraded_codes
    assert outcome.is_degraded is True
    assert chat.calls[0][1][0].content.count("[2] 来源：") == 0


def test_the_model_running_out_is_a_refusal_that_still_hands_over_the_sources(
    db_session: Session,
) -> None:
    """`REFUSE_WITH_SOURCES` ⇒ `model_exhausted` + **完整的来源列表**。

    拒答不等于「什么都没有」：让用户自己翻原文，比交一个编出来的答案好。所以这里断的正是
    `citations` 非空且编号稠密——那条装配链在失败路径上也要走到。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[]], FALLBACK: [[]]})
    profile = _profile(fallback_llm_model="")

    outcome = _answer(db_session, world, chat=chat, profile=profile, reranker=identity_reranker())

    assert outcome.refusal_reason is RefusalReason.MODEL_EXHAUSTED
    assert "自行查阅" in outcome.content
    assert [item.number for item in outcome.citations] == [1, 2]
    assert outcome.model is None
    assert outcome.requested_model == PRIMARY


@pytest.mark.parametrize(
    "fault",
    [
        _status_error(openai.AuthenticationError, 401),
        _status_error(openai.BadRequestError, 400),
    ],
    ids=["auth", "bad_request"],
)
def test_a_fail_fast_upstream_error_is_not_folded_into_a_refusal(
    db_session: Session, fault: BaseException
) -> None:
    """认证坏了 / 参数不合法必须上抛：吞成一条 200 的拒答，运维就再也看不见 key 被吊销。

    用户会反复重问一个永远不可能答上来的问题，而告警一条都不发。两条状态码共用一条用例，
    因为它们坏在**同一处**（被拒答分支吞掉），而不是两件不同的事。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[fault]], FALLBACK: [[fault]]})

    with pytest.raises(ModelCallError) as excinfo:
        _answer(db_session, world, chat=chat, reranker=identity_reranker())

    assert excinfo.value.action is Action.FAIL_FAST


def test_the_retrieval_degradation_is_passed_through_verbatim(db_session: Session) -> None:
    """没接重排器时，检索层的码按**原值**进 `degraded_codes`。

    本层不重新编码一遍降级原因（见 `GenerationCode` 的 docstring）——「两处各有一套码名」
    迟早漂移成同一个故障在不同接口上叫不同名字。断的是字面量 `rerank_unavailable` 出现在
    码里，且它不属于 `GenerationCode`。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[ChatChunk("报销需要发票原件 [1]。")]]})

    outcome = _answer(db_session, world, chat=chat, reranker=None)

    assert "rerank_unavailable" in outcome.degraded_codes
    assert outcome.is_degraded is True
    assert "rerank_unavailable" not in {code.value for code in GenerationCode}


def test_the_profile_decides_how_many_sources_the_answer_gets(db_session: Session) -> None:
    """`profile` 漏传**不报错**，表现是某库把条数调成 1 而线上仍交 2 条（`ask.py` 口径 5）。

    所以这一条断的不是「传了就用」这么显然的事，而是「这条边真的接上了」：预算给足，
    排除掉截断这个混淆项，只让 `rerank_top_n` 决定来源数。反面对照是默认档（`top_n=5`）
    在同一世界上交 2 条——见 `test_a_question_ends_as_a_cited_answer`。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[ChatChunk("按第 1 条走 [1]。")]]})

    outcome = _answer(
        db_session,
        world,
        chat=chat,
        profile=_profile(rerank_top_n=1),
        reranker=identity_reranker(),
    )

    assert len(outcome.citations) == 1
    assert outcome.citations[0].chunk_id == world.chunks[0].id


# ------------------------------------------------------------------ 交接之后


def test_falling_back_is_visible_in_the_two_model_columns(db_session: Session) -> None:
    """降级只能在库里被读出来，所以 `model` 取**最后一条成功账**而不是链首。

    拿链首顶替的话，「降级到 B」在账面上是一个从不坏过的模型 A，且零报错——而这两列分开的
    全部意义就是让它可读。重试环与换模型都在 `run_call` 里，这里只观察它的结果。
    """
    world = _plant(db_session)
    chat = ChatStub(
        {
            PRIMARY: [[_status_error(openai.InternalServerError, 500)]],
            FALLBACK: [[ChatChunk("报销需要发票原件 [1]。")]],
        }
    )

    outcome = _answer(db_session, world, chat=chat, reranker=identity_reranker())

    assert outcome.content == "报销需要发票原件 [1]。"
    assert (outcome.requested_model, outcome.model) == (PRIMARY, FALLBACK)
    assert GenerationCode.MODEL_FALLBACK.value in outcome.degraded_codes
    # 开流次序比条数有用：`retry=RetryPolicy(max_attempts=2)` 下**先把主模型跑满两次**才换
    # 退路。把它写成 `opens == 3` 只数得出现象，写成序列则同时钉住「换模型发生在重试耗尽
    # 之后」——反过来（第一次失败就换）会让主模型的瞬时抖动直接降级答案，而那是 `decide` 的口径。
    assert [model for model, _ in chat.calls] == [PRIMARY, PRIMARY, FALLBACK]


def test_a_stream_that_dies_mid_answer_keeps_the_text_it_already_spoke(
    db_session: Session,
) -> None:
    """交接后的失败不看异常类型，看有没有正文：有 ⇒ 交半截真答案 + `stream_aborted`。

    `is_refusal` 必须为假——那一档的正文是模型真吐出来的字，按拒答渲染就等于把已经答对的那
    半截丢掉。顺带钉「首字之前的块要补交回去」：usage 块在断流**之前**就到了，计费数不能因此
    变成 None（正对照是 `tokens_output` 有值；断流之后没读到的那些本来就还没有）。
    """
    world = _plant(db_session)
    chat = ChatStub(
        {
            PRIMARY: [
                [
                    ChatChunk(usage_metadata={"input_tokens": 11, "output_tokens": 7}),
                    ChatChunk("报销需要发票原件 [1]，另外"),
                    TimeoutError("读不到下一块"),
                ]
            ]
        }
    )

    outcome = _answer(db_session, world, chat=chat, reranker=identity_reranker())

    assert outcome.content == "报销需要发票原件 [1]，另外"
    assert outcome.refusal_reason is RefusalReason.STREAM_ABORTED
    assert outcome.is_refusal is False
    assert (outcome.tokens_input, outcome.tokens_output) == (11, 7)
    assert outcome.model == PRIMARY


def test_a_stream_that_never_spoke_is_an_outage_not_a_refusal(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """一个字都没有 ⇒ 502，而不是伪装成一句「暂时不可用」。

    **这条为什么要换掉 `stream_chat`**：真链路上它产不出「已交接、零正文」这个形状——
    `run_call` 会把交接前的失败折成 `ModelCallError`，而 `open_stream` 只在**有正文的块**
    上交接。所以那一支今天纯是防御。留着它的理由是反过来的：真有人改出那个形状（比如将来
    开了「先交 keepalive 再交正文」）时，宁可报 502 也不要落一条空正文的答案。
    替身级只能靠换注入点，与 `test_services_acl_materialize.py` 换 session 同一手法。
    """

    def _dies_immediately(*_args: object, **_kwargs: object):
        raise ConnectionError("连接断了")
        yield  # pragma: no cover - 让上面那个函数成为生成器，本行永远到不了

    monkeypatch.setattr(complete_module, "stream_chat", _dies_immediately)
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[]]})

    with pytest.raises(GenerationUnavailableError) as excinfo:
        _answer(db_session, world, chat=chat, reranker=identity_reranker())

    assert isinstance(excinfo.value.__cause__, ConnectionError)
    assert QUESTION not in str(excinfo.value)


# ------------------------------------------------------------------ 角标同一性


def test_a_marker_past_the_kept_sources_is_reported(db_session: Session) -> None:
    """截断后不得留下指向被裁掉引用的角标——而这里断的是**报出来**，不是偷偷改掉。

    两种坏法共用一条用例：把越界角标静默保留（用户点一个不存在的来源），以及把正文里的
    `[2]` 抹成 `[1]`（改用户看到的话，让账目与正文对不上）。正对照就在同一用例里：一条
    全部合法的角标必须一个码都不带，否则「恒报」也能过前一半。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[ChatChunk("报销要发票 [1]，时限见 [2]。")]]})

    outcome = _answer(
        db_session,
        world,
        chat=chat,
        profile=_profile(budget=TIGHT_BUDGET),
        reranker=identity_reranker(),
    )

    assert len(outcome.citations) == 1
    assert GenerationCode.CITATION_MARKER_DANGLING.value in outcome.degraded_codes
    assert outcome.content == "报销要发票 [1]，时限见 [2]。"
    # 正对照：同一世界给足预算，[2] 就不是越界
    full = _answer(db_session, world, chat=chat, reranker=identity_reranker())
    assert GenerationCode.CITATION_MARKER_DANGLING.value not in full.degraded_codes


def test_a_marker_on_a_broken_stream_is_not_reported_as_a_hallucination(
    db_session: Session,
) -> None:
    r"""越界判定只在**跑完**的答案上做：断流那半截里的角标不是模型的引用，是没写完的输出。

    把它报成「引用了不存在的来源」会把人引向模型幻觉，而真正的原因是连接断了。
    这里给的是**闭合**的 `[9]`——半个 `[9` 会被 `\[(\d{1,3})\]` 直接放过，用它做样本，
    「中断也判越界」这个变异能全绿（第一版就是这么漏的）。正对照是同一批块跑完时
    `[9]` 会被报出来。
    """
    world = _plant(db_session)
    broken = ChatStub(
        {PRIMARY: [[ChatChunk("报销要发票 [9]，另外时限见 [1"), TimeoutError("断了")]]}
    )

    aborted = _answer(db_session, world, chat=broken, reranker=identity_reranker())
    assert aborted.content == "报销要发票 [9]，另外时限见 [1"
    assert GenerationCode.CITATION_MARKER_DANGLING.value not in aborted.degraded_codes

    whole = ChatStub({PRIMARY: [[ChatChunk("报销要发票 [9]。")]]})
    finished = _answer(db_session, world, chat=whole, reranker=identity_reranker())
    assert GenerationCode.CITATION_MARKER_DANGLING.value in finished.degraded_codes


# ---------------------------------------------------------- 归因快照的透传（任务 3）


def test_a_normal_answer_hands_back_the_board_it_retrieved_on(db_session: Session) -> None:
    """正常路径：账目里带着**这一次检索**的四档榜，且榜能直接把每枚引用归到 `in_context`。

    这一发是「看一眼就知道」那句话的最小兑现——它断的不是值对象算得对（那在
    `tests/test_qa_trace.py`），而是**答案账交回来时榜还在**。中间任何一格忘了透传，
    这里就是 `None`，而线上表现是「有答案、归因端点回 404 说没有 trace」。
    `on_answer` 缝同步断一次：榜必须在**结算那一刻**就在场，而不是返回之后再补
    （补出来的那份账，事件侧与落库侧就会一个有一个没有，同 `complete.py` 那四出口的口径）。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[ChatChunk("报销需要发票原件 [1]，时限见第 2 条 [2]。")]]})
    settled: list[object] = []

    outcome = _answer(
        db_session,
        world,
        chat=chat,
        reranker=identity_reranker(),
        on_answer=settled.append,
    )

    trace = outcome.trace
    assert trace is not None
    chunk_ids = tuple(row.id for row in world.chunks)
    assert trace.ids(TraceStage.DENSE) == chunk_ids
    assert trace.ids(TraceStage.SPARSE) == chunk_ids[::-1]
    assert trace.ids(TraceStage.RERANKED) == tuple(c.chunk_id for c in outcome.citations)
    kept = tuple(c.chunk_id for c in outcome.citations)
    assert all(
        attribute_chunk(trace, chunk_id=chunk_id, kept_ids=kept) is Attribution.IN_CONTEXT
        for chunk_id in chunk_ids
    )
    assert len(settled) == 1
    assert settled[0].trace is trace


def test_an_early_refusal_distinguishes_an_empty_board_from_no_board(db_session: Session) -> None:
    """空召回仍交出**一份空榜的 trace**，而不是 `None`。

    这两件事在端点上必须是两种回答：「这一问没归因」与「这一问归因结论是谁都没召回」。
    写成 `None` 的话，读端只能回 404，而 404 那句恰恰是这张表最想说的那一档（`no_relevant_sources`
    正是归因最想看的现场）。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[ChatChunk("编造的答案")]]})

    outcome = _answer(db_session, world, chat=chat, index=_index(world, active=False))

    assert outcome.refusal_reason is RefusalReason.NO_RELEVANT_SOURCES
    assert outcome.trace is not None
    assert outcome.trace.stages == ()


def test_a_citation_gate_refusal_still_blames_the_gate_and_not_the_corpus(
    db_session: Session,
) -> None:
    """第二个现场：召回命中而引用全被摘 ⇒ 榜在场、`kept` 为空，归因落在引用闸。

    与上一条同批是有意的（路线图书 6 步 1 要求同一发里两个现场都在）：只有 `in_context` 与
    `not_recalled` 两格的话，这张表答不出「该动哪个旋钮」，而这一格才是线上最常见的一种坏。
    """
    world = _plant(db_session)
    for row in world.chunks:
        row.is_active = False
    db_session.flush()
    chat = ChatStub({PRIMARY: [[ChatChunk("不该被调用")]]})

    outcome = _answer(db_session, world, chat=chat, reranker=identity_reranker())

    assert outcome.refusal_reason is RefusalReason.ALL_CITATIONS_DROPPED
    assert outcome.citations == ()
    trace = outcome.trace
    assert trace is not None
    # 榜非空而引用为空——这两个事实同时在场才是「摘掉了」而不是「没召回」
    assert trace.ids(TraceStage.DENSE) == tuple(row.id for row in world.chunks)
    assert all(
        attribute_chunk(trace, chunk_id=row.id, kept_ids=()) is Attribution.DROPPED_BY_CITATION_GATE
        for row in world.chunks
    )


def test_a_refusal_before_the_model_runs_still_carries_the_board(db_session: Session) -> None:
    """装配期拒答（`context_overflow`）走的是 `complete` 的第一个出口，榜也得在。

    这一格挡的是一个具体的错法：只在「正常交卷」那一支上接 trace，其余三支留默认 `None`。
    行为上看不出问题（答案照旧、码照旧），只有归因端点会在拒答那几条上永远查不到行——
    而拒答恰恰是最该被归因的样本（`complete.py` 那句「拒答是看板最想看的」同一读法）。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[ChatChunk("不该被调用")]]})

    outcome = _answer(
        db_session,
        world,
        chat=chat,
        question="这" * 4000,
        profile=_profile(budget=TIGHT_BUDGET),
        reranker=identity_reranker(),
    )

    assert outcome.refusal_reason is RefusalReason.CONTEXT_OVERFLOW
    assert outcome.trace is not None


def test_every_settlement_exit_in_the_generation_layer_passes_the_board() -> None:
    """`complete.py` 里每一处 `settle(` 都带 `trace=`——按 AST 数，不按行为枚举。

    四个出口（溢出拒答 / 链耗尽拒答 / 流中断半截 / 正常）里有两支要真造出现场才测得到
    （链耗尽、断流），而**每一支单独漏一次都不报错**。按调用式钉就把「测得到吗」这个问题
    从验收里摘掉了。正对照在同一发里：关键字名逐字是 `trace`，写错名字的调用数不进豁免。
    """
    tree = ast.parse(Path(complete_module.__file__).read_text(encoding="utf-8"))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "settle"
    ]
    assert len(calls) == 4, f"生成层的结算点从 4 处变成了 {len(calls)} 处，这一发的射程要重算"
    missing = [
        index
        for index, call in enumerate(calls)
        if not any(keyword.arg == "trace" for keyword in call.keywords)
    ]
    assert missing == []


def test_the_board_is_not_an_answer_column_and_not_an_event_field(db_session: Session) -> None:
    """trace **不落 `qa_message` 任何列、不进 `answer` 事件**。

    落列需要新列（那是另一格迁移），进事件会让一条非标量把整条答案账从采集侧顶掉
    （`core/observability.py` 那句「非标量整条拒发」）。它今天只有一条通路：随账目交出，
    由 `services/qanswer/traces.py` 落成自己的行。
    """
    world = _plant(db_session)
    chat = ChatStub({PRIMARY: [[ChatChunk("报销需要发票原件 [1]。")]]})

    outcome = _answer(db_session, world, chat=chat, reranker=identity_reranker())

    assert outcome.trace is not None
    assert "trace" not in outcome.column_values()
    assert "trace" not in outcome.as_event()


def _board_of_two() -> RetrievalTrace:
    return RetrievalTrace.build(
        {TraceStage.DENSE: ((4, 8), False), TraceStage.RERANKED: ((4,), False)}
    )


def test_the_board_does_not_change_what_counts_as_the_same_answer() -> None:
    """榜**不参与相等判定**：一次问答的身份由答案账决定，不由它的派生数据决定。

    `compare=False` 不是为了让老用例少改，而是把「trace 是派生的、可整段丢弃」这条设计
    判据写进类型形状里——如果它参与相等，「清空 trace 表后问答链一字不变」那句就得先证明
    两份榜逐字相同，而榜本来就是逐次检索的读数。与 `estimated_prompt_tokens` 同一格处理。
    """
    base = AnswerOutcome(content="答案", requested_model=PRIMARY)
    with_board = AnswerOutcome(content="答案", requested_model=PRIMARY, trace=_board_of_two())

    assert with_board == base
    assert base.trace is None
