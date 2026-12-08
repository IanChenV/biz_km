"""草案值对象：形状错在这里就炸，不许漂到 MySQL 的 strict 模式去炸。

这个模块最容易犯的错是「派生量存成字段」：`char_count` / `token_count` / `text_sha256` 一旦是
字段，短块合并改写 text 之后就会有一处忘重算，而那三列会带着旧值静默入库。所以这里一半的用例
在钉 property，另一半在钉构造期校验（列宽、页码口径、`parent_ordinal < ordinal`）。

`test_the_column_widths_match_the_orm` 是唯一跨层的那条：列宽常量在本层按数值复制而不是 import
`db.models`，否则「列宽」这个事实就有两份定义；复制就必须有人比对，这条断言就是那个比对。
注意分层口径要说准——`ChunkKind` 那条 import **确实**把 SQLAlchemy 带进了 import 图（见
`kb.services.chunking.__init__` 的模块 docstring），成立的是「不建连接、不建表、不读配置也能跑」，
不是「图里没有 SQLAlchemy」。
"""

from __future__ import annotations

import dataclasses
import hashlib
from collections.abc import Callable

import pytest

from kb.db.models.content import Chunk
from kb.db.models.enums import ChunkKind
from kb.services.chunking.config import CHUNK_TEXT_MAX_STORE_BYTES
from kb.services.chunking.draft import (
    HEADING_MAX_CHARS,
    SECTION_PATH_MAX_CHARS,
    ChunkDraft,
    ChunkNote,
    ChunkNoteCode,
    ChunkPlan,
)
from kb.services.chunking.tokens import estimate_token_count


def _draft(**overrides: object) -> ChunkDraft:
    base: dict[str, object] = {
        "ordinal": 0,
        "kind": ChunkKind.TEXT,
        "text": "国内出差需提前三天提交申请。",
        "node_indices": (3,),
        "page_start": 1,
        "page_end": 2,
    }
    return ChunkDraft(**{**base, **overrides})  # type: ignore[arg-type]


def test_derived_quantities_are_computed_from_text() -> None:
    draft = _draft(text="差旅报销制度 amount 1200")

    assert draft.char_count == len(draft.text)
    assert draft.token_count == estimate_token_count(draft.text)
    assert draft.text_bytes == len(draft.text.encode("utf-8"))
    assert draft.text_sha256 == hashlib.sha256(draft.text.encode("utf-8")).hexdigest()


def test_the_derived_quantities_are_not_fields() -> None:
    """存成字段就等于允许「改了 text 忘了重算」，那三列会带着旧值入库。"""
    names = {field.name for field in dataclasses.fields(ChunkDraft)}

    assert {
        "char_count",
        "token_count",
        "text_bytes",
        "text_sha256",
        "is_storable",
    } & names == set()


def test_changing_the_text_recomputes_every_derived_quantity() -> None:
    original = _draft(text="第一版正文")
    rewritten = dataclasses.replace(original, text="第二版正文更长一点")

    assert rewritten.text_sha256 != original.text_sha256
    assert rewritten.char_count == len("第二版正文更长一点")
    assert rewritten.token_count == estimate_token_count("第二版正文更长一点")


def test_the_column_widths_match_the_orm() -> None:
    """常量在本层复制，就必须有人比对：MySQL strict 下越界是插入 500，不是告警。"""
    columns = Chunk.__table__.columns

    assert columns["heading"].type.length == HEADING_MAX_CHARS
    assert columns["section_path"].type.length == SECTION_PATH_MAX_CHARS


def test_the_store_byte_bound_matches_the_orm_column() -> None:
    """`chunk.text` 是 MySQL `TEXT`，容量 65535 **字节**（不是字符）。

    这条断言比的是列型的渲染结果：有人把列改成 `MEDIUMTEXT` / `LONGTEXT` 时这里会红，
    逼着人重看那个常量——字节闸门一旦与实际列宽脱钩，「不可入库」的判定就成了假信号。
    """
    from sqlalchemy.dialects import mysql

    rendered = str(Chunk.__table__.columns["text"].type.compile(dialect=mysql.dialect()))

    assert rendered == "TEXT"
    assert CHUNK_TEXT_MAX_STORE_BYTES == 65_535


@pytest.mark.parametrize(
    ("size", "storable"),
    [(10, True), (65_535, True), (65_536, False), (120_000, False)],
)
def test_is_storable_follows_the_text_byte_count(size: int, storable: bool) -> None:
    """原子单元可以远大于列宽（超长代码块、单行表格），编排层需要一眼能问的布尔。

    边界按 `>` 而不是 `>=`：恰好 65535 字节仍然放得下。写成 `>=` 会把合法块说成不可入库，
    而这条错法只在满格的那一个尺寸上暴露，所以 65_535 与 65_536 都得在表里。
    """
    draft = _draft(text="a" * size)

    assert draft.text_bytes == size
    assert draft.is_storable is storable


