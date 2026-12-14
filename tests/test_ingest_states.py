"""迁移表按**字面值**钉住：`states.py:77` 那句「改表必然红一次」在这里执行。

为什么断字面值而不是断行为：这张表的每一条边都有「为什么有」或「为什么没有」的理由
（`INDEXING` 一值两用、`STALE → STALE` 刻意缺席、`SETTLE` 不含 `READY`），而行为断言
只说「现在能过」。加一条边若只写行为用例，很容易写出「断 permit 集合非空」这类恒绿的
东西——真正的事故是把一条不存在的边悄悄加回去（例如给 INDEX 补 `(STALE, STALE)`，
让「降错了对象」在表里合法），那只有逐边比对才看得见。

三条会被人改错的形状各有独立用例，别合并：
自环（每跳入口含自己出口）、`INDEX` 无 `(STALE, STALE)`、`SETTLE` 不碰 `READY / STALE`。
"""

from __future__ import annotations

import pytest

from kb.core.errors import AppError
from kb.db.models.enums import VersionStatus
from kb.services.ingest.states import (
    TRANSITIONS,
    Edge,
    StateConflictError,
    StatusWriter,
    _accepted,
    authorize,
    entry_states,
    exit_states,
    require_entry,
)

PEND = VersionStatus.PENDING
PARSE = VersionStatus.PARSING
IDX = VersionStatus.INDEXING
READY = VersionStatus.READY
FAIL = VersionStatus.FAILED
STALE = VersionStatus.STALE

#: 唯一一次「这张表长什么样」的人读声明。失败时**不要**把断言改成实际值就交差——
#: 回到 `states.py` 里那几段注释去问这条边为什么动过。
_EXPECTED_EDGES: dict[StatusWriter, frozenset[Edge]] = {
    StatusWriter.INTAKE: frozenset({(None, PARSE)}),
    StatusWriter.PARSE: frozenset({(PEND, PARSE), (PARSE, PARSE), (FAIL, PARSE)}),
    StatusWriter.CHUNK: frozenset({(PARSE, IDX), (IDX, IDX), (FAIL, IDX)}),
    StatusWriter.EMBED: frozenset({(IDX, READY), (READY, READY), (FAIL, READY)}),
    StatusWriter.INDEX: frozenset({(READY, READY), (STALE, READY), (READY, STALE)}),
    StatusWriter.SETTLE: frozenset({(PARSE, FAIL), (IDX, FAIL)}),
}

#: 写者名是后台与日志里的读法维度，与 `StatusWriter` 的成员一一对应。
#: `INTAKE` 与 `SETTLE` 都不在 `JobKind` 里——它们是这张表最容易被漏掉的两个写者。
_EXPECTED_WRITERS: tuple[str, ...] = ("intake", "parse", "chunk", "embed", "index", "settle")


def test_the_writer_list_is_pinned_in_order() -> None:
    assert tuple(writer.value for writer in StatusWriter) == _EXPECTED_WRITERS


def test_the_status_values_the_table_is_written_in_are_pinned() -> None:
    """表里写的是枚举成员，列里存的是它的 value。改名可以，改 value 要显式。

    `PENDING` 留在值里而不是任何一跳的出口是刻意的（列默认值 + `eval_seed` / 手工导入路径的
    形状），所以这一栏也把它算进来，别「顺手删掉没人写的那一档」。
    """
    assert tuple(status.value for status in VersionStatus) == (
        "pending",
        "parsing",
        "indexing",
        "ready",
        "failed",
        "stale",
    )


def test_every_writer_has_a_row_in_the_table() -> None:
    """漏一行不是「少一个功能」，是首次消费它时 `KeyError`（500）。

    枚举加成员而忘加边是一个完全合法的 diff，`_EXPECTED_EDGES` 的键集合恰好也盖住了它——
    这条断言把它和「表里多了一个没声明的写者」一起挡掉。
    """
    assert set(TRANSITIONS) == set(StatusWriter)
    assert set(_EXPECTED_EDGES) == set(StatusWriter)


@pytest.mark.parametrize("writer", list(StatusWriter))
def test_each_writer_holds_exactly_its_declared_edges(writer: StatusWriter) -> None:
    assert TRANSITIONS[writer] == _EXPECTED_EDGES[writer]


