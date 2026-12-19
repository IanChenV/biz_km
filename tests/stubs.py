"""跨用例共享的测试替身与世界构造器。

放在独立模块（而不是从某个 `test_*.py` 里 import）有两个理由：

1. **`IndexStub` 编码的是索引的 RPC 契约**——认得的 filter 形状、必填列集合、
   `partial_update` 不许打在缺失主键上；`EmbeddingsClientStub` 编码的是 embedding 的传输
   契约（`create()` 收 `input` + kwargs，回 `data[].embedding`）。抄第二份就等于给同一份契约
   两个版本：编排改了 filter 形状，副本还会放行「编排自己没调过」的调用，那条用例从此什么都
   不证明。
2. `tests/*.py` 里没有 `__init__.py`，测试模块按顶层名导入；从兄弟测试模块取私有名
   （`from test_indexing_vectorize import _IndexStub`）会让两个文件的生命周期绑在一起，
   而 pytest 的收集顺序一变就变成一条 import 错误。

文件名不带 `test_` 前缀，因此 pytest 不会把它当用例收集（`python_files` 默认只认
`test_*.py`）。它与 `factories.py` 同一类：被 import 的基础设施，不是用例。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage
from openai.types.chat import ChatCompletion, ChatCompletionMessage, ChatCompletionMessageToolCall
from openai.types.chat.chat_completion import Choice
from openai.types.completion_usage import CompletionUsage
from sqlalchemy.orm import Session

import factories as f
from kb.db.models import DocumentAcl
from kb.db.models.acl import AclSource
from kb.db.models.enums import PrincipalType
from kb.llm.embeddings import EmbeddingSpec
from kb.services.retrieval.rerank import Reranker, RerankHit
from kb.vectorstore import schema as vs

__all__ = [
    "BATCH",
    "DIM",
    "MODEL",
    "AgenticChatStub",
    "ChatChunk",
    "ChatStub",
    "DecisionStub",
    "DecisionTransportStub",
    "EmbeddingsClientStub",
    "IndexStub",
    "SearchStub",
    "StreamUpstream",
    "StubEmbedder",
    "assistant_with_calls",
    "assistant_with_text",
    "chat_completion",
    "chat_usage",
    "dim_of_schema",
    "embedding_spec",
    "identity_reranker",
    "plant_vectorizable",
    "pop_queued",
    "search_hit",
    "two_step_clock",
    "vector",
    "wire_tool_call",
]

#: 替身与用例共用的三个口径。维度取 4：够建出 dense 列，又不至于让断言里的向量字面量长到没人读。
DIM = 4
#: 两条正文配 batch=2 才切得出「两批」，中断用例靠的就是这个划分
BATCH = 2
MODEL = "text-embedding-v3"


class IndexParamsStub:
    def __init__(self) -> None:
        self.added: list[dict[str, Any]] = []

    def add_index(self, **kwargs: Any) -> None:
        self.added.append(kwargs)


_QUERY_FILTER = re.compile(r"^tenant_id == (\d+) and version_id == (\d+)$")
_SCOPED_FILTER = re.compile(
    r"^tenant_id == (\d+) and version_id == (\d+) and chunk_id in \[([\d, ]*)\]$"
)
#: 文档级谓词。它是 `delete_by_document` 与 `read_indexed_acl_states` 共用的形状，此前这个替身
#: 认不出它——所以那两条只有 `SimpleNamespace` 假客户端与真 Lite 两种覆盖，替身级的编排用例
#: 一条都跑不了（`AssertionError: 未识别的 filter 形状`，而不是「编排写错了」）。
_DOCUMENT_FILTER = re.compile(r"^tenant_id == (\d+) and document_id == (\d+)$")


class IndexStub:
    """按主键存行的假索引：认得的 filter 照语义办，认不出的直接炸。

    三处不宽容是刻意的——`partial_update` 打在缺失的主键上、整行 upsert 缺必填列、
    filter 形状不认识。三种在真 Milvus 上各有下场，但在本用例里都只会是编排写错了，
    静默兜住等于把「翻了个不存在的行」报成通过。

    `log` 与假 embedder 共用同一个列表，于是「算一批写一批」这种交错顺序是一个
    序列断言，而不是靠调用次数间接推出来。
    """

    def __init__(self, *, dim: int = DIM, log: list[str] | None = None) -> None:
        self.rows: dict[int, dict[str, Any]] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._log = log if log is not None else []
        self._dim = dim
        self._exists = False
        self.index_params = IndexParamsStub()

    # -- 生命周期 ---------------------------------------------------------

    def prepare_index_params(self) -> IndexParamsStub:
        self.index_params = IndexParamsStub()
        return self.index_params

    def mark_collection_exists(self) -> None:
        """把「集合在不在」设成用例要的形状。

        存在的唯一途径本来是 `create_collection`，而它要一份 schema——权限同步这一支的现场是
        「集合早就由 EMBED 建好了，本轮只改权限」，直接往 `rows` 里塞行改不到这个标记
        （`has_collection` 读的是 `_exists`）。真 Milvus 会拒绝对不存在的集合写入，所以
        「有行但集合不存在」不是本方法要表达的状态；用它造那种现场会编出一个不存在的世界。
        """
        self._exists = True

    def has_collection(self, **_: Any) -> bool:
        return self._exists

    def create_collection(self, **kwargs: Any) -> None:
        self._record("create_collection", **kwargs)
        # dim 从 schema 里取回：断「建集合用的 dim」必须是 target 声明的那个
        self._dim = dim_of_schema(kwargs["schema"])
        self._exists = True

    def describe_collection(self, **_: Any) -> dict[str, Any]:
        return {
            "fields": [
                {
                    "name": item.name,
                    "type": item.dtype,
                    "params": dict(getattr(item, "params", {}) or {}),
                }
                for item in vs.build_fields(dim=self._dim)
            ]
        }

    def list_indexes(self, **_: Any) -> list[str]:
        return [plan.field_name for plan in vs.INDEX_PLANS]

    def describe_index(self, **kwargs: Any) -> dict[str, Any]:
        plan = vs.index_plan_map()[str(kwargs["index_name"])]
        payload: dict[str, Any] = {"field_name": plan.field_name, "index_type": plan.index_type}
        if plan.metric_type:
            payload["metric_type"] = plan.metric_type
        return payload

    def get_load_state(self, **_: Any) -> dict[str, str]:
        return {"state": "Loaded"}

    def load_collection(self, **kwargs: Any) -> None:
        self._record("load_collection", **kwargs)

    # -- 数据面 -----------------------------------------------------------

    def upsert(self, **kwargs: Any) -> dict[str, Any]:
        partial = bool(kwargs.get("partial_update"))
        rows = kwargs["data"]
        self._record("upsert_partial" if partial else "upsert_full", **kwargs)
        for row in rows:
            chunk_id = int(str(row[vs.CHUNK_PK_FIELD]))
            if partial:
                if chunk_id not in self.rows:
                    raise AssertionError(f"partial_update 打在索引里不存在的行 {chunk_id}")
                self.rows[chunk_id].update(row)
                continue
            missing = [name for name in vs.required_write_fields() if name not in row]
            if missing:
                raise AssertionError(f"整行 upsert 缺必填列 {missing}")
            if vs.SPARSE_FIELD in row:
                raise AssertionError("写入方自带 sparse")
            self.rows[chunk_id] = dict(row)
        return {"upsert_count": len(rows), "ids": [row[vs.CHUNK_PK_FIELD] for row in rows]}

    def query(self, **kwargs: Any) -> list[dict[str, Any]]:
        self._record("query", **kwargs)
        fields = list(kwargs.get("output_fields") or ())
        return [
            {key: row[key] for key in fields if key in row}
            for row in _match_filter(str(kwargs["filter"]), self.rows)
        ]

    def delete(self, **kwargs: Any) -> list[int]:
        self._record("delete", **kwargs)
        removed = [
            int(str(row[vs.CHUNK_PK_FIELD]))
            for row in _match_filter(str(kwargs["filter"]), self.rows)
        ]
        for chunk_id in removed:
            self.rows.pop(chunk_id, None)
        return removed

    # -- 断言辅助 ---------------------------------------------------------

    def _record(self, name: str, **kwargs: Any) -> None:
        self.calls.append((name, kwargs))
        self._log.append(name)

    def partial_upserts(self) -> list[dict[str, Any]]:
        return [
            row
            for label, kwargs in self.calls
            if label == "upsert_partial"
            for row in kwargs["data"]
        ]

    def full_rows(self) -> list[dict[str, Any]]:
        return [
            row for label, kwargs in self.calls if label == "upsert_full" for row in kwargs["data"]
        ]

    def visible_ids(self) -> list[int]:
        return sorted(cid for cid, row in self.rows.items() if row.get("is_active"))


def dim_of_schema(schema: Any) -> int:
    """从建集合的 schema 里取回 dense 列的 dim。

    公开给断言用，不只服务替身自己：「建集合用的维度是 target 声明的那个」只有从**发出去的
    schema** 里读才成立，读 `IndexStub._dim` 会退化成「替身记的数等于替身记的数」。
    """
    for item in getattr(schema, "fields", ()):
        if getattr(item, "name", None) == vs.DENSE_FIELD:
            return int(str((getattr(item, "params", None) or {})["dim"]))
    raise AssertionError("建集合的 schema 里没有 dense 列")


def _match_filter(expression: str, rows: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """只认编排会发出的三种 filter。第四种形状 = 编排拼错了，不许猜它的意思。

    三条正则各自全锚定且互不重叠（第二条多一段 `chunk_id in [...]`，第三条的第二个字段名是
    `document_id` 而不是 `version_id`），所以判定顺序不影响结果——但**别把不识别退化成
    「返回空」**：那会让一个拼错的谓词看起来像「索引里没有匹配行」，而那正是编排最不该看起来
    成立的失败。
    """
    scoped = _SCOPED_FILTER.match(expression)
    if scoped is not None:
        tenant, version = int(scoped.group(1)), int(scoped.group(2))
        ids = {int(part) for part in scoped.group(3).replace(" ", "").split(",") if part}
        return [
            row
            for row in rows.values()
            if _scoped(row, tenant, version) and row[vs.CHUNK_PK_FIELD] in ids
        ]
    plain = _QUERY_FILTER.match(expression)
    if plain is not None:
        tenant, version = int(plain.group(1)), int(plain.group(2))
        return [row for row in rows.values() if _scoped(row, tenant, version)]
    document = _DOCUMENT_FILTER.match(expression)
    if document is not None:
        tenant, doc = int(document.group(1)), int(document.group(2))
        return [row for row in rows.values() if _doc_scoped(row, tenant, doc)]
    raise AssertionError(f"未识别的 filter 形状：{expression!r}")


def _scoped(row: dict[str, Any], tenant_id: int, version_id: int) -> bool:
    return bool(row["tenant_id"] == tenant_id and row["version_id"] == version_id)


def _doc_scoped(row: dict[str, Any], tenant_id: int, document_id: int) -> bool:
    """文档级归属。**不看 `is_active`**：历史版本的行照样在集合里，权限要一起刷。"""
    return bool(row["tenant_id"] == tenant_id and row["document_id"] == document_id)


def vector(seed: int, dim: int = DIM) -> tuple[float, ...]:
    """一条**可比较**的假向量：第 0 维带序号，其余补零。

    带序号是为了让「顺序错了」看得见——一个恒定向量把所有位置断言都变成装饰。
    """
    return tuple(float(seed + slot) for slot in range(dim))


def pop_queued(queue: list[Any]) -> None:
    """消耗一次「这一趟不报错」的排队槽位。

    错误队列用 `None` 当占位，好让用例把失败精确摆在第 N 次调用上（`[None, err, None]`
    = 第二跳才炸）。直接把 `None` 交给 `raise` 得到的是 `TypeError: exceptions must
    derive from BaseException`——那会让第一条本该成功的批以另一种错误死掉，而用例报出的
    故障形状与被测对象毫无关系。
    """
    if not queue:
        return
    error = queue.pop(0)
    if error is not None:
        raise error


class EmbeddingsClientStub:
    """假 `openai.resources.embeddings.Embeddings`：只认 `create()`。

    记下每次收到的 `input` 与 kwargs，于是「我们切了一批」与「上游真收到一批」是两件事，
    可以分别断。注入点是 `BailianEmbedder(client=...)`：`validate_environment` 见到已存在的
    client 就原样保留，所以真切批与真参数拼装都在跑，只有最后一跳 HTTP 是假的。

    公开在 `stubs` 而不是留在某个测试文件里：探针（`tools/probe_embeddings.py`）要证的
    「失败形状怎么分类、错误文本里不许出现凭据」走的也是这同一条构造，抄第二份替身就等于
    给同一份传输契约两个版本。
    """

    def __init__(self, *, dim: int = DIM, vectors: Any = None, errors: Any = None) -> None:
        self.inputs: list[list[str]] = []
        self.kwargs: list[dict[str, Any]] = []
        self._dim = dim
        self._vectors = vectors
        self.errors: list[Any] = list(errors) if errors is not None else []

    def create(self, **kwargs: Any) -> dict[str, Any]:
        self.inputs.append(list(kwargs["input"]))
        self.kwargs.append({key: value for key, value in kwargs.items() if key != "input"})
        texts = kwargs["input"]
        pop_queued(self.errors)
        if callable(self._vectors):
            vectors = self._vectors(texts, len(self.inputs) - 1)
        elif self._vectors is not None:
            vectors = self._vectors
        else:
            vectors = [vector(index, self._dim) for index in range(len(texts))]
        return {"data": [{"embedding": list(item)} for item in vectors]}


class StubEmbedder:
    """按正文长度出向量的假 embedder：长度互不相同，因此错位一定看得见。

    向量第 0 维 = 正文长度，于是「A 块的向量进了 B 行」在
    `test_indexing_vectorize.py::test_each_vector_belongs_to_the_row_it_was_computed_from`
    里必然红；一个恒定向量会让那条断言变成没有前提的装饰。

    `fail_on_call` 是第 n 次 `embed` 调用抛错（0 基）。编排必须**抛的是**
    `ModelCallError`（`llm/call.py` 把裸异常包了一层），用例接的就是后者。

    `error` 决定**抛什么**，默认裸 `RuntimeError`。这条区分是有用的而不是装饰：
    `RuntimeError` 分类成 `UNKNOWN`，而 `UNKNOWN` 在 `llm/policy.py:is_retryable` 里
    **不可重试**——首跳就终态。要验「上游抖动 → 烧满 `max_attempts` 才降级」必须注入
    `openai.APIConnectionError` / `RateLimitError` 一类真会重试的异常，否则用例断言的
    其实是「不可分类的失败也被降了级」，真实的那条延迟路径零覆盖。
    """

    def __init__(
        self,
        *,
        spec: EmbeddingSpec,
        log: list[str],
        fail_on_call: int | None = None,
        error: BaseException | None = None,
    ) -> None:
        self._spec = spec
        self._log = log
        self._fail_on_call = fail_on_call
        self._error = error
        self.calls: list[tuple[str, ...]] = []

    @property
    def spec(self) -> EmbeddingSpec:
        return self._spec

    def embed(self, texts: Any) -> tuple[tuple[float, ...], ...]:
        position = len(self.calls)
        self.calls.append(tuple(texts))
        self._log.append(f"embed:{len(texts)}")
        # `error` 是「每次都抛」：可重试的异常若只抛一跳，第二跳就成功了，那条用例什么也没测
        if self._error is not None:
            raise self._error
        if self._fail_on_call is not None and position == self._fail_on_call:
            raise RuntimeError("上游 503")
        return tuple(tuple([float(len(text))] + [0.0] * (self._spec.dim - 1)) for text in texts)


@dataclass(frozen=True, slots=True)
class ChatChunk:
    """替身块：只暴露 `chunk_text` / `chunk_usage` 会读的那两个属性。

    刻意不是 `AIMessageChunk`——生成层的用例不该为了造一块文本就装 langchain。代价是 SDK 侧的
    字段改名（`max_completion_tokens` 那类）在这里验不到，那一层由 `test_llm_chat.py` 用真
    `ChatOpenAI` 构造 + 假 completions 钉住。
    """

    content: object = ""
    usage_metadata: object = None


class StreamUpstream:
    """可数「拉了几次 / 关了几次」的上游迭代器；剧本里的异常实例表示「拉到这里就抛」。

    刻意不是生成器：`ThreadPump._close_source` 在**泵线程**里关它，而生成器在别的线程正
    `next()` 它时 `close()` 会得到 `RuntimeError`（被 suppress 掉）——那样关流计数就是竞态。
    """

    def __init__(self, script: Sequence[object]) -> None:
        self._script = list(script)
        self._cursor = 0
        self.pulls = 0
        self.closes = 0

    def __iter__(self) -> Iterator[object]:
        return self

    def __next__(self) -> object:
        self.pulls += 1
        if self._cursor >= len(self._script):
            raise StopIteration
        item = self._script[self._cursor]
        self._cursor += 1
        if isinstance(item, BaseException):
            raise item
        return item

    def close(self) -> None:
        self.closes += 1


class ChatStub:
    """假 `ChatClient`：按模型名给剧本，记录每一次开流 / 关流 / 拉取。

    `pages[model]` 是「这个模型第 N 次开流吐哪些块」的列表，越界取末项（与
    `EmbeddingsClientStub` 同一口径：重试用例要的是「最后一次成功」，不是无限页）。
    三个计数（`calls` / `opens` / `closes`）是编排用例唯一的观测面——「弃流时上游恰好关一次」
    在替身级只能这么断。
    """

    def __init__(self, scripts: dict[str, list[list[object]]]) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.upstreams: list[StreamUpstream] = []
        self._scripts = scripts
        self._seen: dict[str, int] = {}

    def stream(self, model: str, messages: tuple[Any, ...]) -> StreamUpstream:
        self.calls.append((model, messages))
        pages = self._scripts[model]
        index = self._seen.get(model, 0)
        self._seen[model] = index + 1
        upstream = StreamUpstream(pages[min(index, len(pages) - 1)])
        self.upstreams.append(upstream)
        return upstream

    @property
    def opens(self) -> int:
        return len(self.upstreams)

    @property
    def closes(self) -> int:
        return sum(upstream.closes for upstream in self.upstreams)


class _ParsedCompletion:
    """`with_raw_response.create()` 的返回物：`.parse()` 交回响应体。

    `status_code` / `headers` 一起给——`_add_gateway_metadata` 会摸这两个名字，缺了就把一次
    正常的响应用例测成替身缺陷。
    """

    def __init__(self, body: object) -> None:
        self._body = body
        self.status_code = 200
        self.headers: dict[str, str] = {"x-request-id": "req-1"}

    def parse(self) -> object:
        return self._body


class DecisionTransportStub:
    """假「非流式决策」的最后一跳：`with_raw_response.create(**payload).parse()`。

    与 `test_llm_toolcall_wire.py` 那份私有 `_Completions` **不合并**：那里还要 `responses`
    与 `_Spy` 撑「构造 kwargs / 真实例 / body」三层断言，用途不同；这份给三个探针的用例吃
    （`tools/probe_tool_calling.py`、`tools/probe_llm_judge.py`、
    `tools/probe_token_calibration.py`）——「真异常 → `FailureKind` → 算不算证据」这条链在协议
    替身上测不到，必须让真 `ChatOpenAI` 与真 `run_call` / `decide_turn` 都跑起来。第三个消费者
    另外押中一处：usage 从 `prompt_tokens` 归一化到 `input_tokens` 那一跳也只能在真链上验。

    脚本项是响应体或异常实例，越界取末项；异常**先记账再抛**——失败的一跳也是一发请求，
    「请求数 == 跳数」要把它们算进去。
    """

    def __init__(self, script: Sequence[object]) -> None:
        self.payloads: list[dict[str, Any]] = []
        self._script = list(script)

    @property
    def with_raw_response(self) -> DecisionTransportStub:
        return self

    def create(self, **payload: Any) -> _ParsedCompletion:
        self.payloads.append(dict(payload))
        item = self._script[min(len(self.payloads) - 1, len(self._script) - 1)]
        if isinstance(item, BaseException):
            raise item
        return _ParsedCompletion(item)


def wire_tool_call(name: str, arguments: str, call_id: str) -> ChatCompletionMessageToolCall:
    """上游原文形状的调用——`arguments` 在这里仍是 **JSON 字符串**。

    `id` 不会被 SDK 或 langchain 补（实测缺 id 是 `TypeError`、给 `""` 就原样上 wire），所以
    要造「空 id」这一档必须在这里显式给空串。
    """
    return ChatCompletionMessageToolCall(
        id=call_id, type="function", function={"name": name, "arguments": arguments}
    )


def chat_usage(input_tokens: int, output_tokens: int = 0) -> CompletionUsage:
    """一份 wire 形状的计费块（`prompt_tokens` 那一套名字，不是 `input_tokens`）。

    刻意走原始 wire 名：`chat.chunk_usage` 读的是 langchain **归一化之后**的 `usage_metadata`，
    所以用例要给 `prompt_tokens`，归一化那一跳得真跑。若在这里直接写 `input_tokens`，
    「归一化有没有发生」就永远不会被这份替身检验，而标定探针的全部锚点正押在这一跳上。
    """
    return CompletionUsage(
        prompt_tokens=input_tokens,
        completion_tokens=output_tokens,
        total_tokens=input_tokens + output_tokens,
    )


def chat_completion(
    *,
    content: str | None = None,
    calls: Sequence[ChatCompletionMessageToolCall] = (),
    finish: str = "stop",
    usage: CompletionUsage | None = None,
) -> ChatCompletion:
    """非流式最后一跳的响应体。

    `content` 允许 `None`（langchain 给 `''`），也允许是块数组——`DecisionTransportStub` 的脚本项
    直接收这个对象，于是「上游回什么形状」与「我们怎么判它」在用例里各写各的，不会互相迁就。
    `finish` 刻意留 `"tool_calls"` 这一档：`AssistantTurn.tools_promised`（自称要调工具却零调用）
    只能由它造出来，而那正是探针要单独占一档的静默形状。
    `usage` 默认 `None` 而不是补一个零值：「上游没回 usage」是 `probe_token_calibration.py`
    要量的一档，替身替它补数就等于把那格测成了假绿（计划 R9）。
    """
    return ChatCompletion(
        id="chatcmpl-1",
        object="chat.completion",
        created=1,
        model="qwen3.7-plus",
        choices=[
            Choice(
                index=0,
                finish_reason=finish,
                message=ChatCompletionMessage(
                    role="assistant", content=content, tool_calls=list(calls) or None
                ),
            )
        ],
        usage=usage,
    )


def two_step_clock() -> Callable[[], float]:
    """第一次读 0.0、之后恒读 2.0 的假时钟。

    钉两件事：`latency_ms` 是**首末两次读钟的差**（2000），以及四段生成预算不会因为「时钟自己
    走到」而被误触发——`streaming.judge_deadline` 判的是 `now - opened_at`，两处都读 2.0 就是
    恒 0 秒。刻意不用递进时钟：那样 `latency_ms` 会随调用次数变，断言就变成在数
    `stream_chat` 读了几次钟，而那个次数正是本轮不该绑死的实现细节。
    """
    state = [0.0]

    def clock() -> float:
        value = state[0]
        state[0] = 2.0
        return value

    return clock


def identity_reranker(order: tuple[int, ...] | None = None) -> Reranker:
    """满足 `Reranker` 协议的最小替身：按给定次序回下标，不给就原序。

    刻意**不是**又一个 RPC 契约替身（那一份在 `tests/test_llm_rerank.py`，接缝注在 httpx 层）。
    编排用例要的只是一条**不产生降级码**的通路：`reranker=None` 会让每次检索都带
    `rerank_unavailable`，于是「本层没多加降级码」这件事永远断不出来。截断归
    `rerank_visible`，所以这里不看 `top_n`，也不看 `query`。
    """

    class _Reranker:
        def rerank(
            self, *, query: str, documents: tuple[str, ...], top_n: int
        ) -> tuple[RerankHit, ...]:
            del query, top_n
            indices = order if order is not None else tuple(range(len(documents)))
            return tuple(
                RerankHit(index=index, score=1.0 - position / 100.0)
                for position, index in enumerate(indices)
            )

    return _Reranker()


def search_hit(
    chunk_id: int,
    *,
    principals: tuple[str, ...] = ("department:3",),
    document_id: int = 11,
    version_id: int = 21,
    text: str | None = None,
    text_sha256: str | None = None,
) -> dict[str, Any]:
    """一条服务端形状的命中。

    形状按真服务端定：主键挂在**字段名**下（`chunk_id`）而没有 `id` 别名，元数据在 `entity`
    里。五个身份列（chunk_id / document_id / version_id / ordinal / text_sha256）齐备——
    引用回查只吃这几列，缺一个就会变成「为每条引用再发一次 RPC」的隐性成本。

    `text` / `text_sha256` 让调用方把摘要**对齐到库里那一行**：生成层的用例要走真的
    `load_citations`，而它的第一判据就是「列里的摘要 == 正文摘要」。默认值（chunk_id 的
    十六进制铺满 64 位）保留，因为检索层的用例靠它能一眼看出对应哪一行。
    """
    return {
        "chunk_id": chunk_id,
        "distance": 0.9,
        "entity": {
            vs.TEXT_FIELD: text if text is not None else f"正文{chunk_id}",
            vs.PRINCIPALS_FIELD: list(principals),
            "text_sha256": (format(chunk_id, "x") * 64)[:64]
            if text_sha256 is None
            else text_sha256,
            "document_id": document_id,
            "version_id": version_id,
            "ordinal": chunk_id,
        },
    }


class SearchStub:
    """假 Milvus 客户端的 **search 面**：按 `anns_field` 分派返回值并记录调用。

    刻意与 `IndexStub` 分成两份替身：那份编码的是写入侧 RPC（upsert / query / delete 的
    filter 形状与必填列），这份只编码一次 `search` 的入参面。合成一份的下场是本模块 docstring
    开头那条——一侧的契约变了，另一侧还在放行「调用方其实没发过」的形状。

    给 `dense` / `sparse` 传一个 `Exception` 实例就让那一路抛错，检索层的
    「单路挂→降级、双路挂→报错」全靠这个注入点。
    """

    def __init__(self, *, dense: object = (), sparse: object = ()) -> None:
        self.dense = dense
        self.sparse = sparse
        #: 按调用顺序记 `anns_field`，用于断「稠密路先跑」与「没向量就不发那一跳」
        self.calls: list[str] = []
        #: 与 `calls` 同序的完整 kwargs，谓词与 limit 的断言都读这里
        self.kwargs: list[dict[str, Any]] = []

    def search(self, **kwargs: Any) -> list[list[dict[str, Any]]]:
        self.calls.append(str(kwargs["anns_field"]))
        self.kwargs.append(kwargs)
        target = self.dense if kwargs["anns_field"] == vs.DENSE_FIELD else self.sparse
        if isinstance(target, Exception):
            raise target
        return [list(target)]  # type: ignore[arg-type]


def embedding_spec(batch_size: int = BATCH) -> EmbeddingSpec:
    """与 `MODEL` / `DIM` 同源的规格：target 与 embedder 必须对得上，否则编排会在
    第一次 RPC 之前就以 `ValidationError` 拒掉（`vectorize.py` 口径 2）。"""
    return EmbeddingSpec(model=MODEL, dim=DIM, batch_size=batch_size, timeout_seconds=30.0)


def plant_vectorizable(
    session: Session,
    *,
    texts: tuple[str, ...] = ("aa", "bbbb"),
    chunk_count: int | None = None,
    grants: tuple[tuple[PrincipalType, str], ...] = ((PrincipalType.USER, "7"),),
    slug: str = "acme",
) -> Any:
    """种一个「可以被向量化」的现状：租户 / 库 / 文档 / 版本 / 若干块 / 若干授权。

    块默认 `is_active=False`（`write_chunks` 落库时的姿态），断「结算把它翻成真」才有前提。
    授权给一条 `user:7`：`read_acl_index_state` 对空主体集报 409，所以「能跑通」的用例
    必须自己带主体，而带主体这件事写在这里比散在各用例里更难漏。

    `slug` 是可传的：`tenant.slug` 全库唯一，一个用例里种两个现场（跨租户那条）必须给第二
    个换个名，否则 `IntegrityError` 会先于被测的形状炸掉。
    """
    tenant = f.make_tenant(session, slug)
    kb = f.make_kb(session, tenant)
    document = f.make_document(session, tenant, kb)
    version = f.make_version(
        session,
        tenant,
        document,
        chunk_count=len(texts) if chunk_count is None else chunk_count,
    )
    chunks = [
        f.make_chunk(session, tenant, version, ordinal=index, text=text, is_active=False)
        for index, text in enumerate(texts)
    ]
    for kind, ref in grants:
        session.add(
            DocumentAcl(
                tenant_id=tenant.id,
                document_id=document.id,
                principal_type=kind.value,
                principal_ref=ref,
                source=AclSource.LEVEL.value,
            )
        )
    session.flush()
    return SimpleNamespace(tenant=tenant, kb=kb, document=document, version=version, chunks=chunks)


def assistant_with_calls(
    calls: Sequence[tuple[str, dict[str, Any], str]],
    *,
    content: str = "",
) -> AIMessage:
    """一条带 `tool_calls` 的助手消息，形状取 langchain 规范化**之后**的样子。

    写成 `(name, args, id)` 三元组的清单而不是原样 dict：`args` 在 langchain 侧是**已解析的
    字典**（② 实测），替身造一个 `arguments` JSON 串反而不像上游会给的东西。`content` 默认
    空串而不是 None——`AIMessage(content=None)` 被 pydantic 直接拒（实测）。
    """
    return AIMessage(
        content=content,
        tool_calls=[
            {"name": name, "args": dict(args), "id": call_id, "type": "tool_call"}
            for name, args, call_id in calls
        ],
    )


def assistant_with_text(content: str) -> AIMessage:
    """一条不再要工具的助手消息（收尾那一拍的形状）。"""
    return AIMessage(content=content)


class DecisionStub:
    """假 `ToolDecisionClient`：按脚本交响应，并记下每一拍**真正收到的**历史。

    与 `test_llm_toolcall.py` 那份私有 `DecisionStub` 同形但用途不同：那一份钉的是
    `decide_turn` 的传输契约（异常怎么进脚本），这一份给 `services/agent` 的节点与图用例吃，
    因此多带两个观测面——

    - `calls` 存的是 `tuple(messages)`，所以 R7 那条「摘完之后替身收到的历史真的变短」
      有地方可断（断意图不算断结果）。
    - 脚本**越界取末项**而不是抛：图用例里「一直要工具、直到软闸掐掉」是一个上界未知的
      循环，逼每个用例写够条数会把用例变成在数实现步数。要钉「恰好 N 拍」的用例读
      `hop_count`，比脚本长度更直白。
    - 脚本项是异常实例时**抛出**而不是返回——`run_call` 的重试环由它驱动。
    """

    def __init__(self, script: Sequence[Any]) -> None:
        self.script = list(script)
        self.calls: list[tuple[str, tuple[BaseMessage, ...], tuple[Any, ...], bool]] = []

    def invoke(
        self,
        model: str,
        messages: Sequence[BaseMessage],
        tools: Sequence[Any] = (),
        *,
        parallel_tool_calls: bool = False,
    ) -> AIMessage:
        self.calls.append((model, tuple(messages), tuple(tools), parallel_tool_calls))
        step = self.script[min(len(self.calls) - 1, len(self.script) - 1)]
        if isinstance(step, BaseException):
            raise step
        if not isinstance(step, AIMessage):
            raise AssertionError(f"脚本第 {len(self.calls)} 项不是 AIMessage：{step!r}")
        return step

    @property
    def hop_count(self) -> int:
        return len(self.calls)

    @property
    def histories(self) -> list[tuple[BaseMessage, ...]]:
        return [entry[1] for entry in self.calls]


class AgenticChatStub:
    """合体替身：一个对象同时满足 `ChatClient`（`stream`）与 `ToolDecisionClient`（`invoke`）。

    为什么非要合体而不是「再注入一个缝」：Agentic 的装配从 `app.state.chat` **这一格**里取两个协议
    （`make_chat` 拿 `stream`，`make_decision_client` 拿 `invoke`；`create_app` 因此没有第九格，
    义务与红法记在 `src/kb/api/wiring.py:make_decision_client` 的 docstring 里）。既然生产侧是一格
    两读，替身也只能占那一格——注入两个对象反而测不到真形状。

    两半**委托**给既有替身而不是重写脚本逻辑：`ChatStub` 的「按模型名给剧本 + 越界取末项」与
    `DecisionStub` 的「越界取末项 + 异常项即抛」都是被既有用例钉过的口径，抄第二份就会漂成
    「HTTP 档的替身与节点档的替身对一个坏脚本的行为不同」。观测面直接把两半交出去
    （`decisions` / `chat`），不在本类上重数一遍计数——同一件事两个读法就有两个真值源。

    **不加宽 `ChatStub`**：那会让全部问答用例的替身悄悄长出一个没人声明的能力，
    而「只实现 `stream` 的替身喂给 Agentic 通路」那一发红法（请求期 `AttributeError` → 500）
    本身就是 `make_decision_client` 那条 docstring 想让人看见的形状。
    """

    def __init__(
        self,
        decisions: Sequence[Any],
        scripts: dict[str, list[list[object]]] | None = None,
    ) -> None:
        self.decisions = DecisionStub(decisions)
        self.chat = ChatStub(dict(scripts or {}))

    def invoke(
        self,
        model: str,
        messages: Sequence[BaseMessage],
        tools: Sequence[Any] = (),
        *,
        parallel_tool_calls: bool = False,
    ) -> AIMessage:
        return self.decisions.invoke(
            model, messages, tools, parallel_tool_calls=parallel_tool_calls
        )

    def stream(self, model: str, messages: tuple[Any, ...]) -> StreamUpstream:
        return self.chat.stream(model, messages)
