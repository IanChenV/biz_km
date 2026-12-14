"""`qa_session` / `qa_message` 的第一批写者（步 P，服务半边）。

`db/models/qa.py` 的列从 P1 就建好了，而 `src/` 里**零个 ORM 构造点**——这一层补的是写者，
不是列。所以本文件不问「这列怎么建」，只问两件写错不会红的事：**这行的身份从哪来**、
**发往 driver 的那一份参数是不是生产方言认得的形状**。

用例分五族：

1. **会话归属**（`load_qa_session`）：四种下场（不存在 / 跨租户 / 别人的 / 已关闭）必须**同一句
   话同一个码**，否则「会话 id 是否属于别人」变成一个可查询的事实；谓词逐条在场，且**只取 id 列**
   ——`channel` 与 `role` 是枚举列，加载实体会在行加载期对外部取值抛裸 `LookupError`，
   而 `core/errors.py` 只映射 `AppError` ⇒ 用户侧 500（规矩 11）。这一族里那条「脏枚举不炸」
   是窄列读法的**行为**证据，不只是 SQL 文本证据。
2. **取号**（`next_ordinal`）：先锁父行、再回读 `MAX(ordinal)+1`，且是**两条分开的语句**——合并成
   一条就没有锁。序号单调、删一行不回退（`MAX+1` 而非 `count(*)` 的全部理由，SQLite 上真成立）。
   `FOR UPDATE` 在 SQLite 被方言静默丢掉，所以「真的锁住了」只能在真 MySQL 上证
   （`tests/test_api_chat_server.py`），这里断的是**语句形状与谓词带 tenant**。
3. **落库形状**：两行的身份列由调用方显式给（隔离键不走 mixin 默认，规矩 14）；`role` 写的是枚举
   value；答案行的列**只来自 `outcome.column_values()`**（库里读到的必须逐列等于那个投影，
   本文件不抄第二份清单）。
4. **`degraded_codes` / `citations` 落的是 `outcome.column_values()` 本身**（前提 6 的透传面）。
   断的是绑定参数而不是读回值，且判据是「绑定的值等于那个投影」而不是「列出现在 INSERT 里」——
   那两列 `default=list` 且无 `server_default`，ORM 会自己把它填成 `[]`，后者证不到透传。
   空账落 `[]` 不是 NULL：「没有降级」与「没记账」必须分得开。
5. **观测四格**（`build_sink_callbacks`）：字段名逐字等于 `answer()` 的观测关键字，且四格各自
   钉着**对的那个事件名**。后者只能按发出的行量——`sink_for` 把事件名折进闭包，
   「把引用丢弃发成答案账」类型完全合法，产出的是字段对不上号的垃圾。

**提交边界**在每一族里顺带断：`session.commit()` 在 SQL 层就是一条 COMMIT，藏不住，
而 HTTP 侧的提交点只有两处（规矩 5），本层不许是第三处。
"""

from __future__ import annotations

import contextlib
import inspect
import io
import json
import re
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

import factories as f
from kb.core.errors import NotFoundError
from kb.db.models import QaMessage, QaSession, Tenant, User
from kb.db.models.enums import MessageRole, SessionChannel
from kb.llm.call import CallReport
from kb.llm.embeddings import BatchReport
from kb.services.generation.answer import answer
from kb.services.generation.outcome import (
    AnswerCitation,
    AnswerOutcome,
    RefusalReason,
)
from kb.services.qanswer.records import (
    SESSION_TITLE_MAX_CHARS,
    build_sink_callbacks,
    load_qa_session,
    next_ordinal,
    open_qa_session,
    record_answer,
    record_question,
    touch_qa_session,
)
from kb.services.retrieval.citations import Dropped, DropReason
from sql_trace_support import (
    flat_parameters,
    only_update,
    traced,
    transaction_verdicts,
    update_setting,
    where_clause,
)

#: `INSERT INTO qa_message (a, b, ...) VALUES (?, ...)` 的列清单。取第一个括号组而不是
#: 按 `(` 切：列名里将来若出现函数默认（`now()` 一类）就会切错，正则只认「VALUES 之前那段」。
_INSERT_COLUMNS = re.compile(r"\(([^)]*)\)\s*VALUES", re.IGNORECASE)


