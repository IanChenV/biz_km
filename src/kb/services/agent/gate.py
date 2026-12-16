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

#: 落在「谁在问 / 能看哪些内容」这一语义上的**词根**。身份进 schema 就是把授权边界交给模型填：
#: `kb_search` 的 schema **只有一个 `query`**，多给一个 `kb_ids`，「他能不能看这篇」就由模型
#: 说了算。名单宁滥勿缺——误伤的代价是「换个参数名」，漏掉的代价是一次越权查询，两边不对称。
#:
#: `order` 与 `file` **刻意不在里面**：`order_id` 是**被查的对象**而不是「谁在问」，而定案 13
#: 破口 B 要的正是「模型可以填 order_id，归属由网关挡」。把它当身份词根拒掉，`order` 工具
#: 就没法按 id 查单了——这一条由用例钉住，改判要连着破口 B 一起看。
_IDENTITY_STEMS = (
    # 人：自建名册（本轮步 B'/C' 的身份源）里能唯一指到人的写法——`username` / `user_id` /
    # `login_name` / `employee_no` / `mobile` / `phone` / `email` 各档，2026-12-15 拿
    # `is_identity_name` 逐个现量全部命中；旧措辞点名的是「企微的 `userid` / `open_userid` /
    # `unionid`」，那一族随三家 IM 整族作废，而这几档词根因归一化（去分隔符与 casefold）本就
    # 覆盖它们，所以换的是主语不是名单。让「按别人的 id 查」在结构上不成立是这一组存在的理由。
    #
    # 同一次现量（2026-12-15 步 A'-3f）量到**未命中**的一族，其中六格已于 2026-12-16 步 B'
    # 补进下面的「凭据与会话坐标」那组；还剩两档在册不修，因为它们缺的不是词根而是别的通路：
    # 原句把这两档写作「属尚未落地的名册读端（步 C'）」，**2026-12-16 交付前复核否证**——
    # `display_name` 那一半随 C' 落地了（`services/roster/users.py` 写、`api/roster.py` 读），
    # 而 `principal_view` 从来不是名册读端的形状，它是 `ActorContext` 的现役字段
    # （`api/chat.py` / `api/identity.py`）。两档仍不扩表的理由换了一条且不比原来弱：
    # `display_name` 不唯一指人（重名合法），模型填它构不成冒名；`principal_view` 反过来
    # **比 `user_id` 更该拒**，但今天没有任何工具签名把它暴露成模型可填的参数，
    # 所以它是「有形状、无通路」——真暴露的那天要连用例一起判，不是今天偷偷扩容。
    # `runtime`——
    # 适配包的注入参数槽——归 `mcp.py:_RESERVED_ARGUMENTS` 自己拒（那条形状是「吞参数」不是
    # 「冒名」，报成身份字段会把修法指错地方）。
    # **词尾判据有一个结构性残留**，别把它读成名单已闭：`password_hash` / `cookie_value`
    # 这类「凭据 + 限定词」的写法仍然 False，因为 `endswith` 只看词尾而 `hash` / `value` 不在
    # 后缀表里。把限定词补进后缀表是**扩表**而不是改名——`content_hash` 一类会连着被拒，
    # 而那是完全正常的内容坐标。补哪几个要连着下一段那个误伤面一起现量，不在这一格顺手做。
    "user",
    "actor",
    "employee",
    "empl",
    "staff",
    "login",
    "workno",
    "workid",
    "operator",
    "creator",
    "owner",
    "submitter",
    "applicant",
    "approver",
    "member",
    "email",
    "phone",
    "mobile",
    # 凭据与会话坐标（2026-12-16 步 B' 补）：自建登录落地之前这些名字没有攻击面，落地之后
    # 「模型填一个会话 id 冒充另一个人的上下文」与「模型填一个 user_id」是同一件事的两种写法。
    # `emp` 补的是**今天就能过闸**的写法：表里有 `employee` / `empl` 没有 `emp`，于是
    # `empl_id` / `employee_id` / `staff_id` 命中而 `emp_id` / `empId` 不命中。
    #
    # 这六枚的误伤面是**现量**的，不是推测（判据：`uv run python -c` 逐个喂 `is_identity_name`，
    # 三枚生产工具的参数名是 `query` / `period` / `order_id`，加之前加之后都是 False）：
    # * `emp` 卷进 `temp` / `temp_id`（2026-12-15 步 A'-3f 那次模拟的唯一现实误伤，
    #   当时结论是「三字母不算宽」；`attempt` / `ramp` 都**不**被卷进来）。
    # * `token` 卷进分页与预算那一族：`page_token` / `next_page_token` / `max_tokens` /
    #   `token_type`（后缀表里有 `type`）全部变 True。这一族不是假阳性，是**真误伤**——
    #   一个外部 server 的翻页参数与「谁在问」无关。
    #
    # 为什么仍然补：今天这些名字只有一个通路能进 schema，就是 `mcp.py` 的桥，而它默认全拒
    # （`AGENT_MCP_ALLOWED_TOOLS=""`）⇒ **仓内没有任何现役工具会被这六枚拒掉**。将来真接第一个
    # MCP server 时撞上了，代价是整枚工具注册不上并**当场炸**（`_convert` 的 `ValueError` 不吞），
    # 而不是静默放过——与「误伤的代价是换个参数名，漏掉的代价是一次越权查询」那条不对称同向。
    # 但**别把出路写成排除串**：`token` 词根加一枚「除了 `*_page_token`」的例外，就是在
    # `is_identity_name` 之外长出第二份判据（口径 1 那条「一份真值」的纪律同样管这份名单）。
    "session",
    "cookie",
    "token",
    "password",
    "credential",
    "emp",
    # 租户与组织：跨租户越权与「查错部门」都在这里。
    "tenant",
    "org",
    "corp",
    "company",
    "department",
    "dept",
    # 授权与可见性：`scope` / `visibility` 看着像检索调参，实际是「放开给谁看」。
    "principal",
    "role",
    "permission",
    "privilege",
    "visibility",
    "scope",
    "audience",
    # 库与文档坐标：它们决定「看哪些内容」，与身份同罪。
    "kb",
    "knowledgebase",
    "document",
    "doc",
    "version",
    "label",
    "chunk",
)

