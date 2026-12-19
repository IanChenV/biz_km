"""并发上传同一份字节，在真 MySQL 8.4 + 真 RustFS 上的读数（默认 skip）。

对上 `docs/progress/p6-round2.md` 在册那条「并发上传去重竞态」，以及
`.claude/rules/http-entry.md` 步 E 末尾那条未验清单里的「并发上传同一份文件时唯一约束是否真挡住」。

**本文件是那份竞态的 HTTP 面复跑，读法随 2026-12-15 步 AE 换过一次**（第一版读数在下面第 1 格
docstring 里，带日期留着）。审的对象是 `services/ingest/intake.py:accept_upload` 的**语句次序与
读法**：步 AE 起 `_has_duplicate` 是**两条带 `FOR UPDATE` 的单表读**，且排在闸门串之前——它是本事务
的第一句读。于是「对面停在 PUT 里」那一扇窗口不再是「各建一篇」：两发的判重各自扫过摘要区、
都拿不到对面那行（对面此时插的是 `file_sha256=NULL`，谓词扫不到它），但**两边都主张了同一枚 gap**，
后到的那发插不进去。纸面推论同样是一条完整链条，而每一步都要真库读数：
对面那发的 `INSERT INTO document` 等满 `innodb_lock_wait_timeout` → 裸
`pymysql.err.OperationalError(1205)` → 不在 `AppError` 映射表里 ⇒ **用户侧 500**（规矩 21）。
`ix_document_file_sha256` 仍是**普通索引、非唯一**，所以这一族到今天仍没有「撞死在唯一键上」那个
兜底——第 3 格量的就是这件事（没有 1062）。

**交错是被钉住的，不是碰运气撞上的。** 唯一可用的插入点在 `store_raw` 那一发 PUT：此时 A 的
`document` 行已 flush 但**整笔事务未提交**，B 的一致性读必然看不见它。所以第 1 格把 A 停在
`put_object` 里面、在 A 停着的时候把 B 跑完，读数与线程调度无关（承重的断言是
「B 返回时 A 还停在里面」，由 `_race` 取 `proxy.parked` 断，取记号排放在行之前）。

**档位偏离（本轮计划的一处改道，要报出来的）**：计划里这一格排在
`tests/test_mainline_stack_server.py`，即 `*_server.py` 那档的四样前置。2026-12-14 清点后凑不齐——
主栈没有 Milvus 容器（`kbrj-*` 属另一个 worktree，不可借），而 `DASHSCOPE_API_KEY` 只在 `.env` 里
（`.env*` 对本代理禁读；按裁决「取不到就回来找用户，不猜、不用空值硬跑」）。判断的依据是
**四样前置里没有一样在靶子上**：`POST /v1/documents` 不碰 Milvus（`api/documents.py` 没有向量侧
依赖），也不碰百炼（embedding 属 EMBED 那一跳，由 worker 跑）。塞进 `*_server.py` 的代价不是
「多两样用不上的依赖」而是**恒 skip**——一条永远不跑的用例比没写更坏（规矩 24）。所以本文件自成
一档：真 MySQL + 真 RustFS，模块级 skip 只挂 `RUN_INTEGRATION` 与两项凭据。先例是
`test_storage_rustfs.py`（同为主栈真 RustFS + 模块级 skip），而 `tests/test_server_gate.py`
只要求 `_mysql.py` / `_server.py` 各自有文件，不禁止第三个后缀。

**注入的缝里放的是什么**：`object_storage` 收的是**包住真 Minio 客户端的记号代理**
（`_ParkingStore`），字节仍然真打到 RustFS。顶掉客户端就退化成替身级，而这一格存在的理由恰是
「替身级证不了并发」。能这么包的前提在 `api/storage.py`：注入的客户端**不调** `close_client`
（只关自己 `open_client` 出来的那一个）。代价写清楚：这一格因此**不复证**「请求期真开真关」——
那半件已由步 L 的 `test_mainline_stack_server.py` 的 HTTP 夹具证过（它刻意**不注入**这一缝）。

跑法（MySQL 与 RustFS 都得真；凭据走 `Settings`，即生产同一条解析路径）。**库名那一格是占位**：
本文件不建表也不迁移，要指一枚**已在 head** 的 scratch 库——那批读数用的 `kb_p6r5` 自 2026-12-19
起已不在主栈（库名换过一次的沿革见下面那段），在册清单与口径见 `.claude/rules/environment.md`
「主栈在册库清单」一节：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \\
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=<已在 head 的 scratch 库> \\
      S3_ACCESS_KEY=xxx S3_SECRET_KEY=xxx \\
      uv run pytest tests/test_api_documents_race_rustfs.py -q --no-cov -rs

库名换过一次：第四轮那份读数取于 `kb_p6r4`，2026-12-15 复跑取于 `kb_p6r5`（步 AE 的 scratch 库，
Alembic 在 head）。两枚都刻意留着，收尾时交用户裁决，不擅自 `drop database`。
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
#: 50 秒，压到 2 秒后「去重开始排队」表现为一条干净的 1205 而不是门禁停住。
#: **这句话 2026-12-14 写下时还是处方，步 AE 之后它是本文件的日常读数**——生产不压这个值，
#: 所以生产上那一发是等满 50 秒再 500。
_LOCK_WAIT_SECONDS = 2
_LOCK_WAIT_STATEMENT = "set session innodb_lock_wait_timeout = {seconds}"

#: `document.file_sha256` 上那枚**普通**索引的名字。第 3 格直接读 `information_schema`
#: 证「非唯一」，而不是引用 `migrations/` 里的建形语句——被审的是这座库此刻的形状
_SHA_INDEX = "ix_document_file_sha256"

#: 「B 真的排过队」的下界：拿满锁超时的读数在 2.0s 附近，而没排队那一发是几十毫秒（第四轮量到的
#: 是 0.140s）。留出往返余量取 1.5s，它把「挡住了」与「没挡」隔开的距离比「贴着 2.0」大得多
_LOCK_WAIT_FLOOR_SECONDS = _LOCK_WAIT_SECONDS - 0.5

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

    **必须是生成器夹具**（`test_api_search_server.py` 的 `world` 那条 2026-12-13 首跑教训）：写成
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
        # `raise_server_exceptions=False` 是步 AE 之后**必需**的，不是风格选择：被挡的那一发以
        # 裸 `OperationalError(1205)` 收场，而 Starlette 的 `ServerErrorMiddleware` 送出信封之后
        # **仍然把原异常重抛**（源码末尾那句 `raise exc from None`）。默认档下同一发失败会被量到
        # 两次——一个 500 响应体加一个抛进用例的异常，于是「我们量到 500」写成「用例炸了」。
        # 生产形状（500 信封而不是 traceback）只在这个档上量得到，取舍与 `tests/test_app.py` 同。
        client=TestClient(app, raise_server_exceptions=False),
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


class _Reply(NamedTuple):
    """一发真上传的读数：耗时、HTTP 状态、`data` 键、`error.code`。

    `code` 与 `data` 分开取，因为 5xx 的响应体里**没有** `data`（信封只在失败时带 `error`），
    而步 AE 之后本文件最要紧的那一发恰恰是失败的那一发。失败读不到 code 就会被读成
    「返回了空回执」，那与「命中去重」在字典上长得一样（都是空/缺键），正是这一族最怕的混淆。
    """

    elapsed: float
    status: int
    data: dict[str, Any]
    code: str


def _upload(world: _World) -> _Reply:
    """一发真上传。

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
    error = payload.get("error") or {}
    return _Reply(
        elapsed=elapsed,
        status=response.status_code,
        data=dict(payload.get("data") or {}),
        code=str(error.get("code") or ""),
    )


