"""并发上传同一份字节，在真 MySQL 8.4 + 真 RustFS 上的读数（默认 skip）。

对上 `docs/progress/p6-round2.md:203-225` 在册那条「并发上传去重竞态」，以及
`.claude/rules/http-entry.md` 步 E 末尾那条未验清单里的「并发上传同一份文件时唯一约束是否真挡住」。

审的是 `services/ingest/intake.py:accept_upload` 的**语句次序**：`_has_duplicate`（`:221`）排在
`Document(...)` 与 `store_raw` 之前，且不带 `with_for_update()`。纸面推论是一条完整链条，而
每一步都没有读数：两发并发各建 document/version → 两个不同 `version.id` → 两个不同的 PARSE
幂等键 → `uq_ingest_job_tenant_dedupe_key` 永不相撞 → 无 500 也无约束兜底，下场是「两篇同内容
文档 + 两次解析」。`_has_duplicate` 的 docstring 自己写着走的是 `ix_document_file_sha256`，
那是**普通索引、非唯一**——所以这一族连「撞死在唯一键上」这个兜底都没有。

**交错是被钉住的，不是碰运气撞上的。** 唯一可用的插入点在 `store_raw` 那一发 PUT：此时 A 的
`document` 行已 flush 但**整笔事务未提交**，B 的一致性读必然看不见它。所以第 1 格把 A 停在
`put_object` 里面、在 A 停着的时候把 B 跑完，读数与线程调度无关（承重的断言是
「B 返回时 A 还停在里面」，见那条 `proxy.parked`）。

**档位偏离（本轮计划的一处改道，要报出来的）**：计划里这一格排在
`tests/test_mainline_stack_server.py`，即 `*_server.py` 那档的四样前置。2026-12-14 清点后凑不齐——
主栈没有 Milvus 容器（`kbrj-*` 属另一个 worktree，不可借），而 `DASHSCOPE_API_KEY` 只在 `.env` 里
（`.env*` 对本代理禁读；按裁决「取不到就回来找用户，不猜、不用空值硬跑」）。判断的依据是
**四样前置里没有一样在靶子上**：`POST /v1/documents` 不碰 Milvus（`api/documents.py` 没有向量侧
依赖），也不碰百炼（embedding 属 EMBED 那一跳，由 worker 跑）。塞进 `*_server.py` 的代价不是
「多两样用不上的依赖」而是**恒 skip**——一条永远不跑的用例比没写更坏（规矩 24）。所以本文件自成
一档：真 MySQL + 真 RustFS，模块级 skip 只挂 `RUN_INTEGRATION` 与两项凭据。先例是
`test_storage_rustfs.py`（同为主栈真 RustFS + 模块级 skip），而 `tests/test_server_gate.py:323-331`
只要求 `_mysql.py` / `_server.py` 各自有文件，不禁止第三个后缀。

**注入的缝里放的是什么**：`object_storage` 收的是**包住真 Minio 客户端的记号代理**
（`_ParkingStore`），字节仍然真打到 RustFS。顶掉客户端就退化成替身级，而这一格存在的理由恰是
「替身级证不了并发」。能这么包的前提在 `api/storage.py`：注入的客户端**不调** `close_client`
（只关自己 `open_client` 出来的那一个）。代价写清楚：这一格因此**不复证**「请求期真开真关」——
那半件已由步 L 的 `test_mainline_stack_server.py` 的 HTTP 夹具证过（它刻意**不注入**这一缝）。

跑法（MySQL 与 RustFS 都得真；凭据走 `Settings`，即生产同一条解析路径）：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \\
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=kb_p6r4 \\
      S3_ACCESS_KEY=xxx S3_SECRET_KEY=xxx \\
      uv run pytest tests/test_api_documents_race_rustfs.py -q --no-cov -rs
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator
from typing import Any, NamedTuple

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

import factories as f
from documents_api_support import MD_BODY, MD_MIME, MD_NAME, auth
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.db.models import Document, IngestJob, Tenant
from kb.main import create_app
from kb.services.storage import (
    ObjectStoreConfig,
    close_client,
    delete_raw,
    ensure_bucket,
    open_client,
)
from mysql_race_support import ThreadCall, mysql8_engine

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 与 S3_* 各指得到一个真依赖）",
        allow_module_level=True,
    )

#: 私有租户 id：清场那两句 DELETE 要有确定的靶子（跨用例拿不到「本例建过的那几个」）
_TENANT = 990_107
_SLUG = "p6r4-upload-race"

#: 防挂死，与 `test_qanswer_records_mysql.py` / `test_api_acl_race_mysql.py` 同一取舍：InnoDB 默认
#: 50 秒，压到 2 秒后「哪天去重真的开始排队」表现为一条干净的 1205 而不是门禁停住
_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

#: A 停在 `put_object` 里的上限。B 那一发只要发出去了就必然在几百毫秒内落定，等满这里是**夹具坏了**
#: （B 没跑起来 / 代理被谁改坏了），不是竞态本身
_PARK_TIMEOUT_SECONDS = 20.0

#: CHAIN：只顶 `identity_source`。上传端点在 `disabled` 档于任何 SELECT 之前就是 401，而这一格
#: 的入口必须是真 `POST /v1/documents`。其余字段（含 `s3_bucket` / `upload_max_bytes`）一律取
#: 生产解析值——本文件不给自己另拼一套配置，那会让「真 RustFS」变成「真 RustFS 的另一个桶」
CHAIN = Settings().model_copy(update={"identity_source": "trusted_headers"})


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    eng = mysql8_engine(lock_wait_seconds=_LOCK_WAIT_SECONDS, statement=_LOCK_WAIT_STATEMENT)
    _wipe(eng)
    yield eng
    _wipe(eng)
    eng.dispose()


@pytest.fixture(scope="module")
def factory(engine: Engine) -> sessionmaker[Session]:
    """HTTP 侧与种子侧共用一条引擎。

    拼第二套就是「测的是另一件事」：两发上传必须跑在同一套连接与同一个 `innodb_lock_wait_timeout`
    上，否则「没排队」这个读数可能来自另一条没钉超时的连接。
    """
    return build_session_factory(engine)


@pytest.fixture(scope="module")
def store() -> Iterator[Any]:
    """真 RustFS 客户端，走生产配置路径（`ObjectStoreConfig.from_settings`）。

    桶由部署侧预置（`api/documents.py` 明写端点**不建桶**），所以这里现场补上这个前提；
    `ensure_bucket` 幂等，主栈那个桶本来就在。**只建不删**——本文件写的对象键都带自己的租户号
    前缀，逐枚删字节即可，删桶会把别家的上传通路一起带走。
    """
    if not CHAIN.s3_access_key or not CHAIN.s3_secret_key:
        pytest.skip("s3_access_key / s3_secret_key 未配置，本文件要的是真 PUT")
    client = open_client(ObjectStoreConfig.from_settings(CHAIN))
    ensure_bucket(client, bucket=CHAIN.s3_bucket)
    try:
        yield client
    finally:
        close_client(client)


class _World(NamedTuple):
    """一次用例的世界：真应用客户端 + 记号代理 + 三个坐标。"""

    client: TestClient
    proxy: Any
    factory: sessionmaker[Session]
    tenant_id: int
    user_id: int
    kb_id: int
    bucket: str


@pytest.fixture()
def world(engine: Engine, factory: sessionmaker[Session], store: Any) -> Iterator[_World]:
    """种子已提交 + 一个停在第一发 PUT 里的代理 + 真应用。

    **必须是生成器夹具**（`test_api_search_server.py:180-186` 那条 2026-12-13 首跑教训）：写成
    `return` + `try/finally` 的话，`finally` 在 `return` 求值时就跑完，等于建立当刻就把自己的租户
    删了，症状是每发上传 403「用户不存在或不属于当前租户」而不是夹具报错。
    """
    _wipe(engine)
    with factory() as seeding:
        tenant = Tenant(id=_TENANT, name="并发族上传复核", slug=_SLUG)
        seeding.add(tenant)
        seeding.flush()
        user_id = int(f.make_user(seeding, tenant, "alice").id or 0)
        kb_id = int(f.make_kb(seeding, tenant, slug=_SLUG).id or 0)
        seeding.commit()

    proxy = _ParkingStore(store)
    app = create_app(CHAIN, session_factory=factory, object_storage=proxy)
    world = _World(
        client=TestClient(app),
        proxy=proxy,
        factory=factory,
        tenant_id=_TENANT,
        user_id=user_id,
        kb_id=kb_id,
        bucket=CHAIN.s3_bucket,
    )
    try:
        yield world
    finally:
        # 已写出的对象逐枚删掉：断言中途失败也要删，否则主栈桶里会留下跑一半的孤儿
        for object_key in proxy.written:
            delete_raw(store, bucket=CHAIN.s3_bucket, object_key=object_key)
        _wipe(engine)


class _ParkingStore:
    """包住真 Minio 客户端的记号代理：只把**被点过名那一发** `put_object` 停在里面。

    五个方法逐一透传，形状由 `services/storage/s3.py:ObjectStorage` 协议决定（`_StubStorage` 是
    同一套方法名）。刻意不写成 `storage_fakes` 那种替身：这一格的字节必须真进 RustFS，需要动的
    只有「什么时候让它返回」。

    **停车点由 `arm()` 点名，不是「谁第一个 PUT 谁停」**（2026-12-14 首跑实测的炸法：写成「第一发」
    时顺序对照那一格把自己那发停死了——它不该停车，却等满了放行超时）。一具代理每格新建，`arm()`
    每发一次生效一次，用完自动解除。

    记号只有两个语义：`arrived`（A 已经站在窗口里）与 `release`（放行）。`parked` 是给对面那发
    读的——「B 返回时 A 是否还停着」是竞态那一格唯一承重的时序断言。
    """

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.written: list[str] = []
        self.arrived = threading.Event()
        self.release = threading.Event()
        self.parked = False
        self._gate = threading.Lock()
        self._armed = False

    def arm(self) -> None:
        """点名下一次 `put_object`：清掉上一发的记号，重新武装。"""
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
        content_type: str = "application/octet-stream",
    ) -> Any:
        with self._gate:
            self.written.append(object_name)
            should_park = self._armed
            self._armed = False
        if should_park:
            self.parked = True
            self.arrived.set()
            if not self.release.wait(_PARK_TIMEOUT_SECONDS):
                raise AssertionError("A 在对象存储里等满了放行超时：对面那一发根本没发出来")
            self.parked = False
        return self.inner.put_object(bucket_name, object_name, data, length, content_type)

    def bucket_exists(self, bucket_name: str) -> bool:
        return self.inner.bucket_exists(bucket_name)

    def make_bucket(self, bucket_name: str) -> None:
        self.inner.make_bucket(bucket_name)

    def get_object(self, bucket_name: str, object_name: str) -> Any:
        return self.inner.get_object(bucket_name, object_name)

    def remove_object(self, bucket_name: str, object_name: str) -> None:
        self.inner.remove_object(bucket_name, object_name)


def _wipe(eng: Engine) -> None:
    """按外键次序清场，只按那一个租户删。表名是本文件写死的字面量，不是外来输入。"""
    with eng.begin() as conn:
        for table in ("ingest_job", "document_version", "document", "knowledge_base"):
            conn.execute(text(f"delete from {table} where tenant_id = :t"), {"t": _TENANT})
        for table in ("user", "department"):
            conn.execute(text(f"delete from {table} where tenant_id = :t"), {"t": _TENANT})
        conn.execute(text("delete from tenant where id = :t"), {"t": _TENANT})


def _upload(world: _World) -> tuple[float, int, dict[str, Any]]:
    """一发真上传，回 (耗时, HTTP 状态, `data` 键)。

    请求形状照 `documents_api_support.upload`（同一具字节、同一个文件名与声明 mime）——那里是
    替身级，这里是真客户端，所以不复用那个函数（它收 `World` 且 storage 位是 `_StubStorage`）。
    """
    started = time.monotonic()
    response = world.client.post(
        "/v1/documents",
        headers=auth(world.tenant_id, world.user_id),
        files={"file": (MD_NAME, MD_BODY, MD_MIME)},
        data={"kb_id": str(world.kb_id)},
    )
    elapsed = time.monotonic() - started
    payload = response.json() if _is_json(response) else {}
    return elapsed, response.status_code, dict(payload.get("data") or {})


def _is_json(response: Any) -> bool:
    """非 JSON 的响应（网关/框架自答的纯文本 413 那一族）不当字典读，交给状态码断言去红。"""
    return str(response.headers.get("content-type", "")).startswith("application/json")


def _race(world: _World) -> tuple[dict[str, Any], dict[str, Any], float]:
    """把两发同摘要上传钉进同一个窗口：A 停在 PUT 里，B 在它停着的时候跑完。

    回 (A 的 `data`, B 的 `data`, B 的耗时)。B 在主线程发——两发共用一个 `TestClient` 的并发线程
    形状没有额外信息量，而「B 在 A 未提交期间完成」这件事由 `parked` 直接证，不需要两个线程赛跑。
    """
    world.proxy.arm()
    first = ThreadCall(lambda: _upload(world), name="upload-parked")
    first.start()
    assert world.proxy.arrived.wait(_PARK_TIMEOUT_SECONDS), (
        "A 那一发没走进对象存储：受理层的写入次序变了，`store_raw` 不再是可用的插入点"
    )
    try:
        b_elapsed, b_status, b_data = _upload(world)
    finally:
        world.proxy.release.set()
    first.finish(timeout=_PARK_TIMEOUT_SECONDS)

    assert first.error is None, f"停在窗口里那一发最后失败了：{first.error!r}"
    a_elapsed, a_status, a_data = first.value
    assert a_status == 200, f"A 那一发回 {a_status}：{a_data}"
    assert b_status == 200, f"B 那一发回 {b_status}：{b_data}"
    _report(f"A 停在 PUT 里时 B 跑完：a={a_elapsed:.3f}s b={b_elapsed:.3f}s")
    return a_data, b_data, b_elapsed


def _report(line: str) -> None:
    """读数出口（同 `mainline_stack_support.report` 的取舍：print，不进 `logging`）。"""
    print(f"[upload-race] {line}")


def _document_rows(world: _World) -> list[tuple[int, str]]:
    """本租下的 (document_id, file_sha256)。

    **不加载实体**——`Document.status` 是枚举列，整实体读会把一条脏值变成行加载期的裸
    `LookupError`（规矩 11），而这里要判的两列里没有它。
    """
    with world.factory() as probe:
        rows = probe.execute(
            select(Document.id, Document.file_sha256).where(Document.tenant_id == world.tenant_id)
        ).all()
    return [(int(one[0]), str(one[1])) for one in rows]


def _job_keys(world: _World) -> list[str]:
    """排出去的幂等键（按 id 升序）。只取 `dedupe_key` 这一列字符串——`kind` 是枚举列，
    而键的第一段就是 kind，读它能同时拿到「哪一跳」与「哪一版」。"""
    with world.factory() as probe:
        keys = probe.scalars(
            select(IngestJob.dedupe_key)
            .where(IngestJob.tenant_id == world.tenant_id)
            .order_by(IngestJob.id)
        ).all()
    return list(keys)


def _count_documents_with_that_sha(world: _World, sha256: str) -> int:
    """库里现在有几篇文档带这枚摘要（新事务，看见的是已提交的账面）。"""
    with world.factory() as probe:
        return int(
            probe.scalar(
                select(func.count())
                .select_from(Document)
                .where(Document.tenant_id == world.tenant_id, Document.file_sha256 == sha256)
            )
            or 0
        )


def test_two_concurrent_uploads_of_one_digest_leave_two_documents(world: _World) -> None:
    """第 1 格（在册欠账的主读数）：同摘要两发钉进同一窗口 → **两篇文档**，且两条 PARSE 键不同。

    四条断言各自钉一件事：

    1. `parked` 在 B 返回时仍为真 ⇒ 两发**真的并了**，不是「A 先提交完 B 才跑」。没有这条，
       下面三条全部退化成「测了一次顺序上传」。
    2. 两个回执都是 `deduped=False` 且坐标非空 ⇒ 两发都被当成新建，`_has_duplicate` 谁也没命中。
    3. `document` 两行、摘要相同 ⇒ 纸面推论的前半在真库上成立，**且没有唯一约束兜它**
       （`ix_document_file_sha256` 是普通索引）。
    4. 两条 PARSE 键不同 ⇒ 整链真的跑了两遍。这一条是那条链条的**终点**：键由
       `hop_dedupe_key(PARSE, version_id, attempt)` 拼，两个 version id 必然给出两个键，
       所以 `uq_ingest_job_tenant_dedupe_key` 在这一族里**一次都不会出场**（步 R 之前那份
       「会不会撞 500」的担忧到此有读数：不撞）。

    B 的耗时只 report 不断言（`_report` 里那行）：这一格没有锁参与，那个数是往返开销而不是判据。
    """
    a_data, b_data, b_elapsed = _race(world)

    assert world.proxy.written, "代理没记到任何对象键：PUT 没走过注入缝"
    assert a_data["deduped"] is False, (
        "停在窗口里那一发就去重命中了：`_has_duplicate` 读到了未提交行"
    )
    assert b_data["deduped"] is False, (
        f"对面那一发命中了去重（{b_data}）：B 的一致性读看见了 A 未提交的那行，本格的靶子不存在"
    )
    assert a_data["document_id"] != b_data["document_id"]
    assert a_data["version_id"] != b_data["version_id"]
    assert a_data["file_sha256"] == b_data["file_sha256"]

    rows = _document_rows(world)
    assert len(rows) == 2, f"库里是 {len(rows)} 篇而不是两篇：还有一发被别的东西挡掉了"
    assert {one[1] for one in rows} == {a_data["file_sha256"]}, (
        f"两行摘要不一致：{rows}，那一发写的不是同一具字节"
    )

    keys = _job_keys(world)
    parse_keys = [one for one in keys if one.startswith("parse:")]
    assert len(parse_keys) == 2, f"PARSE 键不是两条：{keys}"
    assert len(set(parse_keys)) == 2, f"两条 PARSE 键相同（{parse_keys}）：幂等把第二次解析吞掉了"
    _report(f"两发同摘要 → 两篇文档 {rows} / 全部键 {keys}")
    _report(f"B 的往返 {b_elapsed:.3f}s（锁超时上界 {_LOCK_WAIT_SECONDS}s）")


def test_a_sequential_reupload_still_hits_dedup(world: _World) -> None:
    """第 2 格（顺序对照）：同摘要第二发 `deduped=True`，四列库内坐标全 `null`。

    这条**不是**第 1 格的重复，而是它的否证对照：第 1 格量到两行时，要能排除「去重判据本身坏了」。
    同一具字节顺序发两次就命中 ⇒ 第 1 格失效的是**窗口**（未提交的那行读不见），不是判据。
    顺带钉住步 R 中性化的那半件在真库上仍然成立：命中支的 `document_id` / `version_id` /
    `version_no` / `status` 四列一律 `None`，九个键仍在场。
    """
    _, _, first = _upload(world)
    assert first["deduped"] is False
    elapsed, status, second = _upload(world)

    assert status == 200, f"重传回 {status}：命中去重不是错误码"
    assert second["deduped"] is True, f"同摘要顺序重传没命中：{second}"
    assert [second[key] for key in ("document_id", "version_id", "version_no", "status")] == (
        [None, None, None, None]
    ), f"命中支透出了库内坐标（步 R 那笔存在性预言机回来了）：{second}"
    assert second["job_id"] is None, f"命中支还排了新作业 {second['job_id']}"
    assert second["file_sha256"] == first["file_sha256"]
    assert len(_document_rows(world)) == 1
    _report(f"顺序重传命中，往返 {elapsed:.3f}s")


def test_the_race_window_is_one_shot_and_leaves_no_unique_violation(world: _World) -> None:
    """第 3 格：竞态之后第三发命中去重——窗口是**一次性的**，且没有 500。

    两件事各自排掉一种误读：

    1. 「双写之后去重就废了」——不废。A 与 B 都提交后账面有两行同摘要，第三发的
       `_has_duplicate` 照样命中（回 `deduped=True`），且 `document` 行数**停在 2** 不变：
       去重不会把已造成的重复折叠掉，也不会为它补一行。
    2. 「双写会不会撞唯一键」——不撞。两发都是 200（`_race` 里断过状态码），第三发也是 200。
       整条链上没有任何一处兜底会红，这是它难查的原因：**双份内容 + 双份解析成本，零报错**。

    所以读数的准确说法是「去重只在两发重叠的那段时间里失效」，而不是「去重不工作」。
    改判据（唯一索引 / 锚点行 `FOR UPDATE` / 对象存储侧幂等）是独立裁决——它动规矩 14 的键作用域，
    本轮只测不修。
    """
    a_data, _b_data, _elapsed = _race(world)
    assert len(_document_rows(world)) == 2

    elapsed, code, third = _upload(world)
    assert code == 200, f"竞态后的第三发回 {code}：{third}"
    assert third["deduped"] is True, f"双写之后去重失效了：{third}"
    assert len(_document_rows(world)) == 2, "第三发又建了一行：那就不止是窗口问题了"
    assert len(_job_keys(world)) == 4, f"命中支多排了作业：{_job_keys(world)}"
    _report(
        f"竞态后第三发命中去重（{elapsed:.3f}s），"
        f"库里仍是 2 篇同摘要（sha {a_data['file_sha256'][:12]}…）"
    )
