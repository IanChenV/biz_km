"""探针的判定表：网络被收敛成一个注入点，于是结论逻辑可以离线全跑。

`tools/probe_embeddings.py` 不进 `make test`（无凭据、无网络），它对仓库的唯一产出是
「可以抄进 CLAUDE.md 的一句话」。那句话最坏的错误不是报错，而是**看起来合理**：一次 401
落在第 64 批上，若被读成「上限是 32」，回填后的文档会是一个没人能复现出来的数字。所以这里
钉的全是判定表——四种结局、二分途中断掉、维度与批量分开探、报告里不许带凭据。

`TableProber` 是判定表的载体：表里没写的批大小 **KeyError**，不兜成「大概可用」。兜住的话，
二分少敲一发而结论照抄，正是这一层要抓的那种形状。
"""

from __future__ import annotations

import httpx
import openai
import pytest

import kb.tools.probe_embeddings as probe_module
from kb.core.config import Settings
from kb.llm.policy import FailureKind
from kb.tools.probe_embeddings import (
    CONTROL_BATCH_SIZE,
    DEFAULT_BATCH_SIZES,
    DIM_PROBE_BATCH_SIZE,
    CapFinding,
    Outcome,
    ProbePoint,
    Prober,
    build_context,
    cap_statement,
    dim_statement,
    find_batch_cap,
    make_prober,
    render_report,
    sweep_dims,
)
from stubs import EmbeddingsClientStub, vector

#: 判定表用例统一用的维度。取 1024 是 `Settings` 白名单里的默认值，与结论无关。
_DIM = 1024
#: 凭据哨兵值：断「报告不带 key」用的就是这一串，改它会让那条断言变成装饰。
_FAKE_KEY = "sk-probe-secret-must-not-leak"
#: 假响应所附的请求对象。状态码从这里读，路径本身不参与判定，但不能没有（httpx 会拒）。
_PROBE_URL = "https://dashscope.invalid/compatible-mode/v1/embeddings"


class TableProber:
    """按批大小查表的假 Prober，并记下每一发的 (batch, dim)。"""

    def __init__(self, table: dict[int, Outcome], *, notes: dict[int, str] | None = None) -> None:
        self._table = table
        self._notes = notes or {}
        self.calls: list[tuple[int, int]] = []

    def __call__(self, batch_size: int, dim: int) -> ProbePoint:
        self.calls.append((batch_size, dim))
        outcome = self._table[batch_size]
        return ProbePoint(
            f"batch={batch_size} dim={dim}", outcome, self._notes.get(batch_size, outcome.value)
        )


def _ok_upto(limit: int, top: int) -> dict[int, Outcome]:
    """1..top 逐批改表：`limit` 及以下可用，以上被拒（拒绝 = 上游对形状说不行，不是超时）。

    填到 `top` 而不是只填粗扫序列：二分收窄一定会敲序列之外的批（序列 (1,2,4,8) 撞上 4 后要试
    3），表里缺一个就是 KeyError——那是用例没写完，不该被兜成「大概可用」。
    """
    return {size: (Outcome.OK if size <= limit else Outcome.REJECTED) for size in range(1, top + 1)}


def _status_error(cls: type[openai.APIStatusError], status_code: int) -> openai.APIStatusError:
    return cls(
        "upstream said something",
        response=httpx.Response(
            status_code,
            request=httpx.Request("POST", _PROBE_URL),
            json={"error": {"message": "server said"}},
        ),
        body=None,
    )


# ---------------------------------------------------------------------------
# find_batch_cap 的四种结局
# ---------------------------------------------------------------------------


def test_a_full_sweep_reports_a_floor_not_a_ceiling() -> None:
    prober = TableProber(_ok_upto(999, 4))

    cap = find_batch_cap(prober, _DIM, sizes=(1, 2, 4))

    assert prober.calls == [(1, _DIM), (2, _DIM), (4, _DIM)]
    assert (cap.usable, cap.rejected_at, cap.conclusive) == (4, None, True)
    assert "上限不低于" in cap_statement(cap) and "未量到确切边界" in cap_statement(cap)


