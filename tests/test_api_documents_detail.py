"""文档详情读端 `GET /v1/documents/{document_id}` 的用例：十四键、指针判据、三事同句、只读性。

**证明范围**：SQLite 文件库 + `TestClient`。这一批证的是**对外契约与读侧纪律**——哪一格里躺着什么、
「当前版」按哪个判据读、读不到时三种事实是不是同一句话、以及这一发请求有没有偷偷写库。
「读端点不取行锁」在替身级**按语句证不出来**：SQLite 方言在编译期把 `FOR UPDATE` 整段丢掉
（`tests/test_api_jobs.py:5-8` 量过的同一件事），所以那一格按**源码 AST** 守写法，而「另一个连接
真没被挡住」属真 MySQL 那一档（`tests/test_api_documents_detail_mysql.py`），本文件不主张。

与 `test_api_jobs.py` 的**造世界差**是判定的，不是风格抄漏：那边 seed 走 `enqueue`（作业是链路
账目），这边**不走上传通路**——详情要测的形状（激活后指针、两版并立、软删隐身）经一次
`POST /v1/documents` 根本到不了（回执落下时指针还是 NULL），而且上传通路自己已有一族用例守着。
主档行直接由 `factories.make_document / make_version` 落，指针用 seed Session 里的 ORM 赋值——
测试夹具不是生产写者，`current_version_id` 的唯一写者仍是 `services/ingest/activation.py`。

四族断言各自的存在理由：

1. **成功体逐字拍**，且时间列 seed 成显式常量（`created_at=CLOCK / updated_at=UPDATED`），否则
   「逐字相等」被 `utc_now()` 的秒级漂移破坏，断言退化成「大概是那个时刻」。
2. **指针判据要有反证形状**：`draft_document` 有一版 status=parsing 的行但指针为 NULL（未激活），
   `multi_document` 有两版行而指针指向**低的那版**——`MAX(version_no)` 的实现会在这两格红，
   恒 null 的实现会在主文档那格红。三格合起来才把「只看指针」钉死。
3. **禁发列要有牙齿**：seed 时就把真库形状的 `object_key`、非空 `external_ref` 涂进去，断的是
   **正文里不出现对象存储坐标与批次键**，不只断「键集里没有那一格」——后者对一个整行 `asdict`
   的实现同样过不了，但前者才点名它为什么禁发（`a9523b5` 那笔裁决）。
4. **只读性分两侧**：写的一侧走 `sql_trace_support.traced` 断语句序列 + 整行回读逐字不变；
   锁的一侧走 AST。**两侧都不断零 COMMIT**（`get_session` 在响应之后提交是规矩 5 钉住的提交点）。
"""

from __future__ import annotations

import ast
import inspect
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import String, cast, create_engine, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
import kb.services.documents.reads as reads_module
import sql_trace_support
from documents_api_support import auth
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.core.errors import NotFoundError
from kb.db.base import Base
from kb.db.models import Document
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.db.models.enums import AclLevel, DocumentSource, DocumentStatus, UserRole, VersionStatus
from kb.main import create_app
from kb.services.documents import read_document_detail
from kb.services.documents.reads import _NOT_FOUND_MESSAGE
from kb.services.ingest.intake import INTAKE_STATUS

#: 两枚时钟。naive UTC。`CLOCK` 是 seed 落库时两枚时间列的值；`UPDATED` **只随指针那次 UPDATE
#: 写入**（同值重设不构成脏，见 `_times` 的注记），于是主文档的 `created_at != updated_at`——
#: 「两枚时间列不是同一格」才可分辨，且「逐字拍成功体」不必跟 `utc_now()` 的漂移赛跑。
CLOCK = datetime(2026, 12, 14, 11, 23, 45, 123789)
UPDATED = datetime(2026, 12, 14, 12, 5, 6, 654321)

#: 成功体的十四个键。写在这里而不是只靠 `test_api_docs.py`：那边证「文档与代码同步」，
#: 这一处证「这次真读回来的那十四格是哪十四格」。
DETAIL_KEYS = frozenset(
    {
        "document_id",
        "kb_id",
        "title",
        "file_name",
        "mime_type",
        "size_bytes",
        "file_sha256",
        "source",
        "acl_level",
        "status",
        "version_no",
        "current_version_id",
        "created_at",
        "updated_at",
    }
)

#: **永不许外发**的列。`object_key` 是对象存储坐标（`a9523b5` 那笔裁决的那扇门）、
#: `external_ref` 是导入批次幂等键、`last_indexed_at` / `owner_dept_id` / `deleted_at` 的写者或
#: 语义属后续轮（进字段表就是对外承诺，规矩 20）。加一格之前先回去读
#: `services/documents/reads.py` 的模块口径四。
FORBIDDEN_KEYS = frozenset(
    {"object_key", "external_ref", "last_indexed_at", "owner_dept_id", "deleted_at"}
)

#: seed 进主档的真库形状坐标。断言点名它的两段（桶内路径与批次串），别改短。
OBJECT_KEY = "raw/1/7/source.bin"
EXTERNAL_REF = "import-batch-7"
FILE_SHA256 = "a" * 64

