"""`*_server.py` 的唯一门控：旗标缺失才 skip，旗标在而前置没就绪就在导入期抛。

放在 tests 而不是 src：它只被测试模块在 import 期调用，`src/kb` 不该知道有哪些门控变量。
两个（将来更多）服务端模块共用这一个函数，**不在各自文件里再拼一遍判据**——门控写两遍迟早
漂移成一处 fail 一处 skip，而「skip 得没有声音」正是 `test_storage_rustfs.py` 那条要挡的形状：
`RUN_INTEGRATION=1` 说的是「我要跑服务端证据」，此时地址为空仍然是跳过，摘要里看到的就只是
「这一轮没红」，CLAUDE.md 的已实测口径会在没人改它的情况下重新变回文档主张。

2026-12-13 步 L 的 L2 把前置从一样扩到最多四样（整链用例要 MySQL + RustFS + Milvus + 真百炼
key）。扩法是关键取舍：**新前置全是可选 kwarg**，`None`（省略）与空串不是一回事——前者说
「这项不是本模块的前置」，后者说「这是前置且没配」。所以两个既有调用点一字不改，而它们的
前置集合也没被顺手改掉。

分层只有一条：**门控判「配了没有」，绝不判「连得上没有」**。配置齐备而容器没起 ⇒ 用例真红，
红话来自连接层（1045 / Connection refused / 401），运维知道去查栈。把连通性探测塞进来会让
「栈坏了」在摘要里长成「这一轮没跑」，那正是本模块立项要挡的静默，只是换了个入口。
判据取**解析后的 Settings 值**（由调用方传进来），不看 `os.environ` 里出现过那个键。

`tests/test_server_gate.py` 不受门控，它在默认门禁路径上验这里的判据与上面那条分层。
"""

from __future__ import annotations

import pytest

#: `-rs` 摘要里出现的就是这句，运维照它补前置即可，不必去读源码。只欠 Milvus 的模块用默认值；
#: 前置更多的模块传自己的 `skip_reason`，否则摘要会**少报**几项要补的东西（不是错，是不完整）。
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


#: 每项前置「空白时到底会坏在哪」。三种空白的下场都不长成「前置没配」这句话，
#: 所以要拦在导入期；文案里只出现设置名与后果，**绝不回显值本身**（错误文本会进日志）。
_GAPS: dict[str, tuple[str, str]] = {
    "milvus_uri": (
        "MILVUS_URI",
        "本文件断的全是**服务端**行为（撤销可见性窗口、partial_update 翻列、窄读的分页与归属），"
        "Milvus Lite 上一条都复现不出来——空地址不是「没测到」，是「在测另一件事」。",
    ),
    "mysql_password": (
        "MYSQL_PASSWORD",
        "`mysql_sync_dsn` 会拼出 `mysql+pymysql://kb:@host/db`，服务端回的是 1045"
        "（`using password: NO`）——一个凭据症状，不是「栈没起」那句话；"
        "更坏的一支是它连进了另一个有匿名访问的实例，断言全在错的 schema 上跑。",
    ),
    "s3_access_key": (
        "S3_ACCESS_KEY",
        "`ObjectStoreConfig.from_settings` 在构造期就抛 `ValueError`（低于服务端下限那条），"
        "装配根炸成一坨；而 RustFS 缺凭据只 WARN 并回落到内置账号，"
        "于是「上传真字节」测的是另一对身份、不是部署用的那对。",
    ),
    "dashscope_api_key": (
        "DASHSCOPE_API_KEY",
        "`Settings.require_dashscope_key()` 抛裸 `RuntimeError`，且 embedding **不参与降级链**"
        "（CLAUDE.md 规矩 7），EMBED 那一跳没有兜底也不会换成别的说法。",
    ),
}


def _require(value: str | None, key: str) -> None:
    """`None` = 本模块不问这项；非 None 则 strip 后必须非空。"""
    if value is None:
        return
    if value.strip():
        return
    name, consequence = _GAPS[key]
    raise ServerNotReadyError(f"RUN_INTEGRATION=1 而 {name} 为空白：{consequence}")


def module_gate(
    *,
    flag: str | None,
    milvus_uri: str,
    mysql_password: str | None = None,
    s3_access_key: str | None = None,
    dashscope_api_key: str | None = None,
    skip_reason: str | None = None,
) -> None:
    """模块级门控：放行返回 `None`，否则抛出下面两种异常之一。

    三个取值都是刻意的：

    - `flag != "1"` → `pytest.skip(..., allow_module_level=True)`。容器没起是**常态**
      （门禁不能依赖容器在跑），这一支必须无声地绿过去，否则每次 `make test` 都红。
    - 旗标在而任一**已传**的前置空白 → `ServerNotReadyError`。判据取解析后的 Settings 值
      而不是 `os.environ` 里有没有出现过那个键：`MILVUS_URI=" "` 会让 `open_client` 走到
      「Lite 模式不该调用服务端连接」那条，静默连上一个本机 `.db` 文件，然后所有断言
      在错误的后端上跑；`MYSQL_PASSWORD=` 空串同理，只是炸在 1045 而不是这句话。
    - 齐备 → 放行，调用点继续用 `Settings` 生产路径连上去（连不上是真红，见模块 docstring）。
    """
    if flag != "1":
        pytest.skip(skip_reason or SERVER_SKIP_REASON, allow_module_level=True)
    _require(milvus_uri, "milvus_uri")
    _require(mysql_password, "mysql_password")
    _require(s3_access_key, "s3_access_key")
    _require(dashscope_api_key, "dashscope_api_key")


__all__ = ["SERVER_SKIP_REASON", "ServerNotReadyError", "module_gate"]
