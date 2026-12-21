r"""帧契约与通道：形状用字面量钉，通道只断结构事实。

五段，各测各的：

1. `encode_sse` 的字节形状——断的是**整串字面量**，不是「包含 event:」。SSE 的分帧靠空行，
   少一个换行的响应在 `resp.text` 里看着没错、在客户端的解析器里是两帧并一帧。
2. 各帧的载荷契约。这里的键名断言用 `PRODUCED_COLUMNS`（活值）而不是抄一份清单：
   `tests/test_generation_outcome.py` 已经钉住「`column_values()` 的键集 == 那个字面量集合」，
   两处各抄一遍的话，加一列要改三个地方，而漏改的那一处会绿。
3. 帧名全集 + 「第六种帧发不出来」。这里反过来用**字面量**：帧名是客户端 `addEventListener`
   登记的 wire 值，改名的正确症状是这条红，而不是跟着常量一起改绿。
4. `DeltaRelay` 只断三件事：有序、有界（背压时不丢不挤）、封口后不再投递。**没有一条断耗时
   上限**——与 `tests/test_llm_streaming.py` 的 `ThreadPump` 同一口径：有界等待等的是必要条件
   （投递停在满队列上），慢机器最多让它多等一会儿，不会把绿的判成红的。
5. 事件本体不可变（跨线程传的东西）。

`ping_frame` 那条断的是「本轮没有发射点」：它是范围，不是遗漏（`kb-round-closure` 第 3 节）。
"""

from __future__ import annotations

import ast
import dataclasses
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from kb.api import stream
from kb.api.stream import (
    FRAME_NAMES,
    SSE_MEDIA_TYPE,
    SSE_RESPONSE_HEADERS,
    DeltaRelay,
    RelayDelta,
    RelayDone,
    RelayFailure,
    RelayHead,
    delta_frame,
    done_frame,
    encode_sse,
    error_frame,
    meta_frame,
    ping_frame,
)
from kb.core.errors import NotFoundError, UpstreamError, failure_reads
from kb.db.models.enums import MessageRole
from kb.llm.streaming import PUMP_PUT_TICK_SECONDS
from kb.services.generation.outcome import PRODUCED_COLUMNS, AnswerOutcome, RefusalReason

#: 有界等待的上限。它出现在断言里的形态是「等满了就带话红」，不是耗时基准。
JOIN_SECONDS = 2.0
#: 非阻塞取件用的超时。`queue.Queue.get(timeout=0)` 在 CPython 里直接抛 `ValueError`，
#: 所以必须是个正数，而它要表达的只是「不等」。
TICK = PUMP_PUT_TICK_SECONDS / 5
#: 等「投递停在满队列上」这个必要条件出现的窗口。**只用来判反向事实**（此刻仍未返回 ⇒ 有界），
#: 拿不准时给慢机器多留余地，绝不会因此把正确实现判红。
PARK_SECONDS = PUMP_PUT_TICK_SECONDS


def _data_of(frame: str) -> dict[str, Any]:
    """从一帧里取出 `data:` 的载荷。按字面量拆，不用被测代码的常量。"""
    lines = frame.removesuffix("\n\n").split("\n")
    assert len(lines) == 2, f"一帧应当只有两行，收到 {len(lines)} 行"
    assert lines[0].startswith("event: ")
    return json.loads(lines[1].removeprefix("data: "))


# --- 1. 字节形状 -------------------------------------------------------------


def test_one_frame_is_an_event_line_a_data_line_and_a_blank_line() -> None:
    assert encode_sse("delta", {"text": "甲"}) == 'event: delta\ndata: {"text":"甲"}\n\n'


def test_non_ascii_stays_readable_instead_of_escapes() -> None:
    """`ensure_ascii=False` 承重：正文以中文为主，转义版每帧大约六倍且日志不可读。"""
    frame = encode_sse("delta", {"text": "知识库检索"})
    assert "知识库检索" in frame
    assert "\\u" not in frame


def test_a_newline_inside_the_text_stays_on_one_data_line() -> None:
    r"""换行由 json 转义，不拆成多个 `data:` 行。

    拆行是 SSE 规范允许的另一条路，但它把拼接责任推给客户端，而「拼回来时丢掉那个换行」
    正是 delta 拼接串与落库正文悄悄分叉的形状。全流里 `\n` 只允许出现在三处：两个行尾、一个空行。
    """
    frame = encode_sse("delta", {"text": "上\n下"})
    assert frame.count("\n") == 3
    assert _data_of(frame)["text"] == "上\n下"