def test_the_table_refuses_writes() -> None:
    """`MappingProxyType` 是承重的：任何一处 `TRANSITIONS[x] = ...` 当场 TypeError。

    少了它，「运行时补一条边」在测试里能过、在常驻 worker 里跨 job 生效，而那张表声称自己是
    唯一声明处。
    """
    with pytest.raises(TypeError):
        TRANSITIONS[StatusWriter.INTAKE] = frozenset()  # type: ignore[index]


@pytest.mark.parametrize(
    ("writer", "exit"),
    [
        (StatusWriter.PARSE, PARSE),
        (StatusWriter.CHUNK, IDX),
        (StatusWriter.EMBED, READY),
        # INDEX 的两个出口都在入口集里：回滚到旧版走 STALE → READY，重复放行走 READY → READY
        (StatusWriter.INDEX, READY),
        (StatusWriter.INDEX, STALE),
    ],
)
def test_a_hop_can_be_replayed_from_its_own_exit_state(
    writer: StatusWriter, exit: VersionStatus
) -> None:
    """口径 1（自环）：租约超时后重领同一条 job，上一跳可能已经把状态推到出口。

    入口只认前驱档的后果不是报错而是**永久** 409——一直到烧尽 `max_attempts`，
    后台读到的是「文档卡在 INDEXING 不动」，与「worker 没跑」不可区分。
    `require_entry` 不抛就是这条形状的全部断言。
    """
    require_entry(writer, exit)


def test_intake_has_no_entry_state_because_it_creates_the_row() -> None:
    """`entry_states(INTAKE)` 是空集，且 `require_entry(INTAKE, …)` 恒 409。

    受理这一跳的「当前档」是 `None`（行还不存在），而 `require_entry` 的签名不收 `None`——
    它挡的是数据形状，建行那条边只由 `authorize` 说话。这不是缺口：把它「修成」允许任一档，
    等于让受理可以覆写一个已存在的版本行。
    """
    assert entry_states(StatusWriter.INTAKE) == frozenset()
    for current in VersionStatus:
        with pytest.raises(StateConflictError):
            require_entry(StatusWriter.INTAKE, current)


def test_settle_never_fails_a_version_that_already_finished_its_work() -> None:
    """口径 3：`READY / STALE` 不在 SETTLE 的入口集里。

    到了 `READY` 说明内容已经算好，失败的是**激活**那一跳；把版本写成 FAILED 会让一份好版本
    在后台显示成坏的。⑤ 的 `mark_version_failed` 因此要按谓词更新而不是先读后判。
    """
    assert entry_states(StatusWriter.SETTLE) == frozenset({PARSE, IDX})
    assert exit_states(StatusWriter.SETTLE) == frozenset({FAIL})
    for current in (READY, STALE, PEND):
        with pytest.raises(StateConflictError):
            require_entry(StatusWriter.SETTLE, current)


def test_the_index_downgrade_edge_is_one_way_only() -> None:
    """刻意没有 `(STALE, STALE)`：降一个已经 STALE 的版本不是会发生的事。

    留这条边等于让「降错了对象」在表里合法，而它的表现是一次静默的无操作。
    """
    assert (STALE, STALE) not in TRANSITIONS[StatusWriter.INDEX]
    with pytest.raises(ValueError, match="表外迁移"):
        authorize(StatusWriter.INDEX, STALE, STALE)


@pytest.mark.parametrize("writer", list(StatusWriter))
def test_entry_and_exit_are_derived_from_the_same_edges(writer: StatusWriter) -> None:
    """两个派生视图必须与表一致：它们是各处判读的唯一出口，不是第二份真值。

    `entry_states` 排除 `None` 是它的全部「特判」——`exit_states` 一条都不排除，
    因为目标档恒非空（`(None, …)` 是这一条边的**起点**形状）。
    """
    edges = TRANSITIONS[writer]
    assert entry_states(writer) == frozenset(c for c, _ in edges if c is not None)
    assert exit_states(writer) == frozenset(t for _, t in edges)
    assert None not in entry_states(writer)


