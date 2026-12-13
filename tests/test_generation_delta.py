r"""`on_delta` 的两条不变式，与它们各自在挡的那一种改法。

`complete.py` 的 docstring 写了三条口径，注释本身不算证据，所以这里逐条落成断言：

1. **拼接串恒为空，或是 `outcome.content` 的前缀**（`stream_aborted` 时相等）。四条出口各一条
   用例，合起来就是那条不变式的全覆盖——不是四份重复。
2. **话术类拒答一次 delta 都不发**：前端必须能只靠 `done` 帧渲染。这里断的是「发射点根本
   没走到」，不是「发了空串」——后者会让一个 `{"text": ""}` 帧变成合法响应，而两种形状对
   客户端是不同的（帧层是哑管道，见 `api/stream.py:delta_frame`）。
3. **发射点唯一**：按 AST 数，`on_delta` 作为被调用者在全模块只出现一次，且它在
   `pieces.append(text)` 之后。「先攒后发」反过来写，用例照样全绿，而客户端会收到一个
   因随后中断而没进 `content` 的字——那是本文件唯一一条**只能靠 AST 挡**的口径。

第 4 段断的是「注入位抛异常」的下场（前提 4 说的假 `stream_aborted`）。它钉的是**现状**而不是
愿望：`_generate` 不包 try/except，所以一次我方回调的 bug 会被记成一次上游断流，告警分派因此
指向网关而不是指向我们。把它写成用例的理由是「将来有人顺手加一层 except 吞掉它」——那一改动
会让这条红，逼一次 re-read，而不是把「回调坏了」静默折进「答案慢」。

`answer()` 到 `complete()` 的透传在整链上由 `tests/test_api_chat.py`（经 HTTP 读真帧序列）覆盖，
本文件只按 AST 钉住那一处关键字，避免在这里重抄 `test_generation_answer.py` 的检索夹具。
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from importlib import import_module
from pathlib import Path
from typing import Any

from kb.llm.call import CallChain
from kb.llm.policy import RetryPolicy, TimeoutPolicy
from kb.services.chunking.tokens import estimate_token_count
from kb.services.generation.complete import complete
from kb.services.generation.outcome import GenerationCode, RefusalReason
from kb.services.generation.prompt import (
    _FRAMING_TOKENS,
    _INSTRUCTION,
    source_block,
)
from kb.services.retrieval.citations import Citation
from stubs import ChatChunk, ChatStub, two_step_clock

#: `kb.services.generation` 的 `__init__` 把子模块名 **重新绑定成了出口函数**
#: （`from kb.services.generation import complete` 拿到的是函数，没有 `__file__`），
#: 所以按 AST 扫源码必须走 `import_module` 拿 `sys.modules` 里那个模块对象。
#: 同一件事的注释在 `tests/test_generation_answer.py` 顶部，这里不重述理由。
complete_module = import_module("kb.services.generation.complete")
answer_module = import_module("kb.services.generation.answer")

SOURCE = {
    module.__name__: Path(str(module.__file__)).read_text(encoding="utf-8")
    for module in (complete_module, answer_module)
}

QUESTION = "这个月报销有没有超标"
PRIMARY = "qwen-max"


def _fixed(question: str = QUESTION) -> int:
    return estimate_token_count(_INSTRUCTION) + estimate_token_count(question) + _FRAMING_TOKENS


def _citation(number: int) -> Citation:
    return Citation(
        chunk_id=100 + number,
        document_id=11,
        version_id=21,
        ordinal=number - 1,
        title="差旅制度",
        text="差旅报销需提供发票原件与审批单据。",
        kind="text",
        text_sha256="a" * 64,
        section_path="报销/差旅",
        page_start=3,
        page_end=4,
    )


def _source_cost(number: int = 1) -> int:
    return estimate_token_count(source_block(_citation(number), number))


def _drain(deltas: list[str]) -> str:
    """拼接是客户端的活儿，所以这里也只做那一件事——不过滤、不去重、不 strip。"""
    return "".join(deltas)


def _run(
    script: list[list[Any]],
    citations: tuple[Citation, ...],
    *,
    budget: int = 4096,
    on_delta: Callable[[str], None] | None = None,
    on_answer: Callable[[object], None] | None = None,
    models: tuple[str, ...] = (PRIMARY,),
) -> object:
    clock = two_step_clock()
    started = clock()
    return complete(
        QUESTION,
        citations,
        chat=ChatStub({models[0]: script}),
        chain=CallChain(models),
        budget=budget,
        retry=RetryPolicy(max_attempts=1),
        timeout=TimeoutPolicy(
            connect_seconds=5.0,
            first_token_seconds=15.0,
            inter_chunk_seconds=10.0,
            total_budget_seconds=45.0,
        ),
        started_at=started,
        clock=clock,
        sleeper=lambda _: None,
        rng=lambda: 0.5,
        on_delta=on_delta,
        on_answer=on_answer,
    )


# --- 1. 前缀不变式：正常与中断 -----------------------------------------------


def test_deltas_concatenate_to_exactly_the_stored_answer() -> None:
    """正常跑完：拼接串**等于**正文，且 usage-only 块与空块一个都不发。

    两个非正文块混在剧本里是刻意的——`chunk_text` 判空就是它们的归宿，而帧层是哑管道，
    所以「客户端收到的 = 库里存的」这件事只有在发射点成立一次才成立。
    """
    deltas: list[str] = []
    answers: list[object] = []

    outcome = _run(
        [
            [
                ChatChunk(usage_metadata={"input_tokens": 11, "output_tokens": 7}),
                ChatChunk("报销需要发票原件 [1]，"),
                ChatChunk(""),
                ChatChunk("时限见第 1 条。"),
            ]
        ],
        (_citation(1),),
        on_delta=deltas.append,
        on_answer=answers.append,
    )

    assert deltas == ["报销需要发票原件 [1]，", "时限见第 1 条。"]
    assert _drain(deltas) == outcome.content
    assert outcome.refusal_reason is None
    assert answers == [outcome], "结算点必须还是 `on_answer`，delta 不参与聚合"


def test_an_abort_midway_leaves_the_deltas_equal_to_the_half_answer() -> None:
    """`stream_aborted` 是四条出口里唯一「拼接串 == 正文」的拒答：那半截是真吐出来的。

    异常本体不是 `ModelCallError`（那是交接前），所以它落进 `_generate` 的 `except Exception`。
    同一个用例里的正对照是「剧本不抛」——否则「恒判中断」的实现也能过前一半。
    """
    deltas: list[str] = []
    clean: list[str] = []

    outcome = _run(
        [[ChatChunk("上半句，"), ChatChunk("下半句"), RuntimeError("连接被重置")]],
        (_citation(1),),
        on_delta=deltas.append,
    )
    whole = _run(
        [[ChatChunk("上半句，"), ChatChunk("下半句")]],
        (_citation(1),),
        on_delta=clean.append,
    )

    assert outcome.refusal_reason is RefusalReason.STREAM_ABORTED
    assert _drain(deltas) == outcome.content == "上半句，下半句"
    assert whole.refusal_reason is None
    assert _drain(clean) == whole.content


# --- 2. 话术类拒答：一个 delta 都不发 -----------------------------------------


def test_a_budget_refusal_emits_nothing_before_the_final_frame() -> None:
    """零来源零事实 → `context_overflow`，且**没有一次开流**。

    断 `deltas == []` 而不是 `== [""]`：一个空 delta 是「发过但没内容」，与「没发」在客户端是
    两件事。开流计数在这里是正对照——拒答如果靠「跑完再丢掉」实现，前半句仍然成立而后半句炸。
    """
    deltas: list[str] = []
    chat_script: list[list[Any]] = [[ChatChunk("不该被调用")]]
    clock = two_step_clock()
    started = clock()
    chat = ChatStub({PRIMARY: chat_script})

    outcome = complete(
        QUESTION,
        (),
        chat=chat,
        chain=CallChain((PRIMARY,)),
        budget=4096,
        retry=RetryPolicy(max_attempts=1),
        timeout=TimeoutPolicy(
            connect_seconds=5.0,
            first_token_seconds=15.0,
            inter_chunk_seconds=10.0,
            total_budget_seconds=45.0,
        ),
        started_at=started,
        clock=clock,
        sleeper=lambda _: None,
        rng=lambda: 0.5,
        on_delta=deltas.append,
    )

    assert outcome.refusal_reason is RefusalReason.CONTEXT_OVERFLOW
    assert deltas == []
    assert chat.opens == 0
    assert outcome.content  # 话术照交，前端只靠 `done` 渲染


def test_a_chain_that_never_produces_a_token_refuses_without_a_delta() -> None:
    """链耗尽（`REFUSE_WITH_SOURCES`）也是零 delta，但它**带着完整来源**。

    这一支排在「一个字都没吐」之后，所以发射点在结构上就够不着它。断 `citations` 非空是
    防「把拒答与丢来源捆在一起」——用户自己翻原文比拿一个编的答案好。
    """
    deltas: list[str] = []

    outcome = _run([[]], (_citation(1), _citation(2)), on_delta=deltas.append)

    assert outcome.refusal_reason is RefusalReason.MODEL_EXHAUSTED
    assert deltas == []
    assert [item.number for item in outcome.citations] == [1, 2]


def test_a_shrunk_context_still_deltas_normally_and_only_carries_the_code() -> None:
    """`context_shrunk` 是降级码，不是拒答：正文照着一字不落往外发。

    与上两条同族的是「码与 delta 没有因果关系」；不同族的是这一条要证明**发了 delta 也能
    带码**，否则「有 delta 就清空降级码」那种改法能同时骗过前两条。
    """
    deltas: list[str] = []
    answer = "机票按制度报。"
    # 只够装下第 1 条来源：第 2 条被摘掉，`dropped_count` 因此是 1 而不是 0
    tight_budget = _fixed() + _source_cost(1)

    outcome = _run(
        [[ChatChunk(answer)]],
        (_citation(1), _citation(2)),
        budget=tight_budget,
        on_delta=deltas.append,
    )

    assert deltas == [answer]
    assert _drain(deltas) == outcome.content
    assert outcome.refusal_reason is None
    assert outcome.degraded_codes == (GenerationCode.CONTEXT_SHRUNK.value,)
    assert [item.number for item in outcome.citations] == [1]


# --- 3. 发射点唯一（AST）------------------------------------------------------


def _calls_to(name: str, tree: ast.AST) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name
    ]


def _function(tree: ast.AST, name: str) -> ast.FunctionDef:
    return next(
        node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == name
    )


def test_the_generation_module_has_exactly_one_delta_emission_point() -> None:
    """「什么算正文」只能有一个判据点，所以 `on_delta(...)` 作为被调用者全模块只许出现一次。

    在 `stream_chat` 那一层再发一处也能过第 1 段的行为用例（两处都发同样的串），但它要重抄一遍
    `chunk_text` 的空值判据，而 usage-only 块与思考块恰好落在那条判据的边界上。
    """
    tree = ast.parse(SOURCE[complete_module.__name__])
    assert len(_calls_to("on_delta", tree)) == 1, "出现了第二个发射点：什么算正文有了两个真值来源"


def test_the_emission_sits_behind_the_append_it_mirrors() -> None:
    r"""先 `pieces.append(text)` 后 `on_delta(text)`，且两者都在同一个 `if text:` 里面。

    变异复验（2026-12-13）：把发射挪到 append **之前**，第 1 段的行为用例**一条都不红**——
    拼接串照样等于正文，因为中断是在拉下一块时发生的。只有第 4 段（回调自己抛）会红，而那纯属
    巧合：它红在「抛的那一次刚发完 delta 却没攒进正文」。所以这条必须按 AST 断，不依赖那个巧合。
    同理，`attr == "append"` 是不够的——`_generate` 里还有 `reports.append(report)`，
    只看方法名会把「排在记账之前」读成「排在攒正文之前」，于是整条断言恒绿。
    """
    tree = ast.parse(SOURCE[complete_module.__name__])
    generate = _function(tree, "_generate")
    emissions = _calls_to("on_delta", generate)
    assert len(emissions) == 1, "发射点不唯一，下面的顺序断言没有对象"
    emission = emissions[0]
    appends = [
        node
        for node in ast.walk(generate)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "append"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "pieces"
    ]
    assert appends, "找不到 `pieces.append`，本用例与被测代码的形状脱节了"
    assert all(node.lineno < emission.lineno for node in appends), (
        "delta 先于攒进正文外吐：客户端可能收到一个没进 `content` 的字"
    )

    guarded = [
        node
        for node in ast.walk(generate)
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Name)
        and node.test.id == "text"
        and any(child is emission for child in ast.walk(node))
    ]
    assert guarded, "发射点不在 `if text:` 之内——空块会变成一帧 delta"


def test_nothing_above_the_emission_point_renders_a_delta_of_its_own() -> None:
    """`answer()` 与 `complete()` 一层都不自发吐 delta：发射点只在下层那个循环里。

    上层自己补一帧「首字」或一个空串，拼接串就不再等于正文，而第 1 段的行为用例照样绿——
    它们比的是最终串，不是发串的位置。所以这里断的是**调用点为零**，不是「不超过一处」。
    """
    answer_tree = ast.parse(SOURCE[answer_module.__name__])
    assert _calls_to("on_delta", answer_tree) == []
    complete_fn = _function(ast.parse(SOURCE[complete_module.__name__]), "complete")
    assert _calls_to("on_delta", complete_fn) == []


def test_both_wrappers_hand_the_sink_down_by_name() -> None:
    """两处透传只能是同名 `on_delta`。

    包一层（`on_delta=lambda t: on_delta(t)`）今天等价，但它给了「顺手加个 try/except」一个
    落脚点，而第 4 段那条假中断的口径正是靠「不包」才成立。
    """
    for module in (complete_module, answer_module):
        tree = ast.parse(SOURCE[module.__name__])
        passthroughs = [
            keyword
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            for keyword in node.keywords
            if keyword.arg == "on_delta"
        ]
        assert passthroughs, f"{module.__name__} 没有把 `on_delta` 透传给下一层"
        for keyword in passthroughs:
            assert isinstance(keyword.value, ast.Name) and keyword.value.id == "on_delta", (
                f"{module.__name__} 把 `on_delta` 重新包了一层，于是多了一个可以吞异常的落脚点"
            )


def test_answer_threads_the_sink_into_the_completion_call() -> None:
    """`answer()` → `complete()` 的关键字必须是**同名透传**，不是重新包一层。

    包一层（`on_delta=lambda t: on_delta(t)`）今天等价，但它给了「顺手加个 try/except」一个
    落脚点，而第 4 段那条假中断的口径正是靠「不包」才成立。
    """
    tree = ast.parse(SOURCE[answer_module.__name__])
    call = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "complete"
    )
    passed = next(keyword.value for keyword in call.keywords if keyword.arg == "on_delta")
    assert isinstance(passed, ast.Name) and passed.id == "on_delta"


# --- 4. 注入位抛异常的下场 -----------------------------------------------------


def test_a_raising_delta_sink_becomes_a_fake_stream_abort() -> None:
    """回调抛 → 被 `_generate` 的 `except Exception` 收走，表现是「上游断了」。

    这是**已知代价**而不是期望行为：口径是「注入位只接受永不抛的产物」（生产用的是
    `api/stream.py:DeltaRelay.offer`，它有界且看停止旗标，因此永不抛）。钉住现状的理由写在本
    模块 docstring 第 4 段——一层 `except` 就能把「回调坏了」伪装成「答案慢」，那比抛更坏。
    注意拼接串**仍然等于**正文：不变式没破，破的是「这次中断是谁造成的」。
    """
    deltas: list[str] = []

    def angry(text: str) -> None:
        deltas.append(text)
        if len(deltas) >= 2:
            raise RuntimeError("我方回调的 bug")

    outcome = _run(
        [[ChatChunk("甲"), ChatChunk("乙"), ChatChunk("丙")]],
        (_citation(1),),
        on_delta=angry,
    )

    assert outcome.refusal_reason is RefusalReason.STREAM_ABORTED
    assert _drain(deltas) == outcome.content == "甲乙"
    assert deltas == ["甲", "乙"], "抛之后还在发，等于让客户端追一个已经死了的流"