def test_an_unserializable_value_fails_instead_of_being_stringified() -> None:
    """**不给 `default=`**：不可序列化必须就地炸。

    静默 stringify 会把一个对象的 repr 写进响应体——repr 里可能带密钥与整份正文，
    与 `core/observability.py` 拒收非标量是同一条判断（定案 7）。
    """

    class Opaque:
        def __repr__(self) -> str:
            return "<Opaque token=sk-LEAK>"

    with pytest.raises(TypeError):
        encode_sse("delta", {"text": Opaque()})


def test_the_media_type_carries_no_charset_and_the_headers_turn_buffering_off() -> None:
    """`X-Accel-Buffering: no` 缺了不报错，症状是「答案攒到最后一次到齐」——本机直连看不出来。

    `Cache-Control` 那一条挡的是绕过 ACL 的旁路：问答按人授权，中间层缓存一次就等于
    把某个人的答案发给了后来所有人。
    """
    assert SSE_MEDIA_TYPE == "text/event-stream"
    assert SSE_RESPONSE_HEADERS["X-Accel-Buffering"] == "no"
    assert "no-cache" in SSE_RESPONSE_HEADERS["Cache-Control"]
    assert "no-store" not in SSE_RESPONSE_HEADERS["Cache-Control"]


# --- 2. 载荷契约 -------------------------------------------------------------


def test_meta_frame_carries_the_five_keys_a_broken_stream_still_needs() -> None:
    """首帧是断流之后唯一还能把已收到的 delta 归上账的东西，所以五个键一个都不能缺。

    第五键 `chain` 自 2026-12-21 起在场（`resume/project-roadmap.md` 四·任务 2 第 ③ 格）：
    两档的**帧形不再分岔**（agent 档也发 delta），于是「这一段是谁答的」从此只由这一枚键说。
    它是**必填**而不是带默认值的可选键：给了默认值，漏传的调用点会静默发出一枚写死的链名，
    而链名错的症状是界面把 agent 的读数归到固定管线上——正是本仓最怕的那种假读数。
    """
    frame = meta_frame(
        session_id=7, message_id=8, model="qwen-plus", acl_version=12345, chain="agent"
    )
    assert _data_of(frame) == {
        "session_id": 7,
        "message_id": 8,
        "model": "qwen-plus",
        "acl_version": 12345,
        "chain": "agent",
    }


def test_delta_frame_is_a_dumb_pipe_that_passes_an_empty_string_through() -> None:
    """「只发非空」这条闸住在发射点（`complete.py` 的 `if text:`），不住在这里。

    两处各判一遍就是两个真值来源；漂移的形状是「发射点放行空块、帧层吃掉」，此时前缀不变式
    仍然成立而客户端渲染少一拍。帧层保持哑，判据只有一处。
    """
    assert _data_of(delta_frame("")) == {"text": ""}


def test_done_frame_key_set_is_the_column_projection_plus_two_identity_columns() -> None:
    """键集现拼自 `column_values()`，加 `role` / `ordinal`。

    这里断 `PRODUCED_COLUMNS`（活值）而不是抄清单：加一列 `qa_message` 时不必来改这条，
    而 `tests/test_api_docs.py` 读真响应的键集与文档对拍，会替我们炸。
    """
    outcome = AnswerOutcome(
        content="答",
        requested_model="qwen3.8-flash",
        model="qwen-plus",
        degraded_codes=("model_fallback",),
    )
    payload = _data_of(done_frame(outcome=outcome, role=MessageRole.ASSISTANT.value, ordinal=3))
    assert set(payload) == PRODUCED_COLUMNS | {"role", "ordinal"}
    assert payload["content"] == "答"
    assert payload["model"] == "qwen-plus"
    assert payload["requested_model"] == "qwen3.8-flash"
    assert payload["is_degraded"] is True
    assert payload["degraded_codes"] == ["model_fallback"]
    assert payload["role"] == "assistant"
    assert payload["ordinal"] == 3