def test_a_settled_version_cannot_be_carry_back_into_chunking() -> None:
    """`exit_states(EMBED)` 与 `entry_states(CHUNK)` **不相交**：READY 的版本重放一次 CHUNK 走不到。

    这条集合等式不是趣味题，它是 `tests/test_ingest_hop_race_mysql.py` 最后一格（CHUNK (c)：翻
    可见性与排 EMBED 同批落库）的前置，那条要说白的正是「**这一族窗口今天没有生产入口**」：
    EMBED 结算只翻 `chunk.is_active`、不推档位（`services/indexing/vectorize.py` 口径 6），
    所以「块已整版放行 → 有人重放 CHUNK 把可见性收回」这条路在迁移表上是断的。真库那一格因此只能
    手搓 `indexing` + `is_active=True` 的形状，而**它手搓的形状在表里合法**——就是这条断言的反面：
    READY 那一档不合法。两件事分开写，才不会有人把真库那格读成「生产里会发生」。

    放在默认门禁里而不是那条 skip 之后：它是口径，不是读数（口径要一直在，读数按档付前置）。
    """
    assert exit_states(StatusWriter.EMBED) == frozenset({READY})
    assert entry_states(StatusWriter.CHUNK) == frozenset({PARSE, IDX, FAIL})
    assert not exit_states(StatusWriter.EMBED) & entry_states(StatusWriter.CHUNK)
    with pytest.raises(StateConflictError):
        require_entry(StatusWriter.CHUNK, READY)


# ---------------------------------------------------------------------------
# require_entry：数据形状的闸（409）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("writer", list(StatusWriter))
def test_require_entry_accepts_every_declared_origin(writer: StatusWriter) -> None:
    for current in entry_states(writer):
        require_entry(writer, current)


def test_require_entry_names_the_writer_the_state_and_the_alternatives() -> None:
    """报错要能让运维直接判断「这一版停在哪、本该由谁推进」，所以三条都在文本里。

    只说「状态冲突」的 409 会把人支去重跑 worker，而真原因往往是上一跳根本没排进去。
    """
    with pytest.raises(StateConflictError) as excinfo:
        require_entry(StatusWriter.CHUNK, READY)

    error = excinfo.value
    assert error.http_status == 409
    assert error.code == "state_conflict"
    message = str(error)
    assert "chunk" in message
    assert "ready" in message
    assert "（可接受：" in message
    for state in ("parsing", "indexing", "failed"):
        assert state in message


def test_require_entry_detail_carries_the_three_coordinates() -> None:
    """`detail` 只进日志（`core/errors.py`），所以它可以比 message 更机械：三个键都在。

    少 `accepted` 的话，日志里那一条 409 要回到源码才知道允许什么——而报错的这一刻
    读日志的人手上只有这一行。
    """
    with pytest.raises(StateConflictError) as excinfo:
        require_entry(StatusWriter.EMBED, PARSE)

    detail = excinfo.value.detail
    assert detail is not None
    assert detail["writer"] == "embed"
    assert detail["current"] == "parsing"
    assert detail["accepted"] == ("failed", "indexing", "ready")


def test_the_accepted_list_is_sorted_not_set_ordered() -> None:
    """排序是承重的，不是装饰：`frozenset` 的遍历序随进程哈希漂。

    不排的话同一份坏数据两次跑打出两条不同的日志行，grep 与告警聚类分不出是同一件事。
    断的是 `_accepted` **自己的输出**——把它重新 sort 一遍再跟它比是恒真，什么也不钉。
    两格字面顺序是这条的第二半：`parsing` 与 `pending` 谁在前取决于实现，只有字面值说得清。
    """
    for writer in StatusWriter:
        accepted = _accepted(writer)
        assert isinstance(accepted, tuple)
        assert list(accepted) == sorted(accepted)
        assert len(set(accepted)) == len(accepted)

    assert _accepted(StatusWriter.PARSE) == ("failed", "parsing", "pending")
    assert _accepted(StatusWriter.EMBED) == ("failed", "indexing", "ready")
    assert _accepted(StatusWriter.INTAKE) == ()


# ---------------------------------------------------------------------------
# authorize：代码形状的闸（裸 ValueError → 500）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("writer", list(StatusWriter))
def test_authorize_passes_every_declared_edge(writer: StatusWriter) -> None:
    for current, target in TRANSITIONS[writer]:
        authorize(writer, current, target)


def test_authorize_rejects_an_edge_that_only_the_previous_hop_owns() -> None:
    """`PENDING → INDEXING`：中间没有 PARSE，两个写者各自都不拥有这条边。

    这条断的是「表外」而不是「跳档」——本模块不判跳档，只判这条边有没有人声明过。
    """
    with pytest.raises(ValueError, match="表外迁移"):
        authorize(StatusWriter.CHUNK, PEND, IDX)