def test_summary_counts_the_drafts_that_cannot_be_stored() -> None:
    """`summary()` 是编排层写进 `ingest_job.payload` 的那一份，必须能看出「有几块插不进去」。

    与 `notes` 计数分开：超 Milvus 舒适区的块**处置未知**（本机没测过 Milvus 到底拒不拒），
    超列宽的块是**已知必然失败**——MySQL strict 下照原样 INSERT 就是 1406 → 未映射异常 → 500。
    两个数混成一个就会让编排层把「已知失败」与「待实测的取舍」当成同一件事。
    """
    plan = ChunkPlan(
        drafts=(_draft(ordinal=0, text="a" * 70_000), _draft(ordinal=1, text="正常正文")),
    )

    assert plan.summary()["not_storable"] == 1
    assert ChunkPlan().summary()["not_storable"] == 0


@pytest.mark.parametrize("field", ["heading", "section_path"])
def test_text_longer_than_the_column_is_rejected(field: str) -> None:
    width = HEADING_MAX_CHARS if field == "heading" else SECTION_PATH_MAX_CHARS

    with pytest.raises(ValueError, match=field):
        _draft(**{field: "长" * (width + 1)})
    # 恰好等长是合法的：这条边界必须按字符算，不能按字节（中文一字三字节会误杀）
    assert getattr(_draft(**{field: "长" * width}), field) == "长" * width


@pytest.mark.parametrize("text", ["", "   ", "\n\t ", "　"])
def test_blank_text_is_rejected(text: str) -> None:
    """空块进检索层是纯噪声，而它在 Milvus 里长得与正常块一模一样。"""
    with pytest.raises(ValueError, match="text"):
        _draft(text=text)


@pytest.mark.parametrize("field", ["heading", "section_path"])
def test_blank_but_present_text_is_rejected(field: str) -> None:
    """「没有标题」只有 None 一种写法：空串会让上游分叉出两种判空。"""
    with pytest.raises(ValueError, match=field):
        _draft(**{field: "   "})


def test_negative_ordinal_is_rejected() -> None:
    with pytest.raises(ValueError, match="ordinal"):
        _draft(ordinal=-1)


@pytest.mark.parametrize("parent", [0, 1, 5])
def test_parent_ordinal_must_strictly_precede_the_child(parent: int) -> None:
    """父先于子是构造上防环的唯一手段：编排层按 ordinal 顺序两遍插入才拿得到 parent_id。"""
    with pytest.raises(ValueError, match="parent_ordinal"):
        _draft(ordinal=0, parent_ordinal=parent)


def test_parent_ordinal_none_is_allowed() -> None:
    assert _draft(ordinal=4, parent_ordinal=None).parent_ordinal is None


@pytest.mark.parametrize(
    ("start", "end"), [(0, 3), (-1, 2), (1, 0), (None, 2), (2, None), (0, None)]
)
def test_page_ranges_follow_the_ir_contract(start: int | None, end: int | None) -> None:
    """页码沿用 `ir.py` 的口径：None 或 >=1，且「两个都 None」与「两个都给」是仅有的两种形态。"""
    with pytest.raises(ValueError, match="page"):
        _draft(page_start=start, page_end=end)


def test_a_valid_page_range_is_kept() -> None:
    draft = _draft(page_start=1, page_end=4)

    assert (draft.page_start, draft.page_end) == (1, 4)


def test_a_kind_that_is_not_a_chunk_kind_member_is_rejected() -> None:
    """节点到 kind 的映射只在 `ir.py` 定义一次；这里收字符串就等于允许 P3 重推一遍。"""
    with pytest.raises(ValueError, match="kind"):
        _draft(kind="text")


@pytest.mark.parametrize("indices", [(), (0, 0), (2, 1), (-1,), [0]])
def test_node_indices_must_be_an_ascending_non_empty_tuple(indices: object) -> None:
    """空 tuple 说明这一块凭空出现；乱序说明章节栈跳了；收 list 会让 frozen 变成可变的。"""
    with pytest.raises(ValueError, match="node_indices"):
        _draft(node_indices=indices)  # type: ignore[arg-type]


def test_a_draft_is_hashable_and_immutable() -> None:
    draft = _draft()

    assert {draft, _draft()} == {draft}
    with pytest.raises(dataclasses.FrozenInstanceError):
        draft.text = "改过的"  # type: ignore[misc]


def test_the_note_codes_are_the_documented_two() -> None:
    """加一个没人处置的码，等于让 note 从「留痕」退化成「日志噪声」。"""
    assert {code.value for code in ChunkNoteCode} == {
        "no_retrievable_chunks",
        "over_milvus_text_cap",
    }


def test_a_note_needs_a_code_and_a_reason() -> None:
    note = ChunkNote(
        code=ChunkNoteCode.OVER_MILVUS_TEXT_CAP, detail="第 3 块 13000 字节", ordinal=3
    )

    assert note.ordinal == 3
    with pytest.raises(ValueError, match="detail"):
        ChunkNote(code=ChunkNoteCode.NO_RETRIEVABLE_CHUNKS, detail="  ")
    with pytest.raises(ValueError, match="code"):
        ChunkNote(code="over_milvus_text_cap", detail="第 3 块超闸")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="ordinal"):
        ChunkNote(code=ChunkNoteCode.NO_RETRIEVABLE_CHUNKS, detail="全篇无可检索内容", ordinal=-1)


