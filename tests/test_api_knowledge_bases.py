"""知识库四枚端点的 HTTP 面：键集、slug 派生、撞号两档、分页越界、归档。

**证明范围**：SQLite 文件库 + `TestClient`，`IDENTITY_SOURCE=trusted_headers`。真依赖读数
（`utf8mb4_0900_ai_ci` 的大小写与重音折叠、NO PAD、归档后上传真的 409）住在
`tests/test_knowledge_bases_mysql.py`——两批不因对方改口径（规矩 13）。替身级结构上**证不了**
折叠那一族：SQLite 区分大小写，所以「`HR` 与 `hr` 是同一个键」在这边只能是两条，
本文件因此不主张它，只把派生算法的形状钉住。

本文件有一条与名册那批不同的硬约束，它决定了大半断言的落点：**`error.detail` 不出信封**。
`core/errors.py:failure_reads` 只交 `(code, message)`，`error_envelope` 的 body 只有
`{code, message}`，于是 `detail.reason` / `detail.stage` 在 HTTP 面**结构上不可读**。
所以判定点分两侧：
- **`reason` 码（`slug_taken` / `kb_write_not_applied`）改由 `error.message` 钉**——那些文案里
  恰好带着可分辨的句子（撞号那句含 slug 本身），且 message 按设计就是外发的（不是「不回显」，
  见 `.claude/rules/http-entry.md` 那条反向假绿）；
- **只有 `detail` 说话的下场**（三种角色闸 reason、两个 `stage`、`checked_*` 的七句 slug 话术）
  改走**直调服务层** + `pytest.raises(...).value.detail`。

另有一处次序事实会在写用例时被想当然：pydantic 的体校验**排在角色闸之前**（闸是服务函数第一句，
而服务函数在依赖解析之后才被调用）。所以「非管理员 + 坏体」是 **422 而不是 403**，
「闸先跑」只对**服务层的工作**成立（不存在的坐标 → 403 不是 404；已占用的 slug → 403 不是 409）。
两族各配一发，别把它们混成一句「闸排在最前」。

九族断言各自的存在理由：

1. **信封拆不到的判定点走直调**（上面那段）。
2. **`slug` 显式与派生是两条通路**：留空由 name 派生（strip + 折叠 + 非 `[a-z0-9]` 归 `-`），
   派生不出合法 ASCII 时回落 `kb-<摘要>`；显式那一支**不派生**，所以 `"HR"` 该被拒而不是被改写。
3. **撞号分两档**：Python 精确同名 → 200 `already`（幂等重放）；异名折叠同键 → 409 且点名那串
   slug（那是两个不同的库在争一把钥匙）。判档用的是 `existing.name == checked_name`，
   所以另外配一发「库里有 `travel notes`、请求交 `Travel Notes`」→ 409 而不是 200。
4. **`IntegrityError` 那一支是真通路不是仪式**：`find_kb_by_slug` 与 INSERT 之间没有锁
   （本包刻意不取 `FOR UPDATE`），所以并发下它会带着「库里其实有那一行」进来。
   那一支里三档各一发，其中「墓碑占位」那一档**不需要替身**——它自然可达，
   且是唯一能证「复核读不带 `deleted_at`、`read_kb_row` 带」这处差别的形状。
5. **PUT 的三格全必填且不带默认**（`api/roster.py` 口径二的同款）：给任何一格默认，
   PUT 就在语义上退成 PATCH。每发缺字段用例都配一次「库里那一格没被改动」。
6. **`status` 是枚举注解，于是 HTTP 侧的坏值落在 pydantic**，服务层那句
   `status 只能是 active, archived 之一` 经 HTTP **不可达**——它护的是不走请求体的入口，
   由一发直调证它不是装饰。
7. **归档只挡新上传、不收回可见性**：所以已归档的库必须**仍出现在列表里**、仍读得到详情，
   否则 `PUT` 那唯一一把反锁就在界面上点不到（`reads.py` 口径二）。
8. **读端不设角色闸**（`reads.py` 口径一）。这一族配一发 member 拿 200 的正面对拍——
   那条不对称将来一定有人来「修对称」。
9. **成功码恒 200**：与 `api/acl.py` / `api/roster.py` 同一条现量（
   `grep -rn "status_code" src/kb/api/` 只有 `health.py` 一处），本模块拿 AST 一次钉全模块。
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from sqlalchemy import String, cast, create_engine, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
import roster_support as rs
from kb.api import knowledge_bases as kb_module
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.core.errors import ConflictError, PermissionDeniedError, ValidationError
from kb.db.base import Base
from kb.db.models import Document, KnowledgeBase
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.db.models.content import (
    KB_DESCRIPTION_MAX_LENGTH,
    KB_NAME_MAX_LENGTH,
    KB_SLUG_MAX_LENGTH,
)
from kb.db.models.enums import KnowledgeBaseStatus
from kb.main import create_app
from kb.services.acl.guards import _NOT_KB_ADMIN_MESSAGE
from kb.services.knowledge_bases import reads, writes

#: 上界与键集**按字面值写死**，不直接引用被测模块的常量：引用它就等于让「常量写错」与
# 「用例跟着一起错」互相印证。代价由 `test_the_frozen_literals_still_match_the_source` 偿还。
_PAGE_SIZE_DEFAULT = 100
_PAGE_SIZE_MAX = 500
_NAME_MAX = 200
_SLUG_MAX = 128
_DESCRIPTION_MAX = 1000

_KB_PATHS = {
    ("POST", "/v1/knowledge-bases"),
    ("GET", "/v1/knowledge-bases"),
    ("GET", "/v1/knowledge-bases/{kb_id}"),
    ("PUT", "/v1/knowledge-bases/{kb_id}"),
}
_ENDPOINT_NAMES = {
    "create_a_knowledge_base",
    "read_knowledge_bases",
    "read_one_knowledge_base",
    "replace_knowledge_base",
}

#: 三种体的键集各不相同，且「列表元素没有 description」是刻意的（详情才交描述）。
_CHANGE_KEYS = {"result", "knowledge_base_id", "name", "slug", "description", "status"}
_ENTRY_KEYS = {"knowledge_base_id", "name", "slug", "status"}
_DETAIL_KEYS = _ENTRY_KEYS | {"description", "profile_id", "document_count"}
_META_KEYS = {"has_more", "next_after_id"}

_NOT_FOUND_MESSAGE = "知识库不存在"


class _Api:
    """文件库 SQLite + 名册世界 + 关掉的异常上抛。

    三件事各自有理由，缺一件就是另一种坏法：`sqlite:///{path}` 而不是内存库
    （`def` 端点跑在 starlette 线程池，内存库每条连接是一个独立空库，症状是端点 500）；
    `raise_server_exceptions=False`（否则 500 那一档量不到生产形状，异常会抛回用例里）；
    `identity_source="trusted_headers"`（本文件不测会话，名册夹具给的是 id 而不是票）。
    """

    def __init__(self, tmp_path: Path) -> None:
        self.engine: Engine = create_engine(f"sqlite:///{tmp_path / 'knowledge_bases.db'}")
        Base.metadata.create_all(self.engine)
        self.factory: sessionmaker[Session] = build_session_factory(self.engine)
        self.world = rs.seed_world(self.factory)
        self.app = create_app(
            Settings(_env_file=None, identity_source="trusted_headers"),
            session_factory=self.factory,
        )
        self.client = TestClient(self.app, raise_server_exceptions=False)

    def close(self) -> None:
        self.engine.dispose()

    def headers(self, user_id: int, tenant_id: int | None = None) -> dict[str, str]:
        return {
            "x-tenant-id": str(tenant_id or self.world.tenant_id),
            "x-user-id": str(user_id),
        }

    def as_admin(self) -> dict[str, str]:
        return self.headers(self.world.admin_id)

    def seed_kb(
        self,
        *,
        name: str,
        slug: str,
        description: str | None = None,
        status: str = KnowledgeBaseStatus.ACTIVE.value,
        tenant_id: int | None = None,
    ) -> int:
        """绕过端点直插一行——撞号与归档那几格需要一个「已经在库里」的前态。

        **这里没有 `deleted_at=` 参数**，墓碑一律走 `tombstone_kb` / `tombstone_document`。
        理由不是风格：`rs.TOMBSTONE_MOMENT` 是一枚 **SQL 字面串**（`"2026-12-16 00:00:00"`），
        喂给裸 SQL 参数没问题，喂给 ORM 的 `DateTime` 列则当场
        `TypeError: SQLite DateTime type only accepts Python datetime and date objects`。
        名册侧全部墓碑都是裸 UPDATE（`roster_support.tombstone_department` 同判），本文件跟上。
        """
        with self.factory() as session:
            row = KnowledgeBase(
                tenant_id=tenant_id or self.world.tenant_id,
                name=name,
                slug=slug,
                description=description,
                status=status,
                created_by=self.world.admin_id,
            )
            session.add(row)
            session.commit()
            return int(row.id)

    def seed_document(self, kb_id: int) -> int:
        with self.factory() as session:
            row = Document(
                tenant_id=self.world.tenant_id,
                kb_id=kb_id,
                title="差旅报销制度",
            )
            session.add(row)
            session.commit()
            return int(row.id)

    def tombstone_kb(self, kb_id: int) -> None:
        """`knowledge_base.deleted_at` 今天零写者（本包四枚端点一个都不写），只能裸 SQL 造。"""
        with self.factory() as session:
            session.execute(
                text("UPDATE knowledge_base SET deleted_at = :when WHERE id = :id"),
                {"when": rs.TOMBSTONE_MOMENT, "id": kb_id},
            )
            session.commit()

    def tombstone_document(self, document_id: int) -> None:
        """同一支 UPDATE 换一张表——**不能拿 `tombstone_kb` 代劳**。

        那条写死在 `knowledge_base` 上，喂文档 id 进去会按 id 撞上**同号的库行**并把人家软删掉，
        于是「只挡软删的那篇」变成「整库少一篇」，而后者仍然绿（`document_count` 照样是 1）。
        两张表同名列不等于同一个量具（`roster_support.tombstone_department` 的模块注释踩过一次）。
        """
        with self.factory() as session:
            session.execute(
                text("UPDATE document SET deleted_at = :when WHERE id = :id"),
                {"when": rs.TOMBSTONE_MOMENT, "id": document_id},
            )
            session.commit()

    def poison_status(self, kb_id: int, value: str) -> None:
        """枚举列的脏值在 SQLite 上可直接写（`enum_column` 不设 `validate_strings`）。"""
        with self.factory() as session:
            session.execute(
                text("UPDATE knowledge_base SET status = :bad WHERE id = :id"),
                {"bad": value, "id": kb_id},
            )
            session.commit()

    def read_status(self, kb_id: int) -> str | None:
        """规矩 11：窄列 + `cast(..., String())`，整实体加载在脏值上会炸。"""
        with self.factory() as session:
            return session.scalar(
                select(cast(KnowledgeBase.status, String())).where(KnowledgeBase.id == kb_id)
            )

    def read_created_by(self, kb_id: int) -> int | None:
        with self.factory() as session:
            return session.scalar(select(KnowledgeBase.created_by).where(KnowledgeBase.id == kb_id))


@pytest.fixture
def api(tmp_path: Path) -> Iterator[_Api]:
    harness = _Api(tmp_path)
    try:
        yield harness
    finally:
        harness.close()


def _send(
    api: _Api,
    method: str,
    path: str,
    payload: Any = None,
    headers: dict[str, str] | None = None,
) -> Any:
    call = getattr(api.client, method)
    sent = headers if headers is not None else api.as_admin()
    if payload is None and method == "get":
        return call(path, headers=sent)
    return call(path, headers=sent, json=payload)


def _codes(response: Any) -> str:
    return str(response.json()["error"]["code"])


def _message(response: Any) -> str:
    return str(response.json()["error"]["message"])


def _data(response: Any) -> dict[str, Any]:
    return dict(response.json()["data"])


def _meta(response: Any) -> dict[str, Any]:
    return dict(response.json()["meta"])


def _problem_fields(response: Any) -> list[str]:
    """pydantic 422 与服务层 422 共用 `validation_failed`，`meta.problems` 是唯一的分辨器。"""
    meta = response.json().get("meta") or {}
    return [str(item["field"]) for item in meta.get("problems") or []]


def _source_tree() -> ast.Module:
    return ast.parse(Path(kb_module.__file__).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 一、路由与信封


def _kb_routes(app: FastAPI) -> set[tuple[str, str]]:
    """装配后的运行时路由树里，知识库那一族的 `(方法, 路径)`。

    **必须递归**：本版 FastAPI（0.165）的 `include_router` 不扁平化——`app.routes` 末尾是一个
    `_IncludedRouter`，真路由挂在它的 `original_router.routes` 里。只扫顶层会一枚都收不到，
    于是这一发退成「空集合与空集合比对」的假绿。canonical 那份 walker 在
    `tests/test_api_docs.py::_leaf_api_routes`，这里是第二份抄本，坏法由下面那句非空守卫兜住
    （两份抄本会随 FastAPI 升级一起漂，而那句守卫把「漂」从静默变成红）。
    """
    found: set[tuple[str, str]] = set()

    def walk(routes: object) -> None:
        for route in routes if isinstance(routes, list) else []:
            if isinstance(route, APIRoute):
                for method in route.methods or ():
                    if method != "HEAD":
                        found.add((method, route.path))
            inner = getattr(getattr(route, "original_router", None), "routes", None)
            if inner:
                walk(inner)

    walk(app.routes)
    kb_only = {key for key in found if key[1].startswith("/v1/knowledge-bases")}
    assert kb_only, "一枚知识库路由都没收到，量具在跟空集合比"
    return kb_only


def test_the_router_declares_the_kb_surface_and_nothing_else(api: _Api) -> None:
    """路由集合与常量同集：多挂一枚、少挂一枚、路径写歪一枚，都在这里红。

    两条量具故意不同形：一条读**应用装配后**的运行时路由树（挂载位写错就抓不到），
    一条数 `kb_module.router.routes`（在 router 内部多塞一枚不挂上装配的也会被抓）。
    """
    assert _kb_routes(api.app) == _KB_PATHS
    assert len(kb_module.router.routes) == len(_KB_PATHS)


def test_create_returns_the_six_key_receipt(api: _Api) -> None:
    response = _send(api, "post", "/v1/knowledge-bases", {"name": "差旅制度"})

    assert response.status_code == 200
    assert response.json()["success"] is True
    body = _data(response)
    assert set(body) == _CHANGE_KEYS
    assert body["result"] == "created"
    assert body["status"] == KnowledgeBaseStatus.ACTIVE.value
    assert body["description"] is None


def test_the_list_entry_carries_no_description_and_detail_does(api: _Api) -> None:
    """列表四键 / 详情七键是两处不同的字段表，正对照排在同一发里。

    只断「列表没有 description」会放过「两端都漏了 description」；把详情一起读回来，
    那一格才证明「是列表刻意不收，不是渲染层整体丢了它」。
    """
    kb_id = api.seed_kb(name="差旅制度", slug="travel")

    entry = _send(api, "get", "/v1/knowledge-bases").json()["data"]["knowledge_bases"][0]
    detail = _data(_send(api, "get", f"/v1/knowledge-bases/{kb_id}"))

    assert set(entry) == _ENTRY_KEYS
    assert "description" not in entry
    assert set(detail) == _DETAIL_KEYS
    assert detail["description"] is None


def test_detail_counts_only_live_documents(api: _Api) -> None:
    """`document_count` 是现算的聚合，且软删的那篇不进数。"""
    kb_id = api.seed_kb(name="差旅制度", slug="travel")
    api.seed_document(kb_id)
    api.tombstone_document(api.seed_document(kb_id))

    detail = _data(_send(api, "get", f"/v1/knowledge-bases/{kb_id}"))

    assert detail["document_count"] == 1
    assert detail["profile_id"] is None  # 本包不写那一列，恒 null 是诚实而非坏一格


def test_no_endpoint_declares_a_response_status_code() -> None:
    """成功码恒 200：判据走 AST 而不是源文本——docstring 里成段出现 `status_code` 这个词。

    收两件事：装饰器参数里不出现 `status_code=`，且全模块不出现整数字面量 `201`
    （后者挡的是「用 `status_code=201` 之外的写法新建返回 201」，例如另造一个 Response）。
    """
    keywords: set[str] = set()
    integers: set[int] = set()
    for node in ast.walk(_source_tree()):
        if isinstance(node, ast.Call):
            keywords.update(kw.arg or "" for kw in node.keywords)
        elif isinstance(node, ast.Constant) and isinstance(node.value, int):
            integers.add(node.value)

    assert "status_code" not in keywords
    assert 201 not in integers


def test_every_kb_endpoint_takes_the_actor_dependency() -> None:
    """四枚端点全都声明 `actor`——漏一枚就是漏一道身份闸，而它不会自己红。

    名字集合与路由集合一起对拍：有人新写一枚端点而没进 `_ENDPOINT_NAMES`，这里红。
    """
    params: dict[str, list[str]] = {}
    decorated: set[str] = set()
    for node in _source_tree().body:
        if not isinstance(node, ast.FunctionDef):
            continue
        for decorator in node.decorator_list:
            if not (isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute)):
                continue
            attr = decorator.func.attr
            if attr.startswith("route") or attr in {"get", "post", "put", "delete"}:
                decorated.add(node.name)
        params[node.name] = [arg.arg for arg in node.args.args]

    assert decorated == _ENDPOINT_NAMES
    for name in _ENDPOINT_NAMES:
        assert "actor" in params[name]


def test_the_frozen_literals_still_match_the_source() -> None:
    """本文件写死的上界与源码常量对拍；`is` 只钉在**同一个对象被 import 过来**的那几格上。

    三条区分，弄错方向就得到两种坏断言：

    1. 源码那三枚宽度是从模型 import 的（`api/knowledge_bases.py` 头部），所以
       `kb_module._KB_DESCRIPTION_MAX_CHARS is KB_DESCRIPTION_MAX_LENGTH` 是真判据——
       有人把源码改回自己写一个字面量，`is` 当场红而 `==` 不红。
       它成立的前提是「值在小整数缓存（-5..256）之外」，1000 满足；
       128 / 200 被 CPython intern，两个独立字面量也 `is`，那种断言是装饰，因此退成 `==`。
    2. `_PAGE_SIZE_DEFAULT` / `_PAGE_SIZE_MAX` 是 API 模块自己的字面量，本文件也写了一份，
       两枚独立写下的 100 恒 `is`（intern），而 500 在缓存外、两枚独立字面量**永不** `is`——
       所以这一族只能 `==`，用 `is` 会在正确代码上红。
    3. 不做 `x is x` 那种自反断言，它恒真。
    """
    assert kb_module._KB_DESCRIPTION_MAX_CHARS is KB_DESCRIPTION_MAX_LENGTH
    assert kb_module._KB_NAME_MAX_CHARS == KB_NAME_MAX_LENGTH  # 200 被 intern，is 是装饰
    assert kb_module._KB_SLUG_MAX_CHARS == KB_SLUG_MAX_LENGTH  # 128 同上
    assert kb_module._PAGE_SIZE_DEFAULT == _PAGE_SIZE_DEFAULT
    assert kb_module._PAGE_SIZE_MAX == _PAGE_SIZE_MAX
    assert _NAME_MAX == KB_NAME_MAX_LENGTH
    assert _SLUG_MAX == KB_SLUG_MAX_LENGTH
    assert _DESCRIPTION_MAX == KB_DESCRIPTION_MAX_LENGTH


# ---------------------------------------------------------------- 二、身份与租户边界


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("post", "/v1/knowledge-bases", {"name": "差旅制度"}),
        ("get", "/v1/knowledge-bases", None),
        ("get", "/v1/knowledge-bases/1", None),
        ("put", "/v1/knowledge-bases/1", {"name": "x", "description": None, "status": "active"}),
    ],
)
def test_an_anonymous_request_is_refused_on_all_four(
    api: _Api, method: str, path: str, payload: Any
) -> None:
    """四枚端点共用 `ActorDep`：漏挂任何一处，那一枚就会在没有身份时继续往下走。"""
    response = _send(api, method, path, payload, headers={})

    assert response.status_code == 401
    assert _codes(response) == "unauthorized"


@pytest.mark.parametrize("method", ["post", "put"])
def test_a_member_is_refused_on_both_write_endpoints(api: _Api, method: str) -> None:
    path = "/v1/knowledge-bases" if method == "post" else "/v1/knowledge-bases/1"
    payload = (
        {"name": "差旅制度"}
        if method == "post"
        else {
            "name": "差旅制度",
            "description": None,
            "status": "active",
        }
    )
    headers = api.headers(api.world.member_id)

    response = _send(api, method, path, payload, headers=headers)

    assert response.status_code == 403
    assert _codes(response) == "permission_denied"
    assert _message(response) == _NOT_KB_ADMIN_MESSAGE


def test_the_two_reachable_gate_reasons_share_one_sentence(api: _Api) -> None:
    """脏角色与权限不足在 HTTP 面上**逐字同句**——第三档（查无此人）经 HTTP 不可达。

    不可达的理由住在 `api/identity.py`：查无此人 / 跨租户 / 已软删在那一层就换 403，
    句子是「用户不存在或不属于当前租户」，走不到知识库那支闸。
    """
    dirty = _send(
        api,
        "post",
        "/v1/knowledge-bases",
        {"name": "差旅制度"},
        headers=api.headers(api.world.poisoned_user_id),
    )
    weak = _send(
        api,
        "post",
        "/v1/knowledge-bases",
        {"name": "差旅制度"},
        headers=api.headers(api.world.member_id),
    )

    assert (dirty.status_code, weak.status_code) == (403, 403)
    assert _message(dirty) == _message(weak) == _NOT_KB_ADMIN_MESSAGE


def test_the_third_gate_reason_is_proven_by_a_direct_call(api: _Api) -> None:
    """`reason="unknown_user"` 只能直调证——它不经 HTTP，但它是闸的三种失败之一。"""
    with api.world.factory() as session, pytest.raises(PermissionDeniedError) as raised:
        writes.require_knowledge_base_admin(session, tenant_id=api.world.tenant_id, user_id=999_999)

    assert raised.value.detail is not None
    assert raised.value.detail["reason"] == "unknown_user"
    assert raised.value.message == _NOT_KB_ADMIN_MESSAGE


def test_the_gate_runs_before_the_coordinate_read(api: _Api) -> None:
    """非管理员 + 不存在的坐标 = 403 不是 404：不可枚举性靠**次序**。"""
    response = _send(
        api,
        "put",
        "/v1/knowledge-bases/999999",
        {"name": "差旅制度", "description": None, "status": "active"},
        headers=api.headers(api.world.member_id),
    )

    assert response.status_code == 403
    assert _message(response) == _NOT_KB_ADMIN_MESSAGE


def test_the_gate_runs_before_the_slug_collision(api: _Api) -> None:
    """非管理员 + 已占用的 slug = 403 不是 409，同理：闸没让无权者读到「这个 slug 被占了」。"""
    api.seed_kb(name="差旅制度", slug="travel")

    response = _send(
        api,
        "post",
        "/v1/knowledge-bases",
        {"name": "别的名字", "slug": "travel"},
        headers=api.headers(api.world.member_id),
    )

    assert response.status_code == 403


def test_the_body_shape_beats_the_gate(api: _Api) -> None:
    """反方向的一发：pydantic 排在服务函数之前，所以「非管理员 + 坏体」是 422 而不是 403。

    这一发存在的意义是阻止有人把上面两条概括成「闸最先跑」——那种措辞会在下一枚端点上
    写出一个不存在的断言。
    """
    response = _send(
        api, "post", "/v1/knowledge-bases", {"name": 5}, headers=api.headers(api.world.member_id)
    )

    assert response.status_code == 422
    assert _codes(response) == "validation_failed"
    assert _problem_fields(response) == ["body.name"]


def test_the_actor_comes_from_headers_not_the_body(api: _Api) -> None:
    """请求体里塞 `actor_id` / `created_by` 不进签名：`created_by` 只来自 `ActorDep`。

    两向都断（member 的头 + admin 的体 → 仍 403；admin 的头 + member 的体 → 仍 200 且落库
    是 admin），因为 FastAPI 丢弃未声明字段是**默认行为**，一旦有人「顺手」加一格 Body 参数，
    单侧用例看不出来。
    """
    smuggled = {
        "name": "差旅制度",
        "actor_id": api.world.member_id,
        "created_by": api.world.member_id,
    }

    as_member = _send(
        api, "post", "/v1/knowledge-bases", smuggled, headers=api.headers(api.world.member_id)
    )
    as_admin = _send(api, "post", "/v1/knowledge-bases", smuggled)

    assert as_member.status_code == 403
    assert as_admin.status_code == 200
    assert api.read_created_by(int(_data(as_admin)["knowledge_base_id"])) == api.world.admin_id


def test_a_foreign_coordinate_answers_the_stock_404(api: _Api) -> None:
    """跨租户与不存在同句：`GET 详情` 与 `PUT` 各一发，都是「知识库不存在」。"""
    foreign = api.seed_kb(name="外部库", slug="foreign", tenant_id=api.world.other_tenant_id)

    read = _send(api, "get", f"/v1/knowledge-bases/{foreign}")
    write = _send(
        api,
        "put",
        f"/v1/knowledge-bases/{foreign}",
        {"name": "改名", "description": None, "status": "active"},
    )

    assert read.status_code == 404
    assert write.status_code == 404
    assert _message(read) == _message(write) == _NOT_FOUND_MESSAGE


def test_another_tenants_rows_are_never_listed(api: _Api) -> None:
    api.seed_kb(name="本租户库", slug="mine")
    api.seed_kb(name="外部库", slug="foreign", tenant_id=api.world.other_tenant_id)

    entries = _send(
        api,
        "get",
        "/v1/knowledge-bases",
        headers=api.headers(api.world.foreign_admin_id, api.world.other_tenant_id),
    ).json()["data"]["knowledge_bases"]

    assert [entry["slug"] for entry in entries] == ["foreign"]


# ---------------------------------------------------------------- 三、slug 派生与形状闸


def test_derivation_strips_the_name_before_folding(api: _Api) -> None:
    """派生吃的是 **strip 后**的名字，且回执里的 name 也是 strip 后那串。"""
    response = _send(api, "post", "/v1/knowledge-bases", {"name": "  Travel Notes  "})

    body = _data(response)
    assert body["name"] == "Travel Notes"
    assert body["slug"] == "travel-notes"


def test_derivation_folds_accents_into_ascii(api: _Api) -> None:
    """派生必须是纯 ASCII 小写：真库那条排序规则会折叠重音，不折叠就会写出「替身过、真库 1062」。"""
    body = _data(_send(api, "post", "/v1/knowledge-bases", {"name": "Café"}))

    assert body["slug"] == "cafe"


def test_a_non_ascii_name_falls_back_to_a_digest(api: _Api) -> None:
    """派生不出合法 ASCII 时回落 `kb-<sha256 前 12 位>`：确定性的，且不同名字不同键。"""
    first = _data(_send(api, "post", "/v1/knowledge-bases", {"name": "差旅报销制度"}))
    again = _data(_send(api, "post", "/v1/knowledge-bases", {"name": "差旅报销制度"}))
    other = _data(_send(api, "post", "/v1/knowledge-bases", {"name": "采购流程"}))

    assert first["slug"].startswith("kb-")
    assert len(first["slug"]) == len("kb-") + 12
    assert again["slug"] == first["slug"]  # 同名的第二发是 already，不是第二个键
    assert again["result"] == "already"
    assert other["slug"] != first["slug"]


def test_an_explicit_slug_skips_derivation(api: _Api) -> None:
    body = _data(_send(api, "post", "/v1/knowledge-bases", {"name": "差旅制度", "slug": "baoxiao"}))

    assert body["slug"] == "baoxiao"
    assert body["name"] == "差旅制度"


def test_an_empty_slug_passes_pydantic_and_hits_the_service_gate(api: _Api) -> None:
    """`slug` 刻意**不带** `min_length=1`：空串要走到 `checked_kb_slug`
    才有那句「留空即由名称派生」。

    这一发同时是 pydantic / 服务层 422 的分辨器示范——同一个 code，两样 meta。
    """
    response = _send(api, "post", "/v1/knowledge-bases", {"name": "差旅制度", "slug": ""})

    assert response.status_code == 422
    assert _codes(response) == "validation_failed"
    assert _problem_fields(response) == []
    assert "留空即由知识库名派生" in _message(response)


@pytest.mark.parametrize(
    ("slug", "sentence"),
    [
        ("HR", "slug 必须是小写（大写在库内大小写不敏感的排序规则下是同一个键）"),
        ("-travel", "slug 的 `-` 只能出现在字母数字之间，且不重复"),
        ("a b", "slug 只允许小写字母、数字与 `-`（非 ASCII 请留空由名称派生）"),
        ("tra--vel", "slug 的 `-` 只能出现在字母数字之间，且不重复"),
        ("旅行", "slug 只允许小写字母、数字与 `-`（非 ASCII 请留空由名称派生）"),
    ],
)
def test_the_slug_shape_gate_table(slug: str, sentence: str) -> None:
    """七句 slug 话术直调对拍：`detail` 不出信封，而这一族只有句子分辨得出是哪条规则。

    直调的是纯函数（不碰 Session），所以它同时是「服务层那层不是装饰」的证明——
    不走请求体的入口（运维脚本、将来的导入通路）靠它。
    """
    with pytest.raises(ValidationError) as raised:
        writes.checked_kb_slug(slug)

    assert str(raised.value) == sentence


def test_the_name_and_description_gate_table() -> None:
    """name / description 各自的下界与上界句子（空串在 HTTP 侧归 pydantic，在这里另有两档）。"""
    with pytest.raises(ValidationError) as blank_name:
        writes.checked_kb_name("   ")
    with pytest.raises(ValidationError) as long_name:
        writes.checked_kb_name("名" * (KB_NAME_MAX_LENGTH + 1))
    with pytest.raises(ValidationError) as wrong_type:
        writes.checked_kb_description(5)  # type: ignore[arg-type]
    with pytest.raises(ValidationError) as long_description:
        writes.checked_kb_description("字" * (KB_DESCRIPTION_MAX_LENGTH + 1))

    assert str(blank_name.value) == "知识库名不能为空白"
    assert str(long_name.value) == f"知识库名不得超过 {KB_NAME_MAX_LENGTH} 字，收到 201 字"
    assert str(wrong_type.value) == "description 应为字符串或 null，收到 int"
    assert str(long_description.value) == (
        f"知识库描述不得超过 {KB_DESCRIPTION_MAX_LENGTH} 字，收到 1001 字"
    )


def test_the_status_gate_is_unreachable_over_http_but_not_absent(api: _Api) -> None:
    """PUT 的 `status` 是枚举注解，坏值在 pydantic 就被拦；服务层那句护的是不走请求体的入口。

    两侧门各配一发——只断 HTTP 那侧的话，把 `checked_kb_status` 整支删掉在 HTTP 面全绿。
    两侧文案**不同句**：pydantic 说「Input should be 'active' or 'archived'」，
    服务层说我们自己那句。所以 HTTP 侧唯一的判定点是 `meta.problems`——
    服务层的 422 不带它（规矩 10：两种拒法分得开）。
    """
    kb_id = api.seed_kb(name="差旅制度", slug="travel")
    refused = _send(
        api,
        "put",
        f"/v1/knowledge-bases/{kb_id}",
        {"name": "差旅制度", "description": None, "status": "retired"},
    )
    with pytest.raises(ValidationError) as raised:
        writes.checked_kb_status("retired")
    with pytest.raises(ValidationError) as wrong_type:
        writes.checked_kb_status(7)  # type: ignore[arg-type]

    assert refused.status_code == 422
    assert _problem_fields(refused) == ["body.status"]
    assert str(raised.value) == "status 只能是 active, archived 之一，收到 'retired'"
    assert str(wrong_type.value) == "status 应为字符串，收到 int"
    assert api.read_status(kb_id) == KnowledgeBaseStatus.ACTIVE.value  # 被拒的那发一个字节都没落


def test_an_over_long_slug_is_caught_by_pydantic_and_by_the_gate(api: _Api) -> None:
    """129 字的 slug：HTTP 落在 pydantic（带 problems），直调落在服务层（不带）。

    同一个上界两把锁，两侧各断一发。
    """
    oversized = "a" * (KB_SLUG_MAX_LENGTH + 1)

    over_http = _send(api, "post", "/v1/knowledge-bases", {"name": "差旅制度", "slug": oversized})
    with pytest.raises(ValidationError) as raised:
        writes.checked_kb_slug(oversized)

    assert over_http.status_code == 422
    assert _problem_fields(over_http) == ["body.slug"]
    assert str(raised.value) == f"slug 不得超过 {KB_SLUG_MAX_LENGTH} 字，收到 129 字"


def test_a_blank_name_is_refused_without_meta(api: _Api) -> None:
    """`"   "` 过得了 `min_length=1`（三个字符不是空），于是它归服务层那句话。"""
    response = _send(api, "post", "/v1/knowledge-bases", {"name": "   "})

    assert response.status_code == 422
    assert _problem_fields(response) == []
    assert _message(response) == "知识库名不能为空白"


def test_an_over_long_name_and_description_are_pydantic_422(api: _Api) -> None:
    """上界在 HTTP 侧由 `Body(max_length=…)` 报，且**不回显提交值**（只给字段路径）。"""
    long_name = _send(api, "post", "/v1/knowledge-bases", {"name": "名" * (_NAME_MAX + 1)})
    long_description = _send(
        api, "post", "/v1/knowledge-bases", {"name": "差旅制度", "description": "字" * 1001}
    )

    assert _problem_fields(long_name) == ["body.name"]
    assert _problem_fields(long_description) == ["body.description"]
    assert "名名" not in long_name.text
    assert "字字" not in long_description.text


# ---------------------------------------------------------------- 四、撞号的两档


def test_replaying_the_same_name_is_an_idempotent_200(api: _Api) -> None:
    first = _data(_send(api, "post", "/v1/knowledge-bases", {"name": "差旅制度"}))
    again = _data(_send(api, "post", "/v1/knowledge-bases", {"name": "差旅制度"}))

    assert again["result"] == "already"
    assert again["knowledge_base_id"] == first["knowledge_base_id"]


def test_two_names_folding_onto_one_slug_are_409_naming_the_slug(api: _Api) -> None:
    """异名同键不是重放：两个不同的库在争同一把钥匙，调用方必须换一个标识。"""
    api.seed_kb(name="travel notes", slug="travel-notes")

    response = _send(api, "post", "/v1/knowledge-bases", {"name": "Travel / Notes"})

    assert response.status_code == 409
    assert _codes(response) == "conflict"
    assert "travel-notes" in _message(response)  # detail 不出信封，靠 message 分辨


def test_the_collision_scope_is_the_tenant(api: _Api) -> None:
    """`uq_knowledge_base_tenant_slug` 是 `(tenant_id, slug)`：别的租户占的同名标识不算冲突。"""
    api.seed_kb(name="外部库", slug="travel", tenant_id=api.world.other_tenant_id)

    body = _data(_send(api, "post", "/v1/knowledge-bases", {"name": "差旅制度", "slug": "travel"}))

    assert body["result"] == "created"


def test_the_replay_check_is_python_exact_not_a_folded_compare(api: _Api) -> None:
    """判 `already` 用的是 Python 的 `==`，所以 `travel notes` 与 `Travel Notes` 是两档。

    这条在替身级与真库上会是**两种答案**：真 MySQL 折叠大小写后两者是同一个键（1062），
    而 SQLite 区分——那一半的读数属 `tests/test_knowledge_bases_mysql.py`，本文件不主张。
    """
    api.seed_kb(name="travel notes", slug="travel-notes")

    response = _send(api, "post", "/v1/knowledge-bases", {"name": "Travel Notes"})

    assert response.status_code == 409
    assert _codes(response) == "conflict"


def test_an_explicit_new_slug_with_a_taken_name_is_a_second_library(api: _Api) -> None:
    """重放判定是 `(同标识, 同名)` 两件事**同时**成立，换掉标识就不再是重放。

    这一发最初写的是反向期望（`already`），被实现否证，而否证方向是对的：
    `uq_knowledge_base_tenant_slug` 键在 `(tenant_id, slug)` 上，**`name` 上没有唯一约束**，
    所以「同名但另起一个标识」按 schema 就是第二个库，判 `already` 反而是拿名字当键——
    那会让「两个部门各建一个『制度』库」建不出来。代价点名：库里可以有两个同名库，
    区分靠 slug，界面必须把这一点显示出来（列表与详情都回显 `slug`，不只显示 `name`）。
    """
    kb_id = api.seed_kb(name="差旅制度", slug="travel")

    body = _data(_send(api, "post", "/v1/knowledge-bases", {"name": "差旅制度", "slug": "other"}))

    assert body["result"] == "created"
    assert body["knowledge_base_id"] != kb_id
    assert body["slug"] == "other"


# ---------------------------------------------------------------- 五、IntegrityError 那一支


def test_a_raced_replay_reports_already(api: _Api, monkeypatch: pytest.MonkeyPatch) -> None:
    """预检读看不见、INSERT 撞唯一键：那一支复核后仍走 `already`。

    替身指在 `writes` 的命名空间上（那里 import 的是名字绑定，指 `reads` 模块没用）。
    模拟的是「预检与 INSERT 之间有人提交」——本包不取 `FOR UPDATE`，那个窗口是设计的一部分。

    请求里**必须显式带 slug**：库里那行的 slug 是人给的 `travel`，而不带 slug 的请求会派生成
    `kb-<摘要>`（纯中文名必然落摘要那一支），那一发**根本撞不上键**，于是测的是「正常建档」
    而不是竞态那一支——本发最初就是这么写的，绿得毫无意义，是变异前自己抓到的。
    """
    api.seed_kb(name="差旅制度", slug="travel")
    monkeypatch.setattr(writes, "find_kb_by_slug", lambda *_a, **_kw: None)

    body = _data(_send(api, "post", "/v1/knowledge-bases", {"name": "差旅制度", "slug": "travel"}))

    assert body["result"] == "already"
    assert body["slug"] == "travel"


def test_a_raced_collision_reports_slug_taken(api: _Api, monkeypatch: pytest.MonkeyPatch) -> None:
    """同一支里的第二档：复核读到的是**异名**占位者 → 409，不能谎报成 created。"""
    api.seed_kb(name="别人的库", slug="travel")
    monkeypatch.setattr(writes, "find_kb_by_slug", lambda *_a, **_kw: None)

    response = _send(api, "post", "/v1/knowledge-bases", {"name": "差旅制度", "slug": "travel"})

    assert response.status_code == 409
    assert "travel" in _message(response)


def test_a_tombstoned_occupant_reports_slug_taken(api: _Api) -> None:
    """墓碑占位在 INSERT 之前被 `find_kb_by_slug` 放过（它带 `deleted_at` 谓词），到复核才现身。

    这一发**不用任何替身**，而且是唯一能证「复核读不带 `deleted_at`、`read_kb_row` 带」那处差别的
    形状：若复核读也过滤软删，`occupant_name` 就拿不到，落到 `occupant is None` 那一支变成 500。
    """
    api.tombstone_kb(api.seed_kb(name="别人的库", slug="travel"))

    response = _send(api, "post", "/v1/knowledge-bases", {"name": "差旅制度", "slug": "travel"})

    assert response.status_code == 409
    assert _codes(response) == "conflict"


def test_an_unrecognized_integrity_failure_becomes_500(
    api: _Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """撞的不是那条唯一键时**原样上抛**：宁可 500 + 日志，也不把 schema 漂移说成「标识被占用」。

    这一支自然不可达（夹具没开 `PRAGMA foreign_keys`，造不出别的完整性违例），只能替身。
    红话要断的是「500 且响应体里没有 SQL 原文」——`ValueError`/`OperationalError` 越过 pydantic
    就是 500（规矩 21），而把上游原文发给调用方是另一笔泄露。
    """
    api.seed_kb(name="别人的库", slug="travel")
    monkeypatch.setattr(writes, "find_kb_by_slug", lambda *_a, **_kw: None)
    monkeypatch.setattr(writes, "_read_slug_occupant", lambda *_a, **_kw: None)

    response = _send(api, "post", "/v1/knowledge-bases", {"name": "差旅制度", "slug": "travel"})

    assert response.status_code == 500
    assert _codes(response) == "internal_error"
    assert "INTEGRITY" not in response.text
    assert "uq_knowledge_base_tenant_slug" not in response.text


def test_a_vanished_create_is_reported_not_applied(
    api: _Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """规矩 12：写完不信 rowcount，回读。回读为空就换 409 而不是回 200 `created`。

    `stage` 只在 `detail` 里，所以这一族的两档（create / update）各由一发直调或本发替身断。
    """
    monkeypatch.setattr(writes, "read_kb_row", lambda *_a, **_kw: None)

    response = _send(api, "post", "/v1/knowledge-bases", {"name": "差旅制度"})

    assert response.status_code == 409
    assert _codes(response) == "conflict"
    assert "未生效" in _message(response)
    assert _send(api, "get", "/v1/knowledge-bases").json()["data"]["knowledge_bases"] == []


def test_a_vanished_update_rolls_the_flushed_write_back(
    api: _Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """第二档 `stage="update"`：前态读得到、回读读不到 → 409，且那次 flush 的改动**不落库**。

    后半句是这一发真正在守的东西：`get_session` 在异常路径回滚，症状「端点说未生效而库里改了」
    只有回读原值才看得见。前态/回读两次调用共用一个替身，所以用迭代器分派。
    """
    kb_id = api.seed_kb(name="差旅制度", slug="travel")
    real = reads.read_kb_row
    seen: list[Any] = []

    def _first_then_none(session: Session, **kwargs: Any) -> Any:
        row = real(session, **kwargs)
        seen.append(row)
        return row if len(seen) == 1 else None

    monkeypatch.setattr(writes, "read_kb_row", _first_then_none)

    response = _send(
        api,
        "put",
        f"/v1/knowledge-bases/{kb_id}",
        {"name": "改过的名字", "description": None, "status": "active"},
    )

    assert response.status_code == 409
    assert _codes(response) == "conflict"
    assert "未生效" in _message(response)

    with api.factory() as check:
        stored = check.scalar(select(KnowledgeBase.name).where(KnowledgeBase.id == kb_id))
    assert stored == "差旅制度"


def test_the_not_applied_reason_and_stage_are_log_only(
    api: _Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`detail` 里那三格（reason / knowledge_base_id / stage）HTTP 面看不见，所以由直调钉。

    上面两发 HTTP 用例只断得了「未生效」那半句文案，而 `stage` 是日志侧区分
    「哪一支写的没落地」的唯一线索（规矩 10：合并计数就失去该动哪个旋钮的线索）——
    把两档折成同一句 message 在 HTTP 面**看不出来**，只能在这里各断一发。
    """
    kb_id = api.seed_kb(name="差旅制度", slug="travel")
    real = reads.read_kb_row
    seen: list[Any] = []

    def _first_then_none(session: Session, **kwargs: Any) -> Any:
        row = real(session, **kwargs)
        seen.append(row)
        return row if len(seen) == 1 else None

    with api.factory() as session:
        monkeypatch.setattr(writes, "read_kb_row", lambda *_a, **_kw: None)
        with pytest.raises(ConflictError) as created:
            writes.create_knowledge_base(
                session,
                tenant_id=api.world.tenant_id,
                actor_id=api.world.admin_id,
                name="差旅制度",
            )
        session.rollback()

        seen.clear()
        monkeypatch.setattr(writes, "read_kb_row", _first_then_none)
        with pytest.raises(ConflictError) as updated:
            writes.update_knowledge_base(
                session,
                tenant_id=api.world.tenant_id,
                actor_id=api.world.admin_id,
                kb_id=kb_id,
                name="改过的名字",
                description=None,
                status=KnowledgeBaseStatus.ACTIVE.value,
            )
        session.rollback()

    assert created.value.detail is not None
    assert set(created.value.detail) == {"reason", "knowledge_base_id", "stage"}
    assert created.value.detail["stage"] == "create"
    assert created.value.detail["reason"] == "kb_write_not_applied"
    assert updated.value.detail is not None
    assert updated.value.detail["stage"] == "update"
    assert updated.value.detail["knowledge_base_id"] == kb_id
    assert str(created.value) == str(updated.value)  # message 不分支，只有 detail 分支


