"""对账内核（清单 15）：四类漂移逐一手点 + 三态的边界。

内核是纯函数，所以这里的 Arrange 全是手递的值对象——不起容器、不连库。每条正例旁边
配一条同用例内的负对照，否则断的可能是「实现压根没判」而不是「判对了」；而这一层最坏的
失败恰好是「两侧都有 bug 且互相顶掉」：把 `missing_row` 与 `ghost_row` 的判据同时写反，
只有逐类点名的用例看得见。
"""

from __future__ import annotations

import pytest

from kb.evaluation.reconcile import (
    Drift,
    DriftKind,
    IndexSide,
    ReconcileReport,
    TruthSide,
    Verdict,
    reconcile_document,
)
from kb.services.acl.index_state import AclIndexState
from kb.services.indexing.inventory import ChunkTruth
from kb.vectorstore.client import IndexedAclPrincipalState

#: 主体集指纹在报告里只以整数出现，用两个可区分的常量当哨件即可，不必真算 sha256
VERSION_A = 1_000
VERSION_B = 2_000


def _acl(
    principals: tuple[str, ...] = ("department:3", "user:7"),
    *,
    acl_version: int = VERSION_A,
) -> AclIndexState:
    return AclIndexState(document_id=11, principals=principals, acl_version=acl_version)


def _truth_chunk(
    chunk_id: int,
    *,
    version_id: int = 21,
    ordinal: int | None = None,
    is_active: bool = True,
) -> ChunkTruth:
    return ChunkTruth(
        chunk_id=chunk_id,
        version_id=version_id,
        ordinal=chunk_id if ordinal is None else ordinal,
        is_active=is_active,
    )


def _index_row(
    chunk_id: int,
    *,
    acl_version: int = VERSION_A,
    principals: tuple[str, ...] = ("department:3", "user:7"),
    is_active: bool = True,
) -> IndexedAclPrincipalState:
    return IndexedAclPrincipalState(
        chunk_id=chunk_id,
        acl_version=acl_version,
        principals=principals,
        is_active=is_active,
    )


def _matching(
    *chunk_ids: int,
) -> tuple[tuple[ChunkTruth, ...], tuple[IndexedAclPrincipalState, ...]]:
    """两侧逐列相等的一批行。默认状态：真相源全部已放行，索引逐行对齐。"""
    return (
        tuple(_truth_chunk(chunk_id) for chunk_id in chunk_ids),
        tuple(_index_row(chunk_id) for chunk_id in chunk_ids),
    )


def _kinds(report: ReconcileReport) -> set[DriftKind]:
    return {drift.kind for drift in report.drifts}


# --------------------------------------------------------------------------
# 一致的形状
# --------------------------------------------------------------------------


def test_identical_sides_are_green_with_nothing_to_say() -> None:
    """全等必须给出「空清单 + 空理由」的 OK：只判 verdict 不判清单，挡不住一堆噪声当结论。"""
    chunks, rows = _matching(1, 2, 3)

    report = reconcile_document(TruthSide(acl=_acl(), chunks=chunks), IndexSide(rows=rows))

    assert report.verdict is Verdict.OK
    assert report.drifts == ()
    assert report.reasons == ()
    assert (report.truth_rows, report.index_rows) == (3, 3)


def test_an_empty_principals_set_still_counts_as_agreement() -> None:
    """空主体集在两侧同时成立时是一致，不是漂移（`acl_sync` 口径 5 的正常落点）。"""
    chunks = (_truth_chunk(1),)
    rows = (_index_row(1, acl_version=0, principals=()),)

    report = reconcile_document(
        TruthSide(acl=_acl((), acl_version=0), chunks=chunks), IndexSide(rows=rows)
    )

    assert report.verdict is Verdict.OK


# --------------------------------------------------------------------------
# stale_acl：权限轴
# --------------------------------------------------------------------------


def test_a_row_still_carrying_revoked_principals_is_stale_acl() -> None:
    """撤销滞留：索引侧多着一条主体而版本没跟上。这一条是本探针存在的理由。"""
    chunks = (_truth_chunk(1), _truth_chunk(2))
    rows = (_index_row(1), _index_row(2, acl_version=VERSION_B, principals=("user:7", "user:8")))

    report = reconcile_document(TruthSide(acl=_acl(), chunks=chunks), IndexSide(rows=rows))

    assert report.verdict is Verdict.DRIFT
    assert _kinds(report) == {DriftKind.STALE_ACL}
    assert [drift.chunk_id for drift in report.drifts] == [2]
    summary = report.drifts[0].summary
    assert f"版本 索引={VERSION_B} 期望={VERSION_A}" in summary
    assert "索引少 1 条主体" in summary
    assert "索引多 1 条主体（撤销未落）" in summary
    # 同一次比较里另一行必须干净，否则「整版都报」会被读成「比较逻辑无条件命中」
    assert report.count_of(DriftKind.STALE_ACL) == 1


