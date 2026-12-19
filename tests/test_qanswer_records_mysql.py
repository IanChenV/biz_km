"""同一会话两发问答撞 `next_ordinal` 在真 MySQL 8.4 上的读数（默认 skip）。

对上 `docs/progress/p6-round2.md:203-225` 在册那条「同一会话两发撞 `next_ordinal` 的父行锁」。
被测的是 `services/qanswer/records.py` 口径 3 那句主张：

    序号靠回读，不靠 rowcount，也不靠 +1 猜……**锁是这条的正确性来源**——没有它，同一会话的两个
    并发请求会算出同一个序号，然后其中一发在 (session_id, ordinal) 唯一约束上撞死。

**这句在真库上要拆成两问，本文件逐问给读数**：锁**序列化**了写者（第 1 格：B 真等过 A 的提交，
醒来拿到 1，不撞死）；但序列化**不等于回读拿到新值**（第 2 格：本事务若先建立了一致读视图，
`FOR UPDATE` 到手之后那句 `MAX(ordinal)` 仍读旧快照，于是照样撞 1062）。第二格不是抬杠——它是
「以后谁想在同一事务里先读点别的再加锁」的正确性前提，而今天没有任何用例或注释写着这件事：
`api/chat.py:_settle_turn` 恰好把 `next_ordinal` 放在该事务的**第一条语句**，所以生产路径安全，
而安全的原因是**语句次序**而不是设计。第 3 格把承重的那一件事量出来：换成 READ COMMITTED，
同样的交错不复现——所以那笔账挂在 REPEATABLE READ 上，不在锁上。

**为什么必须是真库。** SQLite 静默丢掉 `FOR UPDATE`（全仓口径，见 `rules/workers.md`），并且它是
**库级写锁**：「A 按住一个会话行、B 去打另一个会话」在 SQLite 上表现为 B 等 busy timeout 后报
`database is locked`，与真库的**行级**语义正好相反。所以 `tests/test_qanswer_records.py` 只能证
「语句里有那一段加锁」，证不了锁的效力。

跑法（只有 MySQL 必须真。**库名那一格是占位**：本文件不建表也不迁移，要指一枚**已在 head**
的 scratch 库——2026-12-14 那批读数用的 `kb_p6r4` 自 2026-12-19 起已不在主栈，在册清单与
口径见 `.claude/rules/environment.md`「主栈在册库清单」一节）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \\
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=<已在 head 的 scratch 库> \\
      uv run pytest tests/test_qanswer_records_mysql.py -q --no-cov
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from typing import NamedTuple

import pytest
from sqlalchemy import create_engine, delete, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

import factories as f
from kb.db.models import QaMessage, QaSession, Tenant
from kb.services.qanswer.records import (
    next_ordinal,
    open_qa_session,
    record_question,
)
from mysql_race_support import SessionBook, ThreadCall, mysql8_engine

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

#: 会话所属租户。这里自己构造 Tenant 而不是用 `factories.make_tenant`，为的是那两个 id 是确定的
#: ——清场那两句 DELETE 需要有明确的靶子，不能靠「本用例建过的那几个」（跨用例拿不到）
_TENANT = 990_103
#: 第 6 格用的「别人的」租户：越权形状需要一个**真实存在**的第二租户，不能只靠一个假 id
_OTHER_TENANT = 990_104

#: 防挂死（与 `test_ingest_hop_race_mysql.py` 同一取舍）：InnoDB 默认 50 秒，压到 2 秒后
#: 「谁把锁语义改坏了」表现为一条干净的 1205 而不是门禁停住
_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

#: A 按住父行的时长（生产里这把锁横跨整段生成，量级是秒），同时是「B 至少等这么久」的下界来源
_HOLD_SECONDS = 0.6

#: 「它没等」的上界：远小于 `_LOCK_WAIT_SECONDS`，也远大于同进程一次往返的耗时
_NO_WAIT_SECONDS = 0.4

_QUESTION = "差旅报销的时限是多久"


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    eng = mysql8_engine(lock_wait_seconds=_LOCK_WAIT_SECONDS, statement=_LOCK_WAIT_STATEMENT)
    _wipe(eng)
    yield eng
    _wipe(eng)
    eng.dispose()


@pytest.fixture()
def sessions(engine: Engine) -> Iterator[SessionBook]:
    book = SessionBook(engine)
    _wipe(engine)
    yield book
    book.close_all()
    _wipe(engine)


def _wipe(eng: Engine) -> None:
    """按外键次序清场，只按那两个租户删——别家的库与租户一个字都不碰。"""
    with eng.begin() as conn:
        # 三个表名是本文件写死的字面量，不是外来输入
        for table in ("qa_message", "qa_session", "user"):
            conn.execute(
                text(f"delete from {table} where tenant_id in (:a, :b)"),
                {"a": _TENANT, "b": _OTHER_TENANT},
            )
        conn.execute(
            text("delete from tenant where id in (:a, :b)"),
            {"a": _TENANT, "b": _OTHER_TENANT},
        )


class _Seeded(NamedTuple):
    """种出来的三个坐标。`owner_id` 在场是因为第 5 格要在同一租户下再开一个会话。"""

    tenant_id: int
    owner_id: int
    session_id: int


def _seed(sessions: SessionBook, *, tenant_id: int = _TENANT, slug: str = "qrace") -> _Seeded:
    """种一个租户 + 一个用户 + **一个已提交的会话**。

    必须提交：另一条连接看不见未提交的行，而本文件全部格子都依赖「对面看得见」。
    会话由生产函数 `open_qa_session` 开——它同时是 `qa_session` 的第一个写者，本文件不另搓形状。
    """
    session = sessions.make()
    tenant = Tenant(id=tenant_id, name=f"并发族复核 {slug}", slug=slug)
    session.add(tenant)
    session.flush()
    owner_id = int(f.make_user(session, tenant, "alice").id or 0)
    session_id = open_qa_session(
        session,
        tenant_id=tenant_id,
        owner_id=owner_id,
        profile_id=None,
        kb_ids=(7,),
        title_seed=_QUESTION,
    )
    session.commit()
    return _Seeded(tenant_id=tenant_id, owner_id=owner_id, session_id=int(session_id))


def _turn(session: Session, seeded: _Seeded) -> int:
    """生产那一发的三步：加锁 → 回读 → 写问题行 → 提交。回它拿到的序号。

    没有答案行：`record_answer` 要 `AnswerOutcome`，而本文件审的是序号那一问。
    """
    ordinal = next_ordinal(session, tenant_id=seeded.tenant_id, session_id=seeded.session_id)
    record_question(
        session,
        tenant_id=seeded.tenant_id,
        session_id=seeded.session_id,
        ordinal=ordinal,
        content=_QUESTION,
    )
    session.commit()
    return ordinal


def _hold_parent(sessions: SessionBook, seeded: _Seeded) -> tuple[Session, int]:
    """开一发**按住父会话行不提交**的事务（生产里这把锁横跨整段生成）。"""
    session = sessions.make()
    ordinal = next_ordinal(session, tenant_id=seeded.tenant_id, session_id=seeded.session_id)
    record_question(
        session,
        tenant_id=seeded.tenant_id,
        session_id=seeded.session_id,
        ordinal=ordinal,
        content=_QUESTION,
    )
    return session, ordinal


def _ordinals(sessions: SessionBook, session_id: int) -> list[int]:
    """新连接回读本会话的序号列。窄读，不碰 `role` 那个枚举列（规矩 11 同一条理由）。"""
    probe = sessions.make()
    try:
        rows = probe.scalars(
            select(QaMessage.ordinal)
            .where(QaMessage.session_id == session_id)
            .order_by(QaMessage.ordinal)
        ).all()
        return list(rows)
    finally:
        sessions.forget(probe)


def _open_another(sessions: SessionBook, seeded: _Seeded) -> int:
    """同一租户、同一用户下的**第二个会话**，回它的 id（已提交）。"""
    opener = sessions.make()
    session_id = open_qa_session(
        opener,
        tenant_id=seeded.tenant_id,
        owner_id=seeded.owner_id,
        profile_id=None,
        kb_ids=(8,),
        title_seed=_QUESTION,
    )
    opener.commit()
    return int(session_id)


def test_two_turns_on_one_session_take_consecutive_ordinals_under_the_real_lock(
    sessions: SessionBook,
) -> None:
    """第 1 格：A 按住父行，B 的 `next_ordinal` 是**等**而不是抄一份旧值——序号 0 与 1，不撞死。

    这是口径 3「锁是正确性来源」的正向读数。**耗时那一问是承重的**：没有它，「B 立刻拿到 1」
    与「B 等过锁才拿到 1」不可区分，而前者意味着锁根本没生效（只是这次运气好没撞）。
    B 的 Session 在主线程建好再交给线程——`SessionBook` 的台账不是线程安全的。
    """
    seeded = _seed(sessions)
    holder, held = _hold_parent(sessions, seeded)
    assert held == 0

    rival = ThreadCall(lambda: _turn(sessions.make(), seeded), name="ordinal-rival").start()
    time.sleep(_HOLD_SECONDS)
    holder.commit()
    rival.finish()

    assert rival.error is None, f"B 那一发不是等锁，是直接失败：{rival.error!r}"
    assert rival.value == 1, f"锁没序列化：B 拿到了 {rival.value}，与 A 同一档"
    assert rival.elapsed >= _HOLD_SECONDS, (
        f"B 只用了 {rival.elapsed:.2f}s，比 A 按住的时间还短：它没在这把锁上排队"
    )
    assert _ordinals(sessions, seeded.session_id) == [0, 1]


def test_a_read_view_opened_before_the_lock_still_collides_on_the_unique_index(
    sessions: SessionBook,
) -> None:
    """第 2 格：`FOR UPDATE` 到手，不等于 `MAX(ordinal)` 拿到新值——视图先建立就撞 1062。

    次序：B 先做一次**普通 SELECT**（一致读视图在这一句建立），A 再完成整发并提交，B 随后调
    `next_ordinal`。B 的加锁读必然成功（A 已提交、锁已释放），但紧接着那句 `MAX` 是**快照读**，
    读的是视图建立那一刻的世界——里面还没有 A 那行。于是 B 又算出 0，插入撞
    `uq_qa_message_session_ordinal`。

    读数要说白的两件事：(1) 「锁是正确性来源」有一句未写出的前提——本事务在拿锁之前不得已经
    建立一致读视图；今天的安全来自 `_settle_turn` 把 `next_ordinal` 放在第一条语句。(2) 唯一约束
    真的是兜底而不是摆设：它会红，红的是 1062，而不是静默留下两行同序号。
    谁要是为了「让调用方先读点别的」把一句 SELECT 挪到 `next_ordinal` 前面，这一格就是它的闸。
    """
    seeded = _seed(sessions)
    holder, _ = _hold_parent(sessions, seeded)

    early = sessions.make()
    opened = early.execute(
        select(QaSession.id).where(
            QaSession.id == seeded.session_id, QaSession.tenant_id == seeded.tenant_id
        )
    ).scalar_one()
    assert opened == seeded.session_id

    holder.commit()

    ordinal = next_ordinal(early, tenant_id=seeded.tenant_id, session_id=seeded.session_id)
    assert ordinal == 0, (
        f"锁到手后读到的是新快照（ordinal={ordinal}）：那句「视图先建立就撞」的主张要改"
    )
    with pytest.raises(IntegrityError) as raised:
        record_question(
            early,
            tenant_id=seeded.tenant_id,
            session_id=seeded.session_id,
            ordinal=ordinal,
            content=_QUESTION,
        )
    assert "uq_qa_message_session_ordinal" in str(raised.value), (
        f"撞的不是那条唯一索引，本格的靶子变了：{raised.value}"
    )
    assert _ordinals(sessions, seeded.session_id) == [0]


def test_read_committed_does_not_reproduce_that_collision(
    sessions: SessionBook, engine: Engine
) -> None:
    """第 3 格：换成 READ COMMITTED，同样的交错不复现——那笔账挂在 REPEATABLE READ 上。

    这是第 2 格的**对照**而不是重复：它证明「撞 1062」来自**快照读**，而不是来自
    「`next_ordinal` 写错了」。RC 下每语句一个新视图，所以 `MAX(ordinal)` 看得见刚提交的行。
    **不主张生产该换成 RC**（换隔离级别是独立裁决，影响面是整个服务），本格只把承重的那件事量出来。
    """
    # `str(url)` 把口令渲染成 `***`（SQLAlchemy 的防泄漏默认），照它建出来的第二条引擎报 1045
    # 而不是「隔离级别没生效」——2026-12-14 首跑实测。要显式放开密码再渲染。
    rc_engine = create_engine(
        engine.url.render_as_string(hide_password=False),
        poolclass=NullPool,
        future=True,
        isolation_level="READ COMMITTED",
    )
    rc = SessionBook(rc_engine)
    try:
        with rc_engine.connect() as probe:
            level = probe.execute(text("select @@transaction_isolation")).scalar()
        assert level == "READ-COMMITTED", f"引擎没真的换级别（读到 {level!r}）：对照无效"

        seeded = _seed(sessions)
        holder, _ = _hold_parent(sessions, seeded)

        reader = rc.make()
        opened = reader.execute(
            select(QaSession.id).where(
                QaSession.id == seeded.session_id, QaSession.tenant_id == seeded.tenant_id
            )
        ).scalar_one()
        assert opened == seeded.session_id
        holder.commit()

        assert _turn(reader, seeded) == 1, (
            "RC 下也没看见新行：那笔账就不是快照视图的事了，第 2 格的归因要重写"
        )
        assert _ordinals(sessions, seeded.session_id) == [0, 1]
    finally:
        rc.close_all()
        rc_engine.dispose()


def test_the_ordinal_walks_forward_after_a_delete_never_back(
    sessions: SessionBook,
) -> None:
    """第 4 格：`MAX + 1` 而不是 `count(*)`——删掉中间那一行后序号不回退。

    替身级也证这一条，但那里的「不撞唯一约束」是在内存里数行数数出来的；真库上
    `(session_id, ordinal)` 的冲突只有在真的 MySQL 上写三行、删中间一行、再插一发才看得见。
    """
    seeded = _seed(sessions)
    session = sessions.make()
    seen = [_turn(session, seeded) for _ in range(3)]
    assert seen == [0, 1, 2], seen

    session.execute(
        delete(QaMessage).where(QaMessage.session_id == seeded.session_id, QaMessage.ordinal == 1)
    )
    session.commit()

    assert _turn(session, seeded) == 3
    assert _ordinals(sessions, seeded.session_id) == [0, 2, 3], (
        "序号回退或被复用：那句 count 的顾虑是真问题"
    )


def test_holding_one_session_does_not_make_another_one_wait(
    sessions: SessionBook,
) -> None:
    """第 5 格：锁的粒度是**行**。A 按住一个会话，同租户另一个会话照常写，不等也不报错。

    这一格给「已认的成本」那句划上界：`records.py` 承认同会话并发会串行到锁超时，但若锁的是表
    或索引范围，那句成本就从「单人连续对话」扩大成「全站问答排队」——两件完全不同量级的事。
    """
    seeded = _seed(sessions)
    another = _open_another(sessions, seeded)

    holder, _ = _hold_parent(sessions, seeded)
    started = time.monotonic()
    _turn(sessions.make(), seeded._replace(session_id=another))
    elapsed = time.monotonic() - started
    holder.commit()

    assert elapsed < _NO_WAIT_SECONDS, (
        f"另一个会话等了 {elapsed:.2f}s：那把锁不是行级，成本量级要重写"
    )
    assert _ordinals(sessions, another) == [0]
    assert _ordinals(sessions, seeded.session_id) == [0]


def test_a_foreign_tenant_predicate_narrows_the_result_but_not_the_lock_target(
    sessions: SessionBook,
) -> None:
    """第 6 格（否证一格）：`tenant_id` 谓词缩的是**结果集**，不是**锁靶**。

    越权那一发照样把别人的父行堵住。`records.py:135-136` 写着「谓词带 `tenant_id`：锁一个别人的
    会话行，本身就是那条越权路径」。
    真库上的读数是**反的**：主键等值定位先取到那一行的记录锁，`tenant_id` 不匹配是服务端在锁**之后**
    才过滤掉的——所以 B 等满了 2 秒（生产默认 50 秒）拿到一条 1205，而不是「没锁成、直接返回」。
    锁放掉之后重跑才看得见谓词真正在做的事：**回 0**（别人的行数被过滤成看不见）。

    两句要紧的话：

    1. 「归属判定不住在 `next_ordinal`」这条结论仍然成立，而且比原先更硬——它连**防御性**的
       那一点作用都不剩（谓词既不鉴权也不挡锁，只挡读数）。
    2. **今天不可达**，所以只记读数不改代码（本轮「只测不修」的裁决）：`api/chat.py:200` 的
       `load_qa_session` 在起答案线程之前就把越权判掉了，越权者到不了 `next_ordinal`。
       这格是一条**未爆的代价**：一旦将来有别的路径（后台重放、机器人入口 P8）把会话 id 直接喂进
       结算，「一个外人 id 就能让真主那一发卡 50 秒」就从纸面担忧变成可用形状。
       谓词该往哪儿挪是独立裁决（`FOR UPDATE` 之前先做一次窄读判归属，或让调用方保证），别顺手改。
    """
    seeded = _seed(sessions)
    _seed(sessions, tenant_id=_OTHER_TENANT, slug="qrace-other")

    holder, _ = _hold_parent(sessions, seeded)
    stranger = sessions.make()
    started = time.monotonic()
    with pytest.raises(OperationalError) as blocked:
        next_ordinal(stranger, tenant_id=_OTHER_TENANT, session_id=seeded.session_id)
    waited = time.monotonic() - started
    assert "1205" in str(blocked.value), f"红的不是锁超时：{blocked.value}"
    assert waited >= _LOCK_WAIT_SECONDS - 0.5, (
        f"只等了 {waited:.2f}s 就报错：它没在这把行锁上排队，本格的否证不成立"
    )

    stranger.rollback()  # 1205 之后这条连接的事务已不可用，回滚才能接着跑第二问
    holder.commit()

    ordinal = next_ordinal(stranger, tenant_id=_OTHER_TENANT, session_id=seeded.session_id)
    assert ordinal == 0, f"越权那一发读到了真主的行数（{ordinal}）：那句「只挡读数」也要改"