TITLE_MAIN = "差旅报销制度"
TITLE_DRAFT = "未发布草稿"
TITLE_PEER = "考勤制度"
TITLE_OTHER = "竞业协议"
TITLE_MULTI = "员工手册"

#: 造脏值用的三枚枚举外的串。**不是合法成员**是它们的全部意义（规矩 11）：整实体读在 SQLite 是
#: 行加载期裸 `LookupError`、在真 MySQL 是静默折空串，窄列 + 自己判才有可归因的 409。
#: `team` 刻意取 `AclLevel` **删过的那一档**（`enums.py` 的注记：没有能落到 principal_ref 的实体）——
#: 库里真躺着历史脏值时，这一档恰好是「整实体读会炸」的现成样本。
DIRTY_SOURCE = "synced"
DIRTY_ACL = "team"
DIRTY_VERSION_STATUS = "done-ish"

#: 悬空指针用的版本 id。本测试世界的引擎**没开** SQLite 外键（`conftest.py` 的 PRAGMA 只挂在
#: `db_session` 夹具那台内存引擎上），所以指一行不存在的版本写得进去——生产上这一支被
#: `fk_document_current_version` 挡死，用例造的是「绕过 ORM 的写入与降级回滚留下的半态」，
#: 判据与「不可达仍要留」那条同族（`services/documents/reads.py` 的 `_dangling_pointer`）。
DANGLING_VERSION_ID = 990_990_999

#: 越界坐标。`2**70` 在 SQLite 绑定参数期抛 `OverflowError` → 用户侧 500（2026-12-13 实测），
#: 所以服务层那道自查是必需的，见 `test_an_absurd_document_id_is_404_not_a_driver_error`。
OVERSIZED = 2**70


@dataclass(frozen=True, slots=True)
class World:
    """一次用例的世界。所有 id 在 seed 的 Session 关闭前取成标量——脏值用例会把行 expire，
    之后再碰 ORM 属性会重载整行，撞上枚举列的行加载期炸点（与本文件要造的那个形状恰好同源）。"""

    client: TestClient
    factory: sessionmaker[Session]
    tenant_id: int
    other_tenant_id: int
    admin_id: int
    member_id: int
    stranger_id: int
    kb_id: int
    other_kb_id: int
    #: 主文档：指针指向 v1（`status=ready`）。成功体、409、只读性各格都读它。
    document_id: int
    version_id: int
    #: **未激活**那篇：库里有一版 `status=parsing` 的行，但指针恒 NULL。
    #: 「激活前三列 null」的形状由它证——`MAX(version_no)` 的实现会在这里给出 v1。
    draft_document_id: int
    draft_version_id: int
    #: **两版并立**那篇：指针指向低的那版（v1 ready），v2（parsing）行已落而未生效。
    #: 拿 `MAX(version_no)` 或「最新一版」当判据的实现会在这里红。
    multi_document_id: int
    old_version_id: int
    new_version_id: int
    #: 同租户的另一篇，软删它的行来造「三种事实」里的第三种。
    peer_document_id: int
    #: 属别的租户的那篇。它的 id 与 `document_id` 只差几位，「跨租户」与「不存在」的区别
    #: 只在我方看得见——正对照必须并列断。
    other_document_id: int

    # -------------------------------------------------------------------- 端点

    def read(self, document_id: object = None, *, as_user: int | None = None) -> Any:
        """**判 `is None` 而不是判真值**：越界那一组要发 `document_id=0`，
        `document_id or self.document_id` 会把 0 悄悄换成合法 id，于是一条本该 422 的请求变 200。"""
        target = self.document_id if document_id is None else document_id
        return self.client.get(f"/v1/documents/{target}", headers=self._who(as_user))

    def _who(self, as_user: int | None) -> dict[str, str]:
        return auth(self.tenant_id, self.admin_id if as_user is None else as_user)

    # ---------------------------------------------------------------------- 库面

    def document_row(self, document_id: int) -> tuple[Any, ...]:
        """主档窄读（五列），按列取而不是取实体：`source` / `acl_level` 是 `enum_column`，
        脏值用例涂完之后整实体读就是那颗 `LookupError`（在 SQLite 上）。"""
        with self.factory() as session:
            row = session.execute(
                select(
                    Document.title,
                    cast(Document.source, String()),
                    cast(Document.acl_level, String()),
                    Document.current_version_id,
                    Document.deleted_at,
                ).where(Document.id == document_id)
            ).first()
        if row is None:
            raise AssertionError(f"文档 {document_id} 不在库里：seed 没落住")
        return tuple(row)

    def _raw(self, statement: str, **binds: Any) -> None:
        """**必须走裸 SQL**：`enum_column` 的绑定处理会先把枚举外的值拒掉（`LookupError`），
        而脏行本来就只从绕过 ORM 的那两条路进来（同 `test_api_jobs.py:_raw`）。
        SQLite 侧枚举列没有 CHECK（`create_constraint` 默认假），所以写得进去。"""
        with self.factory() as session:
            session.execute(text(statement), binds)
            session.commit()

    def poison_source(self, document_id: int, raw_value: str = DIRTY_SOURCE) -> None:
        self._raw(
            "UPDATE document SET source = :value WHERE id = :id",
            value=raw_value,
            id=document_id,
        )

    def poison_acl_level(self, document_id: int, raw_value: str = DIRTY_ACL) -> None:
        self._raw(
            "UPDATE document SET acl_level = :value WHERE id = :id",
            value=raw_value,
            id=document_id,
        )

    def poison_version_status(self, version_id: int, raw_value: str = DIRTY_VERSION_STATUS) -> None:
        self._raw(
            "UPDATE document_version SET status = :value WHERE id = :id",
            value=raw_value,
            id=version_id,
        )

    def soft_delete_document(self, document_id: int) -> None:
        self._raw("UPDATE document SET deleted_at = :at WHERE id = :id", at=CLOCK, id=document_id)

    def point_to(self, document_id: int, version_id: int) -> None:
        """把指针改到另一版。悬空那格指一行不存在的版本——生产被外键挡死，测试世界没开
        SQLite 外键（见 `DANGLING_VERSION_ID` 的注记），这一发造的就是「绕过 ORM 的写入」。"""
        self._raw(
            "UPDATE document SET current_version_id = :vid WHERE id = :id",
            vid=version_id,
            id=document_id,
        )

    # ------------------------------------------------------------------ 服务层

    def detail(self, *, tenant_id: int | None = None, document_id: object = None) -> Any:
        """直调服务层。有些形状 HTTP 走不到：路径参数在 pydantic 那一关就被挡了，
        而绕开 pydantic 的调用方（P7 回调、运维脚本）根本没有那一关。"""
        with self.factory() as session:
            return read_document_detail(
                session,
                tenant_id=self.tenant_id if tenant_id is None else tenant_id,
                document_id=self.document_id if document_id is None else document_id,  # type: ignore[arg-type]
            )


