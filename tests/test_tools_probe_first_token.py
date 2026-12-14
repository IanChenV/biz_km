"""首字量具的判定表：网络被收敛成「起子进程」那四段，于是帧解析与三态判定可以离线全跑。

`tools/probe_first_token.py`（触网层 + CLI）与 `tools/probe_first_token_read.py`（常量、帧解析、
判定、报告、argv 构造）都不进 `make test`（无凭据、无网络、无真依赖），前者对仓库的唯一产出是
「可以抄进 `rules/generation.md` 的那几个时刻」。那句话最坏的错误不是报错，而是**看起来合理**：
把首字节读成 TTFB、把一次拒答读成「端点不发 delta」、把 curl 自己的缓冲读成服务端的慢——
三种错法各会指使人去动错的旋钮。所以这里钉的是判定表，尤其这四族：

1. **时刻的含义**：首字节 ≠ 首个正文 delta，两者的差值才是「检索 + 生成」（口径 1）。
2. **没量到与量到别的形状不许合并**：`REFUSED` / `STREAM_ERROR` / `ABORTED` / `NOT_SSE` /
   `UNAVAILABLE` 各有自己的话，退码也各自有归属（口径 4）。
3. **无读数的列整列消失**：`aggregate_of` 填 0 就把「没量到」说成「0 秒到」。
4. **argv 里只有头名没有凭据值**：探针把身份头与 `--no-buffer` 交给 curl，
   但绝不把 `dashscope_api_key` 一类拼进命令行（`ps` 里看得见，口径 5）。
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

import kb.tools.probe_first_token as entry_module
import kb.tools.probe_first_token_read as read_module
from kb.api import stream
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
    sample = to_sample(surface)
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


def test_the_report_states_the_identity_source_and_the_boundaries():
    """报告每行自带边界：身份是注入头不是 P7 登录态、boot 不计入时刻、一发不是容量结论。"""
    lines = report_lines(
        (to_sample(_surface(_OK_FRAMES)),),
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
    text = _report((to_sample(_surface(_REFUSED_FRAMES)),))
    assert "run 1: refused" in text
    assert "不该查帧装配" in text
    assert "VERDICT: refused" in text
    # 没有 boot 读数时不许印一行「服务启动到 readyz：0.00s」
    assert "readyz" not in text


def test_the_verdict_prefers_the_run_that_measured_something():
    """一发拒答 + 一发跑通 ⇒ 整体报 ok：`_verdict` 取「最有信息量的那一发」，
    按第一发报会把量到的两个时刻说成没量到。"""
    ok = to_sample(_surface(_OK_FRAMES))
    refused = to_sample(_surface(_REFUSED_FRAMES))
    text = _report((refused, ok))
    assert "VERDICT: ok" in text
    assert "run 2: ok" in text


def test_drain_notes_are_reported_before_the_per_run_lines():
    """排空那几行要说在服务启动与读数之间：读数只有在「队列已经跑完」的前提下才可解释，
    把它印在最后就成了一句没人回去看的脚注。"""
    note = "排空：worker 退 0 rounds=3"
    lines = _report((to_sample(_surface(_REFUSED_FRAMES)),), drain_notes=(note,)).splitlines()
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
    report = _report((to_sample(_surface(frames)),))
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
        body=chat_body(question=PROBE_QUESTION, kb_id=3, session_id=None),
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
    assert json.loads(chat_body(question="q", kb_id=3, session_id=None)) == {
        "question": "q",
        "kb_ids": [3],
    }
    assert json.loads(chat_body(question="q", kb_id=3, session_id=42))["session_id"] == 42


def test_the_request_body_keeps_chinese_unescaped():
    body = chat_body(question="这份材料说了什么", kb_id=1, session_id=None)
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
