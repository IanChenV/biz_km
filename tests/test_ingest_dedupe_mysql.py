r"""并发上传的判重在真 MySQL 8.4 上到底挡住了什么（默认 skip）。

对上 `docs/progress/p6-round4.md` 步 V 第 1 格那份读数（同摘要两发并发 → **各建一篇**，
`a=0.253s / b=0.140s`，两条 PARSE 键，全程零报错）。步 AE 把 `_has_duplicate` 从「一条 join 普通读」
换成「两条单表锁定读」并提到事务首句，本文件取只有真库给得出的读数。形状那三条在
`tests/test_ingest_intake.py`——SQLite 不渲染 `FOR UPDATE`（`rules/acl.md` 已记），
别据此说这些分支没测。

**一条决定所有格子读法的事实（2026-12-15 读源码得，不是推测）**：`accept_upload` 里
`document.file_sha256` 是 `store_raw` **返回之后**才赋的（`store_raw` 要 `document_id` 建对象键，
所以 document 行必须先 flush，而摘要列不在那次 flush 的内容里）。于是「对手停在 PUT 里」那个窗口内，
对面那行的摘要列是 `NULL`——**判重的谓词根本扫不到它**。锁定读能穿透的只是「别家已提交而我方视图
太旧」，穿透不了「未提交」。这条把 AE 的射程切成三段，各有一格：

- **C1** 视图旧 + 对面已提交 → 两条锁定读照样命中（AE 真正关掉的那一段）。
- **C2** 对面未提交 → 判重立刻回 `False` 且**不排队**（AE 关不掉的那一段，量的是机制）。
- **C3** 同摘要两发真并发（复刻第四轮那个交错）→ 只断「不再静默落两篇」；靠什么不落的、哪一侧
  失败，由这一格报出来，不预设。
- **C4** 不放行的代价 → 裸 `OperationalError`，不是 `AppError` ⇒ HTTP 面 500（规矩 21）。
  **本轮不加新错误码**，这一格是那笔已知暴露面的读数。
- **C5** **本轮的裁决点**：空结果集上那条锁定读，在非唯一索引 `ix_document_file_sha256` 上挡不挡得住
  对面的 INSERT。仓内此前只在**唯一**索引上量过 1205（`rules/acl.md` 的 `_find_grant` 那一次）。
  量到 ⇒ 「以 `(tenant_id, kb_id, file_sha256)` 造锚点行 `FOR UPDATE`」那笔退路不需要；没量到 ⇒
  退路激活（计划前提 4b）。
- **C6** 两发各自先空判重再各插同摘要——「静默双写」在 AE 之后变成了什么（gap 锁彼此相容，
  撞的是随后的 insert intention，所以错误号可能是 1213 也可能是 1205）。
- **C7** **过头风险（成熟索引那一档）**：同库**不同摘要**的两发不该互相牵连。`file_sha256` 是单列
  普通索引，gap 由摘要值定而**不含租户与库**——摘要稀疏时两发会落在同一枚 gap 里。这一格先把索引铺密
  （256 枚单字节前缀），量「成熟索引上的两发无关上传」，读数是**不牵连**。
- **C8** **过头风险（同 gap 的另一枚摘要那一档）**：判重主张的是 **gap** 而不是等值那一行，
  所以它挡得住**另一枚摘要**的写入。这一格是 2026-12-15 复跑
  `tests/test_api_documents_race_rustfs.py` 变红之后补的：替掉的是「一步与两步写落同一枚 gap」
  那句未经检验的等价。形状由 `_pin_a_single_gap` 把被读摘要那一枚 gap 钉到只剩两个可能的键
  （界行取末位十六进制 ±2），**这是唯一能确定的写法**——先试过的两版都不确定：
  并发版红不红取决于上一格被删的行 purge 没追上，宽界行版（全 0 与全 f）在整套里同样一红一绿，
  因为上一格铺的那 256 枚幽灵记录落在区间里面把它切开了（逐条在 C8 的 docstring）。
  **本格断的是索引层的牵连，不是「真摘要会撞上」**：两枚真摘要是否同 gap 由库里现有什么决定，
  密的那一档读数是 C7 的「不牵连」，稀疏到整个摘要空间只剩一枚 gap 的那一档只有 HTTP 面复跑与
  一次性 root 诊断两份读数（下节）。

交错是被钉住的而不是碰运气撞上的（承第四轮同一取舍）：C3/C4 靠 `store_raw` 那一发 PUT 停车，
C5/C6/C7/C8 靠「先在一条 Session 上跑完判重、再在另一条上写」的语句次序。只有 C1 不需要并发。
`information_schema.innodb_trx` 要 PROCESS 权限而 `kb` 用户没有（2026-12-15 现量：1227），
所以**本文件读不出「卡在哪一句」**——C2 用「直接调判重并计时」把「读挡不挡」单独量出来，
替掉那份不可得的读数。「挡在 `INSERT INTO document` 而非 UPDATE、锁挂在
`ix_document_file_sha256` 的 supremum 上（`X,GAP` + `X`，对面等的是 `X,INSERT_INTENTION`）」
那半件来自同日一次**一次性 root 诊断**（`performance_schema.data_locks` / `data_lock_waits`），
它不进本文件当量具（拿 root 的用例在 CI 上恒 skip，比没写更坏），只作归因出处。
同一天另两诊补了 C8 的形状依据，读数都是**索引级**的：判重那条 SELECT 走
`ix_document_file_sha256`（EXPLAIN `key_len=259` = 单列，谓词里的 `tenant_id` / `kb_id` 不参与
定位），锁的 `lock_data` 是「摘要 + 主键 id」而没有租户与库——所以 gap 的牵连面**跨租户跨库**；
有界行时对面那发拿到 `PRIMARY RECORD/X`（NULL 那一行插进去了）而等的是界行记录上的
`X,GAP,INSERT_INTENTION`，即**挡在第二步 UPDATE 的摘要落点上**，等满 8.049s 拿 1205。

**为什么这一档不需要真 RustFS**：AE 改的是 MySQL 侧的语句形状，对象存储在那个窗口里只是「让事务
多停一会儿」的夹具，用 `_ParkingStub`（`_StubStorage` 的子类）顶住，字节不进任何真桶。
真字节 + 真桶 + 真 HTTP 那一层已由 `tests/test_api_documents_race_rustfs.py` 持有，
本文件不重复租它。代价写清楚：**停车点在替身存储里**，所以「PUT 本身要多久」不构成本档读数；
锁窗口的宽度由 C4 的等待时长给出，而那是被夹具钉成 2 秒的上界，不是生产的
`innodb_lock_wait_timeout=50`。

跑法（只有 MySQL 必须真。读数取于 P6 第五轮步 AA 新建的 scratch 库 `kb_p6r5`（2026-12-14），见
`docs/progress/p6-round5.md`——**那枚库 2026-12-19 起已不在主栈**；本文件不建表也不迁移，
所以 `MYSQL_DATABASE` 要指一枚**已在 head** 的库，在册清单与口径见 `.claude/rules/environment.md`
「主栈在册库清单」一节。换一个还活着的库名同名重跑即可）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \\
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=<已在 head 的 scratch 库> \\
      uv run pytest tests/test_ingest_dedupe_mysql.py -q --no-cov -rs
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any, NamedTuple

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

import factories as f
from kb.core.errors import AppError
from kb.db.models import Document, KnowledgeBase, Tenant
from kb.db.models.enums import UserRole
from kb.services.ingest import intake as intake_module
from kb.services.ingest.intake import IntakeResult
from mysql_race_support import SessionBook, ThreadCall, mysql8_engine
from storage_fakes import BUCKET, _StubStorage

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL）",
        allow_module_level=True,
    )

#: 私有租户号：清场那句 `where tenant_id = :t` 要有确定靶子（detail 占 108、list 占 109、
#: delete 占 110，本档取下一个现量未占用的号）
_TENANT = 990_111
_SLUG = "p6r5-dedupe-race"

#: 锁超时压到 2 秒（生产 50 秒）。C4 的读数本体就是「等满它」，压短只为让门禁跑得完
_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

#: 等满超时的下界（留 0.5 秒调度余量）。低于它就不是排队
_WAIT_FLOOR_SECONDS = _LOCK_WAIT_SECONDS - 0.5
#: 「没排队」的上界：C2 与 C7 用它挡假绿
_NO_WAIT_SECONDS = 1.0

#: A 停在 PUT 里的上限。B 一发只要发出去就必然在几百毫秒内落定，等满这里是夹具坏了
_PARK_TIMEOUT_SECONDS = 20.0
#: 让「对面已经发出去」这件事先落地再读 `alive` 的探针时长。它必须显著小于锁超时，
#: 否则 C3 分不清「还卡着」与「已经等满了」
_BLOCK_PROBE_SECONDS = 0.4
#: `ThreadCall.finish` 的上限：锁超时之外再留一倍余量，等满即判「它等的是锁以外的东西」
_JOIN_TIMEOUT_SECONDS = _LOCK_WAIT_SECONDS * 3 + 5.0

_BODY = "# 差旅报销制度\n\n国内出差需提前一周申请。\n"
_OTHER_BODY = "# 会议室预订规则\n\n提前三天在系统内申请。\n"
_NAME = "差旅制度.md"

#: C7 铺密索引用的前缀档数：单字节 256 档，两枚首字节不同的摘要因此必然落在不同的 gap
_SPREAD_PREFIXES = 256

#: C8 界行相对被读摘要的末位偏移：取 2 而不是 1，是为了给「对面要写的那一枚」留出一个同 gap 的格子
_GAP_BRACKET_OFFSET = 2

#: 锁类错误号：1205 等满、1213 撞环。两者都是「这把锁真的起作用」的读数，钉哪一种由现场决定
_LOCK_ERRNOS = frozenset({1205, 1213})


class _World(NamedTuple):
    """一次种下的坐标：本租、本库、一个够格上传的人。"""

    kb_id: int
    uploader_id: int


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    eng = mysql8_engine(lock_wait_seconds=_LOCK_WAIT_SECONDS, statement=_LOCK_WAIT_STATEMENT)
    # 隔离级别是本档全部读法的前提（gap 锁只在 REPEATABLE READ 上存在），只留痕不当断言
    _report(f"环境 transaction_isolation={_server_var(eng, 'transaction_isolation')}")
    _wipe(eng)
    yield eng
    _wipe(eng)
    eng.dispose()


@pytest.fixture()
def book(engine: Engine) -> Iterator[SessionBook]:
    holder = SessionBook(engine)
    _wipe(engine)
    yield holder
    holder.close_all()
    _wipe(engine)


def _server_var(eng: Engine, name: str) -> str:
    with eng.connect() as conn:
        return str(conn.execute(text(f"select @@{name}")).scalar())


def _wipe(eng: Engine) -> None:
    """只按本文件的租户删。表名是本文件写死的字面量，别家的库与租户一个字都不碰。"""
    with eng.begin() as conn:
        for table in (
            "ingest_job",
            "chunk",
            "document_version",
            "document",
            "knowledge_base",
            "user",
            "department",
        ):
            conn.execute(text(f"delete from {table} where tenant_id = :t"), {"t": _TENANT})
        conn.execute(text("delete from tenant where id = :t"), {"t": _TENANT})


def _seed(book: SessionBook) -> _World:
    """种下租户 + 库 + 上传人并**提交**——后面每一格都用另一条 Session 打真库。

    角色给 `KB_ADMIN`：本档不判角色（受理层没有角色闸），但 `user` 行必须存在，否则
    `_resolve_owner_dept` 直接 403，两发都到不了写侧。库用工厂默认（`active`、未软删）。
    """
    session = book.make()
    tenant = Tenant(id=_TENANT, name="判重竞态复核", slug=_SLUG)
    session.add(tenant)
    session.flush()
    kb = f.make_kb(session, tenant, slug=_SLUG)
    user = f.make_user(session, tenant, "uploader", role=UserRole.KB_ADMIN)
    world = _World(kb_id=int(kb.id), uploader_id=int(user.id))
    session.commit()
    return world


def _digest(body: str) -> str:
    """两格要不同摘要时改正文，不改这一句（也不改列宽：真 sha256 才与生产同形状）。"""
    return hashlib.sha256(body.encode()).hexdigest()


_FIRST = _digest(_BODY)
_SECOND = _digest(_OTHER_BODY)


def _upload(session: Session, world: _World, storage: Any, body: str = _BODY) -> IntakeResult:
    """一发真受理（生产函数本体，不抄谓词）。**不提交**——每一格自己决定何时交出事务。"""
    return intake_module.accept_upload(
        session,
        storage,
        raw=body.encode(),
        file_name=_NAME,
        kb_id=world.kb_id,
        tenant_id=_TENANT,
        uploader_id=world.uploader_id,
        bucket=BUCKET,
        max_bytes=1 << 20,
    )


def _dedupe(session: Session, world: _World, digest: str) -> bool:
    """只跑判重（生产函数），不跑受理。C2/C5/C6/C7 用它把「锁」与「写」分开观察。"""
    return intake_module._has_duplicate(
        session, kb_id=world.kb_id, tenant_id=_TENANT, file_sha256=digest
    )


class _ParkingStub(_StubStorage):
    """只把**被点过名那一发** `put_object` 停在里面的内存桶。

    与 `test_api_documents_race_rustfs.py._ParkingStore` 同一形状、同一套记号（`arm` / `arrived` /
    `release` / `parked`），差别只在里面不包真客户端——本档要的是「A 的 `document` 行已 flush 而未
    提交」这个状态，字节进不进真桶与判据无关（文件头写了这笔取舍）。
    停车点由 `arm()` 点名而不是「谁第一个 PUT 谁停」：那是第四轮首跑炸出来的教训，抄在这里是因为
    同一个坑不需要再踩一遍。
    """

    def __init__(self) -> None:
        super().__init__()
        self.arrived = threading.Event()
        self.release = threading.Event()
        self.parked = False
        self._gate = threading.Lock()
        self._armed = False

    def arm(self) -> None:
        self.arrived.clear()
        self.release.clear()
        self.parked = False
        with self._gate:
            self._armed = True

    def put_object(
        self,
        bucket_name: str,
        object_name: str,
        data: Any,
        length: int,
        content_type: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        with self._gate:
            should_park = self._armed
            self._armed = False
        if should_park:
            self.parked = True
            self.arrived.set()
            if not self.release.wait(_PARK_TIMEOUT_SECONDS):
                raise AssertionError("A 在存储里等满了放行超时：对面那一发没按预期发出去")
            self.parked = False
        return super().put_object(
            bucket_name,
            object_name,
            data,
            length,
            content_type=content_type,
            metadata=metadata,
        )


def _park_holder(book: SessionBook, world: _World) -> tuple[Session, _ParkingStub, ThreadCall]:
    """把 A 发出去并**停在 PUT 里**，返回 (会话, 夹具, 线程)。

    `arrived` 之后 `document` 行已经 flush（拿到了 id），摘要列仍是 `NULL`——那正是文件头那条写侧
    次序的直接后果，也是 C3/C4 的靶子之所以是靶子的原因。
    """
    holder = book.make()
    storage = _ParkingStub()
    storage.arm()
    thread = ThreadCall(lambda: _upload(holder, world, storage), name="holder").start()
    assert storage.arrived.wait(_PARK_TIMEOUT_SECONDS), (
        "A 那一发没走进对象存储：受理层的写入次序变了，`store_raw` 不再是可用的插入点"
    )
    time.sleep(_BLOCK_PROBE_SECONDS)
    return holder, storage, thread


def _finish_holder(holder: Session, storage: _ParkingStub, thread: ThreadCall) -> None:
    """放行 A、等它返回、提交。三件事都必须发生，否则下一格的清场会等满锁超时。"""
    storage.release.set()
    thread.finish(timeout=_JOIN_TIMEOUT_SECONDS)
    holder.commit()


def _plain_ids(session: Session, world: _World, digest: str) -> list[int]:
    """与判重同谓词的**普通**读。C1 用它当「视图真的旧」的正对照。"""
    return [
        int(value)
        for value in session.execute(
            select(Document.id).where(
                Document.tenant_id == _TENANT,
                Document.kb_id == world.kb_id,
                Document.file_sha256 == digest,
                Document.deleted_at.is_(None),
            )
        ).scalars()
    ]


def _locking_ids(session: Session, world: _World, digest: str) -> list[int]:
    """同谓词的锁定读——也就是 `_has_duplicate` 的第一条语句本身。"""
    return [
        int(value)
        for value in session.execute(
            select(Document.id)
            .where(
                Document.tenant_id == _TENANT,
                Document.kb_id == world.kb_id,
                Document.file_sha256 == digest,
                Document.deleted_at.is_(None),
            )
            .with_for_update()
        ).scalars()
    ]


def _insert_bare_document(session: Session, world: _World, digest: str) -> int:
    """只往 `document` 插一行带摘要的壳，不走 `accept_upload`。

    C5/C6/C7 判的是「对面能不能把这一行插进那枚 gap」，与版本行、作业行、对象字节无关；排掉它们之后
    错误号才只指向索引上那把锁，而不是某个下游约束。**与生产形状的差别要写明，而且它不只是「落在哪一句」**：
    真受理先插 `NULL` 再 UPDATE 成摘要，那一发 insert intention 的落点在**索引的 NULL 区**，而本函数
    一步到位、落点在摘要值本身那一格。索引密的时候两处是两个不同的 gap，稀的时候可能是同一个——
    别把这一句读成「两种形状已证等价」，两者的落点差别由 `_insert_document_then_stamp` 单独走一遍
    （C8 用的是那个形状；这里这三个格子只判摘要区那一格）。
    """
    kb = session.get(KnowledgeBase, world.kb_id)
    tenant = session.get(Tenant, _TENANT)
    assert kb is not None and tenant is not None
    document = f.make_document(session, tenant, kb, file_sha256=digest)
    return int(document.id)


def _insert_document_then_stamp(session: Session, world: _World, digest: str) -> int:
    """**生产那两步写**：先插一行 `file_sha256 IS NULL`，再把摘要 UPDATE 上去。

    与 `_insert_bare_document` 的差别不是装饰：`accept_upload` 要拿 `document_id` 拼对象键，所以
    document 行**必然**先以空摘要 flush，摘要列在 `store_raw` 返回之后才写（`raw_store` 的次序）。
    于是「对面停在 PUT 里」时对面那行的索引位置在 NULL 区而不是摘要区——HTTP 面那份复跑
    （`tests/test_api_documents_race_rustfs.py`，2026-12-15）量到的那发 1205 正是挡在
    `INSERT INTO document`（参数里 `file_sha256=None`）上，不是挡在 UPDATE 上。
    C8 用这个形状重量一次（钉了界行之后落点换到 UPDATE），
    替掉「两步与一步落同一枚 gap」那句未经检验的等价。
    """
    kb = session.get(KnowledgeBase, world.kb_id)
    tenant = session.get(Tenant, _TENANT)
    assert kb is not None and tenant is not None
    document = f.make_document(session, tenant, kb)
    document_id = int(document.id)
    session.execute(update(Document).where(Document.id == document_id).values(file_sha256=digest))
    return document_id


def _spread_the_index(book: SessionBook, world: _World) -> None:
    """铺一批**已提交**的文档行，让 `ix_document_file_sha256` 不再是空表（C7 的前提）。

    摘要取单字节前缀 + `0` 补齐，覆盖首字节的 256 档；两枚真摘要只要首字节不同就落在不同的 gap。
    **这一档只证「成熟索引上不受牵连」，不证「不会受牵连」**——牵连与否取决于索引里现有什么，
    反面那一档由 `_pin_a_single_gap` + C8 单独钉。
    """
    seeder = book.make()
    kb = seeder.get(KnowledgeBase, world.kb_id)
    tenant = seeder.get(Tenant, _TENANT)
    assert kb is not None and tenant is not None
    for index in range(_SPREAD_PREFIXES):
        f.make_document(seeder, tenant, kb, file_sha256=f"{index:02x}" + "0" * 62)
    seeder.commit()


def _pin_a_single_gap(book: SessionBook, world: _World, digest: str) -> str:
    """把 `digest` 那一枚 gap 钉到只剩两个可能的键，返回**邻居**摘要（对面要写进去的那一枚）。

    界行取末位十六进制的 ±`_GAP_BRACKET_OFFSET`，于是 `(low, high)` 之间只剩 `digest` 本身
    （要它不在库里，判重才主张 gap）与末位 +1 那一格。**别的行结构上进不来**——这才是本格要的
    确定性：上一格被 `delete` 掉、purge 还没追上的记录仍占着索引位置，宽界行（全 `0` 与全 `f`）
    罩不住它们（2026-12-15 那 256 枚幽灵落在区间里，把「同 gap」切成两半），
    并发形状更是直接由 purge 追没追上决定。取窄区间之后，唯一变量剩下面对面那条锁定读。

    邻居是**拼出来的**而不是任何正文的摘要——本格判的是索引层的牵连（`lock_data` 只有摘要 + 主键，
    不含租户与库），不是「两枚真摘要会撞上」；真摘要那一档的读数在 C7（密 → 不牵连）与
    HTTP 面复跑（稀疏 → 牵连），别把本格当成后者。
    """
    last = int(digest[-1], 16)
    assert _GAP_BRACKET_OFFSET <= last <= 16 - _GAP_BRACKET_OFFSET - 1, (
        f"量具自身不成立：末位 {digest[-1]} 放不下 ±{_GAP_BRACKET_OFFSET} 的界行"
    )
    seeder = book.make()
    kb = seeder.get(KnowledgeBase, world.kb_id)
    tenant = seeder.get(Tenant, _TENANT)
    assert kb is not None and tenant is not None
    f.make_document(seeder, tenant, kb, file_sha256=_neighbour_of(digest, -_GAP_BRACKET_OFFSET))
    f.make_document(seeder, tenant, kb, file_sha256=_neighbour_of(digest, _GAP_BRACKET_OFFSET))
    seeder.commit()
    return _neighbour_of(digest, 1)


def _neighbour_of(digest: str, offset: int) -> str:
    """同一串前缀、末位十六进制偏移 `offset` 的另一枚摘要值（只在 0..63 的十六进制域内挪）。"""
    last = int(digest[-1], 16) + offset
    assert 0 <= last <= 15, f"末位越界：{digest[-1]} 偏移 {offset}"
    return digest[:-1] + f"{last:x}"


def _document_digests(book: SessionBook) -> list[str]:
    """本租下的摘要列取值（**不加载实体**，规矩 11 同第四轮那份量具）。"""
    probe = book.make()
    try:
        rows = probe.execute(
            select(Document.file_sha256).where(Document.tenant_id == _TENANT)
        ).all()
        return [str(row[0]) for row in rows]
    finally:
        book.forget(probe)


def _count_documents(book: SessionBook) -> int:
    probe = book.make()
    try:
        return int(
            probe.scalar(
                select(func.count()).select_from(Document).where(Document.tenant_id == _TENANT)
            )
            or 0
        )
    finally:
        book.forget(probe)


def _race(jobs: list[Callable[[], Any]]) -> list[ThreadCall]:
    """同一道栏后并发跑完若干 callable，各自返回 `ThreadCall`（异常留在对象里，不重抛）。

    栏在闭包**内部**：`ThreadCall.__init__` 只是建线程，真正的起跑线必须落在两条会话都已经排好队
    之后，否则「先到的先插」就成了线程调度的运气而不是钉住的交错。
    """
    barrier = threading.Barrier(len(jobs))
    calls = [
        ThreadCall(_behind(barrier, job), name=f"race-{index}") for index, job in enumerate(jobs)
    ]
    for call in calls:
        call.start()
    for call in calls:
        call.finish(timeout=_JOIN_TIMEOUT_SECONDS)
    return calls


def _behind(barrier: threading.Barrier, job: Callable[[], Any]) -> Callable[[], Any]:
    def _run() -> Any:
        barrier.wait()
        return job()

    return _run


def _settle(session: Session, call: ThreadCall) -> None:
    """成功那一支提交、失败那一支回滚——两批都必须收尾，`NullPool` 下留着就是一条活事务。"""
    if call.error is None:
        session.commit()
    else:
        session.rollback()


def _errno(error: BaseException | None) -> int | None:
    """从异常里取 MySQL 错误号；取不到回 `None`（成功那一支就是 `None`）。

    1205 与 1213 同为 `OperationalError`，只看类型会把相反结论混成一件事（第四轮步 V 第 9 格那条
    口径，`docs/progress/p6-round4.md`），所以这里只认错误号。
    """
    if error is None:
        return None
    original = getattr(error, "orig", None)
    args = getattr(original, "args", ())
    if args and isinstance(args[0], int):
        return int(args[0])
    match = re.search(r"\((\d{3,5}),", str(error))
    return int(match.group(1)) if match else None


# ------------------------------------------------------- C1 已提交那一侧：AE 关掉的段


def test_a_stale_snapshot_still_hits_dedup_because_both_reads_lock(book: SessionBook) -> None:
    """视图先钉死、对面后提交：普通读读不见，而真受理照样回 `deduped=True`。

    三步次序是硬的，换一步这格就没在判这件事：
    1. stale 会话上跑一句**普通** SELECT（此刻无行）⇒ 一致读视图在这一句建立；
    2. 另一条会话跑真受理并**提交** ⇒ 新行对 stale 的快照不可见；
    3. 回到 stale：普通读仍空（**正对照**，它证明视图真的旧，而不是恰好让我们看见了）、
       锁定读读得到、
       最后同一条会话上的真 `accept_upload` 命中去重。

    这就是 AE 相对旧形状多出来的那一段：旧的那句判重是普通读，且排在 `_require_writable_kb` 之后，
    视图比它早建立，「视图建立之后、判重之前」提交的东西一律读不见。第四轮步 V 第 2 格量的是反向
    （拿锁不等于普通读能看见新值，`docs/progress/p6-round4.md`），两半合起来才是完整判据。
    「第二条读不许退回普通 SELECT」的真库形式也在这一格：命中的是「存在一个版本行」，
    若那条是普通读，
    第 3 步就会读空并建出第二篇。
    """
    world = _seed(book)
    stale = book.make()
    assert _plain_ids(stale, world, _FIRST) == []

    writer = book.make()
    first = _upload(writer, world, _ParkingStub())
    assert first.deduped is False
    writer.commit()

    assert _plain_ids(stale, world, _FIRST) == [], (
        "普通读看见了新行：快照没建立，本格的靶子不存在（换事务或改隔离级别了）"
    )
    assert _locking_ids(stale, world, _FIRST) == [int(first.document_id or 0)], (
        "锁定读没读到对面刚提交的行——`FOR UPDATE` 在本引擎上不越视图，判据要重写"
    )

    hit = _upload(stale, world, _ParkingStub())
    assert hit.deduped is True, f"旧视图把同摘要读成了新内容：第二条读退回了普通读？{hit}"
    assert _count_documents(book) == 1
    stale.rollback()
    _report("C1 旧快照 + 两条锁定读 → deduped=True（同谓词普通读仍为 0 行）")


# ------------------------------------------- 未提交那一侧：AE 关不掉的段（机制读数）


def test_the_locking_read_does_not_wait_on_an_uncommitted_peer(book: SessionBook) -> None:
    """对面停在 PUT 里时，判重**立刻**回 `False` 且不排队——本档最要紧的一条机制读数。

    原因不在锁而在写侧次序：`document.file_sha256` 是 `store_raw` 返回之后才赋的，所以 parked 窗口里
    对面那行的摘要列还是 `NULL`，判重的谓词扫不到它；即便扫到，未提交行对任何读都不可见。
    推论要写明白：
    **AE 关掉的是「已提交而视图太旧」，关不掉「在飞」**，后者只剩 gap 锁那一层，而它挡的是写不是读
    （C5/C6 量那层）。哪天把摘要列挪进第一次 flush（或改成 INSERT 即带摘要），这一格会变红，
    那时才重新判 C3 的断言。

    没有 PROCESS 权限就读不出「卡在哪一句」，所以「不排队」只能由**计时**给：`elapsed`
    必须远低于锁超时。
    正对照在末尾——B 回滚后放行 A，A 正常落住一篇，说明这把锁只在并发事务之间起作用。
    """
    world = _seed(book)
    holder, storage, thread = _park_holder(book, world)
    waiter = book.make()
    started = time.monotonic()
    try:
        assert _dedupe(waiter, world, _FIRST) is False
        waited = time.monotonic() - started
        assert waited < _NO_WAIT_SECONDS, (
            f"判重在未提交的对手上等了 {waited:.2f}s：与「未提交行扫不到」相反，读法要重写"
        )
        assert _count_documents(book) == 0, "对面还没提交就已经有一行：夹具没真的停住"
    finally:
        waiter.rollback()  # 先撤 B 的 gap 主张，否则下面 A 的 UPDATE 会被它拖住
        _finish_holder(holder, storage, thread)

    assert _document_digests(book) == [_FIRST]
    _report(f"C2 判重在未提交的对手上：{waited:.3f}s 回 False，不排队（A 随后落住一篇）")


# ------------------------------------------------------------- C3 同摘要真并发的结果


def test_two_concurrent_uploads_of_one_digest_no_longer_both_succeed(
    book: SessionBook,
) -> None:
    """复刻第四轮那个交错，断的只是**账面**：同摘要两发不再静默落两篇。

    与 `test_api_documents_race_rustfs.py` 第 1 格同一种钉法（A 停在 PUT 里），断言反过来：那一次
    `a=0.253s / b=0.140s`、两篇都落住且**零报错**；这一回「至多一篇」必须成立。至于它是怎么成立的——
    对面被 1213 挑中、等满 1205、还是真命中去重——只报不钉，因为三种都满足「不再双写」，钉其中一种
    等于把 InnoDB 挑牺牲者的策略写成契约（第四轮步 V 第 9 格同一取舍）。`alive` 探针与两侧
    耗时一起报：
    探针证的是「B 在当口确实还卡着」，不是快速返回了一个没核对的结论。

    已知残余窗口写在 C2：若 A 恰好落在「B 判重之后、B 写摘要之前」提交，B 不会重读，两篇照落。
    那一档要精确对齐两个语句时刻才量得到，登记在下面末段而不是这里主张。
    """
    world = _seed(book)
    holder, storage, thread = _park_holder(book, world)
    waiter = book.make()
    blocked = ThreadCall(lambda: _upload(waiter, world, _ParkingStub()), name="waiter").start()
    time.sleep(_BLOCK_PROBE_SECONDS)
    stuck = blocked.alive
    storage.release.set()
    blocked.finish(timeout=_JOIN_TIMEOUT_SECONDS)
    thread.finish(timeout=_JOIN_TIMEOUT_SECONDS)
    holder.commit()
    waiter.rollback()

    rows = _count_documents(book)
    _report(
        "C3 同摘要并发：卡着探针={probe} / a={a:.3f}s errno={ae} / b={b:.3f}s errno={be} "
        "deduped={dd} → 落 {rows} 篇".format(
            probe=stuck,
            a=thread.elapsed,
            ae=_errno(thread.error) or "-",
            b=blocked.elapsed,
            be=_errno(blocked.error) or "-",
            dd=getattr(blocked.value, "deduped", None),
            rows=rows,
        )
    )
    assert stuck, "对面那一发立刻就返回了：两发之间没有任何锁在起作用"
    assert thread.error is None, f"停着那一发最后失败了：{thread.error!r}"
    assert rows <= 1, f"同摘要落住 {rows} 篇：窗口根本没关上（退路条款该激活）"


# ------------------------------------------------- C4 代价的形状（本轮的已知暴露面）


def test_the_wait_surfaces_as_a_bare_lock_timeout_not_an_api_error(book: SessionBook) -> None:
    """不放行时对面拿的是裸 `OperationalError`——**本轮不加新错误码**，这一格是它的读数。

    三条断言各有归属：
    1. 错误号属锁类（1205 等满 / 1213 撞环）⇒ 红的是排队，不是连接层或驱动层的别的什么；
    2. 等待时长 ≥ `_WAIT_FLOOR_SECONDS` ⇒ 真的等满了夹具钉的 2 秒（生产默认 50 秒，本格不主张它）；
    3. 它**不是** `AppError` ⇒ `core/errors.py` 只映射 `AppError`，所以这条在 HTTP 面上是 500
       （规矩 21：越过 pydantic 逃出来的异常不是我方契约的一种，是我方 bug 或已知暴露面）。

    本格钉的是「错误号 + 不是 AppError」这个**现状形状**，不把它升成契约：处置（翻 503 还是 409、
    还是让调用方重试）属并发预算那一轮。写在这里是因为它同时回答「窗口关上之后用户看见什么」——
    不是「请稍候」，是一发 500。
    """
    world = _seed(book)
    holder, storage, thread = _park_holder(book, world)
    waiter = book.make()
    started = time.monotonic()
    try:
        with pytest.raises(OperationalError) as blocked:
            _upload(waiter, world, _ParkingStub())
    finally:
        waited = time.monotonic() - started
        waiter.rollback()  # 必须先撤：1205 只回滚那一句，事务还活着就会把 A 一起拖住
        _finish_holder(holder, storage, thread)

    number = _errno(blocked.value)
    _report(
        f"C4 不放行 → {type(blocked.value).__name__} errno={number}，等满 {waited:.2f}s"
        f"（夹具上界 {_LOCK_WAIT_SECONDS}s）"
    )
    assert number in _LOCK_ERRNOS, f"红的不是锁类错误而是 {number}：本格的归因要重写"
    assert not isinstance(blocked.value, AppError), (
        "锁超时被包成了 AppError——那是一条新错误码，本轮裁决不加，先在这里红一次"
    )
    assert waited >= _WAIT_FLOOR_SECONDS, f"只等了 {waited:.2f}s：它没在这把锁上排队"
    assert _count_documents(book) == 1, "对面等死之后自己那半截落下了：B 的回滚没兜住"


# --------------------------------------------------------------- C5 裁决点：gap 主张


def test_an_empty_locking_read_blocks_a_later_insert_on_the_same_digest(
    book: SessionBook,
) -> None:
    """**本轮的裁决点**：空结果集上那条锁定读，在非唯一索引上挡不挡得住对面的 INSERT。

    为什么这一格决定 kb 锚点要不要写（计划前提 4b）：三条出路里「以 `(tenant_id, kb_id,
    file_sha256)` 造锚点行 `FOR UPDATE`」唯一的理由就是「空集上的锁定读不主张任何锁，两发并发各走各
    的」。量到锁类错误 ⇒ 主张成立 ⇒ 锚点是多余的第三份判据；没量到 ⇒ 退路激活。

    形状是「A 跑**生产的那条判重**（不是手抄的谓词），B 插一行」：A 的判重回 `False`
    （库里确实没有），
    所以本格测的是**假分支**留下的锁——真并发里两发同时进来时各自所处的那一步。
    """
    world = _seed(book)
    holder = book.make()
    assert _dedupe(holder, world, _FIRST) is False, (
        "库里没有行却判成命中：判据本身坏了，本格的靶子不存在"
    )

    writer = book.make()
    insert = ThreadCall(lambda: _insert_bare_document(writer, world, _FIRST), name="gap-writer")
    insert.start()
    time.sleep(_BLOCK_PROBE_SECONDS)
    stuck = insert.alive
    insert.finish(timeout=_JOIN_TIMEOUT_SECONDS)
    number = _errno(insert.error)
    holder.rollback()
    writer.rollback()

    _report(f"C5 空判重的锁定读 + 对面同摘要 INSERT：卡着探针={stuck} errno={number or '-'}")
    assert stuck, "对面的 INSERT 立刻落下去了：空结果集上的锁定读没主张任何 gap"
    assert number in _LOCK_ERRNOS, (
        f"红的不是锁类错误而是 {number or '无'}：gap 主张在本引擎上不成立"
    )
    assert _count_documents(book) == 0, "等满之后对面那行仍落住了：锁只挡时间、不挡正确性"
    _report("C5 → gap 主张成立，**kb 锚点那笔退路不需要启用**")


# ------------------------------------------------------------------- C6 双 gap 的对撞


def test_two_empty_locking_reads_do_not_leave_two_documents(book: SessionBook) -> None:
    """两发各自先空判重、再各插一行同摘要——「静默双写」在这里变成了什么。

    与 C5 只差一处：这回**两条会话都**先跑过判重，于是两边都拿到同一枚 gap 的主张（gap 锁彼此相容，
    两条读都立刻返回），撞的是随后的 insert intention。预期读数有三种——一发拿 1213、一发拿 1205、
    或者两发都落住——本格只钉它们共同保证的那件事：**不双写**。谁被挑中由 InnoDB 按 undo 量决定，
    不钉固定一侧（第四轮步 V 第 9 格同一取舍）。

    这是**复刻**（判重走生产函数、写入走工厂而不是 `accept_upload` 的其余几步），证的是锁形状，
    **不主张线上已经死过**。
    """
    world = _seed(book)
    left = book.make()
    right = book.make()
    assert _dedupe(left, world, _FIRST) is False
    assert _dedupe(right, world, _FIRST) is False

    calls = _race(
        [
            lambda: _insert_bare_document(left, world, _FIRST),
            lambda: _insert_bare_document(right, world, _FIRST),
        ]
    )
    _settle(left, calls[0])
    _settle(right, calls[1])

    numbers = [_errno(call.error) for call in calls]
    _report(
        f"C6 双 gap + 双 INSERT：a={calls[0].elapsed:.3f}s errno={numbers[0] or '-'} / "
        f"b={calls[1].elapsed:.3f}s errno={numbers[1] or '-'}"
    )
    assert sum(1 for call in calls if call.error is not None) <= 1, (
        f"两发都炸了（{numbers}）：没有一边推进"
    )
    assert _count_documents(book) <= 1, "同摘要两行落住了：判重的 gap 没拦住双写（退路条款该激活）"


# ------------------------------------------------------------------------ C7 过头风险


def test_uploads_of_unrelated_digests_are_not_serialised(book: SessionBook) -> None:
    """AE 不许把无关上传串成一条队：两发**不同摘要**在铺密的索引上应当各自落住。

    `ix_document_file_sha256` 是单列普通索引，gap 由摘要值定而**不含租户与库**——「两发无关上传会不会
    互相挡」完全取决于它们的摘要在索引里是否落在同一枚 gap。`_spread_the_index` 先铺 256 枚单字节
    前缀（已提交），把 `_FIRST` 与 `_SECOND` 拆进不同的 gap，所以本格量的是**成熟索引**那一档。

    三条断言：两边都没有异常、耗时都远低于锁超时、末尾两枚摘要都在库里（挡「其实第二篇被挡掉了」）。
    红话的两种读法不同：拿锁类错误 = AE 把无关写拖进了死锁；只拿耗时 = 排队而不是撞环。
    **本格只证「拆开之后不牵连」**：两枚真摘要在没有拆开的库里（新库、行少）
    是否同 gap 不由本格决定，牵连那一档的形状在下面 C8 用末位邻居钉最窄区间，
    它发生在真摘要上的频率只有 HTTP 面复跑那一份读数。
    """
    world = _seed(book)
    _spread_the_index(book, world)
    left = book.make()
    right = book.make()
    assert _dedupe(left, world, _FIRST) is False
    assert _dedupe(right, world, _SECOND) is False

    calls = _race(
        [
            lambda: _insert_bare_document(left, world, _FIRST),
            lambda: _insert_bare_document(right, world, _SECOND),
        ]
    )
    _settle(left, calls[0])
    _settle(right, calls[1])

    digests = _document_digests(book)
    _report(
        f"C7 铺 {_SPREAD_PREFIXES} 枚后不同摘要并发：a={calls[0].elapsed:.3f}s "
        f"errno={_errno(calls[0].error) or '-'} / b={calls[1].elapsed:.3f}s "
        f"errno={_errno(calls[1].error) or '-'}"
    )
    assert calls[0].error is None, f"摘要 A 那一发被挡了：{calls[0].error!r}"
    assert calls[1].error is None, f"摘要 B 那一发被挡了（不同摘要也串行了）：{calls[1].error!r}"
    assert calls[0].elapsed < _NO_WAIT_SECONDS and calls[1].elapsed < _NO_WAIT_SECONDS, (
        f"两发各等了 {calls[0].elapsed:.2f}s / {calls[1].elapsed:.2f}s：判重的 gap 溢到了无关上传"
    )
    assert _FIRST in digests and _SECOND in digests, "两发都说成功而库里少一枚：账面与返回不一致"
    _report("C7 → 拆开之后不牵连；同 gap 那一档由 C8 单独钉")


# -------------------------------- C8 过头风险的另一半：同 gap 的另一枚摘要也被挡


def test_a_dedupe_read_blocks_a_write_whose_digest_shares_the_gap(
    book: SessionBook,
) -> None:
    """判重主张的那枚 gap 不只挡同摘要——**挡得住落在同一枚 gap 里的另一枚摘要**。

    本格要钉的是 AE 那笔排除的**牵连面**：C5 量的是同摘要，而锁定读拿的是 gap 锁，所以「另一枚
    值」只要落进同一区间就一起被挡，而 `ix_document_file_sha256` 是单列索引（`lock_data` =
    摘要 + 主键，不含租户与库）——被挡那一发属于哪篇文档、哪个库、哪个租户都不影响。

    形状为什么是「拼出来的邻居」而不是第二枚真摘要（两版都被推翻）：
    - 并发版（两发真摘要同时写）：结果取决于索引里还有没有上一格被删、purge 还没追上的记录。
      2026-12-15 两次实测分别是「双双 0.004s 落住两行」与「一发 1213 落一行」。
    - 宽界行版（全 `0` 与全 `f` 钉住整个摘要空间、仍用两枚真摘要）：同一形状两次实测不同——
      `-k` 单跑绿，整套连跑两跑一读「探针时已落住」（红）、一读 `卡着探针=True elapsed=2.026s
      errno=1205`（绿）。差别在 C7 刚铺的那 256 枚被 `delete` 之后仍占着索引位置：落在区间里面
      就把 `_FIRST` 与 `_SECOND` 切进两枚不同的 gap，purge 追上了就还是一枚。
    一条看 purge 时机红的用例比没写更坏（规矩 24），所以把区间收到末位 ±2：区间里除被读的那枚
    之外只剩一个格子，幽灵记录结构上进不来。

    读数要说到位：这一格证的是「AE 的排除是 gap 级的」，不是「AE 坏了」，也不是「日常会牵连」——
    密索引那一档（C7）读数是不牵连，稀疏到整个摘要空间只剩一枚 gap 那一档才有牵连，而生产的新库
    正处在那一档。生产上 `innodb_lock_wait_timeout` 是 50 秒（本夹具压到 2 秒），真撞上就是
    **一次长等待之后 500**——这也是 `rules/ingest.md` 那三条出路里「`file_sha256` 上唯一索引」
    那一支从「更精确」升成「下一轮该做」的理由：唯一键的重复检查只主张等值那一格。

    **与真 HTTP 那一档的落点不同，别混**：`tests/test_api_documents_race_rustfs.py` 2026-12-15
    复跑时红在 `INSERT INTO document`（参数里 `file_sha256=None`），因为那里没有界行、判重主张的
    gap 一路伸到 supremum，把索引的 NULL 区一起罩住；本格钉了界行，NULL 那一行插得进去（对面已持有
    `PRIMARY RECORD/X`），挡的是第二步 UPDATE 的摘要落点。同一件事的两个落点，
    都由「gap 覆盖了插入位置」这同一条解释。
    """
    world = _seed(book)
    neighbour = _pin_a_single_gap(book, world, _FIRST)
    assert _neighbour_of(_FIRST, -_GAP_BRACKET_OFFSET) < _FIRST < neighbour, (
        "量具自身不成立：邻居没落在被读摘要与下界行之间"
    )
    assert neighbour < _neighbour_of(_FIRST, _GAP_BRACKET_OFFSET), (
        "量具自身不成立：邻居越出了上界行，本格判的就不再是同一枚 gap"
    )

    reader = book.make()
    assert _dedupe(reader, world, _FIRST) is False, (
        "铺完界行还判成命中：索引形状不是本格假设的那一枚，读数无意义"
    )

    writer = book.make()
    insert = ThreadCall(
        lambda: _insert_document_then_stamp(writer, world, neighbour), name="same-gap-writer"
    )
    insert.start()
    time.sleep(_BLOCK_PROBE_SECONDS)
    stuck = insert.alive
    insert.finish(timeout=_JOIN_TIMEOUT_SECONDS)
    number = _errno(insert.error)
    reader.rollback()
    _settle(writer, insert)

    digests = _document_digests(book)
    _report(
        f"C8 判重 _FIRST 挡住同 gap 的邻居 {neighbour[-1]}：卡着探针={stuck} "
        f"elapsed={insert.elapsed:.3f}s errno={number or '-'}"
    )
    assert stuck, "同 gap 的另一枚摘要立刻就落住了：判重的 gap 只覆盖被读的那一枚，牵连面比想的小"
    assert number in _LOCK_ERRNOS, f"红的不是锁类错误而是 {number or '无'}：本格的靶子不存在"
    assert neighbour not in digests, "被挡那一发等满之后仍落住一行：锁只挡时间、不挡正确性"


def _report(line: str) -> None:
    """读数出口（同 `mainline_stack_support.report` 的取舍：print，不进 `logging`）。"""
    print(f"[dedupe-race] {line}")
