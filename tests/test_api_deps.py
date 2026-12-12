"""上传请求体的两道上限闸：一道挡磁盘，一道挡内存。

两道闸各挡一个不同的坏法，**互相顶替不了**，所以两边都得有用例：

- **Content-Length 预检**（`reject_oversized_request`）挡的是「starlette 先把整个体泼到临时文件」。
  本机实测 starlette 1.10.0 的 `MultiPartParser` 用 `SpooledTemporaryFile(max_size=1MB)`
  装每个文件分块，`await request.form()` 返回时**整份上传已经落盘**（超过 1MB 的部分在
  `/tmp` 下），我们的代码在此之前一个字都还没读。所以这个预检是唯一能挡住「有人 POST 2GB」
  的位置——而它读的是客户端自报的数，**只能用来提前拒，不能用来放行**。
- **有界读取**（`read_capped_body`）挡的是内存，并且是**权威**的那一道：头缺失、头谎报小、
  头根本不成立时，判据都落在这里。

三处容易被写错的形状，用例逐条对着：

1. **谎报**。声明 1 字节、实发超限——预检放过去，`read_capped_body` 必须仍然拒（下面
   `test_a_lying_declaration_still_gets_caught`）。把预检当成唯一防线，就等于给「改小一个头」
   开了一条绕过上传上限的路。
2. **超限即断，而不是读完再判**。`test_the_cap_stops_reading_at_the_line` 断的是**读到的字节数**，
   不是异常类型——写成 `data = source.read()` 再比长度，异常照样抛、用例照样绿，而「不整读进
   内存」这句话就是假的。
3. **余量**。multipart 的边界行与分块头会让请求体比文件本身大几百字节，所以预检的上限必须
   **宽于** `upload_max_bytes`，否则一份恰好等于上限的合法文件会被 413 掉。反过来，把余量调到
   几百 MB 会让预检形同虚设——那个数因此被字面钉住。

`max_bytes` 一律取 `Settings.upload_max_bytes`，判据与那句话与 `services/ingest/intake.py`
**同源**（见 `test_the_verdict_and_the_message_come_from_the_same_gate`），不在 HTTP 侧另写一遍。
"""

from __future__ import annotations

import pytest

from kb.api.deps import (
    BODY_CHUNK_BYTES,
    MULTIPART_FRAMING_ALLOWANCE_BYTES,
    read_capped_body,
    reject_oversized_request,
)
from kb.services.ingest import require_within_upload_cap
from kb.services.parsing.errors import ParseTooLargeError


class _Source:
    """一个会记账的文件对象：读到哪儿了、读了几次，全部留在属性上给用例断。

    刻意不用真临时文件——本模块要断的是**读的次数与字节数**，而 `SpooledTemporaryFile` 会把
    这两件事藏进 io 缓冲。「greedy=True」是另一件必需的替身：`read(n)` 不保证只回 n 字节
    （管道、某些包装对象都会一次给完），实现不能依赖它。
    """

    def __init__(self, payload: bytes, *, greedy: bool = False, at_eof: bool = False) -> None:
        self.payload = payload
        self.position = len(payload) if at_eof else 0
        self.greedy = greedy
        self.bytes_read = 0
        self.reads = 0
        self.seek_calls: list[int] = []

    def read(self, size: int = -1) -> bytes:
        self.reads += 1
        take = (
            len(self.payload) - self.position if self.greedy or size is None or size < 0 else size
        )
        data = self.payload[self.position : self.position + take]
        self.position += len(data)
        self.bytes_read += len(data)
        return data

    def seek(self, offset: int, whence: int = 0) -> int:  # noqa: ARG002 - 文件对象的固定签名
        self.seek_calls.append(offset)
        self.position = offset
        return offset