def _times() -> dict[str, datetime]:
    """seed 用的时间列：两枚同值 `CLOCK`。

    `UPDATED` **不许在这里给**——那是 2026-12-14 首跑量到的坑：kwargs 传进去后属性已等于
    目标值，指针赋值时「同值重设」在 SQLAlchemy 的历史机制里**不构成脏**，UPDATE 语句因此不带
    这一列，`TimestampMixin.onupdate=utc_now` 恰好只补**没被显式赋值**的列，于是逐字拍红在
    `assert '…T12:35:21.246139' == UPDATED`。正确形状是把 `UPDATED` 留到指针那次 UPDATE 才写
    （见 `build_world`），脏列压住 onupdate，两枚时间列也才真的不同值、可分辨。
    """
    return {"created_at": CLOCK, "updated_at": CLOCK}


@contextmanager
def build_world(
    tmp_path: Path, *, settings_kwargs: Mapping[str, Any] | None = None
) -> Iterator[World]:
    """装配一个只开了数据库的应用：这一枚读端点不碰索引、不碰对象存储、不碰模型。

    这一点本身就是口径——**读一篇文档的详情不该需要 embedding 凭据**（与
    `tests/test_api_jobs.py:build_world` 同一条主张，那条钉的是作业侧）。

    `raise_server_exceptions=False` 沿用 `tests/test_app.py:107` 的取舍：让用例的红话是状态码与
    信封，而不是线程池 traceback。本文件**没有**一条走「我方 bug ⇒ 生产侧 500 信封」的 HTTP 用例——
    那一条（`tenant_id` 坏成非正整数）在 `ActorContext` 那关就过不了，只能直调服务层，
    见 `test_a_broken_tenant_coordinate_is_a_bug_not_a_404`。
    """
    engine: Engine = create_engine(f"sqlite:///{tmp_path / 'detail.db'}")
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    with factory() as session:
        tenant = f.make_tenant(session, "acme")
        other = f.make_tenant(session, "globex")
        kb = f.make_kb(session, tenant, "hr")
        other_kb = f.make_kb(session, other, "ops")
        admin = f.make_user(session, tenant, "admin", role=UserRole.KB_ADMIN)
        member = f.make_user(session, tenant, "member")
        stranger = f.make_user(session, other, "stranger", role=UserRole.KB_ADMIN)

        # 五篇文档各证一种形状。`object_key` / `external_ref` 涂真库形状——禁发列的断言
        # 要有东西可发才有牙齿（只断「键集里没这格」对一个整行 asdict 的实现是空的）。
        document = f.make_document(
            session,
            tenant,
            kb,
            TITLE_MAIN,
            file_name="报销制度.pdf",
            mime_type="application/pdf",
            size_bytes=20480,
            file_sha256=FILE_SHA256,
            object_key=OBJECT_KEY,
            external_ref=EXTERNAL_REF,
            **_times(),
        )
        draft = f.make_document(session, tenant, kb, TITLE_DRAFT, **_times())
        multi = f.make_document(session, tenant, kb, TITLE_MULTI, **_times())
        peer = f.make_document(session, tenant, kb, TITLE_PEER, **_times())
        other_document = f.make_document(session, other, other_kb, TITLE_OTHER, **_times())
        session.flush()

        version = f.make_version(
            session, tenant, document, 1, status=VersionStatus.READY, is_active=True
        )
        draft_version = f.make_version(session, tenant, draft, 1, status=VersionStatus.PARSING)
        old_version = f.make_version(
            session, tenant, multi, 1, status=VersionStatus.READY, is_active=True
        )
        # 新版已落行但**没激活**——指针没指它，`is_active=False` 与 activation 的语义一致
        new_version = f.make_version(session, tenant, multi, 2, status=VersionStatus.PARSING)
        # 指针用 seed 的 ORM 赋值。测试夹具不是生产写者：`current_version_id` 的唯一写者
        # 仍是 `services/ingest/activation.py`，这里只负责把「激活之后」的形状摆出来。
        # `updated_at = UPDATED` 是**指针这条 UPDATE 的一部分**，不是可省的重钉：同一次赋值里
        # 脏列显式在场，`TimestampMixin.onupdate=utc_now` 就不补它（onupdate 只填未显式赋值的列）。
        # 值必须与 seed 的 CLOCK 不同——同值重设不构成脏，语句不带这列，onupdate 会把逐字拍盖成
        # utc_now（首跑红话 `assert '2026-12-14T12:34:45.041202' == UPDATED`，见 `_times` 的注记）。
        document.current_version_id = version.id
        document.updated_at = UPDATED
        multi.current_version_id = old_version.id
        multi.updated_at = UPDATED
        session.flush()

        seeded: dict[str, int] = {
            "tenant_id": int(tenant.id),
            "other_tenant_id": int(other.id),
            "admin_id": int(admin.id),
            "member_id": int(member.id),
            "stranger_id": int(stranger.id),
            "kb_id": int(kb.id),
            "other_kb_id": int(other_kb.id),
            "document_id": int(document.id),
            "version_id": int(version.id),
            "draft_document_id": int(draft.id),
            "draft_version_id": int(draft_version.id),
            "multi_document_id": int(multi.id),
            "old_version_id": int(old_version.id),
            "new_version_id": int(new_version.id),
            "peer_document_id": int(peer.id),
            "other_document_id": int(other_document.id),
        }
        session.commit()

    settings = Settings(
        _env_file=None, identity_source="trusted_headers", **(settings_kwargs or {})
    )
    client = TestClient(
        create_app(settings, session_factory=factory), raise_server_exceptions=False
    )
    try:
        yield World(client=client, factory=factory, **seeded)
    finally:
        engine.dispose()