def _message_insert(captured: list[tuple[str, Any]]) -> tuple[str, Any]:
    """追踪到的语句里那条 `qa_message` 的 INSERT，且**恰好一发**。

    「恰好一发」是断言而不是前提：`record_answer` 里混进第二次插入（同一行既走一次显式 add 又
    被别处 flush 出来）是真实发生过的形状，而它读回来完全正确——只有数语句才看得见。
    """
    inserts = [
        item for item in captured if item[0].lstrip().upper().startswith("INSERT INTO QA_MESSAGE")
    ]
    assert len(inserts) == 1, [item[0] for item in inserts]
    return inserts[0]


def _insert_columns(statement: str) -> list[str]:
    groups = _INSERT_COLUMNS.findall(statement)
    assert groups, statement
    return [piece.strip() for piece in groups[0].split(",")]


def _seed(db_session: Session, slug: str = "acme") -> tuple[Tenant, User]:
    tenant = f.make_tenant(db_session, slug)
    user = f.make_user(db_session, tenant, "alice")
    db_session.commit()
    return tenant, user


def _open(
    db_session: Session,
    tenant: Tenant,
    owner: User,
    *,
    profile_id: str | None = None,
    kb_ids: tuple[int, ...] = (7,),
    title_seed: str = "差旅报销标准",
) -> int:
    return open_qa_session(
        db_session,
        tenant_id=int(tenant.id),
        owner_id=owner.id and int(owner.id),
        profile_id=profile_id,
        kb_ids=kb_ids,
        title_seed=title_seed,
    )


def _outcome(**overrides: object) -> AnswerOutcome:
    """一条**降级过、带引用**的账：两列都非空，才看得出透传的是什么形状。"""
    base: dict[str, Any] = {
        "content": "国内出差需提前一周申请 [1]。",
        "citations": (
            AnswerCitation(
                number=1,
                chunk_id=11,
                document_id=21,
                version_id=31,
                ordinal=2,
                title="差旅制度",
                kind="markdown",
            ),
        ),
        "requested_model": "qwen-plus",
        "model": "qwen-turbo",
        "degraded_codes": ("model_fallback",),
        "tokens_input": 120,
        "tokens_output": 30,
        "latency_ms": 900,
    }
    base.update(overrides)
    return AnswerOutcome(**base)


def _emitted(action: Callable[[], object]) -> list[dict[str, Any]]:
    """跑一个动作，把 stdout 的 JSON 行**真解析**回来。

    与 `test_observability_wiring.py` 同名量具同一判据（不读原始串、不做 `in` 判定），
    但没有跨文件复用：那一份与它的 `_plant` / `_answer` 绑在一起，抽出来会拖进一整文件。
    """
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        action()
    return [json.loads(line) for line in buffer.getvalue().splitlines() if line.strip()]


# ------------------------------------------------------------- 会话归属


def test_load_accepts_the_owner_and_returns_the_same_id(db_session: Session) -> None:
    tenant, owner = _seed(db_session)
    session_id = _open(db_session, tenant, owner)
    db_session.commit()

    passed = load_qa_session(
        db_session, tenant_id=int(tenant.id), owner_id=int(owner.id), session_id=session_id
    )
    assert passed == session_id


@pytest.mark.parametrize("case", ["missing", "other_tenant", "other_owner", "closed"])
def test_the_four_ways_a_session_is_not_yours_share_one_message(
    db_session: Session, case: str
) -> None:
    """四种下场逐字同句同码。

    分开写就交付一个可查询的事实：「这个 id 存在但不属于你」与「这个 id 不存在」在响应上必须
    同形，会话 id 才不可枚举。与 `docs/progress/p6-round2-readings.md` 那笔存在性预言机同一族
     （销账属 `docs/progress/p6-round3.md` 的步 R）。
    """
    tenant, owner = _seed(db_session)
    other_tenant, other_user = _seed(db_session, "other")
    session_id = _open(db_session, tenant, owner)
    if case == "closed":
        db_session.execute(
            update(QaSession).where(QaSession.id == session_id).values(is_closed=True)
        )
    db_session.commit()

    targets: dict[str, tuple[int, int, int]] = {
        "missing": (int(tenant.id), int(owner.id), session_id + 9_999),
        "other_tenant": (int(other_tenant.id), int(other_user.id), session_id),
        "other_owner": (int(tenant.id), int(other_user.id), session_id),
        "closed": (int(tenant.id), int(owner.id), session_id),
    }
    tenant_id, owner_id, target = targets[case]

    with pytest.raises(NotFoundError) as caught:
        load_qa_session(db_session, tenant_id=tenant_id, owner_id=owner_id, session_id=target)

    assert str(caught.value) == "会话不存在"
    assert caught.value.http_status == 404


