"""发射器的契约：它替全仓承担的四条「写错不报错」的口径。

这一层是**唯一出口**，所以它挡的都是采集侧看不见、业务侧也不炸的形状：

1. **无 `setup_logging` 也要成行**（本仓至今没有 worker 入口脚本）。structlog 未被
   `configure()` 时默认 wrapper 的阈值是 WARNING，`logger.info` 会被**静默丢弃**——表现不是
   红，而是「这次恰好没有账」。因此每条用例都在**没调过 `setup_logging` 的进程**里跑，
   并把 stdout 真解析成 JSON（不解析就看不出 `NaN` 那种「看着是 JSON 其实不是」）。
2. **非标量整条拒发，且拒发行里不留被拒对象的任何痕迹**。被拒的那个字段可能正是「一份
   报销台账」或「一段答案正文」，把它的 `repr()` 印在拒绝理由里就等于绕过了整个拒收机制
   （定案 7）。所以这里断的是**两件事**：没有事件行，**且**渲染出的字节里没有哨兵串。
3. **保留键 `event` 不是覆盖而是崩**（本机实测 `TypeError: meth() got multiple values`）。
   一次记日志的调用把请求打挂，比少一条账严重，所以必须先挡后发。
4. **`core/` 仍是叶子**（定案 2 的前半）。发射器吃的是已摊平的标量，`as_event()` 走
   `Protocol` 而不是基类——因此 `kb.core` 不需要、也不允许知道 `llm/` 与 `services/`。
   按 AST 数节点，不按子串：本文件与 `observability.py` 的 docstring 里逐字写着
   `kb.services`、`Settings` 这些名字，按子串判定会红在说明文本上（同 `test_agent_layering.py`）。

① 刻意**没有任何生产调用方**（接线在 ②）。因此计划用例清单里那条「默认形状守恒——新参
不改时既有全部用例的 stdout 无新增 JSON」在本笔是**空真**：没有调用点就没人能喷出新行。
它从 ② 起才有内容，届时住在 `test_observability_wiring.py`。
"""

from __future__ import annotations

import ast
import contextlib
import io
import json
import sys
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from kb.core.logging import bind_request_context, clear_request_context
from kb.core.observability import (
    EVENT_NAMES,
    MAX_FIELD_CHARS,
    EventName,
    emit,
    event_logger,
)

#: 哨兵串。它**只允许**出现在测试自己构造的值里，任何一条渲染出的行都不得带上它。
#: 带金额与「答案正文」两个词是刻意的：泄漏最常见的两种内容就是这个。
_SENTINEL = "SENTINEL-报销金额-128855-答案正文"

_TRUNCATED_SUFFIX = "...[truncated]"
_SUFFIX_CHARS = len(_TRUNCATED_SUFFIX)

_CORE_DIR = Path(__file__).resolve().parents[1] / "src" / "kb" / "core"
_OBSERVABILITY = _CORE_DIR / "observability.py"


@pytest.fixture(autouse=True)
def _clean_request_context() -> Iterator[None]:
    """`merge_contextvars` 读的是**全局** contextvars。

    不清的话，某条用例绑进去的 `request_id` 会流进后面每一条事件——那时「这一族没有行」
    一类的负断言就永远绿得没有理由。
    """
    clear_request_context()
    yield
    clear_request_context()


def _emitted(*actions: Any) -> list[dict[str, Any]]:
    """跑一段动作，把 stdout 里的每一行**真解析**成 dict。

    解析放在这里而不是让用例读原始串：非法 JSON 要在这一步就炸（`NaN`、被拒对象的 repr
    挤进引号里），而不是等用例的 `in` 判定给出一个反直觉的 False。
    """
    return [_parsed(line) for line in _raw(*actions).splitlines() if line.strip()]


def _parsed(line: str) -> dict[str, Any]:
    value = json.loads(line)
    assert isinstance(value, dict)
    return value


def _raw(*actions: Any) -> str:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        for action in actions:
            action()
    return buffer.getvalue()


