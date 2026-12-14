"""文档列表读端 `GET /v1/documents` 的用例：游标分页、谓词可见性、参数闸、只读性。

**证明范围**：SQLite 文件库 + `TestClient`。这一批证的是**分页契约与列表侧判据**——元素五列、
游标链不重不漏、`has_more` 由多取一行判、四种越界形状各落哪一档、这一发请求没偷偷写库。
「`deleted_at IS NULL` 在真 InnoDB 上是否真的隐身」「`limit(-1)` 在 MySQL 上是什么下场」
属 `tests/test_api_documents_list_mysql.py`（默认 skip），本文件不主张（规矩 13）。

与详情档（`test_api_documents_detail.py`）的**造世界差**是判定的：那边五篇文档各证一种
指针形状，这边要的是**同一库里的多行**——游标链、`has_more` 的「恰好整页」边界、kb 收窄，
都需要一个可数的行集，指针与版本行在这里一行都不建（列表不读它们，建了只会给只读性断言
添噪声）。两档各自 seed，不共享夹具：共享的 World 会让「详情要的指针形状」漏进列表的
语句录制里，而只读性那一格断的正是「这一发请求发了哪些语句」。

四族断言各自的存在理由：

1. **游标链整链跑**（六行按每页 2 条走三页，flags 恰为 (T, T, F)）：单页断言挡不住
   「第二页把第一页重发一遍」——那是 `before_id` 谓词写成 `<=` 或干脆没生效的形状，
   只有跨页并集与不重不漏能抓。
2. **`has_more` 用整页边界量**（kb_hr 恰好 5 行）：`page_size=5` 必须 `has_more=false` 且
   **不泄隔壁库那一行**——「多取一行」若漏了 kb 谓词，第 6 行来自隔壁库、判定当场翻红。
3. **参数闸两侧都要有反证**：`?page_size=0` 与 `?before_id=0` 各是一条承重判据的下场
   （游标停住 / 越界被读成没传）。内联最小应用那一格原本要「把 `search.py:90-92` 的 `Body`
   读数外推到 `Query` 做实」——2026-12-14 首跑**量得相反**：坏可空形状在 `Query` 上约束仍生效
   （422 而非 200），外推被否证，那一格改任版本哨兵（详见其 docstring）。
4. **服务层的三向越界各钉各的**：等值坐标越界 ⇒ 空页且**不触库**（SQLite 上触库是绑定期
   `OverflowError` → 500）；游标上溢 ⇒ **夹取**回首页（真库谓词本来就匹配全部，2026-12-14
   步 AA 真库读数的直接推论）；游标下溢 ⇒ 谓词照发、自然空页。三种「越界」方向不同，
   混成一支断言就看不出写反了哪一种。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

import pytest
from fastapi import FastAPI, Query
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
import sql_trace_support
from documents_api_support import auth
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.db.base import Base
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.db.models.enums import UserRole
from kb.main import create_app
from kb.services.documents import list_documents

#: 两枚时钟，naive UTC。列表侧没有指针那次 UPDATE 可以捎带 `UPDATED`（那是详情档的形状差），
#: 所以 `UPDATED` 用一条裸 SQL 落在主文档上——两列不同值，「渲染时把两格接反」才会红。
CLOCK = datetime(2026, 12, 14, 11, 23, 45, 123789)
UPDATED = datetime(2026, 12, 14, 12, 5, 6, 654321)

#: 越界坐标。等值用法在 SQLite 绑定参数期抛 `OverflowError` → 500（2026-12-13 实测，
#: `rules/http-entry.md` 的 `BIGINT_SIGNED_MAX` 一节）；比较用法（`id < 2**70`）在真库上
#: 匹配全部（步 AA 真库读数的对偶），这两条分别是服务层「短路」与「夹取」两支的地基。
OVERSIZED = 2**70

#: 服务层收的下界（HTTP 上界 `DOCUMENTS_PAGE_SIZE_MAX=100` 由 pydantic 挡，服务侧刻意不挡，
#: 见 `services/documents/reads.py` 列表口径第二条）。
PAGE_DEFAULT = 20

#: `data` 顶层只有一格。列表端点若哪天多外发一个顶层键，红在这条而不是红在文档对拍——
#: `test_api_docs.py` 比的是「文档字段 == 真响应键集」，这里比的是「实现没有多承诺」。
DATA_KEYS = frozenset({"documents"})
META_KEYS = frozenset({"has_more", "next_before_id"})
ELEMENT_KEYS = frozenset({"document_id", "kb_id", "title", "created_at", "updated_at"})

#: **永不许出现在列表元素里**的列。三枚枚举列是列表口径的核心（详情读它们并自判 409，
#: 列表根本不 SELECT——两侧刻意相反，见 `rules/http-entry.md` 步 AB）；其余是详情档已点名
#: 的禁发列，列表同样不许顺手带上。
FORBIDDEN_ELEMENT_KEYS = frozenset(
    {
        "source",
        "status",
        "acl_level",
        "object_key",
        "external_ref",
        "file_sha256",
        "size_bytes",
        "deleted_at",
        "current_version_id",
        "last_indexed_at",
        "owner_dept_id",
    }
)

#: `knowledge_base` 的 slug 不参与谓词断言，只用来让「软删整库」那次 UPDATE 有靶子。
#: 主文档（`updated_at` 被裸 SQL 改过的那篇）永远是 `hr_ids[0]`。
HR_TITLES = ("差旅报销制度", "考勤制度", "员工手册", "招聘流程", "绩效制度")
TITLE_SIDE = "侧翼文档"
TITLE_OTHER = "竞业协议"

#: 造脏值用的成员外串（与详情档同源）。列表元素里没有枚举列可污染——这一族用例断的就是
#: 「同一行、详情 409、列表 200」这对**刻意相反**的下场。
DIRTY_SOURCE = "synced"

#: 一个合法但库里不存在的 kb 坐标（远在 BIGINT 界内，过得了 pydantic 的 `le=`）。
#: 与「跨租的 kb」配对：两种「读不到」必须同形，否则列表页就成了知识库枚举机。
UNKNOWN_KB_ID = 987_654_321


@dataclass(frozen=True, slots=True)
class World:
    """一次用例的世界。所有 id 在 seed 的 Session 关闭前取成标量（同详情档的理由）。"""

    client: TestClient
    factory: sessionmaker[Session]
    tenant_id: int
    other_tenant_id: int
    admin_id: int
    member_id: int
    stranger_id: int
    kb_hr_id: int
    kb_side_id: int
    other_kb_id: int
    #: 主租户 `hr` 库的五篇。id 随 seed 序单调递增，`hr_ids[0]` 是时间列被改过的那篇。
    hr_ids: tuple[int, ...]
    #: 主租户隔壁库（`side`）的一篇。它存在的意义是让「隔壁库多一行」可被量到：
    #: `has_more` 若数错了库、kb 谓词若漏发，都会在这一行上露出来。
    side_id: int
    #: 属别的租户的一篇。跨租泄漏那一格断的是它**不出现**，正对照是它对自己租户出现。
    other_doc_id: int

    # -------------------------------------------------------------------- 端点

    def list_page(
        self,
        *,
        as_user: int | None = None,
        tenant: int | None = None,
        **params: object,
    ) -> Any:
        """发一发列表请求。**判 `is not None` 而不是判真值**：`page_size=0`、`before_id=0`
        这些正是要发的形状，被真值判断吞掉就会发成「没传」，用例从 422 的期望漂成 200 的绿。"""
        pairs = [f"{key}={value}" for key, value in params.items() if value is not None]
        url = "/v1/documents"
        if pairs:
            url = f"{url}?{'&'.join(pairs)}"
        return self.client.get(url, headers=self._who(as_user, tenant))

    def detail(self, document_id: int) -> Any:
        """同世界的详情一发。枚举不对称那格要「同一行、详情 409」作对证，不能隔档引。"""
        return self.client.get(f"/v1/documents/{document_id}", headers=self._who(None, None))

    def _who(self, as_user: int | None, tenant: int | None) -> dict[str, str]:
        return auth(
            self.tenant_id if tenant is None else tenant,
            self.admin_id if as_user is None else as_user,
        )

    # ---------------------------------------------------------------------- 库面

    def _raw(self, statement: str, **binds: Any) -> None:
        """裸 SQL（同详情档）：脏值本来就只从绕过 ORM 的那条路进来；软删时间列同理，
        夹具不替生产写者代班（`deleted_at` 的生产写者是步 AC 的删除端点）。"""
        with self.factory() as session:
            session.execute(text(statement), binds)
            session.commit()

    def poison_source(self, document_id: int, raw_value: str = DIRTY_SOURCE) -> None:
        self._raw(
            "UPDATE document SET source = :value WHERE id = :id",
            value=raw_value,
            id=document_id,
        )

    def soft_delete_document(self, document_id: int) -> None:
        self._raw("UPDATE document SET deleted_at = :at WHERE id = :id", at=CLOCK, id=document_id)

    def soft_delete_kb(self, kb_id: int) -> None:
        self._raw("UPDATE knowledge_base SET deleted_at = :at WHERE id = :id", at=CLOCK, id=kb_id)

    # ------------------------------------------------------------------ 服务层

    def direct(
        self,
        *,
        tenant_id: int | None = None,
        page_size: int = PAGE_DEFAULT,
        kb_id: object = None,
        before_id: object = None,
    ) -> Any:
        """直调服务层。三向越界（等值短路 / 游标夹取 / 游标下溢）经 HTTP 的 `Query` 闸到不了，
        而绕开 pydantic 的调用方（P7 回调、运维脚本）没有那一关——两侧各挡一次，不互相顶替。"""
        with self.factory() as session:
            return list_documents(
                session,
                tenant_id=self.tenant_id if tenant_id is None else tenant_id,
                page_size=page_size,
                kb_id=kb_id,  # type: ignore[arg-type]
                before_id=before_id,  # type: ignore[arg-type]
            )


def _times() -> dict[str, datetime]:
    return {"created_at": CLOCK, "updated_at": CLOCK}


def _ids(page: dict[str, Any]) -> list[int]:
    return [int(item["document_id"]) for item in page["documents"]]


@contextmanager
def build_world(tmp_path: Path) -> Iterator[World]:
    """装配一个只开了数据库的应用：列表读端不碰索引、不碰对象存储、不碰模型（同详情档）。"""
    engine: Engine = create_engine(f"sqlite:///{tmp_path / 'list.db'}")
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    with factory() as session:
        tenant = f.make_tenant(session, "acme")
        other = f.make_tenant(session, "globex")
        kb_hr = f.make_kb(session, tenant, "hr")
        kb_side = f.make_kb(session, tenant, "side")
        other_kb = f.make_kb(session, other, "ops")
        admin = f.make_user(session, tenant, "admin", role=UserRole.KB_ADMIN)
        member = f.make_user(session, tenant, "member")
        stranger = f.make_user(session, other, "stranger", role=UserRole.KB_ADMIN)

        hr_docs = [
            f.make_document(session, tenant, kb_hr, title, **_times()) for title in HR_TITLES
        ]
        side = f.make_document(session, tenant, kb_side, TITLE_SIDE, **_times())
        other_doc = f.make_document(session, other, other_kb, TITLE_OTHER, **_times())

        # 主文档的 `updated_at` 用裸 SQL 改出一枚与 CLOCK 不同的值：列表世界没有指针 UPDATE
        # 可以捎带它（详情档有），两枚时间列若同值，「两格渲染同一列」的实现就无案可翻。
        session.execute(
            text("UPDATE document SET updated_at = :at WHERE id = :id"),
            {"at": UPDATED, "id": hr_docs[0].id},
        )

        seeded: dict[str, Any] = {
            "tenant_id": int(tenant.id),
            "other_tenant_id": int(other.id),
            "admin_id": int(admin.id),
            "member_id": int(member.id),
            "stranger_id": int(stranger.id),
            "kb_hr_id": int(kb_hr.id),
            "kb_side_id": int(kb_side.id),
            "other_kb_id": int(other_kb.id),
            "hr_ids": tuple(int(doc.id) for doc in hr_docs),
            "side_id": int(side.id),
            "other_doc_id": int(other_doc.id),
        }
        session.commit()

    settings = Settings(_env_file=None, identity_source="trusted_headers")
    client = TestClient(
        create_app(settings, session_factory=factory), raise_server_exceptions=False
    )
    try:
        yield World(client=client, factory=factory, **seeded)
    finally:
        engine.dispose()


def code_of(response: Any) -> str:
    return str(response.json()["error"]["code"])


def page_of(response: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """成功体的 `(data, meta)` 一对。列表是仓内第一枚**用 `meta` 装判据**的读端——
    信封里 `meta` 可缺省，这一格断的恰是「这一枚端点必须带它」。"""
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] is True
    assert "meta" in body, body
    return dict(body["data"]), dict(body["meta"])


# -------------------------------------------------------------- 信封与元素列


def test_the_success_body_is_documents_plus_two_meta_keys(tmp_path: Path) -> None:
    """`data` 顶层只有 `documents`，`meta` 恰好 `has_more` + `next_before_id`。

    顶层同集是 `test_api_docs.py` 之外的第二道钉：那边证「文档 == 响应」，这边证「实现没有
    多承诺」。嵌一层 `page: {...}` 的写法会在这里红——字段表闸只比 `data` 顶层，嵌进去的
    子格从此脱离对拍（详情档「平铺才有闸」同一条理由，列表侧连元素列都不进闸，见下一格）。
    """
    with build_world(tmp_path) as world:
        data, meta = page_of(world.list_page())

        assert frozenset(data) == DATA_KEYS
        assert frozenset(meta) == META_KEYS


def test_an_element_carries_exactly_five_columns(tmp_path: Path) -> None:
    """每一篇固定五列，三枚枚举列与全部内部列都不在。

    元素内部列**没有字段表闸**（`_documented_data_fields` 取的是锚点后第一张表的第一列，
    也就是 `documents` 一格；列清单在文档第二张表里，靠人审——这句话同步写进了
    `docs/api.md` 的小节与步 AB 台账，免得下一个人以为这里有对拍）。同集断言因此不是装饰：
    它是这一族唯一的闸。
    """
    with build_world(tmp_path) as world:
        data, _ = page_of(world.list_page())
        element = data["documents"][0]

        assert frozenset(element) == ELEMENT_KEYS
        assert not (frozenset(element) & FORBIDDEN_ELEMENT_KEYS)


def test_the_time_columns_are_naive_iso_and_distinct(tmp_path: Path) -> None:
    """两枚时间列是 naive UTC 的 ISO 串（不带 `Z` 不带 `+00:00`），且**不是同一格**。

    主文档的 `updated_at` 在 seed 里被裸 SQL 改过（`UPDATED`），`created_at` 仍是 `CLOCK`——
    两值不同，渲染时把两列接同一个值的实现会红。库里存的就是裸值（`UTCDateTime`），补时区
    等于凭空造一个库没有的事实（与详情档同判据，逐字不重复其论证）。
    """
    with build_world(tmp_path) as world:
        data, _ = page_of(world.list_page())
        touched = next(i for i in data["documents"] if i["document_id"] == world.hr_ids[0])

        assert touched["created_at"] == CLOCK.isoformat()
        assert touched["updated_at"] == UPDATED.isoformat()
        for value in (touched["created_at"], touched["updated_at"]):
            assert "Z" not in value
            assert "+00:00" not in value


# ---------------------------------------------------------------- 排序与游标


def test_the_default_page_lists_the_tenants_documents_newest_first(tmp_path: Path) -> None:
    """默认页：本租户六篇、`document_id` 严格降序、末页仍回游标。

    排序键与游标键是同一列（`id DESC` + `before_id`）——这是游标分页自洽的前提，写在这里
    而不是只活在实现里：改成 `created_at DESC` 而游标仍是 id 的实现，会在下一页悄悄漏行，
    而单页断言抓不住，所以「严格降序」与下面的整链格配对。
    末页（`has_more=false`）的 `next_before_id` 也是**本页末项**而不是 null：空页才 null，
    推进一次拿到空页是自洽的，「停不停」由调用方按 `has_more` 判——这条契约写进 `docs/api.md`。
    """
    with build_world(tmp_path) as world:
        data, meta = page_of(world.list_page())
        ids = _ids(data)

        assert len(ids) == len(world.hr_ids) + 1
        assert ids == sorted(ids, reverse=True)
        assert len(set(ids)) == len(ids)
        assert frozenset(ids) == frozenset(world.hr_ids) | {world.side_id}
        assert meta["has_more"] is False
        assert meta["next_before_id"] == ids[-1]


def test_the_cursor_chain_walks_every_document_exactly_once(tmp_path: Path) -> None:
    """页大小 2 走完全链：三页、不重、不漏、`has_more` 逐页为 (T, T, F)。

    这条证的是 `before_id` 谓词的方向与开闭：写成 `<=` 第二页会重发第一页末项（集合有重），
    写成 `>` 会一页走不完（并集缺项）。单页断言两种都抓不住——只有整链的并集与不重不漏
    能同时钉住方向与开闭。
    """
    with build_world(tmp_path) as world:
        seen: list[int] = []
        cursor: int | None = None
        flags: list[bool] = []
        for _ in range(10):  # 上限只是防死循环；断言由「三页走完」自己判
            data, meta = page_of(world.list_page(page_size=2, before_id=cursor))
            seen.extend(_ids(data))
            flags.append(bool(meta["has_more"]))
            if not meta["has_more"]:
                break
            cursor = meta["next_before_id"]

        assert flags == [True, True, False]
        assert len(seen) == len(set(seen))
        assert frozenset(seen) == frozenset(world.hr_ids) | {world.side_id}


def test_has_more_is_decided_by_the_extra_row_not_by_a_second_query(tmp_path: Path) -> None:
    """kb_hr 恰好五篇：`page_size=5` 是整页而**没有第六行**，`page_size=4` 才有下一页。

    这一格挑的边界是「恰好等于行数」——`limit(page_size+1)` 只会在谓词漏了 kb 列时从隔壁库
    借到第六行，于是 `has_more` 翻真。换成人手数的 `count(*)` 实现对它同样绿，所以另配
    语句侧断言（只读性那格录语句序列，列表通路应当只有 SELECT）。
    """
    with build_world(tmp_path) as world:
        full, full_meta = page_of(world.list_page(kb_id=world.kb_hr_id, page_size=5))
        assert len(full["documents"]) == 5
        assert full_meta["has_more"] is False

        short, short_meta = page_of(world.list_page(kb_id=world.kb_hr_id, page_size=4))
        assert len(short["documents"]) == 4
        assert short_meta["has_more"] is True
        assert short_meta["next_before_id"] == _ids(short)[-1]


def test_an_exhausted_cursor_reads_an_empty_page_not_the_first_page(tmp_path: Path) -> None:
    """游标比所有 id 都小 ⇒ 200 + 空数组，而不是把「过界」读成「没传」回首页。

    这是坏可空形状（`Annotated[int, Query(...)] | None`，约束随联合类型失效、越界被读成
    未提供）在**合法值域内**的下场对照：`before_id=1` 合法、过界，正确形状回空页，
    「先普通读再回退默认」的实现会回首页——客户端以为自己翻到了下一页，实际拿到的是头部
    数据，重复而不是报错。下方内联那格量的是同一族在非法值域（0）上的形状。
    """
    with build_world(tmp_path) as world:
        smallest = min(min(world.hr_ids), world.side_id)
        data, meta = page_of(world.list_page(before_id=smallest))

        assert data["documents"] == []
        assert meta["has_more"] is False
        assert meta["next_before_id"] is None


# ---------------------------------------------------------------- 谓词与可见性


def test_a_soft_deleted_document_disappears_from_the_list(tmp_path: Path) -> None:
    """软删 ⇒ 不再列出；同用例内正对照（删前在场、删后其余五篇仍在）。

    正对照挡的是「谓词恒假」那一族假绿：`deleted_at.is_(False)` 与 `IS NULL` 在 SQLite 上
    对 `NULL` 时间戳同为恒假，只断「删后不在」会绿，配上「未删的仍在场」才红。
    （真库那一格 `test_api_documents_list_mysql.py` 重跑同样的配对——规矩 13。）
    """
    with build_world(tmp_path) as world:
        assert world.side_id in _ids(page_of(world.list_page())[0])

        world.soft_delete_document(world.side_id)
        data, _ = page_of(world.list_page())

        assert world.side_id not in _ids(data)
        assert frozenset(_ids(data)) == frozenset(world.hr_ids)


def test_the_list_never_leaks_across_the_tenant_boundary(tmp_path: Path) -> None:
    """本租户页面不含他租文档；正对照是他租管理员的页面**只有**他租那一篇。

    两半配对才有效：只断「不出现」对一个忘带租户谓词的读端也可能恰好没撞上（他租行在
    id 序里被页大小截掉），只断「自己那篇出现」又看不出谓词方向。同集断言把两种都堵上。
    """
    with build_world(tmp_path) as world:
        data, _ = page_of(world.list_page())
        assert world.other_doc_id not in _ids(data)

        theirs, _ = page_of(
            world.list_page(tenant=world.other_tenant_id, as_user=world.stranger_id)
        )
        assert _ids(theirs) == [world.other_doc_id]


def test_a_foreign_kb_and_an_unknown_kb_read_the_same_empty_page(tmp_path: Path) -> None:
    """跨租 kb 与不存在 kb：逐字同形的空页——列表不许是知识库枚举机。

    与详情档「三种事实同一句 404」同一族判据：`404` 与 `200 空页` 的差别在这里同样存在
    （「这个 kb_id 属于别人」vs「这个 kb_id 从不存在」），所以两侧同体同形。断的是**整个
    响应体逐字相等**，不只是都空。
    """
    with build_world(tmp_path) as world:
        foreign = world.list_page(kb_id=world.other_kb_id)
        unknown = world.list_page(kb_id=UNKNOWN_KB_ID)

        assert foreign.status_code == 200, foreign.text
        assert unknown.status_code == 200, unknown.text
        assert foreign.json() == unknown.json()
        assert _ids(dict(foreign.json()["data"])) == []


def test_kb_id_narrows_the_page_without_touching_other_libraries(tmp_path: Path) -> None:
    """`kb_id` 谓词与租户谓词**叠加**而非顶替：过滤到隔壁库只剩 side 那一篇。"""
    with build_world(tmp_path) as world:
        data, _ = page_of(world.list_page(kb_id=world.kb_side_id))
        assert _ids(data) == [world.side_id]

        data, _ = page_of(world.list_page(kb_id=world.kb_hr_id))
        assert frozenset(_ids(data)) == frozenset(world.hr_ids)


def test_a_soft_deleted_kb_still_lists_its_documents(tmp_path: Path) -> None:
    """软删的**知识库**不隐藏其文档——这是判定，不是遗漏。

    列表不 join `knowledge_base`：那一族的 `status` 是枚举列，整表进结果就进规矩 11 的两种
    坏法射程，而列表不需要它的任何一列。代价是「软删库后文档仍列出」，与今天 `/v1/search`
    也不按 kb 软删收窄是**同一个现状**；kb 软删的连带效果整族属「知识库读写」那一轮，
    已写进 `docs/api.md` 的小节与本用例点名。别「顺手补 join」把现状修成主张。
    """
    with build_world(tmp_path) as world:
        assert frozenset(_ids(page_of(world.list_page())[0])) >= frozenset(world.hr_ids)

        world.soft_delete_kb(world.kb_hr_id)
        data, _ = page_of(world.list_page())

        assert frozenset(_ids(data)) >= frozenset(world.hr_ids)


# ---------------------------------------------------------------- 参数闸（HTTP）


def test_out_of_range_page_size_is_422_not_clamped(tmp_path: Path) -> None:
    """`page_size` 的 0 / -1 / 101 / 500 一律 422，**不夹取**。

    下界挡的是「游标停住且零报错」：`page_size=0` 若放行，`limit(1)` 的多取一行预判让
    空数组配 `has_more=true`，`next_before_id` 取「本页最后一行」而本页没有行。上界夹取则
    会让客户端按 500 记账、按 100 收到步长——两套数（判据同 `search.py` 的 `top_k`）。
    四档同格跑：`0` 是等值边界、负数是「SQLite `limit(-1)`=不限行」那族的入口、
    101 与 500 是上界内外侧。
    **2026-12-14 变异复验的射程说明**：只摘 HTTP 的 `ge=1` 本格仍绿——服务层 `page_size < 1`
    的裸 `ValueError` 在 local 档同样落 422（`main.py:224` 的糖；生产档会是 500）。本格杀的是
    **双闸齐摘**：那一发实测红话 `assert 422 == 200`，停摆形状逐字进台账。
    """
    with build_world(tmp_path) as world:
        for bad in (0, -1, 101, 500):
            response = world.list_page(page_size=bad)
            assert response.status_code == 422, f"page_size={bad} -> {response.status_code}"
            assert code_of(response) == "validation_failed"


def test_before_id_zero_is_422_not_a_silent_first_page(tmp_path: Path) -> None:
    """`before_id=0` 是 422 而不是「读成没传、回首页」。

    这一格钉的是**本端点**的正确可空写法（`Annotated[int | None, Query(gt=0, ...)]`）在游标上
    的下场：越界必须 422。原先它还兼「`search.py:90-92` 的 `Body` 读数外推到 Query」的证据——
    那条外推已被内联哨兵格否证（`Query` 上坏写法也给 422，机制不同），本格的独立价值不变：
    在列表端点上「越界被读成没传」的名字是**回到第一页**，客户端以为自己翻到了下一页。
    """
    with build_world(tmp_path) as world:
        response = world.list_page(before_id=0)

        assert response.status_code == 422, response.text
        assert code_of(response) == "validation_failed"


def test_oversized_query_coordinates_are_422_not_500(tmp_path: Path) -> None:
    """`2**70` 作查询参数：pydantic 先跑 ⇒ 422，永远到不了绑定参数的 `OverflowError`。

    与详情档 `test_path_coordinates_are_422_not_500` 同族——路径与查询串都是字符串进、
    int 出，上界 `le=BIGINT_SIGNED_MAX` 的理由在两侧同一条（SQLite 绑定期溢出 → 裸
    `OverflowError` → 500，`BIGINT_SIGNED_MAX` import 自 `db/models/common.py`，单一真值）。
    """
    with build_world(tmp_path) as world:
        for params in ({"before_id": OVERSIZED}, {"kb_id": OVERSIZED}):
            response = world.list_page(**params)
            assert response.status_code == 422, f"{params} -> {response.status_code}"
            assert code_of(response) == "validation_failed"


def test_a_non_numeric_page_size_is_422(tmp_path: Path) -> None:
    """`?page_size=lots`：类型解析失败与越界同为 422，不回显提交值。

    `meta.problems` 带字段路径与原因、不带值（`core/errors.py` 既有判据），这里只断码——
    值回显那半由 `test_api_docs.py` 的错误码表与 `test_app.py` 钉，本文件不重复。
    """
    with build_world(tmp_path) as world:
        response = world.list_page(page_size="lots")

        assert response.status_code == 422, response.text
        assert code_of(response) == "validation_failed"


def test_query_values_arrive_as_strings_and_still_coerce(tmp_path: Path) -> None:
    """`?page_size=20`（串形态）→ 200。`Query` 不带 `strict=True` 的首证。

    步 Q 那条「路径值永远是字符串、`strict=True` 让端点恒不可用」只量过**路径参数**；
    查询串同样是字符串，方向应当一致，但按「区分实测与被告知」的格式它先记**推断**，
    这一格就是把它做成实测量的一发。带 `strict=True` 的实现会在这里红
    （`page_size=20` 变 422，端点恒不可用）。
    """
    with build_world(tmp_path) as world:
        response = world.list_page(page_size="20")

        assert response.status_code == 200, response.text
        assert len(page_of(response)[0]["documents"]) == len(world.hr_ids) + 1


def test_the_bad_nullable_query_shape_still_holds_its_bounds() -> None:
    """外推被否证：`Body` 上那条「约束随联合类型整条失效」的下场在 `Query` 上**不复现**。

    这一格原样内联坏形状 `Annotated[int, Query(...)] | None`（`search.py:90-92` 的读数打在
    `Body` 上，`Query` 上没有先例，只外面用正确写法就是拿主张当实测）。2026-12-14 首跑量到的是
    **422**（红话 `greater_than / loc ["query","before_id"]`）——约束在联合的 `int` 支上照旧生效。
    `Body` 那侧「越界被读成没传」更像**字段被找错了地方**而不是约束被放宽：两种机制不同，
    不能合并成「联合写法丢约束」一句话。

    本格因此改任两职：(1) 把这条否证钉成量具——写在这里而不是只进台账，否则下一个人还会
    按原外推改姿势；(2) **版本哨兵**——若哪天升级让 `Query` 也丢约束（向 `Body` 的下场对齐），
    这格红，提醒重裁两枚端点的可空写法。本端点选 `Annotated[int | None, Query(...)]` 的理由
    不再是「否则坏」，是「与 `search.py` 的好形状两族统一、判据一处真值」。
    本文件带 `from __future__ import annotations`，FastAPI 从模块 globals 解析字符串注解——
    `Query` 与 `Annotated` 必须是模块顶层 import（这个依赖就是「内联形状与端点同构」的一部分）。
    """
    app = FastAPI()

    @app.get("/probe")
    def probe(
        before_id: Annotated[int, Query(gt=0, le=BIGINT_SIGNED_MAX)] | None = None,
    ) -> dict[str, Any]:
        return {"success": True, "data": {"before_id": before_id}}

    response = TestClient(app).get("/probe?before_id=0")

    assert response.status_code == 422, response.text
    assert "greater_than" in response.text  # 约束仍挂在 query 参数上，没有被联合吞掉


# ---------------------------------------------------------------- 只读性与谓词形状


def test_the_list_read_writes_nothing(tmp_path: Path) -> None:
    """这一发请求零写：对 `document` / `knowledge_base` 无 UPDATE/INSERT/DELETE，行逐字不变。

    读端点偷偷写库在列表上的两种真坏法与详情档同族（「顺手补 status」「读不到建占位行」）。
    不断零 COMMIT——`get_session` 在响应之后提交是规矩 5 钉住的提交点。
    """
    with build_world(tmp_path) as world:
        before = _ids(page_of(world.list_page())[0])
        with world.factory() as probe, sql_trace_support.traced(probe) as captured:
            response = world.list_page(page_size=2)

        assert response.status_code == 200, response.text
        writes = [
            sql
            for sql, _ in captured
            if sql.lstrip().upper().startswith(("UPDATE", "INSERT", "DELETE"))
        ]
        assert writes == [], writes
        assert _ids(page_of(world.list_page())[0]) == before


def test_the_select_carries_the_predicates_and_the_cursor_shape(tmp_path: Path) -> None:
    """编译出的列表语句：租户谓词、软删谓词、`ORDER BY document.id DESC`、`LIMIT` 四件齐。

    按**语句**断而不是只看响应——少带 `tenant_id` 在双租户小库里可能恰好看不出来（他租行
    被页大小截掉），`deleted_at IS NULL` 写成 `IS 0` 在响应上完全正常（SQLite 侧两形恒假同
    症状），只有谓词形状能点名。`FROM document ` 的尾随空格是承重的：不匹配 `document_version`。
    """
    with build_world(tmp_path) as world:
        with world.factory() as probe, sql_trace_support.traced(probe) as captured:
            assert world.list_page(page_size=2, kb_id=world.kb_hr_id).status_code == 200

        flat = [" ".join(sql.split()) for sql, _ in captured]
        selects = [sql for sql in flat if "FROM document " in sql]
        assert selects, captured
        statement = [sql for sql in selects if "LIMIT" in sql]
        assert statement, captured
        sql = statement[0]
        where = sql_trace_support.where_clause(sql)
        assert "tenant_id" in where
        assert "deleted_at IS NULL" in where
        assert "kb_id" in where
        assert "ORDER BY document.id DESC" in sql


# ---------------------------------------------------------------- 身份


def test_the_list_needs_identity_and_answers_401_without_it(tmp_path: Path) -> None:
    """无身份头 ⇒ 401，与详情/进度端点同一句（身份接缝，不在本端点自建）。"""
    with build_world(tmp_path) as world:
        response = world.client.get("/v1/documents")

        assert response.status_code == 401, response.text
        assert code_of(response) == "unauthorized"


def test_role_does_not_change_the_list(tmp_path: Path) -> None:
    """admin 与 member 拿到同一页——可见性**只到租户边界**，用户已裁。

    读不设角色闸、写设（`require_document_admin` 属步 AC），这条不对称是判定；本格钉的是
    读侧那一半。删掉 `ActorDep` 换成固定租户常量的实现会红在第一格（匿名 200）。
    """
    with build_world(tmp_path) as world:
        as_admin = _ids(page_of(world.list_page())[0])
        as_member = _ids(page_of(world.list_page(as_user=world.member_id))[0])

        assert as_admin == as_member


# ---------------------------------------------------------------- 服务层直调


def test_the_service_refuses_garbage_it_cannot_honestly_answer(tmp_path: Path) -> None:
    """直调侧的空页/夹取之外，还有「诚实答案是 bug」的一族：裸 `ValueError`（规矩 21）。

    `tenant_id=0`：`ActorContext` 已过闸，坏成非正是我方装配错了——翻成空页会把 bug 藏进
    正常响应（同详情档 `test_a_broken_tenant_coordinate_is_a_bug_not_a_404` 的分界）。
    `page_size=0`：服务侧的下界只挡这一族（HTTP 的 `ge=1` 在前面另有其人）——「多取一行」的
    预判在 0 上会给出 `has_more=true` 的空页，那是游标停住的本体，不许在库里活着。
    `before_id` 的 bool / 字符串：游标是**我方发出去的**数，收到垃圾说明装配错了；等值坐标
    （`kb_id`）的垃圾则是调用方填的坐标，所以下一格翻成空页——两种坏法方向不同，不合并。
    """
    with build_world(tmp_path) as world:
        with pytest.raises(ValueError) as excinfo:
            world.direct(tenant_id=0)
        assert "tenant_id" in str(excinfo.value)

        with pytest.raises(ValueError) as excinfo:
            world.direct(page_size=0)
        assert "page_size" in str(excinfo.value)

        for garbage in (True, "7"):
            with pytest.raises(ValueError) as excinfo:
                world.direct(before_id=garbage)
            assert "before_id" in str(excinfo.value)


def test_impossible_kb_coordinates_read_an_empty_page_without_the_db(tmp_path: Path) -> None:
    """等值坐标越界/非整数 ⇒ 空页且**一条语句都不发**。

    `bool` 半边是承重的那半：`True` 是 `int` 1，库里真有一行 id=1 的 kb——不短路就把
    「输入是垃圾」读成「他要这个库」。越界半边挡的是 SQLite 绑定期 `OverflowError` → 500
    （真库上恒不成立，步 AA 已量，两方言同形靠的就是这句短路）。`captured == []` 是这条
    主张的机器形态——服务直调不经身份层，这个断言因此是干净的（HTTP 通路上它会被 SELECT
    噪声泡掉）。
    """
    with build_world(tmp_path) as world:
        with world.factory() as probe, sql_trace_support.traced(probe) as captured:
            huge = world.direct(kb_id=OVERSIZED)
        assert captured == []
        assert huge.items == ()
        assert huge.has_more is False
        assert huge.next_before_id is None

        with world.factory() as probe, sql_trace_support.traced(probe) as bool_captured:
            by_bool = world.direct(kb_id=True)
        assert bool_captured == []
        assert by_bool.items == ()


def test_an_oversized_before_id_clamps_to_the_first_page(tmp_path: Path) -> None:
    """游标上溢：**夹取**到 `BIGINT_SIGNED_MAX`，谓词照发、回首页。

    与上一格方向相反且理由不同：真库上 `id < 2**70` **匹配全部**（步 AA 真库读数的对偶，
    `tests/test_api_documents_list_mysql.py` 重取一次点名读数）——夹取不改变任何行的去留，
    只是让同一谓词在 SQLite 上不发抖。等值坐标不能这么修（`kb_id = 2**70` 夹到上界就变成
    「匹配那个 id」，把垃圾读成坐标），所以一夹一短，别「顺手统一」。
    """
    with build_world(tmp_path) as world:
        first = world.direct()
        clamped = world.direct(before_id=OVERSIZED)

        assert [item.document_id for item in clamped.items] == [
            item.document_id for item in first.items
        ]
        assert clamped.has_more == first.has_more


def test_a_zero_before_id_yields_an_empty_page_not_the_first(tmp_path: Path) -> None:
    """游标下溢（直调专属，HTTP 由 `gt=0` 先 422）：谓词 `id < 0` 照发，自然空页。

    不特判回首页——「游标比一切行都小」如实描述的是「已经翻过头」的位置，回首页才是撒谎。
    与上一格同族同文件并列，就是为了把「上溢夹、下溢发」这两向写在一处，免得后人合并成
    「一律夹取」。
    """
    with build_world(tmp_path) as world:
        zero = world.direct(before_id=0)

        assert zero.items == ()
        assert zero.has_more is False
        assert zero.next_before_id is None


# ---------------------------------------------------------------- 枚举不对称


def test_a_dirty_enum_row_still_lists_while_the_detail_409s(tmp_path: Path) -> None:
    """列表口径的核心读数：同一行、脏 `source`，列表 200 含它、详情 409 指它。

    详情一行，读不懂 ⇒ 409 可归因；列表一整页，一行脏值毒整页（409）或静默丢行（违规矩 10），
    两侧唯一各自干净的解是「详情窄读+自判」与「列表根本不取那几列」。**刻意相反**——
    「顺手统一」的方向无论哪边都错（canonical 在 `rules/http-entry.md` 步 AB 一节）。
    """
    with build_world(tmp_path) as world:
        victim = world.hr_ids[0]
        world.poison_source(victim)

        data, _ = page_of(world.list_page())
        assert victim in _ids(data)

        detail = world.detail(victim)
        assert detail.status_code == 409, detail.text
        assert code_of(detail) == "conflict"


def test_an_empty_page_carries_empty_documents_not_a_missing_key(tmp_path: Path) -> None:
    """游标耗尽时 `documents` 仍是 `[]` 而不是键消失。

    键恒在场是上传回执那族的既有判据（客户端按键名分支），列表把同一条带过来：对「读不到」
    的实现可以是省键、可以是 null、可以是空数组——只有第三种让 `has_more=false` 与
    「这一页没有更多了」逐字对上，前两种在 `test_api_docs.py` 的键集对拍里恰好都长得像对
    （它比的是成功那发的键集，空页不发对拍——所以这条要自己钉）。
    """
    with build_world(tmp_path) as world:
        response = world.list_page(before_id=min(min(world.hr_ids), world.side_id))
        body = response.json()

        assert body["success"] is True
        assert "documents" in body["data"]
        assert body["data"]["documents"] == []


def test_a_second_page_of_the_side_kb_is_the_empty_page(tmp_path: Path) -> None:
    """单行库的第二页：游标=那行 id ⇒ 空页三件套（`[]` / false / null）。

    这条是「整页恰好一行」在**谓词收窄后**的下场：`rows` 只有一行、`len(rows) > page_size`
    恒假，所以第一页就是末页（`has_more=false`）——它和上一条（5 行整页）成对，把「等于」
    与「超过」两支都量到。第二页**仍可推进**且拿到空页三件套：游标契约里「末页也给
    `next_before_id`」那一支，兑现的就是这里——客户端若照 `next_before_id` 再发一次，
    拿到的是空而不是错。
    """
    with build_world(tmp_path) as world:
        first, first_meta = page_of(world.list_page(kb_id=world.kb_side_id, page_size=1))
        assert _ids(first) == [world.side_id]
        assert first_meta["has_more"] is False
        assert first_meta["next_before_id"] == world.side_id

        second, second_meta = page_of(
            world.list_page(kb_id=world.kb_side_id, page_size=1, before_id=world.side_id)
        )
        assert second["documents"] == []
        assert second_meta["has_more"] is False
        assert second_meta["next_before_id"] is None
