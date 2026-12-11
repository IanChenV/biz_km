"""带凭据手工跑的 token 标定探针：`ESTIMATOR_V1` 与上游真实 usage 差多少。

`services/chunking/tokens.py` 的 docstring 记着一条欠账：「中文真实约 0.6-0.9 token/字，
本估算对中文**高估约 1.2-1.6 倍**」是推算而不是量出来的，同一处还写着「P5 评测需带估算 token
与接口返回 token 的对照样本」。本机 `DASHSCOPE_API_KEY` 为空（探测只有 401），所以这里交付的是
量具：不进 `make test`，要人带真 key 跑一次，再把 `## VERDICT` 抄回文档。

算式不住在这里——比值、分位数、方向全在 `evaluation/tokens.py`（纯函数，已有逐格用例）。
本文件只做三件事：喂样本、读 usage、把「没拿到 usage」与「拿到了」分开结算。所以本文件的
正确性问题是「不可用的样本有没有进报告」，而不是「比值算得对不对」。

网络这一跳与 `probe_llm_judge.py` 同一套组装（`run_call` → `BailianChatClient.invoke` →
真 `ChatOpenAI`，含 `max_retries=0`），不新造 vendor 客户端——「失败控制只有一个入口」是
CLAUDE.md 的硬规矩，探针绕过去就等于把「熔断器全程旁观」变成既成事实。

七条会写错的口径：

1. **凭据只从进程环境读，且不读 `.env`**（`Settings(_env_file=None)`）。与
   `probe_embeddings.py` 第 1 条同一个理由：文件里躺着的是运行时那套地址与 key，而探针要回答
   的是「我现在手上这把 key、这条地址上的模型，token 是怎么数的」。混用的坏形状是安静的——
   读数看起来完全正常，只是属于另一个部署。
2. **prompt 就是正文本身，一个字都不加**。任何引导语（「请看下面这段文字」）都会进
   `input_tokens`，也就是进分母，把比值往「估算准」的方向推。所以每发只有一条 user 消息，
   内容 == 样本正文；模型的回复内容对本问毫无意义，也因此**不要求它回复固定串**。
3. **锚点只能是 `input_tokens`**。要比的是「我们发出去的那串文本值多少 token」；
   `output_tokens` 说的是模型答了多少字，与正文形状无关，拿它当锚点量的是另一件事。
   usage 只走既有的 `chat.chunk_usage`（读 langchain 归一化后的 `usage_metadata`），
   不去猜 `response_metadata["token_usage"]` 那套原始 wire 名——上游在两条路上给不给、
   给成什么形状都没实测过，猜它就违反计划 R9。
4. **上游没回 usage 的样本进不了报告**（R9）。唯一入口是 `evaluation.tokens.collect`：
   探针自己不构造 `TokenSample`，也绝不在缺 usage 时补 0 或 1。一条可用样本都没有时
   `calibrate` 会抛，那个抛被接成「**未实测**」而不是「一致」——空集上「均值 1.0 / 方向一致」
   是本轮最想要的假绿形状。报告同时印 `collect` 的原因串**与**我们自己的 label 清单：
   两份账不相等（一种真能发生的不相等是上游回 `input_tokens: 0`——`chunk_usage` 认它，
   `TokenSample` 不认）就说明我们对「可用」的理解与内核不一致，那本身是要看见的读数。
5. **量出的倍数是下界，不是倍率本身**。`input_tokens` 含 chat 模板与协议开销而估算只数正文，
   分母被垫高 ⇒ 比值只会偏小 ⇒ 真实高估比这里报出来的更狠。第 6 条那一发「近乎空的 prompt」
   把这件事从推理变成读数。**不做扣减**：扣减假设 token 数可加，而分词在边界上不满足加法
   （两串各自计数之和通常 ≠ 拼接后的计数），减出来的「净真实 token」是一个我们没量过的数。
6. **地板那一发不进统计**。只有一个汉字的 prompt，其比值由开销主导（估算 1、上游二十几），
   混进样本会把整轮方向拉成「低估」——那恰是我们要量的东西的反面。`TokenSample` 只拒空正文，
   拒不了这种形状，所以挡住它的是**它不在 `SAMPLES` 里**这个事实，不是类型。
7. **对照在所有样本之前发，而不是每次失败后补一发**（与 `probe_embeddings.py` 的**刻意分歧**）：
   对照答的是「凭据与端点活着吗」，这个问题对所有样本同答，失败后各补一次会把 N 次失败变成
   2N 次请求，而第二次起它零增量信息。那里必须先失败后补，是因为**批大小是自变量**——
   「第 64 批失败时上游还活着吗」只能在失败那一刻问；这里所有样本共用一把 key 与一条地址。

`print` 在这里是允许的：这是 CLI 脚本，不是可测内核（`workers/loop.py` 那条限制不适用于
`tools/`）。脚本**不写文件、不改配置**——回填文档是人的决定。
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from ..core.config import Settings
from ..evaluation.corpus import CORPUS
from ..evaluation.tokens import TokenCalibration, TokenSample, calibrate, collect
from ..llm.call import CallChain, ModelCallError, run_call
from ..llm.chat import (
    BailianChatClient,
    ChatMessage,
    ChatRole,
    ChatSpec,
    chunk_usage,
    prompt_messages,
)
from ..llm.policy import FailureKind, RetryPolicy
from ..llm.wiring import (
    chat_spec_from_profile,
    default_profile_from_settings,
    timeout_policy_from_settings,
)
from ..services.chunking.tokens import ESTIMATOR_VERSION, estimate_token_count

#: 探针不带重试预算：退避会把一次失败的时间掺进读数，降级会把「A 模型的词表」量成「上游行」。
_NO_RETRY = RetryPolicy(max_attempts=1, backoff_base_ms=1, backoff_cap_ms=1)

#: 只有这两类失败说明「上游对这个请求形状说了不行」。其余一律让那一格的结论作废。
#: 与 `probe_embeddings.py` 同集合；这里 `CONTEXT_TOO_LONG` 是一个真可达的形状（样本是整篇
#: 文档正文），它说的是「这一发太大，换更短的样本再量」，不是「通路坏了」。
#: 报告里**不写 HTTP 状态码**：`kind` 已经把 auth / rate_limited / upstream_error 分开了，
#: 而沿 `__cause__` 找状态码的判据在 `probe_embeddings` 与 `probe_tool_calling` 各有一份，
#: 再开第三份只会让三处漂移。
_REJECTING_KINDS: frozenset[FailureKind] = frozenset(
    {FailureKind.BAD_REQUEST, FailureKind.CONTEXT_TOO_LONG}
)


class Group(StrEnum):
    """样本组。**分组的依据是估算器的三条分支**，不是内容主题。

    `estimate_token_count` 对「连续 ASCII 字母数字段（每 4 字符 1）」「空白（0）」
    「其余每个码位（1）」三套规则，所以三组各覆盖一条主路径。缺任何一组，报出来的均值就是
    「只量过中文」的数被当成通量结论。
    """

    CHINESE = "chinese"
    ASCII = "ascii"
    MIXED = "mixed"


class Outcome(StrEnum):
    """一个探测点的结果。与 `probe_llm_judge.py` 的四态**不同名**：那里的 `UNUSABLE` 是
    「跑通了但判定不可信」，而本探针的响应没有「判定」这个东西可坏。"""

    OK = "ok"
    """HTTP 成功，且拿到了可用的 `input_tokens`。"""

    NO_USAGE = "no_usage"
    """HTTP 成功，但回包里没有可用的 `input_tokens`。这正是计划 R9 的形状。"""

    REJECTED = "rejected"
    """上游按 `BAD_REQUEST` / `CONTEXT_TOO_LONG` 拒了这个请求形状。"""

    INCONCLUSIVE = "inconclusive"
    """这一发压根没跑成（凭据 / 限流 / 连接 / 5xx / 未分类），它对 token 计数零信息量。"""


@dataclass(frozen=True, slots=True)
class ProbeCall:
    """一发请求。`prompt` 恒等于要量的正文本身（口径 2），对照与地板除外。"""

    label: str
    prompt: str


@dataclass(frozen=True, slots=True)
class ProbePoint:
    """一次探测的账目。`actual` 只在 `OK` 时有值——**别的态不兜 0**（口径 4）。"""

    label: str
    outcome: Outcome
    note: str
    actual: int | None = None

    @property
    def alive(self) -> bool:
        """上游对这一发**说了话**（HTTP 成功，无论给没给 usage）。

        `REJECTED` 不算活着：最小对照都拿到 400，说的是端点或凭据的形状不对，与
        `probe_embeddings.py` 第 2 条同一处置。
        """
        return self.outcome in (Outcome.OK, Outcome.NO_USAGE)


@dataclass(frozen=True, slots=True)
class SampleSpec:
    """一发要量的正文。`label` 只用于报告与假缝查表，不参与任何判定。"""

    label: str
    group: Group
    text: str

    @property
    def estimated(self) -> int:
        """现算的估算值，与 `TokenSample.estimated` 同一个函数、同一个入口。

        不复用 `TokenSample` 的那个 property：它拒 `actual <= 0`，而「还没拿到 usage」的那一半
        正文仍要在报告里说出估算值（口径 4）。
        """
        return estimate_token_count(self.text)


@dataclass(frozen=True, slots=True)
class Reading:
    """一个样本的读数。对照点不在这里（口径 7：对照全轮只发一发，由 `Run` 持有）。"""

    spec: SampleSpec
    point: ProbePoint


@dataclass(frozen=True, slots=True)
class Run:
    """一轮探测的全部读数。`control` 为 `None` 表示这一轮压根没发对照——不可能，
    `main` 先发的就是它；那个 `None` 只为让用例能造「对照缺席」这一格。"""

    control: ProbePoint | None
    samples: tuple[Reading, ...]
    floor: ProbePoint
    retest: ProbePoint | None = None


@dataclass(frozen=True, slots=True)
class Verdict:
    """一个问题的结论。`conclusive is False` 时 `statement` 必以「**未实测**」开头。

    这条构造期守卫与 `probe_embeddings.py` / `probe_tool_calling.py` 同形：没测出来的结论一旦
    不以这个标记开头，抄进文档就成了「已实测」，而那是计划 R4 点名的最阴形状。
    """

    question: str
    points: tuple[ProbePoint, ...]
    conclusive: bool
    statement: str

    def __post_init__(self) -> None:
        if not self.points:
            raise ValueError("结论必须带着它依据的探测点，空账不能叫结论")
        if not self.conclusive and not self.statement.startswith("**未实测**"):
            raise ValueError("没测出来的结论要按『未实测』的口径写，否则会被当成实测过")


@dataclass(frozen=True, slots=True)
class GroupReading:
    """一组样本过完 `collect` 之后的四栏账。四栏**分开**，因为处置人不同：`samples` 是证据，
    `rejected` 是「上游没回一份能用的 usage」，`not_run` 是「压根没跑成」，`said_ok` 是我们
    自己报 `OK` 的清单——**最后一栏只用来跟 `samples` 对数**。

    两栏不等是一个真能出现的读数（`chunk_usage` 认 `input_tokens: 0`，`TokenSample` 不认），
    而它说明「我们对可用的理解」与内核不一致。报告要点名这件事（口径 4），不能让它被
    `samples` 一栏的均值盖过去。
    """

    group: Group
    samples: tuple[TokenSample, ...]
    calibration: TokenCalibration | None
    rejected: tuple[str, ...]
    not_run: tuple[str, ...]
    said_ok: tuple[str, ...]


#: 中文组直接取评测语料的**全部**正文版本：这就是要量的真实工作负载形状（Markdown 标题 +
#: 中文散文 + 全角标点），而且不手写第四份文本——语料改了样本跟着改，报告里的字数会说出来。
CHINESE_SAMPLES: tuple[SampleSpec, ...] = tuple(
    SampleSpec(label=f"{doc.key} v{no}", group=Group.CHINESE, text=body)
    for doc in CORPUS
    for no, body in enumerate(doc.versions, start=1)
)

#: ASCII 两发各打一条规则：散文压「连续段每 4 字符 1」，长串压「没有空白的 URL / 摘要」——
#: 后者正是 `chunking/split.py` 用 `ASCII_RUN_CHARS` 换算的那类内容。
ASCII_SAMPLES: tuple[SampleSpec, ...] = (
    SampleSpec(
        label="ASCII 散文",
        group=Group.ASCII,
        text=(
            "The expense report for the current month exceeds the category limit, "
            "so the overrun is borne by the employee who filed it without a prior "
            "written application approved by the head of the department."
        ),
    ),
    SampleSpec(
        label="ASCII 长串",
        group=Group.ASCII,
        text=(
            "https://files.example.internal/ir/1/42/7/"
            "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a8.txt"
        ),
    ),
)

#: 混排一发压「三条规则相邻」：数字连续段、全角标点、空白记 0（含制表符与换行）。
#: 这类形状在真实分块里无处不在（单号 + 金额 + 换行 + 引用），只量纯中文会漏掉它。
MIXED_SAMPLES: tuple[SampleSpec, ...] = (
    SampleSpec(
        label="中英混排",
        group=Group.MIXED,
        text=(
            "报销单 EXP-2026-1107 超标 ¥1,234.50（上限 1000.00 元）。\n"
            "复核意见：已\t核对发票号码 04416000，抬头「示例科技有限公司」。"
        ),
    ),
)

SAMPLES: tuple[SampleSpec, ...] = (*CHINESE_SAMPLES, *ASCII_SAMPLES, *MIXED_SAMPLES)

#: 地板那一发（口径 6）：正文只有一个汉字，估算恒为 1，所以上游报的数**约等于**
#: chat 模板 + 协议开销。它进报告、不进统计。
FLOOR_LABEL = "地板：一个汉字"
FLOOR_TEXT = "好"
FLOOR_ESTIMATED = estimate_token_count(FLOOR_TEXT)

#: 对照那一发（口径 7）：它不参与任何计数，只回答「上游还活着吗」。
CONTROL_LABEL = "对照：最小请求"
CONTROL_PROMPT = "只回复两个字：收到。不要任何解释。"

_USAGE_QUESTION = "这条通路（非流式 chat 补全）到底回不回 usage"
_RATIO_QUESTION = "估算 token 与上游 input_tokens 的倍数与方向"
_FLOOR_QUESTION = "一次请求的固定开销有多大（模板地板）"
_STABILITY_QUESTION = "同一串正文连发两次，上游报的 input_tokens 是否一致"

_EMBEDDINGS_DISCLOSURE = (
    "- embeddings 通路的 usage：**未实测**——`llm/embeddings.py` 的 `embed_batches` 只回向量"
    "（返回类型是 `tuple[tuple[float, ...], ...]`，没有任何 usage 出口），compatible-mode 的 "
    "`/embeddings` 响应里到底有没有 token 计数，本轮没有读它的通路，也不靠猜 wire 字段把它编"
    "出来（计划 R9）。`chunking/tokens.py` 那句「与 embedding 接口返回 token 对照」因此"
    "**仍未销账**；要量得先给 embeddings 加一个 usage 出口，那与 P6 的观测面一起做。"
)

Prober = Callable[[ProbeCall], ProbePoint]
"""网络只发生在这里，于是上面那套结算可以离线跑、可以有测试（`make_prober` 是唯一触网点）。"""


def build_context(**overrides: object) -> Settings:
    """探针的配置口径：进程环境变量优先，且**不读 `.env`**（口径 1）。"""
    values: dict[str, Any] = {"_env_file": None, **overrides}
    return Settings(**values)


def make_prober(settings: Settings, *, client: Any | None = None) -> Prober:
    """造真触网的探测函数。

    只认一类失败：`ModelCallError`（没跑成，由它的 `kind` 决定算不算请求形状的证据）。
    其余异常**照抛**：那是探针自己的形状 bug，把它记成一个数据点等于用一次假测量污染结论。

    `client=` 是测试接缝：注入后 `BailianChatClient` 与 `run_call` 全在真跑，只有最后一跳
    HTTP 是假的——没有这个口子，「真异常 → kind → 算不算证据」与「回包里缺 usage 会落成
    `NO_USAGE` 而不是 `OK`」这两条只能靠手造对象测，而那正是它们的全部风险所在。
    """
    key = settings.require_dashscope_key()
    spec = chat_spec_from_profile(default_profile_from_settings(settings))

    def probe(call: ProbeCall) -> ProbePoint:
        chat_client = BailianChatClient(
            api_key=key,
            base_url=settings.dashscope_base_url,
            spec=spec,
            policy=timeout_policy_from_settings(settings),
            client=client,
        )
        messages = prompt_messages((ChatMessage(role=ChatRole.USER, content=call.prompt),))
        try:
            reply = run_call(
                lambda model: chat_client.invoke(model, messages),
                chain=CallChain(models=(settings.llm_model,)),
                retry=_NO_RETRY,
            )
        except ModelCallError as exc:
            return _failure(call, exc)
        # `_construct` 的口径记着 `stream_usage=True` 不进非流式 payload，所以这一格完全
        # 取决于上游：非流式响应带不带 usage 本机没量过，正是问题一要答的东西。
        usage = chunk_usage(reply)
        actual = usage.input_tokens if usage is not None else None
        if actual is None:
            return ProbePoint(
                call.label,
                Outcome.NO_USAGE,
                "回包里没有可用的 input_tokens（无 usage 块，或值不是非负整数）",
            )
        return ProbePoint(call.label, Outcome.OK, f"上游报 {actual} token", actual=actual)

    return probe


def _failure(call: ProbeCall, exc: BaseException) -> ProbePoint:
    kind = getattr(exc, "kind", None)
    outcome = Outcome.REJECTED if kind in _REJECTING_KINDS else Outcome.INCONCLUSIVE
    return ProbePoint(call.label, outcome, f"{type(exc).__name__} kind={kind}")


def run_probe(prober: Prober) -> Run:
    """跑一轮：对照 → 按 `SAMPLES` 原序逐发 → 地板 → 复测锚点。顺序进报告。"""
    control = prober(ProbeCall(label=CONTROL_LABEL, prompt=CONTROL_PROMPT))
    readings = tuple(
        Reading(spec, prober(ProbeCall(label=spec.label, prompt=spec.text))) for spec in SAMPLES
    )
    floor = prober(ProbeCall(label=FLOOR_LABEL, prompt=FLOOR_TEXT))
    anchor = next((r for r in readings if r.point.outcome is Outcome.OK), None)
    retest = (
        None
        if anchor is None
        else prober(ProbeCall(label=f"{anchor.spec.label} · 复测", prompt=anchor.spec.text))
    )
    return Run(control=control, samples=readings, floor=floor, retest=retest)


def settle_usage(run: Run) -> Verdict:
    """问题一：这条通路回不回 usage。

    「跑通了但一条 usage 都没拿到」是一个**可用结论**（答的是「这条路量不了，换通路」），
    不是失败；只有「一发都没跑通」才是没测出来。两者必须分开，否则缺凭据会被读成
    「上游不回 usage」，那是两条完全不同的待办。
    """
    points = _all_points(run)
    alive = tuple(r for r in run.samples if r.point.alive)
    if not alive:
        return _void(_USAGE_QUESTION, points, _attribution(run))
    got = tuple(r for r in alive if r.point.outcome is Outcome.OK)
    missing = tuple(r for r in alive if r.point.outcome is Outcome.NO_USAGE)
    if not got:
        return Verdict(
            _USAGE_QUESTION,
            points,
            True,
            f"本机带凭据实测：**不回**——跑通 {len(alive)} 发而每一发都没有可用的 "
            "input_tokens。这条路量不了 token，要改的是通路（换 `stream_chat` 的末块，"
            "或给 embeddings 加 usage 出口），不是样本",
        )
    if missing:
        labels = "、".join(r.spec.label for r in missing)
        return Verdict(
            _USAGE_QUESTION,
            points,
            False,
            f"**未实测**——同一批请求里 {len(got)} 发回了 usage、{len(missing)} 发没回"
            f"（{labels}）。上游在按某种我们不知道的规则省略计数，任何均值都建立在一个"
            "不稳定的锚点上，不能报",
        )
    return Verdict(
        _USAGE_QUESTION,
        points,
        True,
        f"本机带凭据实测：**回**——跑通的 {len(alive)} 发全部带可用的 input_tokens，"
        "下面的倍数报告有锚点",
    )


def settle_ratio(run: Run) -> Verdict:
    """问题二：倍数与方向，**按组各报一份**。

    分组不是为了好看：`Direction.MIXED` 只说「两边都有」，而处置要的是「哪一类偏了」——
    系数是分档调的（中文一条、ASCII 一条），混成一个均值就退化成「要不要下调系数」这种
    没法执行的问题。空样本时 `calibrate` 抛 `ValueError`，这里接成「没测出来」。
    """
    groups = tuple(_settle_group(run, group) for group in Group)
    points = tuple(r.point for r in run.samples if r.point.alive) or _all_points(run)
    usable = tuple(sample for read in groups for sample in read.samples)
    if not usable:
        return _void(_RATIO_QUESTION, points, _empty_reason(groups))
    overall = calibrate(usable)
    low, high = overall.spread
    tally = "；".join(_group_phrase(read) for read in groups)
    return Verdict(
        _RATIO_QUESTION,
        points,
        True,
        f"本机带凭据实测：**{overall.direction.value}**——合并 {overall.samples} 条，"
        f"均值 {overall.mean_ratio:.2f} / 中位 {overall.median_ratio:.2f} / "
        f"P90 {overall.top_ratio:.2f}，极差 {low:.2f}-{high:.2f}，高估 "
        f"{overall.overestimated} / 低估 {overall.underestimated} / 容差内 "
        f"{overall.within_tolerance}。分组：{tally}。口径 5：这是**下界**（分母含模板与"
        "协议开销），真实高估只会更狠。样本仅 "
        f"{overall.samples} 条、只覆盖 `ESTIMATOR_VERSION={ESTIMATOR_VERSION}` 一个点，"
        "不足以支撑改系数——它支撑的是「把推算换成读数」",
    )


def settle_floor(run: Run) -> Verdict:
    """问题三：固定开销的量级（口径 5 与 6 的依据）。"""
    point = run.floor
    if point.outcome is not Outcome.OK:
        why = f"地板那一发是 {point.outcome}（{point.note}）"
        if run.control is not None:
            why += f"；对照 {run.control.outcome}（{run.control.note}）"
        return _void(_FLOOR_QUESTION, _all_points(run), why)
    return Verdict(
        _FLOOR_QUESTION,
        (point,),
        True,
        f"本机带凭据实测：只发「{FLOOR_TEXT}」一个字，上游报 {point.actual} token 而我们估 "
        f"{FLOOR_ESTIMATED}。**不扣减**（口径 5）——扣减假设 token 数可加而分词不满足加法；"
        f"它支撑的是「约 {point.actual} 个 token 的固定开销进了每一发的分母」这条下界主张。"
        "这一发**不进**比值统计（口径 6）",
    )


def settle_stability(run: Run) -> Verdict:
    """问题四：锚点稳定性。同一串正文复测一发，两次 `input_tokens` 必须相等。

    这是 `probe_embeddings.py`「同一形状一拒一过 → 整轮结论作废」的同一取向，换了被测对象：
    那里抖的是可达性，这里抖的是**计数**。字符串完全相同而 usage 不同，说的是上游在按会话、
    按批次或按别的什么我们不知道的东西改分词，那任何比值都只是抽样噪声。
    """
    anchor = next((r for r in run.samples if r.point.outcome is Outcome.OK), None)
    if anchor is None:
        return _void(_STABILITY_QUESTION, _all_points(run), "没有任何一发拿到 usage，无从复测")
    first = anchor.point
    again = run.retest
    if again is None:
        return _void(
            _STABILITY_QUESTION,
            (first,),
            "首发拿到了 usage 而复测那一发压根没发——稳定性没量出来，不是量出来一致",
        )
    if again.outcome is not Outcome.OK:
        return _void(
            _STABILITY_QUESTION,
            (first, again),
            f"复测那一发是 {again.outcome}（{again.note}），首发报 {first.actual} token——"
            "两发没凑成一对，稳定与否没量出来",
        )
    if again.actual != first.actual:
        return _void(
            _STABILITY_QUESTION,
            (first, again),
            f"同一串正文两次 input_tokens 不同（{first.actual} vs {again.actual}）——"
            "锚点在抖，整轮比值都不作数，先查通路再谈倍数",
        )
    return Verdict(
        _STABILITY_QUESTION,
        (first, again),
        True,
        f"本机带凭据实测：**一致**——同一串正文两发都报 {again.actual} token"
        f"（{anchor.spec.label}）。只验了这一串，不外推",
    )


def _settle_group(run: Run, group: Group) -> GroupReading:
    members = tuple(r for r in run.samples if r.spec.group is group)
    alive = tuple(r for r in members if r.point.alive)
    # 只把「上游说了话」的行喂进 `collect`：没跑成的那发被记成「上游未返回 usage」是错的
    # 归因（它压根没得到回包），而这一栏是要被贴进工单的
    samples, rejected = collect(tuple((r.spec.text, r.point.actual) for r in alive))
    try:
        calibration = calibrate(samples)
    except ValueError:
        calibration = None
    return GroupReading(
        group=group,
        samples=samples,
        calibration=calibration,
        rejected=rejected,
        not_run=tuple(r.spec.label for r in members if not r.point.alive),
        said_ok=tuple(r.spec.label for r in alive if r.point.outcome is Outcome.OK),
    )


def _group_phrase(read: GroupReading) -> str:
    if read.calibration is None:
        return f"{read.group.value} 无量{_count_drift(read)}"
    calibration = read.calibration
    return (
        f"{read.group.value} {calibration.samples} 条 均值 "
        f"{calibration.mean_ratio:.2f} {calibration.direction.value}{_count_drift(read)}"
    )


def _count_drift(read: GroupReading) -> str:
    """两栏对不上时的点名（口径 4）。相等时不吭声：报告里不该堆一排「一致」。"""
    if len(read.said_ok) == len(read.samples):
        return ""
    return (
        f"（账不符：我们报 OK {len(read.said_ok)} 条 / 内核可用 {len(read.samples)} 条"
        f"——{'；'.join(read.rejected) or '内核没给原因串'}）"
    )


def _empty_reason(groups: Sequence[GroupReading]) -> str:
    parts = [
        f"{read.group.value}：可用 0 条（{'；'.join(read.rejected) or '无可用回包'}）"
        for read in groups
        if read.calibration is None
    ]
    said_ok = [label for read in groups for label in read.said_ok]
    if said_ok:
        parts.append(f"而我们自己报 OK 的是：{'、'.join(said_ok)}——两栏不等说明判据分叉")
    not_run = [label for read in groups for label in read.not_run]
    if not_run:
        parts.append("没跑成：" + "、".join(not_run))
    return "；".join(parts) or "一条可用样本都没有"


def _attribution(run: Run) -> str:
    """一发样本都没跑通时说清「是凭据坏了还是这条路量不了」——靠对照那一发分。"""
    kinds = "、".join(f"{r.spec.label}[{r.point.note}]" for r in run.samples)
    control = run.control
    if control is None:
        return f"全部 {len(run.samples)} 发都没跑通（{kinds}），且没有可依据的对照读数"
    if control.alive:
        return (
            f"全部 {len(run.samples)} 发都没跑通（{kinds}）而最小对照活着"
            f"（{control.note}）——是这些请求的形状被拒，不是凭据坏了"
        )
    return (
        f"全部 {len(run.samples)} 发都没跑通（{kinds}），最小对照同样失败"
        f"（{control.note}）——说的是凭据或端点，不是 token 计数"
    )


def _all_points(run: Run) -> tuple[ProbePoint, ...]:
    points = [run.control] if run.control is not None else []
    points.extend(r.point for r in run.samples)
    points.append(run.floor)
    if run.retest is not None:
        points.append(run.retest)
    return tuple(points)


def _void(question: str, points: Sequence[ProbePoint], why: str) -> Verdict:
    return Verdict(question, tuple(points), False, f"**未实测**——{why}")


def render_report(verdicts: Sequence[Verdict], run: Run, settings: Settings, spec: ChatSpec) -> str:
    """人读的报告 + `VERDICT` 小节。「实测」的措辞只留给真跑出来的结论。"""
    lines = [
        "# token 标定探针",
        f"模型 {settings.llm_model}，base_url {settings.dashscope_base_url}，"
        f"temperature {spec.temperature}，max_output_tokens {spec.max_output_tokens}，"
        f"enable_thinking {spec.enable_thinking}；单模型链、不带重试也不带降级",
        f"估算器 ESTIMATOR_V{ESTIMATOR_VERSION}（`services/chunking/tokens.py`）；锚点 "
        "chat.chunk_usage().input_tokens；样本 "
        f"{len(SAMPLES)} 条 + 地板 1 条 + 对照 1 条 + 复测 0-1 条",
        "",
        "## 明细",
    ]
    if run.control is not None:
        lines.append(f"- [{run.control.outcome}] {run.control.label} :: {run.control.note}")
    for reading in run.samples:
        lines.append(_sample_line(reading))
    lines.append(f"- [{run.floor.outcome}] {run.floor.label} :: {run.floor.note}（不进统计）")
    if run.retest is not None:
        lines.append(f"- [{run.retest.outcome}] {run.retest.label} :: {run.retest.note}")
    lines += [
        "",
        "## VERDICT",
        *(f"- {verdict.question}：{verdict.statement}" for verdict in verdicts),
        _EMBEDDINGS_DISCLOSURE,
        "- **不主张**：改系数的依据（样本是个位数）、上述三组之外的任何字符形状、跨模型或跨"
        "版本的可复现性，以及 embeddings 通路——上面每一条都只覆盖本机这一次观测。",
    ]
    return "\n".join(lines)


def _sample_line(reading: Reading) -> str:
    """一个样本格：`[结果] 标签 [分组] :: 账`。

    账里只有数字与字数，**没有正文**（报告要被贴进工单，与 `reconcile_index.py` 第 4 条同源）。
    比值只在 `OK` 时算：`actual` 在别的态是 `None`，兜 0 会得到一个「比值无穷大」的假读数，
    而 `TokenSample` 拒 `actual <= 0`（`collect` 会把它记成「usage 不是正整数」）——
    报告与内核必须说同一句话。
    """
    point = reading.point
    estimated = reading.spec.estimated
    detail = point.note
    if point.outcome is Outcome.OK and point.actual:
        ratio = estimated / point.actual
        detail = f"{point.note}，估算 {estimated} token，比值 {ratio:.3f}"
    return f"- [{point.outcome}] {point.label} [{reading.spec.group.value}] :: {detail}"


def main(argv: Sequence[str] | None = None) -> int:
    """退出码：**0** 四个问题都有结论；**1** 至少一个未测出；**2** 没凭据或旗标敲错。

    `## VERDICT` 里那句 embeddings「未实测」是**披露**而不是一个问过的问题，不参与退出码——
    否则这个探针永远退 1，而 1 就失去了「这次没量到」的含义。
    """
    parser = argparse.ArgumentParser(description="量 ESTIMATOR_V1 与上游 input_tokens 的差")
    parser.add_argument("--model", default=None, help="覆盖 LLM_MODEL（探针只用它，不走降级链）")
    args = parser.parse_args(list(argv) if argv is not None else None)

    overrides: dict[str, object] = {}
    if args.model:
        overrides["llm_model"] = args.model
    try:
        settings = build_context(**overrides)
    except Exception as exc:  # 配置矛盾要说清，不抛裸栈：这是手工脚本唯一的坏配置出口
        sys.stderr.write(f"配置无效：{type(exc).__name__}: {exc}\n")
        return 2

    spec = chat_spec_from_profile(default_profile_from_settings(settings))
    try:
        prober = make_prober(settings)
    except RuntimeError as exc:
        sys.stderr.write(
            f"{exc}\n探针不读 .env，请显式导出后重跑：DASHSCOPE_API_KEY=... python -m {__name__}\n"
        )
        return 2

    run = run_probe(prober)
    verdicts = (
        settle_usage(run),
        settle_ratio(run),
        settle_floor(run),
        settle_stability(run),
    )
    sys.stdout.write(render_report(verdicts, run, settings, spec) + "\n")
    return 0 if all(verdict.conclusive for verdict in verdicts) else 1


if __name__ == "__main__":
    raise SystemExit(main())