def _fields(**extra: Any) -> dict[str, Any]:
    """一条最小合法的调用账。键序由这里的字面量序决定，用例 2 钉的就是它。"""
    base: dict[str, Any] = {
        "model": "qwen3-max",
        "attempt": 1,
        "kind": None,
        "action": None,
        "waited_ms": 0,
    }
    base.update(extra)
    return base


# ---------------------------------------------------------------- 1. 良构行与键序


def test_an_event_renders_as_one_parseable_json_line_without_setup_logging() -> None:
    """不调 `setup_logging` 也能出一条可解析、带 `event` 与 `level` 的行。"""
    rows = _emitted(lambda: emit(EventName.MODEL_CALL, _fields()))
    assert len(rows) == 1
    row = rows[0]
    assert row["event"] == "model_call"
    assert row["level"] == "info"
    assert row["model"] == "qwen3-max"
    assert row["waited_ms"] == 0
    assert "timestamp" in row


def test_the_caller_field_order_is_kept_and_the_chain_appends_after_it() -> None:
    """键序稳定，且**不等于**「事件名在前」。

    实测次序是 `[调用方字段按插入序] + [event, level, timestamp]`。写成字面量清单而不是
    「集合相等」：按位置取列的采集端会照这个次序取错列，而集合相等看不出次序。
    两遍必须完全一致——不一致说明有人在投影里用了 `set` 或无序推导。
    """
    expected = ["model", "attempt", "kind", "action", "waited_ms", "event", "level", "timestamp"]
    first, second = _emitted(
        lambda: emit(EventName.MODEL_CALL, _fields()),
        lambda: emit(EventName.MODEL_CALL, _fields()),
    )
    assert list(first.keys()) == expected
    assert list(second.keys()) == expected


def test_a_readonly_mapping_is_accepted_as_is() -> None:
    """`MappingProxyType` 走 `isinstance(..., Mapping)`，不要求调用方先复制一份可变 dict。

    账本类型与演示数据到处在用只读映射（`agent/tools/mock.py` 的三张表）；逼调用方摊平成
    可变 dict，正好破坏「数据集不可变」那条构造期不变式。
    """
    rows = _emitted(lambda: emit(EventName.ANSWER, MappingProxyType({"model": "qwen3-max"})))
    assert [row["event"] for row in rows] == ["answer"]


# ---------------------------------------------------------------- 2. 事件名是 API 面


def test_the_event_names_are_pinned_as_literals() -> None:
    """六个字面值逐个钉死。

    写成 `{e.value for e in EventName}` 挡不住任何事——那是恒等式。这些串**进采集查询**，
    改名等于清空这个查询维度（同 `ledger.AUDIT_ACTION` 那条理由）。

    `tool_call` 是 ② 接线时补的：`audit_log` 早已是工具轨迹的落库处，这一类是它的进程外
    出口。它留在这里而不是回到 ①，是因为**只有接上调用点才知道它需不需要**——① 单独交付时
    全仓没有第二个「有账本、无出口」的类别值得起名。
    """
    expected = [
        "acl_sync",
        "answer",
        "citation_drop",
        "embed_batch",
        "model_call",
        "tool_call",
    ]
    assert sorted(EVENT_NAMES) == expected
    assert {member.value for member in EventName} == EVENT_NAMES


def test_an_unknown_event_name_raises_before_anything_is_written() -> None:
    """新增一类事件却忘了进枚举：当场红，而不是「这一类一辈子不出现在日志里」。

    后半句（**没有**任何输出）与前半句是一对：只断抛出，看不出它在链路上已经先喷了半行。
    """

    def _bad() -> None:
        with pytest.raises(ValueError, match="未知事件名"):
            emit("model_call_batch", _fields())

    assert _raw(_bad) == ""