def _is_json(response: Any) -> bool:
    """非 JSON 的响应（网关/框架自答的纯文本 413 那一族）不当字典读，交给状态码断言去红。"""
    return str(response.headers.get("content-type", "")).startswith("application/json")


class _RaceOutcome(NamedTuple):
    a: _Reply
    b: _Reply


def _race(world: _World) -> _RaceOutcome:
    """把两发同摘要上传钉进同一个窗口：A 停在 PUT 里，B 在它停着的时候跑完。

    B 在主线程发——两发共用一个 `TestClient` 的并发线程形状没有额外信息量，而「B 在 A 未提交期间
    完成」这件事由 `parked` 直接证，不需要两个线程赛跑。**这一格在这里断而不是在格子里断**：
    少了它，下面每一格都退化成「测了一次顺序上传」。取记号必须排在 `release.set()` **之前**——
    放行之后 A 立刻走完 `finally`，`parked` 归假，那时再读就恒假。

    **B 的状态码不在这里断**：它是这一族本轮被改动的那个事实（步 AE 前 200、之后 500），
    断在夹具里就等于把结论写成前提，第 1 格会失去唯一真正的读数。A 仍是 200——
    它是窗口里先落住的那一发，被挡的一直是后到的。
    """
    world.proxy.arm()
    first = ThreadCall(lambda: _upload(world), name="upload-parked")
    first.start()
    assert world.proxy.arrived.wait(_PARK_TIMEOUT_SECONDS), (
        "A 那一发没走进对象存储：受理层的写入次序变了，`store_raw` 不再是可用的插入点"
    )
    try:
        b = _upload(world)
        parked = world.proxy.parked
    finally:
        world.proxy.release.set()
    first.finish(timeout=_PARK_TIMEOUT_SECONDS)

    assert parked, "B 返回时 A 已经离开对象存储：两发没有真的并起来，本格的靶子不存在"
    assert first.error is None, f"停在窗口里那一发最后失败了：{first.error!r}"
    a = first.value
    assert a.status == 200, f"A 那一发回 {a.status}：{a.data}"
    _report(f"A 停在 PUT 里时 B 跑完：a={a.elapsed:.3f}s b={b.elapsed:.3f}s（b 回 {b.status}）")
    return _RaceOutcome(a=a, b=b)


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


