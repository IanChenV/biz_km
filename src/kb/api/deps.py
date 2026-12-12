r"""上传请求体的两道上限闸。

`POST /v1/documents` 是第一个**收用户字节**的端点，而「收多少」这件事有两个要防的对象，
一个函数防不住两个：

| 闸 | 防的是 | 依据 | 可否绕过 |
|---|---|---|---|
| `reject_oversized_request` | 整份体被泼到磁盘 | 客户端自报的头 | 能，把头改小即可 ⇒ 只能提前拒 |
| `read_capped_body` | 整份体被读进内存 | 我方实读的字节数 | 不能，它是权威 |

为什么磁盘那道必须存在（本机实测 starlette 1.10.0，不是推断）：
`MultiPartParser` 给每个文件分块建的是 `SpooledTemporaryFile(max_size=1MB)`
（`spool_max_size`），`await request.form()` 返回时**整份上传已经落盘**，我方代码此前
一个字节都没读到。也就是说「先解析再判大小」这条路的上界是**客户端想发多少就多少**，
而唯一能提前停下来的信息就是那个头。

三道口径写在这里是因为它们都会被「顺手优化」掉：

1. **声明值不参与任何预算**。它只用来比一次大小，不预分配、不当预期长度——否则一次谎报
   就能让我方按 10GB 准备缓冲。反过来，真读的字节数由 `BODY_CHUNK_BYTES` 分块累计，
   过线即断，所以内存峰值只由 `upload_max_bytes` 决定（`b"".join` 那一瞬约 2 倍，
   要压到 1 倍得让摘要与落盘也流式化，那是 `raw_store` 的一轮，不在这里顺手做）。
2. **读不懂的头当没有**，不造 400。真实链路上这个头由 h11 校验，能走到这里的畸形值
   只来自测试直接塞的 scope；为一条本就不权威的线索新增失败码，多出来的只是一个查不到的分支。
   数字判定用 `[0-9]+` 而**不是** `\d+`：后者认全角与阿拉伯-印度数字（U+0661 之类），
   而 `int()` 照样认，于是两种写法成了同一个声明——与 `api/identity.py` 那条同一课。
3. **上限判断只有一处**。413 的判据与那句话来自 `services/ingest/intake.py`，本模块不另写
   一份：两处各比一次大小、各拼一次文案，迟早有一处把「上传上限」写成「解析上限」，
   于是运维去改错的旋钮而没有任何报错。

`max_bytes` 一律来自 `Settings.upload_max_bytes`（构造期 `gt=0`）。非正数到这里仍是非正数
说明调用点翻配置翻错了，一律裸 `ValueError` → 500（定案「`ValueError` 不是 API 面」），
且两道闸**同形**——只让其中一道炸的话，「这次请求带了 Content-Length」就会决定坏配置
暴不暴露，那是同一条 bug 的两种下场。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import BinaryIO

from ..services.ingest import require_within_upload_cap
from ..services.parsing.errors import ParseTooLargeError
from ..workers.checks import require_positive_id

#: 一次读多少。取 64KiB 是为了让「过线即断」的**过冲**（最多多读一整块）相对 20MiB 的上限
#: 可以忽略，同时不至于让一次合法上传变成几百次系统调用。它不是可调项——真要调，
#: 要连 `test_the_cap_stops_reading_at_the_line` 那条上界一起想。
BODY_CHUNK_BYTES = 64 * 1024

#: multipart 的框架开销余量：边界行、每个分块的 `Content-Disposition` 与 `Content-Type`、
#: CRLF，都在 `Content-Length` 里但不在文件字节里。不给这个余量，一份**恰好等于上限**的
#: 合法文件会被预检 413 掉——那是最容易误伤、也最难归因的一种拒。
#:
#: 1MiB 的选择是「比任何现实的框架开销都大、比最小的合理上限都小一个量级」：
#: `upload_max_bytes` 默认 20MiB，所以预检仍然拦得住 21MiB 往上的一切声明。调大它是让
#: 这道闸失效的最短路径，因此由 `tests/test_api_deps.py` 按字面值钉住。
MULTIPART_FRAMING_ALLOWANCE_BYTES = 1024 * 1024

#: 纯 ASCII 十进制，见模块 docstring 第 2 条。
_ASCII_DECIMAL = re.compile(r"[0-9]+")


def _declared_body_bytes(headers: Mapping[str, str]) -> int | None:
    """取 `Content-Length`；缺失或读不懂一律 `None`（= 不表态）。

    查找**自己**做大小写不敏感：`starlette.datastructures.Headers` 本身不敏感，但调用点
    递进来的可能是普通 dict。静默查不到长成的样子是「预检整条形同虚设、什么都没错」，
    那是本函数唯一不能被接受的坏法。
    """
    raw: str | None = None
    for key, value in headers.items():
        if key.lower() == "content-length":
            raw = value
            break
    if raw is None or _ASCII_DECIMAL.fullmatch(raw) is None:
        return None
    return int(raw)


def reject_oversized_request(headers: Mapping[str, str], *, max_bytes: int) -> int | None:
    """按声明值提前拒掉明显过界的请求体，**在碰 body 之前**。

    返回声明的字节数（用于日志），没表态时返回 `None`。抛 `ParseTooLargeError`（413
    `payload_too_large`），与有界读取那一道同一个码——同一个用户可见条件不得因为
    「这次带了头」而有两种响应体。

    报的是 `declared_bytes` 而**不是** `size_bytes`：这一路上我方一个字节都没读，
    把客户端的声称写成实测值，等于让日志为它作伪证。
    """
    cap = require_positive_id("max_bytes", max_bytes)
    declared = _declared_body_bytes(headers)
    if declared is None:
        return None

    if declared > cap + MULTIPART_FRAMING_ALLOWANCE_BYTES:
        raise ParseTooLargeError(
            f"请求声明的大小 {declared} 字节超过上传上限 {cap} 字节",
            detail={"declared_bytes": declared, "max_bytes": cap},
        )
    return declared


def read_capped_body(source: BinaryIO, *, max_bytes: int) -> bytes:
    """从头开始分块读出正文，累计过线即断。

    - **先 `seek(0)`**。starlette 解完一个分块会自己回绕（实测 `formparsers.py` 里那句
      `await part.file.seek(0)`），但那是版本行为不是契约；不回绕的下场是读出空 bytes，
      于是「一份 3MB 的正常文件」被受理层报成「文件没有可检索内容」（422），排查的人
      去查文件而不在查我方。
    - **过线即断**：实现是「每读一块就比一次」，所以超限时的读取量 ≤ `max_bytes` + 一块。
      写成「整读再比」异常照样抛、用例里的字节断言会红。
    - **同步读**。`UploadFile.read` 是协程（且内部 `run_in_threadpool`），传它会逼着端点
      变成 `async def`——而 `def` 端点跑在 starlette 线程池里，同步读一个已落盘的临时文件
      正是我们要的形状（同 `/readyz` 那条理由）。所以本函数收的是 `UploadFile.file`。

    空体返回 `b""` 而**不**报错：空文件是 422（没有正文），不是 413（太大），两者的处置相反。
    """
    cap = require_positive_id("max_bytes", max_bytes)
    source.seek(0)

    chunks: list[bytes] = []
    seen = 0
    while True:
        chunk = source.read(BODY_CHUNK_BYTES)
        if not chunk:
            break
        seen += len(chunk)
        # 判据与文案都在 intake 那一处；未越线时它是空操作，所以不需要 if
        require_within_upload_cap(size_bytes=seen, max_bytes=cap)
        chunks.append(chunk)
    return b"".join(chunks)