def test_a_bare_string_event_name_works() -> None:
    """`EventName` 是 `StrEnum`，裸串与实例在调用点等价。

    专门钉它是因为 `workers/dispatch.py` 那条教训**相反**：那里「裸串一路走到 `.value`
    才炸」，所以必须在派发点转枚举。这里没有属性访问，等价性是真实的，写清楚免得有人
    照那一处的规矩来给这里加一道转换。
    """
    rows = _emitted(lambda: emit("citation_drop", {"chunk_id": 9, "reason": "not_visible"}))
    assert rows[0]["event"] == "citation_drop"


# ---------------------------------------------------------------- 3. 非标量：拒发且不留痕


def test_a_nested_value_refuses_the_whole_event_without_leaking_its_repr() -> None:
    """带出正文的对象必须**整条**发不出去，而且被拒对象的痕迹一个字节都不留。

    两半各挡一种失败：只断「没有事件行」，看不出拒绝理由里印了 `repr()`；只断「没有哨兵串」，
    看不出事件行照发（那时哨兵就在 `citations` 里，正是要拦的东西）。
    """
    nested = {"citations": [{"text": _SENTINEL}], "citations_count": 1}
    rows = _emitted(lambda: emit(EventName.ANSWER, nested))
    assert [row["event"] for row in rows] == ["observability_rejected"]
    assert rows[0]["reject_code"] == "non_scalar_field"
    assert rows[0]["rejected_fields"] == "citations"
    assert _SENTINEL not in _raw(lambda: emit(EventName.ANSWER, nested))


def test_a_list_an_arbitrary_object_and_a_decimal_are_all_refused() -> None:
    """`datetime` / `Decimal` / dataclass / `set` 一个都不放。

    判据是**类型白名单**而不是「能不能序列化」：前者两种失败路径都挡（`json.dumps` 抛
    `TypeError`——账已经在 `log.info` 那一行丢了，且异常从**记日志**里逃出；被 `default=`
    静默 stringify——那正是 repr 带出正文的入口），后者会放过第二种。
    """
    from decimal import Decimal

    @dataclass(frozen=True)
    class _Row:
        text: str

    for value in ([1, 2], {"a": 1}, set(), Decimal("1.5"), object(), _Row(text="x")):
        rows = _emitted(lambda v=value: emit(EventName.ACL_SYNC, {"payload": v}))
        assert [row["event"] for row in rows] == ["observability_rejected"], value


def test_every_rejected_field_is_named_in_one_pass() -> None:
    """一次遍历报全所有不可发字段，而不是第一个。

    只报第一个的形状是「修一个、红一次」，修完仍不知道还有几个。它与「整条拒发」是一对：
    先让人看见全部问题，再决定不发。
    """
    rows = _emitted(
        lambda: emit(
            EventName.ANSWER,
            {"citations": [{"text": "x"}], "tokens_output": float("nan"), "dropped": set()},
        )
    )
    assert rows[0]["reject_code"] == "non_scalar_field"
    assert rows[0]["rejected_fields"] == "citations,dropped"


# ---------------------------------------------------------------- 4. 数值与串的形状


def test_non_finite_numbers_are_refused_because_they_are_not_valid_json() -> None:
    """`NaN` / `Infinity` 会被 `json.dumps` 原样写出，而那不是合法 JSON。

    `json.loads` 认它（Python 扩展），采集端的标准解析器不认——故障发生在日志管线上，
    指不回是哪个字段写的。所以这一条**必须**按「原始串里没有裸 NaN」断，而不是按解析结果断：
    用本模块自己的解析器验自己的输出会假绿。
    """
    for bad in (float("nan"), float("inf"), -float("inf")):
        raw = _raw(lambda b=bad: emit(EventName.ANSWER, {"latency_ms": b}))
        assert "NaN" not in raw and "Infinity" not in raw
        rows = _emitted(lambda b=bad: emit(EventName.ANSWER, {"latency_ms": b}))
        assert [row["event"] for row in rows] == ["observability_rejected"]
        assert rows[0]["reject_code"] == "non_finite_number"