def test_a_rejection_is_narrowed_to_an_exact_boundary() -> None:
    """粗扫只能给出「4 被拒、2 可用」，边界必须靠二分收窄出来。"""
    prober = TableProber(_ok_upto(3, 8))

    cap = find_batch_cap(prober, _DIM, sizes=(1, 2, 4, 8))

    assert (cap.usable, cap.rejected_at, cap.conclusive) == (3, 4, True)
    # 对照那一发与粗扫的第一个点是同一个尺寸：它证明的是「此时上游还活着」，不是重复测量
    assert prober.calls[3] == (CONTROL_BATCH_SIZE, _DIM)
    assert "确切边界" in cap_statement(cap)


def test_a_control_that_also_fails_voids_the_whole_round() -> None:
    """每一发都失败 = 凭据或坏了的上游，不是「上限在这里」。

    这一条是探针存在的理由：若把第一个失败点当成上限，报告里那句话与「上游对 batch=1 说不行」
    无法区分——而后者根本不可能是批量问题。注意它与上一条不同：这一条对照**也**失败。
    """
    prober = TableProber({1: Outcome.REJECTED})

    cap = find_batch_cap(prober, _DIM, sizes=(1,))

    assert cap.conclusive is False
    assert (cap.usable, cap.rejected_at) == (0, None)
    assert "对照的最小请求同样失败" in cap.why_not_conclusive
    assert cap_statement(cap).startswith("**未实测**")


def test_a_rate_limited_batch_is_not_read_as_a_cap() -> None:
    """429 落在某一批上说的是「现在太忙」，与请求形状无关。"""
    prober = TableProber(
        {1: Outcome.OK, 2: Outcome.OK, 4: Outcome.INCONCLUSIVE},
        notes={4: "ModelCallError kind=rate_limited status=429"},
    )

    cap = find_batch_cap(prober, _DIM, sizes=(1, 2, 4))

    assert cap.conclusive is False
    assert cap.usable == 2 and cap.rejected_at is None
    assert "不属于「请求形状被拒」" in cap.why_not_conclusive
    # 非拒绝类失败之后不该再二分收窄：那一串请求只是在捶一个正在限流的上游
    assert prober.calls == [(1, _DIM), (2, _DIM), (4, _DIM), (CONTROL_BATCH_SIZE, _DIM)]


def test_bisection_that_meets_a_rate_limit_does_not_report_a_boundary() -> None:
    """拒绝是真的，但收窄途中被限流 = 边界没量准。

    不看这一列的话，`rejected_at=12` 会被写成「上限是 11」，而 12 那一次根本没被拒过——
    它只是恰好落在那一批上的 429。
    """
    prober = TableProber(
        {**_ok_upto(8, 16), 12: Outcome.INCONCLUSIVE},
        notes={12: "ModelCallError kind=rate_limited status=429"},
    )

    cap = find_batch_cap(prober, _DIM, sizes=(1, 2, 4, 8, 16))

    assert cap.conclusive is False
    assert cap.usable == 8
    assert "没有量准" in cap.why_not_conclusive
    assert cap_statement(cap).startswith("**未实测**")


def test_the_control_is_credited_even_when_the_sweep_starts_high() -> None:
    """粗扫序列从 4 起跳时，可用侧的下界来自对照那一发，而不是二分途中撞运气。

    这里钉两件事。一是 `_narrow` 必须**回传两侧**：只回失败侧会把结论写成「没有任何可用批
    大小」，而同一份明细里就躺着一条 `[ok] batch=1`。二是通过后的对照**直接算作可用侧证据**，
    所以 `batch=1` 只该敲一次——省掉的那一发不是优化，是「同形状重复测量」在明细里长出一对
    互相矛盾的行。
    """
    prober = TableProber({4: Outcome.REJECTED, 2: Outcome.REJECTED, 1: Outcome.OK})

    cap = find_batch_cap(prober, _DIM, sizes=(4, 8))

    assert (cap.usable, cap.rejected_at, cap.conclusive) == (1, 2, True)
    assert prober.calls == [(4, _DIM), (CONTROL_BATCH_SIZE, _DIM), (2, _DIM)]
    assert "确切边界" in cap_statement(cap)


