"""整链真跑：真 MySQL 8.4 + 真 RustFS + 真 Milvus standalone + 真百炼 embedding。

跑法（前置：`make up-local-stack` 起的一次性隔离栈六件 healthy；凭据只进进程环境，
`DASHSCOPE_API_KEY` 经 `Settings()` 的 `.env` 生产路径流入，本文件从不读它）::

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=13326 \\
        S3_ENDPOINT=127.0.0.1:19010 MILVUS_URI=http://127.0.0.1:19530 \\
        uv run pytest tests/test_mainline_stack_server.py -q --no-cov -rs -s

常量、样本与「怎么读那三侧」的窄读件在 `tests/mainline_stack_support.py`，本文件只留夹具与主张。

它与 `tests/test_mainline_lite.py` 末尾那条同名形状的用例**只差一件事**，而那一件就是本文件存在
的全部理由：这里一处上游都不顶。Lite 那条顶掉了 `BailianEmbedder`、`embedding_spec_from_settings`
与 `worker.logger`，因为它要证的是「`build_handlers` 那张五格表翻得对」；本文件要证的是「那张表
接上真东西以后，仍能从真字节走到可引用」。于是三样客户端来自生产装配根
（`processes/worker.py:open_connections`）、EMBED 烧的是真百炼、原件与 IR 进出的是真 RustFS、
HTTP 侧**刻意不注入 `object_storage`**——`api/storage.py` 会在请求期真开真关一个客户端，那一格的
回收此前只在 patch 出来的替身上覆盖到 100%（欠账记在 `docs/progress/p6-round2.md`），
这里是它第一次有真读数。

五条只有真依赖才能给出的读数（跑完由 `support.report` 打到 stdout，`-s` 可见）：

1. **`rejected` 落进真 ENUM，并被证明不再被领走**——那条永久失败通道的第一个真库读数。
2. **`ir_size_bytes` 与真对象长度对拍**：纯函数重算两次 + 库里那一列 + RustFS 真字节三方对齐。
3. **真链路的领取序**（kind 与版本档位成对）。**不许照抄 Lite 那张表**——MySQL 的自增次序与真
   RPC 的交错可能不同；实测序就是本步的读数，与 Lite 不符时改的是本文件并写进 rules。
4. **规矩 13 第一次在链路上成立**：终局的索引侧窄读显式 `Strong`（此前只有两个探针文件用它）。
5. **哪一份坏件穿到 handler、哪一份在受理层就被挡**——`_canonical_mime` 的三条证据探测在真字节
   上的下场此前只有推理（`rules/ingest.md`）。

它**不主张**的东西逐条都是范围而不是遗漏：并发（两个常驻 worker 并跑、PARSE/CHUNK 真并发、租约
易主 + 心跳、并发上传去重竞态——用户裁决整族排除，属 B 族）；生成与问答侧（`qwen3.7-plus` 公网
百炼 403 是既有事实，链路终点因此停在 `load_citations`）；任何容量结论。
`test_workers_claim_mysql.py` 的三条隔离纪律里 **`NullPool` 刻意没搬**：本文件的连接全出自生产
`build_sync_engine`（QueuePool），另拼一套 engine 就是在测另一件事；A 族没有并发写，NullPool 要挡
的「两条独立连接变成一个隐含前提」在本文件不发生。搬过来的是另两条（跑前跑后各清一次 +
`innodb_lock_wait_timeout`，见 `session` 夹具，并注明池化下后者只覆盖该 Session 当下持有的那条
物理连接）。
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import String, cast, func, select, text
from sqlalchemy.orm import Session, sessionmaker

import factories as f
import mainline_stack_support as sp
from kb.db.models import Chunk, DocumentVersion, IngestJob
from kb.db.models.enums import JobKind, JobStatus, VersionStatus
from kb.main import create_app
from kb.processes import worker
from kb.services.indexing import ChunkNothingToIndexError
from kb.services.ingest import accept_upload
from kb.services.parsing import ParseFailedError, ParseLimits, digest_document, parse_document
from kb.services.retrieval.citations import load_citations
from kb.services.retrieval.query import DegradedReason
from kb.services.storage import ObjectStoreConfig, ensure_bucket, fetch_bytes
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from kb.workers import JobRunResult
from server_gate import module_gate

module_gate(
    flag=os.environ.get("RUN_INTEGRATION"),
    milvus_uri=sp.SETTINGS.milvus_uri,
    mysql_password=sp.SETTINGS.mysql_password,
    s3_access_key=sp.SETTINGS.s3_access_key,
    dashscope_api_key=sp.SETTINGS.dashscope_api_key,
    skip_reason=(
        "整链真跑需 RUN_INTEGRATION=1 + 真 MySQL / RustFS / Milvus standalone + 真百炼 key"
        "（`make up-local-stack` 的一次性隔离栈），四样前置由 tests/server_gate.py 逐项点名"
    ),
)


# --- 夹具：三样真客户端出自生产装配根 -----------------------------------------


@pytest.fixture(scope="module")
def conns() -> Iterator[worker.Connections]:
    """MySQL 引擎 + 索引客户端 + 对象存储客户端，一律走 `open_connections`。

    不在用例里另拼一套 engine——拼第二套就是「测的是另一件事」，且 Session 会挂在与 HTTP 侧
    不同的连接上，`FOR UPDATE` 与快照的读数都不再是生产那一份。
    """
    with worker.open_connections(sp.CHAIN, ObjectStoreConfig.from_settings(sp.CHAIN)) as opened:
        yield opened


@pytest.fixture(scope="module")
def index(conns: worker.Connections) -> Iterator[Any]:
    """按真 spec 的维度建真集合（不是 Lite 那条的 4 维），退出时 drop。"""
    vc.ensure_collection(conns.index_client, collection=sp.COLLECTION, dim=sp.SPEC.dim)
    try:
        yield conns.index_client
    finally:
        vc.drop_collection(conns.index_client, collection=sp.COLLECTION)


@pytest.fixture(scope="module")
def store(conns: worker.Connections) -> tuple[Any, str]:
    """桶由部署侧预置（`api/documents.py` 明写端点不建桶），所以现场自己造齐这个前提。"""
    ensure_bucket(conns.store_client, bucket=conns.store_bucket)
    return conns.store_client, conns.store_bucket


@pytest.fixture
def session(conns: worker.Connections) -> Iterator[Session]:
    with conns.session_factory() as opened:
        # 与 `test_workers_claim_mysql.py` 同一条纪律。池化下它只覆盖该 Session 当下持有的那条
        # 物理连接（还回池后设置随连接留着）——够用，因为本文件没有并发写，取它只为「真卡住时
        # 快速失败」而不是等满默认 50 秒。
        opened.execute(text("set session innodb_lock_wait_timeout = 3"))
        yield opened


@pytest.fixture
def http(conns: worker.Connections) -> Iterator[TestClient]:
    """真应用。**不注入 object_storage**：注入即替身，而本步要的就是请求期真开真关一个客户端。

    也别把 `conns.store_client` 传进去——`api/storage.py` 在 `finally` 里 close，第一个请求
    就会把共享客户端关掉，后续作业全打在已关闭的客户端上。
    """
    factory = conns.session_factory
    # `Connections.session_factory` 声明成 `Callable[[], Session]`（`workers/heartbeat.py` 的别名，
    # 心跳那一族只需要「给我一个 Session」），而 `create_app` 的注入缝要 `sessionmaker`。
    # 断的是装配根实际交出来的东西，不是替 cast 遮掩：真给不出 sessionmaker 就是接缝对不上。
    assert isinstance(factory, sessionmaker)
    with TestClient(create_app(sp.CHAIN, session_factory=factory)) as client:
        yield client


@pytest.fixture(autouse=True)
def clean(conns: worker.Connections) -> Iterator[None]:
    """每例前后各清一次本文件那两个租户的行（跑前跑后各一次，同 `test_workers_claim_mysql.py`）。"""
    sp.wipe(conns)
    yield
    sp.wipe(conns)


# --- 0. 库是迁移建的那一套（L1 不许假设 DDL，要读它） --------------------------


def test_the_database_under_test_is_the_migrated_one(session: Session) -> None:
    """把「L1 跑在 L3 复核过的那套 DDL 上」从假设变成断言。

    表数 / 列数是「升到 head 之后库里应有多少」的字面量，随迁移改口：0001→0005 那两格是
    22 / 262（21 张模型表的 261 列，加 `alembic_version` 那一列），**0006 清掉 IM 层之后是
    21 / 245**（20 张模型表的 244 列 + 版本表那一列，2026-12-15 现量于 scratch 库 `kb_p7r2`），
    **0007 加回服务端会话后是 22 / 256**（21 张模型表的 255 列 + 版本表那一列）——多出的那张表是
    `user_session`（十列），多出的那一列是 `user.password_hash`；2026-12-16 现量于 scratch 库
    `kb_p7r3`，与 `tests/test_auth_mysql.py` 同一座库，完整对账（含索引与外键两栏）写在
    `.claude/rules/migrations.md`「0007 之后的库形状」。
    **而下面那三个数今天不是读数**：0008 加了 `qa_retrieval_trace`（九列）之后是 23 / 265，
    0009 给 `qa_message`、0010 给 `ingest_job` 各追加一列 `request_id`（都只加列不加表），
    按声明形状推是 **23 / 267 / `0010_ingest_job_request_id`**，
    与 `tests/test_migrations_mysql.py` 那两枚同源，
    都在 `kb-migration-change` §3 的真库复核清单上待现量——**改字面量不等于复核过**，
    这正是本 docstring 上一段那句「两件事」在 0008 这一格上的现状（0009 让它再往后拖一格，
    0010 再拖一格——**拖的格数是计数债不是进度**，兑现仍是一次真库通）。
    **这一格是全仓唯一读那批对象数的闸**，而它默认 skip，所以「字面量改了」与「真库复核过」
    是两件事，别只在前者上打勾。
    **2026-12-17 步 E' 兑现了后半句**：那四枚字面量在**四样齐的一次性隔离栈**上复跑
    （真 MySQL + 真 RustFS + 真 Milvus standalone + 真百炼 embedding，四发读数与秒数在
    `docs/progress/p7-round2.md`「步 E' 的读数」第 1 节）——此前那份读数是**从 `kb_p7r2` 继承来的**，
    台账在册那句「别读成 L1 已复核」因此到此收账。**默认 skip 不变**：
    这一档跑过不等于进 `make test`。

    `column_type` 逐字钉六值而不是判「含 rejected」——**顺序也是契约**（0005 只在末尾追加）：
    插在中间离线侧由 `test_no_enum_column_moves_a_live_value` 挡，真库侧由这一条挡。
    0007 不新增 ENUM（`revoke_reason` 走普通 `String(32)` + 模块常量），所以那一串六值**原样不动**，
    这里不改它不是因为看过，而是因为 `0007_auth_session` 的 DDL 里没有 `ingest_job`。
    """
    version = str(session.execute(text("select @@version")).scalar_one())
    tables = int(
        session.execute(
            text("select count(*) from information_schema.tables where table_schema = database()")
        ).scalar_one()
    )
    columns = int(
        session.execute(
            text("select count(*) from information_schema.columns where table_schema = database()")
        ).scalar_one()
    )
    enum_type = str(
        session.execute(
            text(
                "select column_type from information_schema.columns"
                " where table_schema = database()"
                " and table_name = 'ingest_job' and column_name = 'status'"
            )
        ).scalar_one()
    )
    revision = str(session.execute(text("select version_num from alembic_version")).scalar_one())

    assert version.startswith("8."), f"真库复核只认 MySQL 8.x，读到的是 {version!r}"
    assert tables == 23, f"表数与 0001→0010 的产出不符：{tables}"
    assert columns == 267, f"列数与 0001→0010 的产出不符：{columns}"
    assert revision == "0010_ingest_job_request_id", revision
    assert enum_type == ("enum('pending','running','succeeded','failed','canceled','rejected')"), (
        enum_type
    )


# --- 1. 主链：真上传的字节走到能被引用 ----------------------------------------


def test_a_real_upload_travels_the_registered_chain_to_a_citable_version(
    index: Any,
    store: tuple[Any, str],
    session: Session,
    http: TestClient,
) -> None:
    """真 POST 一份 markdown → 生产五格注册表逐轮领到空队 → MySQL / 索引 / 引用三侧真读。

    断言次序就是本步的读次序：① 受理落下的行 ② 逐轮的 (kind, 档位) ③ 终局三侧对齐
    ④ IR 三方对拍 ⑤ 作者召得回、无关部门召不回、引用闸一条都不摘。

    `session` 与 HTTP / worker 是不同连接，MySQL 默认 REPEATABLE READ 下**快照按事务的第一次读
    建立**：世界建好后显式 `commit()` 过一次，所以后面每一次跨提交的读数都在新事务里，读得到
    别人刚提交的行。少了那次 commit，第 ② 步会读成「job 一条也没有」。
    """
    storage, bucket = store
    handlers = worker.build_handlers(
        sp.CHAIN, client=index, store=storage, bucket=bucket, sinks=worker.build_sinks()
    )
    assert set(handlers) == {
        JobKind.PARSE,
        JobKind.CHUNK,
        JobKind.EMBED,
        JobKind.INDEX,
        JobKind.ACL_RECOMPUTE,
    }, "注册表不是五格：少的那一格 job 会安静 pending，且没有任何地方报错"

    tenant = f.make_tenant(session, sp.SLUGS[0])
    kb = f.make_kb(session, tenant, slug="handbook")
    dept = f.make_department(session, tenant, "平台部")
    other = f.make_department(session, tenant, "无关部门")
    author = f.make_user(session, tenant, "l1-author", primary_dept_id=dept.id)
    outsider = f.make_user(session, tenant, "l1-outsider", primary_dept_id=other.id)
    session.commit()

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
    assert body["deduped"] is False and body["job_id"] is not None
    assert body["status"] == VersionStatus.PARSING.value
    assert int(body["size_bytes"]) == len(raw)
    declared = int(response.request.headers.get("content-length", "0"))
    framing = declared - len(raw)

    # ①「四行」此前只在 `docs/api.md` 里由人审承诺，`test_api_docs.py` 的对拍面不含它
    jobs = session.execute(
        select(
            IngestJob.id,
            cast(IngestJob.kind, String()),
            cast(IngestJob.status, String()),
        )
        .where(IngestJob.tenant_id == tenant.id)
        .order_by(IngestJob.id)
    ).all()
    assert [str(row[1]) for row in jobs] == [
        JobKind.PARSE.value,
        JobKind.ACL_RECOMPUTE.value,
    ], f"受理排出的不是 PARSE + ACL_RECOMPUTE 两条：{jobs}"
    assert {str(row[2]) for row in jobs} == {JobStatus.PENDING.value}
    assert (
        session.execute(
            select(func.count())
            .select_from(DocumentVersion)
            .where(DocumentVersion.document_id == document_id)
        ).scalar_one()
        == 1
    )

    # ② 逐轮领：kind 与档位成对记，缺一侧就说不清「是谁把档位推走的」
    observed: list[tuple[str, str]] = []
    round_seconds: list[float] = []

    def observe(result: JobRunResult, elapsed: float) -> None:
        assert result.succeeded, f"{result.kind.value} 没跑成：{result.error!r}"
        assert result.settled_as is JobStatus.SUCCEEDED
        observed.append((result.kind.value, sp.status_of(session, version_id)[0]))
        round_seconds.append(elapsed)

    sp.drain(session, handlers, worker_id="l1-chain", observe=observe)
    # 与 Lite 那张表**同源而独立成文**：这里写的是真库实测序
    assert [kind for kind, _ in observed] == [
        JobKind.PARSE.value,
        JobKind.ACL_RECOMPUTE.value,
        JobKind.CHUNK.value,
        JobKind.EMBED.value,
        JobKind.INDEX.value,
        JobKind.ACL_RECOMPUTE.value,
    ], f"真库上的领取序：{observed}"
    assert [state for _, state in observed] == [
        VersionStatus.PARSING.value,
        VersionStatus.PARSING.value,
        VersionStatus.INDEXING.value,
        VersionStatus.READY.value,
        VersionStatus.READY.value,
        VersionStatus.READY.value,
    ], f"真库上的档位序：{observed}"
    assert sp.pending_count(session) == 0, "队列没排空，上面那个「自然空队」就不成立"

    # ③ MySQL 侧落点：激活写的那两列 + EMBED 结算写的档位与索引时刻
    assert sp.activation_view(session, document_id=document_id, version_id=version_id) == (
        True,
        version_id,
    )
    final_status, indexed_at = sp.status_of(session, version_id)
    assert final_status == VersionStatus.READY.value
    assert indexed_at is not None
    chunks = sp.chunk_ids(session, version_id)
    assert chunks, "MySQL 里一行分块都没有"

    # 索引侧：显式 Strong 读回的行必须与 MySQL 是**同一批**，不只是同一数量
    rows = sp.index_rows(index, tenant_id=tenant.id, document_id=document_id)
    assert sorted(int(row["chunk_id"]) for row in rows) == chunks
    assert all(bool(row["is_active"]) for row in rows), "EMBED 结算没把块级可见性翻上来"
    assert all(row[vs.PRINCIPALS_FIELD] for row in rows), "主体集是空的——intake 那次派发等于没跑"
    assert all(int(row["acl_version"]) > 0 for row in rows)

    # ④ IR 三方对拍：纯函数重算两次 + 库里那两列 + RustFS 真对象长度。
    #    「重放 handler」在这一格做不到：版本已停在 ready，PARSE 的入口集必然 409，
    #    所以这里证的是**解析器确定性**（进度里要按这句话写，不写成 handler 重放）。
    ir_bucket, ir_key, ir_sha, ir_size = sp.ir_view(session, version_id)
    limits = ParseLimits.from_settings(sp.CHAIN)
    first = digest_document(parse_document(raw, file_name="差旅报销制度.md", limits=limits))
    second = digest_document(parse_document(raw, file_name="差旅报销制度.md", limits=limits))
    assert (second.sha256, second.size_bytes) == (first.sha256, first.size_bytes)
    assert (ir_sha, ir_size) == (first.sha256, first.size_bytes)
    object_bytes = fetch_bytes(storage, bucket=ir_bucket, key=ir_key)
    assert len(object_bytes) == ir_size, f"ir_size_bytes={ir_size} 真对象={len(object_bytes)}"

    # ⑤ 查询侧：作者召得回、无关部门召不回、引用闸一条都不摘
    author_hits = sp.recall(session, index, tenant_id=tenant.id, kb_id=kb.id, user_id=author.id)
    # `degraded` 断的是**恰等于那一个码**而不是空集：`reranker=None` 是刻意的（重排与生成模型都不
    # 在本步范围，与「链路终点停在 `load_citations`」同一条裁决）。规矩 7「降级不静默」要的是这个
    # 降级报得出来——断成 `()` 会红在一条本来正确的行为上，整个不看则是放行静默。
    # 多出任何一个码就不是「没接重排」能解释的，所以是精确等号而不是包含。
    assert author_hits.degraded == (DegradedReason.RERANK_UNAVAILABLE,), author_hits.degraded
    assert author_hits.dense_hits > 0 and author_hits.sparse_hits > 0, (
        f"dense={author_hits.dense_hits} sparse={author_hits.sparse_hits}"
    )
    assert (document_id, version_id) in sp.hits(author_hits)
    assert author_hits.acl_dropped == 0, "表达式放行而结果侧被拦下——两侧主体串不同源"

    cited = load_citations(
        session,
        tenant_id=tenant.id,
        chunks=author_hits.chunks,
        visibility=author_hits.visibility,
    )
    assert cited.citations, "真链路上装配不出引用"
    assert cited.dropped == (), (
        f"仍有来源被摘掉：{[(item.reason, item.chunk_id) for item in cited.dropped]}"
    )
    assert {int(item.version_id) for item in cited.citations} == {version_id}

    outsider_hits = sp.recall(session, index, tenant_id=tenant.id, kb_id=kb.id, user_id=outsider.id)
    assert outsider_hits.chunks == (), f"无关部门召回了东西：{sp.hits(outsider_hits)}"

    tokens = int(
        session.execute(
            select(func.sum(Chunk.token_count)).where(Chunk.version_id == version_id)
        ).scalar_one()
        or 0
    )
    sp.report(
        f"领取序 = {[kind for kind, _ in observed]}",
        f"每轮墙钟(s) = {[round(item, 3) for item in round_seconds]}，整链 = "
        f"{round(sum(round_seconds), 3)}",
        f"分块 {len(chunks)} 行，批大小 {sp.SPEC.batch_size} ⇒ 上游 RPC 约 "
        f"{-(-len(chunks) // sp.SPEC.batch_size)} 次；估算 token 合计 {tokens}"
        "（估算不是计费口径，只当弱信号）",
        f"声明维度 = {sp.SPEC.dim}，模型 = {sp.SPEC.model}",
        f"IR：库里记 {ir_size} / 真对象 {len(object_bytes)} / 重算 {first.size_bytes} 字节",
        f"multipart 框架开销 = 请求体 {declared} - 正文 {len(raw)} = {framing} 字节",
        f"集合 = {sp.COLLECTION}，桶 = {bucket}",
    )


# --- 2. 判死支：rejected 第一次落真库，并被证明不再被领走 ----------------------


def test_two_unrecoverable_uploads_land_on_rejected_and_stop_being_claimed(
    index: Any,
    store: tuple[Any, str],
    session: Session,
    http: TestClient,
) -> None:
    """两份必然判死的坏件走完整链：四件断言 +「后续轮次仍不被领走」。

    触法是用户裁决的那一条——**真上传**而不是 hand-craft 一条 job。落点预期是 CHUNK 的
    `chunk_nothing_to_index`（整篇只有标题）与 PARSE 的 `parse_failed`（文本字节冒充 docx）。
    「后者是在受理层 415 被挡、还是穿到 handler」本条要量而不是预设：按 `parsing/registry.py`
    的三条证据它应当放行，真被 415 挡住时红话落在 `status_code`——那是新事实，写进 rules，
    不把判据改松。

    对拍的键是 **(kind, 异常类名, code) 集合**而不是 job_id：整篇只有标题的那一份死在 CHUNK，
    而受理回账里的 `job_id` 是 PARSE 那一格——拿它当判死行的 id 是错的映射。
    `run_after` 读回来应是 NULL：判死那一条**从来没被写过**（`abandon` 不写也不清）。
    「保留旧值」在第一轮上的形状就是「仍是 NULL」，而不是「有一个历史值被留着」。
    """
    storage, bucket = store
    handlers = worker.build_handlers(
        sp.CHAIN, client=index, store=storage, bucket=bucket, sinks=worker.build_sinks()
    )
    tenant = f.make_tenant(session, sp.SLUGS[1])
    kb = f.make_kb(session, tenant, slug="dead")
    dept = f.make_department(session, tenant, "内容部")
    uploader = f.make_user(session, tenant, "l1-dead", primary_dept_id=dept.id)
    session.commit()

    headings = sp.upload(
        http,
        tenant_id=tenant.id,
        user_id=uploader.id,
        kb_id=kb.id,
        file_name="目录页.md",
        payload=sp.HEADINGS_ONLY_MD.encode("utf-8"),
        mime="text/markdown",
    )
    lying = sp.upload(
        http,
        tenant_id=tenant.id,
        user_id=uploader.id,
        kb_id=kb.id,
        file_name="伪装的Word.docx",
        payload=sp.TEXT_AS_DOCX,
        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    # 这两行就是「哪一份穿到 handler」的读数：415 会在这里红，而不是变形到后面的某条断言里
    assert headings.status_code == 200, headings.text
    assert lying.status_code == 200, lying.text
    accepted = [headings.json()["data"], lying.json()["data"]]
    versions = [(int(one["version_id"]), int(one["document_id"])) for one in accepted]

    dead: list[JobRunResult] = []
    lived: list[str] = []

    def observe(result: JobRunResult, _elapsed: float) -> None:
        if result.settled_as is JobStatus.REJECTED:
            dead.append(result)
        else:
            assert result.succeeded, f"意外失败：{result.kind.value} {result.error!r}"
            lived.append(result.kind.value)

    results = sp.drain(session, handlers, worker_id="l1-dead", observe=observe)
    assert results, "一轮都没领到——栈或配置有问题，下面的对照不成立"

    expected = {
        (JobKind.CHUNK.value, ChunkNothingToIndexError.__name__, ChunkNothingToIndexError.code),
        (JobKind.PARSE.value, ParseFailedError.__name__, ParseFailedError.code),
    }
    actual = {
        (item.kind.value, type(item.error).__name__, getattr(item.error, "code", None))
        for item in dead
    }
    assert actual == expected, f"判死的形状与预期不符：{actual} != {expected}；跑成的：{lived}"

    for item in dead:
        status, finished_at, run_after, last_error, attempts, max_attempts = sp.job_view(
            session, item.job_id
        )
        # 四件：状态、finished_at + last_error、run_after 未被写过、attempts 是真值。
        # 前两件是**回库读**的，不是内存里的 `settled_as`——`rejected` 这个 ENUM 值能不能真的写进
        # 真 MySQL 的列，只有这一句算数（结算快照 `JobSettlement` 带回来的三列证明不了列上落住了）。
        assert status == JobStatus.REJECTED.value, f"库里读回的不是 rejected：{status!r}"
        assert finished_at is not None
        # 认的是**异常类名**而不是 `code`：`runner._failure_text` 拼的是「类名: 消息 detail={…}」，
        # `AppError.code` 不在这串里（2026-12-13 首跑从真库读回的逐字文本就是证据）。按 code 断会
        # 红在一条本来成立的留痕上，并顺手把「运维能不能按码 grep 这列」这件事盖过去——答案是不能。
        assert last_error and type(item.error).__name__ in str(last_error), (
            f"判死不留成因就是另一种静默：{last_error!r}"
        )
        assert run_after is None, f"`abandon` 不许写 run_after，读到 {run_after!r}"
        assert attempts == 1 and attempts <= max_attempts, (
            f"判死不篡改「这条被跑过几次」：{attempts}/{max_attempts}"
        )

    # 后续轮次仍不被领走：领取谓词只认 pending。空队之后再领一轮，必须还是空
    again = sp.drain(session, handlers, worker_id="l1-dead-retry", observe=lambda *_: None)
    assert again == [], f"rejected 行被再领走了：{[item.kind.value for item in again]}"

    # 版本档位不推（`rejected` 与 `DocumentVersion` 的联动本来就没做，见 rules/workers.md 未收口）
    for version_id, document_id in versions:
        assert sp.status_of(session, version_id)[0] == VersionStatus.PARSING.value
        assert sp.activation_view(session, document_id=document_id, version_id=version_id) == (
            False,
            None,
        )
        assert sp.chunk_ids(session, version_id) == []

    rows = session.execute(
        select(cast(IngestJob.kind, String()), IngestJob.last_error).where(
            IngestJob.status == JobStatus.REJECTED
        )
    ).all()
    sp.report(
        f"真库读回的 rejected 行：{[(str(r[0]), str(r[1])[:110]) for r in rows]}",
        f"跑成的 kind：{lived}",
        f"空队后的 pending 数 = {sp.pending_count(session)}",
    )


# --- 3. 越界 kb_id 直调受理层：端点侧永远量不到的那一格 -------------------------


def test_an_out_of_range_kb_id_does_not_silently_write_on_real_mysql(
    store: tuple[Any, str],
    session: Session,
) -> None:
    """绕开 pydantic 直调 `accept_upload(kb_id=2**70)`，量真 MySQL 的下场。

    2026-12-12 在 SQLite 上量到的是绑定期 `OverflowError`（不在 `AppError` 映射表里 ⇒ 500，
    所以端点自己加了上界）。真库上到底是 1264 数据越界、静默截断、还是「库里没有」走 404，
    此前**没有读数**。本条只主张一件事：**不许静默写成一行**（截断成某个存在的 id 是最坏那一
    种）。异常类型只进 report 不钉死——把某一种方言钉成判据，等于把上游行为写进产品契约。
    """
    storage, bucket = store
    tenant = f.make_tenant(session, sp.SLUGS[1])
    dept = f.make_department(session, tenant, "运维部")
    uploader = f.make_user(session, tenant, "l1-oversize", primary_dept_id=dept.id)
    session.commit()
    before = sp.document_count(session)

    outcome = "no-raise"
    detail = ""
    try:
        accept_upload(
            session,
            storage,
            raw=sp.MAIN_MD.encode("utf-8"),
            file_name="越界.md",
            kb_id=sp.OVERSIZED_KB_ID,
            tenant_id=tenant.id,
            uploader_id=uploader.id,
            bucket=bucket,
            max_bytes=sp.CHAIN.upload_max_bytes,
        )
    except Exception as exc:  # 要量的就是这个下场的类型，不是把它拦下来
        session.rollback()
        outcome = type(exc).__name__
        detail = str(exc)[:160]

    after = sp.document_count(session)
    sp.report(f"越界 kb_id 直调受理层：{outcome} / {detail}")
    assert after == before, f"{outcome} 之后 document 多了一行——越界被静默吞下了"
