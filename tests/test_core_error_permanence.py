"""`AppError.is_permanent` 这一维到底挂在哪些类上。

存在理由：`workers/settle.py:abandon` 的唯一输入就是这个标记，而标记的**判据是成因**（重跑同一行
同一份输入是否必然得到同一结果），不是 `http_status`。这两件事今天有几处恰好重合，于是很容易有人
在新加错误类时顺手写 `if exc.http_status == 409: 判死`——那条捷径会把 `LeaseLostError` 这类
「竞争，退避重跑正是解法」也判死，把可自愈的抖动变成人工工单（`core/errors.py` 基类 docstring）。
所以这里不逐个问「为什么」，直接钉**闭合集合**：永久族恰好是下面 `_PERMANENT_BY_NAME` 那一份，
多一条少一条都红。集合的成员数刻意**不写进这句话**——它此前写成「恰好这 8 条」，而那时名单已经 9 条
（第 10 条是 2026-12-13 落的，第 11 条 2026-12-14 步 AC 落的），注释先于名单漂移这件事本身就是
「为什么要钉集合而不是钉数量」的现场。
名单逐条的理由住在它自己那一行的注释里，不在这里。

覆盖范围靠 `pkgutil.walk_packages` 全量导入撑开，而不是手工引几个模块：手工清单会让「新写了
一个错误类但没加进这个测试」变成静默通过，而这条用例唯一要防的恰恰就是这个。
"""

from __future__ import annotations

import importlib
import pkgutil
from typing import Any

import pytest

import kb
from kb.core.errors import AppError, PermanentFailureError, UnauthorizedError

#: 永久族的完整名单。**逐条都是有名字的**：新增成员要同时改这里，等于逼作者在门禁上留一句
#: 「为什么重跑不会改变结果」。刻意写类名而不是模块.类的路径——路径会随重构漂移，类名不会。
_PERMANENT_BY_NAME = frozenset(
    {
        # 解析层：输入是「对象字节 + 解析器版本」，两者对一次作业都是快照，故整族永久
        "UnsupportedFormatError",
        "ParseTooLargeError",
        "EmptyParseError",
        "DecodeFailedError",
        "ParseFailedError",
        "IrUnreadableError",
        # 入库层：计划由 IR + 配置快照确定性算出，同一行重跑必然撞同一道红线
        "ChunkUnstorableError",
        "ChunkNothingToIndexError",
        "ChunkNotIndexableError",
        # 激活层：占着现役位的是**别的版本写的行**，退避不改变任何事实。与同为 409 的
        # `StateConflictError` 分列两侧（见 `_MUST_STAY_RETRYABLE` 那条注释）
        "ActiveVersionConflictError",
        # 作业链入口：`document.deleted_at` 是一块**已提交的墓碑**，退避不会让删除自己撤销。
        # 与同一层的 `JobStateError` / `LeaseLostError` 分列两侧——那两条说的是「对面还没提交完」，
        # 这一条说的是「这一条不该再跑」。判反的代价（白烧一整版 embedding 然后落 `failed`）
        # 写在 `kb.workers.errors` 那条类的 docstring 里
        "JobDocumentDeletedError",
    }
)

#: 显式钉「不许永久」的一侧。与上面的白名单不是一件事：白名单已经排除了它们，但那条红话说的是
#: 「名单变了」，这里说的是「这几类**就是**不该进去」。运维读到红的措辞决定他去做什么。
_MUST_STAY_RETRYABLE = (
    "JobStateError",  # 409 行状态不对——多半是并发结算还没提交完
    "LeaseLostError",  # 409 租约易主——重跑（换一个持有者）正是解法
    "StateConflictError",  # 409 版本行状态与前提对不上
    "VectorWriteStateError",  # 409 两侧读出不一致，与 ChunkNotIndexableError 同为 409 而处置相反
    "ChunkWriteStateError",  # 409 同上
    "UpstreamError",  # 502 上游抖动，重试是整个 `llm/policy.py` 的前提
    "RateLimitedError",  # 429 退避重跑是唯一的正解
    "ObjectNotFoundError",  # 404 上传与消费之间有窗口，对象可能刚落桶
    "RawIntegrityError",  # 摘要不符要先拆类才能判：不拆就会与「对象不存在」互相顶替（规矩 10）
    "IrIntegrityError",  # 同上
    "CollectionDriftError",  # 索引漂移是可修复状态，不是内容非法
    "ConflictError",  # 409 基类挂永久标记会让**所有** 409 一起判死，代价最大的一个顺手改
)


def _all_error_classes() -> dict[str, Any]:
    """导入 `kb` 下全部模块后，收集 `AppError` 的递归子类。

    先全量导入是**必须的**：`__subclasses__()` 只看得见已被导入的类，少导一个模块就等于把那一族
    从门禁里静默摘掉。155 个模块全部无副作用可导入（2026-12-12 实测），所以不必维护例外清单。
    """
    for module in pkgutil.walk_packages(kb.__path__, "kb."):
        importlib.import_module(module.name)

    found: dict[str, Any] = {}
    stack = [AppError]
    while stack:
        cls = stack.pop()
        for sub in cls.__subclasses__():
            if sub.__name__ not in found:
                found[sub.__name__] = sub
                stack.append(sub)
    return found


