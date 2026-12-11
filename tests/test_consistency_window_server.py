"""真 Milvus standalone 上的撤销可见性窗口与放行可见性（默认 skip，见 `server_gate`）。

跑法（前置：`docker/milvus.yml` 已起且 healthy）::

    RUN_INTEGRATION=1 MILVUS_URI=http://127.0.0.1:19530 \\
        uv run pytest tests/test_consistency_window_server.py -q --no-cov -rs

本文件把 CLAUDE.md 与 `services/retrieval/search.py` 口径 1 里那两句从**文档主张**变成
**可重跑的断言**：撤销 `is_active` 后用客户端默认一致性紧接着检索，服务端会读回整行旧快照
（原记「Bounded 下连读 21 次、窗口约 0.2s」），而检索侧显式 `Strong` 时首读即新值。

三条只有真服务端才能证的，Lite 上一条都复现不出来（Lite 三档一致性都是写完立刻读到新值）：

1. 陈旧读窗口确实存在且**有界**——「有界」比「存在」更重要：永久分叉是数据坏了，
   窗口才是 `Strong` 这个选择要付的代价。
2. `activate_chunks` 的 partial_update 翻列在服务端真的生效，且放行后 Strong 首读即命中
   （P3-2 记的「服务端的 partial_update 翻列」欠账）。
3. 声明的 schema / 索引计划在 2.6.8 上被接受并能原样描述回来（含 jieba 分析器与 BM25 索引）。
4. **同一把客户端写进去的行，默认档的 `query` 会漏读**（`read_indexed_rows` /
   `activate_chunks` 的归属回读都走 `query`，不是走检索）。漏多少随时序漂移（一轮三行全漏、
   另一轮两行漏一行），所以本文件只钉「生产读第一发就拿到全量」这一侧，「首读必空」不写成
   断言。把 `vectorstore/client.py:CONSISTENCY_LEVEL` 从「与检索侧对齐的好心」变成有锚事实的，
   是 `tests/test_vectorstore_client.py` 里那道不依赖时序的结构闸。

本机实测（2026-12-11，`kb-p5-standalone-1`，milvus v2.6.8，DIM=4，单集合两行）的读数已抄进
下面两个用例的 docstring；它们**不是**容量或并发结论，只说这一台机器上这一份集合的形状。
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from typing import Any

import pytest

from kb.core.config import Settings
from kb.services.retrieval import search
from kb.services.retrieval.config import CONSISTENCY_LEVEL
from kb.vectorstore import client as vc
from kb.vectorstore import schema as vs
from kb.vectorstore.filters import ChunkVisibility, visibility_expression
from server_gate import module_gate
from stubs import DIM, MODEL

_SETTINGS = Settings()
module_gate(flag=os.environ.get("RUN_INTEGRATION"), milvus_uri=_SETTINGS.milvus_uri)

#: 刻意不叫 `kb_chunks`（生产默认集合名）：同一台机器上可能还有别的 worktree 在用生产名，
#: 本文件的 teardown 会 drop 集合，撞名字就是互删数据
COLLECTION = "p5srv_consistency"

_TENANT = 991_001
_KB = 991_101
_DOCUMENT = 991_201
_VERSION = 991_301
_CHUNK_A = 1
_CHUNK_B = 2
#: 共享一个部门，于是查询侧一个主体集能同时命中两行——负断言（A 召不回）必须有
#: 同用例内的正对照（B 召得回），否则「撤销生效」与「索引压根没数据」不可区分
_PRINCIPALS_SHARED = ("dept:3",)
_PRINCIPALS_A = ("user:7", *_PRINCIPALS_SHARED)
_PRINCIPALS_B = ("user:8", *_PRINCIPALS_SHARED)
_TEXT_A = "总经理审批 差旅额度标准"
_TEXT_B = "总经理审批 行程单原件"
_ACL_VERSION_A = 11_000_000_000_000_001
_ACL_VERSION_B = 11_000_000_000_000_002
_LIMIT = 10
_EF_SEARCH = 16

#: Bounded 那一支的读次数上限。窗口是**秒级以内、但远超一发 RPC**：本机实测每发 Bounded
#: 读约 1.3ms、撤销窗口约 0.19s，也就是要数百次读才跨过它。上限取 5000（约 6.5s）是
#: **防卡死而不是防错**——跨过上限报的是用例失败，不是静默返回 0
_POLL_LIMIT = 5000
#: Strong 那一支重复读的次数。一次读新可能是运气，连读都新才排得掉「窗口恰好还没开」的解释
_STRONG_REPEATS = 5
#: 窗口的量级上界。原记口径是「约 0.2s」，这里给一个数量级的余量：超过它就不是「同一件事
#: 量不准」，而是本机形态与已记口径不同，需要按事实改写文档而不是把断言放宽
_WINDOW_UPPER_BOUND_SECONDS = 2.0


def _vector(chunk_id: int) -> list[float]:
    """每个分块一根轴，COSINE 下互不干扰。

    全零向量在 COSINE 下是未定义的（分母为 0），所以至少留一个 1.0。
    """
    axis = (chunk_id - 1) % DIM
    return [1.0 if index == axis else 0.0 for index in range(DIM)]


def _row(
    chunk_id: int,
    *,
    is_active: bool,
    principals: tuple[str, ...] = _PRINCIPALS_A,
    acl_version: int = _ACL_VERSION_A,
    text: str = _TEXT_A,
) -> dict[str, Any]:
    """一整行索引记录。形状与 `prepared_row` 的必填列表逐字对应（缺列在服务端直接报错）。"""
    return {
        vs.CHUNK_PK_FIELD: chunk_id,
        "tenant_id": _TENANT,
        "kb_id": _KB,
        "document_id": _DOCUMENT,
        "version_id": _VERSION,
        "ordinal": chunk_id - 1,
        vs.TEXT_FIELD: text,
        vs.DENSE_FIELD: _vector(chunk_id),
        vs.PRINCIPALS_FIELD: list(principals),
        "is_active": is_active,
        "embedding_model": MODEL,
        "text_sha256": f"{chunk_id:064x}",
        "acl_version": acl_version,
    }


def _visibility() -> ChunkVisibility:
    """查询侧的主体集：带上两行共享的那个部门，B 才能充当正对照。"""
    return ChunkVisibility.build(
        tenant_id=_TENANT,
        principal_refs=_PRINCIPALS_SHARED,
        embedding_model=MODEL,
    )


def _seeded(client: Any) -> None:
    """两行都可见。走生产写入入口，不在用例里另拼 upsert。"""
    assert (
        vc.upsert_chunks(
            client,
            collection=COLLECTION,
            rows=[
                _row(_CHUNK_A, is_active=True),
                _row(
                    _CHUNK_B,
                    is_active=True,
                    principals=_PRINCIPALS_B,
                    acl_version=_ACL_VERSION_B,
                    text=_TEXT_B,
                ),
            ],
            dim=DIM,
        )
        == 2
    )


def _revoke(client: Any, chunk_id: int = _CHUNK_A) -> None:
    """撤销一行：整行 upsert 成不可见。

    与 `services/indexing/vectorize.py` 的 invisible upsert 同形（那边也是整行写，不是
    partial_update），因为 reused 行的向量只在索引里，partial_update 需要回读 dense。
    """
    assert (
        vc.upsert_chunks(
            client,
            collection=COLLECTION,
            rows=[_row(chunk_id, is_active=False)],
            dim=DIM,
        )
        == 1
    )


def _bounded_ids(client: Any) -> list[int]:
    """同一份查询，**只换一致性档位**。

    filter / output_fields / search_params 全部取自生产读路径的同一批构造，
    否则两侧比的就不是同一件事了——「Bounded 读到旧值」必须能归因到一致性档位，
    不能归因到「我这一支少带了一个主体条件」。
    """
    result = client.search(
        collection_name=COLLECTION,
        data=[_vector(_CHUNK_A)],
        anns_field=vs.DENSE_FIELD,
        filter=visibility_expression(_visibility()),
        limit=_LIMIT,
        output_fields=list(search.retrieval_output_fields()),
        search_params={"metric_type": "COSINE", "params": {"ef": _EF_SEARCH}},
        consistency_level="Bounded",
    )
    # 主键在 hit 顶层、叫 chunk_id、没有 id 别名（search.py 口径 2），服务端同此形状
    return [int(hit[vs.CHUNK_PK_FIELD]) for hit in result[0]]


def _bounded_until(*, client: Any, expect_present: bool) -> tuple[int, float]:
    """连读 Bounded 直到目标行的出现/消失符合预期，返回（**不符合预期的读次数**，秒）。

    秒数从调用那一刻起算，也就是「这次写要多久才对默认一致性可见」。读到上限仍不符合
    预期时不静默返回：那必须是一次失败而不是一个 0，否则「永久分叉」会被记成「窗口很短」。
    """
    started = time.monotonic()
    lagging = 0
    for _ in range(_POLL_LIMIT):
        if (_CHUNK_A in _bounded_ids(client)) is not expect_present:
            lagging += 1
        else:
            return lagging, time.monotonic() - started
    raise AssertionError(
        f"Bounded 连读 {_POLL_LIMIT} 次仍未看到 is_active={expect_present} 的期望形状："
        "这不是可见性窗口，是永久分叉或写入没落住"
    )


def _strong_ids(client: Any) -> set[int]:
    """生产读路径（`dense_candidates`），一致性档位取自 `config.CONSISTENCY_LEVEL`。"""
    outcome = search.dense_candidates(
        client,
        collection=COLLECTION,
        vector=_vector(_CHUNK_A),
        visibility=_visibility(),
        limit=_LIMIT,
        ef_search=_EF_SEARCH,
    )
    return {candidate.chunk_id for candidate in outcome.candidates}


@pytest.fixture(scope="module")
def client() -> Iterator[Any]:
    """真连服务端，用生产 `open_client` + 生产 `ensure_collection`。

    teardown 只 drop 自己建的那个集合名，不碰同实例上的其它集合（同一台机器可能有别的
    worktree 的 standalone 在用）。
    """
    session = vc.open_client(_SETTINGS)
    vc.ensure_collection(session, collection=COLLECTION, dim=DIM)
    try:
        yield session
    finally:
        vc.drop_collection(session, collection=COLLECTION)
        session.close()


@pytest.fixture(autouse=True)
def empty_collection(client: Any) -> None:
    """每个用例从空集合起步。集合是模块级的（服务端建集合要跑一次索引构建），
    不冲干净就会出现「上一个用例的残行被下一个用例召回」。"""
    client.delete(collection_name=COLLECTION, filter="chunk_id >= 0")


# --- 一致性档位：生产读路径 ----------------------------------------------------


def test_the_production_read_path_is_strong_and_the_server_accepts_it(client: Any) -> None:
    """`CONSISTENCY_LEVEL` 是 `"Strong"`，而服务端**接受**这个 kwarg 并返回生产要的形状。

    Lite 对 `consistency_level` 几乎无差别（三档都是写完立刻读到新值），所以「这个参数被
    服务端吃下去了」只在真机上可证。顺带钉住两件服务端事实：hit 的主键在顶层叫 `chunk_id`，
    以及第二道 `is_visible()` 不会把本该可见的行误判掉（`dropped == 0`）。
    """
    _seeded(client)

    assert CONSISTENCY_LEVEL == "Strong"
    outcome = search.dense_candidates(
        client,
        collection=COLLECTION,
        vector=_vector(_CHUNK_A),
        visibility=_visibility(),
        limit=_LIMIT,
        ef_search=_EF_SEARCH,
    )
    assert {candidate.chunk_id for candidate in outcome.candidates} == {_CHUNK_A, _CHUNK_B}
    assert outcome.dropped == 0
    assert outcome.raw_hits == 2


def test_a_revoked_row_is_gone_from_the_production_read_on_the_first_call(client: Any) -> None:
    """撤销后**首读**就召不回，连读五次都不复活；同一次读里另一行照常在场。

    `search.py` 口径 1 与 `vectorize.py` 口径 9（放行前重读主体集）都以此为前提：
    如果 Strong 也读得到旧快照，那么「索引已写、结算未提交」的那个窗口就不是毫秒级，
    撤销滞留的成因也要重新归因。
    """
    _seeded(client)
    assert _CHUNK_A in _strong_ids(client)

    _revoke(client)
    for _ in range(_STRONG_REPEATS):
        visible = _strong_ids(client)
        assert _CHUNK_A not in visible, "Strong 首读就应看不到已撤销的行"
        assert _CHUNK_B in visible, "正对照：另一行必须照常召回，否则召不回是检索坏了"


# --- 一致性档位：默认一致性下的陈旧窗口 ----------------------------------------


def test_a_bounded_read_serves_a_pre_revocation_snapshot_for_a_bounded_window(
    client: Any,
) -> None:
    """默认一致性（Bounded）在撤销后**会**读到旧快照，但窗口有界。

    量级只在 docstring 记，不进断言（断的是「≥1 次陈旧读」与「有界」）：见下面的实测段。

    **必须先把 Bounded 追上「A 已可见」这一步再翻撤销**，否则量到的是上一个用例留下的
    补写窗口而不是撤销窗口。这个形状在本轮首次真跑时暴露：前一个用例把 A 撤销过，
    本用例 upsert 回可见后立刻 Bounded 读，返回的是 `[2]`——A 还在旧快照里不可见。
    那既证明了窗口存在（方向相反），也说明不先对齐就会把两件事混成一个数。

    实测（2026-12-11，milvus v2.6.8，DIM=4，单行翻转 12 轮，`kb-p5-standalone-1`，
    量具是当时的临时脚本、口径与上面的 `_bounded_until` 逐字相同）：
    **撤销方向**窗口 114-287ms（中位约 193ms），期间跨过的陈旧读 37-168 次；
    **写入方向**同样有窗口且更长，218-483ms（中位约 237ms）、123-347 次陈旧读；
    同一批轮次里 **Strong 首读 24 次全部是最新值**（写 12 + 撤销 12，零违例）。

    与 CLAUDE.md 原记的「连读 21 次、约 0.2s」对照：**秒级窗口复现（约 0.2s 这条站得住），
    读次数不站得住**——每发 Bounded 读在本机约 1.3ms，读多少次跨过窗口只取决于 RPC 节奏，
    不是服务端属性。原记那个 21 与本轮的 37-347 说的不是同一件事，所以断言里不出现读次数
    下界超过 1 的数，窗口也只按数量级挡（`_WINDOW_UPPER_BOUND_SECONDS`）。
    """
    _seeded(client)
    # 对齐：先让 Bounded 追上「A 可见」。不对齐就量成上一个用例留下的补写窗口
    _, write_seconds = _bounded_until(client=client, expect_present=True)

    _revoke(client)
    stale_reads, window_seconds = _bounded_until(client=client, expect_present=False)

    assert stale_reads >= 1, "Bounded 未复现撤销后的陈旧读，CLAUDE.md 的窗口口径要按事实改写"
    assert window_seconds < _WINDOW_UPPER_BOUND_SECONDS, (
        f"窗口 {window_seconds:.3f}s 超过量级上界，本机形态与已记口径不同，按事实记录"
    )
    assert write_seconds < _WINDOW_UPPER_BOUND_SECONDS

    # 同一份数据、同一批主体条件，生产档位此刻已经看不到 A：两个档位的差别就是这次的证据
    assert _CHUNK_A not in _strong_ids(client)


# --- 放行方向：partial_update 翻列 --------------------------------------------


def test_activating_a_row_is_visible_to_the_strong_read_immediately(client: Any) -> None:
    """`activate_chunks` 的 partial_update 在服务端真生效，且放行后首读即命中。

    P3-2 记的欠账是「Milvus 服务端的 partial_update 翻列未验」。这条用例同时钉三件事：
    放行前的**归属回读 query**（`limit=len(ids)` 不自截）在服务端可用；返回的翻列数是真的
    1 而不是「请求了几行就说翻了几行」；以及 partial_update 不带 dense 时行仍可被召回
    ——如果服务端把缺失的向量列清空，这一行的距离会全错而**不报错**，
    表现为「召回得到但排序莫名」，所以这里顺带核对它排在同一根轴上。
    """
    assert (
        vc.upsert_chunks(
            client,
            collection=COLLECTION,
            rows=[_row(_CHUNK_A, is_active=False)],
            dim=DIM,
        )
        == 1
    )
    assert _strong_ids(client) == set()

    flipped = vc.activate_chunks(
        client,
        collection=COLLECTION,
        tenant_id=_TENANT,
        version_id=_VERSION,
        chunk_ids=(_CHUNK_A,),
    )
    assert flipped == 1

    outcome = search.dense_candidates(
        client,
        collection=COLLECTION,
        vector=_vector(_CHUNK_A),
        visibility=_visibility(),
        limit=_LIMIT,
        ef_search=_EF_SEARCH,
    )
    assert [candidate.chunk_id for candidate in outcome.candidates] == [_CHUNK_A]
    assert outcome.raw_hits == 1


def test_the_module_writers_read_their_own_rows_on_the_very_first_call(client: Any) -> None:
    """`vectorstore/client.py` 的读器紧跟在本模块自己的写之后，**第一发就拿到全量**。

    这条是本轮真跑炸出来的：`services/indexing/vectorize.py` 的顺序是「invisible upsert →
    删 stale → 放行」，而 `activate_chunks` 的归属回读走 `query`。默认档（Bounded）读不到
    同一把客户端刚写进去的那批行，于是放行会把刚写进去的整版报成「不在索引的这一版里」
    ——假 409，白烧 `max_attempts`。修法是把本模块每一次 `query` 都显式定成 Strong。

    两次实测都在 `kb-p5-standalone-1`（milvus v2.6.8）上，但**落点随时序漂移**：
    一轮三行一批连跑三次，默认档首读 0 / 0 / 0 行，同一时刻 Strong 首读 3 / 3 / 3 行，
    默认档追上用了 6.1 / 1.8 / 1.5ms（`upsert` 那一发 RPC 本身 3.9-16.3ms）；
    另一轮两行一批，默认档首读看到 2 行里的 1 行。所以这里**不断「默认档首读必空」**
    ——那个断言在代码完全正确时也会红，是把一次竞态写成了不变式。要钉的是另一侧：
    生产读绝不落进窗口。「默认档确实会给旧快照」这条行为证据住在
    `test_a_bounded_read_serves_a_pre_revocation_snapshot_for_a_bounded_window`，
    而「每一次 query 都传了档位」由不依赖时序的结构闸
    `tests/test_vectorstore_client.py::test_every_query_this_module_issues_names_a_consistency_level`
    钉住——Lite 三档一致，本文件的断言在 `make test` 上永远绿，两道闸缺一不可。
    """
    assert (
        vc.upsert_chunks(
            client,
            collection=COLLECTION,
            rows=[
                _row(_CHUNK_A, is_active=False),
                _row(_CHUNK_B, is_active=False, principals=_PRINCIPALS_B),
            ],
            dim=DIM,
        )
        == 2
    )

    # 三个读器各跑一次，中间不睡不轮询：它们喂的都是紧接着的那一发写
    assert sorted(
        row.chunk_id
        for row in vc.read_indexed_rows(
            client, collection=COLLECTION, tenant_id=_TENANT, version_id=_VERSION
        )
    ) == [_CHUNK_A, _CHUNK_B]
    assert vc.count_chunks(client, collection=COLLECTION, tenant_id=_TENANT) == 2, (
        "交叉计数与窄读不同档，对账就会自相矛盾"
    )

    # 假 409 的那一发：归属回读漏行 → 「待放行的分块有 N 个不在索引的这一版里」
    assert (
        vc.activate_chunks(
            client,
            collection=COLLECTION,
            tenant_id=_TENANT,
            version_id=_VERSION,
            chunk_ids=[_CHUNK_A, _CHUNK_B],
        )
        == 2
    )
    flipped = vc.read_indexed_acl_principal_states(
        client, collection=COLLECTION, tenant_id=_TENANT, document_id=_DOCUMENT
    )
    assert sorted(row.chunk_id for row in flipped) == [_CHUNK_A, _CHUNK_B]
    assert all(row.is_active for row in flipped), "翻了列但回读仍是旧旗标：档位没生效"


# --- 布局与分词：服务端才验得到的部分 ------------------------------------------


def test_a_freshly_created_collection_reports_no_drift_on_the_server(client: Any) -> None:
    """声明的 schema 与索引计划在 2.6.8 上建得出、也描述得回来。

    `ensure_collection` 内部已经跑过 `schema_drift_issues`（不一致会直接抛），所以这里的
    显式断言是为了让「零漂移」成为一条独立可读的证据，并且把**第二次** `ensure` 走到的
    「已存在 → 重新校验 → 返回 False」那条分支也在真机上跑一遍（Lite 与服务端对
    describe_collection 的回显并不完全一致，`index_drift_issues` 依赖 `describe_index`）。
    """
    assert vc.schema_drift_issues(client, COLLECTION, dim=DIM) == ()
    assert vc.index_drift_issues(client, COLLECTION) == ()
    assert vc.ensure_collection(client, collection=COLLECTION, dim=DIM) is False


def test_the_chinese_bm25_path_works_on_the_server(client: Any) -> None:
    """稀疏一路在服务端能按中文分词召回。

    `analyzer_params()` 的细粒度 jieba 对象在 2.5.x 上被拒（建集合就报错），在 2.6.8 上
    接受——这条把「接受」再往前推一格：不只是建得出，而是切完词真能按 `text` 召回，
    且召回的正是含该词的那一行（两行都含「总经理审批」，用「额度」区分 A）。
    """
    _seeded(client)

    outcome = search.sparse_candidates(
        client,
        collection=COLLECTION,
        text="差旅额度标准",
        visibility=_visibility(),
        limit=_LIMIT,
    )
    assert {candidate.chunk_id for candidate in outcome.candidates} == {_CHUNK_A}
    assert outcome.dropped == 0


__all__: list[str] = []