#: 挂在词根**尾部**的派生形。复数必须在里面：`operator_ids` 与 `knowledge_bases` 是真实世界
#: 最常见的两种写法，而逐个字面量的名单永远慢复数一步——`operator` 在册、`operatorid` 在册，
#: `operator_ids` 偏偏是漏的那一个，且不报错。后缀表把这一族一次性闭掉。
_IDENTITY_SUFFIXES = (
    "",
    "s",
    "id",
    "ids",
    "no",
    "nos",
    "key",
    "keys",
    "name",
    "names",
    "ref",
    "refs",
    "type",
    "types",
    "flag",
    "flags",
    "list",
    "lists",
)

#: 只能按**整名**命中的短形。它们不进词根表是有意的：`uid` 若按 `endswith` 判，`guid` 与
#: `fluid` 会一起被拒；`openid` 一类拆成 `open` + `id` 就得让 `open` 这个普通动词进词根。
_IDENTITY_EXACT = frozenset(
    {
        "uid",
        "openid",
        "unionid",
        "openuserid",
        "isadmin",
        "isowner",
        "myorders",
        "myexpenses",
    }
)

#: 按**子串**命中的片段：语义太窄，出现在任何位置都只可能是在表达身份或冒名，而它们常常不在
#: 词尾（`admin_override` 的尾部是 `override`，按 `endswith` 判就漏了）。
_IDENTITY_MARKERS = ("admin", "impersonat", "behalf", "asuser", "actas")


def canonical(name: str) -> str:
    """比对用的规范形。只用于比对，不改写存下来的名字（口径 1）。"""
    return _NON_ALNUM.sub("", unicodedata.normalize("NFKC", str(name)).casefold())


def is_identity_name(name: str) -> bool:
    """这个名字是不是在试图表达「谁」或「能看哪些」。

    三档判据各有不可替代的一档：整名（短形）、词尾（词根加后缀）、子串（冒名片段）。

    归一后为空串的名字（`"_"` / `"报销"`）在这里返回 False，**不是因为有一道显式空名检查**，
    而是因为三档都比的是非空串：`_IDENTITY_EXACT` 与 `_IDENTITY_MARKERS` 里没有空串，而
    `folded.endswith(stem + suffix)` 里每个 `stem + suffix` 都非空（后缀表虽含 `""`，词根表
    不含）。「没有空模式」由 `test_no_pattern_is_empty_so_an_anonymous_name_is_not_an_identity`
    钉住——那才是这条判据成立的前提。方向也要记着：真塞进一个空模式，`endswith("")` 对**一切**
    名字成立，那是把 `query` 也报成身份字段的过度拒绝，不是放过越权。因此这里不加防御性的空名
    早退：它今天挡不住任何形状，只会让读代码的人以为空名另有说法。空名由 `check_identifier` 拒。
    """
    folded = canonical(name)
    if folded in _IDENTITY_EXACT:
        return True
    if any(marker in folded for marker in _IDENTITY_MARKERS):
        return True
    return any(
        folded.endswith(stem + suffix) for stem in _IDENTITY_STEMS for suffix in _IDENTITY_SUFFIXES
    )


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
