"""熔断器：开闸门槛、冷却恢复、半开探测、失败族隔离，以及给运维出口的只读投影。

末那一族（``snapshot()`` / ``BreakerBucket``，2026-12-20 P8 第二轮 格 8）与前几族的差别在
它**不改状态**：快照写错的形状不是「这次读错了」而是「读端把线上行为改了」——拿 ``allow()``
逐桶探一遍来实现快照，字最少，而一次运维页面刷新就会烧掉若干枚桶的半开探测额度，
让本该放行的第一个真实请求被拒，且这在任何日志里都看不见。所以那一族的承重用例是**纯度**，
它排在最前。

**变异复验两发（2026-12-21，均带同-runner 基线 16 passed / 退 0）**：

- 把 ``_view`` 改成「渲染半开时顺手写回并把 ``probes_in_flight`` 加一」——只有纯度那两发红
  （行为发与结构发各红一次），其余十四发全绿。字面写法「快照里逐桶调 ``allow()``」
  在**保持原锁作用域**时跑不出来：``threading.Lock`` 非重入，而快照持锁、``allow()`` 再取锁
  ⇒ 自锁。写回 + 占额度是同一件事的可运行形态，落点因此选在 ``_view``。
  **但那句限制不是「这个坏法写不出来」**（2026-12-21 复量）：把 ``allow()`` 挪到锁外
  （先取键、释放、再逐桶探一遍、二次进锁渲染）就跑得起来，而它同样红——本文件纯度那两发加
  ``tests/test_api_ops_metrics.py`` 的刷运维页那一发，共三处。所以「自锁」挡住的只是最懒的
  一种写法，承重的是断言而不是那把锁。
- 把 ``opened_at`` 多交进投影（``BreakerBucket`` 加一枚字段 + 构造点传进去）——只有
  ``test_the_projection_names_the_declared_fields_and_drops_the_stamp`` 一发红，
  而 ``tests/test_api_ops_metrics.py`` 当时那 45 发**全绿**。这不是漏挡：第⑤区是逐键显式渲染，
  多出来的字段到不了线上，所以这条契约的承重层本就在投影上而不在 HTTP 上。
  （那句 45 发跑在 HTTP 进程尚未装配熔断器的那棵树上，即 ``1068fcc`` 当日；同一文件在
  熔断接进 HTTP 之后收集到 46 发，**该复验未在新树上重跑**——按规矩 24 这只算当时的读数。）
"""

from __future__ import annotations

from dataclasses import fields

import pytest