def test_load_reads_only_the_id_column_so_a_dirty_enum_cannot_blast_a_500(
    db_session: Session,
) -> None:
    """规矩 11 的**行为**证据：把 `channel` 改成枚举外的值，归属判定照样过。

    加载实体（`select(QaSession).where(...)`）会在行加载期把那个字符串折成枚举成员并抛裸
    `LookupError`，而它不是 `AppError` ⇒ 用户侧 500。窄列取数根本不碰那一列，所以这条断的
    不是「异常被接住了」，而是「异常没机会发生」。
    """
    tenant, owner = _seed(db_session)
    session_id = _open(db_session, tenant, owner)
    db_session.execute(update(QaSession).where(QaSession.id == session_id).values(channel="weird"))
    db_session.commit()

    assert (
        load_qa_session(
            db_session, tenant_id=int(tenant.id), owner_id=int(owner.id), session_id=session_id
        )
        == session_id
    )


def test_load_predicate_carries_tenant_owner_and_openness(db_session: Session) -> None:
    """只 SELECT 主键，且三个谓词都在场。

    丢掉 `tenant_id` 那一格在替身级看不出来（owner 恰好同 id 时行为一致），但它是越权路径本身
    ——规矩 14：隔离键不能只靠 owner 推。
    """
    tenant, owner = _seed(db_session)
    session_id = _open(db_session, tenant, owner)
    tenant_id, owner_id = int(tenant.id), int(owner.id)
    db_session.commit()

    with traced(db_session) as captured:
        load_qa_session(db_session, tenant_id=tenant_id, owner_id=owner_id, session_id=session_id)

    statement = captured[0][0].upper()
    assert "SELECT QA_SESSION.ID" in statement
    assert "QA_SESSION.CHANNEL" not in statement
    assert "QA_SESSION.ROLE" not in statement
    for needle in ("TENANT_ID", "OWNER_ID", "IS_CLOSED"):
        assert needle in statement, statement


# ------------------------------------------------------------------ 取号


def test_next_ordinal_locks_the_parent_before_reading(db_session: Session) -> None:
    """锁与回读是**两条**语句，且先锁后读。

    合进一条就没有锁（`MAX(ordinal)` 的子查询挡不住另一个事务算出同一个数）。这里只能断形状：
    SQLite 把 `FOR UPDATE` 静默丢掉，真锁的语义归 `test_api_chat_server.py` 的真 MySQL 那一发。
    """
    tenant, owner = _seed(db_session)
    session_id = _open(db_session, tenant, owner)
    tenant_id = int(tenant.id)
    db_session.commit()

    # `tenant_id` 在 `traced` 之前取：commit 会过期 ORM 对象，进块后再读 `.id` 会先追一条
    # `SELECT TENANT.…`，把「恰好两条」数错成三条——那是量具的噪声，不是被测代码的行为。
    with traced(db_session) as captured:
        next_ordinal(db_session, tenant_id=tenant_id, session_id=session_id)

    statements = [item[0].upper() for item in captured]
    assert len(statements) == 2, f"期望「先锁后读」两条语句，实得 {statements}"
    lock, read = statements
    assert "FROM QA_SESSION" in lock and "QA_MESSAGE" not in lock
    assert "MAX(QA_MESSAGE.ORDINAL)" in read
    assert all("TENANT_ID" in line for line in (lock, read)), statements


@pytest.mark.parametrize("turns", [0, 1, 2, 5])
def test_ordinal_counts_both_rows_of_every_turn(db_session: Session, turns: int) -> None:
    """一问一答占两个序号，所以 N 轮之后取到 `2N`。

    钉的是「问题行也占号」——漏算任何一行，下一轮就在 `(session_id, ordinal)` 唯一约束上撞死，
    而那是一条 IntegrityError（500），不是一条好读的冲突。
    """
    tenant, owner = _seed(db_session)
    session_id = _open(db_session, tenant, owner)
    for _ in range(turns):
        ordinal = next_ordinal(db_session, tenant_id=int(tenant.id), session_id=session_id)
        record_question(
            db_session,
            tenant_id=int(tenant.id),
            session_id=session_id,
            ordinal=ordinal,
            content="问",
        )
        record_answer(
            db_session,
            tenant_id=int(tenant.id),
            session_id=session_id,
            ordinal=ordinal + 1,
            outcome=_outcome(),
        )
    db_session.commit()

    assert next_ordinal(db_session, tenant_id=int(tenant.id), session_id=session_id) == turns * 2