def _sha_index_is_non_unique(world: _World) -> bool:
    """`document.file_sha256` 上那枚索引在这座库里是不是**普通**索引（`non_unique = 1`）。

    只读 `information_schema`，不碰业务表，也不加载实体（规矩 11 在这一族同样适用）。
    它把「没有 1062 兜底」从推断换成读数——那正是这一族最难查的地方：双份内容且不报错。
    """
    with world.factory() as probe:
        row = probe.execute(
            text(
                "select non_unique from information_schema.statistics "
                "where table_schema = database() and table_name = 'document' "
                "and index_name = :name"
            ),
            {"name": _SHA_INDEX},
        ).first()
    assert row is not None, (
        f"这座库里没有 `{_SHA_INDEX}`：索引改名或迁移变了形状，那句「非唯一」失去了指称"
    )
    return bool(row[0])


def test_a_parked_upload_blocks_the_second_upload_rather_than_leaving_two_documents(
    world: _World,
) -> None:
    """第 1 格（在册欠账的主读数，2026-12-15 步 AE 之后换过一次）：同摘要两发钉进同一窗口
    → **后到的那一发排到锁超时，拿 500**，库里只剩一篇。

    四条断言各自钉一件事：

    1. `_race` 里那条 `parked` ⇒ 两发**真的并了**，不是「A 先提交完 B 才跑」。没有这条，
       下面三条全部退化成「测了一次顺序上传」。
    2. A 是 200 且 `deduped=False`、B 的回执里**没有 `data`**（500 的信封里没有它）
       ⇒ 窗口里只落住一篇，且失败那一发没把库内坐标漏给客户端。
    3. B 的耗时 ≥ `_LOCK_WAIT_FLOOR_SECONDS` ⇒ 它是**排过队**才失败的。这一条把「挡住了」与
       「凑巧报个 500」隔开——缺了它，任何一次服务端故障都算本格通过（恒绿的断言，规矩 24）。
    4. 末尾库里一行、一枚摘要、一条 PARSE 键 ⇒ 第四轮那条链（两篇 + 两条 PARSE 键 + 双份解析）
       在这档上不再成立。

    **两代读数并列（同夹具、同库形状，只差 `accept_upload` 里判重的读法）**：
    2026-12-14 步 V 在同一扇窗口量到的是 `a=0.253s / b=0.140s`、两篇文档（12101 / 12102）同一枚
    摘要、四条作业键、**全程零报错**。2026-12-15 步 AE 之后复跑是
    `a=2.114~2.171s / b=2.061~2.078s`（B 回 500）、一篇、两条键（PARSE + 受理那条 ACL），
    第三发顺序重传 0.023~0.028s 命中。步 V 那份是当时的真值，留在这里作对照而不是待办——顶掉它的
    不是本文件改了断言，是我方真的改了写路径。

    B 卡在哪一句、拿的是 1205 还是 1213，本档量不到（`kb` 用户没有 PROCESS 权限，响应体里也不带
    errno）：逐格锁形状归 `tests/test_ingest_dedupe_mysql.py` 的 C8，这里只量「HTTP 面看见的是
    500 而不是第二篇」。两档不互相顶替，也不互相推论。
    """
    outcome = _race(world)
    a, b = outcome.a, outcome.b

    assert world.proxy.written, "代理没记到任何对象键：PUT 没走过注入缝"
    assert a.data["deduped"] is False, (
        "停在窗口里那一发就去重命中了：`_has_duplicate` 读到了对面未提交的那行"
    )
    assert b.status == 500, (
        f"对面那一发回 {b.status}（code {b.code!r}）：它没被挡住——判重那两条锁定读没有主张 gap，"
        "步 AE 的排除在这一档上不成立"
    )
    assert b.code == "internal_error", (
        f"失败回执的码是 {b.code!r}：裸 `OperationalError` 应当落到通用兜底那一枚。"
        "出现业务码说明有人在这一族另接了映射，而本轮裁决是**不加新码**、只登记暴露面"
    )
    assert not b.data, f"失败回执里还带着 data：{b.data}"
    assert b.elapsed >= _LOCK_WAIT_FLOOR_SECONDS, (
        f"B 只花了 {b.elapsed:.3f}s 就 500：不是锁等待，本格的靶子（排队）不存在"
    )

    rows = _document_rows(world)
    assert len(rows) == 1, f"库里是 {len(rows)} 篇：双写回来了（步 AE 那笔排除被顶掉）"
    assert rows[0][1] == a.data["file_sha256"], f"留下的那行摘要对不上：{rows}"

    keys = _job_keys(world)
    parse_keys = [one for one in keys if one.startswith("parse:")]
    assert len(parse_keys) == 1, f"PARSE 键是 {len(parse_keys)} 条而不是 1 条：{keys}"
    _report(f"同摘要并发 → 一篇 {rows} / 全部键 {keys}")
    _report(f"B 的往返 {b.elapsed:.3f}s（锁超时上界 {_LOCK_WAIT_SECONDS}s；第四轮同格 0.140s）")