def code_of(response: Any) -> str:
    return str(response.json()["error"]["code"])


def message_of(response: Any) -> str:
    return str(response.json()["error"]["message"])


def data_of(response: Any) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    assert response.json()["success"] is True
    return dict(response.json()["data"])


# ---------------------------------------------------------------------- 成功体


def test_the_success_body_has_exactly_fourteen_keys(tmp_path: Path) -> None:
    """十四个键一个不多一个不少，且五枚内部列不在里面。

    键集用**同集**而不是子集：少一格是文档漂移，多一格是把内部列升级成对外契约，两种坏法
    都要在这里红。`FORBIDDEN_KEYS` 单断一次是为了让「多了一格」的红话指向具体是哪一列。
    """
    with build_world(tmp_path) as world:
        data = data_of(world.read())

        assert frozenset(data) == DETAIL_KEYS
        assert not (frozenset(data) & FORBIDDEN_KEYS)
        assert data["document_id"] == world.document_id


def test_an_activated_document_reads_back_the_record_shape(tmp_path: Path) -> None:
    """激活后那一拍的十四格逐字读数。

    `source` / `acl_level` / `status` 是枚举的**落库值**而不是 repr——写成 `asdict` 直出时这三格
    会长成 `<DocumentSource.UPLOAD: 'upload'>`，端点仍回 200，而字段表拍的是 JSON 里那个串。
    指针非空时三列（`status` / `version_no` / `current_version_id`）同批有值——「同生同灭」在
    成功支的正面样本。
    """
    with build_world(tmp_path) as world:
        data = data_of(world.read())

        assert data == {
            "document_id": world.document_id,
            "kb_id": world.kb_id,
            "title": TITLE_MAIN,
            "file_name": "报销制度.pdf",
            "mime_type": "application/pdf",
            "size_bytes": 20480,
            "file_sha256": FILE_SHA256,
            "source": "upload",
            "acl_level": "department",
            "status": "ready",
            "version_no": 1,
            "current_version_id": world.version_id,
            "created_at": CLOCK.isoformat(),
            "updated_at": UPDATED.isoformat(),
        }


def test_the_two_time_columns_carry_no_timezone_marker(tmp_path: Path) -> None:
    """`created_at` / `updated_at` 是 naive UTC 的 ISO 串：**不含 `Z` 也不含 `+00:00`**。

    库里存的就是裸值（`db/models/common.py` 的 `UTCDateTime`），我方在这里补时区等于凭空造一个
    库没有的事实。断的是**整串逐字相等**加两条否定，而不是只断「不含 Z」——后者对一个返回
    `str(datetime)` 的实现同样成立，而那个形状里没有微秒，调用方按 ISO 解析会拿到另一个时刻。
    """
    with build_world(tmp_path) as world:
        data = data_of(world.read())

        assert data["created_at"] == CLOCK.isoformat()
        assert data["updated_at"] == UPDATED.isoformat()
        for column in ("created_at", "updated_at"):
            assert "Z" not in str(data[column])
            assert "+00:00" not in str(data[column])