def test_ordinal_never_walks_back_after_a_delete(db_session: Session) -> None:
    """删掉中间一行后 `count(*)` 会顶到**已存在的序号**上，而 `MAX+1` 不会。

    删全部是量不出这件事的（`count` 与 `MAX` 一起归零，两种写法都对）。所以这里留 0 与 1 两行、
    删掉 0：`count(*)` 给出 1，而 1 那一行还在，下一发就在 `(session_id, ordinal)` 唯一约束上撞死。
    """
    tenant, owner = _seed(db_session)
    session_id = _open(db_session, tenant, owner)
    tenant_id = int(tenant.id)
    for ordinal in (0, 1):
        record_question(
            db_session,
            tenant_id=tenant_id,
            session_id=session_id,
            ordinal=ordinal,
            content=f"问{ordinal}",
        )
    db_session.commit()
    db_session.execute(
        delete(QaMessage).where(QaMessage.session_id == session_id, QaMessage.ordinal == 0)
    )
    db_session.commit()

    assert next_ordinal(db_session, tenant_id=tenant_id, session_id=session_id) == 2


def test_next_ordinal_is_scoped_to_one_session(db_session: Session) -> None:
    """别的会话的消息不许把本会话的号顶上去——`MAX` 的谓词少一格就是这个后果。"""
    tenant, owner = _seed(db_session)
    mine = _open(db_session, tenant, owner)
    theirs = _open(db_session, tenant, owner)
    db_session.commit()
    for ordinal in (0, 1):
        record_question(
            db_session,
            tenant_id=int(tenant.id),
            session_id=theirs,
            ordinal=ordinal,
            content="别人的行",
        )
    db_session.commit()

    assert next_ordinal(db_session, tenant_id=int(tenant.id), session_id=mine) == 0


# ---------------------------------------------------------------- 落库形状


def test_open_session_snapshots_profile_kbs_and_channel(db_session: Session) -> None:
    """会话行存的是**快照**：事后改档位或改库绑定，不能改写这次问答的成因。"""
    tenant, owner = _seed(db_session)
    _open(db_session, tenant, owner, profile_id="strict", kb_ids=(3, 5, 7), title_seed="报销")
    db_session.commit()

    row = db_session.execute(
        select(
            QaSession.channel,
            QaSession.owner_id,
            QaSession.profile_id,
            QaSession.kb_ids,
            QaSession.title,
            QaSession.is_closed,
        )
    ).one()
    assert row == (SessionChannel.WEB.value, int(owner.id), "strict", [3, 5, 7], "报销", False)


def test_open_session_clamps_the_title_before_the_insert(db_session: Session) -> None:
    """截断在写侧做。留到 INSERT 才撞 MySQL 1406，那次报错发生在「问答落库」上而不是
    「标题太长」上，而后者才是调用方能改的东西。"""
    tenant, owner = _seed(db_session)
    _open(db_session, tenant, owner, title_seed="问" * (SESSION_TITLE_MAX_CHARS + 40))
    db_session.commit()

    assert db_session.scalar(select(QaSession.title)) == "问" * SESSION_TITLE_MAX_CHARS


def test_question_row_is_the_user_role(db_session: Session) -> None:
    """`meta.message_id` 用的就是这个 id，所以角色必须是人那一行。

    生成侧的列（模型名、降级码、引用、拒答因）在人那一行上**一律不写**：把 `model` 写成空串
    与写成 NULL 说的是两件事（`outcome.py` 口径 2）。`degraded_codes` / `citations` 两格
    `record_question` 显式给了 `[]`，所以这里读回来是空列表而不是 None——不是靠列默认兜的。
    """
    tenant, owner = _seed(db_session)
    session_id = _open(db_session, tenant, owner)
    message_id = record_question(
        db_session,
        tenant_id=int(tenant.id),
        session_id=session_id,
        ordinal=0,
        content="标准是什么",
    )
    db_session.commit()

    row = db_session.get(QaMessage, message_id)
    assert row is not None
    assert row.role == MessageRole.USER.value
    assert row.content == "标准是什么"
    assert row.degraded_codes == []
    assert row.citations == []
    assert row.model is None and row.refusal_reason is None