def test_the_permanent_family_is_exactly_the_declared_membership() -> None:
    """永久标记的集合闭合：不许多、不许少、不许改名后悄悄换一族。"""
    permanent = {
        name
        for name, cls in _all_error_classes().items()
        if cls is not PermanentFailureError and cls.is_permanent
    }

    assert permanent == set(_PERMANENT_BY_NAME)


@pytest.mark.parametrize("name", sorted(_MUST_STAY_RETRYABLE))
def test_status_and_upstream_family_errors_are_not_permanent(name: str) -> None:
    """逐类点名「不许判死」。这些类的共同点是**重跑有可能改变结果**：租约、并发、上游健康。"""
    cls = _all_error_classes()[name]

    assert issubclass(cls, AppError)
    assert not cls.is_permanent


def test_the_marker_is_declared_by_family_and_not_inferred_from_status() -> None:
    """反证「按状态码划永久」这个捷径：同一个 `http_status` 两侧都有，判据只能挂在类上。

    409 有 `ChunkNotIndexableError`（永久）与 `VectorWriteStateError`（可重试）；422 有
    `EmptyParseError`（永久）与 `ValidationError`（可重试）。任一侧漏掉，这句话就成立不了。
    """
    classes = _all_error_classes()
    by_status: dict[int, set[str]] = {}
    for name, cls in classes.items():
        by_status.setdefault(cls.http_status, set()).add(name)

    permanent_409 = by_status[409] & set(_PERMANENT_BY_NAME)
    retryable_409 = by_status[409] - set(_PERMANENT_BY_NAME)
    assert permanent_409 and retryable_409

    permanent_422 = by_status[422] & set(_PERMANENT_BY_NAME)
    retryable_422 = by_status[422] - set(_PERMANENT_BY_NAME)
    assert permanent_422 and retryable_422


def test_no_permanent_error_carries_a_server_side_status() -> None:
    """永久族只允许 4xx：5xx 的语义就是「我方/上游此刻不行」，那天然可重试。

    这条不是装饰——`UpstreamError` 与 `RateLimitedError` 的 subclasses 里已经有 `ModelCallError`
    这样的中间类，将来若有人让某个 502 类挂上永久标记，白名单用例只会说「名单多了名字」，
    这里说的是「你让一个 502 判死了」。
    """
    for name, cls in _all_error_classes().items():
        if cls.is_permanent and cls is not PermanentFailureError:
            assert cls.http_status < 500, name


#: 步 B' 自建登录落的四枚 401。它们与 `_MUST_STAY_RETRYABLE` 的**判据不同**：那一族说的是
#: 「重跑有可能改变结果」，这一族说的是「判死这一维根本没有读者」——登录与登出都不产生作业，
#: `workers/settle.py:abandon` 永远看不到它们。所以这里钉的不是重试有没有用，
#: 而是「不许有人日后顺手给它们挂上永久标记」。真挂上的话上面那条闭合集合用例也会红，
#: 但红话说的是「名单变了」——这里这句说的是「你往 worker 的判死名单里塞了一个没人消费的码」。
#: 第四枚 `AccountStoppedError` 在这一维与其余三枚完全同侧（它比 `invalid_credentials`
#: 多出来的只有「换一句话」），所以它进同一族而不单列。
_AUTH_FAMILY_NAMES = (
    "CsrfCheckFailedError",
    "InvalidCredentialsError",
    "SessionExpiredError",
    "AccountStoppedError",
)


@pytest.mark.parametrize("name", _AUTH_FAMILY_NAMES)
def test_the_auth_family_is_unauthorized_and_never_permanent(name: str) -> None:
    """四枚登录码：401、非永久、且都挂在 `UnauthorizedError` 之下。

    第三件事是接缝那一半的契约：`api/identity.py` 与端点 catch 的是**基类**
    `UnauthorizedError`。若哪一枚改成平级继承 `AppError`，它的状态码仍然对、message 仍然出得来、
    信封仍然合法，只有 `except UnauthorizedError` 的分支（含将来的审计归组与告警聚合）
    会**静默漏掉它**。红要落在这里，而不是等某天日志少一类。
    """
    cls = _all_error_classes()[name]

    assert issubclass(cls, UnauthorizedError), name
    assert cls.http_status == 401, name
    assert not cls.is_permanent, name


def test_permanent_subclasses_are_still_mapped_by_the_http_layer() -> None:
    """永久标记只给 worker 读，不许改变 HTTP 侧的形状：仍是 `AppError`，仍有 code。

    `PermanentFailureError` 若被写成不继承 `AppError`，`register_error_handlers` 会漏掉它——
    解析层那些错误就从 415/413/422 退化成 500，而 `POST /v1/documents` 同步段就在抛它们。
    """
    assert issubclass(PermanentFailureError, AppError)
    assert PermanentFailureError.is_permanent
    assert not AppError.is_permanent
    for name in sorted(_PERMANENT_BY_NAME):
        cls = _all_error_classes()[name]
        assert issubclass(cls, PermanentFailureError), name
        assert cls.code not in {"", "app_error"}, name