def test_a_finite_float_still_passes() -> None:
    """反方向：有限浮点放行。只测超限挡不住「把所有 float 都拒了」这种过度收紧。"""
    rows = _emitted(lambda: emit(EventName.ANSWER, {"score": 0.875}))
    assert rows[0]["score"] == 0.875


def test_a_str_enum_passes_as_the_string_it_is() -> None:
    """`StrEnum` 是 `str` 子类，天然通过标量判定。

    这是**有意**的：`is_degraded` 与所有码值（`FailureKind` / `DropReason` / `Action`）都以
    子类形态存在，要求调用方先 `str(...)` 就制造了一处「忘了转就少一个字段」的缝隙。
    """
    rows = _emitted(lambda: emit(EventName.MODEL_CALL, {"kind": EventName.ANSWER}))
    assert rows[0]["kind"] == "answer"


def test_a_long_string_is_cut_at_the_cap_and_the_marker_counts() -> None:
    """截断后总长**恰为**上限：标记本身计入限量。

    不计的话 `MAX_FIELD_CHARS` 就不是上限而是下限，而这条常量的全部意义是「一行有上界」。
    与 `agent/tools/clamp.py` 的 `CLAMP_NOTE` 同一条规矩。
    """
    rows = _emitted(lambda: emit(EventName.ANSWER, {"note": "甲" * (MAX_FIELD_CHARS + 500)}))
    assert rows[0]["note"] == "甲" * (MAX_FIELD_CHARS - _SUFFIX_CHARS) + _TRUNCATED_SUFFIX
    assert len(rows[0]["note"]) == MAX_FIELD_CHARS


def test_a_string_exactly_at_the_cap_is_untouched() -> None:
    """边界外一格才截。写成两半是因为只测超限看不出比较符写反。"""
    exact = "乙" * MAX_FIELD_CHARS
    rows = _emitted(lambda: emit(EventName.ANSWER, {"note": exact}))
    assert rows[0]["note"] == exact


# ---------------------------------------------------------------- 5. 保留键与坏键名


def test_a_reserved_key_is_refused_instead_of_crashing_the_caller() -> None:
    """同名 `event` 字段在本模块之外是 `TypeError`（本机实测）。

    不挡就是「一次记日志把整条请求打挂」。这里断的是**没有异常穿出且返回 False**——只断
    返回值挡不住「改成 try/except 吞掉」的修法，因为那种修法照样返回 False 但会留下半行。
    """
    rows = _emitted(lambda: emit(EventName.ANSWER, {"event": "answer", "model": "m"}))
    assert [row["event"] for row in rows] == ["observability_rejected"]
    assert rows[0]["reject_code"] == "reserved_field_name"
    assert rows[0]["rejected_fields"] == "event"


def test_the_processor_chain_own_keys_are_reserved_too() -> None:
    """`level` / `timestamp` 由处理器链后写，覆盖掉的是调用方的语义。

    单独一条是因为它与 `event` **失效形态不同**（一个崩、一个静默改写）；合成一条会让后来人
    以为这一族只有崩的那种，删掉非崩那一格也不会红。
    """
    for key in ("level", "timestamp"):
        rows = _emitted(lambda k=key: emit(EventName.ANSWER, {k: "mine"}))
        assert rows[0]["reject_code"] == "reserved_field_name"
        assert rows[0]["rejected_fields"] == key


def test_a_blank_or_non_string_key_refuses_the_event() -> None:
    """非字符串键会被 `json.dumps` 静默转成字符串（`1` → `"1"`），空键渲染出一个空名。

    两种都不是报错，是「字段名悄悄变了」，采集侧按名字取列就取不到。
    """
    for bad in ({1: "a"}, {"": "a"}):
        rows = _emitted(lambda b=bad: emit(EventName.ANSWER, b))
        assert rows[0]["reject_code"] == "bad_field_name"


def test_an_empty_mapping_still_emits_a_line() -> None:
    """零字段照发。一条「这次调用发生了，但没有附加读数」是有效事实。

    拒发空 mapping 会让调用方学会「先塞一个占位键」，那才是真噪声的来源。
    """
    rows = _emitted(lambda: emit(EventName.ACL_SYNC, {}))
    assert [row["event"] for row in rows] == ["acl_sync"]


