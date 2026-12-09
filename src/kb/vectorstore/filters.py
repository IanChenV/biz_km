"""把「已判定的主体集合」翻译成 Milvus 表达式，并在结果侧再判一次。

职责边界（重要）：这里**不做权限判定**。哪些主体算数、闭包怎么展开、空集合怎么处理，
全部来自 `services/acl`；本模块只负责两件事：

1. 把主体集合格式化进表达式字符串（存储层语法）；
2. 用同一个集合在返回结果上做二次过滤（纵深防御）。

之所以要第 2 条：Milvus 侧的 ARRAY 表达式在不同版本/不同部署（Lite 与 Standalone）
上的行为不完全一致，而本机无法验证 Standalone。表达式写错的结果是「多返回了不该看见的
块」，且不会报错。检索层因此必须自己再判一遍——宁可漏，不可越权。

表达式的字符串拼接无法参数化，所以所有值都走白名单校验，不合规直接抛错。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from kb.vectorstore.schema import DENSE_FIELD, PRINCIPALS_FIELD, normalize_principals

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

#: 主体标识允许的字符：类型前缀、分隔符、数字 id 与 '*' 占位符。
#: 引号、反斜杠、括号一律不进表达式，避免把值写成语法。
_REF_PATTERN = re.compile(r"\A[A-Za-z_]+:[0-9*]+\Z")
_IDENTIFIER_PATTERN = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]*\Z")
_LITERAL_PATTERN = re.compile(r"\A[A-Za-z0-9._:\-]+\Z")


@dataclass(frozen=True)
class ChunkVisibility:
    """一次检索的可见性约束。字段为空表示「不加这一层限制」，而不是「限制为空集」。"""

    tenant_id: int
    principal_refs: tuple[str, ...]
    embedding_model: str | None = None
    kb_ids: tuple[int, ...] = ()
    exclude_document_ids: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        # 只校验，不改写 frozen 字段：需要规范化主体集合时走 build()
        if self.tenant_id <= 0:
            raise ValueError(f"tenant_id 非法：{self.tenant_id}")

    @classmethod
    def build(
        cls,
        *,
        tenant_id: int,
        principal_refs: Iterable[str],
        embedding_model: str | None = None,
        kb_ids: Sequence[int] = (),
        exclude_document_ids: Sequence[int] = (),
    ) -> ChunkVisibility:
        """唯一构造入口：先把主体集合规范化，再 frozen 实例化，避免就地修改。"""
        return cls(
            tenant_id=tenant_id,
            principal_refs=normalize_principals(principal_refs),
            embedding_model=embedding_model,
            kb_ids=tuple(kb_ids),
            exclude_document_ids=tuple(exclude_document_ids),
        )


def _quote_literal(value: str, *, what: str) -> str:
    if not _LITERAL_PATTERN.match(value):
        raise ValueError(f"{what} 含不允许的字符，拒绝进入表达式：{value!r}")
    return f'"{value}"'


def _ref_array(refs: Iterable[str]) -> str:
    rendered = ", ".join(_quote_principal(ref) for ref in refs)
    return f"[{rendered}]"


def is_safe_principal_ref(ref: str) -> bool:
    """这个主体串能不能进表达式。**判据只有这一处**，两侧共用。

    存在的理由不是「多一个工具函数」，而是拆掉一条已经量出来的分叉：检索层要在构造期把脏串
    判成 403（`retrieval/query.py:_validate_principal_refs`），拼表达式时这里再判一次成
    `ValueError`。两处各写判据时，**前一道闸比后一道松**就会把 403 变成 500——实测
    「`user:` 后跟全角一」过得了 `str.isdigit()`，过不了 `_REF_PATTERN`。那个 500 把排查方向
    指向 Milvus，而真相是「这个身份串不合法」。与 `acl/principals.py` 弃用 `isdigit()`
    改用 `_NUMERIC_REF` 是同一条教训的两个方向：这里收的是串，判据必须是字符集而不是「像不像数字」。

    先 `strip()` 再判：`_quote_principal` 实际拼的就是去空白后的那一份，两边看同一个值。
    """
    return bool(_REF_PATTERN.match(ref.strip()))


def _quote_principal(ref: str) -> str:
    cleaned = ref.strip()
    if not is_safe_principal_ref(cleaned):
        raise ValueError(f"主体标识不合规，拒绝拼进表达式：{ref!r}")
    return f'"{cleaned}"'


def visibility_expression(visibility: ChunkVisibility) -> str:
    """检索/删除共用的过滤表达式。

    主体集合为空时抛错而不是返回一个「恒真」或「恒假」的表达式：恒真是越权，
    恒假是查不到，两者都比报错难发现。调用方应在拿到空主体集合时就停止检索。
    """
    if not visibility.principal_refs:
        raise ValueError("主体集合为空，拒绝生成检索表达式")

    clauses = [
        f"tenant_id == {visibility.tenant_id}",
        f"array_contains_any({PRINCIPALS_FIELD}, {_ref_array(visibility.principal_refs)})",
        "is_active == true",
    ]
    if visibility.embedding_model is not None:
        model = _quote_literal(visibility.embedding_model, what="模型名")
        clauses.append(f"embedding_model == {model}")
    if visibility.kb_ids:
        clauses.append(_in_clause("kb_id", visibility.kb_ids))
    if visibility.exclude_document_ids:
        clauses.append(_not_in_clause("document_id", visibility.exclude_document_ids))

    return " and ".join(clauses)


def _validate_field(field_name: str) -> str:
    if not _IDENTIFIER_PATTERN.match(field_name):
        raise ValueError(f"字段名不合规：{field_name!r}")
    return field_name


def _in_clause(field_name: str, values: Iterable[int]) -> str:
    name = _validate_field(field_name)
    rendered = ", ".join(str(int(value)) for value in values)
    return f"{name} in [{rendered}]"


def _not_in_clause(field_name: str, values: Iterable[int]) -> str:
    name = _validate_field(field_name)
    rendered = ", ".join(str(int(value)) for value in values)
    return f"{name} not in [{rendered}]"


def is_visible(hit_principals: Iterable[str], visibility: ChunkVisibility) -> bool:
    """结果侧二次判定：命中行的主体集合与查询者有交集才算可见。

    缺 principals 字段视为**不可见**（fail-closed）。查询路径上少要一个字段就能
    绕过整个权限模型，因此这里不接受「字段没取所以跳过检查」。
    """
    allowed = set(visibility.principal_refs)
    if not allowed:
        return False
    present = {ref.strip() for ref in hit_principals if ref and ref.strip()}
    if not present:
        return False
    return not present.isdisjoint(allowed)


def enforce_visibility(
    rows: Sequence[Mapping[str, object]],
    visibility: ChunkVisibility,
) -> tuple[Mapping[str, object], ...]:
    """丢弃任何无法证实可见的行，并统计被丢弃的数量供上层告警。

    返回元组而非列表：调用方拿到的是新对象，不会把过滤结果再改回去。
    """
    kept = []
    for row in rows:
        principals = row.get(PRINCIPALS_FIELD)
        if not isinstance(principals, (list, tuple)):
            # 没带主体的行无法判定，一律丢弃
            continue
        if is_visible((str(item) for item in principals), visibility):
            kept.append(row)

    return tuple(kept)


def dropped_count(
    rows: Sequence[Mapping[str, object]],
    visibility: ChunkVisibility,
) -> int:
    """被二次过滤拦下的行数。非零就说明表达式与服务端行为不一致，需要告警。"""
    return len(rows) - len(enforce_visibility(rows, visibility))


def search_output_fields() -> tuple[str, ...]:
    """检索必须带回的字段：漏掉 principals 会让结果侧判定失去依据。"""
    return (PRINCIPALS_FIELD, DENSE_FIELD)


__all__ = [
    "ChunkVisibility",
    "dropped_count",
    "enforce_visibility",
    "is_safe_principal_ref",
    "is_visible",
    "search_output_fields",
    "visibility_expression",
]