def test_a_shape_that_passes_its_own_control_is_not_read_as_a_cap() -> None:
    """失败点本身就是最小批，而对照（同一形状）通过了——这是抖动，不是上限。

    不收这一口，报告会写成「连对照用的最小批都被拒（1），没有可用形状可言」，指向「请求形状
    不行」这个根本没被证实的方向；而同一形状的两次观测已经互相打脸，唯一诚实的说法是这一轮
    没测出结论。这一条与对照失败那条是两种「上游坏了」的形状：一种对照也坏，一种对照正好好。
    """
    seen: list[int] = []

    def probe(batch_size: int, dim: int) -> ProbePoint:
        seen.append(batch_size)
        # 查表的 Prober 表达不了这件事：同一批大小必须**第一次被拒、第二次通过**
        outcome = Outcome.REJECTED if len(seen) == 1 else Outcome.OK
        return ProbePoint(f"batch={batch_size} dim={dim}", outcome, f"第 {len(seen)} 发")

    cap = find_batch_cap(probe, _DIM, sizes=(1,))

    assert cap.conclusive is False
    assert (cap.usable, cap.rejected_at) == (0, None)
    assert "同一形状" in cap.why_not_conclusive
    assert cap_statement(cap).startswith("**未实测**")
    # 认定抖动之后就收手：再二分只是在捶一个时好时坏的上游，且每一发的含义都不再可靠
    assert seen == [1, CONTROL_BATCH_SIZE]


def test_a_conclusive_finding_has_to_credit_a_usable_batch() -> None:
    """`conclusive=True` 而可用侧为 0 是自相矛盾的账目，构造期就拒。

    `cap_statement` 因此不需要「结论成立但一个批都没证明可用」那个分支——留着一个永远走不到的
    文案分支，等于允许下一个人在上面写出一个未经观测的句子。
    """
    with pytest.raises(ValueError, match="至少证明一个批"):
        CapFinding((), 0, 2, True, "")


@pytest.mark.parametrize("usable", [-1, -100])
def test_a_negative_usable_batch_is_refused(usable: int) -> None:
    """负数不是「一个都没证明」——那个是 0，写成负数会让两个含义挤进同一个数。"""
    with pytest.raises(ValueError, match="不能为负"):
        CapFinding((), usable, None, False, "")


def test_the_sweep_is_sorted_and_deduplicated() -> None:
    prober = TableProber(_ok_upto(999, 4))

    find_batch_cap(prober, _DIM, sizes=(4, 1, 2, 2, 1))

    assert [batch for batch, _ in prober.calls] == [1, 2, 4]


@pytest.mark.parametrize("sizes", [(), (0,), (-1, 4)])
def test_an_empty_or_non_positive_sweep_is_refused(sizes: tuple[int, ...]) -> None:
    """`--batch-sizes 0` 会让第一发的 spec 直接构造失败，报出来的是一条与批量无关的栈。"""
    with pytest.raises(ValueError, match="非空正整数"):
        find_batch_cap(TableProber({1: Outcome.OK}), _DIM, sizes=sizes)


# ---------------------------------------------------------------------------
# 维度：与批量分开探
# ---------------------------------------------------------------------------


def test_each_dim_gets_its_own_single_item_batch() -> None:
    """两件事一起变就分不清是谁——维度被忽略与批被拒在报错上长得一样。"""
    prober = TableProber({1: Outcome.OK})

    points = sweep_dims(prober, dims=(256, 1024))

    assert prober.calls == [(1, 256), (1, 1024)]
    assert [point.outcome for point in points] == [Outcome.OK, Outcome.OK]


def test_dim_statement_counts_the_three_outcomes() -> None:
    assert "全部被接受" in dim_statement(
        [ProbePoint("a", Outcome.OK, ""), ProbePoint("b", Outcome.OK, "")]
    )
    mixed = dim_statement(
        [
            ProbePoint("a", Outcome.OK, ""),
            ProbePoint("b", Outcome.REJECTED, ""),
            ProbePoint("c", Outcome.INCONCLUSIVE, ""),
        ]
    )
    for phrase in ("接受 1 个", "不接受 1 个", "未测出 1 个"):
        assert phrase in mixed, f"文案漏了 {phrase}：{mixed}"
    # 空序列 = 批量那一轮就断了，维度一个没试：写成「0 个被接受」就是把没测当测过
    assert dim_statement(()).startswith("**未实测**")


