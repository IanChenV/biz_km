r"""`qa_retrieval_trace` 的写者、榜的读回，与「它是派生数据」那一格。

三族用例按「写错谁会看不见」排：

1. **写侧形状**（档、名次、`kept`、`truncated`、tenant）——落错一格，事后无从发现，
   因为榜上每一格看起来都自洽。`kept` 取引用而不取检索层那一族最容易写错，故给它两发
   （正向 + 「榜上有而引用没有」的对照）。
2. **提交边界**——本任务的关键约束是**零新提交点**（硬规矩 5）。它由两处钉：AST 上
   `traces.py` 一个事务动词都没有；行为上 SQL 层录不到 `COMMIT`。第二发是必要的：
   AST 只证「我方没写」，不证「flush 挤在别人的提交里」。
3. **派生性**——路线图 §3② 要求「trace 可整段丢弃而不影响答案」必须能用一条断言证明。
   这里给的是两发行为锚（摘掉写者、清空表）加一发结构锚（除接线那一处之外无人读这表）。
   **只证到替身级**：真 MySQL 那一档在 `tests/test_qa_trace_mysql.py`。

归因正题（「答案错而文档已召回」该归到重排而不是召回）在本文件只到**服务层落库往返**
那一格——榜经库再重建，判定仍成立，这才说明落的那几列够用。HTTP 档与真库档同题另在
`tests/test_api_qa_trace.py` 与 `tests/test_qa_trace_mysql.py`。
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete, func, select

import factories as f
from kb.db.models.enums import MessageRole
from kb.db.models.qa import QaMessage, QaRetrievalTrace
from kb.services.generation.outcome import AnswerCitation, AnswerOutcome
from kb.services.qanswer.records import record_answer, record_question
from kb.services.qanswer.traces import (
    _TRACE_ROW_CEILING,
    read_retrieval_trace,
    record_retrieval_trace,
)
from kb.services.retrieval.trace import (
    Attribution,
    RetrievalTrace,
    TraceStage,
    attribute_chunk,
)
from sql_trace_support import traced, transaction_verdicts, writes
from test_app import _COMMIT_QUOTA, _SRC_ROOT, _commit_calls

KB_ROOT = Path(__file__).resolve().parents[1] / "src" / "kb"
TRACES_SOURCE = (KB_ROOT / "services" / "qanswer" / "traces.py").read_text(encoding="utf-8")

#: 榜上用的块 id。取三个而不是两个：`dense` 与 `sparse` 同形会让「两路各收一档」读成
#: 「只收了一档」，而 `7004` 只在 sparse 与 fused 出场，才能断「档与档是分开落的」。
DENSE_IDS = (7001, 7002, 7003)
SPARSE_IDS = (7003, 7004)
FUSED_IDS = (7004, 7003, 7001)
RERANKED_IDS = (7003, 7001)
#: 满榜的行数：四档各自长度之和，写侧与读回两侧都拿它对账
BOARD_ROWS = len(DENSE_IDS) + len(SPARSE_IDS) + len(FUSED_IDS) + len(RERANKED_IDS)


def _board(
    *,
    dense: tuple[int, ...] = DENSE_IDS,
    sparse: tuple[int, ...] = SPARSE_IDS,
    fused: tuple[int, ...] = FUSED_IDS,
    reranked: tuple[int, ...] = RERANKED_IDS,
    truncated_stages: tuple[TraceStage, ...] = (),
) -> RetrievalTrace:
    """一份四档榜。走 `RetrievalTrace.build` 而不手搭 `StageRanking`：那条构造期闸
    （「比榜宽还长却没标截断」）也是要跑到的。"""
    boards: dict[TraceStage, tuple[tuple[int, ...], bool]] = {
        stage: (ids, stage in truncated_stages)
        for stage, ids in (
            (TraceStage.DENSE, dense),
            (TraceStage.SPARSE, sparse),
            (TraceStage.FUSED, fused),
            (TraceStage.RERANKED, reranked),
        )
    }
    return RetrievalTrace.build(boards)


def _citation(chunk_id: int, number: int) -> AnswerCitation:
    return AnswerCitation(
        number=number,
        chunk_id=chunk_id,
        document_id=11,
        version_id=21,
        ordinal=number,
        title="差旅报销制度",
        kind="paragraph",
    )


def _outcome(trace: RetrievalTrace | None, *kept: int, refuse: bool = False) -> AnswerOutcome:
    """一条答案账。`refuse=True` 造「拒答而榜仍在」那格——它是有榜的，别混成没榜。"""
    return AnswerOutcome(
        content="按制度需提前提交并提供发票原件。" if not refuse else "知识库里没有相关内容。",
        citations=tuple(_citation(chunk_id, n) for n, chunk_id in enumerate(kept, start=1)),
        requested_model="qwen-plus",
        model="qwen-plus",
        trace=trace,
    )


def _full_outcome() -> AnswerOutcome:
    """满榜 + 引用放行两枚的默认答案账（写侧多族用例共用同一现场）。"""
    return _outcome(_board(), 7001, 7003)


@pytest.fixture
def seeded(db_session: Any) -> tuple[int, int, int]:
    """一行答案消息，返回 `(tenant_id, owner_id, message_id)`。

    榜只认这几个坐标（外加 `stage` / `ordinal`），所以夹具不给文档、不给索引替身——
    本文件的写侧用例是纯服务层的，HTTP 档另有夹具（`tests/test_api_chat.py` 的 `World`）。
    `owner_id` 一并交出：读端要它，而再从库里 join 回去等于让夹具自己验自己。
    """
    tenant = f.make_tenant(db_session, "acme")
    owner = f.make_user(db_session, tenant, "alice")
    qa = f.make_qa_session(db_session, tenant, owner.id)
    answer = f.make_qa_message(
        db_session,
        tenant,
        qa,
        ordinal=1,
        role=MessageRole.ASSISTANT.value,
        content="按制度需提前提交并提供发票原件。",
    )
    db_session.flush()
    return int(tenant.id), int(owner.id), int(answer.id)


def _rows(db_session: Any, tenant_id: int) -> list[tuple[str, int, int, bool, bool]]:
    """该租户的榜全表，按 (档, 名次) 排序——断言一律读这个，不读 ORM 实体。"""
    found = db_session.execute(
        select(
            QaRetrievalTrace.stage,
            QaRetrievalTrace.ordinal,
            QaRetrievalTrace.chunk_id,
            QaRetrievalTrace.kept,
            QaRetrievalTrace.truncated,
        )
        .where(QaRetrievalTrace.tenant_id == tenant_id)
        .order_by(QaRetrievalTrace.stage, QaRetrievalTrace.ordinal)
    ).all()
    return [(str(r[0]), int(r[1]), int(r[2]), bool(r[3]), bool(r[4])) for r in found]


def _read(db_session: Any, seeded: tuple[int, int, int]) -> Any:
    tenant_id, owner_id, message_id = seeded
    return read_retrieval_trace(
        db_session, tenant_id=tenant_id, owner_id=owner_id, message_id=message_id
    )


# ---------------------------------------------------------------- 写侧形状


def test_a_board_lands_one_row_per_ranked_slot(
    db_session: Any, seeded: tuple[int, int, int]
) -> None:
    tenant_id, _owner, message_id = seeded
    board = _board()
    written = record_retrieval_trace(
        db_session,
        tenant_id=tenant_id,
        message_id=message_id,
        outcome=_outcome(board, 7003),
    )
    db_session.commit()

    expected = board.entries()
    assert written == len(expected) == BOARD_ROWS
    rows = _rows(db_session, tenant_id)
    assert len(rows) == BOARD_ROWS
    # 名次从 1 起、每档连续。按档比对而不是按整表比对：库里那列 `stage` 是 VARCHAR，
    # 读回来的次序是它的**字母序**（dense / fused / reranked / sparse），
    # 而 `entries()` 交的是声明序——两者不同，拿整表对表会把一条正确写成红。
    by_stage: dict[str, list[int]] = {}
    for stage, ordinal, _chunk, _kept, _truncated in rows:
        by_stage.setdefault(stage, []).append(ordinal)
    assert by_stage == {
        stage: list(range(1, size + 1))
        for stage, size in (
            ("dense", len(DENSE_IDS)),
            ("sparse", len(SPARSE_IDS)),
            ("fused", len(FUSED_IDS)),
            ("reranked", len(RERANKED_IDS)),
        )
    }
    # 每档的名次是**该档自己的**到达序，不是跨档的全局序
    dense = [(ordinal, chunk) for stage, ordinal, chunk, _k, _t in rows if stage == "dense"]
    assert dense == list(enumerate(DENSE_IDS, start=1))


def test_the_written_columns_are_exactly_the_board_shape() -> None:
    """写侧的 ORM 构造参数集合逐字钉死（口径 4：不落正文）。

    判据是 AST 而不是行为——「顺手多存一列标题」在行为上什么都不红，而那正是
    「第二个正文泄露面」的开局。位置参数也一并挡：列序一旦变，位置参数会静默换义。
    """
    tree = ast.parse(TRACES_SOURCE)
    sites = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "QaRetrievalTrace"
    ]
    assert len(sites) == 1, f"榜的构造点应恰为一处，现量 {len(sites)}"
    assert not sites[0].args
    keywords = {kw.arg for kw in sites[0].keywords}
    assert keywords == {
        "tenant_id",
        "message_id",
        "stage",
        "ordinal",
        "chunk_id",
        "kept",
        "truncated",
    }
    # 正文族一枚都不许在场
    assert not (keywords & {"text", "content", "title", "heading", "score", "snippet"})


def test_a_missing_board_writes_nothing_at_all(
    db_session: Any, seeded: tuple[int, int, int]
) -> None:
    """agent 那条链没有榜：零行，且**根本不碰 session**（口径 2）。"""
    tenant_id, _owner, message_id = seeded
    with traced(db_session) as captured:
        written = record_retrieval_trace(
            db_session,
            tenant_id=tenant_id,
            message_id=message_id,
            outcome=_outcome(None, 7001),
        )
    assert written == 0
    assert writes(captured) == []
    assert list(db_session.new) == []  # 不是「加了又删掉」，是压根没构造
    assert _rows(db_session, tenant_id) == []


def test_an_empty_board_and_no_board_land_on_the_same_rows(
    db_session: Any, seeded: tuple[int, int, int]
) -> None:
    """射程声明而非缺陷：空榜与没榜在**本表**同形，分得开的位置在 `qa_message.refusal_reason`。"""
    tenant_id, _owner, message_id = seeded
    empty = record_retrieval_trace(
        db_session,
        tenant_id=tenant_id,
        message_id=message_id,
        outcome=_outcome(_board(dense=(), sparse=(), fused=(), reranked=()), refuse=True),
    )
    none = record_retrieval_trace(
        db_session,
        tenant_id=tenant_id,
        message_id=message_id,
        outcome=_outcome(None),
    )
    assert (empty, none) == (0, 0)
    assert _rows(db_session, tenant_id) == []


def test_kept_follows_the_citations_and_not_the_board(
    db_session: Any, seeded: tuple[int, int, int]
) -> None:
    """`kept` 取引用回查的结果（口径 3）：榜上有而引用没有 ⇒ `kept=False`。

    正对照同批断（`7003` 既在榜上又在引用里）。只有负向会红在「恒真」的实现上，
    只有正向会红在「恒假」上，所以两格必须同发。
    """
    tenant_id, _owner, message_id = seeded
    record_retrieval_trace(
        db_session,
        tenant_id=tenant_id,
        message_id=message_id,
        outcome=_outcome(_board(), 7003),
    )
    db_session.commit()

    by_chunk: dict[int, list[bool]] = {}
    for _stage, _ordinal, chunk_id, kept, _truncated in _rows(db_session, tenant_id):
        by_chunk.setdefault(chunk_id, []).append(kept)
    assert set(by_chunk[7003]) == {True}
    # 7001 在 dense 第 1、fused 第 3、reranked 第 2，仍算「没进提示词」
    assert set(by_chunk[7001]) == {False}
    assert set(by_chunk[7002]) == {False}
    assert set(by_chunk[7004]) == {False}


def test_a_kept_row_is_always_inside_the_reranked_board(
    db_session: Any, seeded: tuple[int, int, int]
) -> None:
    """结构不变式：`kept=True` 的行必属 `reranked` 档（口径 3 的连带）。

    它是「`kept` 没被写成别的榜」的探针：若实现拿 `fused` 的次序去判 `kept`，
    会出现「kept 而不在交付榜」的行，本句当场红。
    """
    tenant_id, _owner, message_id = seeded
    record_retrieval_trace(
        db_session,
        tenant_id=tenant_id,
        message_id=message_id,
        outcome=_outcome(_board(), *RERANKED_IDS),
    )
    db_session.commit()

    rows = _rows(db_session, tenant_id)
    delivered = {
        chunk_id for stage, _o, chunk_id, _k, _t in rows if stage == TraceStage.RERANKED.value
    }
    kept = {chunk_id for _stage, _o, chunk_id, flag, _t in rows if flag}
    assert delivered == set(RERANKED_IDS)
    assert kept and kept <= delivered
    # `kept` 是**块**的属性而不是「某档的一格」：一枚进了提示词的块在它有行数的每一档上
    # 都标真。所以「别的档也出现 kept」不是错，而「kept 的块不在交付榜上」才是。
    # 钉这一句是因为它是 `kept` 唯一可靠的一侧（口径 3）：写成恒真会红在上半句，
    # 写成恒假会红在下半句。
    assert kept == {7003, 7001}


def test_truncated_lands_on_every_row_of_its_own_stage(
    db_session: Any, seeded: tuple[int, int, int]
) -> None:
    """档级事实逐行落：只有 dense 被截过尾，别的档不许被传染。"""
    tenant_id, _owner, message_id = seeded
    record_retrieval_trace(
        db_session,
        tenant_id=tenant_id,
        message_id=message_id,
        outcome=_outcome(_board(truncated_stages=(TraceStage.DENSE,)), 7001),
    )
    db_session.commit()

    rows = _rows(db_session, tenant_id)
    assert [t for s, _o, _c, _k, t in rows if s == "dense"] == [True] * len(DENSE_IDS)
    assert {t for s, _o, _c, _k, t in rows if s != "dense"} == {False}


def test_every_row_carries_the_tenant_it_was_written_for(
    db_session: Any, seeded: tuple[int, int, int]
) -> None:
    """规矩 14：`tenant_id` 既进唯一键也进每一行，且由调用点给而不是从消息行推。"""
    tenant_id, _owner, message_id = seeded
    record_retrieval_trace(
        db_session,
        tenant_id=tenant_id,
        message_id=message_id,
        outcome=_full_outcome(),
    )
    db_session.commit()
    found = db_session.execute(
        select(QaRetrievalTrace.tenant_id, QaRetrievalTrace.message_id).where(
            QaRetrievalTrace.message_id == message_id
        )
    ).all()
    assert len(found) == BOARD_ROWS
    assert {(int(t), int(m)) for t, m in found} == {(tenant_id, message_id)}


# ---------------------------------------------------------------- 提交边界


def test_the_trace_writer_opens_no_transaction_of_its_own(
    db_session: Any, seeded: tuple[int, int, int]
) -> None:
    """口径 1：只 flush 不 commit。两档判据——AST（没写）与 SQL（没发）。

    单留 AST 会放过「在下游某个 helper 里提交」；单留 SQL 会放过「今天这条路径没走到那格」。
    两档同批发言，才撑得住「挂到既有提交点上」这句话。
    """
    tree = ast.parse(TRACES_SOURCE)
    verbs = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    } & {"commit", "rollback", "begin", "begin_nested"}
    assert verbs == set(), f"榜的写者不许自己开事务边界，现量 {sorted(verbs)}"

    tenant_id, _owner, message_id = seeded
    with traced(db_session) as captured:
        record_retrieval_trace(
            db_session,
            tenant_id=tenant_id,
            message_id=message_id,
            outcome=_full_outcome(),
        )
    assert transaction_verdicts(captured) == []
    emitted = writes(captured)
    # 现量到的一条**量具外事实**：满榜落的是 `BOARD_ROWS` 条 `INSERT … RETURNING id`，
    # 不是一条批量语句——ORM 要拿回自增主键，SQLite 侧因此逐行发。所以「一张榜」的成本
    # 是 N 条语句而不是一条，且它挤在答案那次提交里（本文件不优化它，但也不许把它读成批量写）。
    trace_writes = [item for item in emitted if "qa_retrieval_trace" in item]
    assert len(trace_writes) == BOARD_ROWS
    # 前缀按原样比：整串 `upper()` 之后拿一个混合大小写的字面串去 startswith 恒假，
    # 而它假的方向恰好是「本该拦住的样子」——首版就是这么红的（写语句明明逐条正确）。
    assert all(item.lstrip().startswith("INSERT INTO qa_retrieval_trace") for item in trace_writes)
    # 同一批里还有夹具那几行未提交的种子（`seeded` 只 flush 不 commit，于是它们搭在同一次
    # flush 上）。这里按表名筛而不是断「写语句总数」：总数会把种子的行数算进榜的成本，
    # 而那正好是这条断言要证的东西。


def test_the_commit_quota_tables_are_untouched_by_the_trace_feature() -> None:
    """「新增提交点为 0」是判定不是遗漏，因此要写成断言（路线图 §9）。

    三处：配额表那张字面量一字未动（放宽它需要一次显式裁决，而不是随功能落地）；
    `traces.py` 不在表内——按 `test_app.py` 的取值口径，不在表内即配额 0；
    接线那一格的提交数仍等于表里给 `api/chat.py` 的配额（榜挤在既有那次提交之前）。
    """
    assert _COMMIT_QUOTA == {
        "core/db_sync.py": 1,
        "api/chat.py": 1,
        "processes/bootstrap.py": 1,
        "tools/probe_retrieval_baseline.py": 1,
    }
    assert "services/qanswer/traces.py" not in _COMMIT_QUOTA
    assert _commit_calls(TRACES_SOURCE) == 0
    chat_source = (_SRC_ROOT / "api" / "chat.py").read_text(encoding="utf-8")
    assert _commit_calls(chat_source) == _COMMIT_QUOTA["api/chat.py"]


# ---------------------------------------------------------------- 读回


def test_a_read_back_board_keeps_stage_order_ranks_and_kept(
    db_session: Any, seeded: tuple[int, int, int]
) -> None:
    tenant_id, _owner, message_id = seeded
    record_retrieval_trace(
        db_session,
        tenant_id=tenant_id,
        message_id=message_id,
        outcome=_full_outcome(),
    )
    db_session.commit()

    reading = _read(db_session, seeded)
    assert reading.message_id == message_id
    # 档序是到达序（`TraceStage` 声明序），不是 SQL 排出来的字母序
    assert [view.stage for view in reading.stages] == [
        "dense",
        "sparse",
        "fused",
        "reranked",
    ]
    dense = reading.stages[0]
    assert [entry.ordinal for entry in dense.entries] == [1, 2, 3]
    assert [entry.chunk_id for entry in dense.entries] == list(DENSE_IDS)
    assert dense.truncated is False
    assert {e.chunk_id for v in reading.stages for e in v.entries if e.kept} == {7001, 7003}
    # 读回的条数与落库的条数同集：读端不筛、不收敛、不去重
    assert sum(len(v.entries) for v in reading.stages) == BOARD_ROWS


def test_the_stored_board_still_attributes_a_missed_chunk_to_the_rerank(
    db_session: Any, seeded: tuple[int, int, int]
) -> None:
    """归因正题的服务层那一格：落库再读回，判定仍是「重排掉的」而不是「没召回」。

    这证明**那几列就够**——不需要正文、不需要分数、不需要另存一列「它掉在哪」。
    重建榜的动作写在用例里而不是 `TraceReading` 上：读端一旦自带重建方法，它就变成归因
    判定链的第二个入口，而对外契约今天只交名次（`docs/api.md` 那一节）。
    """
    tenant_id, _owner, message_id = seeded
    # 现场：`7004` 两路召回都在、融合也在、重排后不在交付榜，且没进引用
    board = _board(dense=(7004, 7002, 7003), fused=(7004, 7003, 7001), reranked=(7003, 7001))
    record_retrieval_trace(
        db_session,
        tenant_id=tenant_id,
        message_id=message_id,
        outcome=_outcome(board, 7003, 7001),
    )
    db_session.commit()

    reading = _read(db_session, seeded)
    rebuilt = RetrievalTrace.build(
        {
            TraceStage(view.stage): (
                tuple(e.chunk_id for e in view.entries),
                view.truncated,
            )
            for view in reading.stages
        }
    )
    assert attribute_chunk(rebuilt, chunk_id=7004, kept_ids=(7003, 7001)) is (
        Attribution.PUSHED_OUT_BY_RERANK
    )
    # 对照格：同一枚块若真进了提示词，判定必须翻过来——否则「恒为该归重排」也过上一发
    assert attribute_chunk(rebuilt, chunk_id=7003, kept_ids=(7003,)) is (Attribution.IN_CONTEXT)


def test_an_unknown_stage_is_handed_back_after_the_known_ones(
    db_session: Any, seeded: tuple[int, int, int]
) -> None:
    """回显读不自判（`reads.py` 口径三同一条）：脏 `stage` 原样交出且排在已知档之后。

    抛错的坏法是一整张榜因为一格脏值而彻底读不到；「顺手折进最近的一档」的坏法是把一次
    库外写入说成一档正常检索。两档都不许，所以这里断**位置与原文**。
    """
    tenant_id, _owner, message_id = seeded
    record_retrieval_trace(
        db_session,
        tenant_id=tenant_id,
        message_id=message_id,
        outcome=_full_outcome(),
    )
    db_session.add(
        QaRetrievalTrace(
            tenant_id=tenant_id,
            message_id=message_id,
            stage="vectorless",
            ordinal=1,
            chunk_id=9999,
            kept=False,
            truncated=False,
        )
    )
    db_session.commit()

    reading = _read(db_session, seeded)
    assert [view.stage for view in reading.stages] == [
        "dense",
        "sparse",
        "fused",
        "reranked",
        "vectorless",
    ]
    assert reading.stages[-1].entries[0].chunk_id == 9999


def test_a_board_wider_than_the_ceiling_is_refused_not_truncated(
    db_session: Any,
) -> None:
    """超上界只可能是绕过写侧的库外写入：报错，不静默截断（规矩 12 那一族）。

    截断的下场是「榜本来就短」，而它恰是这张表最不该含糊的一件事——榜短意味着归因失效。
    """
    tenant = f.make_tenant(db_session, "other")
    owner = f.make_user(db_session, tenant, "carol")
    qa = f.make_qa_session(db_session, tenant, owner.id)
    answer = f.make_qa_message(db_session, tenant, qa, ordinal=1, role=MessageRole.ASSISTANT.value)
    db_session.flush()
    db_session.add_all(
        QaRetrievalTrace(
            tenant_id=tenant.id,
            message_id=answer.id,
            stage="dense",
            ordinal=slot,
            chunk_id=8000 + slot,
            kept=False,
            truncated=False,
        )
        for slot in range(1, _TRACE_ROW_CEILING + 2)
    )
    db_session.commit()

    with pytest.raises(AssertionError, match="绕过了写侧"):
        read_retrieval_trace(
            db_session,
            tenant_id=int(tenant.id),
            owner_id=int(owner.id),
            message_id=int(answer.id),
        )


def test_a_non_integer_coordinate_is_our_bug_while_overflow_is_a_miss(
    db_session: Any, seeded: tuple[int, int, int]
) -> None:
    """`ValueError`（我方装配错，规矩 21）与越界整数（库外坐标，404）不许同形。

    越界那一发必须落进与跨租户**同一句** 404：SQLite 上 `2**70` 会在绑定参数期抛
    `OverflowError` 长成 500，而真 MySQL 上它匹配空集——两种下场都不是「没有这一条」。
    """
    from kb.core.errors import NotFoundError

    tenant_id, owner_id, _message_id = seeded
    for bad in (True, "12", None, 12.0):
        with pytest.raises(ValueError, match="必须是整数"):
            read_retrieval_trace(
                db_session,
                tenant_id=tenant_id,
                owner_id=owner_id,
                message_id=bad,  # type: ignore[arg-type]
            )
    for out_of_range in (0, -1, 2**70):
        with pytest.raises(NotFoundError) as caught:
            read_retrieval_trace(
                db_session,
                tenant_id=tenant_id,
                owner_id=owner_id,
                message_id=out_of_range,
            )
        assert str(caught.value) == "消息不存在"


# ---------------------------------------------------------- 请求 id 贯通（路线图示意 §3③）


_TURN_REQUEST_ID = "REQ-p8r3t3-0001"


def _turn(db_session: Any, *, request_id: str | None) -> tuple[int, int, int]:
    """一次问答的两行，全走**真写者**。返回 `(tenant_id, owner_id, answer_id)`。

    不裸构造 `QaMessage`：本节的命题是「写者把它带上了」，夹具自己塞一列等于把命题
    换成「夹具会写键值对」——那一格在别的文件里由 `factories` 负责，而它不是本节要证的。
    """
    tenant = f.make_tenant(db_session, "acme")
    owner = f.make_user(db_session, tenant, "alice")
    qa = f.make_qa_session(db_session, tenant, owner.id)
    tenant_id, session_id = int(tenant.id), int(qa.id)
    record_question(
        db_session,
        tenant_id=tenant_id,
        session_id=session_id,
        ordinal=0,
        content="差旅标准是多少？",
        request_id=request_id,
    )
    answer_id = record_answer(
        db_session,
        tenant_id=tenant_id,
        session_id=session_id,
        ordinal=1,
        outcome=_full_outcome(),
        request_id=request_id,
    )
    db_session.flush()
    return tenant_id, int(owner.id), answer_id


def _request_ids(db_session: Any, tenant_id: int) -> list[tuple[str, str | None]]:
    """(role, request_id) 两列的窄读——按会话内序号排，一问一答。"""
    found = db_session.execute(
        select(QaMessage.role, QaMessage.request_id)
        .where(QaMessage.tenant_id == tenant_id)
        .order_by(QaMessage.ordinal)
    ).all()
    return [(str(row[0]), None if row[1] is None else str(row[1])) for row in found]


def test_both_rows_of_a_turn_carry_the_request_id_that_wrote_them(db_session: Any) -> None:
    """两行都盖，不是一行。

    理由是读端那一格：本端点**不判 `role`**（`traces.py` 口径 6），若只答案行有值，那枚
    `null` 就同时说「这是问题行」与「这行没有 id」——两件事压成一格（规矩 10）。盖两行之后
    `null` 只剩一种成因「这一行落地时还没有值」。

    顺带钉住落点：`request_id` 住在 `qa_message` 而**不**在 `qa_retrieval_trace` 上——
    榜是派生数据，一次清表就没了；把「这一条是谁问的」寄存在一张可丢弃的表上，等于让
    清理动作顺手切断与日志的接缝。
    """
    tenant_id, _owner, _answer_id = _turn(db_session, request_id=_TURN_REQUEST_ID)

    assert _request_ids(db_session, tenant_id) == [
        ("user", _TURN_REQUEST_ID),
        ("assistant", _TURN_REQUEST_ID),
    ]


def test_a_turn_written_without_an_id_lands_on_null_not_an_empty_string(db_session: Any) -> None:
    """不传 ⇒ `NULL`。空串会让「没有 id」与「id 是空串」同形，而后者不是本层能产出的东西
    （`ActorContext` 在构造期就拒空串与纯空白）。"""
    tenant_id, _owner, _answer_id = _turn(db_session, request_id=None)

    rows = _request_ids(db_session, tenant_id)
    assert rows == [("user", None), ("assistant", None)]
    assert all(value is None for _role, value in rows)


def test_the_reader_hands_back_the_request_id_of_the_row_it_read(
    db_session: Any,
) -> None:
    """读端交出它：榜只认 `message_id`，而日志只认 `request_id`，两侧没有对方的坐标。

    这一发是「10 分钟定位」那条链的接缝——缺它，运维得先按时刻猜库里哪一行对应日志里那一发。
    """
    tenant_id, owner_id, answer_id = _turn(db_session, request_id=_TURN_REQUEST_ID)
    record_retrieval_trace(
        db_session,
        tenant_id=tenant_id,
        message_id=answer_id,
        outcome=_full_outcome(),
    )

    reading = read_retrieval_trace(
        db_session, tenant_id=tenant_id, owner_id=owner_id, message_id=answer_id
    )

    assert reading.request_id == _TURN_REQUEST_ID
    # 榜照旧在场：加这一格不许动榜的形状（两格互不顶替）
    assert [view.stage for view in reading.stages] == [stage.value for stage in TraceStage]


def test_the_http_wiring_passes_the_turns_request_id_to_both_writers() -> None:
    """结构锚：`api/chat.py` 的两处落库调用各带 `request_id=`。

    行为级用例在 `tests/test_api_chat.py` 之外另有一档（`build_world` 那套），而这里要挡的是
    「接线被人改回不传」——那不传在替身级**不报错**，只在库里静默留 NULL。按 AST 点名参数，
    与 `test_the_trace_writer_opens_no_transaction_of_its_own` 同一取向（**不数文本**：
    本仓 docstring 里成段在讲提交点与请求 id）。
    """
    tree = ast.parse((_SRC_ROOT / "api" / "chat.py").read_text(encoding="utf-8"))
    calls = {
        node.func.id: {keyword.arg for keyword in node.keywords if keyword.arg}
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"record_question", "record_answer"}
    }
    assert set(calls) == {"record_question", "record_answer"}, sorted(calls)
    for name, keywords in calls.items():
        assert "request_id" in keywords, f"{name} 的调用点不再带 request_id"


# ---------------------------------------------------------------- 派生性


#: 可比对的 `qa_message` 列。排除的三格理由**各不相同**，别当噪声：主键在两跑间必然不同；
#: `created_at` 与 `latency_ms` 走真钟。剩下 12 格是「这条答案的内容与账目」，
#: 它们一字不变才是本命题。
_CHAIN_COLUMNS = (
    QaMessage.session_id,
    QaMessage.ordinal,
    QaMessage.role,
    QaMessage.content,
    QaMessage.model,
    QaMessage.requested_model,
    QaMessage.is_degraded,
    QaMessage.refusal_reason,
    QaMessage.degraded_codes,
    QaMessage.citations,
    QaMessage.tokens_input,
    QaMessage.tokens_output,
)


def _answer_snapshot(session: Any) -> list[tuple[str, ...]]:
    rows = session.execute(select(*_CHAIN_COLUMNS).order_by(QaMessage.id)).all()
    return [tuple(str(value) for value in row) for row in rows]


def test_the_answer_chain_is_identical_when_the_trace_writer_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """摘掉写者（等价于这张表根本不存在）后跑同一发问答，落库逐列相同。

    这一发比「清表再跑」更硬：它连「写者被调用了而返回 0」都不放过，且它红在
    「答案链某处读了榜」那种形状上——那正是派生性被破掉的定义。
    两个世界各用一枚子目录：`build_world` 的库文件住在入参目录下，共用 `tmp_path` 会让
    第二跑在**已有数据**上重新 seed 一遍，于是对账变成「与自己的上一轮比」。
    """
    # 摘写者只摘**第一枚世界**：`monkeypatch` 的还原排在本发用例结束，而本发要用同一枚
    # 缝跑两遍。不中途换回真件，第二枚世界也带着空写者，于是「正对照」自己就被摘掉了——
    # 那一格的形状是「对照组红得像实验组」，属正对照失效而不是行为不符。
    import kb.api.chat as chat_module
    import test_api_chat

    real_writer = chat_module.record_retrieval_trace
    monkeypatch.setattr("kb.api.chat.record_retrieval_trace", lambda *_a, **_k: 0)
    silent_dir = tmp_path / "silent"
    normal_dir = tmp_path / "normal"
    silent_dir.mkdir()
    normal_dir.mkdir()

    with test_api_chat.build_world(silent_dir) as world:
        world.arm(0, 1)  # 不 arm 就没有召回，那一轮是拒答 ⇒ 榜为空，对账会红在「本来就没榜」
        assert world.post().status_code == 200
        with world.factory() as session:
            silent = _answer_snapshot(session)
            assert int(session.scalar(select(func.count(QaRetrievalTrace.id))) or 0) == 0

    monkeypatch.setattr("kb.api.chat.record_retrieval_trace", real_writer)
    with test_api_chat.build_world(normal_dir) as world:
        world.arm(0, 1)
        assert world.post().status_code == 200
        with world.factory() as session:
            normal = _answer_snapshot(session)
            # 正对照：不摘写者时榜确实落了行，否则「两跑相同」会红在「根本没榜」上。
            # 这里不写死枚数——真实链路收几档取决于检索替身给了几路命中（`world.arm`），
            # 枚数那一格由下一发用例钉
            assert int(session.scalar(select(func.count(QaRetrievalTrace.id)))) > 0

    assert len(normal) == 2  # 一问一答
    assert normal == silent


def test_a_clearing_of_the_trace_table_leaves_the_next_turn_untouched(tmp_path: Path) -> None:
    """清完整表之后，下一轮问答照常落账且照常写榜——榜没有任何下游依赖。

    与上一发合起来才构成「整段丢弃而不影响答案」：那一发证「答案链不读它」，这一发证
    「删掉它不带走别的东西」（`qa_retrieval_trace.message_id` 的外键是单向的）。
    """
    import test_api_chat

    world_dir = tmp_path / "clearing"
    world_dir.mkdir()
    with test_api_chat.build_world(world_dir) as world:
        world.arm(0, 1)
        assert world.post().status_code == 200
        with world.factory() as session:
            first_rows = int(session.scalar(select(func.count(QaRetrievalTrace.id))) or 0)
            assert first_rows > 0
            session.execute(delete(QaRetrievalTrace))
            session.commit()
            assert int(session.scalar(select(func.count(QaMessage.id)))) == 2
            assert int(session.scalar(select(func.count(QaRetrievalTrace.id)))) == 0

        world.arm(0, 1)
        assert world.post().status_code == 200
        with world.factory() as session:
            second_rows = int(session.scalar(select(func.count(QaRetrievalTrace.id))))
            messages = session.execute(
                select(QaMessage.id, QaMessage.ordinal, QaMessage.role).order_by(QaMessage.id)
            ).all()

        assert second_rows == first_rows, "清表后榜不再写了：说明写侧偷读了本表"
        assert len(messages) == 4
        # 第二轮仍是「一问一答」两行，且序号接着走
        assert [str(row[2]) for row in messages] == ["user", "assistant", "user", "assistant"]


def test_nothing_but_the_wiring_reads_the_trace_table() -> None:
    """结构锚：除 `api/chat.py` 那一处接线之外，答案链上不引用本表。

    点名文件而不是扫全仓：全仓扫会把本表的模型定义与 `tests/` 里的用例也算进来，而那两样
    都在场。`generation/**` 与 `qanswer/{records,reads}.py`、`api/stream.py` 是答案链的其余
    几段——任一命中，「派生数据」那句话就作废。
    """
    markers = ("QaRetrievalTrace", "qa_retrieval_trace", "record_retrieval_trace")
    for relative in (
        "services/qanswer/records.py",
        "services/qanswer/reads.py",
        "api/stream.py",
    ):
        source = (KB_ROOT / relative).read_text(encoding="utf-8")
        assert not [marker for marker in markers if marker in source], f"{relative} 开始读榜了"

    for path in (KB_ROOT / "services" / "generation").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert "QaRetrievalTrace" not in source
        assert "qa_retrieval_trace" not in source

    wiring = (KB_ROOT / "api" / "chat.py").read_text(encoding="utf-8")
    tree = ast.parse(wiring)
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "record_retrieval_trace"
    ]
    assert len(calls) == 1, f"接线处应恰为一处，现量 {len(calls)}"
