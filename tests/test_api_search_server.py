"""`POST /v1/search` 的真依赖读数：真 MySQL 8.4 + 真 RustFS + 真 Milvus standalone + 真百炼。

跑法（前置：`make up-local-stack` 起的一次性隔离栈六件 healthy；凭据只进进程环境，
`DASHSCOPE_API_KEY` 经 `Settings()` 的 `.env` 生产路径流入，本文件从不读它）::

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=13336 \\
        S3_ENDPOINT=127.0.0.1:19020 MILVUS_URI=http://127.0.0.1:19532 \\
        uv run pytest tests/test_api_search_server.py -q --no-cov -rs -s

`tests/test_api_search.py`（替身级，32 条）证的是**端点形状**：strict 闸、错误码次序、两路全挂才
502、`dropped` 只回分布、三缝装配期不开 + 请求期真开真关 + 失败也关。那些判据不需要真依赖，本文件
**一条都不重抄**（重抄就是第二个真值源）。本文件只量只有真依赖才给得出的六件事：

1. **`text_sha256` 与正文是同一批字节**。替身级那条摘要要在用例里现算一次再塞回 ORM，因为假 CHUNK
   根本没写过它；这里的摘要出自真 CHUNK 作业，于是 `dropped == {}` 第一次是「引用层八道撤销判据
   在真数据上一条都没炸」的读数，而不是「我把摘要配平了」。
2. **`source == "reranked"` 且 `degraded == []`**。这是 `BailianReranker` 全仓第一个生产构造点
   （`api/wiring.py:make_reranker`）的第一次真读数：base_url 拿错（compatible-mode 那根）不报错、
   只回 404 → 一次 `rerank_failed` 降级，答案照出、排序变差。这两值同时在场才说明**原生
   `/api/v1` 与读侧单次重试预算**这条装配真的通了。
3. **局外人那条 `acl_dropped == 0`**。`acl_dropped` 的定义是「表达式放行、结果侧被拦下」（
   `pipeline.py` 的字段注释），所以 0 说的是**服务端自己**的过滤表达式挡住了，不是我们的第二道闸
   挡住的——后者是兜底。Lite 上复现不出这个区分（`rules/vectorstore.md`）。
4. **装配根那一份索引客户端没被请求期关掉**：两个真 HTTP 请求之后，`sp.recall` 仍用**同一个**
   `conns.index_client` 召回成功。步 L 给 `api/storage.py` 量过同一件事，这里是 `api/wiring.py`
   那一格的第一次。
5. **`/readyz` 的 `milvus` 第一次取到 `ok`**：此前两条读数都是 `absent`（Lite 一次、真 standalone
   一次），`_INDEX_AVAILABLE` 的另一支在真服务端上没跑过。
6. **档位真的落在最终条数上**：`model_profile` 行 + `knowledge_base.profile_id` 绑上之后，不带
   `top_k` 的请求条数受档位而不受调用方——`top_k=5` 顶不穿 `rerank_top_n=2`（`resolve_profile`
   的读数此前只有替身级）。

它**不主张**的东西，逐条是范围而不是遗漏：并发（两个常驻 worker、请求交错、租约易主——用户裁决整
族排除，属下一轮）；命中**序**跨请求逐位相同（上游稳定性不是我方契约，只 report 不断）；
`snippet` 的截断本身（`sp.CHAIN` 的 `chunk_max_tokens=48` 下没有一条正文够到 240 字符上限，
`snippet_truncated` 恒 False，那一支只在替身级有断言）；答案质量；`dept_admin` 的范围授权。
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session, sessionmaker

import factories as f
import mainline_stack_support as sp
from kb.api.health import INDEX_CHECK, INDEX_OK
from kb.api.identity import TENANT_HEADER, USER_HEADER
from kb.api.search import SNIPPET_MAX_CHARS
from kb.db.models import Chunk, Document
from kb.db.models.content import KnowledgeBase, ModelProfileRecord
from kb.db.models.enums import VersionStatus
from kb.main import create_app
from kb.processes import worker
from kb.services.retrieval.principals import principals_for_user
from kb.services.storage import ObjectStoreConfig, ensure_bucket
from kb.vectorstore import client as vc
from kb.workers import JobRunResult
from server_gate import module_gate

module_gate(
    flag=os.environ.get("RUN_INTEGRATION"),
    milvus_uri=sp.SETTINGS.milvus_uri,
    mysql_password=sp.SETTINGS.mysql_password,
    s3_access_key=sp.SETTINGS.s3_access_key,
    dashscope_api_key=sp.SETTINGS.dashscope_api_key,
    skip_reason=(
        "`/v1/search` 真跑需 RUN_INTEGRATION=1 + 真 MySQL / RustFS / Milvus standalone + 真百炼 key"
        "（`make up-local-stack` 的一次性隔离栈），四样前置由 tests/server_gate.py 逐项点名"
    ),
)

#: 自己的两个租户。不与 `sp.SLUGS` 共用：主文件的 teardown 会把对方留下的行带走，而本文件的
#: 主张里有「索引侧有若干行」这一类计数。
_SLUGS = ("l1api-search-author", "l1api-search-odd")
#: 档位那一行也是全局表（无 `tenant_id`，`sp.wipe` 够不到），用例结束时显式删。
_PROFILE_ID = "l1api-search-narrow"
#: 查询文本**引用** `sp.QUERY` 而不是在这里重抄一遍字面量：同串才能让「端点召回」与
#: 「`sp.recall` 召回」说的是同一件事，而抄一次就是立第二个真值源（与
#: `test_api_acl_server.py` 同一处改口，2026-12-13）。

#: 一条命中恰好这十列（`docs/api.md` 的字段表与此对拍的是替身级那份，见 `test_api_search.py`）。
_HIT_KEYS = frozenset(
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
#: `data` 恰好这七键。
_DATA_KEYS = frozenset(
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


@dataclass(frozen=True)
class World:
    """一条跑通的链路留下的坐标。整模块共用一份——真依赖的上传 + 六轮作业很贵。"""

    tenant_id: int
    kb_id: int
    author_id: int
    outsider_id: int
    document_id: int
    version_id: int


# --- 夹具：三样真客户端出自生产装配根，HTTP 侧一处注入都不给 --------------------


@pytest.fixture(scope="module")
def conns() -> Iterator[worker.Connections]:
    with worker.open_connections(sp.CHAIN, ObjectStoreConfig.from_settings(sp.CHAIN)) as opened:
        yield opened


@pytest.fixture(scope="module")
def index(conns: worker.Connections) -> Iterator[Any]:
    """按真 spec 的维度建真集合，退出时 drop（与主文件同一形状，同一集合名）。"""
    vc.ensure_collection(conns.index_client, collection=sp.COLLECTION, dim=sp.SPEC.dim)
    try:
        yield conns.index_client
    finally:
        vc.drop_collection(conns.index_client, collection=sp.COLLECTION)


@pytest.fixture(scope="module")
def store(conns: worker.Connections) -> tuple[Any, str]:
    ensure_bucket(conns.store_client, bucket=conns.store_bucket)
    return conns.store_client, conns.store_bucket


@pytest.fixture(scope="module")
def http(conns: worker.Connections) -> Iterator[TestClient]:
    """真应用，**四个上游缝一处都不注入**。

    本文件要的就是 `api/wiring.py` 三条默认分支各走一次真东西：`open_client` 现开现关、
    `BailianEmbedder` 真打公网百炼、`make_reranker` 真造 `BailianReranker`。`object_storage` 也不
    注入（`world` 里那发上传因此真开真关一个 S3 客户端，同主文件那条读数）。
    """
    factory = conns.session_factory
    assert isinstance(factory, sessionmaker)
    with TestClient(create_app(sp.CHAIN, session_factory=factory)) as client:
        yield client


@pytest.fixture(scope="module")
def world(
    conns: worker.Connections, index: Any, store: tuple[Any, str], http: TestClient
) -> Iterator[World]:
    """真字节 → 真四跳 → READY，整模块复用。

    不用 autouse：`/readyz` 那条不需要数据，而这里的成本（真 embedding + 真分块）是六件事里最贵的
    一项，让门控读起来知道钱花在哪。跑前跑后各清一次（`test_workers_claim_mysql.py` 的纪律）。

    **必须是生成器夹具。** 写成 `return World(...)` 再加 `try/finally` 清理，`finally` 会在
    `return` 求值后立刻执行——也就是**在夹具建立时**就把刚灌下的租户删掉。症状不是「夹具报错」而是
    每条用例 403「用户不存在或不属于当前租户」（`_unknown_user` 与身份层刻意同句），而链路自己的
    report 是绿的，看起来像权限层坏了而不是清理跑早了（2026-12-13 首跑就是这么红的）。
    """
    sp.wipe(conns, sp.SLUGS + _SLUGS)
    with conns.session_factory() as scope:
        tenant = f.make_tenant(scope, _SLUGS[0])
        kb = f.make_kb(scope, tenant, slug="handbook")
        dept = f.make_department(scope, tenant, 7101, "平台部")
        other = f.make_department(scope, tenant, 7102, "无关部门")
        author = f.make_user(scope, tenant, "l1api-author", primary_dept_id=dept.id)
        outsider = f.make_user(scope, tenant, "l1api-outsider", primary_dept_id=other.id)
        scope.commit()

        raw = sp.MAIN_MD.encode("utf-8")
        response = sp.upload(
            http,
            tenant_id=tenant.id,
            user_id=author.id,
            kb_id=kb.id,
            file_name="差旅报销制度.md",
            payload=raw,
            mime="text/markdown",
        )
        assert response.status_code == 200, response.text
        body = response.json()["data"]
        version_id = int(body["version_id"])
        document_id = int(body["document_id"])

        handlers = worker.build_handlers(
            sp.CHAIN, client=index, store=store[0], bucket=store[1], sinks=worker.build_sinks()
        )

        def observe(result: JobRunResult, elapsed: float) -> None:
            assert result.succeeded, f"{result.kind.value} 没跑成：{result.error!r}"

        sp.drain(scope, handlers, worker_id="l1api-search", observe=observe)
        assert sp.status_of(scope, version_id)[0] == VersionStatus.READY.value
        rows = sp.index_rows(conns.index_client, tenant_id=tenant.id, document_id=document_id)
        assert rows, "索引侧零行：后面的检索没有对象可召"
        sp.report(
            f"链路就位：版本 {version_id} 文档 {document_id}，索引侧 {len(rows)} 行，"
            f"chunk 表 {len(sp.chunk_ids(scope, version_id))} 行"
        )

        yield World(
            tenant_id=int(tenant.id),
            kb_id=int(kb.id),
            author_id=int(author.id),
            outsider_id=int(outsider.id),
            document_id=document_id,
            version_id=version_id,
        )
    sp.wipe(conns, _SLUGS)


@pytest.fixture
def session(conns: worker.Connections) -> Iterator[Session]:
    with conns.session_factory() as opened:
        opened.execute(text("set session innodb_lock_wait_timeout = 3"))
        yield opened


# --- 出口：真 HTTP -------------------------------------------------------------


def _search(
    http: TestClient, world: World, user_id: int, **body: Any
) -> tuple[int, dict[str, Any]]:
    payload = http.post(
        "/v1/search",
        headers={TENANT_HEADER: str(world.tenant_id), USER_HEADER: str(user_id)},
        json={"query": sp.QUERY, **body},
    )
    return payload.status_code, payload.json()


# --- 1. 作者：真坐标、真重排、零降级 -------------------------------------------


def test_the_author_gets_real_coordinates_and_an_empty_degraded_list(
    http: TestClient, world: World
) -> None:
    """`degraded == []` 是本文件最硬的一条：它说的是**真重排成功了**。"""
    status, payload = _search(http, world, world.author_id, kb_ids=[world.kb_id])
    assert status == 200, payload
    data = payload["data"]
    assert set(data) == _DATA_KEYS, f"`data` 的键集漂了：{sorted(set(data))}"
    assert data["chunks"], "作者召不回自己刚上传的文档"
    assert data["degraded"] == [], f"真重排没成：{data['degraded']}"
    assert data["dropped"] == {}, f"引用层摘了条：{data['dropped']}"
    assert data["acl_dropped"] == 0
    for hit in data["chunks"]:
        assert set(hit) == _HIT_KEYS, f"命中列漂了：{sorted(set(hit))}"
        assert (hit["document_id"], hit["version_id"]) == (world.document_id, world.version_id)
        assert hit["source"] == "reranked", f"`score` 的口径不是模型相关性：{hit['source']}"
        assert isinstance(hit["score"], float | int)
    sp.report(
        f"作者：{len(data['chunks'])} 条 / 融合 {data['fused_candidates']} 条 / "
        f"稠密 {data['dense_hits']} + 关键词 {data['sparse_hits']}，首条 score "
        f"{data['chunks'][0]['score']}"
    )


def test_snippet_and_title_come_from_mysql_and_the_digest_row_is_untouched(
    http: TestClient, world: World, session: Session, conns: worker.Connections
) -> None:
    """正文与标题来自 MySQL——**索引里根本没有标题**这件事在这里读出来，不是靠 docstring 承诺。"""
    status, payload = _search(http, world, world.author_id)
    assert status == 200, payload
    data = payload["data"]

    rows = session.execute(
        select(Chunk.id, Chunk.text, Chunk.ordinal).where(Chunk.version_id == world.version_id)
    ).all()
    by_id = {int(row[0]): row for row in rows}
    title = str(
        session.execute(select(Document.title).where(Document.id == world.document_id)).scalar_one()
    )
    index_row = sp.index_rows(
        conns.index_client, tenant_id=world.tenant_id, document_id=world.document_id
    )[0]
    assert "title" not in index_row, f"索引行里出现了标题：{sorted(index_row)}"

    truncated = 0
    for hit in data["chunks"]:
        source = by_id[int(hit["chunk_id"])]
        text_value = str(source[1])
        assert hit["snippet"] == text_value[:SNIPPET_MAX_CHARS]
        assert hit["snippet_truncated"] is (len(text_value) > SNIPPET_MAX_CHARS)
        assert hit["ordinal"] == int(source[2])
        assert hit["title"] == title, "标题不是 MySQL 那一列"
        truncated += int(bool(hit["snippet_truncated"]))
    sp.report(
        f"文档标题 `{title}`；最长 snippet {max(len(h['snippet']) for h in data['chunks'])} 字符 / "
        f"上限 {SNIPPET_MAX_CHARS}，被截 {truncated} 条"
        "（本栈的 chunk_max_tokens=48，够不到上限，截断那一支只在替身级有断言）"
    )


def test_the_response_leaks_no_principal_refs(
    http: TestClient, world: World, session: Session
) -> None:
    """主体串一条都不外发。判据来自**这个人真实的 refs**，不是硬编码样本。"""
    view = principals_for_user(session, tenant_id=world.tenant_id, user_id=world.author_id)
    assert view.refs, "正对照：主体集是空的，那条负断言就成了恒真"
    status, payload = _search(http, world, world.author_id)
    assert status == 200, payload
    body = json.dumps(payload, ensure_ascii=False)
    for ref in view.refs:
        assert ref not in body, f"主体串 `{ref}` 出现在响应里"
    keys = _walk_keys(payload)
    assert not keys & {"principals", "visibility"}, (
        f"内部约束对象外发了：{keys & {'principals', 'visibility'}}"
    )


def _walk_keys(node: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            found.add(str(key))
            found |= _walk_keys(value)
    elif isinstance(node, list):
        for item in node:
            found |= _walk_keys(item)
    return found


# --- 2. 请求期现开现关，不碰装配根那一份 ---------------------------------------


def test_two_requests_leave_the_assembly_root_client_usable(
    http: TestClient, conns: worker.Connections, session: Session, world: World
) -> None:
    """两次真请求之后，**装配根那一份**客户端仍能召回。

    `api/wiring.py:get_index_client` 的 `finally: client.close()` 若关错了对象（共享客户端），
    第二次请求或 worker 的下一跳就会炸在已关闭的通道上。步 L 为 `api/storage.py` 量过同一条。
    """
    first_status, first = _search(http, world, world.author_id)
    second_status, second = _search(http, world, world.author_id)
    assert first_status == second_status == 200
    assert first["data"]["chunks"] and second["data"]["chunks"]

    result = sp.recall(
        session,
        conns.index_client,
        tenant_id=world.tenant_id,
        kb_id=world.kb_id,
        user_id=world.author_id,
    )
    assert sp.hits(result) == {(world.document_id, world.version_id)}, (
        "装配根那一份客户端在请求期被关掉了"
    )

    first_ids = [int(h["chunk_id"]) for h in first["data"]["chunks"]]
    second_ids = [int(h["chunk_id"]) for h in second["data"]["chunks"]]
    sp.report(
        f"两次命中的集合相同：{set(first_ids) == set(second_ids)}；"
        f"逐位相同：{first_ids == second_ids}（序只 report 不断——上游稳定性不是我方契约）"
    )


# --- 3. 局外人：服务端表达式自挡 ----------------------------------------------


def test_the_outsider_is_stopped_by_the_server_side_expression(
    http: TestClient, world: World
) -> None:
    """`acl_dropped == 0` 才是重点：结果侧那道闸**没活干**，表达式自己挡住了。"""
    status, payload = _search(http, world, world.outsider_id, kb_ids=[world.kb_id])
    assert status == 200, payload
    data = payload["data"]
    assert data["chunks"] == []
    assert data["dense_hits"] == 0 and data["sparse_hits"] == 0
    assert data["fused_candidates"] == 0
    assert data["acl_dropped"] == 0, "表达式放行了不该放行的行，结果侧第二道闸在兜底"
    assert data["degraded"] == [] and data["dropped"] == {}
    sp.report("局外人：两路各回 0 行，acl_dropped 0 ⇒ 撤销由服务端过滤表达式完成")


# --- 4. 档位：绑到知识库上就真的改条数 -----------------------------------------


def test_a_bound_profile_narrows_the_result_and_top_k_cannot_widen_it(
    http: TestClient, conns: worker.Connections, session: Session, world: World
) -> None:
    """`resolve_profile` 的两个读数一次量掉：档位改条数、`top_k` 顶不穿档位。

    自建的那条 `model_profile` 行必须显式删：它是**全局表**（无 `tenant_id`），`sp.wipe` 按租户删
    够不到它，留着会让下一次跑读到一条不属于任何用例的档位。`rerank_model` 覆盖成生产那个名字，
    否则 `f.make_profile` 的 `gte-rerank` 会让本条量的是一个我们没验过的模型——表现不是红，是
    `degraded` 里多一个 `rerank_failed`，而这条用例断的恰是 `degraded == []`。
    """
    session.add(
        ModelProfileRecord(
            profile_id=_PROFILE_ID,
            display_name="检索侧窄档",
            llm_model="qwen-plus",
            rerank_model=sp.CHAIN.rerank_model,
            rerank_top_n=2,
        )
    )
    session.execute(
        update(KnowledgeBase).where(KnowledgeBase.id == world.kb_id).values(profile_id=_PROFILE_ID)
    )
    session.commit()
    try:
        status, payload = _search(http, world, world.author_id, kb_ids=[world.kb_id])
        assert status == 200, payload
        data = payload["data"]
        assert data["degraded"] == [], f"档位里的 rerank_model 没打上真上游：{data['degraded']}"
        assert len(data["chunks"]) <= 2, f"档位没起作用：{len(data['chunks'])} 条"
        assert data["fused_candidates"] > 2, (
            f"融合只有 {data['fused_candidates']} 条，本条断言是空转（截断没东西可截）"
        )

        widened = _search(http, world, world.author_id, kb_ids=[world.kb_id], top_k=5)[1]["data"]
        assert len(widened["chunks"]) == len(data["chunks"]), (
            "`top_k` 顶穿了档位：客户端说 5 就交 5 条，档位的 rerank_top_n 不起作用"
        )

        excluded = _search(
            http,
            world,
            world.author_id,
            kb_ids=[world.kb_id],
            exclude_document_ids=[world.document_id],
        )[1]["data"]
        assert excluded["chunks"] == [] and excluded["dense_hits"] == 0
        assert excluded["degraded"] == [] and excluded["dropped"] == {}
        sp.report(
            f"档位 rerank_top_n=2：融合 {data['fused_candidates']} 条 → 交 "
            f"{len(data['chunks'])} 条；`top_k=5` 仍是 {len(widened['chunks'])} 条；"
            "排除该文档 → 0 条"
        )
    finally:
        session.execute(
            update(KnowledgeBase).where(KnowledgeBase.id == world.kb_id).values(profile_id=None)
        )
        session.execute(
            delete(ModelProfileRecord).where(ModelProfileRecord.profile_id == _PROFILE_ID)
        )
        session.commit()
        assert (
            session.execute(
                select(ModelProfileRecord.profile_id).where(
                    ModelProfileRecord.profile_id == _PROFILE_ID
                )
            ).first()
            is None
        )


# --- 5. readiness 的另一支 -----------------------------------------------------


def test_readyz_reports_the_index_ok_on_a_real_standalone(http: TestClient) -> None:
    """`_INDEX_AVAILABLE` 的 `ok` 那一支第一次在真服务端上跑到（此前两条读数都是 `absent`）。"""
    started = time.perf_counter()
    response = http.get("/readyz")
    elapsed_ms = (time.perf_counter() - started) * 1000
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["status"] == "ready"
    assert data["checks"][INDEX_CHECK] == INDEX_OK, (
        f"真 standalone 上索引项不是 ok：{data['checks']}"
    )
    sp.report(
        f"/readyz 首访 {elapsed_ms:.1f}ms，checks={data['checks']}"
        "（rules 里那个 506ms 是 Lite 的数：每请求现开现关在真服务端只是几次握手）"
    )