def test_an_unactivated_document_reports_null_progress_columns(tmp_path: Path) -> None:
    """库里有一版行、指针没指它 ⇒ 三列全 null，端点仍 200。

    这不是缺数据而是「还没有任何一版对外生效」的形状：`current_version_id` 的唯一写者是
    `services/ingest/activation.py`。这一格同时是 **`MAX(version_no)` 判据的反证**——按
    「有版本行就取最大的 version_no」实现的读法会在这里给出 `version_no=1, status="parsing"`，
    与检索侧（只认激活版）当场分叉。
    """
    with build_world(tmp_path) as world:
        # 正对照：那一版行真的在库里且状态可读，「null 三列」不是「什么都没 seed」
        assert world.document_row(world.draft_document_id)[3] is None

        data = data_of(world.read(world.draft_document_id))

        assert frozenset(data) == DETAIL_KEYS
        assert data["status"] is None
        assert data["version_no"] is None
        assert data["current_version_id"] is None


def test_the_pointer_wins_over_the_newest_version_row(tmp_path: Path) -> None:
    """两版行并立时读的是**指针指的那版**，不是 `MAX(version_no)` 那版。

    v1 ready（被指针指着）+ v2 parsing（已落行未生效）。按最新行实现的读法会给
    `version_no=2, status="parsing"`；按指针的给出下面这组。「新版替换」那轮上线后，
    「检索按旧版服务、详情也按旧版报」才是自洽的——两侧同判据，而不是各自猜。
    """
    with build_world(tmp_path) as world:
        assert world.new_version_id != world.old_version_id  # 两版行真的并存

        data = data_of(world.read(world.multi_document_id))

        assert data["current_version_id"] == world.old_version_id
        assert data["version_no"] == 1
        assert data["status"] == "ready"


def test_the_progress_word_shares_the_upload_receipt_vocabulary(tmp_path: Path) -> None:
    """`status` 与上传回执**同一套词汇表**（`VersionStatus`），不是 `DocumentStatus`。

    回执那格是 `INTAKE_STATUS.value`（`services/ingest/intake.py`）。这一格把指针改到
    状态恰为 `INTAKE_STATUS` 的 v2 上，断详情给出的串与回执落库的串**逐字相等**——串链用例
    （步 AD）「详情字段与回执逐键对齐」用的就是这个对齐；两套枚举同名不同义时那条断言根本挂不上。
    顺带负断言 `DocumentStatus` 的三个词都不可能出现（`draft` 是 `document.status` 的值域）。
    """
    with build_world(tmp_path) as world:
        world.point_to(world.multi_document_id, world.new_version_id)

        data = data_of(world.read(world.multi_document_id))

        assert data["status"] == INTAKE_STATUS.value
        assert data["status"] in {member.value for member in VersionStatus}
        assert data["status"] not in {member.value for member in DocumentStatus}
        assert data["version_no"] == 2


def test_the_unwritten_record_status_column_stays_unexposed(tmp_path: Path) -> None:
    """`Document.status` 零写者，不外发——**即使它库里真有值**。

    seed 的主档 `document.status` 是模型默认的 `draft`，而指针版本是 ready。渲染 `Document.status`
    的实现会在这格红（响应给 "draft" 而不是 "ready"，且正文出现一个零写者列的值）：那等于对外
    承诺「已激活可检索的文档是 draft」。它是变异复验点名的那一发（计划验收表）。
    """
    with build_world(tmp_path) as world:
        # 正对照：库里那一列真的写着 draft（默认值落住了），负断言不是空转
        with world.factory() as session:
            raw_status = session.execute(
                select(cast(Document.status, String())).where(Document.id == world.document_id)
            ).scalar_one()
        assert raw_status == DocumentStatus.DRAFT.value

        response = world.read()

        assert data_of(response)["status"] == "ready"
        assert "draft" not in response.text


def test_a_member_without_any_role_can_read_the_detail(tmp_path: Path) -> None:
    """普通成员读得到——可见性只到**租户边界**，与详情不设角色闸的裁决一致。

    删除端点（步 AC）会在同一个 `document_id` 坐标上设 `require_document_admin`，
    「读端不设、写端设」那条不对称是判定；这一格先把读侧的下界钉住。断言跑在**真文档**上，
    否则 403 与 404 都过得了「不是 200」那半句。
    """
    with build_world(tmp_path) as world:
        response = world.read(as_user=world.member_id)

        assert response.status_code == 200, response.text
        assert data_of(response)["document_id"] == world.document_id


# ---------------------------------------------------------------------- 禁发列


def test_the_storage_coordinates_are_never_echoed(tmp_path: Path) -> None:
    """主档的 `object_key` 与 `external_ref` 有值，响应正文里看不见它们的任何一段。

    `object_key` 是对象存储坐标（桶内路径 `raw/{tenant}/{document}/source`）——`a9523b5`
    那笔裁决把它挡在错误响应外，没有理由从另一扇门放回来。`external_ref` 是导入批次的幂等键，
    吐出去等于把「键怎么拼」升级成对外契约（规矩 14 那一族要留改动余地）。断的是**整个正文**：
    `error_envelope` 之外还有别的地方可能把它带出去，而这一格要的是「客户端拿到的字节里没有」。
    """
    with build_world(tmp_path) as world:
        # 正对照：两列在库里真的写着（seed 落住了），否则下面的否定断言是空的
        with world.factory() as session:
            stored = session.execute(
                select(Document.object_key, Document.external_ref).where(
                    Document.id == world.document_id
                )
            ).one()
        assert tuple(stored) == (OBJECT_KEY, EXTERNAL_REF)

        response = world.read()

        assert response.status_code == 200, response.text
        for fragment in ("raw/1/7", "source.bin", EXTERNAL_REF, "object_key", "external_ref"):
            assert fragment not in response.text


