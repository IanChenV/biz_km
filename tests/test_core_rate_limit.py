"""进程内滑动窗限流的机制级锚（`core/rate_limit.py`）。

这一族用例**不碰 HTTP 也不碰库**：窗、桶、上界三件事在纯函数层就该钉住，而 HTTP 面那一半
（429 的话术、键的归一化、拒在 scrypt 之前）在 `tests/test_api_auth.py`。分两层的理由与
`tests/test_core_credentials.py` 一样——「先写实现再补测试」在这族里的症状是断言恰好照着
实现能做到的形状写，而机制层的坏法（把滑动窗写成固定桶、把上界写成不设）在响应码上看不出来。

时钟一律注入。理由不是「快」：默认的 `time.monotonic()` 让「窗过期」这一族要睡整整一个窗口，
而更坏的是它把一条**次序**断言变成了**时序**断言——CI 上慢一点就红在别处。注入之后每发用例
说的都是「在第 N 秒打第 M 发，判定是什么」。

三条今天**就是**边界、被钉住而不是被修掉的形状（写法与 `rules/web.md` 那族「射程而不是缺陷清单」
同一条纪律）：键是字节精确的（归一化归调用方）、存储淘汰是**失败开**的、状态是**进程内**的。
把它们写成断言而不是注释，是因为下一格改动时只有断言会红。
"""

from __future__ import annotations

import threading

import pytest

from kb.core.rate_limit import RateLimitPolicy, SlidingWindowLimiter

#: 本文件的用例都用这枚键。它是一枚**不透明串**，而这正是被测口径（见 `byte_exact` 那发）：
#: 分隔符选 `chr(0x1f)`（单元分隔符）而不是 `:`，因为用户名与 slug 都可能出现后者——
#: 键的拼法住在调用方，机制层不该猜它的字母表。
_KEY = "acme\x1falice"


class _Clock:
    """一枚可推进的钟。限流器看到的「现在」就是它返回的那个数。"""

    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _limiter(
    *, window: float = 60.0, max_attempts: int = 3, max_principals: int = 128
) -> tuple[SlidingWindowLimiter, _Clock]:
    clock = _Clock()
    policy = RateLimitPolicy(
        window_seconds=window, max_attempts=max_attempts, max_principals=max_principals
    )
    return SlidingWindowLimiter(policy, clock=clock), clock


# ------------------------------------------------------------------------ 策略的构造期闸


@pytest.mark.parametrize(
    ("kwargs", "phrase"),
    [
        pytest.param({"window_seconds": 0.0}, "window", id="zero_window"),
        pytest.param({"window_seconds": -1.0}, "window", id="negative_window"),
        pytest.param({"max_attempts": 0}, "attempt", id="zero_attempts"),
        pytest.param({"max_principals": 0}, "principal", id="zero_principals"),
    ],
)
def test_policy_refuses_numbers_that_would_disable_it_silently(
    kwargs: dict[str, float], phrase: str
) -> None:
    """配成 0 或负数**不许**读成「关掉限流」。

    三档各有静默坏法：`window_seconds=0` 让每一笔都立刻过期（= 永不拦人），
    `max_attempts=0` 让**所有人**都被拦（登录端点直接下线），`max_principals=0` 让桶表刚写
    就淘汰（= 永不拦人）。首尾两种在响应上都是「一切正常」，只有构造期挡得住
    （`CLAUDE.md` 规矩 23：自相矛盾的配置在配置期结束，别让它活到运行期）。
    断言里比的是**措辞里应当出现的字段名**而不是数字或整句话，因为句子会改而字段名不会。
    """
    with pytest.raises(ValueError) as excinfo:
        RateLimitPolicy(**kwargs)  # type: ignore[arg-type]
    assert phrase in str(excinfo.value).lower(), str(excinfo.value)


# ---------------------------------------------------------------------------- 窗与计数


def test_the_first_attempts_pass_and_the_next_one_is_cut() -> None:
    limiter, _clock = _limiter(max_attempts=3)

    assert [limiter.consume(_KEY).allowed for _ in range(3)] == [True, True, True]
    verdict = limiter.consume(_KEY)

    assert verdict.allowed is False
    # 计数停在满档而不是 4：被拒的一发**不记账**（下面那发专门钉这件事）
    assert verdict.attempts_in_window == 3
    assert verdict.retry_after_seconds == pytest.approx(60.0)