# ---------------------------------------------------------------- 6. as_event 协议


@dataclass(frozen=True)
class _AnswerAccount:
    """一个**假装住在 services 里**的账本类型：只有 `as_event()`，不继承任何东西。

    `SupportsEvent` 是 `Protocol`，本模块因此不需要 import 任何上层就能吃它。这条用例是
    「core 仍是叶子」的正面证据，下面那条 AST 用例是反面证据。
    """

    model: str
    content: str = ""
    citations: tuple[str, ...] = ()

    def as_event(self) -> Mapping[str, object]:
        """正文与引用集**不进投影**——只进读数（`content_chars` / `citations_count`）。"""
        projection: Mapping[str, object] = {
            "model": self.model,
            "content_chars": len(self.content),
            "citations_count": len(self.citations),
        }
        return MappingProxyType(projection)


def test_an_object_exposing_as_event_is_emitted_through_its_projection() -> None:
    account = _AnswerAccount(model="qwen3-max", content=_SENTINEL * 3, citations=(_SENTINEL,))
    raw = _raw(lambda: emit(EventName.ANSWER, account))
    rows = _emitted(lambda: emit(EventName.ANSWER, account))
    assert rows[0]["event"] == "answer"
    assert rows[0]["content_chars"] == len(_SENTINEL) * 3
    assert rows[0]["citations_count"] == 1
    assert _SENTINEL not in raw


def test_the_event_name_is_never_taken_from_the_object() -> None:
    """对象只允许出现在 `fields` 位；事件名不认「对象自带事件名」这种写法。

    不加这个重载是有意的：加了就有两个地方能决定事件名，而 `as_event()` 那一侧看不见枚举，
    改名时不会红。后半句是本轮撞到的真形状——写 `f"{name!r}"` 会把整个账本（含正文）印进
    异常文本，而 traceback 是进日志的；实测只有 `str` 进消息，其余进类型名。
    """
    account = _AnswerAccount(model="m", content=_SENTINEL)
    with pytest.raises(ValueError, match="对象") as raised:
        emit(account, {"model": "m"})  # type: ignore[arg-type]
    assert "_AnswerAccount" in str(raised.value)
    assert _SENTINEL not in str(raised.value)


# ---------------------------------------------------------------- 7. request_id 贯通


def test_request_id_bound_by_the_app_logging_chain_rides_on_the_event() -> None:
    """`merge_contextvars` 在链首，所以 `bind_request_context` 的值仍能带出。

    这是 ②「同一 `request_id` 成套出现」的前置：自建 logger 很容易顺手漏掉这个处理器，
    漏了不报错，只是**跨账本再也对不上一次问答**。
    """
    bind_request_context("req-42")
    rows = _emitted(lambda: emit(EventName.MODEL_CALL, _fields()))
    assert rows[0]["request_id"] == "req-42"


def test_the_emitted_level_is_info_and_a_rejection_is_warning() -> None:
    """拒发行必须是 WARNING。

    与第 1 条同一族风险的镜像：采集端按 INFO 采集、按 WARNING 告警，那么「一条账都没发出去」
    这件事必须落在告警那一侧，否则它又是一个静默形状。
    """
    rows = _emitted(
        lambda: emit(EventName.MODEL_CALL, _fields()),
        lambda: emit(EventName.ANSWER, {"bad": {}}),
    )
    assert [(row["event"], row["level"]) for row in rows] == [
        ("model_call", "info"),
        ("observability_rejected", "warning"),
    ]


# ---------------------------------------------------------------- 8. core 仍是叶子