def test_an_empty_plan_with_a_note_is_legal() -> None:
    """扫描件（只有无 caption 的占位节点）必须能产出「零草案 + 一条 note」，而不是抛错。"""
    plan = ChunkPlan(
        drafts=(),
        notes=(ChunkNote(code=ChunkNoteCode.NO_RETRIEVABLE_CHUNKS, detail="全篇无可检索内容"),),
    )

    assert plan.drafts == ()
    assert len(plan.notes) == 1
    assert len(plan.fingerprint()) == 64


def test_plan_ordinals_must_be_dense_from_zero() -> None:
    """`uq_chunk_version_ordinal` 只保证不重复，稠密从 0 是这一层自己的承诺。"""
    gap = (_draft(ordinal=0), dataclasses.replace(_draft(ordinal=0), ordinal=2))
    offset = (_draft(ordinal=1),)
    duplicated = (_draft(ordinal=0), _draft(ordinal=0))

    for drafts in (gap, offset, duplicated):
        with pytest.raises(ValueError, match="ordinal"):
            ChunkPlan(drafts=drafts)


def test_a_note_cannot_point_past_the_last_draft() -> None:
    plan_notes = (
        ChunkNote(code=ChunkNoteCode.OVER_MILVUS_TEXT_CAP, detail="第 9 块超闸", ordinal=9),
    )

    with pytest.raises(ValueError, match="ordinal"):
        ChunkPlan(drafts=(_draft(ordinal=0),), notes=plan_notes)


def test_the_fingerprint_is_stable_and_order_sensitive() -> None:
    """块序就是 `ordinal`，就是引用展示顺序：同样的内容换个先后必须算不同结果。"""
    first = ChunkPlan(drafts=(_draft(ordinal=0, text="甲"), _draft(ordinal=1, text="乙")))
    swapped = ChunkPlan(drafts=(_draft(ordinal=0, text="乙"), _draft(ordinal=1, text="甲")))
    rebuilt = ChunkPlan(drafts=tuple(first.drafts))

    assert first.fingerprint() == rebuilt.fingerprint()
    assert first.fingerprint() != swapped.fingerprint()
    assert first.fingerprint() == first.fingerprint()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("text", "完全不同的正文"),
        ("kind", ChunkKind.TABLE),
        ("heading", "第一章"),
        ("section_path", "差旅 > 报销"),
        ("page_start", 2),
        ("page_end", 9),
        ("node_indices", (1, 2)),
    ],
)
def test_the_fingerprint_covers_every_draft_field(field: str, value: object) -> None:
    """漏掉任何一个字段，金标准就会对「内容变了」的回归失明。"""
    baseline = ChunkPlan(drafts=(_draft(ordinal=0),)).fingerprint()
    changed = dataclasses.replace(_draft(ordinal=0), **{field: value})

    assert ChunkPlan(drafts=(changed,)).fingerprint() != baseline


def test_the_fingerprint_covers_the_notes() -> None:
    drafts = (_draft(ordinal=0),)
    noted = ChunkPlan(
        drafts=drafts,
        notes=(ChunkNote(code=ChunkNoteCode.NO_RETRIEVABLE_CHUNKS, detail="无可检索内容"),),
    )

    assert noted.fingerprint() != ChunkPlan(drafts=drafts).fingerprint()


def test_the_plan_is_immutable() -> None:
    plan = ChunkPlan(drafts=(_draft(ordinal=0),))

    with pytest.raises(dataclasses.FrozenInstanceError):
        plan.drafts = ()  # type: ignore[misc]


def test_drafts_and_notes_reject_plain_lists() -> None:
    """收 list 会让「不可变」只是注释里的承诺。"""
    for build in (
        lambda: ChunkPlan(drafts=[_draft(ordinal=0)]),  # type: ignore[list-item]
        lambda: ChunkPlan(
            drafts=(), notes=[ChunkNote(code=ChunkNoteCode.NO_RETRIEVABLE_CHUNKS, detail="空")]
        ),  # type: ignore[list-item]
    ):
        with pytest.raises(ValueError):
            build()


def test_a_plan_reports_its_own_shape() -> None:
    """编排层要把它写进 `ingest_job.payload` 与日志，不该自己再数一遍。"""
    plan = ChunkPlan(
        drafts=(
            _draft(ordinal=0, text="第一块"),
            _draft(ordinal=1, kind=ChunkKind.TABLE, text="姓名 部门\n甲 研发"),
        ),
        notes=(
            ChunkNote(code=ChunkNoteCode.OVER_MILVUS_TEXT_CAP, detail="第 1 块超闸", ordinal=1),
        ),
    )

    summary: Callable[[], object] = plan.summary

    assert summary() == {
        "drafts": 2,
        "notes": 1,
        "not_storable": 0,
        "by_kind": {"text": 1, "table": 1},
        "fingerprint": plan.fingerprint(),
    }