def test_a_version_written_without_the_array_is_visible_only_by_reading_both() -> None:
    """版本记上了、数组没写对：只比版本列的对账在这一支上永远干净（定案 4）。"""
    chunks = (_truth_chunk(1),)
    rows = (_index_row(1, principals=("department:3",)),)

    report = reconcile_document(
        # acl_version 与索引一致，但真相源此刻的主体集多一条——「同批写入」这条推理失效的形状
        TruthSide(acl=_acl(("department:3", "user:7")), chunks=chunks),
        IndexSide(rows=rows),
    )

    assert report.verdict is Verdict.DRIFT
    assert report.count_of(DriftKind.STALE_ACL) == 1
    assert "索引少 1 条主体" in report.drifts[0].summary
    assert "版本" not in report.drifts[0].summary


def test_duplicated_principals_in_the_array_are_reported_not_silently_deduped() -> None:
    """数组含重复项说明有人绕过写侧规范化；把它 set() 掉再比就正好抹掉要找的东西（规则 5）。"""
    chunks = (_truth_chunk(1),)
    rows = (_index_row(1, principals=("user:7", "user:7")),)

    report = reconcile_document(
        TruthSide(acl=_acl(("user:7",)), chunks=chunks), IndexSide(rows=rows)
    )

    assert report.verdict is Verdict.DRIFT
    assert "数组含重复项（未走过写侧规范化）" in report.drifts[0].summary


def test_principal_order_alone_is_not_drift() -> None:
    """比较走集合：两侧排序不同不是漂移（`normalize_principals` 排一次，服务端不保证回序）。"""
    chunks = (_truth_chunk(1),)
    rows = (_index_row(1, principals=("user:7", "department:3")),)

    report = reconcile_document(
        TruthSide(acl=_acl(("department:3", "user:7")), chunks=chunks), IndexSide(rows=rows)
    )

    assert report.verdict is Verdict.OK


# --------------------------------------------------------------------------
# stale_visibility：可见性轴
# --------------------------------------------------------------------------


def test_a_visible_index_row_over_a_retired_chunk_is_stale_visibility() -> None:
    """`mainline_lite` 第 3 条用例立过的鬼：真相源停用而索引仍可见。"""
    chunks = (_truth_chunk(1, is_active=False),)
    rows = (_index_row(1, is_active=True),)

    report = reconcile_document(TruthSide(acl=_acl(), chunks=chunks), IndexSide(rows=rows))

    assert report.verdict is Verdict.DRIFT
    assert _kinds(report) == {DriftKind.STALE_VISIBILITY}
    assert "索引可见而真相源已停用" in report.drifts[0].summary


def test_the_reverse_direction_says_the_document_is_unreachable() -> None:
    """反方向是同一条判据的另一面，文案要说清是哪一侧坏了——两件事该查的通路不同。"""
    chunks = (_truth_chunk(1, is_active=True),)
    rows = (_index_row(1, is_active=False),)

    report = reconcile_document(TruthSide(acl=_acl(), chunks=chunks), IndexSide(rows=rows))

    assert report.verdict is Verdict.DRIFT
    assert "真相源已放行而索引仍不可见" in report.drifts[0].summary


def test_one_row_can_carry_both_axes_and_must_report_both() -> None:
    """同一行权限与可见性都不符时发**两条**：折成一条就看不出「补排一次」够不够。"""
    chunks = (_truth_chunk(1, is_active=False),)
    rows = (_index_row(1, acl_version=VERSION_B, is_active=True),)

    report = reconcile_document(TruthSide(acl=_acl(), chunks=chunks), IndexSide(rows=rows))

    assert _kinds(report) == {DriftKind.STALE_ACL, DriftKind.STALE_VISIBILITY}
    assert all(drift.chunk_id == 1 for drift in report.drifts)


# --------------------------------------------------------------------------
# ghost_row / missing_row：两侧差集
# --------------------------------------------------------------------------


def test_an_index_row_with_no_chunk_behind_it_is_a_ghost() -> None:
    """孤儿向量：能召回，但引用回查必然摘掉它——用户看到的是一个没有来源的答案。"""
    chunks = (_truth_chunk(1),)
    rows = (_index_row(1), _index_row(99, principals=("user:5",)))

    report = reconcile_document(TruthSide(acl=_acl(), chunks=chunks), IndexSide(rows=rows))

    assert report.verdict is Verdict.DRIFT
    assert _kinds(report) == {DriftKind.GHOST_ROW}
    assert report.drifts[0].chunk_id == 99
    assert "principals 1 条" in report.drifts[0].summary
    # 只在索引那一侧存在的行没有「真相源坐标」可比，另一行不该被牵连
    assert report.truth_rows == 1
    assert report.index_rows == 2


