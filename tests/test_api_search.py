"""`POST /v1/search` 的行为用例：闸、投影、丢弃留痕、失败分派。

**证明范围**：SQLite 文件库 + `SearchStub` + `StubEmbedder` + 恒等重排。这一批证的是**响应契约
与形状**——哪些请求进得来、`data` 的键与 `chunks` 的列是什么、被摘掉的命中以什么形态说话、
哪一种失败退成 200 而哪一种退成 502。真依赖读数（真 MySQL + 真 RustFS + 真 Milvus standalone +
真百炼 embedding）在 `tests/test_api_search_server.py`，两批**不因对方改口径**：那一批证「真索引
里召得回且服务端表达式真挡得住」，这一批证「端点交出去的那份账长什么样」。文件库不是洁癖——
`def` 端点跑在线程池里，而 `sqlite://` 内存库每条连接是一个独立空库（口径见
`tests/documents_api_support.py`）。

夹具自己写，不用 `stubs.plant_vectorizable`：那一份的默认授权写死 `user:7`、块默认
`is_active=False`（`write_chunks` 落库时的姿态），两条都与本文件的前提相反——这里要的现场是
「一块真能召得回、也真能引用的正文」。四个必要条件各钉在一处，缺任何一个都红在引用层而不是
红在被测形状上：

1. `DocumentVersion.is_active` 默认 `False`，不显式给 `True` 就整批落在 `version_inactive`；
2. `Chunk.text_sha256` 必须等于 `text_digest(正文)`，否则每条命中都判成 `text_drift`；
3. `document_acl` 要有一行与该人展开出的主体相交，否则判成 `acl_revoked`；
4. 命中自带的 `principals` 也要与主体集相交，否则它根本进不了候选（那是 `acl_dropped` 那一族）。

`StubEmbedder` 的 spec **必须**由同一份 `Settings` 造（`embedding_spec_from_settings`）：
`retrieve_by_text` 第一步就对账「声明维度 == 期望维度」，随手给一个 DIM=4 的规格会让每一发
请求停在 500 上，而红话指向夹具而不是被测形状。
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from pymilvus.exceptions import MilvusException
from sqlalchemy import create_engine, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
import kb.vectorstore.schema as vs
from documents_api_support import auth
from kb.api import wiring
from kb.api.search import SNIPPET_MAX_CHARS
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.db.base import Base
from kb.db.models.acl import DocumentAcl
from kb.db.models.content import Chunk, KnowledgeBase
from kb.db.models.enums import AclSource, PrincipalType
from kb.llm.embeddings import EmbeddingSpec
from kb.llm.wiring import embedding_spec_from_settings
from kb.main import create_app
from kb.services.retrieval.citations import text_digest
from stubs import SearchStub, StubEmbedder, identity_reranker, search_hit

#: 装配一个应用的假凭据。检索端点自己不碰上游，但「默认实现」那一族用例（`_seams`）要过
#: `settings.require_dashscope_key()`——它在空 key 上抛 `RuntimeError`，于是缝的构造点根本到不了。
#: 给一个明显不是真凭据的串，既让默认分支可跑，也不会把任何可用凭据写进仓库。
_FAKE_KEY = "sk-not-a-real-key"

DEFAULT_QUERY = "差旅报销要什么材料"
OVERLONG_QUERY = "报销" * 257  # 514 个字符，过 `MAX_QUERY_CHARS` 上界一档

#: 四块正文。**三条短的一条长**，长的那条只为 `snippet_truncated=True` 存在（240 是端点侧的
#: 字符闸，与分块上限无关），短的三条让「次序」在断言里读得出来。
SHORT = "差旅报销需提供发票原件。"
MEDIUM = "国际差旅按实际发生额报销，上限以职级表为准。"
THIRD = "发票抬头必须是公司全称，错一个字符都要退回重开。"
LONG = "报销流程的每一步都有时限：" + "提交后三个工作日内完成初审，" * 20
TEXTS = (SHORT, MEDIUM, THIRD, LONG)

#: `data` 的七个键与 `chunks` 的十个列。写字面集合是刻意的：端点加一列而文档与本用例都不动，
#: 是最省事的一种漂移（`docs/api.md` 与 `test_api_docs.py` 各钉一次，这一处钉的是列的**内容**）。
DATA_KEYS = frozenset(
    {
        "chunks",
        "dense_hits",
        "sparse_hits",
        "fused_candidates",
        "acl_dropped",
        "degraded",
        "dropped",
    }
)
HIT_KEYS = frozenset(
    {
        "chunk_id",
        "document_id",
        "version_id",
        "ordinal",
        "kind",
        "title",
        "score",
        "source",
        "snippet",
        "snippet_truncated",
    }
)


def seam_settings() -> Settings:
    """`_seams` 那两条用例与被注入应用**同一份**配置。

    分开造两份会让「假工厂返回的 spec」与「应用自己算的期望维度」对不上，红在 `_reconcile`
    而不是红在被测的装配次序上。
    """
    return Settings(_env_file=None, identity_source="trusted_headers", dashscope_api_key=_FAKE_KEY)


def seam_spec() -> EmbeddingSpec:
    return embedding_spec_from_settings(seam_settings())


@dataclass(frozen=True, slots=True)
class World:
    """一次用例的世界。id 在 seed 的 Session 关闭前取成标量（脏值用例会让行 expire，
    之后再碰 ORM 主键会为了读 id 重载整行，撞上枚举列的行加载期炸点）。"""

    client: TestClient
    index: SearchStub
    embedder: StubEmbedder
    factory: sessionmaker[Session]
    tenant_id: int
    alice_id: int
    bob_id: int
    kb_id: int
    other_kb_id: int
    document_id: int
    other_document_id: int
    version_id: int
    chunk_ids: tuple[int, ...]

    @property
    def alice_ref(self) -> str:
        return f"user:{self.alice_id}"

    def headers(self, user_id: int | None = None) -> dict[str, str]:
        return auth(self.tenant_id, self.alice_id if user_id is None else user_id)

    def hits(self, *positions: int, principals: tuple[str, ...] | None = None) -> list[Any]:
        """按库里的行造命中：正文与摘要取自真源，否则过不了引用层的摘要闸。"""
        refs = (self.alice_ref,) if principals is None else principals
        return [
            search_hit(
                self.chunk_ids[position],
                principals=refs,
                document_id=self.document_id,
                version_id=self.version_id,
                text=TEXTS[position],
                text_sha256=text_digest(TEXTS[position]),
            )
            for position in positions
        ]

    def arm(self, *positions: int) -> None:
        """两路都交同一批命中。替身可变是它的设计（`SearchStub` 本就记 `calls`）。"""
        armed = self.hits(*positions)
        self.index.dense = armed
        self.index.sparse = list(armed)

    def post(self, *, as_user: int | None = None, **body: Any) -> Any:
        payload: dict[str, Any] = {"query": DEFAULT_QUERY, **body}
        return self.client.post("/v1/search", headers=self.headers(as_user), json=payload)

    def patch_chunk(self, position: int, **values: Any) -> None:
        """改库里那一行。用 UPDATE 而不是取实体再赋值：本文件不测 ORM，取值时别碰枚举列。"""
        with self.factory() as session:
            session.execute(
                update(Chunk).where(Chunk.id == self.chunk_ids[position]).values(**values)
            )
            session.commit()

    def bind_profile(self, *, profile_id: str = "tight", rerank_top_n: int) -> None:
        """给本租那个库挂一个档位（`knowledge_base.profile_id`）。"""
        with self.factory() as session:
            f.make_profile(session, profile_id, rerank_top_n=rerank_top_n)
            session.execute(
                update(KnowledgeBase)
                .where(KnowledgeBase.id == self.kb_id)
                .values(profile_id=profile_id)
            )
            session.commit()


@contextmanager
def build_world(
    tmp_path: Path,
    *,
    index: SearchStub | None = None,
    spec_dim: int | None = None,
    reranker: object = None,
    embedder_error: BaseException | None = None,
    inject: bool = True,
) -> Iterator[World]:
    """装配一个检索面可用的应用。

    四个入参各是一族用例的注入口：`spec_dim` 造配置对账冲突，`reranker` 造重排失败，
    `embedder_error` 造稠密路退化，`inject=False` 造「三缝都没开」的默认装配。
    """
    engine: Engine = create_engine(f"sqlite:///{tmp_path / 'search.db'}")
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    with factory() as session:
        tenant = f.make_tenant(session, "acme")
        finance = f.make_department(session, tenant, 7, "财务部")
        legal = f.make_department(session, tenant, 9, "法务部")
        alice = f.make_user(session, tenant, "alice", primary_dept_id=finance.id)
        bob = f.make_user(session, tenant, "bob", primary_dept_id=legal.id)
        kb = f.make_kb(session, tenant, "hr")
        other_kb = f.make_kb(session, tenant, "ops")
        document = f.make_document(session, tenant, kb, title="差旅报销制度")
        other_document = f.make_document(session, tenant, other_kb, title="考勤规则")
        version = f.make_version(session, tenant, document, chunk_count=len(TEXTS), is_active=True)
        chunks = [
            f.make_chunk(session, tenant, version, ordinal=position, text=text)
            for position, text in enumerate(TEXTS)
        ]
        for chunk in chunks:
            # 工厂把 `text_sha256` 钉成 `0`*64（「写库时还没算摘要」的姿态）且不收这个 kwarg，
            # 只能事后赋值。不改成现算的摘要，每条命中都判成 `text_drift`
            chunk.text_sha256 = text_digest(chunk.text)
        session.flush()
        session.add(
            DocumentAcl(
                tenant_id=tenant.id,
                document_id=document.id,
                principal_type=PrincipalType.USER.value,
                principal_ref=str(alice.id),
                source=AclSource.LEVEL.value,
            )
        )
        seeded = (
            int(tenant.id),
            int(alice.id),
            int(bob.id),
            int(kb.id),
            int(other_kb.id),
            int(document.id),
            int(other_document.id),
            int(version.id),
            tuple(int(chunk.id) for chunk in chunks),
        )
        session.commit()

    settings = seam_settings()
    spec = embedding_spec_from_settings(settings)
    stub = index if index is not None else SearchStub()
    embedder = StubEmbedder(
        spec=replace(spec, dim=spec_dim) if spec_dim else spec,
        log=[],
        error=embedder_error,
    )
    app = create_app(
        settings,
        session_factory=factory,
        # `inject=False` 时三个都不给：`None` 读作「用真默认实现」，那条路径由 `_seams` 接管
        index_client=stub if inject else None,
        embedder=embedder if inject else None,
        # 注入侧的默认是恒等重排：`reranker=None` 会让每次检索都带 `rerank_unavailable`，
        # 于是「本层没多加降级码」这件事永远断不出来。`inject=False` 时必须**真的**不给，
        # 否则那三条缝里少一条，「装配缝全关」就成了假话
        reranker=((reranker if reranker is not None else identity_reranker()) if inject else None),
    )
    try:
        yield World(
            client=TestClient(app),
            index=stub,
            embedder=embedder,
            factory=factory,
            tenant_id=seeded[0],
            alice_id=seeded[1],
            bob_id=seeded[2],
            kb_id=seeded[3],
            other_kb_id=seeded[4],
            document_id=seeded[5],
            other_document_id=seeded[6],
            version_id=seeded[7],
            chunk_ids=seeded[8],
        )
    finally:
        engine.dispose()


def code_of(response: Any) -> str:
    return str(response.json()["error"]["code"])


def data_of(response: Any) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    assert response.json()["success"] is True
    return dict(response.json()["data"])


def _all_keys(node: object) -> set[str]:
    if isinstance(node, Mapping):
        return set(node.keys()) | {k for value in node.values() for k in _all_keys(value)}
    if isinstance(node, (list, tuple)):
        return {k for item in node for k in _all_keys(item)}
    return set()


# --------------------------------------------------------------------------- 闸


def test_search_without_identity_is_401_and_burns_no_rpc(tmp_path: Path) -> None:
    """缺身份头 → 401，且**一次索引调用都没有**。后半句才承重：一个「先召回再判身份」的实现
    给得出同样的 401，却在替一个进不来的请求烧 RPC。"""
    with build_world(tmp_path) as world:
        world.arm(0, 1)
        response = world.client.post("/v1/search", json={"query": DEFAULT_QUERY})

        assert response.status_code == 401
        assert code_of(response) == "unauthorized"
        assert world.index.calls == []


def test_unknown_user_is_403_before_any_recall(tmp_path: Path) -> None:
    """查无此人与跨租户同句（`user_id` 不可枚举），且排在任何 RPC 之前。"""
    with build_world(tmp_path) as world:
        world.arm(0, 1)
        response = world.post(as_user=999_999)

        assert response.status_code == 403
        assert code_of(response) == "permission_denied"
        assert "999999" not in response.text
        assert world.index.calls == []


@pytest.mark.parametrize(
    "kb_ids",
    [[True], ["1"], [1.5], [0], [-3], [2**64]],
    ids=["bool", "str", "float", "zero", "negative", "overflow"],
)
def test_non_strict_kb_id_shapes_are_422(tmp_path: Path, kb_ids: list[Any]) -> None:
    """`strict=True` 是承重的而不是风格：宽松模式会把 `true` 静默折成 `1`，于是服务层那道专门
    挡布尔的闸门拿到的是一个已经合法化的 int。上界挡的是越界整数在 SQLite 绑定期的
    `OverflowError`（我方 500）而不是客户端笔误（422）。"""
    with build_world(tmp_path) as world:
        world.arm(0)
        response = world.post(kb_ids=kb_ids)

        assert response.status_code == 422
        assert code_of(response) == "validation_failed"
        assert world.index.calls == []


@pytest.mark.parametrize("top_k", [0, 51])
def test_top_k_out_of_range_is_422(tmp_path: Path, top_k: int) -> None:
    """0 与 51 都在 pydantic 层挡下。`top_k=0` 的旧下场是 200 且值为 `None`——越界的请求被
    当成「没传」，正是这一族最怕的形状（可空写法必须是 `Annotated[int | None, Body(...)]`）。"""
    with build_world(tmp_path) as world:
        world.arm(0, 1)
        response = world.post(top_k=top_k)

        assert response.status_code == 422
        assert code_of(response) == "validation_failed"
        assert world.index.calls == []


@pytest.mark.parametrize("query", [None, "", OVERLONG_QUERY], ids=["missing", "empty", "overlong"])
def test_query_bounds_are_422(tmp_path: Path, query: str | None) -> None:
    """`query` 缺失、空串、超上界三档。上界与机器人那条路径共用 `MAX_QUERY_CHARS`，
    两处各写一份迟早分叉——所以这里传的是「比常量多一个字符」而不是抄一个字面值。"""
    with build_world(tmp_path) as world:
        world.arm(0)
        body: dict[str, Any] = {} if query is None else {"query": query}
        response = world.client.post("/v1/search", headers=world.headers(), json=body)

        assert response.status_code == 422
        assert code_of(response) == "validation_failed"
        assert world.index.calls == []


def test_body_cannot_smuggle_principals(tmp_path: Path) -> None:
    """请求体里没有任何主体入口：`principals` / `tenant_id` / `user_id` 三个多带的键要么被忽略、
    要么被更靠前的闸挡掉。断的是**表达式里出现的是谁的串**——只看 200 会放过「客户端自报的主体
    真的生效了」那一种实现。"""
    with build_world(tmp_path) as world:
        world.arm(0)
        response = world.post(principals=["everyone:*"], tenant_id=999, user_id=999)

        assert response.status_code == 200, response.text
        expression = str(world.index.kwargs[0]["filter"])
        assert f'"user:{world.alice_id}"' in expression
        assert '"user:999"' not in expression
        assert f"tenant_id == {world.tenant_id}" in expression
        assert "tenant_id == 999" not in expression


# ----------------------------------------------------------------------- 投影


def test_a_hit_carries_exactly_the_documented_columns(tmp_path: Path) -> None:
    """happy path 的键集。`data` 七键、`chunks` 十列，多一列少一列都是契约漂移。"""
    with build_world(tmp_path) as world:
        world.arm(0, 1)
        data = data_of(world.post())

        assert set(data) == DATA_KEYS
        assert [set(hit) for hit in data["chunks"]] == [set(HIT_KEYS), set(HIT_KEYS)]
        assert data["chunks"][0]["chunk_id"] == world.chunk_ids[0]
        assert data["chunks"][0]["document_id"] == world.document_id
        assert data["chunks"][0]["version_id"] == world.version_id
        assert data["chunks"][0]["title"] == "差旅报销制度"
        assert data["chunks"][0]["kind"] == "text"
        # 恒等重排给的是递减的假分，所以「次序」与「解释分数的列」必须一起在场
        assert data["chunks"][0]["source"] == "reranked"
        assert data["chunks"][0]["score"] > data["chunks"][1]["score"]
        assert data["dropped"] == {}
        assert data["degraded"] == []


def test_snippet_truncation_is_flagged_in_both_directions(tmp_path: Path) -> None:
    """规矩 10 的截断那一支：看到一段没有句号的正文，用户会以为是全文。两向都断——
    只断 True 那一侧的话，一个「恒为 True」的实现也全绿。"""
    with build_world(tmp_path) as world:
        world.arm(0, 3)
        first, last = data_of(world.post(top_k=2))["chunks"]

        assert len(SHORT) < SNIPPET_MAX_CHARS
        assert first["snippet"] == SHORT
        assert first["snippet_truncated"] is False
        assert len(TEXTS[3]) > SNIPPET_MAX_CHARS
        assert last["snippet"] == LONG[:SNIPPET_MAX_CHARS]
        assert last["snippet_truncated"] is True


def test_top_k_trims_the_list_but_not_the_recall_counters(tmp_path: Path) -> None:
    """`top_k` 是端点侧截断：召回账（`dense_hits` / `fused_candidates`）说的是重排**之前**
    进了多少条，把它一起截掉就等于让响应自证「这次只召回了一条」。"""
    with build_world(tmp_path) as world:
        world.arm(0, 1, 2, 3)
        data = data_of(world.post(top_k=1))

        assert len(data["chunks"]) == 1
        assert data["dense_hits"] == 4
        assert data["sparse_hits"] == 4
        assert data["fused_candidates"] == 4


def test_kb_profile_caps_the_list_when_top_k_is_absent(tmp_path: Path) -> None:
    """档位真进来了。`profile` 漏传**不报错**（`ask.py` 明写那是评测与压测的特权），表现正是
    「某个库把最终条数调成 2 而线上仍交 4 条」——所以这里断的是同一条请求的**条数差**。
    必须带 `kb_ids`：`resolve_profile` 的第一支就是「不限库 → 默认档位」，
    不带就压根没走到档位表。"""
    with build_world(tmp_path) as world:
        world.arm(0, 1, 2, 3)
        unbound = len(data_of(world.post(kb_ids=[world.kb_id]))["chunks"])
        world.bind_profile(rerank_top_n=2)
        bound = data_of(world.post(kb_ids=[world.kb_id]))

        assert unbound == 4
        assert len(bound["chunks"]) == 2
        # 档位的 `rerank_top_n` 小于候选数不是降级：截断就是那一列的含义
        assert bound["degraded"] == []


def test_a_dangling_profile_id_falls_back_to_the_default_instead_of_failing(tmp_path: Path) -> None:
    """`knowledge_base.profile_id` 指向一个不存在的档位行 → **回落默认档位**，不是 500。

    生产侧外键挡得住这种行，但 SQLite 默认不强制外键，而「查不到就抛」会让一次库迁移的中间态
    变成整个检索面 500。断的是**条数等于未绑档位那一发**（默认 4 条而不是档位的 2 条）而不是
    「返回 200」：200 由上一切用例共同保证，这一条独有的事实是「回落到了哪一档」。
    """
    with build_world(tmp_path) as world:
        world.arm(0, 1, 2, 3)
        with world.factory() as session:
            # 只写指针、不造档位行——`bind_profile` 那两件事一起做，顶不掉这个形状
            session.execute(
                update(KnowledgeBase)
                .where(KnowledgeBase.id == world.kb_id)
                .values(profile_id="ghost")
            )
            session.commit()

        data = data_of(world.post(kb_ids=[world.kb_id]))

        assert len(data["chunks"]) == 4
        assert data["degraded"] == []


def test_a_broken_reranker_still_answers_and_says_so(tmp_path: Path) -> None:
    """降级不静默：重排挂了照常 200，但 `degraded` 有码、`source` 退回 `fused`。
    把两列一起断是因为它们**互为解释**——只给 `fused` 而不给码，调用方无从知道这次为什么
    不能拿分数比大小。"""

    class _Broken:
        def rerank(self, **kwargs: Any) -> Any:
            del kwargs
            raise RuntimeError("重排上游 503")

    with build_world(tmp_path, reranker=_Broken()) as world:
        world.arm(0, 1)
        data = data_of(world.post())

        assert data["degraded"] == ["rerank_failed"]
        assert [hit["source"] for hit in data["chunks"]] == ["fused", "fused"]
        assert len(data["chunks"]) == 2


def test_the_response_never_carries_visibility_or_principals(tmp_path: Path) -> None:
    """`visibility` 与 `principals` 不外发：后者是「谁能看这篇」的答案，检索端点没有资格回答它。
    与 `GET /v1/whoami` 只回计数是同一条判据，这里更硬——按**递归键集**判，不按「顶层没有」判，
    因为把主体集塞进每条命中里才是最省事的漂移方向。"""
    with build_world(tmp_path) as world:
        world.arm(0, 1)
        response = world.post()

        body = response.json()
        assert "visibility" not in _all_keys(body)
        assert "principals" not in _all_keys(body)
        assert world.alice_ref not in response.text
        assert "everyone:*" not in response.text


# --------------------------------------------------------------------- 丢弃留痕


def test_a_phantom_hit_drops_as_missing_and_leaks_no_id(tmp_path: Path) -> None:
    """索引有行、真源没有：`missing`。响应里**只有条数**——把 `chunk_id` 放进 `dropped` 等于
    交付一个「问『这篇文档的第 12 块是不是被权限摘掉了』」的接口，而被摘掉这件事本身
    就泄露了那行的存在。坐标进 `citation_drop` 事件（日志侧），不进响应。"""
    with build_world(tmp_path) as world:
        phantom = search_hit(
            9_999_999,
            principals=(world.alice_ref,),
            document_id=world.document_id,
        )
        world.index.dense = [phantom]
        world.index.sparse = [phantom]
        response = world.post()

        data = data_of(response)
        assert data["chunks"] == []
        assert data["dropped"] == {"missing": 1}
        assert "999999" not in response.text


def test_every_drop_emits_exactly_one_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """留痕不许静默，且**逐条**发而不是「全丢才发」：要的是「留了 3 条、悄悄摘了 1 条」那条预警。
    按替换 sink 断条数与形状，不去 parse 日志行（本仓 caplog 恒空）。"""
    from kb.api import search as search_api

    events: list[Any] = []
    monkeypatch.setattr(search_api, "_DROP_SINK", events.append)

    with build_world(tmp_path) as world:
        phantom = search_hit(
            8_000_001, principals=(world.alice_ref,), document_id=world.document_id
        )
        world.index.dense = [*world.hits(0, 1), phantom]
        world.index.sparse = list(world.index.dense)
        data = data_of(world.post())

        assert data["dropped"] == {"missing": 1}
        assert len(events) == 1
        assert events[0].reason.value == "missing"
        assert events[0].chunk_id == 8_000_001
        # `MISSING` 恒不带 document_id（连「这是哪篇」都无从溯源），其余原因一律带值
        assert events[0].document_id is None


def test_an_inactive_chunk_drops_as_chunk_inactive(tmp_path: Path) -> None:
    """撤销窗口的主要形态：索引里那行还 ACTIVE，真源已摘。报的码必须是**它自己**，
    不能顶替成 `missing`（处置对象根本不同：一个是清理链路，一个是重算/结算）。"""
    with build_world(tmp_path) as world:
        world.arm(0, 1)
        world.patch_chunk(1, is_active=False)
        data = data_of(world.post())

        assert [hit["chunk_id"] for hit in data["chunks"]] == [world.chunk_ids[0]]
        assert data["dropped"] == {"chunk_inactive": 1}


def test_a_digest_mismatch_is_its_own_reason(tmp_path: Path) -> None:
    """正文改了没重嵌：排序用的向量算自另一份文本。**不**「取新正文继续用」——那等于把一份
    从未被评过分的正文塞进答案依据，且没人会知道。这条同时钉住「码不互相顶替」：
    行在、租户对、版本活、授权有，所以它一定落在 `text_drift` 而不是更早的某一档。"""
    with build_world(tmp_path) as world:
        drifted = search_hit(
            world.chunk_ids[0],
            principals=(world.alice_ref,),
            document_id=world.document_id,
            version_id=world.version_id,
            text=SHORT,
            text_sha256="a" * 64,
        )
        world.index.dense = [drifted]
        world.index.sparse = [drifted]
        data = data_of(world.post())

        assert data["chunks"] == []
        assert data["dropped"] == {"text_drift": 1}


def test_an_outsider_loses_the_hit_at_the_recall_gate_not_the_citation_gate(
    tmp_path: Path,
) -> None:
    """部门外的人打过来：表达式放行、结果侧 `is_visible` 拦下 → 计进 `acl_dropped`，
    而**不进** `dropped`（那一列是引用层的事，这条命中压根没走到）。两栏分开，
    才分得清「索引与服务端行为不一致」与「真源把行摘了」。

    `acl_dropped` 是**两路相加**（dense 4 条加 sparse 4 条 = 8）而不是去重后的条数：它按路记，
    因为「只有稠密路的表达式坏了」与「两路都坏」的处置不同。写字面值而不是写 4，
    是为了让「有人改成只数一路」红在这里。
    """
    with build_world(tmp_path) as world:
        world.arm(0, 1, 2, 3)
        data = data_of(world.post(as_user=world.bob_id))

        assert data["chunks"] == []
        assert data["acl_dropped"] == 8
        assert data["dropped"] == {}
        assert data["degraded"] == ["acl_dropped"]


# ----------------------------------------------------------------- 失败分派


def test_embedding_failure_degrades_to_bm25_without_failing_the_request(
    tmp_path: Path,
) -> None:
    """上游 embedding 打不通**不是** 502：退关键词一路、照常 200，口径变化由 `degraded` 说话。
    后半句同样承重——稠密那一跳**根本没发**（无向量近邻查询没有意义），
    所以 `calls` 只有 sparse 一条。

    注的是裸 `RuntimeError`：`embed_batch` 走 `run_call`，任何异常都会被包成 `ModelCallError`
    才出得了那一层，而 `ask.py` 只捕后者。
    """
    with build_world(tmp_path, embedder_error=RuntimeError("上游 503")) as world:
        world.arm(0)
        data = data_of(world.post())

        assert data["degraded"] == ["dense_unavailable"]
        assert world.index.calls == [vs.SPARSE_FIELD]
        assert data["dense_hits"] == 0
        assert [hit["chunk_id"] for hit in data["chunks"]] == [world.chunk_ids[0]]


def test_both_recall_paths_failing_is_502_not_an_empty_200(tmp_path: Path) -> None:
    """两路都没回来 → 502 `retrieval_unavailable`。与 200 + 空 `chunks` 的分界是承重的：
    把「索引挂了」返回成空集，生成层会读成「知识库里没有这个内容」并触发拒答——
    基础设施故障被伪装成内容缺失，而话术让用户去改提问。"""
    with build_world(tmp_path) as world:
        boom = MilvusException(code=101, message="collection not loaded")
        world.index.dense = boom
        world.index.sparse = boom
        response = world.post()

        assert response.status_code == 502
        assert code_of(response) == "retrieval_unavailable"
        assert world.index.calls == [vs.DENSE_FIELD, vs.SPARSE_FIELD]


def test_a_shape_drift_in_the_index_is_500_and_does_not_degrade(tmp_path: Path) -> None:
    """返回形状看不懂时**不降级到另一路**：另一路走的是同一套解析代码，迟早也炸，
    而降级会把「我们与服务端理解错开了」说成「这次排序质量差一点」。所以只发一跳、落 500。"""
    with build_world(tmp_path) as world:
        world.index.dense = [{"distance": 0.9, "entity": {}}]
        world.index.sparse = world.hits(0)
        response = world.post()

        assert response.status_code == 500
        assert code_of(response) == "index_shape_error"
        assert world.index.calls == [vs.DENSE_FIELD]


def test_a_spec_conflict_is_500_before_any_rpc_or_embedding(tmp_path: Path) -> None:
    """配置对账排在烧 embedding 之前：装配错误不该先花一次模型调用才报出来。
    断的正是这个次序——`index.calls` 与 `embedder.calls` 都是空，而码是 `retrieval_config_error`。"""
    with build_world(tmp_path, spec_dim=8) as world:
        world.arm(0)
        response = world.post()

        assert response.status_code == 500
        assert code_of(response) == "retrieval_config_error"
        assert world.index.calls == []
        assert world.embedder.calls == []


def test_kb_ids_and_exclusions_reach_the_expression(tmp_path: Path) -> None:
    """`kb_ids` 说的是「在哪些库里找」，`exclude_document_ids` 说的是「把哪篇排掉」，
    两者都必须真的进谓词。断的是**表达式串**：替身不执行过滤，只看结果条数等于什么都没断。"""
    with build_world(tmp_path) as world:
        world.arm(0, 1)
        data = data_of(
            world.post(kb_ids=[world.kb_id], exclude_document_ids=[world.other_document_id])
        )

        assert len(data["chunks"]) == 2
        assert len(world.index.kwargs) == 2
        for call in world.index.kwargs:
            expression = str(call["filter"])
            assert f"kb_id in [{world.kb_id}]" in expression
            assert f"document_id not in [{world.other_document_id}]" in expression
            assert f"tenant_id == {world.tenant_id}" in expression
            assert "is_active == true" in expression


# ------------------------------------------------------------------- 装配缝


class _ClosableIndex:
    """包一层 `SearchStub`，记录关。默认分支的用例断的是「谁开的谁关」。"""

    def __init__(self, records: list[str], inner: SearchStub) -> None:
        self._records = records
        self._inner = inner

    def search(self, **kwargs: Any) -> Any:
        return self._inner.search(**kwargs)

    def close(self) -> None:
        self._records.append("close")


@contextmanager
def _seams(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[World, list[str]]]:
    """把三枚注入缝全部**关掉**，改用 `wiring` 里的假工厂记录构造时点。

    这一族要回答的是「`None` 读作『用真默认实现』而不是『关掉这一项』」：装配期一个都不许构造
    （否则 `make test` 耦在上游凭据上），请求期三个都真构造、索引客户端真关。
    """
    records: list[str] = []
    stub = SearchStub()

    def fake_open(_settings: Settings) -> _ClosableIndex:
        records.append("index")
        return _ClosableIndex(records, stub)

    def fake_embedder(**kwargs: Any) -> StubEmbedder:
        del kwargs
        records.append("embedder")
        return StubEmbedder(spec=seam_spec(), log=[])

    def fake_reranker(**kwargs: Any) -> Any:
        del kwargs
        records.append("reranker")
        return identity_reranker()

    monkeypatch.setattr(wiring, "open_client", fake_open)
    monkeypatch.setattr(wiring, "BailianEmbedder", fake_embedder)
    monkeypatch.setattr(wiring, "BailianReranker", fake_reranker)
    with build_world(tmp_path, index=stub, inject=False) as world:
        yield world, records


def test_assembling_the_app_opens_none_of_the_three_seams(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """与 `tests/test_health.py` 那条同形状：**装配期不开，请求期真开**。

    只断前半句的话，一个「永远不开客户端」的实现也全绿，而那正是检索面最坏的假绿形状
    （`/search` 恒 200 恒空）。三条缝都记：索引客户端要还 grpc 通道，embedder 与 reranker
    在空 key 上是构造期抛——把它们留在装配期等于让 `create_app()` 必须先配好百炼。
    """
    with _seams(tmp_path, monkeypatch) as (world, records):
        assert records == []
        world.arm(0)
        response = world.post()

        assert response.status_code == 200, response.text
        assert sorted(records) == sorted(["index", "embedder", "reranker", "close"])


def test_a_failed_search_still_closes_the_index_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """502 那条路也要关。检索失败正是「索引坏了」的形态，漏一次就在请求量上漏一条通道；
    把 `close` 挪到 `yield` 之后（去掉 try）只在本用例上红，成功那条红不了。"""
    with _seams(tmp_path, monkeypatch) as (world, records):
        boom = MilvusException(code=101, message="collection not loaded")
        world.index.dense = boom
        world.index.sparse = boom
        response = world.post()

        assert response.status_code == 502
        assert "close" in records