def test_answer_row_copies_every_column_from_the_outcome(db_session: Session) -> None:
    """列的唯一来源是 `outcome.column_values()`，本层只补身份列。

    断的是「库里读到的 == 账目对象的投影」而不是抄第二份清单——抄的那一份会在加列时静默落后，
    而「答案账落全了没有」正是 `degraded_codes` 这类列存在的意义。
    """
    tenant, owner = _seed(db_session)
    session_id = _open(db_session, tenant, owner)
    outcome = _outcome()
    message_id = record_answer(
        db_session,
        tenant_id=int(tenant.id),
        session_id=session_id,
        ordinal=1,
        outcome=outcome,
    )
    db_session.commit()

    row = db_session.get(QaMessage, message_id)
    assert row is not None
    for column, expected in outcome.column_values().items():
        assert getattr(row, column) == expected, f"{column} 落库值与账目不一致"
    assert row.role == MessageRole.ASSISTANT.value
    assert row.ordinal == 1
    assert row.session_id == session_id
    assert row.tenant_id == int(tenant.id)


@pytest.mark.parametrize("column", ["degraded_codes", "citations"])
@pytest.mark.parametrize("state", ["loaded", "empty"])
def test_the_json_columns_travel_as_arrays_even_when_empty(
    db_session: Session, column: str, state: str
) -> None:
    """按**发往 driver 的参数**断：落进去的是那个投影本身，且空账落 `[]` 不是 NULL。

    第一档（有值）才是「透传」的证据。`qa_message` 那两列是 `default=list` 且**无
    `server_default`**（MySQL 8.4 的 JSON 列不接受字面量 DEFAULT），所以「列出现在 INSERT 里」
    本身什么都证不到——ORM 会用 Python 侧默认把它填成 `[]`，漏透传与填对两边都在列清单里。
    判据是「绑定的值 == `outcome.column_values()[列]`」：把透传改成 `[]`，`loaded` 那一档当场红。

    第二档（空账）断 `[]` 而不是 NULL：「这次没有降级」与「这一列没记账」是两个事实，
    合成就再也问不出「是结算没写还是真没有」。真 MySQL 上那一列非 NULL 的读数归
    `tests/test_api_chat_server.py`（本文件在 SQLite 上，只能证形状）。

    两条实测（2026-12-13）：(a) 绑定参数是**已序列化的 JSON 串**而不是 Python list——
    SQLAlchemy 的 JSON 类型在 bind 期就 `json.dumps`，`before_cursor_execute` 看到的是
    `'[{"number": 1}]'`，直断 `isinstance(list)` 是恒假断言；(b) 同理**元组与列表在串上不可分辨**，
    所以「交的是 list 而不是 tuple」这条钉在这里钉不住，它由
    `tests/test_generation_outcome.py` 在唯一的产出方 `column_values()` 上钉。
    """
    tenant, owner = _seed(db_session)
    session_id = _open(db_session, tenant, owner)
    outcome = _outcome() if state == "loaded" else _outcome(degraded_codes=(), citations=())

    with traced(db_session) as captured:
        record_answer(
            db_session,
            tenant_id=int(tenant.id),
            session_id=session_id,
            ordinal=1,
            outcome=outcome,
        )

    statement, parameters = _message_insert(captured)
    columns = _insert_columns(statement)
    assert column in columns, f"{column} 没进 INSERT 列清单"

    bound = flat_parameters(parameters)[columns.index(column)]
    assert isinstance(bound, str), f"JSON 列没被序列化：{bound!r}"
    decoded = json.loads(bound)
    assert isinstance(decoded, list), bound
    assert decoded == json.loads(json.dumps(outcome.column_values()[column])), bound


