"""带凭据手工跑的 compatible-mode `/embeddings` 探针。

CLAUDE.md「模型接入」里挂着两条**至今没有实测结论**的前提：批量上限，以及它是否真接受
`dimensions`。`EMBEDDING_BATCH_SIZE` 的默认 10 是保守占位而不是量出来的数——本机
`DASHSCOPE_API_KEY` 为空，任何在测试里写下的上限都是从文档抄的，而官方文档对 batch 上限
自相矛盾（10 与 20 两处都有）。所以这个脚本不进 `make test`（无网络、无凭据），要人带着真
key 手工跑一次，再把结论回填 CLAUDE.md。

它探的是**生产通路的行为**，不是 OpenAI SDK 的行为：`BailianEmbedder` + `embed_batch` +
`run_call`，与 worker 里那条一模一样（含 `max_retries=0`、`chunk_size=spec.batch_size`、
`check_embedding_ctx_length=False` 三个构造期口径）。用裸 HTTP 探出来的上限，回到我们自己的
切批口径下可能不成立——那正是本轮要避免的「测了，但测的不是这条链」。

四条会写错的口径：

1. **凭据只从进程环境读，且不读 `.env`**（`Settings(_env_file=None)`）。`.env` 是运行时那套
   配置，而探针要回答的是「我现在手里这把 key 打上游是什么行为」。混用的坏形状是安静的：
   文件里躺着一个旧 key，环境变量里是新 key，探测结论看起来完全正常。
2. **「第一次失败」不等于「上限在这里」**。401 / 429 / 连接错误 / 5xx 落在第 64 批上，说的是
   凭据或上游坏了，不是「上限是 32」。只有 `BAD_REQUEST` / `CONTEXT_TOO_LONG` 这一类**上游对
   请求形状本身说不行**才算拒绝；且拒绝之后必须**立刻补一发最小请求当对照**——对照也失败就
   判定「探测期间上游坏了」，整轮结论作废，而不是把坏掉的那一刻当成上限。失败点本身就是对照
   那一发时同样作废：同一形状一次被拒一次通过，讲的是抖动，写进文档就是一条谁也复现不出的上限。
3. **只打异常类型、`FailureKind` 与 HTTP 状态码，不打上游原文**。上游 4xx 的 body 可能回显
   请求内容，而 `OpenAIEmbeddings` 的 repr 带 key。这与 `llm/embeddings.py` 的「错误文本不
   回显凭据」同一口径。
4. **示例正文每条互不相同**。若 16 条全同，「回了 1 条向量」就有两种解释（服务端按内容去重 /
   批大小超限），而探针唯一的判据就是条数。

`print` 在这里是允许的：这是 CLI 脚本，不是可测内核（`workers/loop.py` 那条限制不适用于
`tools/`）。但脚本**不写文件、不改配置**——回填文档是人的决定，不是探针的输出副作用。
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import httpx
import openai

from ..core.config import Settings
from ..llm.call import ModelCallError
from ..llm.classify import MAX_CAUSE_DEPTH
from ..llm.embeddings import (
    BailianEmbedder,
    EmbeddingResponseError,
    EmbeddingSpec,
    embed_batch,
)
from ..llm.policy import FailureKind, RetryPolicy

#: 递增粗扫的批大小。到第一个「被拒」点后二分收窄，所以这个序列只决定粗扫的密度。
DEFAULT_BATCH_SIZES: tuple[int, ...] = (1, 2, 4, 8, 16, 24, 32, 48, 64, 96, 128)

#: 待试的向量维度。取值来自 `Settings._validate_embedding_dim` 的白名单——探针只在「配置允许
#: 的值」上量，量出一个白名单外的维度没有落点（写进 `Settings` 会被当场拒）。
DEFAULT_DIMS: tuple[int, ...] = (256, 512, 768, 1024, 1536, 2048, 2560)

#: 对照请求的批大小。1 是唯一「任何声称支持 embedding 的接口都该过」的形状。
CONTROL_BATCH_SIZE = 1

#: 维度试探用的批大小。维度与批量是两个独立问题，一起变就分不清是谁（第 2 条同款陷阱）。
DIM_PROBE_BATCH_SIZE = 1

#: 只有这两类失败说明「上游对这个请求形状说了不行」。其余一律让整轮结论作废。
_REJECTING_KINDS: frozenset[FailureKind] = frozenset(
    {FailureKind.BAD_REQUEST, FailureKind.CONTEXT_TOO_LONG}
)

#: 探针不带重试预算：一次失败就是「一次失败」，不掺退避的时间噪声。
_NO_RETRY = RetryPolicy(max_attempts=1, backoff_base_ms=1, backoff_cap_ms=1)


class Outcome(StrEnum):
    """一个探测点的结果。三态是必须的——**「没结论」与「被拒」是两件事**。

    只记成功/失败的话，一次 401 会被读成「这个批大小不行」，于是上限被写成失败点之前那个数：
    一个看起来完全合理的假结论，而它会进 CLAUDE.md。
    """

    OK = "ok"
    REJECTED = "rejected"
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True, slots=True)
class ProbePoint:
    """一次探测的账目。`note` 里只有计数、类型与状态码（第 3 条）。"""

    label: str
    outcome: Outcome
    note: str


@dataclass(frozen=True, slots=True)
class CapFinding:
    """批量上限的结论。

    `usable` 是**证明可用**的最大批（`0` = 一个都没证明可用），`rejected_at` 是**证明被拒**的
    最小批（`None` = 没量到拒绝点）；真上限落在两者之间（不含 `rejected_at`）。
    `rejected_at == usable + 1` 才算量到了确切边界。
    `conclusive is False` 时这两个数只是「目前为止」，不能当结论写进文档。

    可用侧取 `0` 而不是 `None` 是为了让 `conclusive=True` 蕴含 `usable >= 1`（见 `__post_init__`）：
    那样 `cap_statement` 就不必为「结论成立，但没有任何批被证明可用」写一句谁也没观测到的话。
    """

    points: tuple[ProbePoint, ...]
    usable: int
    rejected_at: int | None
    conclusive: bool
    why_not_conclusive: str

    def __post_init__(self) -> None:
        if self.usable < 0:
            raise ValueError(f"可用批大小不能为负，收到 {self.usable}")
        if self.conclusive and self.usable < 1:
            raise ValueError("判定为有结论时，必须至少证明一个批大小可用")


Prober = Callable[[int, int], ProbePoint]
"""`(batch_size, dim) -> ProbePoint`。网络只发生在这里，于是上面那套判定可以离线跑、可有测试。"""


def build_context(**overrides: object) -> Settings:
    """探针的配置口径：进程环境变量优先，且**不读 `.env`**（第 1 条）。

    `_env_file=None` 是这条边界的唯一落点：pydantic-settings 里它只压掉 env 文件那一个源，
    进程环境变量照旧生效（与 `tests/test_config.py::build` 同一个口径）。写成 `get_settings()`
    会静默读 `.env`——于是「探针结论对应哪把 key」重新变成猜的。
    """
    values: dict[str, Any] = {"_env_file": None, **overrides}
    return Settings(**values)


def make_prober(settings: Settings, *, client: Any | None = None) -> Prober:
    """造真触网的探测函数。每个点重建 `BailianEmbedder`：spec 同时带 dim 与批大小。

    只认两类失败：`ModelCallError`（没跑成，由 `kind` 决定算不算拒绝）与
    `EmbeddingResponseError`（跑成了但形状不对，这本身就是关于接口的事实）。其余异常**照抛**：
    那是探针自己的形状 bug，把它记成一个数据点等于用一次假测量污染结论。

    `client=` 是测试接缝（`tests/stubs.py::EmbeddingsClientStub`）：注入后 `BailianEmbedder`
    与 `embed_batch` 全在真跑，只有最后一跳 HTTP 是假的。没有这个口子，探针的判定表就只能靠
    手造的 `ModelCallError` 测，而「真异常 → kind → 算不算上限证据」这条链正是它的全部风险所在。
    """
    key = settings.require_dashscope_key()

    def probe(batch_size: int, dim: int) -> ProbePoint:
        spec = EmbeddingSpec(
            model=settings.embedding_model,
            dim=dim,
            batch_size=batch_size,
            timeout_seconds=settings.embedding_timeout_seconds,
        )
        embedder = BailianEmbedder(
            api_key=key,
            base_url=settings.dashscope_base_url,
            spec=spec,
            client=client,
        )
        label = f"batch={batch_size} dim={dim}"
        try:
            vectors = embed_batch(
                _samples(batch_size), spec=spec, embedder=embedder, retry=_NO_RETRY
            )
        except ModelCallError as exc:
            return _failure(label, exc)
        except EmbeddingResponseError as exc:
            detail = exc.detail or {}
            expected = detail.get("expected_count", detail.get("expected_dim"))
            received = detail.get("received_count", detail.get("received_dim"))
            return ProbePoint(
                label,
                Outcome.REJECTED,
                f"形状不符：{detail.get('reason')}，请求 {expected} 回 {received}",
            )
        return ProbePoint(label, Outcome.OK, f"回 {len(vectors)} 条 x {len(vectors[0])} 维")

    return probe


def _samples(count: int) -> tuple[str, ...]:
    """互不相同的短正文（第 4 条）。"""
    return tuple(f"探针示例第 {index} 段，测量接口行为用，不含业务数据。" for index in range(count))


def _failure(label: str, exc: BaseException) -> ProbePoint:
    kind = getattr(exc, "kind", None)
    outcome = Outcome.REJECTED if kind in _REJECTING_KINDS else Outcome.INCONCLUSIVE
    status = _status_of(exc)
    note = f"{type(exc).__name__} kind={kind}"
    return ProbePoint(label, outcome, note if status is None else f"{note} status={status}")


def _status_of(exc: BaseException) -> int | None:
    """沿 `__cause__` 找状态码。层数复用 `classify.MAX_CAUSE_DEPTH`，不另起一个数。"""
    current: BaseException | None = exc
    for _ in range(MAX_CAUSE_DEPTH):
        if current is None:
            return None
        if isinstance(current, openai.APIStatusError):
            return current.status_code
        if isinstance(current, httpx.HTTPStatusError):
            return current.response.status_code
        current = current.__cause__
    return None


def find_batch_cap(
    probe: Prober, dim: int, sizes: Sequence[int] = DEFAULT_BATCH_SIZES
) -> CapFinding:
    """粗扫 + 二分，量出批量上限。判据见模块 docstring 第 2 条。"""
    ordered = sorted(set(sizes))
    if not ordered or ordered[0] < 1:
        raise ValueError("试探的批大小必须是非空正整数序列")

    points: list[ProbePoint] = []
    usable = 0
    for size in ordered:
        point = probe(size, dim)
        points.append(point)
        if point.outcome is Outcome.OK:
            usable = size
            continue
        return _settle_after_failure(probe, points, point, usable, size, dim)
    return CapFinding(tuple(points), usable, None, True, "")


def _settle_after_failure(
    probe: Prober,
    points: list[ProbePoint],
    point: ProbePoint,
    usable: int,
    failed_at: int,
    dim: int,
) -> CapFinding:
    """失败点之后补一发对照，再决定「这是上限」还是「上游坏了」。

    三道闸按「先分类、再比形状」排：对照失败 / 失败不是形状问题 / 被拒的那一发就是对照本身，
    三种都只能作废。顺序是硬的——把最后一条提到最前面，一次 `INCONCLUSIVE` 的最小批会被文案
    说成「被拒」，而它根本没被拒过。
    """
    control = probe(CONTROL_BATCH_SIZE, dim)
    points.append(control)
    if control.outcome is not Outcome.OK:
        return CapFinding(
            tuple(points),
            usable,
            None,
            False,
            f"批大小 {failed_at} 处失败（{point.note}），但对照的最小请求同样失败"
            f"（{control.note}）——这是凭据或上游在探测期间坏了，不是批量上限",
        )
    if point.outcome is not Outcome.REJECTED:
        return CapFinding(
            tuple(points),
            usable,
            None,
            False,
            f"批大小 {failed_at} 处的失败不属于「请求形状被拒」这一类（{point.note}），"
            "不能当成上限；对照请求仍然可用，说明是这一批本身触发了限流或上游故障",
        )
    # 只有真被拒才需要这一步：失败点本身就是对照用的批大小时，「被拒」与「对照通过」是同一形状
    # 的两次互相打脸的观测，说的是抖动而不是上限
    if failed_at <= CONTROL_BATCH_SIZE:
        return CapFinding(
            tuple(points),
            usable,
            None,
            False,
            f"批大小 {failed_at} 处被拒（{point.note}），但同一形状的对照请求紧接着通过了"
            f"（{control.note}）——同一形状两种结果说的是上游在探测期间抖动，不是批量上限",
        )
    # 对照通过就是「batch=CONTROL_BATCH_SIZE 可用」的一条证据，直接当可用侧下界：不这么算，
    # 二分会再敲一次同一形状（明细里就留下一对互相矛盾的 batch=1 行）
    low_ok, rejected_at, broke_at = _narrow(
        probe, points, max(usable, CONTROL_BATCH_SIZE), failed_at, dim
    )
    if broke_at:
        return CapFinding(
            tuple(points),
            low_ok,
            rejected_at,
            False,
            f"收窄到 {low_ok}..{rejected_at} 之间时撞上非拒绝类失败（{broke_at}），"
            "边界没有量准：可用侧仍然成立，但别把这里的 rejected_at 当上限写进文档",
        )
    return CapFinding(tuple(points), low_ok, rejected_at, True, "")


def _narrow(
    probe: Prober, points: list[ProbePoint], low_ok: int, high_bad: int, dim: int
) -> tuple[int, int, str]:
    """在 (low_ok, high_bad) 之间二分，把边界收窄到相邻两批。

    返回**两侧加一条中断原因**，三个都有独立理由：

    - 可用侧：入参已经带上了「序列里证明的最大批」与「对照那一发」两者之中更大的，但二分的**中途**
      会发现更大的可用批（8 被拒而 5 可用）。不回传这一侧，结论就把上限写成入参那个偏小的值——
      少报上限不会出错，但会让 `EMBEDDING_BATCH_SIZE` 永久停在一个没人量的数上。
    - 失败侧：就是量到的（或没收窄成功的）上限候选。
    - 中断原因：非拒绝类失败中途出现时给它的 `note`，否则空串。「429 落在第 16 批」与
      「上游说 16 太多」在两列数据里长得一样，只有这里能分开；把它当边界写进文档，
      CLAUDE.md 里就会留下一条谁也复现不出来的上限。
    """
    while high_bad - low_ok > 1:
        middle = (low_ok + high_bad) // 2
        point = probe(middle, dim)
        points.append(point)
        if point.outcome is Outcome.OK:
            low_ok = middle
            continue
        high_bad = middle
        if point.outcome is not Outcome.REJECTED:
            return low_ok, high_bad, point.note
    return low_ok, high_bad, ""


def sweep_dims(probe: Prober, dims: Sequence[int] = DEFAULT_DIMS) -> tuple[ProbePoint, ...]:
    """逐维度探一次：`dimensions` 是否真被接受，判据是**回来的向量长度等于请求值**。

    每个维度单独一次请求、批大小固定为 1——两件事一起变就无法归因（维度被忽略与批被拒在报错
    上都长得像「上游回的形状不对」）。
    """
    return tuple(probe(DIM_PROBE_BATCH_SIZE, dim) for dim in dims)


def cap_statement(cap: CapFinding) -> str:
    """把 `CapFinding` 翻成一句可以抄进文档的话。**未测出一律明写未实测**。"""
    if not cap.conclusive:
        return f"**未实测**——{cap.why_not_conclusive}"
    # 到这里 `usable >= 1` 由 `CapFinding.__post_init__` 保证，所以没有「结论成立却没有任何可用
    # 批大小」这一句要写
    if cap.rejected_at is None:
        return f"本机带凭据实测：扫到 {cap.usable} 都没被拒，**上限不低于该值**，未量到确切边界"
    if cap.rejected_at == cap.usable + 1:
        return f"本机带凭据实测：确切边界——{cap.usable} 可用，{cap.rejected_at} 被拒"
    return (
        f"本机带凭据实测：{cap.usable} 可用，{cap.rejected_at} 被拒；"
        "真上限落在两者之间，粗扫序列太稀，要确切值就补 --batch-sizes 再跑"
    )


def dim_statement(dim_points: Sequence[ProbePoint]) -> str:
    accepted = [point for point in dim_points if point.outcome is Outcome.OK]
    refused = [point for point in dim_points if point.outcome is Outcome.REJECTED]
    unclear = [point for point in dim_points if point.outcome is Outcome.INCONCLUSIVE]
    if not dim_points:
        return "**未实测**——批量那一轮在凭据/上游上就断了，维度那一轮没有跑"
    if refused or unclear:
        return (
            f"接受 {len(accepted)} 个 / 不接受 {len(refused)} 个 / 未测出 {len(unclear)} 个"
            "（逐条见明细）"
        )
    return f"本机带凭据实测：{len(accepted)} 个维度全部被接受"


def render_report(cap: CapFinding, dim_points: Sequence[ProbePoint], settings: Settings) -> str:
    """人读的报告 + `VERDICT` 小节。可用的措辞只留给真跑出来的结论。"""
    lines = [
        "# compatible-mode /embeddings 探针",
        f"模型 {settings.embedding_model}，base_url {settings.dashscope_base_url}，"
        f"单次超时 {settings.embedding_timeout_seconds}s，探针不带重试",
        "",
        "## 明细",
        *(f"- [{point.outcome}] {point.label} :: {point.note}" for point in cap.points),
        *(f"- [{point.outcome}] {point.label} :: {point.note}" for point in dim_points),
        "",
        "## VERDICT",
        f"- 批量上限：{cap_statement(cap)}",
        f"- `dimensions` 接受度：{dim_statement(dim_points)}",
        "- 这两条只覆盖本机这一次观测：不是容量结论，也不替代真服务端与生产凭据下的复验。",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """退出码：**0** 两个问题都有结论；**1** 至少一个未测出；**2** 没凭据，什么都没测。"""
    parser = argparse.ArgumentParser(description="量 compatible-mode /embeddings 的批量与维度行为")
    parser.add_argument("--model", default=None, help="覆盖 EMBEDDING_MODEL")
    parser.add_argument("--dim", type=int, default=None, help="批量试探时使用的向量维度")
    parser.add_argument("--batch-sizes", default=None, help="逗号分隔的批大小序列")
    parser.add_argument("--dims", default=None, help="逗号分隔的维度序列")
    args = parser.parse_args(list(argv) if argv is not None else None)

    # 顺序是旗标 → 配置 → 凭据：手打错一个字母就去查 key，是把人支到错的那一侧
    try:
        sizes = _parse_ints(args.batch_sizes, flag="--batch-sizes") or DEFAULT_BATCH_SIZES
        dims = _parse_ints(args.dims, flag="--dims") or DEFAULT_DIMS
    except ValueError as exc:
        sys.stderr.write(f"旗标无效：{exc}\n")
        return 2

    overrides: dict[str, object] = {}
    if args.model:
        overrides["embedding_model"] = args.model
    if args.dim:
        overrides["embedding_dim"] = args.dim
    try:
        settings = build_context(**overrides)
    except Exception as exc:  # 配置本身矛盾（如白名单外的 --dim）要说清，不抛裸栈
        sys.stderr.write(f"配置无效：{type(exc).__name__}: {exc}\n")
        return 2

    try:
        probe = make_prober(settings)
    except RuntimeError as exc:
        sys.stderr.write(
            f"{exc}\n探针不读 .env，请显式导出后重跑：DASHSCOPE_API_KEY=... python -m {__name__}\n"
        )
        return 2

    cap = find_batch_cap(probe, settings.embedding_dim, sizes)
    # 凭据/网络在第一发就断了就别再敲七次：那一轮的维度结论同样是假的
    dim_points = () if not cap.conclusive and cap.usable == 0 else sweep_dims(probe, dims)
    sys.stdout.write(render_report(cap, dim_points, settings) + "\n")
    dims_unclear = any(point.outcome is Outcome.INCONCLUSIVE for point in dim_points)
    return 0 if cap.conclusive and dim_points and not dims_unclear else 1


def _parse_ints(raw: str | None, *, flag: str) -> tuple[int, ...]:
    """逗号分隔的整数序列；空值返回空元组（由调用方回落默认序列）。

    打错的项报成 `ValueError` 并点名**旗标名与那一项**，不抛裸栈也不回显整串：默认那条
    `invalid literal for int()` 里没有旗标名，运维只能靠栈回溯猜是哪个参数敲错了。
    """
    if not raw:
        return ()
    values: list[int] = []
    for item in raw.replace(" ", "").split(","):
        if not item:
            continue
        try:
            values.append(int(item))
        except ValueError as exc:
            raise ValueError(f"{flag} 里有不是整数的项：{item!r}") from exc
    return tuple(values)


if __name__ == "__main__":
    raise SystemExit(main())