def test_a_denied_attempt_neither_extends_the_lockout_nor_the_count() -> None:
    """捶得再凶也不延长锁定期，也不把窗撑大。

    这一条与上一条合起来才是「滑动窗」而不是「惩罚阶梯」：被拒的一发若也记账，
    一个持续捶的调用方就把窗口一路推远，最终得到一个**没有终点**的自锁；
    而窗内计数会涨到远超 `max_attempts`，让 `attempts_in_window` 不再是「还差几格」的读数。
    时间轴（窗 10s、上限 2）：t=0 与 t=1 各消耗一笔，t=2..6 被拒五笔；到 t=10.5 时
    t=0 那笔刚滑出而 t=1 那笔还在 ⇒ 放行，且窗内是 2 笔（t=1 那笔 + 刚消耗这笔）。
    取 10.5 而不是 11：11 会把两笔都滑出去，那一发就只剩「放行」而没有「窗内仍是 2 笔」这半句。
    """
    limiter, clock = _limiter(max_attempts=2, window=10.0)

    assert limiter.consume(_KEY).allowed is True
    clock.advance(1.0)
    assert limiter.consume(_KEY).allowed is True
    for _ in range(5):
        clock.advance(1.0)
        assert limiter.consume(_KEY).allowed is False
    assert limiter.attempts(_KEY) == 2, "被拒的尝试把窗内计数撑大了"

    clock.advance(4.5)  # t=10.5
    verdict = limiter.consume(_KEY)
    assert verdict.allowed is True, "被拒的尝试把锁定期推远了"
    assert verdict.attempts_in_window == 2


def test_the_retry_after_counts_down_with_the_injected_clock() -> None:
    """`retry_after_seconds` 说的是**还要等多久**，不是窗有多长。

    把它写成常量（恒等于 `window_seconds`）在本文件前两发里全绿——那正是这一发存在的理由：
    调用方拿它渲染「请稍后重试」的语气与运维估算，一个不递减的数读起来像「永远等同一头」。
    时间轴（窗 30s、上限 1）：t=0 消耗一笔，t=0 被拒还差 30s，t=20 被拒只差 10s，t=30 放行。
    """
    limiter, clock = _limiter(max_attempts=1, window=30.0)

    assert limiter.consume(_KEY).allowed is True
    assert limiter.consume(_KEY).retry_after_seconds == pytest.approx(30.0)

    clock.advance(20.0)
    assert limiter.consume(_KEY).retry_after_seconds == pytest.approx(10.0)

    clock.advance(10.0)
    assert limiter.consume(_KEY).allowed is True


def test_the_window_is_sliding_not_a_fixed_bucket() -> None:
    """**滑动**窗与「每 10s 对齐清零的固定窗」在这一发上分岔。

    时间轴（窗 10s、上限 2）：t=9 与 t=10 各消耗一笔，t=11 必须**被拒**。
    t=11 就是分岔点：按 10 的整数倍对齐的固定窗在 t=10 那一刻把 `[0,10)` 桶清空，
    于是 t=11 只见 `[10,20)` 桶里 t=10 那一笔 ⇒ **放行**；滑动窗留着 t=9 与 t=10 两笔 ⇒ 拒。
    随后 t=19.5 放行，证它不是「一旦拦住就永远拦住」。

    **原句「少了 t=11 这一发，两实现在本文件其余用例上同形」被变异复验当场否证**
    （2026-12-22 任务 5）：把判定那一行的过滤换成对齐桶（只换 `recorded` 的谓词、不动交给
    `_reclaim` 的 `cutoff`，否则红因就不是「固定窗」而是「过期口径也换了」），红的是**两发**——
    本发之外还有 `test_a_denied_attempt_neither_extends_the_lockout_nor_the_count`，因为它断的
    是窗内计数，清零同样打乱它。所以本发的不可替代性只在**红的位置**：它红在 t=11 那一句并带上
    这句人名可辨的话，而另一发红在一个数值上。写下「只有这一发分得开」之前应先跑那个变异——
    与本仓「写『静默』之前必须先跑一遍那条通路」是同一条纪律。
    """
    limiter, clock = _limiter(max_attempts=2, window=10.0)

    clock.advance(9.0)
    assert limiter.consume(_KEY).allowed is True
    clock.advance(1.0)  # t=10
    assert limiter.consume(_KEY).allowed is True

    clock.advance(1.0)  # t=11：跨过对齐点，但 t=9 那一笔才 2s 大
    assert limiter.consume(_KEY).allowed is False, (
        "固定窗：t=11 放行说明它按对齐点清空而不是按笔龄滑出"
    )

    clock.advance(8.5)  # t=19.5：t=9 已滑出，只剩 t=10 一笔
    assert limiter.consume(_KEY).allowed is True