def test_record_answer_refreshes_only_last_message_at_on_the_session(
    db_session: Session,
) -> None:
    """排序键走批量 UPDATE 而不是加载实体改属性——后者会读 `channel`（口径 2）。"""
    tenant, owner = _seed(db_session)
    session_id = _open(db_session, tenant, owner)
    tenant_id = int(tenant.id)
    db_session.commit()

    with traced(db_session) as captured:
        record_answer(
            db_session,
            tenant_id=tenant_id,
            session_id=session_id,
            ordinal=0,
            outcome=_outcome(),
        )

    statement, parameters = only_update(captured, "qa_session", "last_message_at")
    assert update_setting(statement) == {"last_message_at", "updated_at"}
    assert "TENANT_ID" in where_clause(statement).upper()
    assert tenant_id in flat_parameters(parameters)


def test_touch_leaves_a_foreign_tenant_session_alone(db_session: Session) -> None:
    """谓词带 tenant：凭一个整数改别人会话的排序键，是这一层唯一的跨租户写路径。"""
    tenant, _owner = _seed(db_session)
    other_tenant, other_owner = _seed(db_session, "other")
    theirs = _open(db_session, other_tenant, other_owner)
    before = db_session.scalar(select(QaSession.last_message_at).where(QaSession.id == theirs))
    db_session.commit()

    touch_qa_session(db_session, tenant_id=int(tenant.id), session_id=theirs)
    db_session.commit()

    after = db_session.scalar(select(QaSession.last_message_at).where(QaSession.id == theirs))
    assert after == before


# ------------------------------------------------------------ 观测四格


def test_the_four_sinks_are_the_observation_kwargs_of_answer() -> None:
    """字段名必须逐字是 `answer()` 的关键字参数。

    端点写的是 `answer(**sinks.as_kwargs())`，所以「漏接一格」在类型上是合法的、在看板上才现形
    （问答数 > 答案数，而那个差额恰恰是最该看的样本）。这条在收集期就红，不用先跑一次问答。
    """
    sinks = build_sink_callbacks()
    kwargs = sinks.as_kwargs()

    assert list(kwargs) == ["on_call", "on_answer", "on_drop", "on_embed"]
    assert set(kwargs) <= set(inspect.signature(answer).parameters)


def test_each_sink_is_bound_to_its_own_event_name() -> None:
    """四格按**发出的行**量事件名，不看闭包变量。

    绑错一格（`on_drop=sink_for(EventName.ANSWER)`）类型完全合法、当场不报错，要等到有人按
    `citation_drop` 建看板才发现它是空的——而 `rules/generation.md` 说这一族最坏的写法是
    「按字段名撞对了另一格」。逐条真发一遍是唯一读得到事件名的量法。
    """
    sinks = build_sink_callbacks()
    call = CallReport(model="qwen-plus", attempt=1, kind=None, action=None, waited_ms=0)
    outcomes = {
        "on_call": lambda: sinks.on_call(call),
        "on_answer": lambda: sinks.on_answer(_outcome()),
        "on_drop": lambda: sinks.on_drop(
            Dropped(chunk_id=11, reason=DropReason.ACL_REVOKED, document_id=21)
        ),
        "on_embed": lambda: sinks.on_embed(BatchReport(batch_index=0, batch_size=1, call=call)),
    }
    expected = {
        "on_call": "model_call",
        "on_answer": "answer",
        "on_drop": "citation_drop",
        "on_embed": "embed_batch",
    }

    for slot, action in outcomes.items():
        rows = _emitted(action)
        assert [row["event"] for row in rows] == [expected[slot]], slot


def test_the_service_layer_never_commits(db_session: Session) -> None:
    """提交点在 `api/chat.py` 的线程里（规矩 5 的两处之一），本层出现 COMMIT 就是第三处。"""
    tenant, owner = _seed(db_session)

    with traced(db_session) as captured:
        session_id = _open(db_session, tenant, owner)
        ordinal = next_ordinal(db_session, tenant_id=int(tenant.id), session_id=session_id)
        record_question(
            db_session,
            tenant_id=int(tenant.id),
            session_id=session_id,
            ordinal=ordinal,
            content="问",
        )
        record_answer(
            db_session,
            tenant_id=int(tenant.id),
            session_id=session_id,
            ordinal=ordinal + 1,
            outcome=_outcome(
                refusal_reason=RefusalReason.NO_RELEVANT_SOURCES,
                citations=(),
                content="",
            ),
        )

    assert transaction_verdicts(captured) == []
