"""`*_server.py` 的唯一门控：旗标缺失才 skip，旗标在而前置没就绪就在导入期抛。

放在 tests 而不是 src：它只被测试模块在 import 期调用，`src/kb` 不该知道有哪些门控变量。
两个（将来更多）服务端模块共用这一个函数，**不在各自文件里再拼一遍判据**——门控写两遍迟早
漂移成一处 fail 一处 skip，而「skip 得没有声音」正是 `test_storage_rustfs.py` 那条要挡的形状：
`RUN_INTEGRATION=1` 说的是「我要跑服务端证据」，此时地址为空仍然是跳过，摘要里看到的就只是
「这一轮没红」，CLAUDE.md 的已实测口径会在没人改它的情况下重新变回文档主张。

`tests/test_server_gate.py` 不受门控，它在默认门禁路径上验这里的三条判据。
"""

from __future__ import annotations

import pytest

#: `-rs` 摘要里出现的就是这句，运维照它补前置即可，不必去读源码
SERVER_SKIP_REASON = (
    "服务端用例需显式开启：RUN_INTEGRATION=1，且 MILVUS_URI 指向真 Milvus standalone"
    "（本机 docker/milvus.yml 已证可起）"
)


class ServerNotReadyError(AssertionError):
    """旗标说「要跑服务端」，前置却不在位。

    **「选对基类就能报成 failure」这句在本模块不成立，是实测推翻的**（2026-12-11，
    同一份最小复现分别 `raise AssertionError` 子类与 `RuntimeError` 子类）：异常发生在
    **模块导入期**时 pytest 一律走收集路径，摘要两种基类逐行同形——
    `ERROR collecting <file>` + `Interrupted: 1 error during collection` + 退出码 2，
    与 failure（退出码 1）不同。所以让这一支真的「拦得住」的是**收集中断本身**
    （整轮非零退出，`make test` 必红），不是异常类型；锚在
    `tests/test_server_gate.py::test_the_readiness_gap_breaks_the_whole_run`。
    仍然继承 `AssertionError`：一是我方判据而非基础设施故障，二是若哪天门控被移进
    fixture 或测试体（那才是 call 阶段），它就会报成 failure 而不是 error。
    """


def module_gate(*, flag: str | None, milvus_uri: str) -> None:
    """模块级门控：放行返回 `None`，否则抛出下面两种异常之一。

    三个取值都是刻意的：

    - `flag != "1"` → `pytest.skip(..., allow_module_level=True)`。容器没起是**常态**
      （门禁不能依赖容器在跑），这一支必须无声地绿过去，否则每次 `make test` 都红。
    - 旗标在而 `milvus_uri` 空白 → `ServerNotReadyError`。注意判的是**解析后的 Settings 值**
      而不是 `os.environ` 里有没有出现过那个键：`MILVUS_URI=` 空串与 `MILVUS_URI=" "`
      都会让 `open_client` 走到「Lite 模式不该调用服务端连接」那条，静默连上一个
      本机 `.db` 文件，然后所有断言在错误的后端上跑。
    - 两者齐备 → 放行，调用点继续用 `Settings` 生产路径连上去。
    """
    if flag != "1":
        pytest.skip(SERVER_SKIP_REASON, allow_module_level=True)
    if not milvus_uri.strip():
        raise ServerNotReadyError(
            "RUN_INTEGRATION=1 而 MILVUS_URI 为空：本文件断的全是**服务端**行为"
            "（撤销可见性窗口、partial_update 翻列、窄读的分页与归属），"
            "Milvus Lite 上一条都复现不出来——空地址不是「没测到」，是「在测另一件事」。"
        )


__all__ = ["SERVER_SKIP_REASON", "ServerNotReadyError", "module_gate"]