# ------------------------------------------------------------------------ 404


def test_the_three_facts_share_one_404_sentence(tmp_path: Path) -> None:
    """不存在 / 属别的租户 / 已软删——三种事实逐字同一句话。

    第三种要**先证它本来是 200**：软删只写 `deleted_at`，行还在库里，「一篇已删除文档的主档」
    没有对外含义。不先跑正对照的话，一个恒 404 的实现同样绿。跨租户那条再断正文里不出现
    对面库的坐标，否则「同句」只是文案相同而数据仍在漏。
    """
    with build_world(tmp_path) as world:
        assert world.read(world.peer_document_id).status_code == 200
        world.soft_delete_document(world.peer_document_id)

        responses = [
            world.read(BIGINT_SIGNED_MAX),  # 本租户下没有这样一篇文档
            world.read(world.other_document_id),  # 属别的租户
            world.read(world.peer_document_id),  # 已软删
        ]

        assert [r.status_code for r in responses] == [404, 404, 404]
        assert {code_of(r) for r in responses} == {"not_found"}
        assert len({message_of(r) for r in responses}) == 1
        assert message_of(responses[0]) == _NOT_FOUND_MESSAGE
        assert str(world.other_kb_id) not in responses[1].text


def test_the_coordinate_404_is_not_merged_with_the_identity_403(tmp_path: Path) -> None:
    """身份层那句与坐标这句**不合并**：那是身份，这是坐标，运维据此分得清算法还是查数据。

    正对照排在同一条用例里：陌生租户的用户拿一个**真**文档 id 打进来必须 403（身份先答），
    而不是 404（坐标后答）。反过来（先读坐标再判身份）会让「这篇文档存在吗」变成
    越权者可探测的问题——而两种下场的实现都「看起来是拒了」。
    """
    with build_world(tmp_path) as world:
        forbidden = world.read(as_user=world.stranger_id)
        absent = world.read(BIGINT_SIGNED_MAX)

        assert forbidden.status_code == 403
        assert absent.status_code == 404
        assert message_of(forbidden) != message_of(absent)
        assert message_of(absent) == _NOT_FOUND_MESSAGE
        # 两句各有各的指向：身份那句不许提文档，坐标那句不许提用户。
        # 只断「不等」是不够的——`register_error_handlers` 换文案时两句可能悄悄并成一句。
        assert "文档" not in message_of(forbidden)
        assert "用户" not in message_of(absent)


# ------------------------------------------------------------------------ 422


@pytest.mark.parametrize(
    "raw",
    ["0", "-1", "abc", str(OVERSIZED), "1.5", "", " "],
    ids=lambda v: repr(v),
)
def test_a_garbage_coordinate_is_never_a_500(tmp_path: Path, raw: str) -> None:
    """垃圾坐标要么 422（pydantic 那一关）要么 404（路由匹配不到），**绝不 500**。

    越界那一档（`2**70`）尤其要紧：`BIGINT_SIGNED_MAX` 那道上界挡的是「SQLite 绑定参数期抛
    `OverflowError` → 用户侧 500」这条既有实测（2026-12-13）。`ValueError` 不是 API 面（规矩 21），
    但 422 与 500 是两种不同的运维处置。空串与纯空白走的是路由匹配（`/v1/documents/` 命中不到
    这一枚），所以判据只钉**不是 5xx**，而不是钉一个具体码。
    """
    with build_world(tmp_path) as world:
        response = world.read(raw)

        assert response.status_code < 500, response.text
        if response.status_code == 422:
            assert code_of(response) == "validation_failed"


def test_the_rejected_coordinate_is_not_echoed(tmp_path: Path) -> None:
    """422 只回字段路径与原因，**不回显提交值**（`register_error_handlers` 那条口径）。

    挑的三个值都是「不会在别处巧合出现」的串：`abc`、一枚 22 位十进制、`1.5`。
    拿 `0` 或 `1` 断不回显会被响应里另一个计数巧合满足，那条断言就是空的。
    """
    with build_world(tmp_path) as world:
        for raw in ("abc", str(OVERSIZED), "1.5"):
            response = world.read(raw)

            assert response.status_code == 422, response.text
            assert raw not in response.text


def test_a_zero_padded_coordinate_is_normalized(tmp_path: Path) -> None:
    """`0007` 读的是 7 号文档，不是「另一个坐标」。

    非 strict 的整数路径注解放行前导零（pydantic 宽松模式），于是同一篇文档有两种写法。
    这一格不是主张「前导零是契约」，而是钉住**归一化之后读的是同一行**——一个把它当字符串
    比对的实现会在这里 404，而那看起来像「文档不存在」。
    """
    with build_world(tmp_path) as world:
        padded = f"{world.document_id:04d}"
        assert padded != str(world.document_id)

        response = world.read(padded)

        assert response.status_code == 200, response.text
        assert data_of(response)["document_id"] == world.document_id