def test_attempts_reads_the_window_without_consuming_it() -> None:
    """`attempts()` 是**只读**投影：调它一次不消耗额度。

    与 `llm/breaker.py` 的 `snapshot()` 走只读视图而不走 `allow()` 是同一条纪律——观测面一旦
    会写状态，「刷新一次页面烧掉一次额度」在日志里就看不见。本仓已经有那一条的教训形状
    （格 8 那次快照读数），这一发只是把它带到这枚新件上，趁它还没有别的消费点。
    """
    limiter, _clock = _limiter(max_attempts=3)

    assert limiter.attempts(_KEY) == 0
    for expected in range(1, 4):
        assert limiter.consume(_KEY).attempts_in_window == expected
        assert limiter.attempts(_KEY) == expected

    for _ in range(10):
        assert limiter.attempts(_KEY) == 3
    assert limiter.consume(_KEY).allowed is False, "只读投影把额度吃掉了"


# ---------------------------------------------------------------------------- 键的形状


def test_two_principals_do_not_share_a_window() -> None:
    limiter, _clock = _limiter(max_attempts=2)

    assert limiter.consume("acme\x1falice").allowed is True
    assert limiter.consume("acme\x1falice").allowed is True
    assert limiter.consume("acme\x1falice").allowed is False
    assert limiter.consume("acme\x1fbob").allowed is True


def test_the_key_is_byte_exact_so_normalization_is_the_callers_job() -> None:
    """机制层**故意不做**归一化：`ALICE` 与 `alice` 在这里是两枚桶。

    这条断言钉的是射程而不是愿望。理由是两侧失效方向相反：库上的
    `utf8mb4_0900_ai_ci` 折叠大小写，所以 `services/auth/login.py` 查到的是同一个人；
    而进程内字典的键是字节精确的，若机制层自己按「看起来像」折一刀，调用方换了键形状就看不见
    （同规矩 11/12 那一族「同一句 SQL 在两根管子上两个答案」）。归一化因此住在**知道键语义的
    那一层**——`api/auth.py` 的 `_principal_key`，那里有用例把大小写、空白、重音三种写法并成一桶。
    这一发存在的价值是：有人想把 `strip().casefold()` 顺手挪进机制层时，它会红。
    """
    limiter, _clock = _limiter(max_attempts=1)

    assert limiter.consume("acme\x1falice").allowed is True
    assert limiter.consume("acme\x1fALICE").allowed is True, "机制层偷偷折叠了大小写"


def test_an_empty_key_is_tracked_like_any_other() -> None:
    """空串不特判。它不是「没带键」，而是一枚合法的桶名。

    写成 `if not key: 放行` 是本件最好写的一种坏法，而下场是「调用方一旦漏传键，限流整族
    静默失效」——与 `api/health.py` 那句「`None` 读成跳过」同族。真到那一步，空串会变成一个
    **共享**桶而不是一个旁路，症状是「所有人一起被一分钟锁定」，看得见而不会骗人。
    """
    limiter, _clock = _limiter(max_attempts=1)

    assert limiter.consume("").allowed is True
    assert limiter.consume("").allowed is False


# ---------------------------------------------------------------------------- 存储的上界


