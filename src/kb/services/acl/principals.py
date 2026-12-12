"""ACL 主体标识的唯一口径，以及文档侧生效主体集的计算。

为什么单独一个模块：`document_acl` 用 (principal_type, principal_ref) **两列**
描述一个主体，而 Milvus 的权限字段是**一个字符串**数组。两侧各自拼接迟早会写成
`department:12` 与 `dept:12`，结果不是报错而是「所有人都查不到」——静默失效的
越权防线比没有防线更难发现。拼接与解析只允许走这里的函数。

调用点不得自行拼 f-string，也不得在这里之外再实现一份判定。同样**不得在这里之外再实现
一份形状收紧**：`principal_ref` 是主体标识的唯一闸门，读侧（`index_state`）与查询侧
（`retrieval`）都只调用它、由各自的处置策略决定「报错」还是「丢一条」。在下游另补一道收紧
会造出两套口径，而两套都不报错的那一侧才是漏的那个。

主体存符号不存展开：文档侧只写「归属部门 12」，用户侧在查询时由闭包表展开成
「我属于 12 的子树」。因此组织树变动不触碰向量库，只有文档侧事实变化才重算，
触发点见 AclTrigger。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from kb.db.models.acl import EVERYONE_REF, PRINCIPAL_REF_MAX_LENGTH
from kb.db.models.enums import AclLevel, AclSource, PrincipalType

PRINCIPAL_SEPARATOR = ":"
#: 主体标识的唯一合法形状：纯 ASCII 十进制。见 `principal_ref` 为何不用 `str.isdigit()`。
#: 允许一个前导负号**不是**放行负数——负数要落到「必须是正整数」那条报错上，
#: 而不是「这不是数值」：`-3` 看起来就是数值，报成后者会把运维指向错的那一侧。
_NUMERIC_REF = re.compile(r"\A-?[0-9]+\Z")
#: EVERYONE 的占位标识只在 models/acl.py 定义一次（EVERYONE_REF），这里不复制

#: `effective_document_principals` 在「算出来是空集」时的报错前缀，是一个**跨模块哨件**而不是
#: 文案：`materialize._resolve` 靠它把「无人可见」（裁决：清表 + 摘索引行，正常结果）与
#: 「拼串函数被改坏」（异常穿出，作业该重试）分开。两边都 import 同一个常量，所以改文案会
#: 当场炸一条用例，而不是让物化侧静默走进 emptied 分支、把一篇有主的文档从索引里摘掉。
#: 匹配用 `startswith` 而不是全等——后半截带 level / owner_dept 的现场值，是给运维看的。
NO_PRINCIPAL_REASON = "文档没有生效主体"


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
    """该触发点是否会**碰到存储**（重写物化授权或同步向量索引）。

    名字里的「rewrite」指索引那一侧，不是 `document_acl` 那一侧——口径与
    `recompute.py:PLAN_TABLE` 的 `touches_stores` 一致（rewrite **或** sync）。
    所以 `VERSION_ACTIVATED` 为真：它不重算主体集，只让新版本那批行放行，而那一步必须
    跟着索引走。想区分「要不要重算 document_acl」请读 `RecomputePlan.rewrite_document_acl`，
    别把这里当它——两者只在四个文档触发点上重合。

    本函数今天只有测试与分类核对在用（派发走 `plan_for`），保留它是为了让「新触发点漏归类」
    在 `test_trigger_classification_is_exhaustive` 上有地方炸。
    """
    return trigger in INDEX_REWRITING_TRIGGERS


def principal_ref(kind: PrincipalType, ref: int | str | None = None) -> str:
    """拼出唯一的主体标识：`<类型>:<十进制正整数>`，`everyone` 例外（占位符 `*`）。

    **user / department / label 的标识一律是数值 id，并且在这里被归一化成最简十进制写法。**
    两件事各自挡一种静默失败，都不能省：

    - *只收数值*：`document_acl` 与 Milvus 的 ARRAY 存的都是这个串，而查询侧
      （`retrieval/principals.py`）永远从整数列展开出 `label:7`。一个 slug 型 ref 能物化、
      能进索引、**永远召不回**——不报错，只是那篇文档对所有人失踪。列注释
      （`db/models/acl.py` 的 `AclGrant.principal_ref`）早就写明「存 slug 会让改名等于悄悄
      收权」，这里是让代码追上它。
    - *归一化*：`"007"` 与 `"7"` 必须落成同一个串。两串就是两个主体，同一部门的一半文档
      能召回、另一半不能，而 `acl_version` 跟着分裂成两个，重算闸看不出少了什么。选择归一
      而不是拒收，是因为库里那一行的语义没有歧义，拒收只会让整篇文档的索引同步停在 409 上
      （`read_acl_index_state` 一条读不懂就整体冲突）；归一之后下一轮重算自然把两行并成一行。

    判据用 `_NUMERIC_REF` 而不是 `str.isdigit()`：后者对全角数字（U+FF11 U+FF12）与
    阿拉伯-印度数字（U+0667）返回 True，而 `vectorstore/filters.py:29` 的表达式白名单不认
    ——放过一次只是把错误从拼串处挪到表达式处，更晚也更难归因。写码位而不是写字面量：
    后者在源码里与 ASCII 数字几乎看不出区别，正是这条规则要防的东西。
    `bool` 单独挡：它是 `int` 的子类，
    不挡就会把 `True` 拼成合法而错误的 `user:1`（与 `handlers.py:require_job_id` 同一口径）。

    报错文本带着收到的原值：调用方（`index_state._composed_ref`、
    `retrieval/citations_rows._compose_principal`）都负责把它折成不回显原文的形状，
    不在这里做脱敏。
    """
    if kind is PrincipalType.EVERYONE:
        if ref not in (None, EVERYONE_REF):
            raise ValueError(f"everyone 主体不接受标识，收到 {ref!r}")
        return f"{PrincipalType.EVERYONE.value}{PRINCIPAL_SEPARATOR}{EVERYONE_REF}"
    if ref is None or (isinstance(ref, str) and ref.strip() == ""):
        raise ValueError(f"{kind.value} 主体必须有标识")
    if isinstance(ref, bool) or not isinstance(ref, int | str):
        raise ValueError(f"{kind.value} 主体标识必须是数值 id，收到 {ref!r}")
    text = str(ref)
    if not _NUMERIC_REF.match(text):
        raise ValueError(f"{kind.value} 主体标识必须是数值 id，收到 {ref!r}")
    identity = int(text)
    if identity <= 0:
        raise ValueError(f"{kind.value} 主体标识必须是正整数，收到 {ref!r}")
    value = f"{kind.value}{PRINCIPAL_SEPARATOR}{identity}"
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
    """一条生效主体。

    `source` 记的是「这条主体**为什么**在集合里」（档位基线还是显式授权），不是「这一行归
    谁管」——重算不按它分批删（见 `materialize._align`），所以档位调整后显式授权盖住基线的
    那一条会留成 GRANT 而不是被顺手撤掉。撤权的唯一路径是删 `acl_grant` 行。
    """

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

    这里只**算**，不决定空集该怎么处置：抛出的是带 `NO_PRINCIPAL_REASON` 前缀的 `ValueError`，
    由调用方分辨「无人可见」（物化侧的清表分支）与「参数本身不对」。别在这里改成返回空元组
    ——查询侧与物化侧对空集的处理相反（前者当冲突，后者当收权），一个返回值没法同时喂两边。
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
            f"{NO_PRINCIPAL_REASON}（level={inp.acl_level.value}, "
            f"owner_dept={inp.owner_dept_id}）：请补归属部门或显式授权，不要让文档静默不可见"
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