def test_an_activated_chunk_missing_from_the_index_is_a_silent_disappearance() -> None:
    """索引整篇零行而真相源已放行：用户视角等于文档凭空消失，这一条必须是 DRIFT 而不是存疑。"""
    report = reconcile_document(
        TruthSide(acl=_acl(), chunks=(_truth_chunk(4), _truth_chunk(5))), IndexSide(rows=())
    )

    assert report.verdict is Verdict.DRIFT
    assert _kinds(report) == {DriftKind.MISSING_ROW}
    assert [drift.chunk_id for drift in report.drifts] == [4, 5]
    assert "version=21 ordinal=4" in report.drifts[0].summary


def test_a_chunk_that_is_not_activated_yet_is_not_missing() -> None:
    """EMBED 未放行的中间态：MySQL 有块、索引无行、块未放行——该在的行数就是 0（规则 4）。

    报成漂移会让探针在新文档上天天红，而天天红的探针等于没有探针。
    """
    report = reconcile_document(
        TruthSide(acl=_acl(), chunks=(_truth_chunk(1, is_active=False),)), IndexSide(rows=())
    )

    assert _kinds(report) == set()
    assert report.verdict is Verdict.OK


def test_an_emptied_document_with_zero_index_rows_is_a_win_not_a_loss() -> None:
    """收权成功的终态长成「chunk 仍 `is_active=True` 而索引零行」（`acl_sync` 口径 5）。

    与上一条**方向不同**（那里是还没放行、这里是主体集被清空），却必须同样不报
    `missing_row`——否则一次成功的撤销会被说成「索引掉了行」，运维去查向量而不是查授权。
    """
    report = reconcile_document(
        TruthSide(acl=_acl((), acl_version=0), chunks=(_truth_chunk(1),)), IndexSide(rows=())
    )

    assert _kinds(report) == set()
    assert report.verdict is Verdict.OK


def test_rows_left_behind_by_an_emptied_set_are_still_caught() -> None:
    """上一条的负对照：`delete_by_document` 没跑成时，残留行带的是撤销前的旧集合与旧版本。

    规则 7 关掉的是「缺行」那一面；这一面走的是两侧交集的逐行比较，所以关掉它不会把
    「对已摘掉的人仍可见」一起关出去。
    """
    stale_version = 123_456
    report = reconcile_document(
        TruthSide(acl=_acl((), acl_version=0), chunks=(_truth_chunk(1),)),
        IndexSide(rows=(_index_row(1, acl_version=stale_version, principals=("department:3",)),)),
    )

    assert _kinds(report) == {DriftKind.STALE_ACL}
    summary = report.drifts[0].summary
    assert f"版本 索引={stale_version} 期望=0" in summary
    assert "索引多 1 条主体（撤销未落）" in summary


# --------------------------------------------------------------------------
# 第三态：读不全不是 OK
# --------------------------------------------------------------------------


def test_a_truncated_truth_side_never_becomes_green_and_never_calls_a_ghost_one() -> None:
    """规则 1 的两面：既不能报 OK，也不能把「没读到的那一半」报成孤儿。"""
    chunks = (_truth_chunk(1),)
    rows = (_index_row(1), _index_row(2))

    report = reconcile_document(
        TruthSide(acl=_acl(), chunks=chunks, complete=False), IndexSide(rows=rows)
    )

    assert report.verdict is Verdict.INCONCLUSIVE
    assert DriftKind.GHOST_ROW not in _kinds(report)
    assert any("真相源" in reason for reason in report.reasons)
    # 行数仍是「读到的行数」，报告要能自己说清拿多少证据下的结论
    assert (report.truth_rows, report.index_rows) == (1, 2)


def test_a_truncated_index_side_suppresses_the_missing_axis_only() -> None:
    """索引侧没读全 → `missing_row` 不可判，但两侧都在手里的那一行仍要照常比对。"""
    chunks = (_truth_chunk(1, is_active=False), _truth_chunk(2))
    rows = (_index_row(1), _index_row(2))

    report = reconcile_document(
        TruthSide(acl=_acl(), chunks=chunks), IndexSide(rows=rows, complete=False)
    )

    assert report.verdict is Verdict.DRIFT
    assert _kinds(report) == {DriftKind.STALE_VISIBILITY}
    assert DriftKind.MISSING_ROW not in _kinds(report)
    assert any("索引一侧没读全" in reason for reason in report.reasons)