# ---------------------------------------------------------------- 六、PUT 的形状


@pytest.mark.parametrize("omitted", ["name", "description", "status"])
def test_the_three_body_fields_are_required_without_defaults(api: _Api, omitted: str) -> None:
    """缺任何一格都是 422，且**库里那一格没被默认值改掉**。

    只断状态码挡不住「pydantic 先填默认、校验排在写之后」：那一发同样红在状态码上，
    而 `status` 已经被写成 `active`。所以先把三格改成非默认值再打。
    """
    kb_id = api.seed_kb(
        name="旧名",
        slug="travel",
        description="旧描述",
        status=KnowledgeBaseStatus.ARCHIVED.value,
    )
    payload: dict[str, Any] = {"name": "新名", "description": "新描述", "status": "active"}
    payload.pop(omitted)

    response = _send(api, "put", f"/v1/knowledge-bases/{kb_id}", payload)

    assert response.status_code == 422
    assert _problem_fields(response) == [f"body.{omitted}"]
    detail = _data(_send(api, "get", f"/v1/knowledge-bases/{kb_id}"))
    assert detail["name"] == "旧名"
    assert detail["description"] == "旧描述"
    assert detail["status"] == KnowledgeBaseStatus.ARCHIVED.value


def test_explicit_null_and_blank_description_both_clear_it(api: _Api) -> None:
    """显式 `null` 与纯空白同义（都归一成 `None`）——PUT 里没有「不改这一格」的写法。"""
    kb_id = api.seed_kb(name="差旅制度", slug="travel", description="旧描述")

    nulled = _data(
        _send(
            api,
            "put",
            f"/v1/knowledge-bases/{kb_id}",
            {"name": "差旅制度", "description": None, "status": "active"},
        )
    )
    blanked = _data(
        _send(
            api,
            "put",
            f"/v1/knowledge-bases/{kb_id}",
            {"name": "差旅制度", "description": "   ", "status": "active"},
        )
    )

    assert nulled["description"] is None
    assert blanked["result"] == "unchanged"
    assert blanked["description"] is None


