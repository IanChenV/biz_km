"""ACL 主体标识的唯一口径，以及文档侧生效主体集的计算。

为什么单独一个模块：`document_acl` 用 (principal_type, principal_ref) **两列**
描述一个主体，而 Milvus 的权限字段是**一个字符串**数组。两侧各自拼接迟早会写成
`department:12` 与 `dept:12`，结果不是报错而是「所有人都查不到」——静默失效的
越权防线比没有防线更难发现。拼接与解析只允许走这里的函数。

调用点不得自行拼 f-string，也不得在这里之外再实现一份判定。

主体存符号不存展开：文档侧只写「归属部门 12」，用户侧在查询时由闭包表展开成
「我属于 12 的子树」。因此组织树变动不触碰向量库，只有文档侧事实变化才重算，
触发点见 AclTrigger。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from kb.db.models.acl import EVERYONE_REF, PRINCIPAL_REF_MAX_LENGTH
from kb.db.models.enums import AclLevel, AclSource, PrincipalType

PRINCIPAL_SEPARATOR = ":"
#: EVERYONE 的占位标识只在 models/acl.py 定义一次（EVERYONE_REF），这里不复制


class AclTrigger(StrEnum):
    """可能改变可见性的事件。

    分两类是因为代价差一个数量级：一类要重写 document_acl 并同步 Milvus，
    另一类只要让查询期的用户主体缓存失效。把它们混成一个「全量重算」，
    等于每次有人调岗就重写整个向量库。
    """

    #: —— 需要重算并同步索引 ——
    DOCUMENT_LEVEL_CHANGED = "document_level_changed"
    DOCUMENT_OWNER_DEPT_CHANGED = "document_owner_dept_changed"
    GRANT_ADDED = "grant_added"
    GRANT_REVOKED = "grant_revoked"
    VERSION_ACTIVATED = "version_activated"
    #: —— 只让查询期缓存失效，索引不动 ——
    DEPARTMENT_MOVED = "department_moved"
    USER_MEMBERSHIP_CHANGED = "user_membership_changed"
    LABEL_MEMBERSHIP_CHANGED = "label_membership_changed"
    USER_LEFT = "user_left"


#: 会触碰 document_acl 与向量库的触发点，集中一处便于 worker 分流
INDEX_REWRITING_TRIGGERS: frozenset[AclTrigger] = frozenset(
    {
        AclTrigger.DOCUMENT_LEVEL_CHANGED,
        AclTrigger.DOCUMENT_OWNER_DEPT_CHANGED,
        AclTrigger.GRANT_ADDED,
        AclTrigger.GRANT_REVOKED,
        AclTrigger.VERSION_ACTIVATED,
    }
)


def needs_index_rewrite(trigger: AclTrigger) -> bool:
    """该触发点是否需要重写物化授权并同步向量索引。"""
    return trigger in INDEX_REWRITING_TRIGGERS


def principal_ref(kind: PrincipalType, ref: int | str | None = None) -> str:
    """拼出唯一的主体标识。"""
    if kind is PrincipalType.EVERYONE:
        if ref not in (None, EVERYONE_REF):
            raise ValueError(f"everyone 主体不接受标识，收到 {ref!r}")
        return f"{PrincipalType.EVERYONE.value}{PRINCIPAL_SEPARATOR}{EVERYONE_REF}"
    if ref is None or str(ref).strip() == "":
        raise ValueError(f"{kind.value} 主体必须有标识")
    value = f"{kind.value}{PRINCIPAL_SEPARATOR}{ref}"
    if len(value) > PRINCIPAL_REF_MAX_LENGTH:
        raise ValueError(f"主体标识超长（>{PRINCIPAL_REF_MAX_LENGTH}）：{value!r}")
    return value


def parse_principal_ref(value: str) -> tuple[PrincipalType, str]:
    """反解主体标识。用于把 document_acl 的行还原成 (type, ref) 两列。"""
    kind_text, separator, rest = value.partition(PRINCIPAL_SEPARATOR)
    if not separator:
        raise ValueError(f"主体标识缺少 {PRINCIPAL_SEPARATOR} 分隔符：{value!r}")
    try:
        kind = PrincipalType(kind_text)
    except ValueError as exc:
        raise ValueError(f"未知的主体类型：{kind_text!r}") from exc
    return kind, rest


@dataclass(frozen=True)
class AclEntry:
    """一条生效主体。source 决定重算时能不能整批替换它。"""

    ref: str
    source: AclSource


@dataclass(frozen=True)
class DocumentAclInput:
    """重算的输入快照。全部来自已落库的事实，调用方负责查出来传进来。"""

    acl_level: AclLevel
    grants: tuple[tuple[PrincipalType, str], ...] = ()
    owner_user_id: int | None = None
    owner_dept_id: int | None = None


def effective_document_principals(inp: DocumentAclInput) -> tuple[AclEntry, ...]:
    """算出一个文档的生效主体集。

    三条规则，都是「不写下来就会被写错」的：

    1. 档位给基线，授权只做加法。收回可见性靠改档位，不靠删授权——删一个
       从未存在的 grant 不该让文档消失。
    2. 同一主体既来自档位又来自显式授权时记为 GRANT：显式意图要能活过档位调整，
       否则改一次 acl_level 会顺手撤掉管理员单独开的那条形。
    3. 解析结果为空即失败。零主体文档永远检索不到，那是数据错误，不是安全策略；
       让它抛出来，比让文档静默失踪更容易在任务日志里看到。
    """
    level_refs: set[str] = set()
    if inp.acl_level is AclLevel.PUBLIC:
        level_refs.add(principal_ref(PrincipalType.EVERYONE))
    else:
        if inp.acl_level is AclLevel.DEPARTMENT and inp.owner_dept_id is not None:
            level_refs.add(principal_ref(PrincipalType.DEPARTMENT, inp.owner_dept_id))
        # DEPARTMENT 的归属部门为空时不兜底成「全员」：范围只能收窄，不能放宽
        if inp.owner_user_id is not None:
            # 非全员档下作者总能看见自己的文档，与 acl_level 无关
            level_refs.add(principal_ref(PrincipalType.USER, inp.owner_user_id))

    grant_refs = {principal_ref(kind, ref) for kind, ref in inp.grants}
    refs = level_refs | grant_refs
    if not refs:
        raise ValueError(
            f"文档没有生效主体（level={inp.acl_level.value}, owner_dept={inp.owner_dept_id}）："
            "请补归属部门或显式授权，不要让文档静默不可见"
        )

    return tuple(
        sorted(
            (
                AclEntry(ref=ref, source=AclSource.GRANT if ref in grant_refs else AclSource.LEVEL)
                for ref in refs
            ),
            key=lambda entry: entry.ref,
        )
    )


def user_principal_refs(
    *,
    user_id: int,
    dept_ids: tuple[int, ...] = (),
    label_ids: tuple[int, ...] = (),
) -> frozenset[str]:
    """用户侧主体集合。

    `dept_ids` 必须是**祖先链**（含自身部门），由调用方走 department_closure 取；
    这里不做展开，因为展开一次就要 join，而这个函数要出现在每次检索上。
    `label_ids` 同理，包含本人直挂标签与祖先部门携带的标签。
    """
    refs = {principal_ref(PrincipalType.USER, user_id)}
    refs.update(principal_ref(PrincipalType.DEPARTMENT, dept_id) for dept_id in dept_ids)
    refs.update(principal_ref(PrincipalType.LABEL, label_id) for label_id in label_ids)
    return frozenset(refs)
