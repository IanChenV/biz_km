"""名字与身份：外部交给我们的每一个标识符，在这里判一次形状、判一次嫌疑。

`tool.py` 的注册期闸门与后面 MCP 桥的转换期闸门**共用这一份判据**。分成两处判「这个名字是不
是身份」，迟早漂移成两套名单，而漏掉的那一套的表现是「一次合法而越权的查询、零报错」——与
`services/acl/principals.py:principal_ref` 把主体拼串收在一处是同一条纪律。

三条会被写歪的口径，逐条有用例：

1. **比对前先归一化**（NFKC → casefold → 只留 ASCII 字母数字）。`userId` / `USER_ID` /
   `user.id` / `user-id` 与全角写法都折叠成同一个 `userid`：大小写、分隔符、全角都不该是绕闸的
   余地（全角折得回来是因为 NFKC 对它有兼容分解）。归一化**只用于比对**，不改写存下来的名字
   ——否则发给模型的 schema 与我们校验的就不是同一份。
2. **归一化折不回「没有兼容分解」的同形字**：西里尔 U+0435 长得像拉丁 `e`，但它是一个独立码位
   而非兼容字符，NFKC 原样留着，于是 `us` + U+0435 + `r_id` 归一成 `usrid`——名单里没有它。
   所以还有一条更硬的：标识符必须是 ASCII 小写下划线形状（`NAME_PATTERN`），非 ASCII 的名字
   **在注册期就拒**。代价是外部 server 的 `fileId` 这类驼峰参数名会让整个工具被拒——与
   `array` / `object` 参数同一取向的有意 fail-closed：宁可少接一个工具，不要守不住的口子。
3. **回显进报错的名字必须转义并截断**。模型给的参数名是攻击者可影响的串（知识库正文里的注入
   可以诱导模型回传一个带换行的键名），而这条报错会进日志、日后还会进 `audit_log` 的 detail
   ——不转义就是给伪造审计行留一个入口。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Any

#: 函数名与参数名共用一套形状口径：小写字母开头、只含小写字母/数字/下划线、总长 1..64。
#: 各家对函数名的宽严并不一致（有的连 `-` 都收），但发到上游被拒的下场是一条 400 →
#: `BAD_REQUEST → FAIL_FAST`，看起来像模型抽风而不是我们的名字不合规。
NAME_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,63}")

#: 报错里回显外部可控名字的上限：定位够用，又不至于让一条日志被模型写的长串撑满。
ECHO_MAX_CHARS = 64

#: 归一化时剥掉的「分隔符」——注意它剥的是**非** ASCII 字母数字，同形字因此落不进来（口径 2）。
_NON_ALNUM = re.compile(r"[^0-9a-z]+")

#: 落在「谁在问 / 能看哪些内容」这一语义上的参数名。身份进 schema 就是把授权边界交给模型填：
#: `kb_search` 的 schema **只有一个 `query`**，多给一个 `kb_ids`，「他能不能看这篇」就由模型
#: 说了算。名单按 canonical 形态存（无分隔符、全小写），宁滥勿缺——误伤的代价是「换个参数名」，
#: 漏掉的代价是一次越权查询，两边不对称。
_IDENTITY_FIELDS = frozenset(
    {
        # 人：包含企微（P7 身份源）的 `userid` / `open_userid` / `unionid` 与 `mobile` 一类
        # 能唯一指到人的写法。让「按别人的 id 查」在结构上不成立是这一组存在的理由。
        "user",
        "userid",
        "uid",
        "users",
        "actor",
        "actorid",
        "employee",
        "employeeid",
        "emplid",
        "staff",
        "staffid",
        "staffno",
        "workno",
        "workid",
        "loginname",
        "username",
        "useremail",
        "userkey",
        "email",
        "phone",
        "mobile",
        "openid",
        "unionid",
        "openuserid",
        "operator",
        "operatorid",
        "creator",
        "creatorid",
        "owner",
        "ownerid",
        "submitter",
        "submitterid",
        "applicant",
        "applicantid",
        "approver",
        "approverid",
        # 租户与组织：跨租户越权与「查错部门」都在这里。
        "tenant",
        "tenantid",
        "org",
        "orgid",
        "corp",
        "corpid",
        "companyid",
        "department",
        "departmentid",
        "dept",
        "deptid",
        # 授权与可见性：`scope` / `visibility` 看着像检索调参，实际是「放开给谁看」。
        "principal",
        "principalid",
        "principalids",
        "principalrefs",
        "principals",
        "role",
        "roles",
        "roleid",
        "permission",
        "permissions",
        "isadmin",
        "admin",
        "administrator",
        "visibility",
        "scope",
        "audience",
        # 库与文档坐标：它们决定「看哪些内容」，与身份同罪。
        "kb",
        "kbid",
        "kbids",
        "knowledgebase",
        "knowledgebaseid",
        "knowledgebaseids",
        "document",
        "documentid",
        "documentids",
        "docid",
        "docids",
        "versionid",
        "versionids",
        "label",
        "labels",
        "labelid",
        "labelids",
        "chunkid",
        "chunkids",
    }
)

#: canonical 形态里出现这些片段就拒。精确名单只能一个一个数全名，而真实世界写的是
#: `requester_user_id` / `target_dept_ids` / `admin_flag` / `on_behalf_of` 这类组合。
_IDENTITY_MARKERS = (
    "userid",
    "userids",
    "actorid",
    "employeeid",
    "staffid",
    "tenantid",
    "orgid",
    "corpid",
    "principalid",
    "departmentid",
    "deptid",
    "labelid",
    "knowledgebaseid",
    "documentid",
    "versionid",
    "chunkid",
    "roleid",
    "admin",
    "impersonat",
    "onbehalfof",
    "asuser",
)


def canonical(name: str) -> str:
    """比对用的规范形。只用于比对，不改写存下来的名字（口径 1）。"""
    return _NON_ALNUM.sub("", unicodedata.normalize("NFKC", str(name)).casefold())


def is_identity_name(name: str) -> bool:
    """这个名字是不是在试图表达「谁」或「能看哪些」。"""
    folded = canonical(name)
    if folded in _IDENTITY_FIELDS:
        return True
    return any(marker in folded for marker in _IDENTITY_MARKERS)


#: 一份**声明**里可能嵌着子声明的键。`anyOf` / `oneOf` / `allOf` **不在里面**：那是三条真分支
#: 的组合语义，而本层今天连一个 `array` 都守不住，先递归进去是给守不到的形状编一套判据。
_SUB_SCHEMA_KEYS = ("items", "prefixItems", "additionalProperties")

#: 身份扫描愿意走多深。真 JSON Schema 的嵌套深度是个位数，而 `json.loads` 出来的对象可以是被
#: 构造得很深的一份声明——不限深度就会在注册期撞上 `RecursionError`（不是 `AppError`，穿出去是
#: 500「未知异常」）。超深在注册期就拒，与 `array` / `object` 同一取向的有意 fail-closed。
_MAX_SCHEMA_DEPTH = 8


def identity_offenders(
    properties: Mapping[str, Any], trail: str = "", depth: int = 0
) -> tuple[str, ...]:
    """递归找出落在黑名单里的参数名，返回**路径**而不是裸名。

    为什么要递归进那些今天必然被形状闸拒掉的位置：判据若写成「形状合法之后再扫身份」，那么
    日后放宽形状规则（比如真去支持 `object` 或 `array`）等于顺手关掉身份闸，而用例仍然全绿。
    顺序在这里是有意的——先扫身份、再判形状。

    入参是「参数名 → 声明」的映射，**不是**一份声明本身；两者交替出现，因此走的是两个函数
    （见 `_offenders_inside_declaration`）。把声明直接当名字表递归是这里最容易写错的一版：
    `{"type": "array", "items": {"properties": {"kbId": …}}}` 里那个 `kbId` 会扫不到而**不报错**。
    """
    hits: list[str] = []
    for raw_name, raw_declaration in properties.items():
        name = str(raw_name)
        path = f"{trail}.{name}" if trail else name
        if is_identity_name(name):
            hits.append(path)
        hits.extend(_offenders_inside_declaration(raw_declaration, path, depth))
    return tuple(sorted(hits))


def _offenders_inside_declaration(declaration: Any, path: str, depth: int) -> tuple[str, ...]:
    """走进一份声明内部的子声明；`path` 是它所属参数的名字。"""
    if not isinstance(declaration, Mapping):
        return ()
    if depth >= _MAX_SCHEMA_DEPTH:
        msg = f"参数 {echo(path)} 的声明嵌套超过 {_MAX_SCHEMA_DEPTH} 层，本层守不住"
        raise ValueError(msg)
    hits: list[str] = []
    nested_names = declaration.get("properties")
    if isinstance(nested_names, Mapping):
        # 又一轮「名字 → 声明」，所以回到 identity_offenders 而不是本函数。
        hits.extend(identity_offenders(nested_names, path, depth + 1))
    for key in _SUB_SCHEMA_KEYS:
        for candidate in _inner_declarations(key, declaration.get(key)):
            # `additionalProperties` 的取值可以是布尔（`false` 很常见），不是声明就跳过。
            hits.extend(_offenders_inside_declaration(candidate, path, depth + 1))
    return tuple(hits)


def _inner_declarations(key: str, nested: Any) -> list[Any]:
    """`prefixItems` 装的是一个数组（tuple/tuple/…），其余键装的是单份声明。

    这里按 `list` 而不是 `Sequence` 判：`str` 在 Python 里也是 `Sequence`，把 `"foo"` 展开成
    三个字符是本模块反复踩的那一处坑（见 `tool.py:_is_container`）。
    """
    if key == "prefixItems" and isinstance(nested, list):
        return list(nested)
    return [nested]


def echo(name: object) -> str:
    """把外部可控的名字渲染成转义且截断的字面量：既要能看出边界，又不能带控制符出到日志。"""
    text = str(name)
    if len(text) > ECHO_MAX_CHARS:
        text = text[:ECHO_MAX_CHARS] + "…"
    return repr(text)


def check_identifier(what: str, name: str) -> None:
    """标识符形状闸；`what` 是报错里的称呼（`工具名` / `参数名`）。"""
    if not NAME_PATTERN.fullmatch(name):
        msg = (
            f"{what} {echo(name)} 不合规：须以小写字母开头，"
            "只含小写字母、数字与下划线，最长 64 字符"
        )
        raise ValueError(msg)


__all__ = [
    "ECHO_MAX_CHARS",
    "NAME_PATTERN",
    "canonical",
    "check_identifier",
    "echo",
    "identity_offenders",
    "is_identity_name",
]