def _imported_modules(path: Path) -> set[str]:
    """一个文件里出现的全部**绝对**模块名，相对 import 先折算。

    折算是为了 `from ..services import x` 与 `from kb.services import x` 落到同一个判定上。
    不折就是给禁线留一个写法绕法（同 `test_agent_layering.py`）。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            # 本文件在 kb.core 包内：level 1 = kb.core，level 2 = kb。
            base = {1: "kb.core", 2: "kb"}.get(node.level, "")
            if node.module:
                found.add(f"{base}.{node.module}" if base else node.module)
            elif base:
                found.update(f"{base}.{alias.name}" for alias in node.names)
    return found


def _tops(names: set[str]) -> set[str]:
    return {name.split(".")[0] for name in names}


def test_the_emitter_imports_nothing_upward() -> None:
    """`kb/core/observability.py` 的非标准库 import **只有 structlog**。

    这条禁线不付任何功能代价——发射器吃标量与 `Protocol`。它挡的是「顺手 import 一个账本
    类型好省一次投影」：那一步一旦迈出，`llm/` 就有了向上的 import 边（今天 `llm/` 只有
    `core.errors` 与 `domain/` 两条上行边），分层从此反向，而且**运行时完全正常**。
    """
    names = _imported_modules(_OBSERVABILITY)
    third_party = {
        top for top in _tops(names) if top not in sys.stdlib_module_names and top != "kb"
    }
    assert third_party == {"structlog"}
    kb_edges = {name for name in names if name.startswith("kb")}
    assert kb_edges == {"kb.core.logging"}


def test_the_emitter_does_not_read_settings() -> None:
    """阈值与上限住模块常量，不进 `Settings`（定案 9）。

    读一次 env 就会让「日志口径」依赖跑它的那台机器；而缺键读默认与抄录时默认不同那次漂移
    是零报错的。`from ..core.config import Settings` 这种相对写法也要认，所以判的是
    折算后的前缀而不是字面量。
    """
    config_edges = [name for name in _imported_modules(_OBSERVABILITY) if "config" in name]
    assert config_edges == []


def test_the_json_renderer_instance_is_shared_with_the_app_chain() -> None:
    """`setup_logging` 与事件链必须用**同一个** `JSONRenderer` 实例。

    分两处构造 `JSONRenderer(ensure_ascii=...)`，改一处就分叉，而分叉的表现是「采集侧查不到
    中文」——没人会怀疑到渲染参数。判据扫 `Name` **与** `Attribute`：只扫 `Name` 的话，
    `structlog.processors.JSONRenderer(...)` 那种就地构造根本不是 `Name` 节点，禁线形同虚设。
    """
    tree = ast.parse((_CORE_DIR / "logging.py").read_text(encoding="utf-8"))
    body = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "setup_logging"
    )
    referenced = {
        *(node.id for node in ast.walk(body) if isinstance(node, ast.Name)),
        *(node.attr for node in ast.walk(body) if isinstance(node, ast.Attribute)),
    }
    assert "LOG_JSON_RENDERER" in referenced
    assert "JSONRenderer" not in referenced


def test_chinese_renders_unescaped_so_one_grep_works_on_both_chains() -> None:
    """`ensure_ascii=False` 是共用实例的**可观测后果**。

    上面那条钉的是结构，这条钉的是行为：若有人把渲染器换回默认，中文正文在日志里会变成
    `\\uXXXX`，那不只是难看——哨兵串一类的排查会整条失灵。
    """
    raw = _raw(lambda: emit(EventName.ANSWER, {"note": "差旅超标"}))
    assert "差旅超标" in raw
    assert "\\u" not in raw


def test_the_logger_is_cached_and_still_capturable() -> None:
    """`event_logger()` 复用同一个对象，但 stdout 仍在**调用时**解析。

    两条都是实测来的，且看起来互相矛盾所以合在一条：`make_filtering_bound_logger` 每次返回
    一个**新类**（每事件造一个类，在逐条发丢弃账的路径上是白付的成本），而 `PrintLogger` 用的是
    `self.file or sys.stdout`（所以 `redirect_stdout` 照样捕得住）。
    """
    assert event_logger() is event_logger()
    captured = _raw(lambda: event_logger().info("ping", n=1))
    assert _parsed(captured)["event"] == "ping"