def test_a_no_op_put_reports_unchanged_and_a_real_one_updated(api: _Api) -> None:
    """两档都是 200——`unchanged` 与 `updated` 对调用方的下一步动作是同一件事。

    `unchanged` 判的是三格逐个比，不是「发 UPDATE 看 rowcount」（规矩 12）。
    """
    kb_id = api.seed_kb(name="差旅制度", slug="travel", description="描述")

    same = _data(
        _send(
            api,
            "put",
            f"/v1/knowledge-bases/{kb_id}",
            {"name": "差旅制度", "description": "描述", "status": "active"},
        )
    )
    changed = _data(
        _send(
            api,
            "put",
            f"/v1/knowledge-bases/{kb_id}",
            {"name": "差旅制度", "description": "描述", "status": "archived"},
        )
    )

    assert (same["result"], changed["result"]) == ("unchanged", "updated")
    assert same["knowledge_base_id"] == changed["knowledge_base_id"] == kb_id


def test_put_does_not_touch_the_slug(api: _Api) -> None:
    """标识不可改：端点没声明 `slug` 这一格，请求体里带了也被丢弃，库里那串逐字不动。

    改名不换键是硬的——slug 是界面上的稳定标识与将来的路径段，换键要走的是一枚「迁移标识」
    端点而不是顺手改 PUT（`writes.py` 口径七）。
    """
    kb_id = api.seed_kb(name="差旅制度", slug="travel")

    body = _data(
        _send(
            api,
            "put",
            f"/v1/knowledge-bases/{kb_id}",
            {"name": "差旅制度", "description": None, "status": "active", "slug": "hijacked"},
        )
    )

    assert body["slug"] == "travel"
    assert _data(_send(api, "get", f"/v1/knowledge-bases/{kb_id}"))["slug"] == "travel"


