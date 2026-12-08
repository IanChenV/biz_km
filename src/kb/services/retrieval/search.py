"""双路召回的调用面：把一次 `search` 变成「带 rank 的候选 + 被拦下的行数」。

四条实测口径决定了这里的写法，都不是从文档推的：

1. **一致性显式 `Strong`**（`config.CONSISTENCY_LEVEL`）。撤销 `is_active` 后用客户端默认
   一致性紧接着检索，服务端会读回**整行旧快照**（实测 Bounded 下连读 21 次、窗口约 0.2s）。
   第二道 `is_visible()` 挡不住它——它读的就是那一行自带的 principals。
2. **主键在 hit 顶层、叫 `chunk_id`、没有 `id` 别名**；`output_fields` 不含主键时它照样返回。
   按 `hit["id"]` 取会 KeyError，按 `entity["chunk_id"]` 取会拿不到，两种写法都错过。
3. **rank 是到达序号，不按 distance 重排**。Lite 的 BM25 分值取负返回（-0.4921 优于 -0.4312）
   且已 best-first 排列，而稠密路是 COSINE（1.0 在前）；按 distance 统一降序会把稀疏路整个倒过来。
4. **ACL 表达式只能在函数内部由 `visibility` 构造**。签名里不存在 `filter`/`expr` 入口，
   调用点就无法传一份「漏了主体条件」的表达式。这也是本层不走 `hybrid_search` 的原因：
   它的顶层 `filter` 在 Lite 上被 `**kwargs` 静默吞掉（实测召回了别人的行）。

返回形状不符合预期一律 `IndexShapeError`，不当成「没查到」：形状错说明客户端与本层理解
错开了，静默取第一组会让一半命中凭空消失，而表现是「检索正常但永远查不到」。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pymilvus.exceptions import MilvusException

from kb.vectorstore import schema as vs
from kb.vectorstore.filters import is_visible, visibility_expression

from .config import CONSISTENCY_LEVEL
from .errors import IndexShapeError, RetrievalUnavailableError
from .query import RetrievedChunk

if TYPE_CHECKING:
    from collections.abc import Sequence

    from kb.vectorstore.filters import ChunkVisibility

#: 引用与身份回查需要的标量列。`schema.py` 只为向量/正文/主体这几个高频列留了常量，
#: 其余列名在这里具名一次，与 `build_fields` 的声明逐字对应；
#: `test_the_requested_output_fields_are_all_declared_in_the_schema` 是这些名字的漂移探测器
#: ——请求了 schema 里没有的列，服务端在**查询期**报错而不是建集合时，所以必须靠用例钉。
DOCUMENT_FIELD = "document_id"
VERSION_FIELD = "version_id"
ORDINAL_FIELD = "ordinal"
TEXT_DIGEST_FIELD = "text_sha256"

#: 检索不请求 `dense`：一条 1024 维 float 向量是引用用不上的最大一坨负载，
#: 而且 `filters.search_output_fields()` 里带着它（那是写入/校验路径的口径，不是检索的）。
_OUTPUT_FIELDS = (
    vs.TEXT_FIELD,
    vs.PRINCIPALS_FIELD,
    TEXT_DIGEST_FIELD,
    DOCUMENT_FIELD,
    VERSION_FIELD,
    ORDINAL_FIELD,
)


def retrieval_output_fields() -> tuple[str, ...]:
    """本层向索引索取的列。集中一处，好让「请求列 vs schema 声明」能被一条用例比出来。"""
    return _OUTPUT_FIELDS


@dataclass(frozen=True)
class RecallOutcome:
    """一路召回的结果。

    `raw_hits` 是索引返回的行数（ACL 之前），`candidates` 是过滤后带 rank 的行，
    `dropped` 是被第二道判定拦下的行数——`dropped > 0` 本身就是「表达式与服务端行为
    不一致」的告警线索，不能只留一个更小的 `raw_hits`。
    """

    candidates: tuple[RetrievedChunk, ...] = ()
    dropped: int = 0
    raw_hits: int = 0


def _groups(raw: object) -> list[dict[str, Any]]:
    """校验「每条查询一组」的嵌套结构并取出唯一一组。

    本层每次只发一条查询，所以必须恰好一组。返回扁平 hit 列表（旧客户端或写错的封装）
    会在这里炸，而不是被 `raw[0]` 静默当成一组里的一条。
    """
    if not isinstance(raw, list) or len(raw) != 1 or not isinstance(raw[0], list):
        # 报错要说「每组」：收到 N 组（发了一条查询）与收到扁平 hit 列表是两种不同的错法，
        # 两者的修法也不同（前者是封装层重复展开，后者是客户端版本返回口径变了）
        raise IndexShapeError(
            "search 的返回值不是「每条查询一组」的嵌套结构，无法确定每组对应哪条查询",
            detail={
                "top_level": type(raw).__name__,
                "groups": len(raw) if isinstance(raw, list) else None,
            },
        )
    group: list[dict[str, Any]] = raw[0]
    return group


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _digest_of(value: object) -> str:
    return value if isinstance(value, str) else ""


def _principals_of(value: object) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(sorted({str(item) for item in value}))


def _chunk_from_hit(hit: Mapping[str, Any], *, rank: int, dense: bool) -> RetrievedChunk:
    """把一条 hit 变成候选。缺主键/缺正文/缺摘要都是形状错误，不静默跳过。"""
    if not isinstance(hit, Mapping):
        raise IndexShapeError(
            f"第 {rank} 条命中不是对象，无法解析", detail={"type": type(hit).__name__}
        )
    chunk_id = _as_int(hit.get(vs.CHUNK_PK_FIELD))
    if chunk_id is None:
        # 「这一行是谁」都不知道，跳过就等于悄悄少一条且永远无法溯源
        raise IndexShapeError(
            f"命中缺少主键 {vs.CHUNK_PK_FIELD}，拒绝解释这一行", detail={"rank": rank}
        )
    entity = hit.get("entity") or {}
    if not isinstance(entity, Mapping):
        raise IndexShapeError("命中的 entity 不是对象", detail={"chunk_id": chunk_id})

    text = entity.get(vs.TEXT_FIELD)
    digest = _digest_of(entity.get(TEXT_DIGEST_FIELD))
    if not isinstance(text, str) or not digest:
        # 没有正文就无法重算摘要，没有摘要就无法在引用时证实「这条没被改过」
        raise IndexShapeError(
            f"命中缺少引用必需的列（{vs.TEXT_FIELD} / {TEXT_DIGEST_FIELD}）",
            detail={"chunk_id": chunk_id},
        )

    return RetrievedChunk(
        chunk_id=chunk_id,
        text=text,
        dense_rank=rank if dense else None,
        sparse_rank=None if dense else rank,
        text_sha256=digest,
        principals=_principals_of(entity.get(vs.PRINCIPALS_FIELD)),
        document_id=_as_int(entity.get(DOCUMENT_FIELD)),
        version_id=_as_int(entity.get(VERSION_FIELD)),
        ordinal=_as_int(entity.get(ORDINAL_FIELD)),
        distance=_distance_of(hit),
    )


def _distance_of(hit: Mapping[str, Any]) -> float | None:
    value = hit.get("distance")
    if isinstance(value, bool):
        return None
    return float(value) if isinstance(value, (int, float)) else None


def _recall(
    client: object,
    *,
    kwargs: dict[str, Any],
    visibility: ChunkVisibility,
    dense: bool,
) -> RecallOutcome:
    """两次召回共用的内核：发 RPC → 校形状 → 按到达序号建候选 → 第二道 ACL。

    第二道判定不是冗余：表达式是「服务端应当过滤」，`is_visible` 是「我们只发自己证实得了的
    行」。缺 principals 的行按 fail-closed 丢弃——少要一个字段就能绕过权限模型是不可接受的。
    """
    try:
        raw = client.search(**kwargs)  # type: ignore[attr-defined]
    except MilvusException as exc:
        # 索引侧失败对上游是 502，不是空集：空集会被生成层读成「库里没有这篇内容」并触发拒答。
        # 只翻译索引侧异常——自己写错的 TypeError 必须照常冒出来，否则本层的 bug 被披上
        # 「Milvus 挂了」的外衣。
        raise RetrievalUnavailableError(
            f"向量索引检索失败：{exc}",
            detail={"code": getattr(exc, "code", None), "message": str(exc)},
        ) from exc

    group = _groups(raw)
    candidates: list[RetrievedChunk] = []
    dropped = 0
    for position, hit in enumerate(group, start=1):
        chunk = _chunk_from_hit(hit, rank=position, dense=dense)
        if is_visible(chunk.principals, visibility):
            candidates.append(chunk)
        else:
            dropped += 1
    # 计数分两栏：raw 是「索引说有几条」，candidates 是「我能发出去几条」。
    # 合成一个数就分不清「召回少」与「被第二道拦下」，而后者是要报警的那一个。
    return RecallOutcome(candidates=tuple(candidates), dropped=dropped, raw_hits=len(group))


def dense_candidates(
    client: object,
    *,
    collection: str,
    vector: Sequence[float],
    visibility: ChunkVisibility,
    limit: int,
    ef_search: int,
) -> RecallOutcome:
    """稠密一路：COSINE + HNSW，`ef` 必须 `>= limit`（否则索引提前收手，表现是静默少召回）。"""
    if not vector:
        # 空向量的近邻查询没有意义，走的是「只发稀疏路」的降级分支，不该在这里发出一条 RPC
        raise IndexShapeError("稠密召回收到了空向量", detail={"collection": collection})

    kwargs: dict[str, Any] = {
        "collection_name": collection,
        "data": [[float(item) for item in vector]],
        "anns_field": vs.DENSE_FIELD,
        "filter": visibility_expression(visibility),
        "limit": limit,
        "output_fields": list(_OUTPUT_FIELDS),
        "search_params": {"metric_type": "COSINE", "params": {"ef": ef_search}},
        "consistency_level": CONSISTENCY_LEVEL,
    }
    return _recall(client, kwargs=kwargs, visibility=visibility, dense=True)


def sparse_candidates(
    client: object,
    *,
    collection: str,
    text: str,
    visibility: ChunkVisibility,
    limit: int,
) -> RecallOutcome:
    """关键词一路：查询值传**原始文本**，切词交给集合侧的 jieba 分析器，本层不自己分词。

    返回顺序原样保留（Lite 的 BM25 取负且已 best-first），rank 取到达序号。
    """
    kwargs: dict[str, Any] = {
        "collection_name": collection,
        "data": [text],
        "anns_field": vs.SPARSE_FIELD,
        "filter": visibility_expression(visibility),
        "limit": limit,
        "output_fields": list(_OUTPUT_FIELDS),
        "search_params": {"metric_type": "BM25"},
        "consistency_level": CONSISTENCY_LEVEL,
    }
    return _recall(client, kwargs=kwargs, visibility=visibility, dense=False)


__all__ = [
    "RecallOutcome",
    "dense_candidates",
    "retrieval_output_fields",
    "sparse_candidates",
]
