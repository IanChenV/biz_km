"""首字量具的判定表：网络被收敛成「起子进程」那四段，于是帧解析与三态判定可以离线全跑。

`tools/probe_first_token.py`（触网层 + CLI）与 `tools/probe_first_token_read.py`（常量、帧解析、
判定、报告、argv 构造）都不进 `make test`（无凭据、无网络、无真依赖），前者对仓库的唯一产出是
「可以抄进 `rules/generation.md` 的那几个时刻」。那句话最坏的错误不是报错，而是**看起来合理**：
把首字节读成 TTFB、把一次拒答读成「端点不发 delta」、把 curl 自己的缓冲读成服务端的慢——
三种错法各会指使人去动错的旋钮。所以这里钉的是判定表，尤其这五族：

1. **时刻的含义**：首字节 ≠ 首个正文 delta，两者的差值才是「检索 + 生成」（口径 1）。
2. **没量到与量到别的形状不许合并**：`REFUSED` / `STREAM_ERROR` / `ABORTED` / `NOT_SSE` /
   `UNAVAILABLE` 各有自己的话，退码也各自有归属（口径 4）。
3. **无读数的列整列消失**：`aggregate_of` 填 0 就把「没量到」说成「0 秒到」。
4. **argv 里只有头名没有凭据值**：探针把身份头与 `--no-buffer` 交给 curl，
   但绝不把 `dashscope_api_key` 一类拼进命令行（`ps` 里看得见，口径 5）。
5. **档位与它的实测链是两格事实**（2026-12-22 加，任务 2 的 §9 分解要用）：`mode_requested` 是请求
   里写的，`chain_observed` 只从 `meta.chain` 读、**绝不拿请求值顶替**；两档的读数**不许进同一行
   聚合**（那会把两条链的 TTFB 平均成一个两边都不是的数）；「跳数没读到」与「跳数为 0」也不许互顶。
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import get_args

import pytest

import kb.tools.probe_first_token as entry_module
import kb.tools.probe_first_token_read as read_module
from kb.api import stream
from kb.api.chat import ChatMode
from kb.api.stream import DELTA_DELTA, DELTA_DONE, DELTA_ERROR, DELTA_META
from kb.tools.probe_first_token_read import (
    CHAT_PATH,
    DOCUMENTS_PATH,
    OUTCOME_NOTE,
    PROBE_QUESTION,
    TAIL_CHARS,
    Frame,
    Outcome,
    Sample,
    Surface,
    aggregate_of,
    build_request_argv,
    build_stream_argv,
    chat_body,
    classify,
    content_type_of_headers,
    exit_code_for,
    first_delta_frame_of,
    head_frame_of,
    parse_frames,
    report_lines,
    status_code_of_headers,
    tail_text,
    to_sample,
    wait_until_ready,
)

SSE_CONTENT_TYPE = "text/event-stream; charset=utf-8"


def _frame_text(event: str, payload: object) -> bytes:
    """按 `api/stream.py:encode_sse` 的形状拼一帧（`data` 恒一行、中文不转义）。"""
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()


def _surface(
    frames: tuple[Frame, ...],
    *,
    status: int | None = 200,
    content_type: str = SSE_CONTENT_TYPE,
    first_byte_at: float | None = 0.1,
    tail_unterminated: bool = False,
    timed_out: bool = False,
    curl_exit: int = 0,
) -> Surface:
    return Surface(
        status=status,
        content_type=content_type,
        frames=frames,
        first_byte_at=first_byte_at,
        bytes_total=1,
        tail_unterminated=tail_unterminated,
        timed_out=timed_out,
        curl_exit=curl_exit,
    )


def _frame(event: str, payload: object, at: float = 0.1) -> Frame:
    return Frame(event=event, at_seconds=at, payload=payload, parses=isinstance(payload, dict))


def _report(
    samples: tuple[Sample, ...],
    *,
    boot_seconds: float | None = None,
    drain_notes: tuple[str, ...] = (),
) -> str:
    return "\n".join(
        report_lines(
            samples,
            base_url="http://127.0.0.1:1",
            spawned=False,
            boot_seconds=boot_seconds,
            drain_notes=drain_notes,
        )
    )


# ---------------------------------------------------------------- 帧解析：时刻与边界


def test_a_frame_split_across_two_reads_arrives_once_at_the_last_byte():
    """TCP 分块不许改变帧数——`parse_frames` 攒缓冲，不按 read 边界切。"""
    whole = _frame_text(DELTA_META, {"session_id": 7})
    first, second = whole[:12], whole[12:]
    surface = parse_frames(
        ((0.10, first), (0.40, second)),
        status=200,
        content_type=SSE_CONTENT_TYPE,
    )
    assert len(surface.frames) == 1
    assert surface.frames[0].event == DELTA_META
    # 时刻挂在**收全的那一刻**，不是首字节那一刻
    assert surface.frames[0].at_seconds == pytest.approx(0.40)
    assert surface.first_byte_at == pytest.approx(0.10)


def test_crlf_line_endings_are_normalized_before_splitting():
    """SSE 允许 `\\r\\n`；量具不许要求端点只用 `\\n`。"""
    raw = b'event: meta\r\ndata: {"session_id": 3}\r\n\r\n'
    surface = parse_frames(((0.2, raw),), status=200, content_type=SSE_CONTENT_TYPE)
    assert surface.tail_unterminated is False
    assert surface.frames[0].payload == {"session_id": 3}


def test_an_unterminated_tail_is_reported_and_is_not_a_frame():
    """流在帧中间断掉时：尾巴**不算帧**，但 `tail_unterminated` 必须为真。"""
    whole = _frame_text(DELTA_META, {"session_id": 1})
    partial = _frame_text(DELTA_DELTA, {"text": "半截"})[:-4]
    surface = parse_frames(
        ((0.1, whole), (0.5, partial)), status=200, content_type=SSE_CONTENT_TYPE
    )
    assert [frame.event for frame in surface.frames] == [DELTA_META]
    assert surface.tail_unterminated is True


def test_an_unparsable_data_line_is_not_read_as_an_empty_payload():
    """半截 JSON 解不成 ⇒ `parses=False`。把它当成空 dict，「正文为空」与「帧没收全」就同形了。"""
    raw = b'event: delta\ndata: {"text": "a\n\n'
    surface = parse_frames(((0.1, raw),), status=200, content_type=SSE_CONTENT_TYPE)
    frame = surface.frames[0]
    assert frame.parses is False
    assert frame.delta_text == ""


def test_a_non_object_data_line_is_not_read_as_a_payload():
    """`data: []` 解得开但不是对象：帧名留着，payload 与 parses 都保持「没读到」。"""
    surface = parse_frames(
        ((0.1, b"event: done\ndata: []\n\n"),), status=200, content_type=SSE_CONTENT_TYPE
    )
    frame = surface.frames[0]
    assert frame.event == DELTA_DONE
    assert frame.parses is False
    assert frame.payload == {}


def test_empty_chunks_produce_no_frames_and_no_first_byte():
    surface = parse_frames((), status=None, content_type="", curl_exit=7)
    assert surface.frames == ()
    assert surface.first_byte_at is None
    assert surface.bytes_total == 0
    assert classify(surface) is Outcome.UNAVAILABLE


def test_the_frame_names_come_from_the_endpoint_module_not_a_private_copy():
    """帧名从 `api.stream` import，不在读数层另立一份。抄字面量的坏法是**静默**的：端点改名那天
    所有帧都读成「无 delta」，于是每一发都判成拒答，报告照样印出一个 VERDICT。

    只比字符串值挡不住这个（同名同值的私有副本过得了 `==`），所以判的是来源。"""
    tree = ast.parse(Path(read_module.__file__).read_text(encoding="utf-8"))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.level == 2 and node.module == "api.stream"
        for alias in node.names
    }
    defined = {
        target.id
        for node in tree.body  # 只看模块级：函数内的局部名不是第二个真值源
        if isinstance(node, (ast.Assign, ast.AnnAssign))
        for target in ([node.target] if isinstance(node, ast.AnnAssign) else node.targets)
        if isinstance(target, ast.Name)
    }
    for name in ("DELTA_META", "DELTA_DELTA", "DELTA_DONE", "DELTA_ERROR"):
        assert name in imported, name
        assert name not in defined, name
        assert getattr(read_module, name) == getattr(stream, name)


def test_a_lone_delta_frame_is_recognized_as_content_and_still_needs_a_terminal():
    """认得出这是 delta，才判得出「缺终帧」——两件事分属两个判定点，合并就看不出该查哪一处。"""
    surface = parse_frames(
        ((0.1, _frame_text(DELTA_DELTA, {"text": "x"})),), status=200, content_type=SSE_CONTENT_TYPE
    )
    assert first_delta_frame_of(surface) is not None
    assert classify(surface) is Outcome.ABORTED


# ---------------------------------------------------------------- 帧挑选：不拿 delta 顶 meta


def test_the_head_is_only_the_meta_frame():
    """没有 meta 就回 None，**不许拿 delta 顶替**——顶了就看不出 peek 那一支没走成。"""
    surface = _surface(
        (_frame(DELTA_DELTA, {"text": "正文"}, 0.2), _frame(DELTA_DONE, {"role": "assistant"}, 0.3))
    )
    assert head_frame_of(surface) is None
    assert first_delta_frame_of(surface).at_seconds == pytest.approx(0.2)


def test_an_empty_delta_is_not_the_first_content_delta():
    """`delta_frame` 允许空块落地（判空在发射点），所以空串 delta 不算「首字到了」。"""
    surface = _surface(
        (
            _frame(DELTA_DELTA, {"text": ""}, 0.2),
            _frame(DELTA_DELTA, {"text": "真"}, 0.9),
        )
    )
    first = first_delta_frame_of(surface)
    assert first.at_seconds == pytest.approx(0.9)


def test_a_delta_without_a_text_key_reads_as_empty():
    frame = _frame(DELTA_DELTA, {"content": "键名不对"}, 0.2)
    assert frame.delta_text == ""
    assert first_delta_frame_of(_surface((frame,))) is None


# ---------------------------------------------------------------- 三态判定的次序


@pytest.mark.parametrize(
    ("status", "content_type", "curl_exit", "expected"),
    [
        (None, "", 7, Outcome.UNAVAILABLE),
        (200, "", 18, Outcome.UNAVAILABLE),
        (500, "application/json", 0, Outcome.NOT_SSE),
        (200, "application/json", 0, Outcome.NOT_SSE),
        (404, SSE_CONTENT_TYPE, 0, Outcome.NOT_SSE),
    ],
)
def test_the_connection_layer_is_judged_before_the_frame_layer(
    status, content_type, curl_exit, expected
):
    """越靠近连接层越先判：`curl_exit != 0` 时哪怕状态行在，也是「没跑成」而不是「信封」。"""
    surface = _surface(
        (_frame(DELTA_META, {"session_id": 1}), _frame(DELTA_DONE, {})),
        status=status,
        content_type=content_type,
        curl_exit=curl_exit,
    )
    assert classify(surface) is expected


def test_an_error_frame_wins_over_a_missing_terminal():
    """`error` 帧是**首字之后**的失败，比「没终帧」更有信息量 ⇒ 判 STREAM_ERROR 而不是 ABORTED。"""
    surface = _surface((_frame(DELTA_META, {}), _frame(DELTA_ERROR, {"code": "model_call_failed"})))
    assert classify(surface) is Outcome.STREAM_ERROR


def test_a_refusal_is_a_terminal_without_content_not_a_failure():
    """空索引那一发：有 meta 有 done、零正文 delta ⇒ `REFUSED`（口径 4）。"""
    surface = _surface((_frame(DELTA_META, {}), _frame(DELTA_DONE, {"outcome": "refused"})))
    assert classify(surface) is Outcome.REFUSED


def test_no_terminal_and_no_error_frame_is_an_abort():
    surface = _surface((_frame(DELTA_META, {}), _frame(DELTA_DELTA, {"text": "半"})))
    assert classify(surface) is Outcome.ABORTED


def test_a_read_timeout_is_an_abort_even_with_a_terminal_frame():
    """`timed_out` 时 frames 是**截断到那一刻**的读数，终帧在场也不能说这一发跑完了。"""
    surface = _surface(
        (_frame(DELTA_META, {}), _frame(DELTA_DONE, {})), timed_out=True, tail_unterminated=True
    )
    assert classify(surface) is Outcome.ABORTED


def test_a_full_turn_with_content_is_ok():
    surface = _surface(
        (
            _frame(DELTA_META, {"session_id": 9}, 0.05),
            _frame(DELTA_DELTA, {"text": "答案"}, 1.2),
            _frame(DELTA_DONE, {"role": "assistant", "ordinal": 1}, 1.3),
        )
    )
    assert classify(surface) is Outcome.OK


def test_every_outcome_has_its_own_note_and_no_two_share_one():
    """规矩 10：五句合并成「没量到」就看不出该查什么；两句相同同样没用（那是把两种坏法折成一种）。
    含 OK 一起断，是因为「OK 也有注」才说明这张表是每种结论一行，而不是只给失败兜底。"""
    notes = [OUTCOME_NOTE[outcome] for outcome in Outcome]
    assert all(note.strip() for note in notes)
    assert len(set(notes)) == len(notes)
    assert len(notes) == 6


def test_the_notes_point_at_different_places_to_check():
    """`REFUSED` 说查索引、`NOT_SSE` 说查首字之前、`UNAVAILABLE` 说查 curl——三句话必须指向三处。
    同义改写（三句「这一发没跑成」）过得了上面那条去重，所以这里钉的是各自独有的落点。"""
    assert "索引" in OUTCOME_NOTE[Outcome.REFUSED]
    assert "信封" in OUTCOME_NOTE[Outcome.NOT_SSE]
    assert "curl" in OUTCOME_NOTE[Outcome.UNAVAILABLE]
    assert "error" in OUTCOME_NOTE[Outcome.STREAM_ERROR]


# ---------------------------------------------------------------- 读数聚合


def test_to_sample_reads_two_moments_out_of_the_frames():
    surface = _surface(
        (
            _frame(DELTA_META, {"session_id": 4}, 0.041),
            _frame(DELTA_DELTA, {"text": "第一"}, 1.5),
            _frame(DELTA_DELTA, {"text": "第二句"}, 1.9),
            _frame(DELTA_DONE, {}, 2.0),
        )
    )
    sample = to_sample(surface, mode="agent", turn=2)
    assert sample.mode_requested == "agent"
    assert sample.turn == 2
    assert sample.chain_observed == ""
    assert sample.first_byte_at == pytest.approx(0.1)
    assert sample.head_at == pytest.approx(0.041)
    assert sample.first_delta_at == pytest.approx(1.5)
    assert sample.last_frame_at == pytest.approx(2.0)
    assert sample.delta_frames == 2
    assert sample.content_chars == len("第一") + len("第二句")


def test_a_column_without_any_reading_disappears_instead_of_being_zero():
    """填 0 会把「没量到」说成「0 秒到」——那正是口径 4 要挡的事。"""
    samples = (
        Sample(
            outcome=Outcome.REFUSED,
            first_byte_at=0.3,
            head_at=0.4,
            first_delta_at=None,
            last_frame_at=0.5,
            delta_frames=0,
            content_chars=0,
            bytes_total=88,
            mode_requested="fixed",
            chain_observed="fixed",
            turn=1,
        ),
    )
    aggregate = aggregate_of(samples)
    assert "首个带正文 delta" not in aggregate
    assert aggregate["首字节"] == (pytest.approx(0.3), pytest.approx(0.3), pytest.approx(0.3))


def test_the_median_averages_the_two_middle_values_of_an_even_run():
    def sample(first_delta: float) -> Sample:
        return Sample(
            outcome=Outcome.OK,
            first_byte_at=0.1,
            head_at=0.2,
            first_delta_at=first_delta,
            last_frame_at=0.3,
            delta_frames=1,
            content_chars=1,
            bytes_total=1,
            mode_requested="fixed",
            chain_observed="fixed",
            turn=1,
        )

    aggregate = aggregate_of(tuple(sample(value) for value in (1.0, 3.0, 2.0, 4.0)))
    low, middle, high = aggregate["首个带正文 delta"]
    assert (low, middle, high) == (pytest.approx(1.0), pytest.approx(2.5), pytest.approx(4.0))


# ---------------------------------------------------------------- 退码


@pytest.mark.parametrize(
    ("outcomes", "expected"),
    [
        ((Outcome.OK,), 0),
        ((Outcome.REFUSED, Outcome.OK), 0),
        ((Outcome.REFUSED,), 1),
        ((Outcome.NOT_SSE,), 1),
        ((Outcome.STREAM_ERROR,), 1),
        ((Outcome.ABORTED,), 1),
        ((Outcome.NOT_SSE, Outcome.UNAVAILABLE), 2),
        ((), 1),
    ],
)
def test_the_exit_code_separates_did_not_measure_from_could_not_run(outcomes, expected):
    """`NOT_SSE` 是 1 不是 2：信封是端点的**正确**行为，只是它没回答这三问。"""
    assert exit_code_for(outcomes) == expected


# ---------------------------------------------------------------- 报告措辞


#: 一发跑完的帧表（有正文、有终帧）。
_OK_FRAMES = (
    _frame(DELTA_META, {"session_id": 9}, 0.05),
    _frame(DELTA_DELTA, {"text": "答"}, 1.0),
    _frame(DELTA_DONE, {}, 1.1),
)
#: 一发拒答的帧表（有终帧、零正文）。
_REFUSED_FRAMES = (_frame(DELTA_META, {}), _frame(DELTA_DONE, {}))


def _run_sample(
    frames: tuple[Frame, ...] = _OK_FRAMES,
    *,
    mode: str = "fixed",
    turn: int = 1,
) -> Sample:
    """报告那几发共用的读数。这里给缺省值**不违反**「读数层不持有档位缺省」——那条约束管的是
    生产调用点会不会漏递，本文件每处都显式递了名，缺的只是懒得写第二遍。"""
    return to_sample(_surface(frames), mode=mode, turn=turn)


def test_the_report_states_the_identity_source_and_the_boundaries():
    """报告每行自带边界：身份是注入头不是 P7 登录态、boot 不计入时刻、一发不是容量结论。"""
    lines = report_lines(
        (_run_sample(),),
        base_url="http://127.0.0.1:1234",
        spawned=True,
        boot_seconds=2.5,
        drain_notes=(),
    )
    text = "\n".join(lines)
    assert "http://127.0.0.1:1234" in text
    assert "本探针自起的服务" in text
    assert "IDENTITY_SOURCE=trusted_headers" in text
    assert "不计入下面任何时刻" in text
    assert "不是容量结论" in text
    assert "正文未回显" in text
    assert "VERDICT: ok" in text
    assert "答" not in text


def test_a_refused_run_is_reported_with_what_to_check_instead():
    text = _report((_run_sample(_REFUSED_FRAMES),))
    assert "run 1: refused" in text
    assert "不该查帧装配" in text
    assert "VERDICT: refused" in text
    # 没有 boot 读数时不许印一行「服务启动到 readyz：0.00s」
    assert "readyz" not in text


def test_the_verdict_prefers_the_run_that_measured_something():
    """一发拒答 + 一发跑通 ⇒ 整体报 ok：`_verdict` 取「最有信息量的那一发」，
    按第一发报会把量到的两个时刻说成没量到。"""
    ok = _run_sample()
    refused = _run_sample(_REFUSED_FRAMES)
    text = _report((refused, ok))
    assert "VERDICT: ok" in text
    assert "run 2: ok" in text


def test_drain_notes_are_reported_before_the_per_run_lines():
    """排空那几行要说在服务启动与读数之间：读数只有在「队列已经跑完」的前提下才可解释，
    把它印在最后就成了一句没人回去看的脚注。"""
    note = "排空：worker 退 0 rounds=3"
    lines = _report((_run_sample(_REFUSED_FRAMES),), drain_notes=(note,)).splitlines()
    first_run = next(index for index, line in enumerate(lines) if line.startswith("run 1"))
    assert lines.index(note) < first_run


def test_the_report_counts_characters_instead_of_echoing_the_answer():
    """口径 5：只报计数与时刻。答案正文进 stdout 会被终端回放、被贴进工单，
    与 `http-entry.md` 那条「正文不落日志」是同一族的边界。数个数仍然要说得出「有正文」。"""
    body = "报销要走总经理"
    frames = (
        _frame(DELTA_META, {}, 0.05),
        _frame(DELTA_DELTA, {"text": body}, 1.0),
        _frame(DELTA_DONE, {}, 1.1),
    )
    report = _report((_run_sample(frames),))
    assert body not in report
    assert f"正文字符 {len(body)}" in report


# ---------------------------------------------------------------- argv 构造


def test_the_streaming_call_turns_off_curls_own_buffering():
    """不加 `--no-buffer` 量到的是 curl 攒满 stdio 缓冲那一刻，不是服务端的首字时刻。"""
    argv = build_stream_argv(
        "http://127.0.0.1:1/v1/chat/stream",
        headers={"content-type": "application/json"},
        body='{"question": "q"}',
        header_dump="/tmp/h",
        timeout=180.0,
    )
    assert "--no-buffer" in argv
    assert "--max-time" in argv and "180" in argv
    assert argv[-1] == "http://127.0.0.1:1/v1/chat/stream"


def test_a_non_timing_request_carries_no_buffering_flag_and_no_body_by_default():
    argv = build_request_argv("http://127.0.0.1:1/readyz", timeout=5.0)
    assert "--no-buffer" not in argv
    assert "--data-binary" not in argv
    assert argv[-1] == "http://127.0.0.1:1/readyz"


def test_the_multipart_upload_carries_only_the_identity_headers():
    """multipart 那发**不带** `content-type`：curl 自己生成 boundary，我们写一个它就发不出去。"""
    argv = build_request_argv(
        f"http://127.0.0.1:1{DOCUMENTS_PATH}",
        headers={"x-tenant-id": "1", "x-user-id": "1"},
        form=("kb_id=3", "file=@/tmp/a.md;text=text/markdown"),
        header_dump="/tmp/h",
        output="/tmp/body",
        timeout=30.0,
    )
    assert not any(arg.lower().startswith("content-type:") for arg in argv)
    assert "x-tenant-id: 1" in argv and "x-user-id: 1" in argv
    assert "-o" in argv and "/tmp/body" in argv


def test_no_credential_ever_reaches_the_command_line():
    """`ps` 看得见整条 argv，所以凭据只能是子进程从环境里读，不许出现在参数字符串里。"""
    argv = build_stream_argv(
        f"http://127.0.0.1:1{CHAT_PATH}",
        headers={"x-tenant-id": "1", "x-user-id": "2", "content-type": "application/json"},
        body=chat_body(question=PROBE_QUESTION, kb_id=3, session_id=None, mode="fixed"),
        header_dump="/tmp/h",
        timeout=60.0,
    )
    joined = "\n".join(argv).lower()
    assert "dashscope" not in joined
    assert "api-key" not in joined
    assert "authorization" not in joined


# ---------------------------------------------------------------- 头解析


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\n", 200),
        (b"HTTP/1.1 302 Found\r\nlocation: /x\r\n\r\nHTTP/1.1 200 OK\r\n", 200),
        (b"", None),
        (b"curl: (7) Failed to connect\r\n", None),
    ],
)
def test_the_status_line_is_taken_from_the_last_hop(raw, expected):
    assert status_code_of_headers(raw) == expected


def test_the_content_type_lookup_is_case_insensitive_on_the_name():
    assert content_type_of_headers(b"HTTP/1.1 200 OK\r\nContent-Type: Text/Event-Stream\r\n") == (
        "text/event-stream"
    )
    assert content_type_of_headers(b"HTTP/1.1 200 OK\r\n") == ""


def test_a_charset_suffix_does_not_turn_the_stream_into_an_envelope():
    """端点发的是 `text/event-stream; charset=utf-8`，判定只认前缀——写全等会让每一发都判 NOT_SSE，
    而那句话指向「首字之前就失败了」，把人支去查身份层而不是查 content-type 比较。"""
    assert SSE_CONTENT_TYPE.startswith("text/event-stream")
    assert SSE_CONTENT_TYPE != "text/event-stream"  # 这一发带后缀，等值比较就会误判
    surface = parse_frames(
        ((0.1, _frame_text(DELTA_META, {"session_id": 1})),),
        status=200,
        content_type=SSE_CONTENT_TYPE,
    )
    assert classify(surface) is not Outcome.NOT_SSE


# ---------------------------------------------------------------- readyz 轮询


def test_wait_until_ready_stops_at_the_first_green_probe():
    calls: list[int] = []

    def probe() -> int | None:
        calls.append(len(calls))
        return 200 if len(calls) == 3 else None

    slept: list[float] = []
    clock = iter((0.0, 1.0, 2.0, 3.0, 4.0))
    ready = wait_until_ready(
        probe,
        deadline=10.0,
        now=lambda: next(clock),
        sleep=slept.append,
        poll_seconds=0.5,
    )
    assert ready is True
    assert len(calls) == 3
    assert slept == [0.5, 0.5]


def test_wait_until_ready_gives_up_at_the_deadline_without_sleeping_again():
    """到点就回 False：`readyz` 不绿而继续等，读数会全空而退码是 1——那是让人去查上游的形状。"""
    slept: list[float] = []
    clock = iter((0.0, 2.0))  # 第二次问时钟就已经到点
    ready = wait_until_ready(
        lambda: None, deadline=2.0, now=lambda: next(clock), sleep=slept.append, poll_seconds=0.5
    )
    assert ready is False
    assert slept == [0.5]  # 到点之后不再睡：那会把 90s 的上界睡成两次 90s


def test_a_degraded_readiness_is_not_ready():
    """/readyz 在依赖坏时回 503 + degraded。把「有响应」读成「可以开测」，
    接下来量到的会是 502 而不是慢，而报告仍然照印两个时刻的空格。"""
    ready = wait_until_ready(lambda: 503, deadline=0.0, now=lambda: 0.0, sleep=lambda _s: None)
    assert ready is False


# ---------------------------------------------------------------- 请求体与尾巴


def test_a_first_turn_omits_the_session_key_entirely():
    """`session_id` 为 None 时**整键不出现**，而不是出现一个 null——那是对外契约的形状。"""
    assert json.loads(chat_body(question="q", kb_id=3, session_id=None, mode="fixed")) == {
        "question": "q",
        "kb_ids": [3],
        "mode": "fixed",
    }
    body = chat_body(question="q", kb_id=3, session_id=42, mode="agent")
    assert json.loads(body)["session_id"] == 42


def test_the_request_body_keeps_chinese_unescaped():
    body = chat_body(question="这份材料说了什么", kb_id=1, session_id=None, mode="fixed")
    assert "这份材料说了什么" in body
    assert "\\u" not in body


def test_a_short_input_is_returned_whole():
    """不足 `TAIL_CHARS` 就整段回，不截不补——截断在这里没有意义，长度上界才是它的唯一职责。"""
    assert tail_text("  短  ") == "短"
    assert tail_text("x" * TAIL_CHARS) == "x" * TAIL_CHARS


def test_tail_text_keeps_the_end_because_that_is_where_the_cause_is():
    """取尾巴不是省事：curl 与 uvicorn 的坏消息都是「前面是噪音、最后一行才是原因」。
    取头部会把 `Connection refused` 剪掉，而那是唯一那句有用的话。"""
    text = "HEADER_MARKER" + "n" * (TAIL_CHARS * 2) + "\nConnection refused\n"
    tail = tail_text(text)
    assert len(tail) == TAIL_CHARS
    assert tail.endswith("Connection refused")
    assert "HEADER_MARKER" not in tail


def test_tail_text_does_not_invent_content_for_a_blank_input():
    """空白输入回空串而不是 `" "`：调用点直接把它拼进失败话里，留一个空格会印出一行「原因： 」。"""
    assert tail_text("  \n\t ") == ""
    assert tail_text("") == ""


# ------------------------------------------------- 档位维度：请求档、实测档、分组、跳数
#
# 本节的**新接口一律经模块对象访问**（`read_module.chain_of` 而不是顶层 import）：顶层 import 表
# 加一个还没存在的名字会让整份文件停在收集期，于是 78 枚既有用例一起不跑——那既是「红」也是
# 「什么都没跑到」，分不出是哪一枚闸红（同 `docs/progress/p8-round3.md` 格 8 §1 那条短路教训）。


def _turn_sample(
    *,
    mode: str = "fixed",
    chain: str = "fixed",
    turn: int = 1,
    first_delta_at: float | None = 1.0,
    last_frame_at: float | None = 1.3,
    hops: int | None = 0,
    head_at: float | None = 0.1,
) -> Sample:
    """一发跑完的读数（判定层的字段表，不含帧）。分组与报告那几发用它，免得用例互相抄字段。"""
    return Sample(
        outcome=Outcome.OK,
        first_byte_at=0.1,
        head_at=head_at,
        first_delta_at=first_delta_at,
        last_frame_at=last_frame_at,
        delta_frames=2,
        content_chars=7,
        bytes_total=900,
        mode_requested=mode,
        chain_observed=chain,
        turn=turn,
        hops=hops,
    )


def test_the_request_body_always_names_the_tier_it_asks_for():
    """不发 `mode` 就把档位交给了服务端的缺省值，而那不是「我要 fixed」。"""
    asked = read_module.chat_body(question="q", kb_id=3, session_id=None, mode="agent")
    assert json.loads(asked)["mode"] == "agent"
    quiet = read_module.chat_body(question="q", kb_id=3, session_id=None, mode="fixed")
    assert json.loads(quiet)["mode"] == "fixed"


def test_leaving_out_the_tier_is_a_type_error_not_a_silent_default():
    """读数层**自己不持有任何档位缺省值**：漏传当场炸，而不是悄悄量到另一条链。

    这与 `api/stream.py:meta_frame` 的 `chain` 必填同一判例——给了默认值，漏传的调用点就会
    静默发出一枚写死的档名，症状是把 agent 的读数记到固定管线账上。"""
    with pytest.raises(TypeError):
        read_module.chat_body(question="q", kb_id=3, session_id=None)
    surface = _surface(_OK_FRAMES)
    with pytest.raises(TypeError):
        to_sample(surface)


def test_the_cli_accepts_exactly_the_tiers_the_endpoint_declares():
    """`--mode` 的值域只许等于 `ChatMode`：`typing.get_args` 现量，不抄第二份名单。

    另钉三件事：`--mode` 可重复以一次跑两档；`"both"` 这种**探针侧伪档位**必须被 argparse 拒——
    把「跑两档」做成 mode 的一个取值，就等于在这个端点枚举之外再造一个成员（正是 `api/chat.py`
    注释禁止的那一格形状）；不传时入口把「没指定」交给 `tiers_of` 而不是在 argparse 的 `default`
    上写死一档。**`--mode` 的缺省写 `None` 不写 `[]`**：实测（Python 3.13.3）`default=[]` 时
    argparse 把 default 那个列表**对象本身**交回（`parsed.mode is default` 为真），就地 append
    于是漏进同一个 parser 的下一次 parse——本用例正是「同一个 parser 连 parse 四次」的形状。
    同文件的 `--seed` 仍是 `default=[]`：它只被读、没人往它身上 append，所以那格成立的是
    「不触发」而不是「已挡住」，别拿本用例当成「全文件的 append 旗标都无此患」的证明。"""
    argv = ["--tenant-id", "1", "--user-id", "1", "--kb-id", "1"]
    parser = entry_module.build_parser()
    assert parser.parse_args(argv).mode is None
    assert list(parser.parse_args([*argv, "--mode", "agent"]).mode) == ["agent"]
    assert list(parser.parse_args([*argv, "--mode", "fixed", "--mode", "agent"]).mode) == [
        "fixed",
        "agent",
    ]
    declared = set(get_args(ChatMode))
    accepted = {
        choice
        for option in parser._actions
        if option.dest == "mode" and option.choices
        for choice in option.choices
    }
    assert accepted == declared, accepted
    with pytest.raises(SystemExit):
        parser.parse_args([*argv, "--mode", "both"])


def test_no_tiers_falls_back_to_the_one_the_caller_names_and_repeats_collapse():
    """把「没传旗标」折成档位的只有一处，且**兜底值由调用方递进来**：判定层写死 `"fixed"`
    就成了端点枚举之外的第二份名单（`ChatMode` 改值那天只有那里不红）。

    重复的 `--mode agent --mode agent` 折成一档：同一 repeat 里两枚同名档位会各自拿到会话分组、
    却共用同一个聚合标签，于是 `test_two_tiers_never_share_one_aggregate_row` 挡的正是那种混算。"""
    assert tuple(read_module.tiers_of(None, fallback="fixed")) == ("fixed",)
    assert tuple(read_module.tiers_of([], fallback="agent")) == ("agent",)
    assert tuple(read_module.tiers_of(["agent", "fixed"], fallback="fixed")) == ("agent", "fixed")
    assert tuple(read_module.tiers_of(["agent", "agent"], fallback="fixed")) == ("agent",)


def test_the_observed_tier_never_borrows_the_requested_one():
    """`meta.chain` 缺席就报空串，**不许拿请求值顶替**：顶了就把「服务端没说」读成「服务端说了」，
    而这两件事在本仓是分头钉的（格 9 的 `Run.chain` 用空串而不是 KeyError，同一判例）。"""
    with_chain = _surface(
        (_frame(DELTA_META, {"chain": "agent"}, 0.1), _frame(DELTA_DONE, {}, 0.2))
    )
    without = _surface((_frame(DELTA_META, {"session_id": 4}, 0.1), _frame(DELTA_DONE, {}, 0.2)))
    unparsable = _surface((_frame(DELTA_META, None, 0.1),))
    assert read_module.chain_of(with_chain) == "agent"
    assert read_module.chain_of(without) == ""
    assert read_module.chain_of(unparsable) == ""
    assert read_module.chain_of(_surface(())) == ""
    # 顶替真正的落点在**回填处**而不是在 `chain_of` 里：变异复验首通把
    # `chain_observed=chain_of(surface)` 改成 `... or mode` 时，只有上面四行是绿的
    # （杀它的是别处的时刻用例）。故这一发自己也走一遍 to_sample。
    assert read_module.to_sample(without, mode="agent", turn=1).chain_observed == ""


def test_an_unreported_tier_is_grouped_as_unreported_instead_of_under_the_request():
    label = read_module.group_label_of(_turn_sample(mode="agent", chain=""))
    assert "未报链" in label
    assert label != "agent"


def test_two_tiers_never_share_one_aggregate_row():
    """混档聚合会把两条链的 TTFB 平均成一个**两边都不是**的数——那是本文件 docstring 点名的
    「报告看起来合理但数字是错的」那一族，也是本次加档位维度唯一真正要挡的坏法。"""
    fixed = (
        _turn_sample(first_delta_at=1.0, last_frame_at=1.3),
        _turn_sample(first_delta_at=1.2, last_frame_at=1.5),
    )
    agent = (
        _turn_sample(mode="agent", chain="agent", first_delta_at=3.0, last_frame_at=3.3),
        _turn_sample(mode="agent", chain="agent", first_delta_at=3.2, last_frame_at=3.5),
    )
    groups = dict(read_module.groups_of(fixed + agent))
    assert set(groups) == {"fixed", "agent"}
    assert read_module.aggregate_of(fixed)["首个带正文 delta"][1] == pytest.approx(1.1)
    assert read_module.aggregate_of(agent)["首个带正文 delta"][1] == pytest.approx(3.1)
    text = _report(fixed + agent)
    assert "聚合 [fixed] 首个带正文 delta" in text
    assert "聚合 [agent] 首个带正文 delta" in text
    assert "2.100" not in text


def test_the_comparison_block_splits_the_wall_clock_into_the_three_named_segments():
    """§9 那句「不接受只报一个总秒数」在报告里的落点：三条分量各成一行且带两档差值。

    **对照行不许另起口径**：`首字 TTFB` 就是聚合列的 `首个带正文 delta` 中位数，同一个数在两处
    各算一次就是第二真值源（两半一旦漂移，报告内部自相矛盾而没人会去比它）。"""
    fixed = (
        _turn_sample(first_delta_at=1.0, last_frame_at=1.3, hops=0),
        _turn_sample(first_delta_at=1.2, last_frame_at=1.5, hops=0),
    )
    agent = (
        _turn_sample(mode="agent", chain="agent", first_delta_at=3.0, last_frame_at=3.6, hops=1),
        _turn_sample(mode="agent", chain="agent", first_delta_at=3.2, last_frame_at=3.9, hops=3),
    )
    rows = {
        line.split("：", 1)[0].removeprefix("对照").strip(): line.split("：", 1)[1]
        for line in _report(fixed + agent).splitlines()
        if line.startswith("对照")
    }
    assert set(rows) == {"工具跳数", "首字 TTFB", "生成段"}
    # 固定档：等 1.100s、生成 0.300s、合计 0 跳；agent 档：等 3.100s、生成 0.650s、合计 4 跳。
    assert "1.100s" in rows["首字 TTFB"] and "3.100s" in rows["首字 TTFB"]
    assert "2.000s" in rows["首字 TTFB"]
    assert "0.300s" in rows["生成段"] and "0.650s" in rows["生成段"]
    assert "2 跳" in rows["工具跳数"] and "4 跳" in rows["工具跳数"]
    # 对照行的「等」必须就是聚合列的那个数（同一口径，不是第二处测量）。
    aggregate = next(line for line in _report(fixed + agent).splitlines() if "首个带正文" in line)
    assert "1.100s" in aggregate

    # 对照行的**跳数段**自己也得有证人：变异复验首通把 `_tier_hops` 的「未读到」改成「0 跳」，
    # 上面全是绿——那一支只在「两档都没读到跳数」时才走到，而本用例原本两档都给了 hops。
    # `_turn_sample` 的 hops 缺省是 0（不是 None），所以这里必须显式给 None——
    # 「没读到」这一支只有把归属键拿掉才走到。
    blind_fixed = (_turn_sample(first_delta_at=1.0, last_frame_at=1.3, hops=None),)
    blind_agent = (
        _turn_sample(mode="agent", chain="agent", first_delta_at=3.0, last_frame_at=3.6, hops=None),
    )
    blind = {
        line.split("：", 1)[0].removeprefix("对照").strip(): line.split("：", 1)[1]
        for line in _report(blind_fixed + blind_agent).splitlines()
        if line.startswith("对照")
    }
    assert "未读到" in blind["工具跳数"], blind["工具跳数"]
    assert "0 跳" not in blind["工具跳数"], blind["工具跳数"]


def test_run_lines_keep_request_order_while_aggregates_group_by_tier():
    """分组只动**聚合**那几行；`run N:` 仍按跑的次序排，否则「run 2 比 run 1 慢」这句话
    在跨档时就失去所指（既有的 `run 1 / run 2` 锚也钉着这件事）。"""
    samples = (
        _turn_sample(turn=2, first_delta_at=1.0),
        _turn_sample(mode="agent", chain="agent", first_delta_at=2.0),
    )
    lines = _report(samples).splitlines()
    runs = [line for line in lines if line.startswith("run ")]
    assert runs[0].startswith("run 1:") and runs[1].startswith("run 2:")
    assert "第2轮" in runs[0] and "第1轮" in runs[1]
    assert lines.index(runs[0]) < lines.index(runs[1])
    assert max(lines.index(line) for line in runs) < min(
        index for index, line in enumerate(lines) if line.startswith("聚合 ")
    )


def test_an_asked_tier_that_differs_from_the_ran_one_is_said_out_loud():
    """分派与签发读同一个值 ⇒ 今天这格结构上不可达；**正因为不可达，量具一旦看见它就必须说**——
    那意味着有人改了分派而报告还在按「两档各测各的」读。"""
    mismatched = _turn_sample(mode="agent", chain="fixed", first_delta_at=1.0)
    text = _report((mismatched,))
    assert "档位不符" in text
    assert "agent" in text and "fixed" in text
    assert "档位不符" not in _report((_turn_sample(mode="agent", chain="agent"),))


def test_unread_hops_is_not_zero_hops():
    """跳数读不到就印 `——`，印 0 会把「探针没回读到工具账」说成「这条链没发工具」——
    那恰好是本次要量的那一格，静默它等于把结论造出来（规矩 10）。"""
    text = _report((_turn_sample(hops=None), _turn_sample(hops=0)))
    runs = [line for line in text.splitlines() if line.startswith("run ")]
    assert "跳数 ——" in runs[0]
    assert "跳数 0" in runs[1]
    assert "跳数 ——" not in runs[1]


def test_a_group_whose_hops_never_arrived_says_so_instead_of_dropping_the_line():
    """时间列没读数时**整列消失**（`aggregate_of` 那条），但跳数不行：两档对照里
    「没有跳数那一行」会被读成「跳数为 0」，所以它恒在场、缺席要说出来。"""
    text = _report((_turn_sample(hops=None), _turn_sample(hops=None)))
    hop_lines = [line for line in text.splitlines() if line.startswith("跳数 ")]
    assert hop_lines, "跳数行必须恒在场"
    # 断言要**按行**下：首通写的是 `"未读到" in text`，而报告里另有一处（对照行那支）也印
    # 「未读到」，于是把聚合那行的措辞改成「0 跳」时这一发照绿——变异复验当场量到它没牙齿。
    assert all("未读到" in line for line in hop_lines), hop_lines
    assert "合计 0" not in text


def test_the_generation_segment_runs_from_the_first_content_delta():
    """`meta→正文` 是「等」，`正文→末帧` 才是「生成」——§9 要的是把墙钟差拆到这两段，
    只报一个总秒数不接受。首字没来（拒答）时它必须是 `——` 而不是整段耗时。"""
    assert read_module.answer_seconds_of(_turn_sample()) == pytest.approx(0.3)
    assert read_module.answer_seconds_of(_turn_sample(first_delta_at=None)) is None
    assert read_module.answer_seconds_of(_turn_sample(last_frame_at=None)) is None
    refused = _turn_sample(first_delta_at=None)
    text = _report((refused,))
    assert "正文→末帧 ——" in text


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (b"HTTP/1.1 200 OK\r\nx-request-id: 7c1f\r\n", "7c1f"),
        (b"HTTP/1.1 200 OK\r\nX-Request-Id: Upper\r\n", "Upper"),
        (
            b"HTTP/1.1 100 Continue\r\nx-request-id: first\r\n\r\n"
            b"HTTP/1.1 200\r\nx-request-id: last\r\n",
            "last",
        ),
        (b"HTTP/1.1 200 OK\r\n", ""),
        (b"", ""),
    ],
)
def test_the_request_id_is_taken_from_the_last_hop_of_the_header_dump(raw, expected):
    """归属键来自响应头而不是猜：`main.py` 的中间件对每个响应都签一枚，
    固定管线与 agent 档共用它，所以两档的工具账分得开。"""
    assert read_module.request_id_of_headers(raw) == expected


# ------------------------------------------------------------------ 对照计划（纯函数）


def test_a_plan_without_a_followup_question_is_one_turn_per_tier():
    plan = read_module.plan_turns(modes=("fixed", "agent"), question="q", followup=None, repeat=1)
    assert [(item.mode, item.turn, item.question) for item in plan] == [
        ("fixed", 1, "q"),
        ("agent", 1, "q"),
    ]


def test_the_two_tiers_of_one_repeat_never_share_a_session_group():
    """两档必须各用各的会话，否则固定档那一问的历史里躺着 agent 档的答案——
    那不是「两条链对照」，那是「一条链抄另一条链」。分组键就是这件事的钉子。"""
    plan = read_module.plan_turns(modes=("fixed", "agent"), question="q", followup="f", repeat=1)
    assert [(item.mode, item.turn, item.question) for item in plan] == [
        ("fixed", 1, "q"),
        ("fixed", 2, "f"),
        ("agent", 1, "q"),
        ("agent", 2, "f"),
    ]
    by_mode: dict[str, set[int]] = {}
    for item in plan:
        by_mode.setdefault(item.mode, set()).add(item.group)
    assert by_mode["fixed"].isdisjoint(by_mode["agent"])
    assert len(by_mode["fixed"]) == 1 and len(by_mode["agent"]) == 1


def test_the_repeat_loop_re_runs_every_tier_before_moving_on():
    """跑次序是「轮次优先、同一轮里两档相邻」：按档分块会让先跑那一档整段占住上游状态
    （冷启动、限流、配额），两档的差值就分不清是链的差别还是时刻的差别。"""
    plan = read_module.plan_turns(modes=("fixed", "agent"), question="q", followup=None, repeat=3)
    assert [item.mode for item in plan] == ["fixed", "agent"] * 3
    assert len({item.group for item in plan}) == 6


# ------------------------------------------------------------------ 工具跳数那一读


def test_the_hop_count_predicate_is_tenant_scoped_and_action_scoped(db_session):
    """按 `(租户, 请求)` 数工具账：**漏 tenant** 会把别人的跳数算进这一发，漏 action 会把同请求
    里的答案行也数成跳，漏 target_type 会把「同名 action 而形状不是工具」的漂移行数成跳。
    三种漏法在报告里都读得出，而这一发是唯一能离线挡住它们的地方（真跑时没人知道 agent 档
    「应该」是几跳）。

    第三枚行（`req-drift`）是**变异复验补进来的**：首通只放答案行时，摘掉 `target_type` 谓词
    111 发全绿——因为 `action == AUDIT_ACTION` 单独已经把答案行挡掉了，那一格的谓词是冗余的、
    没有证人。答案行与漂移行是两件事，分开各钉一行；`target` 参数就是为后者开的。"""
    from kb.db.models import AuditLog
    from kb.services.agent.ledger import AUDIT_ACTION

    def row(tenant: int, request: str, action: str, *, target: str | None = None) -> AuditLog:
        return AuditLog(
            tenant_id=tenant,
            request_id=request,
            action=action,
            target_type=target
            if target is not None
            else ("tool" if action == AUDIT_ACTION else "message"),
            target_id="kb_search" if action == AUDIT_ACTION else "1",
            detail={},
        )

    db_session.add_all(
        [
            row(1, "req-a", AUDIT_ACTION),
            row(1, "req-a", AUDIT_ACTION),
            row(1, "req-a", "qa_answer"),
            row(1, "req-drift", AUDIT_ACTION, target="message"),
            row(1, "req-b", AUDIT_ACTION),
            row(2, "req-a", AUDIT_ACTION),
        ]
    )
    db_session.flush()
    assert entry_module.count_tool_hops(db_session, tenant_id=1, request_id="req-a") == 2
    assert entry_module.count_tool_hops(db_session, tenant_id=2, request_id="req-a") == 1
    assert entry_module.count_tool_hops(db_session, tenant_id=1, request_id="nope") == 0
    # 同名 action 而 target_type 不是 tool 的漂移行不算跳。这里的 0 是「这一发确实没发工具」
    # 的真读数，与上面那发没有归属键时的 None 分属两格（规矩 10：「没读到」不许顶替「读到是 0」）。
    assert entry_module.count_tool_hops(db_session, tenant_id=1, request_id="req-drift") == 0


def test_a_missing_attribution_key_reads_as_unknown_and_not_as_zero(db_session):
    """没有 `x-request-id` 时回 None：回 0 就是「这条链一跳没发」，而那正是被量命题。"""
    assert entry_module.count_tool_hops(db_session, tenant_id=1, request_id="") is None


# ---------------------------------------------------------------- 入口名与再导出


@pytest.mark.parametrize(
    "name",
    [
        "parse_frames",
        "classify",
        "to_sample",
        "aggregate_of",
        "exit_code_for",
        "report_lines",
        "build_stream_argv",
        "build_request_argv",
        "wait_until_ready",
        "chat_body",
        "tail_text",
        "tiers_of",
        "chain_of",
        "request_id_of_headers",
        "answer_seconds_of",
        "group_label_of",
        "groups_of",
        "comparison_lines",
        "plan_turns",
        "PlannedTurn",
        "Frame",
        "Surface",
        "Sample",
        "Outcome",
        "OUTCOME_NOTE",
        "READY_PATH",
        "CHAT_PATH",
    ],
)
def test_the_entry_module_still_re_exports_the_judgment_layer(name):
    """入口名 `kb.tools.probe_first_token` 不因拆文件而改变公开面（同 `probe_chat_model` 那条）。"""
    assert name in entry_module.__all__
    assert getattr(entry_module, name) is not None


@pytest.mark.parametrize("module", [entry_module, read_module], ids=["entry", "read"])
def test_neither_probe_file_writes_a_single_commit(module):
    """`tools/` 也在提交点配额表的射程内（`test_app.py` 按 `src/` 递归扫，只排除 `workers/`）⇒
    探针里一个 `.commit()` 都不许有：它的前置核对只读坐标，写库就等于让量具自己造被测之物。

    **按 AST 数调用点，不数文本**——两份 docstring 里成段在讲「零 `.commit()`」这件事本身，
    按子串计数会把解释数成违规（与 `_COMMIT_QUOTA` 同一条教训）。"""
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "commit"
    ]
    assert calls == []


def test_the_entry_module_and_the_read_layer_are_not_two_truth_sources():
    """拆文件的唯一风险是两边各留一份实现：入口层重抄判定函数，于是报告走 A、用例断 B。"""
    assert entry_module.parse_frames is parse_frames
    assert entry_module.classify is classify
    assert entry_module.aggregate_of is aggregate_of
    assert entry_module.exit_code_for is exit_code_for
    assert entry_module.OUTCOME_NOTE is OUTCOME_NOTE
    assert entry_module.chain_of is read_module.chain_of
    assert entry_module.groups_of is read_module.groups_of
    assert entry_module.comparison_lines is read_module.comparison_lines
    assert entry_module.plan_turns is read_module.plan_turns


def test_the_tier_names_are_imported_from_the_endpoint_and_not_copied():
    """档位字面值的唯一真值源是端点那两枚常量：探针自己抄一份 `"fixed"` / `"agent"`，
    `ChatMode` 改值时就只剩这里会红，而报告已经按旧档名印了好几通。

    判据取**结构**而不取字面值集合：两份文件的 docstring 成段在讲这两档，按字符串常量计数
    会把解释数成违规（同 `test_neither_probe_file_writes_a_single_commit` 那条教训）。
    于是钉的是「入口层从 `api.chat` import 那两枚名字」+「判定层不 import 那个模块」。
    判定层**已经**import `api.stream` 取帧名，那是另一发闸钉着的既有来源，不混进本判据——
    所以这里按模块名筛 `api.chat` 而不是筛「任何 kb 内部 import」。"""
    entry = ast.parse(Path(entry_module.__file__).read_text(encoding="utf-8"))
    imported = {
        (f"{'.' * node.level}{node.module}", alias.name)
        for node in ast.walk(entry)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }
    from_chat = {name for module, name in imported if module.endswith("api.chat")}
    assert {"CHAT_MODE_FIXED", "CHAT_MODE_AGENT"} <= from_chat, from_chat
    assert "CHAT_MODE_AGENT" in {n for m, n in imported if m.endswith("api.chat")}, imported
    reading = ast.parse(Path(read_module.__file__).read_text(encoding="utf-8"))
    assert not [
        node
        for node in ast.walk(reading)
        if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("api.chat")
    ], "判定层接 `mode: str` 就够了：知道端点枚举叫什么，就多一处会跟着 API 面漂移的地方"