def test_put_reports_a_vanished_coordinate_as_the_stock_404(api: _Api) -> None:
    response = _send(
        api,
        "put",
        "/v1/knowledge-bases/999999",
        {"name": "差旅制度", "description": None, "status": "active"},
    )

    assert response.status_code == 404
    assert _message(response) == _NOT_FOUND_MESSAGE


# ---------------------------------------------------------------- 七、分页与坐标越界


def test_the_page_size_default_matches_the_source(api: _Api) -> None:
    """不传 `page_size` 时服务层收到的是端点那个默认值，而不是「由服务层自己定」。

    游标值取**第 100 行自己的 id**而不是断「它是个整数」——后者在「多返回一行」或
    「游标停在第 99 行」两种坏法上都不红，而本发要钉的恰是「截断位点 = 游标」。
    """
    ids = [
        api.seed_kb(name=f"库 {index}", slug=f"kb-{index}")
        for index in range(_PAGE_SIZE_DEFAULT + 5)
    ]

    page = _send(api, "get", "/v1/knowledge-bases")
    entries = page.json()["data"]["knowledge_bases"]

    assert len(entries) == _PAGE_SIZE_DEFAULT
    assert _meta(page) == {"has_more": True, "next_after_id": ids[_PAGE_SIZE_DEFAULT - 1]}
    assert [entry["knowledge_base_id"] for entry in entries] == ids[:_PAGE_SIZE_DEFAULT]


