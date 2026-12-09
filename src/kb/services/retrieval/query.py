"""检索的入参与结果值对象：用户输入进本层的第一道边界。

三件事在这里定死，之后各模块不再重复判：

1. **校验在构造期**。这是用户输入进检索层的第一道边界，一路带到 Milvus 才炸的话，
   报错就没有「这个请求不合法」这个形状（`core/errors.py` 只把 `AppError` 映射成 4xx）。
2. **主体集合的合法性在这里判成 403**。`visibility_expression` 对脏串抛裸 ValueError
   （它是拼表达式的安全边界，不该被绕过），但那是 500 的形状；「身份不合法」是 403。
   两道闸：`acl.parse_principal_ref` 管类型前缀是不是已知枚举，
   `filters.is_safe_principal_ref` 管标识部分的字符集。后者是**拼表达式那一道用的同一个函数**，
   不是照抄的判据——此前这里写的是 `identity.isdigit()`，比白名单松，实测「`user:` 后跟全角一」
   过 403 闸门、走到表达式处炸成裸 `ValueError` → 500「服务内部错误」，把排查指向 Milvus。
   「同一口径」这种话只能由共用一个函数来兑现，写两遍迟早分叉。
3. **规整只发生在 `create()`**，`__post_init__` 只校验不写回（与 `domain/model_profile.py`
   同一分工）。两处都写会让「传进来的原文」与「实际查的词」在断言里长得一样。

空向量是**合法**入参：它表示稠密路不可用（Embedding 服务挂了），此时只走 BM25，
由 `degraded` 带出降级码——不是「查询写错了」。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from typing import TYPE_CHECKING

from kb.core.errors import PermissionDeniedError, ValidationError
from kb.services.acl.principals import parse_principal_ref
from kb.vectorstore.filters import ChunkVisibility, is_safe_principal_ref

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence


class RankSource(StrEnum):
    """最终次序是**怎么来的**。下游必须能区分这两者，否则重排故障会被当成正常答案。"""

    FUSED = "fused"
    RERANKED = "reranked"


class DegradedReason(StrEnum):
    """答案口径变了的证据。空元组表示链路完全按预期跑完。"""

    #: 没有向量（或稠密路失败），只有 BM25 结果
    DENSE_UNAVAILABLE = "dense_unavailable"
    #: BM25 路失败，只有向量近邻
    SPARSE_UNAVAILABLE = "sparse_unavailable"
    #: 表达式放行、结果侧被拦下的行存在（索引与服务端行为不一致）
    ACL_DROPPED = "acl_dropped"
    #: 档位没配 rerank_model，次序来自融合
    RERANK_UNAVAILABLE = "rerank_unavailable"
    #: 重排服务调用失败，次序退回融合
    RERANK_FAILED = "rerank_failed"
    #: 重排返回的条数少于问它的候选数（不补位，缺的就是缺的）
    RERANK_TRIMMED = "rerank_trimmed"
    #: 重排返回的下标/分值不可信，整份响应作废
    RERANK_UNTRUSTED = "rerank_untrusted"


def _validate_principal_refs(refs: Sequence[str]) -> tuple[str, ...]:
    """把主体集合判成「能安全拼进表达式」的形状，否则 403。

    三个方向都要拦：空集合（在 `visibility_expression` 里会抛，但那意味着「谁都看不见」
    与「没传主体」无法区分）、含空白项（静默不相交）、形状不合法（500 的错形状）。
    """
    cleaned = tuple(ref.strip() for ref in refs)
    if not any(cleaned):
        raise PermissionDeniedError("检索请求没有有效主体，拒绝执行")
    for ref in cleaned:
        if not ref:
            raise PermissionDeniedError("主体标识含空项，拒绝执行", detail={"reason": "blank_ref"})
        try:
            # 只用它的**反解与报错**：类型前缀必须是已知的 PrincipalType（`dept:3` 在这里拒掉，
            # 而不是等到 `filters` 那侧）。标识部分的字符集不在这里判，见下一条。
            parse_principal_ref(ref)
        except ValueError as exc:
            raise PermissionDeniedError(
                "主体标识不合法，拒绝执行", detail={"ref_length": len(ref)}
            ) from exc
        # 字符集判据与拼表达式那一道**是同一个函数**，不是「照着写一遍」
        if not is_safe_principal_ref(ref):
            raise PermissionDeniedError("主体标识不合法，拒绝执行", detail={"ref_length": len(ref)})
    return cleaned


@dataclass(frozen=True)
class RetrievalQuery:
    """一次检索的完整意图。字段都是查询的输入，不是缓存键。"""

    text: str
    vector: tuple[float, ...]
    tenant_id: int
    principal_refs: tuple[str, ...]
    kb_ids: tuple[int, ...] = ()
    exclude_document_ids: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        stripped = self.text.strip()
        if not stripped:
            raise ValidationError("查询文本不能为空")
        if stripped != self.text:
            # 带前后空白的文本进 BM25 与进 rerank 是两条不同结果，必须由 create() 规整
            raise ValidationError(f"查询文本未规整（应走 RetrievalQuery.create）：{self.text!r}")
        if self.tenant_id <= 0:
            raise ValidationError(f"tenant_id 必须为正整数，收到 {self.tenant_id}")
        for component in self.vector:
            if not math.isfinite(component):
                raise ValidationError("查询向量含非有限分量，拒绝检索")
        object.__setattr__(self, "principal_refs", _validate_principal_refs(self.principal_refs))
        self._require_ascending("kb_ids", self.kb_ids)
        self._require_ascending("exclude_document_ids", self.exclude_document_ids)

    @staticmethod
    def _require_ascending(name: str, values: Sequence[int]) -> None:
        """严格升序是「同一请求两次构造产出同一表达式」的唯一保障，不是洁癖。"""
        if any(left >= right for left, right in pairwise(values)):
            raise ValidationError(f"{name} 必须严格升序且无重复")

    @classmethod
    def create(
        cls,
        *,
        text: str,
        vector: Iterable[float] = (),
        tenant_id: int,
        principal_refs: Iterable[str],
        kb_ids: Iterable[int] = (),
        exclude_document_ids: Iterable[int] = (),
    ) -> RetrievalQuery:
        """唯一规整入口：去首尾空白、把可迭代对象固化为元组。"""
        return cls(
            text=text.strip(),
            vector=tuple(float(item) for item in vector),
            tenant_id=tenant_id,
            principal_refs=tuple(principal_refs),
            kb_ids=tuple(int(item) for item in kb_ids),
            exclude_document_ids=tuple(int(item) for item in exclude_document_ids),
        )

    @property
    def is_sparse_only(self) -> bool:
        """没有向量就走关键词一路，由链路带出 `DENSE_UNAVAILABLE`。"""
        return not self.vector

    def to_visibility(self, *, embedding_model: str | None = None) -> ChunkVisibility:
        """可见性约束的唯一出口。

        本层其它模块不得自己拼 filter：一旦有两处拼装，改漏一处就是越权可见。
        """
        return ChunkVisibility.build(
            tenant_id=self.tenant_id,
            principal_refs=self.principal_refs,
            embedding_model=embedding_model,
            kb_ids=self.kb_ids,
            exclude_document_ids=self.exclude_document_ids,
        )


@dataclass(frozen=True)
class RetrievedChunk:
    """一条命中。身份列（chunk_id / document_id / version_id / ordinal / text_sha256）
    是引用回查的全部依据，缺一就得为每条引用再发一次 RPC。
    """

    chunk_id: int
    text: str
    dense_rank: int | None = None
    sparse_rank: int | None = None
    rrf_score: float = 0.0
    final_score: float = 0.0
    source: RankSource = RankSource.FUSED
    #: 索引带回的主体集合。缺失即无法判定，检索层按 fail-closed 丢弃整行
    principals: tuple[str, ...] = ()
    document_id: int | None = None
    version_id: int | None = None
    ordinal: int | None = None
    text_sha256: str = ""
    #: 索引原样的 distance，只为排障保留。**排序不读它**：两路方向相反
    #: （COSINE 降序、Lite 的 BM25 取负升序），按它统一重排会把稀疏路整个倒过来。
    distance: float | None = None


__all__ = [
    "DegradedReason",
    "RankSource",
    "RetrievalQuery",
    "RetrievedChunk",
]