def test_the_off_table_shape_is_a_bare_value_error_not_an_app_error() -> None:
    """表外迁移是**我方 bug**，必须是 500 而不是 409。

    合成一个 409 会让「handler 写错了状态」在后台读成「文档状态冲突」——前者要改代码，
    后者要查上一跳，把人支到错的一侧的代价是故障时间。
    """
    with pytest.raises(ValueError) as excinfo:
        authorize(StatusWriter.EMBED, STALE, READY)

    assert not isinstance(excinfo.value, AppError)
    message = str(excinfo.value)
    assert "embed" in message
    assert "ready" in message
    assert "当前 stale" in message


def test_the_message_quotes_the_permitted_targets_of_that_writer_only() -> None:
    """许可清单取的是**这个写者**的出口，不是全枚举：否则它就是「哪档都存在」的噪声。

    判据取「许可：」之后的那一段而不是「某串不在文本里」——目标档本身也出现在前半句里
    （「无权把版本状态写成 indexing」），用整句做负断言会把自己钉死成永远红。
    """
    with pytest.raises(ValueError) as excinfo:
        authorize(StatusWriter.INTAKE, PEND, IDX)

    permitted = str(excinfo.value).split("许可：", 1)[1]
    assert permitted.rstrip("）").rstrip() == "parsing"


def test_authorize_names_a_missing_row_as_none_not_as_an_empty_string() -> None:
    """`current is None` 在文本里必须写成 `None`。

    写成空串就与「库里那一列是空串」（一种真实的脏值）同形，而两者的修复动作相反。
    """
    with pytest.raises(ValueError, match="当前 None"):
        authorize(StatusWriter.INTAKE, None, READY)


# ---------------------------------------------------------------------------
# 入参收窄：StrEnum 成员与同值裸串都收，认不出的当场 ValueError
# ---------------------------------------------------------------------------


def test_a_bare_string_writer_resolves_to_the_same_row_as_the_member() -> None:
    """`StrEnum` 的成员与裸串哈希相同，所以 `TRANSITIONS["parse"]` 本来就命中。

    收窄的意义不是「能不能命中」而是「拼错时报什么」：不收窄就是一个 `KeyError`
    （`services/acl` 的 `AclTrigger` 那条老教训），而报错里看不出这是调用方写坏了。
    """
    assert entry_states("chunk") == entry_states(StatusWriter.CHUNK)  # type: ignore[arg-type]
    require_entry("embed", IDX)  # type: ignore[arg-type]
    authorize("parse", PEND, PARSE)  # type: ignore[arg-type]


def test_an_unknown_writer_name_says_what_it_expected() -> None:
    with pytest.raises(ValueError, match="writer 必须是 StatusWriter 或其 value") as excinfo:
        entry_states("pars")  # type: ignore[arg-type]

    assert "'pars'" in str(excinfo.value)


def test_an_unknown_state_value_says_which_argument_it_is() -> None:
    """`current` 与 `target` 共用 `_require_status`，报错要点名**是哪一个**。

    只说「不是 VersionStatus」时，调用方得自己数参数才能定位是哪一侧写坏。
    """
    with pytest.raises(ValueError, match="current 必须是 VersionStatus 或其 value") as excinfo:
        require_entry(StatusWriter.PARSE, "chunking")  # type: ignore[arg-type]

    assert "'chunking'" in str(excinfo.value)

    with pytest.raises(ValueError, match="target 必须是 VersionStatus 或其 value"):
        authorize(StatusWriter.PARSE, None, "chunking")  # type: ignore[arg-type]


def test_the_absent_chunking_status_is_not_smuggled_in_as_a_string() -> None:
    """`CHUNKING` 这一档不存在（枚举里没有），但它会在讨论里被写出来。

    挡它的形状只有一条：任何入口都认不了它。这条不是文档断言——把它建成枚举成员是一次显式动作，
    而那需要连带改这张表的六个写者，`test_the_status_values_...` 会先炸。
    """
    assert not hasattr(VersionStatus, "CHUNKING")
    with pytest.raises(ValueError):
        require_entry(StatusWriter.CHUNK, "chunking")  # type: ignore[arg-type]