def test_an_out_of_range_page_size_is_a_pydantic_422(api: _Api) -> None:
    """越界**不夹取**：夹取会让 `has_more` 与游标跟着实际条数走，翻页步长成两套数。"""
    for raw in ("0", "-1", "501"):
        response = _send(api, "get", f"/v1/knowledge-bases?page_size={raw}")

        assert response.status_code == 422, raw
        assert _problem_fields(response) == ["query.page_size"], raw


def test_an_out_of_range_cursor_is_a_pydantic_422(api: _Api) -> None:
    """游标的下界由 `gt=0` 报 422，上界由 `le=BIGINT_SIGNED_MAX` 报 422——两枚都在 query 上。"""
    for raw in ("0", "-1", str(BIGINT_SIGNED_MAX + 1)):
        response = _send(api, "get", f"/v1/knowledge-bases?after_id={raw}")

        assert response.status_code == 422, raw
        assert _problem_fields(response) == ["query.after_id"], raw


def test_an_upper_bound_cursor_is_clamped_into_an_empty_page(api: _Api) -> None:
    """恰好等于上界的游标合法：它匹配不到任何行，下场是「翻到头」而不是 500。

    越界整数的危险形状在替身级是绑定参数期的 `OverflowError` → 500（规矩 21 的反面），
    所以那一档必须在 pydantic 就被挡掉，而这里这一发证的是**上界本身是可达且无害的**。
    """
    api.seed_kb(name="差旅制度", slug="travel")

    response = _send(api, "get", f"/v1/knowledge-bases?after_id={BIGINT_SIGNED_MAX}")

    assert response.status_code == 200
    assert response.json()["data"]["knowledge_bases"] == []
    assert _meta(response) == {"has_more": False, "next_after_id": None}


