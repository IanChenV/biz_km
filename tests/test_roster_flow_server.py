r"""串链（P7 第二轮 步 E'，**真栈档**）：真依赖上走完引导 → 登录 → 名册 → 导入 → 授权 → 召回。

停权与撤权两段也在链上，各自一发；标题只列到召回是因为那是链的正身，两段是它的收尾。

跑法（前置：`make up-local-stack` 起的一次性隔离栈六件 healthy；栈自带的 `kb` 库要先
`alembic upgrade head`。凭据只进进程环境，本文件从不读 `.env`；`DASHSCOPE_API_KEY` 经
`Settings()` 的 env 文件通路流入）::

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=133xx \
        S3_ENDPOINT=127.0.0.1:190xx MILVUS_URI=http://127.0.0.1:19530 \
        uv run pytest tests/test_roster_flow_server.py -q --no-cov -rs -s

它与 `tests/test_roster_flow.py`（Lite 档）**同判据、不同读数**：判据住在 `roster_flow_support`
与 `roster_flow_reads`（两档同 import），Lite 那张读数表在这里一律不照抄——真库的自增次序、
真 embedding 的向量、真 InnoDB 的锁与真 standalone 的一致性级别都是 Lite 结构上给不出的
（步 AD 的在册理由，规矩 24）。注释因此比 Lite 档薄：**每格判据为什么成立写在
`test_roster_flow.py`**（那里是判据的建档处），这里只写「换成真依赖之后多出来的那件事实」。

四发用例，前三发与 Lite 一一对位，第四发是本档独有：

1. **主链**——真 embedding 写进真 standalone、真 reranker 打分（替身档注入的是
   `identity_reranker`，给不出 `source == "reranked"` 这个数），主体串与 `acl_version`
   读的是显式 `Strong`（规矩 13：在 Lite 上那个级别恒真，到这里才是一次选择）。
2. **停权**——「停权 PUT 与会话撤销同批」第一次落在真 InnoDB 上，且**分界码仍是 401 不是 403**。
   这一格 Lite 与真栈各量过一次才算成：B' 的八发与 C' 的九发各自只量自己那一侧。
3. **撤权**——`acl_version` 逐字回到加前那个数，是在真 Milvus 的 `Strong` 读下量的，
   不是在 Lite 的默认一致性下量的。
4. **清理件的射程**——见「两处与本档形状有关的现量」那节，它是计划被现量否证的那一发。

## 两处与本档形状有关的现量

计划原文写「`sp.wipe` 圈不住名册世界，清理件必须自带那八张的谓词」。**不成立**：`wipe` 的表集合
不是写死的，它取 `Base.metadata` 里**带 `tenant_id` 列**的全部表按依赖序倒着删，再把 `tenant`
单独删掉（`mainline_stack_support.wipe` 的在册理由就是「改模型不会让这里静默漏表」）。本档现量
那八张全带该列，所以第 4 发把这句话钉成读数而不是散文——它同时挡的是未来某张名册表**漏加**
`tenant_id` 列那一种坏法：那种改动下 `wipe` 会安静地圈不到它，而下一发 CLI 撞 `uq_tenant_slug`
拿回 `EXIT_REFUSED`，红话看起来像夹具坏了。

**但那个射程在真库上比字面窄，窄的那一半是 FK 级联给的**（2026-12-17 两枚同形变异的相反读数）：
把 `wipe` 改成跳过 `user_session` ⇒ 本发**照旧绿**（`models/auth.py` 那张表的外键声明
`ondelete="CASCADE"`，删 `user` 时 InnoDB 把会话行带走了）；改成跳过 `knowledge_base`
⇒ 当场红在「`wipe` 漏了这些表：{'knowledge_base': 1}」。所以第 4 发挡的是
「漏加 `tenant_id` **且没有级联父行**」那一种，而不是全部漏表——后一半是数据库替我方兜的，
不是清理件的本事。**Lite 档没有这一发的对照**：它每发拿 `tmp_path` 下一份自己的库文件、
teardown 是 `engine.dispose()`（`roster_flow_world.py`），压根不走 `wipe`——
所以这条不对称只在本档成立，不许顺着「SQLite 不开外键」推出一句 Lite 读数来。

Lite 给不出的另一件读数是**冻结时点没挪**：本链阶段 9 的 `PUT /v1/users/{id}` 与在飞的四跳
不构成同键竞争（作业在 `drain` 里已跑完才发那一支写），所以没有撞 `document ↔ document_version`
外键父锁的窗口，也就不需要步 AD 那次「把落点挪到委托之前」的处置。**别把这句读成「死锁已排除」**
——本轮整族不量交错（第四轮起的同一裁决），这里只是没有制造交错的用例。

## 本档**不主张**的（逐条是范围，不是遗漏）

- **交错与死锁**：上面说了。同 `test_documents_flow_server.py` 的裁决。
- **问答那一跳**：链只走到 `POST /v1/search`。生产默认档位名在当前凭据上恒回 403
  （`.claude/rules/model-access.md`），把它挂进收口链会把「名册与会话串通了」与
  「百炼账号有没有该模型权限」混成一团。故本档**不写死档位名**（与步 AD 那档相反——那边要问一题，
  这边不问）。P8 若要「登录后问一题」，那格自己承担档位名。
- **撤销可见性的窗口上界**（规矩 13）：全部索引侧读走显式 `Strong`，故「撤完立刻召不回」只证
  「主体集合当场变了」，不证「第几毫秒变」。
- **命中次序与答案质量**：真 reranker 的打分次序不是我方契约（`test_api_search_server.py`
  同一取舍），所以召回仍按 `document_id` **集合**断，且负例必须配同用例内的正对照——
  在真 embedding 下「空集」比 Lite 下多一种无关解释（查询向量本来就离得远），
  分辨器只有「同一句查询换个人就有」。
- **`department_membership` 的写者是 Core 侧 `insert()`** 这件事不在这里证，
  在 `roster_flow_reads.membership_ids_of` 的 docstring（本档只是**真的读了一次库**）。

`innodb_lock_wait_timeout` **刻意不设**（与步 AD 同一取舍）：读数全走共用件自带的短 Session。
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

import mainline_stack_support as sp
import roster_flow_reads as rr
import roster_flow_support as rf

#: `QUERY` 出自 `documents_flow_support` 而**不是** `mainline_stack_support`：那枚串
#: （「总经理审批」）配套的是步 L 那篇正文，本链上传的字节由 `roster_flow_support` 复用步 AD 那份
#: 料（`rf.upload_document` 的入参），配它的查询串只有这一枚。用错的那个症状不是报错而是
#: 「召回恒空」，而它会读成「权限没生效」——两档因此都必须从这里 import 而不是各写一份。
from documents_flow_support import (
    PRINCIPAL_USER,
    QUERY,
    drain,
    succeeded_only,
)
from kb.db.models import (
    AclGrant,
    Department,
    DepartmentClosure,
    DocumentAcl,
    KnowledgeBase,
    User,
    UserSession,
)
from kb.db.models.enums import JobKind
from kb.db.models.identity import DepartmentMembership
from kb.main import create_app
from kb.processes import bootstrap, worker
from kb.services.storage import ObjectStoreConfig, ensure_bucket
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from kb.workers import JobHandler
from server_gate import module_gate

module_gate(
    flag=os.environ.get("RUN_INTEGRATION"),
    milvus_uri=sp.SETTINGS.milvus_uri,
    mysql_password=sp.SETTINGS.mysql_password,
    s3_access_key=sp.SETTINGS.s3_access_key,
    dashscope_api_key=sp.SETTINGS.dashscope_api_key,
    skip_reason=(
        "步 E' 名册串链真跑需 RUN_INTEGRATION=1 + 真 MySQL / RustFS / Milvus standalone"
        " + 真百炼 key"
        "（`make up-local-stack` 的一次性隔离栈），四样前置由 tests/server_gate.py 逐项点名"
    ),
)

#: 本档**自己的集合**。与 `sp.COLLECTION` 共用会撞步 L 的 teardown（那边 drop），
#: 与步 AD 那枚 `l1stack_flow` 共用会撞那边的 drop。口径逐字同 `test_documents_flow_server.py`。
FLOW_COLLECTION = "l1stack_roster_flow"

#: 四发用例各占一枚租户 slug，前缀是本链那枚常量（真栈一台库上要跑四遍引导，
#: 共用 slug 时第二发的 CLI 会拿回 `EXIT_REFUSED`——那是清理与顺序的坏法，不是产品的）。
#: **用户名与部门名不带后缀**：`uq_user_tenant_username` 带 `tenant_id`，跨租户同名合法，
#: 而那正是本链要在真 InnoDB 上量一次的事（判据与「连 `name=` 一起搜」那个写法要点，
#: 逐字写在 `roster_flow_support.run_chain` 的 docstring 里，此处不复述以免两处副本漂）。
CASE_TAGS = ("chain", "stop", "revoke", "wipe")
FLOW_SLUGS = tuple(f"{rf.TENANT_SLUG}-{tag}" for tag in CASE_TAGS)

#: 第 4 发自己的部门名。**不复用 `rf.DEPT_*` 那四枚**：那一族属主链的世界，
#: 本发不建树，只造「有一行、下一发不该还剩着」这个前提，共用会让两发的红话互相指错。
PROBE_DEPARTMENT_NAME = "探针部门"

#: 运维口径全部继承 `sp.CHAIN`（分块预算 48/8、批大小 2、真上游地址），**只换两处**：
#: 集合名，以及身份档换成 `session`——那一个是本档全部前提（链上每一次请求都带自己签出去的票），
#: 而 `sp.CHAIN` 为步 L 开的是 `trusted_headers`。不新造一份 `Settings`：走
#: `SETTINGS.model_copy` 这条既有通路，`.env` 里的地址与凭据仍是生产解析路径量出来的值。
FLOW = sp.CHAIN.model_copy(
    update={"milvus_collection": FLOW_COLLECTION, "identity_source": "session"}
)

#: 与 Lite 档 `roster_flow_world._WORKER_ID` **同一个串**而不是 import 它：后者所在那份文件
#: 顶部有 `pytest.importorskip("milvus_lite")`，把它引进真栈档会让本模块在没装 Lite 的机器上
#: 一起被 skip——那是把「本档该不该跑」交给另一档的前置。登记为两处副本（判据
#: `grep -rn '"roster-flow-worker"' tests/*.py` 现量 2）。`ingest_job.worker_id` 只进留痕，
#: 两档同名换来的是「台账里那一串 kind 序列在两档可逐字对照」。
_WORKER_ID = "roster-flow-worker"


def _principal_union(rows: list[dict[str, Any]]) -> frozenset[str]:
    """若干索引行的主体串并集。与 Lite 那枚同语义、不同入参来源（本档的行出自显式 `Strong`）。"""
    refs: list[str] = []
    for row in rows:
        refs.extend(str(item) for item in (row.get(vs.PRINCIPALS_FIELD) or ()))
    return frozenset(refs)


def _acl_versions(rows: list[dict[str, Any]]) -> tuple[int, ...]:
    """这批行上出现过哪几档 `acl_version`（升序去重）。

    形状对齐 Lite 那份（元组而不是 `test_documents_flow_server.py` 的 frozenset）：撤权那一发要断
    的是「逐字回到加前那一档」，两档写成同形才读得出「同数」是复现而不是巧合。
    """
    return tuple(sorted({int(row["acl_version"]) for row in rows}))


_ROSTER_TABLES: tuple[tuple[str, Any], ...] = (
    ("user", User),
    ("department", Department),
    ("department_closure", DepartmentClosure),
    ("department_membership", DepartmentMembership),
    ("user_session", UserSession),
    ("knowledge_base", KnowledgeBase),
    ("acl_grant", AclGrant),
    ("document_acl", DocumentAcl),
)


def _roster_counts(factory: sessionmaker[Session], tenant_id: int) -> dict[str, int]:
    """按租户数那八张还剩几行。**只有本档用**：Lite 一档一库（文件库随用例消失），没有清理件可证。

    `department_membership` / `user_session` / `document_acl` 三张各有 `tenant_id` 列
    （2026-12-17 现量，脚本取 `Base.metadata.tables[...].c` 逐表问 `'tenant_id' in cols`），
    所以这里的谓词与 `sp.wipe` 用的是同一个键——**清理按什么删，探针就按什么数**，
    否则「数到 0」可能只是数错了对象。
    """
    result: dict[str, int] = {}
    with factory() as session:
        for name, model in _ROSTER_TABLES:
            value = session.scalar(
                select(func.count()).select_from(model).where(model.tenant_id == tenant_id)
            )
            result[name] = int(value or 0)
    return result


@dataclass(frozen=True, slots=True)
class StackWorld:
    """一发用例的世界：真 MySQL + 真 RustFS + 真 standalone + 生产注册表 + 零注入的应用。

    与 Lite 那份 `RosterWorld` 的**唯一结构差**在阶段 0：真栈只顶掉
    `bootstrap.get_settings` 一枚（换成 `FLOW`），**引擎与会话工厂是真的**——Lite 顶三枚
    是因为那里的引擎是文件库、工厂要绑到那台文件库上（`roster_flow_world.world` 的口径）。
    这里 CLI 落的四行与 HTTP 面读的行是同一台 InnoDB，所以「引导真的写进去了」这句话
    在本档由库本身证明，而不是由被顶掉的工厂证明。
    """

    slug: str
    client: TestClient
    factory: sessionmaker[Session]
    handlers: Mapping[JobKind, JobHandler]
    index_client: Any
    conns: Any

    def boot(self) -> int:
        """跑一次真的引导 CLI，交出**回读出来的**租户 id。"""
        assert rr.tenant_id_of(self.factory, self.slug) is None, (
            f"slug={self.slug!r} 已在册：清理件没删掉那一行，或上一发崩在半路。"
            "此时 CLI 回的是 EXIT_REFUSED，红话会指错方向"
        )
        code = bootstrap.main(
            (
                "--tenant-slug",
                self.slug,
                "--tenant-name",
                rf.TENANT_NAME,
                "--department-name",
                rf.ROOT_DEPARTMENT_NAME,
                "--username",
                rf.ROOT_USERNAME,
            ),
            password_reader=lambda _prompt: rf.ROOT_PASSWORD,
        )
        assert code == bootstrap.EXIT_OK, f"引导没跑成（退码 {code}）"
        tenant_id = rr.tenant_id_of(self.factory, self.slug)
        assert tenant_id is not None, "CLI 退 0 而库里没有那个租户：引导的提交点没落"
        return tenant_id

    def chain(self, *, peek: Callable[[int], None] | None = None) -> rf.ChainReading:
        """把阶段 1→8 走一遍。**不含判定**（驱动器不代读者下结论，同 Lite 那份）。"""
        return rf.run_chain(
            self.client,
            self.factory,
            self.handlers,
            worker_id=_WORKER_ID,
            tenant_slug=self.slug,
            peek_after_upload=peek,
        )

    def index_rows(self, tenant_id: int, document_id: int) -> list[dict[str, Any]]:
        """显式 `Strong` 的文档级索引窄读，**不带**可见性与主体条件。

        复用 `sp.index_rows` 而不是自己拼一次 `client.query`：那枚一致性级别是规矩 13 在全仓
        唯一的量具，两处各拼就会漂成「一个读到 Strong、另一个没读到」。Lite 那档的同名件
        走默认一致性，两份不同形是档位差不是重复。
        """
        return sp.index_rows(
            self.index_client,
            tenant_id=tenant_id,
            document_id=document_id,
            collection=FLOW_COLLECTION,
        )

    def login_root(self) -> tuple[str, str]:
        return rf.login(
            self.client,
            tenant=self.slug,
            username=rf.ROOT_USERNAME,
            password=rf.ROOT_PASSWORD,
        )

    def wipe(self) -> None:
        sp.wipe(self.conns, (self.slug,))


# ---------------------------------------------------------------- 夹具与装配


@pytest.fixture(scope="module")
def conns() -> Iterator[worker.Connections]:
    """三样真客户端出自生产装配根，喂的是本档自己的 `FLOW`。"""
    with worker.open_connections(FLOW, ObjectStoreConfig.from_settings(FLOW)) as opened:
        yield opened


@pytest.fixture(scope="module")
def factory(conns: worker.Connections) -> sessionmaker[Session]:
    """`create_app`、引导 CLI 与 `drain` 共用同一个工厂，因而共用同一个连接池。"""
    made = conns.session_factory
    assert isinstance(made, sessionmaker)
    return made


@pytest.fixture(scope="module")
def index(conns: worker.Connections) -> Iterator[Any]:
    """按真 spec 的维度建本档那枚集合，退出时 drop（只 drop 自己那个）。"""
    vc.ensure_collection(conns.index_client, collection=FLOW_COLLECTION, dim=sp.SPEC.dim)
    try:
        yield conns.index_client
    finally:
        vc.drop_collection(conns.index_client, collection=FLOW_COLLECTION)


@pytest.fixture(scope="module")
def store(conns: worker.Connections) -> tuple[Any, str]:
    """桶由部署侧预置（`api/documents.py` 明写端点不建桶），所以现场自己造齐这个前提。"""
    ensure_bucket(conns.store_client, bucket=conns.store_bucket)
    return conns.store_client, conns.store_bucket


@pytest.fixture(scope="module")
def handlers(
    conns: worker.Connections, index: Any, store: tuple[Any, str]
) -> Mapping[JobKind, JobHandler]:
    """生产那张五格注册表，接的是真客户端。少一格不会报错，只会让某一跳安静 pending。"""
    built = worker.build_handlers(
        FLOW, client=index, store=store[0], bucket=store[1], sinks=worker.build_sinks()
    )
    assert set(built) == set(rf.FLOW_JOB_KINDS), (
        "注册表不是那五格：串链会在某一跳安静停住，而红话看起来像端点坏了"
    )
    return built


@pytest.fixture(scope="module")
def http(factory: sessionmaker[Session]) -> Iterator[TestClient]:
    """真应用。**除 `session_factory` 外一个缝都不注入**：注入即替身，本档要真上游。

    `base_url` 给 https 而 `auth_cookie_secure` 保持出厂 `True`——但链上的票**不走 jar**，
    一律从原始 `Set-Cookie` 头取（`roster_flow_support.ticket_of` 的两条理由，真栈上第一条更硬：
    登出下发的 `Max-Age=0` 让 jar 里那枚真票直接消失，jar 取票会把「死票被拒」证成「没带票被拒」）。
    """
    with TestClient(
        create_app(FLOW, session_factory=factory), base_url="https://roster-flow.test"
    ) as client:
        yield client


@pytest.fixture(autouse=True)
def clean(conns: worker.Connections) -> Iterator[None]:
    """每例前后各清一次本档那四枚租户。autouse 在同 scope 里先于用例夹具装配，
    所以 `StackWorld.boot()` 那句「slug 不在册」的断言拿得到这个前提。"""
    sp.wipe(conns, FLOW_SLUGS)
    yield
    sp.wipe(conns, FLOW_SLUGS)


@pytest.fixture
def flow_world(
    conns: worker.Connections,
    factory: sessionmaker[Session],
    http: TestClient,
    handlers: Mapping[JobKind, JobHandler],
    index: Any,
) -> Callable[[str], StackWorld]:
    """按 tag 现开一个世界。交出的是**构造函数**而不是现成的世界：
    「哪发用例用哪枚隔离边界」是使用例的主张，写进夹具名就等于让夹具替读者选参照系。
    """

    def _open(tag: str) -> StackWorld:
        return StackWorld(
            slug=FLOW_SLUGS[CASE_TAGS.index(tag)],
            client=http,
            factory=factory,
            handlers=handlers,
            index_client=index,
            conns=conns,
        )

    return _open


# ------------------------------------------------------------------ 主链（一发走完）


def test_the_bootstrap_admin_walks_the_chain_on_real_dependencies(
    flow_world: Callable[[str], StackWorld],
) -> None:
    """真依赖上的正链：CLI 建的人登得进来，授权让研发子树三个人各自召回到那篇。

    Lite 那份已把每格判据为什么成立写完（`test_roster_flow.py` 第 1 发）。这里只多三件
    真依赖才给得出的读数：`source == "reranked"`、真向量下的命中集合、`Strong` 读到的主体串。
    """
    world = flow_world("chain")
    tenant_id = world.boot()
    #: 引导之后恰好一行部门 + 一行自反闭包。**这是 CLI 第一次落在真 InnoDB 上**
    #: （`test_bootstrap_mysql.py` 那六发跑的是库形状，没有跑下游一跳）
    assert rr.department_rows_of(world.factory, tenant_id) == (1, 1), (
        "CLI 之后组织两张不各是一行：D' 的四行原子性在真库上没成立"
    )

    reading = world.chain()

    # --- 阶段 2 的树：两档同数（Lite 已现量，这里是复现而不是推理）
    assert rr.department_rows_of(world.factory, reading.tenant_id) == (
        rf.DEPARTMENT_ROWS_AFTER_BUILD,
        rf.CLOSURE_ROWS_AFTER_BUILD,
    ), "部门或闭包的行数与 Lite 档那个读数不同：那是档位差，要按追加式写两代而不是改常量"

    eng_id = reading.dept_ids[rf.DEPT_ENG]
    fe_id = reading.dept_ids[rf.DEPT_FE]
    be_id = reading.dept_ids[rf.DEPT_BE]
    alice_id = reading.member_ids["alice"]
    assert reading.upload_kinds == rf.UPLOAD_JOB_SEQUENCE, "上传那一轮的 kind 序列与 Lite 不同"
    assert reading.grant_kinds == rf.GRANT_JOB_SEQUENCE
    assert rr.membership_ids_of(world.factory, alice_id) == tuple(sorted((fe_id, be_id))), (
        "alice 的归属边不是「前端 + 后端」：真 InnoDB 上那句 Core 侧 `insert()` 与 Lite 不同形"
    )
    assert rr.owner_dept_of(world.factory, reading.document_id) == fe_id, (
        "归属部门没快照成前端：受理期快照若跟归属现值走，主体基线就会漂"
    )

    # --- 阶段 7 的索引半边：**显式 Strong**（规矩 13 在这里才是一次选择）
    rows = world.index_rows(reading.tenant_id, reading.document_id)
    assert rows, "四跳没写出索引行，后面三发召回全是空集"
    index_refs = _principal_union(rows)
    assert f"{rf.PRINCIPAL_DEPARTMENT}:{eng_id}" in index_refs, "授权没同步进索引"
    assert f"{PRINCIPAL_USER}:{alice_id}" in index_refs, (
        "作者那一支没同步进索引（规矩 16：`acl_version` 与 `principals` 同批）"
    )
    versions = _acl_versions(rows)
    assert len(versions) == 1, f"同一篇文档的行停在不同 `acl_version` 上：{versions}"

    # --- 阶段 8：三正一负。负例的分辨器是同用例的正对照（真向量下空集另有解释）
    for name in ("alice", "bob", "carol"):
        assert reading.document_id in reading.recall[name], f"{name} 召不回"
    assert reading.document_id not in reading.recall["dave"], (
        "市场召得回：祖先链或授权范围放宽了（正对照是 carol 同一句查询照旧命中）"
    )

    #: 真上游独有的两格：重排真的跑过，且没有降级。替身档注入 `identity_reranker`，
    #: 这两句在 Lite 上恒真，因此**不写在 Lite 那份里**。
    raw = rf.search_response(
        world.client,
        reading.member_tickets["carol"],
        kb_id=reading.kb_id,
        query=QUERY,
    )
    assert raw.status_code == 200, f"召回那一发不是 200：{raw.status_code} {raw.text}"
    payload = raw.json()["data"]
    assert payload["degraded"] == [], f"真重排没成：{payload['degraded']}"
    assert {row["source"] for row in payload["chunks"]} == {"reranked"}

    #: 读数出口。跑绿时 pytest 不打印 captured stdout，而台账要的是**那一次真跑的数字**，
    #: 不是「四发通过」这句话本身，所以数字得由 `-s` 带出来（步 L / 步 AD 同一取舍）。
    sp.report(
        f"chain 租户 {tenant_id} 文档 {reading.document_id} 索引行 {len(rows)}",
        f"chain acl_version={versions} 主体串 {len(index_refs)} 枚",
        "chain 召回命中数 "
        + " ".join(f"{n}={len(reading.recall[n])}" for n in ("alice", "bob", "carol", "dave")),
        f"chain 上传 job kind={reading.upload_kinds} 授权 job kind={reading.grant_kinds}",
    )


# ------------------------------------------------------------------ 停权那一刻


def test_stopping_a_user_on_real_mysql_revokes_the_live_ticket_and_the_boundary_is_401(
    flow_world: Callable[[str], StackWorld],
) -> None:
    """真 InnoDB 上：停权那一刻撤销现役票 ⇒ 同一张票再打是 401，不是读侧那句 403。

    判据本体在 Lite 那份第 3 发（含「为什么断分界而不是断码」）。本档多出来的是这一句：
    **`update_user` 的写与会话撤销在同一次真 MySQL 事务里成立**——SQLite 上它是替身，
    两档各量过一次才算这条改口（台账 B' → C' 那句「撤销写在停权那一刻」）在两种方言上都成立。
    """
    world = flow_world("stop")
    #: `chain()` 假定阶段 0 已发生（它第一句就登录 root），而 Lite 档那一步在夹具里。
    #: 真栈把它挪回用例，代价是每发都要自己先 boot——这句差异写在 `StackWorld` 的 docstring。
    world.boot()
    reading = world.chain()
    alice_id = reading.member_ids["alice"]

    stopped = rf.write_user(
        world.client,
        reading.root_ticket,
        user_id=alice_id,
        display_name=None,
        role=rf.ROLE_MEMBER,
        status=rf.STATUS_DISABLED,
        primary_dept_id=reading.dept_ids[rf.DEPT_FE],
    )
    assert stopped.status_code == 200, f"停权那一发没成：{stopped.status_code} {stopped.text}"
    #: 回读而不是信回执（规矩 12）：真 MySQL 的 UPDATE 报的是匹配数，与 SQLite 同侧——
    #: 那件事的现量在 `tests/test_roster_mysql.py`，这里只复述它为什么不够
    assert rr.user_role_status_of(world.factory, alice_id) == (
        rf.ROLE_MEMBER,
        rf.STATUS_DISABLED,
    ), "端点回了 200 而库里那一行没落到停权档"

    sessions = rr.flow_sessions_of(world.factory, alice_id)
    assert len(sessions) == 1, "链上那一发登录之外还有第二张票：本发读的撤销原因就有歧义"
    revoked_at, reason = sessions[0]
    assert revoked_at is not None, "停权那一发没撤销现役票（B' 那句在册改口没落地）"
    assert reason == rf.REVOKE_DISABLED, f"撤销原因不是 disabled：{reason}"

    refused = rf.search_response(
        world.client, reading.member_tickets["alice"], kb_id=reading.kb_id, query=QUERY
    )
    assert refused.status_code == 401, (
        f"下场不是身份接缝那一支而是 {refused.status_code}："
        "若它是 403，说明真库上会话没被撤销、请求走到了读侧兜底"
    )
    assert refused.json()["error"]["code"] == rf.CODE_SESSION_EXPIRED

    relogin = rf.login_response(
        world.client, tenant=world.slug, username="alice", password=rf.MEMBER_PASSWORD
    )
    assert relogin.status_code == 401, f"停权者还能登录：{relogin.status_code}"
    assert relogin.json()["error"]["code"] == rf.CODE_ACCOUNT_STOPPED

    sp.report(
        f"stop 会话行数 {len(sessions)} 撤销原因 {reason} 撤销时刻 {'有' if revoked_at else '无'}",
        f"stop 同一张票再查 {refused.status_code} {refused.json()['error']['code']}",
        f"stop 停权者再登录 {relogin.status_code} {relogin.json()['error']['code']}",
    )

    #: 正对照：未停权的人在同一台真库上照旧命中
    assert reading.document_id in rf.recall_ids(
        world.client, reading.member_tickets["bob"], kb_id=reading.kb_id, query=QUERY
    ), "bob 也召不回：那 alice 那一发 401 就不是停权读出来的"


# ------------------------------------------------------------------ 撤权回到加前


def test_the_grant_revocation_restores_the_acl_version_on_a_real_standalone(
    flow_world: Callable[[str], StackWorld],
) -> None:
    """撤掉研发那条授权 ⇒ `acl_version` 在真 Milvus 上逐字回到加前那个数。

    判据本体在 Lite 那份第 6 发（含「为什么必须同时断加权动过」——`acl_version` 是内容指纹，
    只断「回到」在一个从不改版本号的实现下恒真）。本档换的是量具：加前那个数由
    `Strong` 读出来，所以「回到」不是最终一致性的读数缺口。
    """
    world = flow_world("revoke")
    #: 先 boot 再定义 `_peek`：`index_rows` 要租户 id，而 `run_chain` 到返回时才交出它
    #: （`peek_after_upload` 跑在链内）。Lite 那份的同名件不需要它——那边按 `document_id`
    #: 单列过滤，因为一台 Lite 文件库里根本不会有第二个租户的行。
    tenant_id = world.boot()
    pre: list[tuple[int, ...]] = []

    def _peek(document_id: int) -> None:
        pre.append(_acl_versions(world.index_rows(tenant_id, document_id)))

    reading = world.chain(peek=_peek)

    assert len(pre) == 1 and len(pre[0]) == 1, f"授权前那一篇的 `acl_version` 不是恰好一档：{pre}"
    pre_version = pre[0][0]
    grant_ids = rr.grant_rows_of(world.factory, reading.document_id)
    assert grant_ids == (reading.grant_receipt_id,), "回执的 grant_id 与库里那一行不是同一个"

    granted = _acl_versions(world.index_rows(reading.tenant_id, reading.document_id))
    assert len(granted) == 1 and granted[0] != pre_version, (
        f"授权没动版本号（{granted}）：下面那句『回到加前』在从不改版本号的实现下同样成立"
    )

    rf.revoke_grant(
        world.client,
        reading.root_ticket,
        document_id=reading.document_id,
        grant_id=grant_ids[0],
    )
    rounds = drain(world.factory, world.handlers, worker_id=_WORKER_ID)
    assert succeeded_only(rounds) == list(rf.GRANT_JOB_SEQUENCE), (
        f"撤权那轮跑的不是预期序列：{rounds}"
    )

    back = _acl_versions(world.index_rows(reading.tenant_id, reading.document_id))
    assert back == pre[0], f"`acl_version` 没逐字回到加前那个数：{back} ≠ {pre[0]}"
    #: 三个数一起印：`acl_version` 是内容指纹而不是自增计数器，只印「回到」那一格看不出中间动过
    sp.report(f"revoke acl_version 加前 {pre_version} 授权后 {granted[0]} 撤后 {back[0]}")
    assert rr.grant_rows_of(world.factory, reading.document_id) == ()
    eng_id = reading.dept_ids[rf.DEPT_ENG]
    assert (rf.PRINCIPAL_DEPARTMENT, str(eng_id)) not in rr.acl_pairs_of(
        world.factory, reading.document_id
    ), "`document_acl` 里还留着研发那一支"

    assert reading.document_id not in rf.recall_ids(
        world.client, reading.member_tickets["carol"], kb_id=reading.kb_id, query=QUERY
    ), "撤权之后研发直属仍召得回"
    #: 正对照：作者仍召得回，且索引行还在（撤的是主体，不是删行）
    assert reading.document_id in rf.recall_ids(
        world.client, reading.member_tickets["alice"], kb_id=reading.kb_id, query=QUERY
    ), "作者也召不回：那 carol 那一发不是撤权读出来的，而是索引行整个没了"
    rows = world.index_rows(reading.tenant_id, reading.document_id)
    assert rows, "撤权把索引行删了：可见性的收回靠主体集合，不靠删行"
    assert f"{rf.PRINCIPAL_DEPARTMENT}:{eng_id}" not in _principal_union(rows)


# ------------------------------------------------------------------ 清理件的射程


def test_the_shared_wipe_reaches_every_roster_table_the_chain_writes(
    flow_world: Callable[[str], StackWorld],
) -> None:
    """`sp.wipe` 按「带 `tenant_id` 列」选表，本链新写的那八张**全在射程内**。

    这一发是计划那句「`sp.wipe` 圈不住名册世界，清理件必须自带这八张的谓词」的现量否证
    （模块头第 3 节）。它挡的不是今天的坏，而是未来某张名册表**漏加** `tenant_id` 列那一种：
    那时 `wipe` 会安静圈不到它，下一发 CLI 撞 `uq_tenant_slug` 拿回 `EXIT_REFUSED`，
    红话指向夹具而不是那次模型改动。**那句射程在真库上要窄一格**（级联父行兜掉一半），
    逐字读数在模块头第 3 节末，别按本节字面读成「漏哪张都红」。

    只跑到「名册 + 会话 + 库」为止，**不跑四跳**：文档与 `acl_grant` 那一族本来就是 `wipe` 的
    原始射程（步 L 为它写的），重复证它要把本发变成第二发主链。
    """
    world = flow_world("wipe")
    tenant_id = world.boot()
    ticket, _csrf = world.login_root()

    root_dept = rr.department_id_of(
        world.factory, tenant_id=tenant_id, name=rf.ROOT_DEPARTMENT_NAME
    )
    rf.create_department(world.client, ticket, name="探针部门", parent_id=root_dept)
    #: 后续坐标一律回读而不取回执（规矩 12，理由在 `rr.department_id_of` 的 docstring）。
    #: 本发比主链更需要这条：它证的是清理件，而回执 id 与库里分叉时的症状恰好是
    #: 「删了别的行、这一行还在」——那会被读成 `wipe` 漏表。
    other = rr.department_id_of(world.factory, tenant_id=tenant_id, name=PROBE_DEPARTMENT_NAME)
    rf.create_member(
        world.client,
        ticket,
        username="probe",
        password=rf.MEMBER_PASSWORD,
        primary_dept_id=root_dept,
    )
    probe = rr.user_row_of(world.factory, tenant_id=tenant_id, username="probe")
    assert probe is not None, "建号回执 200 而库里没有那一行"
    rf.replace_departments(
        world.client, ticket, user_id=probe[0], department_ids=[root_dept, other]
    )
    # 第二次真登录：那张表在名册单元档里有读者，在清理件射程里此前没人证过
    rf.login(world.client, tenant=world.slug, username="probe", password=rf.MEMBER_PASSWORD)
    rf.seed_kb(world.factory, tenant_id=tenant_id)

    before = _roster_counts(world.factory, tenant_id)
    #: 前置非空断言。本发证的是「wipe 删得掉」，而删得掉与「本来就没有」在只断 0 时同形——
    #: 那一族坏法在 Lite 档由主链挡（那里每格都有行数），本发没有主链，所以自己钉一次。
    assert before["user"] == 2, f"前置没造出两个人：{before}"
    assert before["department"] == 2 and before["department_closure"] == 3, (
        f"组织两张不是 2 / 3（总部 + 探针，闭包含两条自反与一条祖先）：{before}"
    )
    assert before["department_membership"] == 2, f"归属边没落库：{before}"
    #: 两枚而不是那一枚：`login_root()` 自己也是一次真登录，所以这张表上有**root 与 probe 各一行**。
    #: 那个 2 是 2026-12-17 真栈首跑量出来的，不是我推理的——我第一版按「本发只登录了一次」断 1，
    #: 红在 `assert 2 == 1`，而症状读起来像「会话没落库」。
    assert before["user_session"] == 2, f"两次真登录没各写一行会话：{before}"
    assert before["knowledge_base"] == 1, f"手种的那行库没落库：{before}"
    #: `acl_grant` / `document_acl` 在这里**合法为 0**：本发不上传也不授权（模块头写了范围）。
    assert before["acl_grant"] == 0 and before["document_acl"] == 0

    world.wipe()

    after = _roster_counts(world.factory, tenant_id)
    sp.report(f"wipe 删前 {before}", f"wipe 删后 {after}")
    assert set(after.values()) == {0}, (
        f"`wipe` 漏了这些表：{ {k: v for k, v in after.items() if v} }"
    )
    assert rr.tenant_id_of(world.factory, world.slug) is None, (
        "那一行租户没删：下一发 CLI 会拿回退码 1"
    )
