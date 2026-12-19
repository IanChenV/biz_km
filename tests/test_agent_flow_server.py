r"""agent 链与固定管线在**四样前置全真**的栈上对跑一次（默认 skip）。

量具是真 MySQL 8.4 + 真 RustFS + 真 Milvus standalone + 真百炼（决策环与生成共用同一条公网通路）。
跑法（前置：`make up-local-stack` 起的隔离栈六件 healthy，**新卷要先 `alembic upgrade head`**；
MySQL/S3 口令是一次性生成的临时值，只进进程环境，本文件从不读 `.env`）::

    set -a; . /tmp/<前缀>.env; set +a
    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=13348 \
        S3_ENDPOINT=127.0.0.1:19040 MILVUS_URI=http://127.0.0.1:19540 \
        uv run pytest tests/test_agent_flow_server.py -q --no-cov -rs -s

**三份档各证什么**（本文件一条都不重抄另外两档已钉的判据）：
`tests/test_api_agent.py` 证**端点形状**（帧序、`done` 键集、历史不进图、四道身份闸、
审计只随答案同批），全在替身上游 + SQLite 上；`tests/test_api_agent_mysql.py` 把**库换成真
InnoDB**（跨连接的提交与回滚、`detail` 的嵌套 JSON 列、`actor_id` 的外键），向量与生成仍是替身。
本文件只量四样前置齐了才拿得到的六件事：

1. **两条链在同一时刻、同一身份、同一问句上真的分岔了**。判据不是「引用数不同」——那是会撞上的
   偶然，恰恰是 `api/chat.py:_generate` 的 docstring 点名的那种假读数（症状写成「agent 档的引用数
   与固定管线一模一样」）。承重的是两处**结构性**不同形：固定档 ≥1 枚 delta 而 agent 档帧序**恰好**
   `meta → done`；agent 档有工具账而**固定档在同一张表上零行**。
2. **agent 档的引用只能来自它自己发过的工具调用**：引用非空 ⇒ 该请求至少一行 `kb_search` 轨迹。
   这一格在替身级问不出来——那里剧本是喂进去的，模型没有「自己决定查不查」这件事。
3. **引用回读得到真服务端索引里的活行**（规矩 13 的显式 `Strong` 第一次走 agent 通路，且这里的
   行是真 standalone 上的 ARRAY 过滤结果，不是 Lite）。
4. **真模型自己填的参数照样过脱敏闸**：每一条 `detail["arguments"]` 的串值要么短 ASCII、要么已遮成
   `<masked:N chars>`；问句原文不进审计表。替身级那一档的参数是我手写的，所以它证的是「脱敏函数
   怎么算」，这一格证的是「闸打在轨迹构造点，与谁填的参数无关」。
5. **局外人经模型驱动的工具环仍然拿不到来源**：拒答归因、两行照落账、引用零条——权限只住一处
   （CLAUDE.md 规矩 2）在一条**由模型决定查什么**的通路上取读数。
6. **两条链共用同一处提交点与同一批序号**：同一会话里固定档接 agent 档，序号仍是 0..3、会话仍一行。
   替身级那一格是 AST 数 commit 调用点（`tests/test_app.py::_COMMIT_QUOTA`），证的是「只有一处」；
   这一格证「那一处对两条链都真的落住了」。

**对比读数**（验收要的那一格）在第 1 格末尾 `sp.report` 交回：引用数 / 降级码 / 墙钟 / tokens。
它们**一律不进断言**——两档谁比谁好是这批读数的结论而不是前提，而秒数与 token 数在本仓永远只是
读数（`CLAUDE.md` 规矩 24 与 18）。这一格的意义是「有了一组可比的数」，不是「agent 更好」。

一条**量具自身的限制**继承自 `test_api_chat_server.py`：`TestClient` 的传输层在 portal 跑完后一次性
交整个响应体，所以逐行读回来的墙钟不是首字延迟。本文件只报整段耗时，**不主张任何 TTFB**。
agent 档连 delta 都没有，TTFB 在那一档压根不是一个可观测量。

它**不主张**的东西，逐条是范围而不是遗漏：答案对不对（只断结构可对账）；模型这一发到底发没发工具
调用（发没发、发几条、发哪几种都是**读数**，本文件的断言对「零条」也成立）；并发与断流（用户裁决
整族排除）；HITL、断点续跑、checkpointer——`compile(checkpointer=None)` 是定案 6，本档既不引入
也不测它；`agent_total_budget_seconds` 与真网关延迟的交叠（要量的是「超时先于总预算触发」，那是
路线图任务 3 的验收，不是这里）；撤销可见性等价（规矩 13）。
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import String, cast, func, select, text
from sqlalchemy.orm import Session, sessionmaker

import factories as f
import mainline_stack_support as sp
from kb.api.chat import CHAT_MODE_AGENT, CHAT_MODE_FIXED, ChatMode
from kb.api.identity import TENANT_HEADER, USER_HEADER
from kb.db.models import AuditLog, Chunk, Document, QaMessage, QaSession
from kb.db.models.enums import MessageRole, VersionStatus
from kb.main import create_app
from kb.processes import worker
from kb.services.agent.ledger import AUDIT_ACTION, AUDIT_TARGET_TYPE
from kb.services.agent.reflow import UNKNOWN_TOOL_NAME, trace_name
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
        "agent 与固定管线对跑需 RUN_INTEGRATION=1 + 真 MySQL / RustFS / Milvus standalone + "
        "真百炼生成与决策（`make up-local-stack` 起的隔离栈），四样前置由 server_gate 点名"
    ),
)

#: 本文件自己的两个租户与自己的集合。不与 `sp.SLUGS`、也不与 `test_api_chat_server.py` 那对共用：
#: teardown 按租户删行、按集合名 drop，共用就会把对方的世界带走（`sp.wipe` 的 docstring 同款理由）。
#: 集合名进 `AGENT` 的 Settings 拷贝而不是只在本文件拼查询——工具、检索、对账读的是同一个值，
#: 分两处就会有一个读别人集合而行数恰好也对上的假绿。
_SLUGS = ("l1agentflow-author", "l1agentflow-odd")
_COLLECTION = "l1agentflow_main"
_URL = "/v1/chat/stream"

#: 与 `test_api_chat_server.py` 同一个可用档位名（探针读数在 `.claude/rules/model-access.md`）。
#: 写死而不读 `sp.CHAIN.llm_model`：后者是生产默认值，会随账号问题漂；本文件要钉的是「这一发用的
#: 是谁」，跟着默认值漂就会把账号问题读成链路问题。
_MODEL = "qwen3.8-flash"
AGENT = sp.CHAIN.model_copy(update={"llm_model": _MODEL, "milvus_collection": _COLLECTION})

#: 同问句是对跑的前提而不是巧合：答案唯一落在样本正文的「审批流程」一节，两条链拿到的语料完全一样，
#: 差额才可归因到链路。字面量与 `test_api_chat_server.py` 的第一问逐字相同，**但不 import 它**——
#: 那一份的问句与它的 `World`、它的替身无关的真库夹具同生命周期，跨 `*_server.py` 借常量会把两个
#: 门控的模块绑成一条依赖。真相源是样本正文那一节，不是对面那份测试。
_QUESTION = "单笔超过两千元的报销需要谁审批？"
#: 混档续聊的第二问（同会话、换链路），落在「打款时间」一节。
_FOLLOWUP = "报销款是每周几集中打款？"

#: 两条零证据分支（`RefusalReason.NO_RELEVANT_SOURCES` / `TOOL_QUERIES_UNRESOLVED` 的 value）。
#: 抄字面量而不 import 枚举：抄错会让断言恒假、当场红；import 之后枚举改名会让这一格**静默变绿**
#: （同 `test_api_chat_server.py` 那两枚历史码的处置）。
_REFUSALS = ("no_relevant_sources", "tool_queries_unresolved")

#: 生产注册表里的三枚工具名（`assembly.py` 那三个构造点）。名字是模块私有的 `_TOOL_NAME`
#: （不在任何 `__all__` 里），所以这里只能抄字面量：抄错 = 恒假 = 当场红。
#: `UNKNOWN_TOOL_NAME` 是公开名，**import 而不是抄**——它是闸自己的产物，拼错会让「模型编了一个
#: 不存在的工具名」这一格读成违规而不是读数。
#: 检索那一枚单独命名：第 2 格判的是「引用 ⇒ 发过检索」，那一条要指名工具而不是取元组的首位
#: （首位换个顺序就会让那条断言默默换成另一件事）。
_KB_SEARCH = "kb_search"
_TOOL_NAMES = (_KB_SEARCH, "expense_report", "order_lookup")

#: `summarize_arguments` 的逐字放行域（ASCII 字母数字下划线连字符，上限 32）。这里重抄一份是
#: 刻意的：本格要断的是「库里的值落在放行域内**或**已被遮」，引用被测模块的私有常量就等于让
#: 判据跟着实现一起漂（改宽放行域时用例应红，而不是继续绿）。
_SAFE_VALUE = re.compile(r"[A-Za-z0-9_-]{1,32}")
_MASK = re.compile(r"<masked:\d+ chars>")


@dataclass(frozen=True)
class World:
    """一条真导入链留下的坐标。整模块共用——真上传 + 五跳 drain 很贵。"""

    tenant_id: int
    kb_id: int
    author_id: int
    outsider_id: int
    document_id: int
    version_id: int
    chunk_ids: tuple[int, ...]
    indexed_chunk_ids: frozenset[int]


@dataclass(frozen=True)
class Run:
    """一发问答的原始读数（判据留在用例，夹具只取数）。"""

    tier: str
    status_code: int
    request_id: str
    session_id: int
    names: tuple[str, ...]
    done: dict[str, Any]
    seconds: float


@dataclass(frozen=True)
class Pair:
    """同问句、同身份、两条链路的两发。"""

    fixed: Run
    agent: Run
    agent_traces: tuple[dict[str, Any], ...]
    fixed_traces: tuple[dict[str, Any], ...]


# --- 夹具：真装配根，上游缝一处都不注入 ----------------------------------------


@pytest.fixture(scope="module")
def conns() -> Iterator[worker.Connections]:
    with worker.open_connections(AGENT, ObjectStoreConfig.from_settings(AGENT)) as opened:
        yield opened


@pytest.fixture(scope="module")
def index(conns: worker.Connections) -> Iterator[Any]:
    vc.ensure_collection(conns.index_client, collection=_COLLECTION, dim=sp.SPEC.dim)
    try:
        yield conns.index_client
    finally:
        vc.drop_collection(conns.index_client, collection=_COLLECTION)


@pytest.fixture(scope="module")
def store(conns: worker.Connections) -> tuple[Any, str]:
    ensure_bucket(conns.store_client, bucket=conns.store_bucket)
    return conns.store_client, conns.store_bucket


@pytest.fixture(scope="module")
def http(conns: worker.Connections) -> Iterator[TestClient]:
    """真应用：`make_chat` 与 `make_decision_client` 都在请求期现造真客户端。"""
    factory = conns.session_factory
    assert isinstance(factory, sessionmaker)
    with TestClient(create_app(AGENT, session_factory=factory)) as client:
        yield client


@pytest.fixture(scope="module")
def world(
    conns: worker.Connections, index: Any, store: tuple[Any, str], http: TestClient
) -> Iterator[World]:
    """真字节 → 真五跳 → READY，整模块复用。

    **必须是生成器夹具**（步 O 首跑炸的那条）：写成 `return` + `try/finally` 会在建立当刻就把自己的
    租户删掉，症状不是夹具报错，而是每条用例 403「用户不存在或不属于当前租户」。
    """
    sp.wipe(conns, sp.SLUGS + _SLUGS)
    with conns.session_factory() as scope:
        tenant = f.make_tenant(scope, _SLUGS[0])
        kb = f.make_kb(scope, tenant, slug="handbook")
        dept = f.make_department(scope, tenant, "平台部")
        other = f.make_department(scope, tenant, "无关部门")
        author = f.make_user(scope, tenant, "l1agentflow-author", primary_dept_id=dept.id)
        outsider = f.make_user(scope, tenant, "l1agentflow-outsider", primary_dept_id=other.id)
        scope.commit()

        response = sp.upload(
            http,
            tenant_id=tenant.id,
            user_id=author.id,
            kb_id=kb.id,
            file_name="差旅报销制度.md",
            payload=sp.MAIN_MD.encode("utf-8"),
            mime="text/markdown",
        )
        assert response.status_code == 200, response.text
        body = response.json()["data"]
        version_id = int(body["version_id"])
        document_id = int(body["document_id"])

        handlers = worker.build_handlers(
            AGENT, client=index, store=store[0], bucket=store[1], sinks=worker.build_sinks()
        )

        def observe(result: JobRunResult, elapsed: float) -> None:
            assert result.succeeded, f"{result.kind.value} 没跑成：{result.error!r}"

        sp.drain(scope, handlers, worker_id="l1agentflow", observe=observe)
        assert sp.status_of(scope, version_id)[0] == VersionStatus.READY.value
        rows = sp.index_rows(
            conns.index_client,
            tenant_id=int(tenant.id),
            document_id=document_id,
            collection=_COLLECTION,
        )
        assert rows, "索引侧零行：后面的两条链都没有可引的块"
        live = frozenset(
            int(str(row["chunk_id"])) for row in rows if bool(row.get("is_active", True))
        )
        assert live, f"索引有 {len(rows)} 行而无一活行，形状是 {rows[:1]}"
        sp.report(
            f"链路就位：文档 {document_id} 版本 {version_id}，索引侧 {len(rows)} 行"
            f"（活 {len(live)} 行），chunk 表 {len(sp.chunk_ids(scope, version_id))} 行，"
            f"集合 `{_COLLECTION}`，档位 llm_model={_MODEL}"
        )

        yield World(
            tenant_id=int(tenant.id),
            kb_id=int(kb.id),
            author_id=int(author.id),
            outsider_id=int(outsider.id),
            document_id=document_id,
            version_id=version_id,
            chunk_ids=tuple(sp.chunk_ids(scope, version_id)),
            indexed_chunk_ids=live,
        )
    sp.wipe(conns, _SLUGS)


#: 真 InnoDB 上别把挂死等成红话不明的死用例（同 `test_api_chat_server.py` 那一份夹具）。
_LOCK_WAIT = text("set session innodb_lock_wait_timeout = 3")


@pytest.fixture
def session(conns: worker.Connections) -> Iterator[Session]:
    with conns.session_factory() as opened:
        opened.execute(_LOCK_WAIT)
        yield opened


# --- 读件 ---------------------------------------------------------------------


def _headers(world: World, user_id: int) -> dict[str, str]:
    return {TENANT_HEADER: str(world.tenant_id), USER_HEADER: str(user_id)}


def _parse_frames(lines: Sequence[str]) -> list[tuple[str, dict[str, Any]]]:
    """把逐行读回来的 SSE 拆成 (帧名, data)。哑解析器，判据不在这里。"""
    frames: list[tuple[str, dict[str, Any]]] = []
    name = ""
    payload = ""
    for line in lines:
        if not line.strip():
            if name and payload:
                frames.append((name, dict(json.loads(payload))))
            name = ""
            payload = ""
            continue
        if line.startswith("event: "):
            name = line[len("event: ") :]
        elif line.startswith("data: "):
            payload = line[len("data: ") :]
    if name and payload:
        frames.append((name, dict(json.loads(payload))))
    return frames


def _ask(
    http: TestClient,
    world: World,
    user_id: int,
    question: str,
    tier: ChatMode,
    *,
    session_id: int | None = None,
) -> Run:
    """真打一发问答，`tier` 换链路（`mode` 是逐请求字段，不是进程开关）。"""
    body: dict[str, Any] = {"question": question, "mode": tier}
    if session_id is not None:
        body["session_id"] = session_id
    lines: list[str] = []
    started = time.perf_counter()
    with http.stream("POST", _URL, headers=_headers(world, user_id), json=body) as response:
        status = response.status_code
        request_id = str(response.headers.get("x-request-id") or "")
        for line in response.iter_lines():
            lines.append(line)
        seconds = time.perf_counter() - started
    frames = _parse_frames(lines)
    names = tuple(name for name, _ in frames)
    # 200 在这里断而不是在每条用例里断：非 200 时 `meta` / `done` 两帧都不存在，
    # `_frame_of` 的红话会是「帧 `meta` 应恰好一条，实得 0」——那把人指向帧契约而不是那一发失败。
    # 失败响**也**带 `x-request-id`（`main.py` 的中间件对所有响应都写），所以它不能当失败判据。
    assert status == 200, f"{tier} 档回了 {status}，帧表 {names}，尾三行 {lines[-3:]}"
    assert request_id, "响应没带 x-request-id——审计行的归属键就没了"
    meta = _frame_of(frames, "meta")
    done = _frame_of(frames, "done")
    return Run(
        tier,
        status,
        request_id,
        int(meta["session_id"]),
        names,
        dict(done),
        seconds,
    )


def _frame_of(frames: Sequence[tuple[str, dict[str, Any]]], name: str) -> dict[str, Any]:
    hits = [data for event, data in frames if event == name]
    assert len(hits) == 1, f"帧 `{name}` 应恰好一条，实得 {len(hits)}"
    return hits[0]


def _traces(conns: worker.Connections, world: World, request_id: str) -> tuple[dict[str, Any], ...]:
    """按 `(租户, 请求)` 取审计行的**窄读**（只点名列，不加载实体；规矩 11 的正面写法）。

    `detail` 走 ORM 的 `JSON` 列，所以回来就是 Python 对象——本文件要的是 `step` / `arguments`
    这些键，不是「库里那一列怎么存」（后者已由 `test_api_agent_mysql.py` 在真库上量过）。
    """
    with conns.session_factory() as scope:
        rows = scope.execute(
            select(
                AuditLog.id,
                AuditLog.action,
                AuditLog.target_type,
                AuditLog.target_id,
                AuditLog.detail,
            )
            .where(AuditLog.tenant_id == world.tenant_id, AuditLog.request_id == request_id)
            .order_by(AuditLog.id)
        ).all()
    return tuple(
        {
            "id": int(row[0]),
            "action": str(row[1]),
            "target_type": str(row[2]),
            "target_id": str(row[3]),
            "detail": dict(row[4]),
        }
        for row in rows
    )


@pytest.fixture(scope="module")
def pair(http: TestClient, conns: worker.Connections, world: World) -> Pair:
    """同问句、同身份、两条链路各一发（都是新会话），外加两发的工具账。

    次序是固定的：**先固定档再 agent 档**。两发都是新会话，所以没有历史交叠；把 agent 排后面只是
    让「同一批行都在库里」这条对账读起来顺。
    """
    fixed = _ask(http, world, world.author_id, _QUESTION, CHAT_MODE_FIXED)
    agent = _ask(http, world, world.author_id, _QUESTION, CHAT_MODE_AGENT)
    return Pair(
        fixed=fixed,
        agent=agent,
        agent_traces=_traces(conns, world, agent.request_id),
        fixed_traces=_traces(conns, world, fixed.request_id),
    )


def _codes(run: Run) -> list[str]:
    return [str(code) for code in run.done["degraded_codes"]]


def _verbatim_arguments(rows: Sequence[dict[str, Any]]) -> int:
    """轨迹里**逐字**进表的参数串枚数（其余都该是 `<masked:…>`）。只是读数，给 report 用。"""
    return sum(
        1
        for row in rows
        for value in row["detail"]["arguments"].values()
        if isinstance(value, str) and _SAFE_VALUE.fullmatch(value)
    )


# --- 1 分岔：帧形不同 + 工具账只属于 agent 档，外加那组对比读数 ----------------


def test_the_two_chains_branch_in_shape_not_in_numbers(pair: Pair) -> None:
    """两条链在同一时刻、同一身份、同一问句上**结构性**不同形。

    为什么不敢拿「引用数不同」当分岔证据：两档的引用都来自同一批真索引行，撞成同一个数是可能的；
    而 `api/chat.py:_generate` 的 docstring 点名的假读数恰好长成那样——一次装配错误（说 agent 而
    跑的是固定管线）在数字上看不出来。承重的两件事：

    - **帧序**：固定档 ≥1 枚 delta，agent 档**恰好** `meta → done`（零 delta、零 error）。
    - **工具账**：agent 档的请求在 `audit_log` 里有行（若它真发了调用），固定档的请求**零行**。
      审计写点在 `services/agent/nodes.py`，不在请求中间件——固定档那一发若也写出行，说明有人把
      轨迹记账挪到了链路外，那「谁调了工具」这张表就说假话。

    两档的对外键集仍必须**同一份**（`{role, ordinal}` 之外的列名一字不差），否则界面按固定档写的
    解析在 agent 档上炸，而固定档全绿。
    """
    fixed, agent = pair.fixed, pair.agent

    assert fixed.names[0] == "meta" and fixed.names[-1] == "done", fixed.names
    assert fixed.names.count("delta") >= 1, f"固定档没发 delta：{fixed.names}"
    assert "error" not in fixed.names, fixed.names
    assert agent.names == ("meta", "done"), (
        f"agent 档的帧序不是 meta → done：{agent.names}——要么接线动了，要么中间出了 error 帧"
    )

    assert pair.fixed_traces == (), (
        f"固定管线写出了 {len(pair.fixed_traces)} 行工具账：审计写点漏到了链路外"
    )
    assert {row["action"] for row in pair.agent_traces} <= {AUDIT_ACTION}
    assert {row["target_type"] for row in pair.agent_traces} <= {AUDIT_TARGET_TYPE}

    assert fixed.session_id != agent.session_id, "两发共用了会话，后面的对比就不是两条链"
    assert fixed.done["ordinal"] == 1 and agent.done["ordinal"] == 1
    assert set(fixed.done) == set(agent.done), "两条链对外的列集漂了"
    for run in (fixed, agent):
        assert run.done["requested_model"] == _MODEL, run.done
        assert run.done["model"] in (None, _MODEL), f"真链路上换档了：{run.done['model']}"

    sp.report(
        "对比读数（同问句、同身份、两条链，整模块只烧这两发）：",
        f"  固定管线：引用 {len(fixed.done['citations'])} 条，降级码 {_codes(fixed)}，"
        f"拒答 {fixed.done['refusal_reason']}，tokens {fixed.done['tokens_input']}/"
        f"{fixed.done['tokens_output']}，墙钟 {fixed.seconds * 1000:.0f}ms，"
        f"正文 {len(str(fixed.done['content']))} 字符",
        f"  agent 环：引用 {len(agent.done['citations'])} 条，降级码 {_codes(agent)}，"
        f"拒答 {agent.done['refusal_reason']}，tokens {agent.done['tokens_input']}/"
        f"{agent.done['tokens_output']}，墙钟 {agent.seconds * 1000:.0f}ms，"
        f"正文 {len(str(agent.done['content']))} 字符，工具账 {len(pair.agent_traces)} 行",
        "  两行墙钟**不是 TTFB**（见模块 docstring 的量具限制），也不是契约，只是这一通的读数",
    )


# --- 2 引用只可能来自 agent 自己发过的工具调用 --------------------------------


def test_agent_citations_exist_only_where_the_agent_itself_searched(
    world: World, pair: Pair
) -> None:
    """引用与工具账的**单向**蕴含在真栈上成立：有引用 ⇒ 该请求发过 `kb_search`。

    这一格是本文件唯一一处「替身级问不出来」的分岔证据：那里的剧本是我写死的，模型没有「自己决定
    查不查」这件事，所以「引用来自工具而不是来自固定管线」在替身级是构造出来的而非量出来的。

    方向是刻意的：**不反推**。发了调用而引用为零是合法读数（召回为空、或事实段被
    `agent_facts_max_chars` 折掉），把它写成双向蕴含就会让「模型查了但没查到」这一格永远红，
    而那一格恰恰要进台账。两档引用数的差额在这里 report，不在这里判优劣。
    """
    agent = pair.agent
    cited = [int(str(item["chunk_id"])) for item in agent.done["citations"]]
    searched = [row for row in pair.agent_traces if row["target_id"] == _KB_SEARCH]

    assert not cited or searched, (
        f"agent 档报了 {len(cited)} 条引用却一行 `kb_search` 都没发——那些来源不是它自己查到的"
    )
    if not agent.done["citations"]:
        assert agent.done["refusal_reason"] in _REFUSALS, (
            f"零引用却没有零证据的归因：{agent.done['refusal_reason']}"
        )

    numbers = [int(item["number"]) for item in agent.done["citations"]]
    assert numbers == list(range(1, len(numbers) + 1)), f"角标断档：{numbers}"
    assert len(set(cited)) == len(cited), "同一块被引了两次——合并那一步（`merge_citations`）没生效"

    sp.report(
        f"agent 引用 {len(cited)} 条 / 固定管线引用 {len(pair.fixed.done['citations'])} 条；"
        f"agent 的 `kb_search` 轨迹 {len(searched)} 行，全部工具轨迹 {len(pair.agent_traces)} 行；"
        f"本版本在 MySQL 侧共 {len(world.chunk_ids)} 块可引"
    )


# --- 3 每枚引用都回读得到真服务端的活行 ----------------------------------------


def test_every_agent_citation_traces_back_to_a_live_row_on_the_real_server(
    session: Session, world: World, pair: Pair
) -> None:
    """引用逐枚对上 MySQL 的 `chunk` 行**与**真 standalone 上的活行（显式 `Strong`）。

    两侧都要，且不能互相顶替：只回 MySQL 证不了「检索真的从那批索引行里取到的」（模型可以把坐标
    编得和库里一样），只回索引证不了「引用里的块序与标题是 MySQL 那一列」。
    Lite 上量不到这件事的第二层理由在 `rules/vectorstore.md`：服务端的 ARRAY 过滤与 `is_active`
    行为差是这条通路自己的，替身级全绿不覆盖它。

    零引用时这一格**空转而不自证**——所以末尾把「查了几行」的读数报出来，让跑的人看得见它是
    「没东西可对」还是「全对上了」。
    """
    citations = [dict(item) for item in pair.agent.done["citations"]]
    ordinal_by_chunk = dict(
        session.execute(
            select(Chunk.id, Chunk.ordinal).where(Chunk.version_id == world.version_id)
        ).all()
    )
    assert ordinal_by_chunk, "chunk 表零行"
    title = str(
        session.execute(select(Document.title).where(Document.id == world.document_id)).scalar_one()
    )

    for item in citations:
        chunk_id = int(str(item["chunk_id"]))
        assert chunk_id in world.indexed_chunk_ids, f"引用指向不在索引活行里的块：{chunk_id}"
        assert chunk_id in ordinal_by_chunk, f"引用指向不属于本版本的块：{chunk_id}"
        assert int(item["ordinal"]) == int(ordinal_by_chunk[chunk_id])
        assert (int(item["document_id"]), int(item["version_id"])) == (
            world.document_id,
            world.version_id,
        )
        assert item["title"] == title, f"引用标题不是 MySQL 那一列：{item['title']!r}"

    sp.report(
        f"agent 引用 {len(citations)} 枚，全部落在真库 chunk 行与 standalone 的"
        f" {len(world.indexed_chunk_ids)} 枚活行交集里；标题 `{title}`；"
        f"本次工具账 {len(pair.agent_traces)} 行"
    )


# --- 4 真模型填的参数照样过闸 --------------------------------------------------


def test_the_tool_names_and_arguments_a_real_model_chose_are_legal(pair: Pair) -> None:
    """轨迹的步序、工具名、脱敏三样在真网关上各取一次读数。

    三件事各自挡一种坏法，都是**结构**判定（不看答案文本）：

    - `detail["step"]` 必须是从 1 起连号：`created_at` 只有秒精度（`services/agent/ledger.py` 那条
      落库事实），所以这一步序是「谁先谁后」的唯一依据。真网关上一次问答串行跑两条调用落在同一秒
      是常态，替身级那条断言在这里才第一次有代价。
    - `target_id` 只能是注册表里那三枚或闸自己的 `UNKNOWN_TOOL_NAME`，且 `trace_name` 对它**恒等**
      ——即它进表前已经过那唯一一份「什么算合法工具名」的判据。模型编名字会落 `<unknown>`，那是
      读数不是违规，所以这里放它过并在 report 里点名。
    - 参数串值要么在逐字放行域内、要么已遮成 `<masked:N chars>`。替身级那一档的参数是我手写的，
      量的是脱敏函数；这里量的是**闸的位置**：打在轨迹构造点，与谁填的参数无关。
    """
    rows = pair.agent_traces
    steps = [int(str(row["detail"].get("step", -1))) for row in rows]
    assert steps == list(range(1, len(steps) + 1)), f"步序不连号：{steps}"

    names = [row["target_id"] for row in rows]
    assert set(names) <= {*_TOOL_NAMES, UNKNOWN_TOOL_NAME}, f"表里出现了没注册的工具名：{names}"
    assert [trace_name(name) for name in names] == names, "`target_id` 不过 `trace_name` 那枚闸"
    if UNKNOWN_TOOL_NAME in names:
        sp.report(f"模型发了 {names.count(UNKNOWN_TOOL_NAME)} 条编造的工具名（闸按声明挡住了）")

    for row in rows:
        detail = row["detail"]
        assert isinstance(detail.get("ok"), bool), f"轨迹没带回执行结果：{sorted(detail)}"
        arguments = detail["arguments"]
        assert isinstance(arguments, dict), f"参数字段不是映射：{arguments!r}"
        for value in arguments.values():
            if isinstance(value, str):
                assert _SAFE_VALUE.fullmatch(value) or _MASK.fullmatch(value), (
                    f"未脱敏也超出放行域的参数值进了审计表：{value!r}"
                )
        assert _QUESTION not in json.dumps(detail, ensure_ascii=False), "用户问句原文漏进了审计表"
    # 归属键分得开：两发的账各查各的。若固定档那一发也带上了 agent 档的 request_id（或反过来），
    # 上面第 1 格那句「固定档零行」就会被这里读成同一件事的两个名字。
    assert pair.agent.request_id != pair.fixed.request_id

    sp.report(
        f"真模型这一次发了 {len(rows)} 条工具调用：{names}；"
        f"参数逐字放行的有 {_verbatim_arguments(rows)} 枚，其余遮成 `<masked:…>`"
    )


# --- 5 局外人经模型驱动的工具环仍然拿不到来源 ----------------------------------


def test_an_outsider_running_the_tool_loop_still_gets_no_evidence(
    http: TestClient, conns: worker.Connections, session: Session, world: World
) -> None:
    """权限只住一处，这件事在**由模型决定查什么**的通路上取读数。

    agent 档多了一条模型可控的检索入口，因此「越权」在这一档有两种坏法：工具绕过 ACL 拿到行，
    或拿到了行却让答案说得像拿到了。这一格判的是前者，判据是结构：引用零条 + 零证据归因 +
    **库里那两行照落**（规矩 10：拒答也要在账上可查，否则「没答上来」与「压根没请求」同形）。

    工具账**不做断言**：局外人这一发模型发没发调用、发了几条都是读数；发了而召回为空恰好是
    ACL 生效的形状，没发也是拒答的形状，两者都不该红。
    """
    run = _ask(http, world, world.outsider_id, _QUESTION, CHAT_MODE_AGENT)
    assert run.names == ("meta", "done"), run.names
    done = run.done
    assert done["citations"] == [], f"局外人拿到了来源：{done['citations']}"
    assert done["refusal_reason"] in _REFUSALS, done
    assert done["is_degraded"] is True, "拒答本身就是降级口径，没标就是响应自相矛盾"

    rows = session.execute(
        select(QaMessage.ordinal, cast(QaMessage.role, String()), QaMessage.content)
        .where(QaMessage.session_id == run.session_id)
        .order_by(QaMessage.ordinal)
    ).all()
    assert [int(row[0]) for row in rows] == [0, 1], f"拒答没落两行：{rows}"
    assert [str(row[1]) for row in rows] == [
        MessageRole.USER.value,
        MessageRole.ASSISTANT.value,
    ], rows
    assert str(rows[0][2]) == _QUESTION and str(rows[1][2]), "拒答话术没落进答案行"

    traces = _traces(conns, world, run.request_id)
    sp.report(
        f"局外人 agent 档拒答 `{done['refusal_reason']}`，降级码 {_codes(run)}，"
        f"工具账 {len(traces)} 行（发了而召回为空与压根没发都落在这里，都不是红）"
    )


# --- 6 混档续聊：一处提交点、普通序号、会话仍一行 ------------------------------


def test_a_mixed_tier_session_keeps_one_booking_point_and_ordinary_ordinals(
    http: TestClient, conns: worker.Connections, session: Session, world: World, pair: Pair
) -> None:
    """同一会话里固定档接 agent 档：序号 0..3、会话一行、两档共用那一处提交点。

    替身级证的是「只有一处 commit」（`tests/test_app.py::_COMMIT_QUOTA` 按 AST 数），这一格证的是
    「那一处对两条链都真的落住了」。写歪的形状不是报错而是**半截账**：为 agent 另开一处提交点，
    或者 agent 档绕过 `_settle_turn` 直接落答案——两种都会让续聊的 `next_ordinal` 与界面读端错序，
    而 `done` 帧自己看着完全正常。

    第二问走 agent 档排在固定档那一轮**之后**：`api/chat.py` 记的两处差异之一正是「agent 档不消费
    历史」，所以这一格的读数同时说明「历史进了不进图」与「账落哪一事务」是两件独立的事——序号照走，
    历史照缺席（缺席的读数由 `degraded_codes` 里没有历史码侧面印证，只 report 不判，因为 agent 档
    压根不读那一列）。
    """
    session_id = pair.fixed.session_id
    run = _ask(http, world, world.author_id, _FOLLOWUP, CHAT_MODE_AGENT, session_id=session_id)
    assert run.session_id == session_id, "续聊换了会话"
    assert run.done["ordinal"] == 3, f"混档之后答案序号应是 3，实得 {run.done['ordinal']}"

    rows = session.execute(
        select(QaMessage.ordinal, cast(QaMessage.role, String()))
        .where(QaMessage.session_id == session_id)
        .order_by(QaMessage.ordinal)
    ).all()
    assert [int(row[0]) for row in rows] == [0, 1, 2, 3], rows
    assert [str(row[1]) for row in rows] == [
        MessageRole.USER.value,
        MessageRole.ASSISTANT.value,
        MessageRole.USER.value,
        MessageRole.ASSISTANT.value,
    ], rows

    booked = session.execute(
        select(func.count()).select_from(QaSession).where(QaSession.id == session_id)
    ).scalar_one()
    assert int(booked) == 1, f"混档续聊写出了 {booked} 行会话"

    traces = _traces(conns, world, run.request_id)
    sp.report(
        f"混档就位：会话 {session_id} 四行序号 0..3，第二问走 agent 档"
        f"（工具账 {len(traces)} 行，引用 {len(run.done['citations'])} 条，"
        f"降级码 {_codes(run)}，墙钟 {run.seconds * 1000:.0f}ms）"
    )