@pytest.mark.parametrize("raw", ["0", "-1", str(BIGINT_SIGNED_MAX + 1), "abc", "1.5"])
def test_an_out_of_shape_path_coordinate_is_422_not_500(api: _Api, raw: str) -> None:
    """路径参数五档越界各配一发：坏形状该报 422，走到驱动层就是 500。"""
    response = _send(api, "get", f"/v1/knowledge-bases/{raw}")

    assert response.status_code == 422, raw
    assert _problem_fields(response) == ["path.kb_id"], raw


def test_an_empty_page_reports_no_cursor(api: _Api) -> None:
    response = _send(api, "get", "/v1/knowledge-bases")

    assert response.json()["data"]["knowledge_bases"] == []
    assert _meta(response) == {"has_more": False, "next_after_id": None}


def test_the_cursor_walk_visits_every_row_exactly_once(api: _Api) -> None:
    """排序键与游标键同一列（id 升序），所以翻页不重不漏——用 page_size=2 走三行拿两页。"""
    ids = [api.seed_kb(name=f"库 {index}", slug=f"kb-{index}") for index in range(3)]

    first = _send(api, "get", "/v1/knowledge-bases?page_size=2")
    second = _send(
        api, "get", f"/v1/knowledge-bases?page_size=2&after_id={_meta(first)['next_after_id']}"
    )

    walked = [entry["knowledge_base_id"] for entry in first.json()["data"]["knowledge_bases"]]
    walked += [entry["knowledge_base_id"] for entry in second.json()["data"]["knowledge_bases"]]

    assert walked == sorted(ids)
    assert _meta(first) == {"has_more": True, "next_after_id": ids[1]}
    assert _meta(second) == {"has_more": False, "next_after_id": ids[2]}