def _payload(n: int) -> bytes:
    """可重复但**非全同**的字节串：拼接次序写错时内容比对能看出来。"""
    return bytes(range(256)) * (n // 256) + bytes(range(n % 256))


# --------------------------------------------------------------------------
# 有界读取：权威的那一道
# --------------------------------------------------------------------------


def test_an_empty_source_reads_as_empty_bytes() -> None:
    """空文件**不是** 413。它是受理层的 422（`_require_not_empty`），两者指向的处置不同：
    一个说「换个大的」，一个说「这文件压根没正文」。这里判空就会把 422 吞掉。"""
    assert read_capped_body(_Source(b""), max_bytes=1024) == b""


def test_a_source_exactly_at_the_cap_is_read_through() -> None:
    body = _payload(1024)

    assert read_capped_body(_Source(body), max_bytes=1024) == body


def test_one_byte_over_the_cap_is_a_413() -> None:
    with pytest.raises(ParseTooLargeError) as excinfo:
        read_capped_body(_Source(_payload(1025)), max_bytes=1024)

    assert excinfo.value.http_status == 413
    assert excinfo.value.code == "payload_too_large"
    assert excinfo.value.detail == {"size_bytes": 1025, "max_bytes": 1024}


def test_the_cap_stops_reading_at_the_line() -> None:
    """过线即断：实现改成「先 `source.read()` 再比长度」，这条会红而异常用例不会。"""
    max_bytes = BODY_CHUNK_BYTES * 4
    source = _Source(_payload(max_bytes * 8))

    with pytest.raises(ParseTooLargeError):
        read_capped_body(source, max_bytes=max_bytes)

    # 上限之外最多还读得下一个块：再多就是整读进内存了
    assert source.bytes_read <= max_bytes + BODY_CHUNK_BYTES
    assert source.bytes_read > max_bytes


def test_a_greedy_source_still_hits_the_cap() -> None:
    """`read(n)` 一次给完（无视 n）时判据不变。

    不写这一条，实现里「每块都小于上限所以永远不会超」的隐含假设就没人管——真遇到
    一次性给完的包装对象，它会安静地把整份读进内存再抛，那句「过线即断」只对我方替身成立。
    """
    max_bytes = 1024
    source = _Source(_payload(max_bytes * 8), greedy=True)

    with pytest.raises(ParseTooLargeError) as excinfo:
        read_capped_body(source, max_bytes=max_bytes)

    assert excinfo.value.detail["max_bytes"] == max_bytes


def test_chunks_concatenate_in_order() -> None:
    """跨块拼接必须逐字相等：只留最后一块、或倒着拼，都会在这里红而不是在解析层红。"""
    body = _payload(BODY_CHUNK_BYTES * 3 + 17)

    assert read_capped_body(_Source(body), max_bytes=len(body)) == body


def test_it_rewinds_before_reading() -> None:
    """位置在末尾的源也要读到内容。

    这条挡的是最难查的一种降级：starlette 解完分块会把文件 seek 回 0（实测
    `formparsers.py` 里那句 `await part.file.seek(0)`），但那是版本行为不是契约。忘了回绕，
    读出来是空 bytes，于是**一份 3MB 的正常文件被报成「文件没有可检索内容」（422）**——
    故障指向上传的文件，而实际是我方的读取位置。
    """
    body = _payload(2048)
    source = _Source(body, at_eof=True)

    assert read_capped_body(source, max_bytes=4096) == body
    assert source.seek_calls[:1] == [0]


@pytest.mark.parametrize("max_bytes", [0, -1])
def test_a_non_positive_cap_is_a_caller_bug_not_a_rejection(max_bytes: int) -> None:
    """`upload_max_bytes` 在 Settings 构造期就 `gt=0`，走到这里还是非正数就是我方 bug → 500。

    放它过去更坏：`max_bytes=0` 会「接受空文件、拒一切非空」，像一个配置生效了的样子。
    """
    with pytest.raises(ValueError, match="max_bytes"):
        read_capped_body(_Source(b"x"), max_bytes=max_bytes)


def test_the_verdict_and_the_message_come_from_the_same_gate() -> None:
    """同一句 413 只有一个产地：HTTP 侧不重写判据，也不重写那句话。

    与 CLAUDE.md「上限判断只允许写在 `ParseLimits` 里」同一条理由——两处各比一次大小、各拼
    一次文案，迟早有一处把「上传上限」写成「解析上限」，运维去改错的旋钮而没人报错。
    """
    expected = None
    try:
        require_within_upload_cap(size_bytes=42, max_bytes=41)
    except ParseTooLargeError as exc:  # pragma: no cover - 仅用于取基准文案
        expected = exc

    assert expected is not None
    with pytest.raises(ParseTooLargeError) as excinfo:
        read_capped_body(_Source(_payload(42)), max_bytes=41)

    assert str(excinfo.value) == str(expected)
    assert excinfo.value.detail == expected.detail
    # 文案必须点名「上传」，让运维去动 `upload_max_bytes` 而不是 `parse_max_bytes`
    assert "上传上限" in str(excinfo.value)


# --------------------------------------------------------------------------
# Content-Length 预检：只能提前拒
# --------------------------------------------------------------------------


def test_a_missing_content_length_is_no_opinion() -> None:
    """缺头不是错误：分块传输编码本来就没有这个头。判据交给有界读取。"""
    assert reject_oversized_request({}, max_bytes=1024) is None
    assert reject_oversized_request({"content-type": "multipart/form-data"}, max_bytes=1024) is None


def test_a_declared_size_at_the_cap_plus_framing_is_accepted() -> None:
    """恰好等于上限的文件，请求体还会带边界行与分块头，所以声明值必然大于 `max_bytes`。"""
    declared = 1024 + MULTIPART_FRAMING_ALLOWANCE_BYTES

    assert reject_oversized_request({"content-length": str(declared)}, max_bytes=1024) == declared


def test_a_grossly_over_declaration_is_rejected_before_any_read() -> None:
    declared = 1024 + MULTIPART_FRAMING_ALLOWANCE_BYTES + 1

    with pytest.raises(ParseTooLargeError) as excinfo:
        reject_oversized_request({"content-length": str(declared)}, max_bytes=1024)

    assert excinfo.value.http_status == 413
    # 报的是声明值（我方一个字都没读），不是实测值
    assert excinfo.value.detail == {"declared_bytes": declared, "max_bytes": 1024}
    assert str(declared) in str(excinfo.value)


def test_the_framing_allowance_is_pinned_and_small() -> None:
    """余量是一次显式的取舍，不是随手写的数。

    调大它不会让任何用例变红——除了这条。1MiB 的余量足够任何现实的 multipart 框架开销，
    又远小于最小的合理上限（`upload_max_bytes` 默认 20MiB），所以预检仍然是有用的那道闸。
    """
    assert MULTIPART_FRAMING_ALLOWANCE_BYTES == 1_048_576


@pytest.mark.parametrize("raw", ["", "abc", "-5", "12, 34", "1e9", "٣"])
def test_an_unparseable_content_length_is_ignored(raw: str) -> None:
    """读不懂的头**当没有**，不造 400。

    真实线上那个头由 h11 校验过，能走到这里的不合理解释只有「测试客户端直接塞的 scope」；
    为一件我方测不到、且判据本来就不依赖它的事新增一种失败码，只会多出一个运维查不到的分支。
    有界读取才是权威。
    """
    assert reject_oversized_request({"content-length": raw}, max_bytes=1024) is None


def test_the_header_lookup_is_case_insensitive() -> None:
    """`Headers` 自己大小写不敏感，但直接递 dict 的调用点不是。

    静默查不到 = 预检整条形同虚设，而它的下场是「什么都没错，只是大文件不再被提前拒」。
    """
    within = 1024 + MULTIPART_FRAMING_ALLOWANCE_BYTES
    over = within + 1

    assert reject_oversized_request({"Content-Length": str(within)}, max_bytes=1024) == within
    with pytest.raises(ParseTooLargeError):
        reject_oversized_request({"CONTENT-LENGTH": str(over)}, max_bytes=1024)


def test_a_lying_declaration_still_gets_caught() -> None:
    """谎报小：预检放行，有界读取必须仍然拒——这是「预检只能提前拒」那条口径的实证。"""
    max_bytes = 1024
    source = _Source(_payload(max_bytes + 1))

    assert reject_oversized_request({"content-length": "1"}, max_bytes=max_bytes) == 1
    with pytest.raises(ParseTooLargeError):
        read_capped_body(source, max_bytes=max_bytes)


def test_an_overstated_declaration_burns_the_lying_request_only() -> None:
    """反向谎报（声明很大、实发很小）的下场是**这个请求自己**拿 413。

    这是「提前拒」必然要付的代价：不读体就只能拿声明当真。承重的口径是**声明值不参与任何
    预算**——若实现拿它预分配缓冲或当预期长度，小文件也会按大文件处理，那才是真能把进程
    拖垮的方向。所以这里只断报出来的是声明值，并配一条真读一遍的对照。
    """
    body = _payload(64)
    source = _Source(body)

    with pytest.raises(ParseTooLargeError) as excinfo:
        reject_oversized_request({"content-length": str(10**9)}, max_bytes=len(body))
    assert excinfo.value.detail == {"declared_bytes": 10**9, "max_bytes": 64}

    # 正对照：同一个体真去读时是 64 字节，预检没有把它变贵
    assert read_capped_body(source, max_bytes=len(body)) == body


def test_both_gates_share_one_code_so_clients_see_one_condition() -> None:
    """两条路抛同一个类型：同一个用户可见条件不得因为「这次带了头」而有两种响应体。"""
    max_bytes = 1024
    declared = max_bytes + MULTIPART_FRAMING_ALLOWANCE_BYTES + 1

    with pytest.raises(ParseTooLargeError) as by_header:
        reject_oversized_request({"content-length": str(declared)}, max_bytes=max_bytes)
    with pytest.raises(ParseTooLargeError) as by_read:
        read_capped_body(_Source(_payload(max_bytes + 1)), max_bytes=max_bytes)

    assert type(by_header.value) is type(by_read.value)
    assert by_header.value.code == by_read.value.code
    assert by_header.value.http_status == by_read.value.http_status


@pytest.mark.parametrize("max_bytes", [0, -1])
def test_both_gates_refuse_to_judge_a_nonsense_cap(max_bytes: int) -> None:
    """坏配置在两道闸上必须**同形**：都 500，而不是「带 Content-Length 的请求炸、没带的不炸」。

    `upload_max_bytes` 在 Settings 构造期就 `gt=0`，走到这里还是非正数说明调用点把配置翻错了
    （定案「`ValueError` 不是 API 面」→ 500 + 异常日志）。放它过去更坏：`max_bytes=0` 在预检里
    恒等于「不拒」，在有界读取里恒等于「拒一切非空」，一个数两种语义。
    """
    with pytest.raises(ValueError, match="max_bytes"):
        reject_oversized_request({"content-length": "9"}, max_bytes=max_bytes)
    with pytest.raises(ValueError, match="max_bytes"):
        read_capped_body(_Source(b"x"), max_bytes=max_bytes)