def test_done_frame_is_json_encodable_for_every_refusal_reason() -> None:
    """`refusal_reason` 是 StrEnum，直接塞进 dict 会炸在 `encode_sse` 的 json 里。

    `column_values()` 已经收成 `.value` 了，本条防的是「将来有人改成塞枚举本体」——那种改动
    在非流式路径上照样写库成功，只有 SSE 这一侧会炸，而它炸在响应已经开始流之后。
    """
    for reason in RefusalReason:
        frame = done_frame(
            outcome=AnswerOutcome(content="半截", refusal_reason=reason),
            role=MessageRole.ASSISTANT.value,
            ordinal=0,
        )
        assert _data_of(frame)["refusal_reason"] == reason.value


def test_error_frame_reads_the_same_projection_as_the_envelope() -> None:
    """首字前是信封、首字后是帧，**两处必须是同一份投影**，否则同一次故障有两条码。"""
    exc = NotFoundError("知识库不存在")
    code, message = failure_reads(exc)
    assert _data_of(error_frame(exc)) == {"code": code, "message": message}


def test_error_frame_never_leaks_detail_or_exception_text() -> None:
    """只认 `AppError`：其余折成固定话术，`detail` 与异常文本一律不进响应（规矩 21）。"""
    leaked = error_frame(UpstreamError("上游失败", detail="dsn=mysql://root:pw@host"))
    assert "root:pw" not in leaked
    plain = error_frame(RuntimeError("SELECT * FROM chunk 失败"))
    assert _data_of(plain) == {"code": "internal_error", "message": "服务内部错误"}
    assert "SELECT" not in plain


def test_ping_frame_is_defined_but_nothing_emits_it_this_round() -> None:
    """帧名在场、生产不产出，是写清楚的范围：步 N 没量到上游真发 keepalive（退 2）。

    客户端要**预先**登记事件名（未知事件被忽略而非报错），所以名字先进契约；等到真上发射点时
    它已经在 `docs/api.md` 里了。
    """
    assert _data_of(ping_frame()) == {}
    root = Path(stream.__file__ or "").parent
    emitters = [
        path.name
        for path in root.glob("*.py")
        if path.name != "stream.py" and "ping_frame" in path.read_text(encoding="utf-8")
    ]
    assert emitters == []


# --- 3. 帧名全集 -------------------------------------------------------------


def test_the_frame_vocabulary_is_exactly_the_five_agreed_names() -> None:
    """wire 值按字面量断：改名是 breaking change，正确症状是这条红，而不是跟着常量一起绿。"""
    assert frozenset({"meta", "delta", "done", "error", "ping"}) == FRAME_NAMES


def test_no_call_site_can_invent_a_sixth_frame_name() -> None:
    """发帧只允许经由本模块的构造函数，且它传的必须是那五个名字之一。

    按 AST 扫本模块的 `encode_sse(...)` 调用点。`api/chat.py` 自拼一帧绕得过本用例（那条由
    review 口径管：全仓只有 `encode_sse` 构造 SSE），但**本模块内**多出一帧是可证的，
    而新增一帧最可能先落在这里——帧层是唯一有 payload 语义的地方。
    """
    tree = ast.parse(Path(stream.__file__ or "").read_text(encoding="utf-8"))
    constants: dict[str, str] = {}
    for node in tree.body:
        # 帧名常量逐个带 `Final` 标注，即 `ast.AnnAssign`；只认 `ast.Assign` 会扫出一张空表。
        if isinstance(node, ast.Assign):
            if not node.targets:
                continue
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        else:
            continue
        if (
            isinstance(target, ast.Name)
            and isinstance(value, ast.Constant)
            and isinstance(value.value, str)
        ):
            constants[target.id] = value.value
    assert constants, "一个常量都没扫到，说明本用例的 AST 与被测模块的声明形状脱节了"

    emitted: set[str] = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
            continue
        if node.func.id != "encode_sse" or not node.args:
            continue
        name = node.args[0]
        assert isinstance(name, ast.Name), "帧名必须是模块常量，不许内联字面量或 f-string"
        assert name.id in constants, f"未知帧名常量 {name.id}"
        emitted.add(constants[name.id])
    assert emitted == set(FRAME_NAMES), f"帧名构造函数不全：{sorted(emitted)}"


# --- 4. 通道 -----------------------------------------------------------------


def test_events_arrive_in_the_order_they_were_offered() -> None:
    relay = DeltaRelay()
    assert relay.offer(RelayDelta("甲")) is True
    assert relay.take(TICK) == RelayDelta("甲")


