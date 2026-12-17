r"""串链（步 E'）**Lite 档专用的那一整个世界**：夹具、引导替身缝、以及本档的四枚索引量具。

它从 `test_roster_flow.py` 切出来，动因是硬上限——那份写到七发用例后是 866 行，越过本仓
「单文件最大 800 行」那条（判据 `wc -l tests/test_roster_flow.py tests/roster_flow_world.py`）。
切法不是「把用例平均分成两份」，而是**按上下文分**：夹具与量具讲的是「这台世界怎么搭起来」，
七发用例讲的是「这条链交出什么」，两者坏起来完全不像。用例那份因此留着自己那份厚模块头，
这里只补夹具本身的口径。

**为什么不并进 `roster_flow_support.py`**：那份的模块头写着「这里不放任何与档位有关的量具」，
而本文件从头到尾都是档位相关的——Lite 后端、`StubEmbedder`、内存桶、被顶掉的
`build_sync_engine`。并进共享支持件会把真栈档拖进一台它根本不该用的世界。
文件名不带 `test_` 前缀，所以 pytest 不会把它当用例收集（判据
`grep -c '^def test_' tests/roster_flow_world.py` → 0）。

**跨文件用夹具的两种坏法，搬家时都会踩**（本文件拆分后首通便踩了第一种，八发一起红在
`fixture 'settings' not found`）：其一，pytest 解析夹具**形参**按消费方模块的注册表说话，
不按定义方模块——用例那份因此必须把整条链 import 全，即 `world` / `empty_index` 两枚夹具
**加上它们的依赖** `settings` / `index`；只 import 夹具本身等于 import 一枚跑不起来的东西。
其二才是 autouse：`empty_index` 的生效范围是「它所在的模块或其 conftest」，漏那一行**不报错**，
只是每发用例从上一发残留的索引行起步，而那种污染的第一批症状恰好是「撤权后召得回」，
读起来像权限坏了。两半都由用例那侧的 `test_the_imported_fixtures_are_live_in_this_module`
钉住，它按本文件的源码算依赖闭包再对 import 表——在本文件加夹具形参不需要有人记得改那边。

四枚量具（`_chain` / `_index_rows` / `_acl_versions` / `_principal_union`）**保留下划线名**并被
用例直接 import：本仓已有先例（`from storage_fakes import BUCKET, _StubStorage`），
而把私有名跨模块取用这件事登记在这里而不是改成公有——改公有名会让「哪一枚是档内私件」
这个信息丢掉，那四枚在真栈档各有**同语义不同形状**的对应件（规矩 13）。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
import roster_flow_support as rf
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.db.base import Base
from kb.db.models.enums import JobKind
from kb.llm.wiring import embedding_spec_from_settings
from kb.main import create_app
from kb.processes import bootstrap, worker
from kb.services.storage import ensure_bucket
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from kb.workers import JobHandler
from storage_fakes import BUCKET, _StubStorage
from stubs import StubEmbedder, identity_reranker

pytest.importorskip("milvus_lite")
#: 缺 jieba 时建集合直接报错（不是静默退化成 standard 分词），跳过比让整文件一起红有信息量
pytest.importorskip("jieba", reason="Milvus Lite 的中文分词器需要 jieba")

#: 作业领取者的名字。两档同名是刻意的：`ingest_job.worker_id` 只进留痕，
#: 而「同一发用例在 Lite 与真库上跑出两串 worker_id」只会让对账多一格噪声。
_WORKER_ID = "roster-flow-worker"


class _CallbackOnlyEngine:
    """假引擎：引导 CLI 只在 `ExitStack` 里对它做一次 `dispose`，别的一概不碰。

    替身化的只有「引擎从哪来」这一格——CLI 的旗标解析、两遍口令确认、`seed_root_bundle`、
    那次提交与提交后的逐格回读**全是真的**。连接归用例自己的 `engine.dispose()`，
    所以这枚对象的 `dispose()` 里连 `return` 都不必有：它存在的意义就是被调一次。
    """

    def dispose(self) -> None:
        """空实现。CLI 的 `stack.callback(engine.dispose)` 调它，除此之外没人碰这个对象。"""


@dataclass(frozen=True, slots=True)
class RosterWorld:
    """一次用例的世界：文件库 + 内存桶 + Lite 索引 + 生产注册表 + 会话档身份的应用。

    `handlers` 与 `client` 共用同一条 DB 通路与同一个 `StubEmbedder`——后者是「召得回」的前提：
    写进去的向量与查询向量必须出自同一个假函数，否则两条通路各自的向量根本不落在同一个语义空间里，
    召回断言就退化成「Lite 碰巧给了行」。

    `chat` 那一枚注入缝**故意不传**：本链只走到 `/v1/search`，而 `create_app` 的默认实现是
    「用到时才建」。传一个 `ChatStub` 会让「链没打问答」这句话失去可核对性
    （夹具里躺着一枚 chat 替身，读者要猜它被谁用过）。
    """

    client: TestClient
    factory: sessionmaker[Session]
    handlers: Mapping[JobKind, JobHandler]
    index: Any
    collection_name: str


@pytest.fixture(scope="module")
def settings(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    """一套真 Settings：Lite 后端 + 会话档身份 + 小分块预算 + 一个假上游凭据占位。

    四处偏离出厂默认各有各的理由：`identity_source="session"` 是**本档全部前提**
    （身份走自建会话而不是 `trusted_headers`，链上每一次请求都要带票）；
    `chunk_max_tokens=48` 让 FLOW_MD 切得出多块（一块的文档会让「授权影响多行」变恒真）；
    `milvus_uri=""` 是 Lite；`dashscope_api_key` 那串不是凭据而是占位——
    `worker.build_handlers` 里 `settings.require_dashscope_key()` 是被顶掉的那个类的**实参**，
    照样求值，空值直接 `RuntimeError`。真凭据不可能进 `make test`。

    `auth_cookie_secure` 不放宽（保持出厂 `True`），而 `base_url` 因此必须是 https：
    放宽旗标能把「登录成功而下一发 401」这个症状消掉，代价是把「生产会带票」这件事证没了。
    """
    result = Settings(  # type: ignore[call-arg]
        _env_file=None,
        identity_source="session",
        milvus_uri="",
        milvus_lite_path=str(tmp_path_factory.mktemp("roster_flow") / "lite.db"),
        chunk_max_tokens=48,
        chunk_min_tokens=8,
        dashscope_api_key="not-a-real-key",
    )
    assert result.auth_cookie_secure is True, (
        "旗标被放宽了：这一发不再证「Secure cookie 也会被带上」"
    )
    return result


@pytest.fixture(scope="module")
def index(settings: Settings) -> Iterator[Any]:
    """模块级的 Lite 客户端。建一次真 Lite 很贵，而集合内容靠 autouse 夹具每发冲掉。"""
    client = vc.open_client(settings)
    vc.ensure_collection(client, collection=settings.milvus_collection, dim=settings.embedding_dim)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture(autouse=True)
def empty_index(settings: Settings, index: Any) -> None:
    """每个用例从空索引起步。集合是模块级的而库是用例级的，不冲就会出现「上一用例的行被召回」。"""
    index.delete(collection_name=settings.milvus_collection, filter="chunk_id >= 0")


@pytest.fixture
def world(
    settings: Settings,
    index: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[RosterWorld]:
    """装配一整个世界，**阶段 0 在这里**：跑一次真的引导 CLI，而不是它的服务层。

    为什么跑 `main` 而不是 `seed_root_bundle`：本档要证的是「运维手册上那条命令之后，
    下面这条链真的转得起来」，而 `main` 才是那条命令的入口——旗标解析、两遍口令、
    那次唯一的入口层提交（`_ENTRY_TX_QUOTA` 里 `bootstrap.py: (1, 0)` 那一格）都在它体内。
    直接调服务层的话，「CLI 把口令读了两遍」这一族口径在串链上一发都不会被走到。

    替身化只有三枚 `monkeypatch`，且**全部只换「从哪来」**：`get_settings` 换成上面那套
    （真 Settings 会去读 env 与 `.env`，而本档要的 `identity_source` 是注入的那份）、
    `build_sync_engine` 换成 `_CallbackOnlyEngine`、`build_session_factory` 换成用例引擎上的真工厂。
    第三枚看起来多余（真实现也是这一枚函数），但它必须换：CLI 拿到的引擎是假的那台，
    让真 `build_session_factory` 在假引擎上开工，`session.close()` 与 `engine.dispose()`
    就落在一个没有连接的替身上——**换掉它是为了让「提交落到用例库」这件事仍然可核对**。
    """
    engine: Engine = create_engine(f"sqlite:///{tmp_path / 'roster_flow.db'}")
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)

    # --- 阶段 0：冷启动引导。CLI 自己只报退出码与三枚主键，行数由用例读库
    recorder = _CallbackOnlyEngine()
    monkeypatch.setattr(bootstrap, "get_settings", lambda: settings)
    monkeypatch.setattr(bootstrap, "build_sync_engine", lambda _settings: recorder)
    monkeypatch.setattr(bootstrap, "build_session_factory", lambda _engine: factory)
    code = bootstrap.main(
        (
            "--tenant-slug",
            rf.TENANT_SLUG,
            "--tenant-name",
            rf.TENANT_NAME,
            "--department-name",
            rf.ROOT_DEPARTMENT_NAME,
            "--username",
            rf.ROOT_USERNAME,
        ),
        password_reader=lambda _prompt: rf.ROOT_PASSWORD,
    )
    assert code == bootstrap.EXIT_OK, f"引导没跑成（退码 {code}）：下面每一发都会红在 401 上"

    # --- 上游替身：只顶掉 embedding 那一枚，索引与对象存储都是本档自己的
    spec = embedding_spec_from_settings(settings)
    embedder = StubEmbedder(spec=spec, log=[])
    store = _StubStorage()
    #: 桶要在上传之前建：`api/documents.py` 明写端点不建桶
    ensure_bucket(store, bucket=BUCKET)
    monkeypatch.setattr(worker, "BailianEmbedder", lambda **_kwargs: embedder)
    handlers = worker.build_handlers(
        settings,
        client=index,  # type: ignore[arg-type]
        store=store,  # type: ignore[arg-type]
        bucket=BUCKET,
        sinks=worker.build_sinks(),
    )
    assert set(handlers) == set(rf.FLOW_JOB_KINDS), (
        "注册表不是那五格：串链会在某一跳安静停住，而红话看起来像端点坏了"
    )

    app = create_app(
        settings,
        session_factory=factory,
        object_storage=store,  # type: ignore[arg-type]
        index_client=index,
        embedder=embedder,  # type: ignore[arg-type]
        reranker=identity_reranker(),
    )
    try:
        yield RosterWorld(
            client=TestClient(app, base_url="https://roster-flow.test"),
            factory=factory,
            handlers=handlers,
            index=index,
            collection_name=settings.milvus_collection,
        )
    finally:
        engine.dispose()


# ------------------------------------------------------------------ 本档的量具


def _chain(world: RosterWorld, *, peek: Callable[[int], None] | None = None) -> rf.ChainReading:
    """把阶段 1→8 走一遍，交出全部坐标。**不含判定**（理由见模块头第四条纪律）。"""
    return rf.run_chain(
        world.client,
        world.factory,
        world.handlers,
        worker_id=_WORKER_ID,
        peek_after_upload=peek,
    )


def _index_rows(world: RosterWorld, document_id: int) -> list[dict[str, Any]]:
    """按文档直读索引行，**不带**可见性与主体条件。

    这是本档那一份：真栈档同名件走显式 `Strong`（规矩 13），两份形状不同是档位差不是重复。
    `acl_version` 只能写字面量——`vectorstore/schema.py` 自己也是这么写的（它没有
    `ACL_VERSION_FIELD` 那一枚常量，而同族五个字段名都有）。
    """
    rows = world.index.query(
        world.collection_name,
        filter=f"document_id == {document_id}",
        output_fields=["chunk_id", "acl_version", vs.PRINCIPALS_FIELD, "is_active"],
    )
    return list(rows)


def _acl_versions(rows: Mapping[str, Any] | list[dict[str, Any]]) -> tuple[int, ...]:
    """这些行上出现过哪几档 `acl_version`（升序去重）。

    回元组而不是标量：「同一篇文档的不同行停在不同版本」是**要看得见**的坏法
    （规矩 16：`acl_version` 与 `principals` 必须同批写入索引），压成一格就把那一格判没了。
    """
    return tuple(sorted({int(row["acl_version"]) for row in rows}))


def _principal_union(rows: Mapping[str, Any] | list[dict[str, Any]]) -> set[str]:
    """这些行的主体串并集。**只取并集不取交集**：并集够判「某个主体在不在」，
    而交集在「某行还没被这一轮重写」时会给一个假阴性，读起来像授权没落库。"""
    refs: set[str] = set()
    for row in rows:
        refs.update(str(item) for item in row[vs.PRINCIPALS_FIELD])
    return refs