def test_a_sparse_sweep_says_which_knob_to_turn() -> None:
    """粗扫序列太稀时，结论只能写到「之间」，并点名该补的那个旗标。"""
    statement = cap_statement(CapFinding((), 8, 64, True, ""))

    assert "真上限落在两者之间" in statement and "--batch-sizes" in statement
    assert "**未实测**" not in statement


# ---------------------------------------------------------------------------
# 配置口径与凭据
# ---------------------------------------------------------------------------


def test_the_probe_never_reads_the_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """第 1 条口径：结论必须能说清「对应哪把 key」，而 `.env` 里可能躺着另一把。"""
    captured: dict[str, object] = {}

    class _Capture:
        def __init__(self, **values: object) -> None:
            captured.update(values)

    monkeypatch.setattr(probe_module, "Settings", _Capture)

    probe_module.build_context(embedding_dim=512)

    assert captured["_env_file"] is None
    assert captured["embedding_dim"] == 512


def test_the_defaults_stay_bootable_without_credentials() -> None:
    """探针在没凭据时也必须能构造出配置——否则「先跑一次看它怎么说」这一步会炸在 argparse 之前。"""
    settings = build_context()

    assert settings.embedding_batch_size == 10
    assert settings.embedding_dim in {256, 512, 768, 1024, 1536, 2048, 2560}


def test_a_missing_key_is_reported_before_any_request() -> None:
    settings = build_context(dashscope_api_key="   ")

    with pytest.raises(RuntimeError, match="DASHSCOPE_API_KEY"):
        make_prober(settings)


def test_main_exits_two_when_the_key_is_absent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    assert probe_module.main([]) == 2

    assert "探针不读 .env" in capsys.readouterr().err


def test_main_exits_two_on_a_self_contradictory_config(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """白名单外的 --dim 要说清是配置无效，不抛裸栈，也不发一发请求。"""
    assert probe_module.main(["--dim", "300"]) == 2

    assert "配置无效" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["--batch-sizes", "1,abc"], ["--dims", "1024,x"]])