def test_offering_past_capacity_parks_the_producer_instead_of_dropping() -> None:
    """容量沿用 `llm/streaming.py` 的 `PUMP_QUEUE_SIZE`，不另开一个数。

    两步分开断：**没弃流、只是读不过来**时第二件停在投递上（无界实现会在这里立刻返回
    `True`）；随后封口，它带 `False` 脱身，而第一件**仍在队列里**——不丢、也不挤掉。
    第一步的等待只在反向读（「仍未返回」），所以慢机器最多让它多等，不会把正确实现判红。
    """
    relay = DeltaRelay()
    assert relay.offer(RelayDelta("甲")) is True

    results: list[bool] = []
    producer = threading.Thread(target=lambda: results.append(relay.offer(RelayDelta("乙"))))
    producer.start()
    try:
        producer.join(PARK_SECONDS)
        assert results == [], "投递越过容量上限直接成功——队列不是有界的"

        relay.stop()
        producer.join(JOIN_SECONDS)
        assert not producer.is_alive(), "封口后线程仍未脱身，说明投递不看停止旗标"
    finally:
        relay.stop()
    assert results == [False]
    assert relay.take(TICK) == RelayDelta("甲")
    assert relay.take(TICK) is None, "第二件被塞进了队列，说明溢出时挤掉了已投的"


def test_a_stopped_channel_keeps_already_queued_events_and_reports_false() -> None:
    """封口不清空队列。

    客户端刚走时队列里可能还压着一件。「清空」这个动作本身会给将来的第二个消费者造成
    「投成功了却没送到」的假象，而那条链上没有任何地方能把它读出来。
    """
    relay = DeltaRelay()
    assert relay.offer(RelayDelta("甲")) is True
    relay.stop()
    assert relay.stopped is True
    assert relay.offer(RelayDelta("乙")) is False
    assert relay.take(TICK) == RelayDelta("甲")


def test_stop_is_idempotent() -> None:
    """生成器的 `finally` 与端点的失败路径都会封口，重复调用不许炸。"""
    relay = DeltaRelay()
    relay.stop()
    relay.stop()
    assert relay.stopped is True


def test_take_on_an_empty_channel_times_out_to_none_instead_of_raising() -> None:
    assert DeltaRelay().take(TICK) is None


def test_the_channel_declares_no_capacity_number_of_its_own() -> None:
    """通道不自带容量数值：两个数都复用 `llm/streaming.py` 的常量。

    两处同语义（「不假装缓冲」的容量、「弃流之后最多还活多久」的 tick）写成两个数就会漂。
    按 AST 断，与 `test_workers_claim.py` 数事务配额同一手法。
    """
    tree = ast.parse(Path(stream.__file__ or "").read_text(encoding="utf-8"))
    relay = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "DeltaRelay"
    )
    init = next(
        node for node in relay.body if isinstance(node, ast.FunctionDef) and node.name == "__init__"
    )
    literals = {
        node.value
        for node in ast.walk(init)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float))
    }
    assert literals == set(), f"构造函数里出现了自量的数值：{sorted(literals)!r}"
    source = Path(stream.__file__ or "").read_text(encoding="utf-8")
    assert "PUMP_QUEUE_SIZE" in source and "PUMP_PUT_TICK_SECONDS" in source


# --- 5. 事件本体 -------------------------------------------------------------


#: 四件各取第一个字段名：frozen dataclass 的 `__setattr__` 只对**已知字段**抛
#: `FrozenInstanceError`，未知名字会走到 slots 的 `AttributeError`，那是另一种错法。
@pytest.mark.parametrize(
    ("event", "field_name"),
    [
        (RelayHead(session_id=1, message_id=2), "session_id"),
        (RelayDelta("甲"), "text"),
        (RelayDone(outcome=AnswerOutcome("答"), role="assistant", ordinal=0), "outcome"),
        (RelayFailure(error=RuntimeError()), "error"),
    ],
)
def test_relay_events_are_immutable(event: object, field_name: str) -> None:
    """跨线程传的东西必须不可变：答案线程与生成器同时读一件，改它就是一次数据竞争。"""
    assert dataclasses.is_dataclass(event)
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(event, field_name, "改写")


def test_relay_failure_carries_the_exception_not_a_projection_of_it() -> None:
    """折成 `(code, message)` 的时机在 HTTP 侧，不在线程侧。

    同一颗异常有两种出口形状：还没吐过字就原样 raise（信封 + 正确状态码），已经吐过字才发
    `error` 帧。线程侧先折就把这个选择权丢掉了。
    """
    exc = NotFoundError("没有这个会话")
    assert RelayFailure(error=exc).error is exc
