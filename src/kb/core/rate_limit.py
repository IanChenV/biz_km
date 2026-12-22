"""进程内的滑动窗限流：给「一发请求要付多少 CPU」装一枚上界。

为什么住在 `core/` 而**不是** `llm/`（2026-12-22 P8 第三轮 任务 5）：本件管的是**别人打我们**
的速率，而 `llm/` 那一族管的是**我们打上游**失败之后怎么办。两族的名字会撞车——
`FailureKind.RATE_LIMITED` 的 value 与 `errors.RateLimitedError.code` 是同一枚串
`"rate_limited"`，说的却是相反的两件事。把它们接在一起的下场不是报错，而是「入站限流被接到
出站失败治理的分派表上」，两半各自都变得读不出（`CLAUDE.md` 规矩 6：失败控制只有一个入口）。
本模块因此不认识 `llm/`，也不认识 `Settings` 之外的任何装配。

为什么是**进程内**而不是共享存储：Redis 在本网上是被删掉的那一枚组件（见
`CLAUDE.md` 现状段与本仓的依赖表），为一个登录端点引入外部依赖等于把「限流」换成
「多一个必须活着的服务」——而它挂掉时该不该放行本身又是一格裁决。所以本件的准确性上限就是
单进程：多副本部署上 n 枚副本就是 n 倍额度，重启清空所有窗。**这是射程不是缺陷**，
兜住那一段的是部署面（不得直接暴露公网），写在 `docs/api.md` 的身份章节。

状态是刻意可变的，与 `llm/breaker.py` 同一句免责：滑动窗的本质就是一段共享的时间记忆，
不可变约束用在领域值对象上，用在这里只会把每次判定变成一次全表拷贝。对外只交出判定值，
内部桶表不外露。三条形状在文件里各自有名字，别在调用方重新发明：

1. **消耗与判定是同一个动作**（只有 `consume` 写状态）。分成 `allow()` + `record()` 就会有人
   只调其一，而「只记不拦」与「只拦不记」在日志里都表现正常——`llm/breaker.py:allow()`
   在生产里零调用点那一笔账学的正是这个形状。
2. **被拒的一发不记账**：否则持续捶的调用方把窗口一路推远，限流就成了一个没有终点的自锁。
3. **键是不透明串、按字节判定**：归一化住在知道键语义的那一层（`api/auth.py:_principal_key`）。
   本件若自己 `casefold()`，就与库上 `utf8mb4_0900_ai_ci` 的折叠行为**恰好同名不同实现**
   （规矩 11/12 那一族「同一件事在两根管子上两个答案」），换键形状的调用方会静默失去保护。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from .config import Settings


@dataclass(frozen=True, slots=True)
class RateLimitPolicy:
    """一扇窗的形状：多长、容几笔、最多记几个人的账。"""

    window_seconds: float = 60.0
    max_attempts: int = 10
    max_principals: int = 2048

    def __post_init__(self) -> None:
        # 三档都不许「配成 0 = 关掉」：那种配错在响应上读起来像一切正常，
        # 而它是唯一一种能让限流静默消失的路径（规矩 23：矛盾的值在构造期拒）。
        if self.window_seconds <= 0:
            raise ValueError(f"window_seconds 必须为正数：{self.window_seconds}")
        if self.max_attempts < 1:
            raise ValueError(f"max_attempts 至少为 1，0 会把每个调用方都拦死：{self.max_attempts}")
        if self.max_principals < 1:
            raise ValueError(
                "max_principals 至少为 1，0 会让桶表刚写就淘汰（等于没有限流）："
                f"{self.max_principals}"
            )


@dataclass(frozen=True, slots=True)
class RateLimitVerdict:
    """一次消耗的判定。**调用方只能拿到这个**，拿不到桶。

    `retry_after_seconds` 只在 `allowed is False` 时有意义（放行时为 `0.0`）：它是
    「最早那一笔还要多久滑出窗」，因此随时间递减。今天它只进结构化日志，不进响应体
    （理由写在 `api/auth.py` 模块头第六条）。
    """

    allowed: bool
    attempts_in_window: int
    retry_after_seconds: float


class SlidingWindowLimiter:
    """按不透明键计数的滑动窗。非分布式：每个进程各自判定。

    内存上界是 `max_principals` 乘 `max_attempts`，而**不是**流量：键由客户端可控的写法派生，
    不设上界时「捶一万个随机用户名」会攒下一万个桶——那等于用限流本身做出第二个 DoS。
    代价点名：上界一到就淘汰最久没出现的桶，所以刻意轮换用户名的攻击者**能**绕过按 principal
    的限流；那一族由请求体上界与部署面兜，不由本件兜。
    """

    def __init__(
        self,
        policy: RateLimitPolicy | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._policy = policy or RateLimitPolicy()
        self._clock = clock or time.monotonic
        self._hits: dict[str, tuple[float, ...]] = {}
        self._lock = threading.Lock()

    @property
    def policy(self) -> RateLimitPolicy:
        return self._policy

    def consume(self, key: str) -> RateLimitVerdict:
        """记一笔并判定。**空串是一枚合法的桶名**（不特判，见模块头那条纪律）。

        锁内做完整件事：判定与写入必须原子，否则并发请求同时看到「窗内还剩一格」，
        实际放进 `max_attempts + k` 发——限流失效的形状是放行过多而零报错，
        与它要挡的那一族同形（2026-12-22 现量：本方法在 `create_app` 之后就是并发的）。
        锁内不回调外部代码，因此不会自锁，也不会把调用方的异常带进临界区。

        每发都全表扫一遍过期键，而不是「只在超上界时扫」：这让「长期没人来的桶会不会留在表里」
        不依赖触发条件，代价是 O(active keys) 的一次扫描——上界 `max_principals`，
        量级几十微秒，相对它挡在后面那 0.074s 的 scrypt 可以忽略。
        """
        policy = self._policy
        with self._lock:
            now = self._clock()
            cutoff = now - policy.window_seconds
            recorded = tuple(at for at in self._hits.get(key, ()) if at > cutoff)

            if len(recorded) >= policy.max_attempts:
                # 被拒不记账：只把滑出去的笔收掉，锁定期从**已消耗的那几笔**算起
                self._write(key, recorded)
                retry_after = policy.window_seconds - (now - recorded[0])
                return RateLimitVerdict(
                    allowed=False,
                    attempts_in_window=len(recorded),
                    retry_after_seconds=max(round(retry_after, 3), 0.0),
                )

            self._write(key, (*recorded, now))
            self._reclaim(cutoff)
            return RateLimitVerdict(
                allowed=True,
                attempts_in_window=len(recorded) + 1,
                retry_after_seconds=0.0,
            )

    def attempts(self, key: str) -> int:
        """只读投影：本进程此刻窗内已消耗几笔。**不消耗额度**。

        与 `llm/breaker.py:snapshot()` 走 `_view` 而不走 `allow()` 是同一条纪律——观测面一旦
        会写状态，「看一次就烧一格」在日志里完全看不见。本方法也不做回收：回收是写，
        挂在只读通路上就把上一条又犯回来了。
        """
        cutoff = self._clock() - self._policy.window_seconds
        with self._lock:
            return sum(1 for at in self._hits.get(key, ()) if at > cutoff)

    def tracked_principals(self) -> int:
        """当前有账可查的键数（含窗内为 0 的，回收之后才塌下去）。"""
        with self._lock:
            return len(self._hits)

    def _write(self, key: str, hits: tuple[float, ...]) -> None:
        """不可变更新那一枚桶：写新 tuple，不改旧对象。

        清空那一支**今天没有生产者**：两个调用点都在 `max_attempts >= 1` 之后（被拒那支的
        `recorded` 至少满额，放行那支还追加了 `now`），所以它是防守支而不是漏测的路径——
        覆盖率里那一格 miss 要读成「无生产者的防守支」（同 `docs/progress/p8-round3.md` 格 10
        那一族），不许读成「该补一发」，
        也不许与「有面无人读」那类债并成一格。
        """
        if hits:
            self._hits[key] = hits
        else:
            self._hits.pop(key, None)

    def _reclaim(self, cutoff: float) -> None:
        """先清过期，再按「最久没出现」淘汰到上界以内。

        两步都是**失败开**：被清掉的键重新拿满额度。选失败开而不是失败闭，是因为本件挡的是
        CPU 而不是访问控制——把合法用户永久锁在门外比让攻击者多打几发的代价更高
        （与 `api/health.py` 那句「None 不许读成跳过」不冲突：那一句说的是观测字段，
        这里说的是防御性折让）。
        """
        for key in [key for key, hits in self._hits.items() if hits[-1] <= cutoff]:
            self._hits.pop(key, None)
        while len(self._hits) > self._policy.max_principals:
            oldest = min(self._hits.items(), key=lambda item: item[1][-1])[0]
            self._hits.pop(oldest, None)


def rate_limit_policy_from_settings(settings: Settings) -> RateLimitPolicy:
    """把三枚 `LOGIN_RATE_*` 翻成策略。与 `llm/wiring.py:breaker_policy_from_settings` 同形。

    **不清洗、不兜底**：越界与自相矛盾的值由 `Settings` 的 `Field` 界挡（规矩 23），
    构造期由 `RateLimitPolicy.__post_init__` 再挡一次。这里若加一句 `or RateLimitPolicy()`，
    配置面的一处写错就会变成「限流静默回到默认档」，而那正是本件唯一不能有的失效形状。
    """
    return RateLimitPolicy(
        window_seconds=settings.login_rate_window_seconds,
        max_attempts=settings.login_rate_max_attempts,
        max_principals=settings.login_rate_max_principals,
    )


__all__ = ["RateLimitPolicy", "RateLimitVerdict", "SlidingWindowLimiter"]