# ------------------------------------------------------------------------ 409


@pytest.mark.parametrize(
    ("column", "token", "dirty"),
    [
        ("source", "source", DIRTY_SOURCE),
        ("acl_level", "acl_level", DIRTY_ACL),
        ("version_status", "document_version.status", DIRTY_VERSION_STATUS),
    ],
    ids=["source", "acl_level", "version_status"],
)
def test_a_dirty_enum_is_a_409_that_points_at_the_column(
    tmp_path: Path, column: str, token: str, dirty: str
) -> None:
    """三枚枚举列任一座躺着成员外的值 → 409，message 指名坐标与列，**脏值只进日志**。

    为什么不「原样回显库里那个串」：调用方是按值分支的，一条没约定过的值让它分支不进任何一支，
    而端点仍回 200——那比 409 更坏（`services/documents/reads.py` 口径三）。
    列名的指向规则（`_unreadable_row`）：**主档两列不带表名**（`source` / `acl_level` 在
    document 与别处不歧义），**跨表那列带全名**（`document_version.status`——只写 `status`
    会让读者去改 `document.status`，那张表上真有一枚同名不同词汇表的列，这一族最坏的指错）。
    """
    with build_world(tmp_path) as world:
        if column == "version_status":
            world.poison_version_status(world.version_id)
        else:
            getattr(world, f"poison_{column}")(world.document_id)

        response = world.read()

        assert response.status_code == 409, response.text
        assert code_of(response) == "conflict"
        message = message_of(response)
        assert token in message
        assert str(world.document_id) in message
        assert dirty not in message
        if column in ("source", "acl_level"):
            assert "document_version" not in message


def test_a_dangling_pointer_is_a_409_not_a_404(tmp_path: Path) -> None:
    """指针非空而那一版读不到 ⇒ 409「当前版本读不到」，**不拿 404 那句顶替**。

    结构上这一支被 `fk_document_current_version`（SET NULL）挡死，到场即数据坏——用例用裸 SQL
    指一行不存在的版本绕过它（测试世界没开 SQLite 外键，见常量注记）。不翻 404 的理由
    （`_dangling_pointer` 的 docstring）：「文档不存在」那句是给三种正常事实准备的，拿它顶替
    数据损坏会把可修的问题说成查无此档；也不许静默按「未激活」渲染 null 三列——那是在响应里
    撒谎，而这枚指针正是检索与激活共用的那一份真相（规矩 10）。
    """
    with build_world(tmp_path) as world:
        world.point_to(world.document_id, DANGLING_VERSION_ID)

        response = world.read()

        assert response.status_code == 409, response.text
        assert code_of(response) == "conflict"
        message = message_of(response)
        assert _NOT_FOUND_MESSAGE not in message
        assert str(world.document_id) in message
        assert str(DANGLING_VERSION_ID) not in message  # 脏坐标只进 detail，走日志


# -------------------------------------------------------------------- 只读性


def test_the_read_writes_nothing(tmp_path: Path) -> None:
    """这一发请求：对 `document` 与 `document_version` 零写、整行逐字不变。

    读端点偷偷写库在这枚端点上有两种真坏法：「顺手把 `Document.status` 补一下」（那列零写者，
    第一个写者恰恰会是 GET）、「读不到就建占位行」——两种都不报错，而后者让一枚 GET 变成
    写路径（并撞上规矩 5 的提交点配额）。判据是**语句序列 + 整行回读**并列：只断响应字段
    看不出来，只断回读也看不出「写了又改回来」。

    **不断零 COMMIT**：`get_session` 在响应之后提交是规矩 5 钉住的那一处，读端点没有自己的事务，
    断「没有 COMMIT」等于把框架的提交点算成本端点的泄漏。
    """
    with build_world(tmp_path) as world:
        before = world.document_row(world.document_id)
        with world.factory() as probe, sql_trace_support.traced(probe) as captured:
            response = world.read()

        assert response.status_code == 200, response.text
        statements = [sql for sql, _ in captured]
        assert sql_trace_support.updates(captured, "document") == []
        assert sql_trace_support.updates(captured, "document_version") == []
        writes = [
            sql
            for sql in statements
            if sql.lstrip().upper().startswith(("UPDATE", "INSERT", "DELETE"))
        ]
        assert writes == [], writes
        assert world.document_row(world.document_id) == before


def test_the_read_path_takes_no_row_lock() -> None:
    """本模块的语法树里没有 `with_for_update`，也没有 `commit`。

    这条**只能按源码 AST 证，不能按语句证**——SQLite 方言把 `FOR UPDATE` 整段丢掉（
    `tests/test_api_jobs.py:641-664` 量过同一件事），「录下的 SQL 里没有 FOR UPDATE」是恒绿断言，
    而恒绿的守卫比没有守卫更糟。

    不取锁的理由在 `services/documents/reads.py` 口径四：`get_session` 在响应**之后**才提交，
    读端点若持住 `document` 主行，等于把整篇文档的激活、物化、重算排在一次慢轮询后面。
    步 AE 取锁的是**受理侧判重**，与本模块无关——别据此「顺手统一」成读也加锁。
    """
    calls = {
        node.func.attr
        for node in ast.walk(ast.parse(inspect.getsource(reads_module)))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }

    assert "with_for_update" not in calls
    assert "commit" not in calls
    assert "rollback" not in calls
    # 正对照：判据不是「AST 里一个调用都没有」
    assert {"execute", "first"} <= calls