def test_a_non_numeric_flag_fails_before_touching_credentials(
    argv: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`--batch-sizes 1,abc` 现在是裸 `ValueError` 栈（退出码 1），和「配置无效」两个形状。

    旗标要先解出来再看凭据：手打错一个字母时报「没配 DASHSCOPE_API_KEY」会把人支到完全错误的
    那一侧去查，而这一条同时钉住「还没造探测函数」——旗标无效不该消耗一发请求。
    """

    def _explode(_settings: Settings) -> Prober:
        raise AssertionError("旗标无效时不该造出探测函数")

    monkeypatch.setattr(probe_module, "make_prober", _explode)

    assert probe_module.main(argv) == 2

    assert "不是整数" in capsys.readouterr().err


def test_a_trailing_comma_does_not_become_a_probe_point(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--batch-sizes 1, 2,` 是手打出来的常见形状：空项跳过，不敲成第三发也不炸在 `int('')`。"""
    prober = TableProber(dict.fromkeys((1, 2), Outcome.OK))
    monkeypatch.setattr(probe_module, "make_prober", lambda _settings: prober)

    assert probe_module.main(["--batch-sizes", "1, 2,", "--dims", "256"]) == 0

    assert [batch for batch, _ in prober.calls] == [1, 2, DIM_PROBE_BATCH_SIZE]


# ---------------------------------------------------------------------------
# 真构造 + 假传输：最容易写错的那条链
# ---------------------------------------------------------------------------


def _settings() -> Settings:
    return build_context(dashscope_api_key=_FAKE_KEY, embedding_dim=_DIM)


def _prober_with(stub: EmbeddingsClientStub) -> Prober:
    """真 `BailianEmbedder` + 真 `embed_batch`，只有最后一跳 HTTP 是假的。"""
    return make_prober(_settings(), client=stub)


def test_a_real_construction_reports_the_shape_it_got_back() -> None:
    stub = EmbeddingsClientStub(dim=_DIM)

    point = _prober_with(stub)(3, _DIM)

    assert point.outcome is Outcome.OK
    assert point.note == f"回 3 条 x {_DIM} 维"
    assert len(stub.inputs) == 1
    # 第 4 条口径：正文互不相同，否则「回了 1 条」既像去重又像超限
    assert len(set(stub.inputs[0])) == 3
    # 探的是生产通路而不是裸 HTTP：dimensions 必须真发出去了
    assert stub.kwargs[0]["dimensions"] == _DIM


def test_a_short_response_is_a_rejection_about_shape() -> None:
    stub = EmbeddingsClientStub(vectors=lambda _texts, _index: [vector(0, _DIM)])

    point = _prober_with(stub)(2, _DIM)

    assert point.outcome is Outcome.REJECTED
    assert "形状不符" in point.note and "请求 2 回 1" in point.note


def test_an_ignored_dimensions_value_is_a_rejection_not_a_success() -> None:
    """上游收下 `dimensions` 却回别的长度，正是「是否真被接受」这个问题要的答案。"""
    stub = EmbeddingsClientStub(vectors=lambda texts, _index: [vector(0, 8) for _ in texts])

    point = _prober_with(stub)(1, _DIM)

    assert point.outcome is Outcome.REJECTED
    assert "维度不符" in point.note and f"请求 {_DIM} 回 8" in point.note


@pytest.mark.parametrize(
    ("cls", "status", "kind", "expected"),
    [
        (openai.BadRequestError, 400, FailureKind.BAD_REQUEST, Outcome.REJECTED),
        (openai.RateLimitError, 429, FailureKind.RATE_LIMITED, Outcome.INCONCLUSIVE),
        (openai.InternalServerError, 500, FailureKind.UPSTREAM_ERROR, Outcome.INCONCLUSIVE),
        (openai.AuthenticationError, 401, FailureKind.AUTH, Outcome.INCONCLUSIVE),
    ],
)
def test_the_upstream_status_decides_whether_it_counts_as_evidence(
    cls: type[openai.APIStatusError],
    status: int,
    kind: FailureKind,
    expected: Outcome,
) -> None:
    """真异常 → `FailureKind` → 算不算上限证据，整条链在假传输上真跑。

    四个状态码都是「第一次失败」，只有 400 能当证据；把 401 也算进去，一轮敲错凭据的探测
    就会产出一条**看起来正常**的上限结论——那是这份报告唯一的致命失败模式。
    """
    stub = EmbeddingsClientStub(dim=_DIM, errors=[_status_error(cls, status)])

    point = _prober_with(stub)(8, _DIM)

    assert point.outcome is expected
    assert kind.value in point.note
    assert f"status={status}" in point.note


def test_a_bare_httpx_status_error_is_read_as_the_same_evidence() -> None:
    """状态码有两个来源：openai 的 `APIStatusError`，以及我们自己直连 httpx 的那条路。

    后者打不到供应商（本仓装的 `openai` 建在 `httpx2` 上，与 `httpx` 的同名类没有继承关系，
    见 `llm/classify.py` 第 5 条），所以这一支是「别只认一半」的对称写法，不是主路径。
    """
    error = httpx.HTTPStatusError(
        "plain transport",
        request=httpx.Request("POST", _PROBE_URL),
        response=httpx.Response(400),
    )
    stub = EmbeddingsClientStub(dim=_DIM, errors=[error])

    point = _prober_with(stub)(4, _DIM)

    assert point.outcome is Outcome.REJECTED and "status=400" in point.note


def test_a_connection_level_failure_carries_no_status_and_no_evidence() -> None:
    """连不上时压根没有响应可报状态码——`note` 里就不该出现 `status=`。

    伪造一个 `status=None` 的字符串会让排查者以为「上游回了但拒了」，而那实际上是本地网络。
    """
    stub = EmbeddingsClientStub(
        dim=_DIM, errors=[openai.APIConnectionError(request=httpx.Request("POST", _PROBE_URL))]
    )

    point = _prober_with(stub)(4, _DIM)

    assert point.outcome is Outcome.INCONCLUSIVE
    assert "status=" not in point.note and "network" in point.note


def _wrapped(inner: BaseException, layers: int) -> BaseException:
    """把真异常埋进 `layers` 层普通包装之下（模拟我们自己的包装深度）。"""
    outer = inner
    for _ in range(layers):
        wrapper = RuntimeError("调用链包装")
        wrapper.__cause__ = outer
        outer = wrapper
    return outer


def test_the_cause_walk_reaches_the_sdk_error_through_our_own_wraps() -> None:
    """状态码要穿过我们自己的两层包装才拿得到。

    真实链是 `ModelCallError`（`_run_batch` 补批号）→ `ModelCallError`（`run_call` 定决策）→
    SDK 异常，`_status_of` 从最外层开始数四个节点，第三层刚好够；再塞一层普通包装（这一条）
    就把它压到了第四层的上沿。`MAX_CAUSE_DEPTH` 在两边复用而**计数起点不同**：`classify` 拿到
    的是它自己抓住的那个异常，`_status_of` 拿到的是最外层的 `ModelCallError`，所以后者少两跳
    余量。下一条用例钉的就是这个不对称。
    """
    stub = EmbeddingsClientStub(
        dim=_DIM, errors=[_wrapped(_status_error(openai.RateLimitError, 429), 1)]
    )

    point = _prober_with(stub)(4, _DIM)

    assert "status=429" in point.note


def test_losing_the_status_does_not_change_the_verdict() -> None:
    """包装深到追不着状态码时，结论只能少一句线索，不能少成「被拒」。

    判据是 `kind`（由 `classify` 在**内层**算好、随 `ModelCallError` 一起交出来），不是这里追的
    状态码。如果反过来按状态码判拒绝，一次深包装就会把 429 说成上限——那正是这份报告最坏的错法。

    三层包装是 `classify` 还追得到、`_status_of` 已追不到的最深形状（后者从最外层起算，少两跳
    余量，见上一条）。再多塞一层就两边一起断，那时结论会退成 `kind=unknown`，与这一条无关。
    """
    stub = EmbeddingsClientStub(
        dim=_DIM, errors=[_wrapped(_status_error(openai.RateLimitError, 429), 3)]
    )

    point = _prober_with(stub)(4, _DIM)

    assert point.outcome is Outcome.INCONCLUSIVE
    assert "status=" not in point.note and "rate_limited" in point.note


def test_the_report_never_carries_the_key() -> None:
    """`OpenAIEmbeddings` 的 repr 带 key，而这份报告是要贴进工单与文档的。"""
    stub = EmbeddingsClientStub(dim=_DIM, errors=[_status_error(openai.BadRequestError, 400)])
    probe = _prober_with(stub)
    report = render_report(
        find_batch_cap(probe, _DIM, sizes=(1, 2)), sweep_dims(probe, (256,)), _settings()
    )

    assert _FAKE_KEY not in report
    assert "## VERDICT" in report and "批量上限" in report


def test_main_reaches_zero_only_when_both_questions_have_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    always_ok = TableProber(dict.fromkeys(DEFAULT_BATCH_SIZES, Outcome.OK))
    monkeypatch.setattr(probe_module, "make_prober", lambda _settings: always_ok)

    assert probe_module.main([]) == 0

    assert len(always_ok.calls) == len(DEFAULT_BATCH_SIZES) + len(probe_module.DEFAULT_DIMS)


def test_the_command_line_flags_reach_the_requests(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """三个旗标不是装饰：模型名进 spec，两个序列进各自的试探循环。

    只看「程序跑完了」验不出这件事——`--batch-sizes` 被忽略时结论照样能打印，只是量的是默认序列。
    """
    prober = TableProber(dict.fromkeys((1, 2, 3), Outcome.OK))
    monkeypatch.setattr(probe_module, "make_prober", lambda _settings: prober)

    assert (
        probe_module.main(["--model", "emb-flagged", "--batch-sizes", "1, 2", "--dims", "256"]) == 0
    )

    report = capsys.readouterr().out
    assert "模型 emb-flagged" in report
    # 前两发来自 --batch-sizes（不是默认的十一条序列），第三发是 --dims 那一轮
    assert [batch for batch, _ in prober.calls] == [1, 2, 1]
    assert prober.calls[-1][1] == 256


def test_main_skips_the_dim_round_when_the_first_shot_already_failed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """凭据/网络在第一发就断，就别再敲七次：那一轮的维度结论同样是假的。"""
    monkeypatch.setattr(
        probe_module,
        "make_prober",
        lambda _settings: TableProber({1: Outcome.INCONCLUSIVE}),
    )

    assert probe_module.main([]) == 1

    report = capsys.readouterr().out
    assert "维度那一轮没有跑" in report