def test_a_tombstoned_kb_is_invisible_to_both_reads(api: _Api) -> None:
    """软删在列表与详情两侧都隐身（`deleted_at.is_(None)`），且详情那一句与「不存在」同句。

    `is_(None)` 而不是 `is_(False)`：MySQL 拿 `IS 0` 与可空时间戳比恒不成立，
    那样写会得到「替身全绿、真库永远空列表」——真库那一半的读数属 `*_mysql.py`。
    """
    kb_id = api.seed_kb(name="差旅制度", slug="travel")
    api.tombstone_kb(kb_id)

    listed = _send(api, "get", "/v1/knowledge-bases")
    detail = _send(api, "get", f"/v1/knowledge-bases/{kb_id}")

    assert listed.json()["data"]["knowledge_bases"] == []
    assert detail.status_code == 404
    assert _message(detail) == _NOT_FOUND_MESSAGE


def test_the_service_layer_rejects_a_nonsense_page_size_and_cursor(api: _Api) -> None:
    """`list_knowledge_bases` 的两道裸 `ValueError`：绕开 pydantic 的下游仍挡得住。

    规矩 21：`ValueError` 不是 API 面——它越过 pydantic 逃出来就是我方 bug，生产侧 500。
    这里断的是**异常类型**，不是状态码：这条通路今天没有 HTTP 入口，正是它需要服务层那道闸的理由。
    """
    with api.world.factory() as session:
        with pytest.raises(ValueError, match="page_size 必须是正整数"):
            reads.list_knowledge_bases(session, tenant_id=api.world.tenant_id, page_size=0)
        with pytest.raises(ValueError, match="after_id 是整数游标"):
            reads.list_knowledge_bases(
                session,
                tenant_id=api.world.tenant_id,
                page_size=10,
                after_id="3",  # type: ignore[arg-type]
            )