def test_the_detail_selects_carry_the_tenant_predicate(tmp_path: Path) -> None:
    """两条 SELECT（主档与指针版本）的谓词都带 `tenant_id`。

    规矩 14 那一族：不带就是把跨租户存在性做成可探测的。版本读那条尤其容易被「反正指针是从
    本租户的行里拿的」说服而省掉——指针列本身可被绕过 ORM 的写入改成别租的值（悬空那格证的就是
    这类写入存在），谓词少这一列在单租户测试库里**完全看不出来**，只有看编译出的语句才能发现。
    """
    with build_world(tmp_path) as world:
        with world.factory() as probe, sql_trace_support.traced(probe) as captured:
            assert world.read().status_code == 200

        # `where_clause` 按 `" WHERE "`（单个空格）切，而编译出的语句在 `FROM` 与 `WHERE` 之间
        # 是换行——先归一化空白，否则切出空串、断言恒绿（这一族的假绿形状：装饰而非闸）
        flat = [" ".join(sql.split()) for sql, _ in captured]
        # 尾随空格是承重的：`FROM document ` 不匹配 `FROM document_version`
        document_selects = [sql for sql in flat if "FROM document " in sql]
        version_selects = [sql for sql in flat if "FROM document_version " in sql]
        assert document_selects and version_selects, captured
        for sql in document_selects + version_selects:
            assert "tenant_id" in sql_trace_support.where_clause(sql)

        world.soft_delete_document(world.document_id)
        assert world.read().status_code == 404


# ------------------------------------------------------------------ 服务层直调


def test_an_absurd_document_id_is_404_not_a_driver_error(tmp_path: Path) -> None:
    """绕开 pydantic 的直调方：`document_id=True` 与 `2**70` 都是 404，而不是「1 号文档」或 500。

    两条各自挡一种坏法。`bool` 是 `int` 的子类，`document_id=True` 会让谓词变成 `id == 1`——
    把「输入是垃圾」读成「租户的第一篇文档」，而那是一行**真存在的记录**。越界整数不挡的话，
    在 SQLite 上抛的是绑定参数期的 `OverflowError`（不在 `AppError` 映射表里 ⇒ 用户侧 500）。
    HTTP 那层 `le=` 挡的是这次请求（前面 422 那组已证），挡不住 P7 回调与运维脚本——
    **两侧各挡一次、不互相顶替**，这条用例的存在就是那半句的证据。
    """
    with build_world(tmp_path) as world:
        for absurd in (True, OVERSIZED, 0, -1):
            with pytest.raises(NotFoundError) as excinfo:
                world.detail(document_id=absurd)
            assert excinfo.value.detail["document_id"] == str(absurd)


def test_a_broken_tenant_coordinate_is_a_bug_not_a_404(tmp_path: Path) -> None:
    """`tenant_id` 坏成非正整数是**我方装配错了**，走裸 `ValueError`（规矩 21 → 500 + 日志）。

    与上一格刻意分两侧：`document_id` 是这次请求填的坐标，坏值说「本租户下没有这样一篇文档」
    完全成立；`tenant_id` 来自已过闸的 `ActorContext`，让它带着越界值触库的话谓词只是恒不成立，
    于是把「装配错了」读成「查无此文档」——那是把 bug 藏进一条正常响应。
    """
    with build_world(tmp_path) as world:
        with pytest.raises(ValueError) as excinfo:
            world.detail(tenant_id=0)

        assert "tenant_id" in str(excinfo.value)
        assert not isinstance(excinfo.value, NotFoundError)


def test_the_service_read_returns_scalars_not_entities(tmp_path: Path) -> None:
    """返回的是标量与枚举，不挂 ORM 实体——会话关掉之后仍读得到。

    挂实体的返回值一旦被调用方在会话关闭后读属性就是 `DetachedInstanceError`
    （与 `JobProgress` / `IntakeResult` 同一条理由）。这条用例的形状就是那个坏法的正对照：
    `detail()` 里的 Session 在返回前已经退出。枚举成员（而不是原始串）在这里就判完——
    翻成 JSON 里那个串是端点渲染层的事。
    """
    with build_world(tmp_path) as world:
        detail = world.detail()

        assert detail.source is DocumentSource.UPLOAD
        assert detail.acl_level is AclLevel.DEPARTMENT
        assert detail.status is VersionStatus.READY
        assert detail.document_id == world.document_id
        assert detail.current_version_id == world.version_id
        assert detail.version_no == 1
        assert detail.created_at == CLOCK
        # 未激活那篇三列同为 None，且类型上是「有值或 None」而不是缺字段
        draft = world.detail(document_id=world.draft_document_id)
        assert (draft.status, draft.version_no, draft.current_version_id) == (None, None, None)