from kb.llm.breaker import (
    FAILURE_GROUP_RATE_LIMIT,
    FAILURE_GROUP_SERVER,
    BreakerBucket,
    BreakerPolicy,
    BreakerState,
    CircuitBreaker,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make_breaker(
    clock: FakeClock,
    **overrides: object,
) -> CircuitBreaker:
    base: dict[str, object] = {
        "failure_threshold": 3,
        "min_calls": 3,
        "open_seconds": 30,
        "max_open_seconds": 120,
        "half_open_max_probes": 1,
    }
    base.update(overrides)
    return CircuitBreaker(BreakerPolicy(**base), clock=clock)  # type: ignore[arg-type]


def test_closed_by_default() -> None:
    breaker = make_breaker(FakeClock())

    assert breaker.allow("qwen3.7-plus") is True
    assert breaker.state("qwen3.7-plus") is BreakerState.CLOSED


def test_opens_after_consecutive_failures_reaching_threshold() -> None:
    breaker = make_breaker(FakeClock())

    breaker.record_failure("qwen3.7-plus")
    breaker.record_failure("qwen3.7-plus")
    assert breaker.allow("qwen3.7-plus") is True

    breaker.record_failure("qwen3.7-plus")

    assert breaker.allow("qwen3.7-plus") is False
    assert breaker.state("qwen3.7-plus") is BreakerState.OPEN


def test_success_resets_consecutive_failures() -> None:
    breaker = make_breaker(FakeClock())

    breaker.record_failure("qwen3.7-plus")
    breaker.record_failure("qwen3.7-plus")
    breaker.record_success("qwen3.7-plus")
    breaker.record_failure("qwen3.7-plus")
    breaker.record_failure("qwen3.7-plus")

    assert breaker.state("qwen3.7-plus") is BreakerState.CLOSED


def test_open_circuit_stays_closed_before_cooldown_elapses() -> None:
    clock = FakeClock()
    breaker = make_breaker(clock)
    for _ in range(3):
        breaker.record_failure("qwen3.7-plus")

    clock.advance(29)

    assert breaker.allow("qwen3.7-plus") is False


def test_half_open_admits_one_probe_then_blocks_the_rest() -> None:
    clock = FakeClock()
    breaker = make_breaker(clock)
    for _ in range(3):
        breaker.record_failure("qwen3.7-plus")

    clock.advance(31)

    assert breaker.allow("qwen3.7-plus") is True
    assert breaker.allow("qwen3.7-plus") is False


def test_probe_success_closes_circuit() -> None:
    clock = FakeClock()
    breaker = make_breaker(clock)
    for _ in range(3):
        breaker.record_failure("qwen3.7-plus")
    clock.advance(31)
    assert breaker.allow("qwen3.7-plus") is True

    breaker.record_success("qwen3.7-plus")

    assert breaker.state("qwen3.7-plus") is BreakerState.CLOSED
    assert breaker.allow("qwen3.7-plus") is True


def test_probe_failure_doubles_the_cooldown_window() -> None:
    clock = FakeClock()
    breaker = make_breaker(clock)
    for _ in range(3):
        breaker.record_failure("qwen3.7-plus")
    clock.advance(31)
    breaker.allow("qwen3.7-plus")

    breaker.record_failure("qwen3.7-plus")
    clock.advance(31)
    assert breaker.allow("qwen3.7-plus") is False, "60s 窗口尚未结束"

    clock.advance(30)
    assert breaker.allow("qwen3.7-plus") is True


def test_buckets_are_isolated_per_model_and_failure_group() -> None:
    breaker = make_breaker(FakeClock())
    for _ in range(3):
        breaker.record_failure("qwen3.7-plus", FAILURE_GROUP_SERVER)

    assert breaker.allow("qwen3.7-plus", FAILURE_GROUP_SERVER) is False
    assert breaker.allow("qwen3.7-plus", FAILURE_GROUP_RATE_LIMIT) is True
    assert breaker.allow("qwen3.7-flash", FAILURE_GROUP_SERVER) is True


def test_low_traffic_does_not_open_circuit() -> None:
    # 样本不足时开闸，会把一次偶发抖动放大成整段不可用
    breaker = make_breaker(FakeClock(), failure_threshold=2, min_calls=10)
    breaker.record_failure("qwen3.7-plus")
    breaker.record_failure("qwen3.7-plus")

    assert breaker.state("qwen3.7-plus") is BreakerState.CLOSED


def test_unknown_failure_group_is_rejected() -> None:
    breaker = make_breaker(FakeClock())

    with pytest.raises(ValueError, match="unknown failure group"):
        breaker.allow("qwen3.7-plus", "typo_group")


def test_invalid_policy_is_rejected() -> None:
    with pytest.raises(ValueError):
        BreakerPolicy(failure_threshold=5, min_calls=3)


#: ``BreakerBucket`` 的声明字段，逐字重抄而不从渲染层反推。次序与
#: ``src/kb/api/ops.py:_upstream_zone`` 的键序、``docs/api.md`` 第⑤区那张表同源。
_BUCKET_FIELDS = (
    "model",
    "group",
    "state",
    "consecutive_failures",
    "total_calls",
    "probes_in_flight",
    "open_for_seconds",
)


def _open_one_bucket(clock: FakeClock, model: str = "qwen3.7-plus") -> CircuitBreaker:
    """造一台**已开闸且冷却已过**的熔断器：内部仍写 OPEN，``_view`` 渲染成 HALF_OPEN。"""
    breaker = make_breaker(clock)
    for _ in range(3):
        breaker.record_failure(model)
    clock.advance(31)
    return breaker


def test_a_snapshot_does_not_burn_the_half_open_probe_budget() -> None:
    """承重那一发：读端不得改变线上行为。

    ``half_open_max_probes`` 是 1，所以冷却一过**只有第一个真实请求**拿得到探测额度。
    连打两发快照之后再 ``allow()`` 仍须为真；最后那发为假是**额度上界**的正对照——
    少了它，「快照不烧额度」可以只是因为我们压根没把额度设成有限的。
    """
    clock = FakeClock()
    breaker = _open_one_bucket(clock)

    for _ in range(2):
        assert [bucket.state for bucket in breaker.snapshot()] == [BreakerState.HALF_OPEN]

    assert breaker.allow("qwen3.7-plus") is True
    assert breaker.allow("qwen3.7-plus") is False


def test_a_cooled_bucket_is_rendered_without_being_written_back() -> None:
    """上一发的**结构**版：红的时候要说得出坏在哪一侧。

    前一发只断「放行没变」——把 ``snapshot()`` 改成 ``allow()`` 逐桶探一遍会红在那里，
    但把内部桶的 ``state`` 直接改成 HALF_OPEN（不涨探测数）也红在那里，两件事的处置不同。
    这一发钉的是「渲染值与库内值是两回事」：对外说 HALF_OPEN，库里仍是 OPEN 且带着
    ``opened_at``，只有 ``allow()`` 才翻档并写回。
    """
    clock = FakeClock()
    breaker = _open_one_bucket(clock)

    (bucket,) = breaker.snapshot()

    assert bucket.state is BreakerState.HALF_OPEN
    assert bucket.probes_in_flight == 0
    assert bucket.open_for_seconds == breaker.policy.open_seconds
    internal = breaker._buckets[("qwen3.7-plus", FAILURE_GROUP_SERVER)]
    assert internal.state is BreakerState.OPEN
    assert internal.opened_at is not None


def test_the_projection_names_the_declared_fields_and_drops_the_stamp() -> None:
    """七枚字段逐个点名：内部名有两枚不对外（``opened_at`` 被丢、``open_for`` 被改名）。

    负断言的牙齿在最后一行的**双向差集**上：被丢的那一枚确实挂在内部桶上。只断
    「投影里没有 ``opened_at``」在字段被整体改名之后照样绿，那就是空转
    （同一族量具在本轮已抓过两次）。改名那一枚也不许漏——对外话术说的是「冷却窗口本身」，
    内部那个短名一旦被直出，第⑤区的键就与 ``docs/api.md`` 那张表对不上。
    """
    breaker = make_breaker(FakeClock())
    breaker.record_failure("qwen3.7-plus")

    (bucket,) = breaker.snapshot()

    assert tuple(field.name for field in fields(BreakerBucket)) == _BUCKET_FIELDS
    assert bucket.consecutive_failures == 1
    assert bucket.total_calls == 1
    declared = set(_BUCKET_FIELDS)
    internal = {
        field.name for field in fields(breaker._buckets[("qwen3.7-plus", FAILURE_GROUP_SERVER)])
    }
    assert internal - declared == {"opened_at", "open_for"}
    # 反向那三枚里只有 ``open_for_seconds`` 是改名得来的，另两枚来自字典键而不是桶本身
    assert declared - internal == {"model", "group", "open_for_seconds"}


def test_snapshot_is_ordered_by_model_then_failure_group() -> None:
    """定序按串值而不是按记录次序，且重复调用逐字相同。

    ``rate_limit`` 排在 ``server`` 之前是**串值**决定的（``sorted`` 吃 ``(model, group)``）——
    换成按插入序返回的用例看不出来，而运维表上的行序就此随请求到达次序漂。
    """
    breaker = make_breaker(FakeClock())
    for coordinates in (
        ("qwen3.8-flash", FAILURE_GROUP_SERVER),
        ("qwen3.7-plus", FAILURE_GROUP_RATE_LIMIT),
        ("qwen3.7-plus", FAILURE_GROUP_SERVER),
    ):
        breaker.record_failure(*coordinates)

    keys = [(bucket.model, bucket.group) for bucket in breaker.snapshot()]

    assert keys == [
        ("qwen3.7-plus", FAILURE_GROUP_RATE_LIMIT),
        ("qwen3.7-plus", FAILURE_GROUP_SERVER),
        ("qwen3.8-flash", FAILURE_GROUP_SERVER),
    ]
    assert keys == [(bucket.model, bucket.group) for bucket in breaker.snapshot()]


def test_snapshot_lists_remembered_buckets_not_queried_ones() -> None:
    """空 tuple 的两种成因之一在此可判：快照列的是**有记忆的桶**。

    ``allow()`` 与 ``state()`` 在未知坐标上走 ``.get(..., _new_bucket())`` 而不落字典，
    所以查询本身不会凭空造出一行；只有 ``record_*`` 才写。这一格是
    ``services/ops/reads.py`` 第⑤区那句「空 tuple 有两种成因」的前提——区分它们的不是快照
    本身，而是调用方的 ``instrumented`` 旗标。
    """
    breaker = make_breaker(FakeClock())

    assert breaker.snapshot() == ()
    assert breaker.allow("qwen3.7-plus") is True
    assert breaker.state("qwen3.7-plus") is BreakerState.CLOSED
    assert breaker.snapshot() == ()

    breaker.record_failure("qwen3.7-plus")

    assert [(bucket.model, bucket.group) for bucket in breaker.snapshot()] == [
        ("qwen3.7-plus", FAILURE_GROUP_SERVER)
    ]