def test_a_sequential_reupload_still_hits_dedup(world: _World) -> None:
    """第 2 格（顺序对照）：同摘要第二发 `deduped=True`，四列库内坐标全 `null`。

    这条**不是**第 1 格的重复，而是它的否证对照，且 AE 之后要排除的误读换了一种：
    第 1 格量到「对面拿 500」，可能的坏读法是「那条 `FOR UPDATE` 把每一次重传都变成了撞锁」。
    同一具字节顺序发两次拿到 200 + 命中 ⇒ 挡人的是**窗口里那把还没释放的锁**，
    不是判据，也不是锁定读常驻在库上。顺带钉住步 R 中性化的那半件在真库上仍然成立：
    命中支的 `document_id` / `version_id` / `version_no` / `status` 四列一律 `None`，九个键仍在场。
    """
    first = _upload(world)
    assert first.data["deduped"] is False
    second = _upload(world)

    assert second.status == 200, f"重传回 {second.status}：命中去重不是错误码"
    assert second.data["deduped"] is True, f"同摘要顺序重传没命中：{second.data}"
    keys = ("document_id", "version_id", "version_no", "status")
    assert [second.data[key] for key in keys] == [None, None, None, None], (
        f"命中支透出了库内坐标（步 R 那笔存在性预言机回来了）：{second.data}"
    )
    assert second.data["job_id"] is None, f"命中支还排了新作业 {second.data['job_id']}"
    assert second.data["file_sha256"] == first.data["file_sha256"]
    assert len(_document_rows(world)) == 1
    _report(f"顺序重传命中，往返 {second.elapsed:.3f}s（第一发 {first.elapsed:.3f}s）")


def test_the_window_closes_on_commit_and_no_unique_index_ever_shows_up(world: _World) -> None:
    """第 3 格：并发那一发失败之后，窗口随 A 提交闭合，且这条路上结构性没有 1062。

    两件事各自排掉一种误读：

    1. 「挡住之后去重就废了」——不废。A 提交后账面只有一行同摘要，第三发的 `_has_duplicate`
       照样命中（回 `deduped=True`），行数**停在 1**：锁定读关掉的是窗口，不是判据。
    2. 「兜底是不是换成了唯一键」——没有。`document.file_sha256` 上是普通索引，本格直接读
       `information_schema.statistics` 的 `non_unique` 作证。所以 AE 换掉的只是「谁先落住」，
       失败那一发拿的是锁类错误而不是 1062，`uq_ingest_job_tenant_dedupe_key` 也仍然出场不了
       （键由 version id 拼，而落住的只有一发）。

    准确说法因此是「去重不再在两发重叠时失效，代价是后到的那一发以 500 收场」，
    而不是「去重已经并发安全」。剩下那半件——让调用方拿到可分支的话术而不是 500——要么给
    `file_sha256` 上唯一索引并接住 1062，要么给这一族补一枚业务码，两条都动规矩 14 的键作用域
    或错误码表，属下一轮（本轮裁决：登记为已知暴露面，不加码）。
    """
    outcome = _race(world)
    assert len(_document_rows(world)) == 1, "窗口里就留下了不止一篇：AE 的排除没生效"

    third = _upload(world)
    assert third.status == 200, (
        f"竞态后的第三发回 {third.status}（code {third.code!r}）：{third.data}"
    )
    assert third.data["deduped"] is True, f"挡住之后去重失效了：{third.data}"
    assert len(_document_rows(world)) == 1, "第三发又建了一行：那就不止是窗口问题了"
    assert len(_job_keys(world)) == 2, f"命中支多排了作业：{_job_keys(world)}"

    assert _sha_index_is_non_unique(world), (
        f"`{_SHA_INDEX}` 已是唯一索引：兜底换人了，本文件那句「没有 1062」要改口，"
        "而 `rules/ingest.md` 里那条「唯一索引升为下一轮」也要一起结掉"
    )
    _report(
        f"竞态后第三发命中去重（{third.elapsed:.3f}s），库里仍是 1 篇同摘要"
        f"（sha {outcome.a.data['file_sha256'][:12]}…）"
    )