# ---------------------------------------------------------------- 八、归档一族


def test_the_put_status_branch_is_the_first_writer_of_archived(api: _Api) -> None:
    """`KnowledgeBaseStatus.ARCHIVED` 的**全仓第一个写者**是这发 PUT，用窄列回读证它真落库。

    窄读而不是实体读：规矩 11（整实体在脏值上两种方言两种坏法），且这里要证的正是
    「那一列此刻是什么串」。
    """
    kb_id = api.seed_kb(name="差旅制度", slug="travel")

    body = _data(
        _send(
            api,
            "put",
            f"/v1/knowledge-bases/{kb_id}",
            {"name": "差旅制度", "description": None, "status": KnowledgeBaseStatus.ARCHIVED.value},
        )
    )

    assert body["result"] == "updated"
    assert api.read_status(kb_id) == KnowledgeBaseStatus.ARCHIVED.value


def test_an_archived_kb_is_still_listed_and_still_readable(api: _Api) -> None:
    """归档只挡新上传，不收回可见性——列表里看不见 = 界面上点不到 = 归档成了单向门。

    `PUT` 是唯一能把状态改回来的通路，而它按 id 找那一行。这一发挡的是「顺手加个
    `status == active` 谓词」那种看起来更像整理的改动。
    """
    kb_id = api.seed_kb(name="差旅制度", slug="travel", status=KnowledgeBaseStatus.ARCHIVED.value)

    listed = _send(api, "get", "/v1/knowledge-bases")
    detail = _data(_send(api, "get", f"/v1/knowledge-bases/{kb_id}"))

    assert [entry["status"] for entry in listed.json()["data"]["knowledge_bases"]] == ["archived"]
    assert detail["status"] == KnowledgeBaseStatus.ARCHIVED.value


def test_a_dirty_status_is_echoed_and_can_be_repaired(api: _Api) -> None:
    """脏枚举值**原样回显**而不是 fail-closed：判定读遇脏值换 403，回显读要让运维看见自己塞了什么。

    后半句是这一格的存在理由：详情读不到就修不了——`PUT` 是唯一的改状态通路，
    而它不做整实体加载。
    """
    kb_id = api.seed_kb(name="差旅制度", slug="travel")
    api.poison_status(kb_id, "retired")

    detail = _data(_send(api, "get", f"/v1/knowledge-bases/{kb_id}"))
    entry = _send(api, "get", "/v1/knowledge-bases").json()["data"]["knowledge_bases"][0]
    repaired = _data(
        _send(
            api,
            "put",
            f"/v1/knowledge-bases/{kb_id}",
            {"name": "差旅制度", "description": None, "status": "active"},
        )
    )

    assert detail["status"] == "retired"
    assert entry["status"] == "retired"
    assert repaired["result"] == "updated"
    assert api.read_status(kb_id) == KnowledgeBaseStatus.ACTIVE.value


# ---------------------------------------------------------------- 九、读端不设闸


def test_a_member_reads_both_kb_endpoints(api: _Api) -> None:
    """读端不设角色闸（只租户边界），与写端那条不对称是**判定**不是遗漏。

    这一发是留给「将来有人来修对称」的锚：它把 member 拿 200 钉成契约，
    漏接闸与错接闸两侧都会红。代价点名见 `reads.py` 口径一。
    """
    kb_id = api.seed_kb(name="差旅制度", slug="travel")
    headers = api.headers(api.world.member_id)

    listed = _send(api, "get", "/v1/knowledge-bases", headers=headers)
    detail = _send(api, "get", f"/v1/knowledge-bases/{kb_id}", headers=headers)

    assert listed.status_code == 200
    assert detail.status_code == 200
    assert listed.json()["data"]["knowledge_bases"][0]["slug"] == "travel"


def test_a_dept_admin_is_also_refused_on_the_write_side(api: _Api) -> None:
    """放行集只有 `kb_admin` / `super_admin`：`dept_admin` 不是「差一点的库管理员」。

    这一发同时钉住「四种角色里恰好两种能建库」——`auditor` 与 `member` 已由上面几发覆盖。
    """
    response = _send(
        api,
        "post",
        "/v1/knowledge-bases",
        {"name": "差旅制度"},
        headers=api.headers(api.world.dept_admin_id),
    )

    assert response.status_code == 403
    assert _message(response) == _NOT_KB_ADMIN_MESSAGE


def test_a_super_admin_may_create_knowledge_bases(api: _Api) -> None:
    body = _data(
        _send(
            api,
            "post",
            "/v1/knowledge-bases",
            {"name": "差旅制度"},
            headers=api.headers(api.world.super_id),
        )
    )

    assert body["result"] == "created"


# ---------------------------------------------------------------- 十、事务边界


def test_the_kb_write_path_opens_no_commit() -> None:
    """零新提交点：入口与写侧两份文件里 `.commit()` **调用节点**恰好 0。

    按 AST 数调用而不是数子串——本仓 docstring 成段在讲提交点（`writes.py` 口径四就在写
    「回读不信 rowcount」），按子串计数会把解释本身数成违规。
    `tests/test_app.py::_COMMIT_QUOTA` 是全仓那张表，这里给本族单独一枚：新文件不在表里
    就已经是配额 0，而那恰好是「没人登记过它」的形状，所以就地再钉一次。
    """
    targets = [Path(kb_module.__file__), Path(writes.__file__)]
    sites: list[str] = []
    for path in targets:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "commit"
            ):
                sites.append(f"{path.name}:{node.lineno}")

    assert sites == []


def test_the_service_layer_never_opens_a_transaction() -> None:
    """同一条纪律的另一半：`begin_nested()` 是 savepoint 不是事务边界。

    `session.begin` 一处都不许有。

    分开发是因为配额表钉的是 `.commit()`，而「服务层自己开事务」在配额表上是隐形的——
    它把 unit of work 的所有权从 `get_session` 抢走，症状是别处的 flush 被这里一起提交。
    """
    tree = ast.parse(Path(writes.__file__).read_text(encoding="utf-8"))
    opens: list[str] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "begin"
        ):
            opens.append(str(node.lineno))

    assert opens == []