def test_the_bucket_store_is_bounded_and_eviction_fails_open() -> None:
    """桶表有上界，而**淘汰是失败开**的：被挤掉的人重新拿满额度。

    不设上界的后果不是内存爆掉而是把限流变成第二个 DoS：键由客户端控制，一枚用户名一个桶，
    捶一万个随机名字就攒下一万个桶——本来要挡的是 CPU，结果换来一份无界的键集合。
    上界一到就淘汰最旧的桶，因此一个刻意轮换用户名的攻击者**能**绕过按 principal 的限流。
    这一条被断言钉住，是要让它读起来像**范围**而不是像已经挡住了；兜那一族的不是本件
    （写在 `rules/auth-roster.md`「限流落在登录面」一节，本文件不复述）。
    """
    limiter, _clock = _limiter(max_attempts=2, max_principals=3)

    for index in range(3):
        assert limiter.consume(f"acme\x1fuser{index}").allowed is True
    assert limiter.tracked_principals() == 3

    # 第四枚键进来：桶表不涨，而最早那枚被挤掉
    assert limiter.consume("acme\x1fuser3").allowed is True
    assert limiter.tracked_principals() == 3

    # 被挤掉的人重新拿满额度（失败开），而不是被永久拦住
    assert limiter.consume("acme\x1fuser0").allowed is True


def test_expired_keys_are_reclaimed_instead_of_accumulating_forever() -> None:
    """过期键在**下一次消耗**时被回收，所以长期空闲的桶不会留在表里。

    回收不许挂在只读投影上（`attempts()` / `tracked_principals()` 不写状态），否则观测面
    又把状态改了——与上一节那条纪律同源。这里用一次真消耗触发。断言取「回收后桶表塌到
    接近空」而不是逐枚名单，免得它顺带把淘汰策略也钉死。
    """
    limiter, clock = _limiter(max_attempts=2, window=10.0, max_principals=64)

    for index in range(10):
        limiter.consume(f"acme\x1fuser{index}")
    assert limiter.tracked_principals() == 10

    clock.advance(10.1)
    assert limiter.consume("acme\x1fnewcomer").allowed is True
    assert limiter.tracked_principals() <= 2, "过期桶没被回收"


def test_the_verdict_is_a_value_object_and_the_store_is_not_exposed() -> None:
    """判定交出的是**冻结的值**，内部桶表不暴露成公开面。

    公开面只有 `policy` / `consume` / `attempts` / `tracked_principals` 四枚。写状态的那一路
    只有 `consume` 一个入口——本件的价值全在「消耗与判定是同一个动作」：分成两枚就有人只调
    前者（只记不拦）或只调后者（只拦不记），两种在日志里都表现正常，而都等于没限流。
    这一发同时是**公开面的清单闸**：日后想加 `reset()` 之类的旁路，它会逼作者先回答
    「这条通路在生产里有谁调」（格 10 那笔 `allow()` 零调用点的账学的）。
    """
    limiter, _clock = _limiter()

    public = {name for name in dir(limiter) if not name.startswith("_")}
    assert public == {"attempts", "consume", "policy", "tracked_principals"}, sorted(public)

    verdict = limiter.consume(_KEY)
    with pytest.raises(_frozen_instance_error()):
        verdict.allowed = False  # type: ignore[misc]


def _frozen_instance_error() -> type[Exception]:
    """冻结 dataclass 改字段抛的那枚异常（`AttributeError` 的子类，按名字取以免写死版本）。"""
    import dataclasses

    return dataclasses.FrozenInstanceError


# ---------------------------------------------------------------------------- 并发


def test_concurrent_attempts_cannot_overshoot_the_cap() -> None:
    """二十四根线程同时打同一枚键，放行的总数**恰好**是上限 10。

    这一族不是纸面担忧：`create_app` 挂的是进程级把手，而 HTTP 线程池并发调它（格 10 把熔断器
    接进 HTTP 时量到的正是「并发调用方」这个触发条件）。`check → record` 若分两步且不原子，
    多发请求可以同时看见「窗内还剩一格」，实际放进 `max_attempts + k` 发——
    **限流自己的失效形状是放行过多而零报错**，与它要挡的那一族同形（规矩 10）。
    断言取「恰好等于」而不是「小于等于」：小于上限说明有格子被吞了，那是另一个 bug。
    """
    limiter, _clock = _limiter(max_attempts=10, window=600.0)

    granted: list[bool] = []
    lock = threading.Lock()

    def _hammer() -> None:
        allowed = limiter.consume(_KEY).allowed
        with lock:
            granted.append(allowed)

    threads = [threading.Thread(target=_hammer) for _ in range(24)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(granted) == 24
    assert sum(1 for ok in granted if ok) == 10