def test_both_sides_empty_is_inconclusive_rather_than_a_clean_sheet() -> None:
    """定案 5：空集上「没有差异」是恒真命题，报 OK 就是把「什么都没查到」说成「都查过了」。"""
    report = reconcile_document(TruthSide(acl=_acl(), chunks=()), IndexSide(rows=()))

    assert report.verdict is Verdict.INCONCLUSIVE
    assert "两侧都没有行" in report.reasons[0]


def test_a_missing_principal_set_inhibits_the_acl_axis_but_not_the_other_two() -> None:
    """规则 2：不知道目标指纹就谈不上「落后」；可见性与孤儿两轴不需要主体集，照常判。"""
    chunks = (_truth_chunk(1, is_active=False),)
    rows = (_index_row(1, is_active=True), _index_row(7))

    report = reconcile_document(TruthSide(acl=None, chunks=chunks), IndexSide(rows=rows))

    assert _kinds(report) == {DriftKind.STALE_VISIBILITY, DriftKind.GHOST_ROW}
    assert DriftKind.STALE_ACL not in _kinds(report)
    assert any("应排一次 ACL_RECOMPUTE" in reason for reason in report.reasons)


def test_drift_wins_over_inconclusive_but_still_carries_the_reasons() -> None:
    """规则 6：确凿证据不因「还有另一面没核到」而隐身。"""
    chunks = (_truth_chunk(1),)
    rows = (_index_row(1, acl_version=VERSION_B),)

    report = reconcile_document(
        TruthSide(acl=_acl(), chunks=chunks), IndexSide(rows=rows, complete=False)
    )

    assert report.verdict is Verdict.DRIFT
    assert report.reasons  # 并存，不覆盖


# --------------------------------------------------------------------------
# 调用方形状错误：抛，不折进三态
# --------------------------------------------------------------------------


def test_duplicated_chunk_ids_are_a_wiring_bug_not_a_reading() -> None:
    """静默去重会让「同一行被数两遍」在行数统计里说假话，而这正是要拿去和 count(*) 对的数。"""
    with pytest.raises(ValueError, match="chunk 表"):
        reconcile_document(
            TruthSide(acl=_acl(), chunks=(_truth_chunk(1), _truth_chunk(1))),
            IndexSide(rows=(_index_row(1),)),
        )

    with pytest.raises(ValueError, match="索引回包"):
        reconcile_document(
            TruthSide(acl=_acl(), chunks=(_truth_chunk(1),)),
            IndexSide(rows=(_index_row(1), _index_row(1))),
        )


# --------------------------------------------------------------------------
# 报告自身的不变式
# --------------------------------------------------------------------------


def test_a_conclusion_that_contradicts_its_evidence_cannot_be_constructed() -> None:
    """三份不变式各自挡一种「探针说没问题」：OK 带证据、DRIFT 空清单、存疑说不清哪一面。"""
    with pytest.raises(ValueError, match="OK 不该带"):
        ReconcileReport(Verdict.OK, (Drift(DriftKind.GHOST_ROW, 1, "x"),))
    with pytest.raises(ValueError, match="OK 不该带"):
        ReconcileReport(Verdict.OK, (), ("少读了一侧",))
    with pytest.raises(ValueError, match="DRIFT 必须"):
        ReconcileReport(Verdict.DRIFT, ())
    with pytest.raises(ValueError, match="INCONCLUSIVE 必须"):
        ReconcileReport(Verdict.INCONCLUSIVE, ())
    with pytest.raises(ValueError, match="verdict 必须是"):
        ReconcileReport("ok", ())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="漂移项形状"):
        ReconcileReport(Verdict.DRIFT, (("stale_acl", 1, "x"),))  # type: ignore[arg-type]


def test_summaries_carry_coordinates_and_counts_but_never_a_principal_string() -> None:
    """R3 的同一侧：报告要能被贴进工单，而一篇顶满容量的文档不该让它变成人员清单。"""
    secret = "user:secret-42"
    peers = tuple(f"user:{index}" for index in range(3, 40))
    chunks = (_truth_chunk(1),)
    rows = (_index_row(1, principals=peers),)

    report = reconcile_document(
        TruthSide(acl=_acl((secret, *peers)), chunks=chunks), IndexSide(rows=rows)
    )

    rendered = " | ".join(drift.summary for drift in report.drifts) + " | ".join(report.reasons)
    assert secret not in rendered
    # 负对照：计数说了同一件事，所以「没出现」不是「没发生」
    assert "索引少 1 条主体" in rendered
