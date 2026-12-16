"""名字闸：身份判定在归一化之后，标识符形状在 ASCII 之内。

这一层挡的是「同一个意思换个写法」。身份黑名单若只比 lower 后的整名，`userId` / `user-id` /
企微的 `open_userid` 全部是合法参数名，而 `select` 只拦**未声明**的键——声明过的身份参数照发到
工具，定案「身份绝不来自模型」在这条路上完全失效。外部 MCP server 的 schema 由对方写，JSON
Schema 生态的主流命名正是 camelCase，所以这不是边角。

两条互相独立的防线，缺一条就漏：

1. **归一化比对**：NFKC → casefold → 只留 ASCII 字母数字，把大小写、分隔符与全角的余地抹掉。
2. **ASCII 形状闸**：归一化折不回**没有兼容分解**的同形字——西里尔 U+0435 的码位不是拉丁 `e`，
   被当成分隔符吃掉，于是 `us` + U+0435 + `r_id` 归一成 `usrid`，名单里没有。所以非 ASCII 的
   名字直接拒——与 `array` / `object` 同一取向的有意 fail-closed。

`echo` 是第三条：报错里的名字是模型可影响的串，而这条报错会进日志与 `audit_log` 的 detail。
"""

from __future__ import annotations

from typing import Any

import pytest

from kb.services.agent import gate as gate_module
from kb.services.agent.gate import (
    ECHO_MAX_CHARS,
    canonical,
    check_identifier,
    echo,
    identity_offenders,
    is_identity_name,
)


def test_case_and_separators_fold_to_the_same_form() -> None:
    """`userId` 与 `user_id` 必须是同一个词：否则闸挡的是写法而不是意思。"""
    # 全角写法走码位转义而不是字面量：字面量会被 ruff 的同形字检查（RUF001/RUF002）拦下，
    # 而那条检查要留给下面真需要写字面同形字的地方。U+FF35/FF33/FF25/FF32 即 USER 的全角形。
    fullwidth = "\uff35\uff33\uff25\uff32_id"
    forms = [
        "userId",
        "USER_ID",
        "user-id",
        "user.id",
        "user  id",
        "user_id",
        " userid ",
        fullwidth,
    ]

    assert {canonical(form) for form in forms} == {"userid"}
    # 正对照：归一化不是把一切压成空串。
    assert canonical("query") == "query"


@pytest.mark.parametrize(
    "name",
    [
        "user_id",
        "userId",
        "USER_ID",
        "userid",
        "open_userid",
        "tenant_id",
        "tenantId",
        "deptId",
        "department_ids",
        "isAdmin",
        "is_admin",
        "knowledgeBaseId",
        "kb_ids",
        "document_id",
        "version_id",
        "principalRefs",
        "employee_id",
        "employeeId",
        "staffNo",
        "on_behalf_of",
        "requester_user_id",
        "target_dept_ids",
        "admin_flag",
        "role",
        "ROLES",
        "scope",
        "visibility",
        "labels",
        "email",
        "mobile",
        "unionid",
    ],
)
def test_a_name_that_means_who_is_refused_in_any_spelling(name: str) -> None:
    assert is_identity_name(name) is True


@pytest.mark.parametrize(
    "name",
    [
        "query",
        "period",
        "month",
        "months",
        "start_date",
        "end_date",
        "order_id",
        "file_id",
        "status",
        "page_size",
        "keyword",
        "categories",
        "departure_city",
        "arrival_city",
        "airline",
        "cabin_class",
        "top_n",
    ],
)
def test_a_name_that_means_what_to_look_for_passes(name: str) -> None:
    """正对照：扫描不是「凡是带下划线的都拒」。误伤会让第一个真工具就注册不上。"""
    assert is_identity_name(name) is False


@pytest.mark.parametrize(
    "name",
    [
        # 派生形：复数、`_ids`、`_no`、`_key`、`_name`、`_ref`、`_type`、`_flag`、`_list`。
        # 这一批是「逐个字面量」名单必然漏的那一族——`operator` 在册、`operatorid` 在册，
        # `operator_ids` 偏偏不在，而它不报错就是一次合法的越权查询。
        "operator_ids",
        "knowledge_bases",
        "documents",
        "versions",
        "chunks",
        "staff_names",
        "owner_no",
        "approver_key",
        "user_refs",
        "dept_type",
        "tenant_flag",
        "kb_list",
        "role_names",
        "member_id",
        "permission_type",
        "document_list",
        "applicant",
        "privilege",
        "audience",
        # 子串档：不在词尾的冒名写法，按 `endswith` 判就漏了。
        "admin_override",
        "impersonate_as",
        "behalf_of_user",
        "act_as",
    ],
)
def test_a_derived_spelling_of_an_identity_field_is_also_refused(name: str) -> None:
    assert is_identity_name(name) is True


#: 步 B'（2026-12-16）补进来的六枚：凭据与会话坐标 + 名册里指到人的第三种写法。
#: 它们**在名单里**这件事本身要用例钉——上面那条按 `_IDENTITY_STEMS` 遍历的用例摘掉一枚词根
#: 也不会红（它遍历的就是那张表），所以「在册」必须按字面量断。
_CREDENTIAL_STEMS = ("session", "cookie", "token", "password", "credential", "emp")


@pytest.mark.parametrize(
    "name",
    [
        "session_id",
        "sessionId",
        "SESSION_ID",
        "session",
        "session_key",
        "cookie",
        "csrf_token",
        "access_token",
        "refresh_token",
        "password",
        "password_no",
        "credentials",
        "emp_id",
        "empId",
    ],
)
def test_a_credential_or_session_coordinate_is_refused(name: str) -> None:
    """B' 之后这些名字第一次有真实攻击面：会话 id 与 user_id 是同件事的两种写法。"""
    assert is_identity_name(name) is True


@pytest.mark.parametrize("stem", _CREDENTIAL_STEMS)
def test_the_credential_stems_are_in_the_table_not_just_in_the_prose(stem: str) -> None:
    """这一族必须是**词根**而非字面量清单：`{stem}_ids` 与驼峰写法一起被拒。

    `gate.py` 的注释里那六枚名字与这条断言是两处真值——所以这一条按模块常量比：把词根从表里
    摘掉，这里红，而不是只剩注释在说它存在。
    """
    assert stem in gate_module._IDENTITY_STEMS
    assert is_identity_name(stem) is True
    assert is_identity_name(f"{stem}_id") is True
    assert is_identity_name(f"{stem}Id") is True
    assert is_identity_name(f"{stem}_ids") is True


def test_the_credential_stems_carry_measured_collateral_and_it_is_written_down() -> None:
    """`emp` 与 `token` 的误伤是**现量**，不是「大概会伤到」。

    `temp` / `temp_id` 走 `emp` + 空后缀与 `id` 后缀；`page_token` / `next_page_token` /
    `max_tokens` / `token_type` 走 `token` + 空后缀、`s` 与 `type` 后缀。这些名字与「谁在问」
    无关，属于有意 fail-closed 那一族（`gate.py` 那条不对称：误伤的代价是换个参数名，漏掉的
    代价是一次越权查询）——而今天唯一的通路是 MCP 桥，它默认全拒。
    **这条用例的作用是让「将来要收窄」这件事必须连着改这里**，别让它变成一个没人知道的副作用。
    """
    for name in ("temp", "temp_id", "page_token", "next_page_token", "max_tokens", "token_type"):
        assert is_identity_name(name) is True, name
    # 反向边界：三字母词根并不宽。
    for name in ("attempt", "ramp", "invoice", "coupon", "sample", "example_id"):
        assert is_identity_name(name) is False, name
    # 正对照：三枚生产工具的参数名（`kb_search` / `expense` / `order`），
    # 加这六枚之前之后都是 False。
    for name in ("query", "period", "order_id"):
        assert is_identity_name(name) is False, name


def test_the_word_tail_judgement_leaves_two_known_holes() -> None:
    """词尾判据的结构残留要能被机器看见，否则注释里那句「宁滥勿缺」读起来像已闭。

    `password_hash` 与 `cookie_value` 仍然是 False：`endswith` 只看词尾，而 `hash` / `value`
    不在后缀表里。补后缀是**扩表**（`content_hash` 一类会连着被拒），不在这一格顺手做。
    `runtime` 同样不在这里拒——它的成因是「值被注入槽吞掉」不是「冒名」，由 `mcp.py` 的
    `_RESERVED_ARGUMENTS` 自己拒，报错才指得对地方。
    """
    for name in ("password_hash", "cookie_value", "runtime"):
        assert is_identity_name(name) is False, name


def test_the_rule_closes_the_whole_family_instead_of_the_named_spellings() -> None:
    """结构判据的**产物**：每个词根的复数、单 id、多 id 三种写法一起被拒。

    这条不重跑 `endswith`（那样是自证），它钉的是「名单从字面量集合换成词根加后缀」这件事
    本身：把 `is_identity_name` 退回「只比整名」的实现，第一条后缀就会红。
    短形走的是另一档（整名精确匹配），因此它们**不在**词根表里——`uid` 若按词尾判，
    `guid` 与 `fluid` 会一起被误伤，而那是完全正常的字段名。
    """
    stems = gate_module._IDENTITY_STEMS
    assert len(stems) == len(set(stems))  # 词根表不重（重了就是有人往两档里各写一遍）

    for stem in stems:
        assert is_identity_name(stem), stem
        assert is_identity_name(f"{stem}_ids"), stem
        assert is_identity_name(f"{stem.upper()}_{stem.title()}s"), stem  # 归一化在先

    assert is_identity_name("uid") is True
    assert is_identity_name("guid") is False
    assert is_identity_name("fluid") is False
    assert is_identity_name("hotel") is False  # `tel` 不是词根：差旅域里这是个正常字段


def test_order_and_file_are_not_stems_on_purpose() -> None:
    """`order_id` 是**被查的对象**，不是「谁在问」——把它拒掉，破口 B 就没有测试面了。

    定案 13 破口 B 要的形状是「模型可以填 order_id，归属由 `OrderGateway.fetch` 挡」。若身份闸
    顺手把 `order` 当词根，`order` 工具连注册都注册不上，而那次越权测试也无处安放。
    `file_id` 同判：它是内容坐标里的**文件**，而我们收的是库/文档/版本级的授权，不靠参数名挡。
    正对照在上面的用例里（`document_id` 被拒）：两者都按词尾判，区别只在名单里有没有这个根。
    """
    assert "order" not in gate_module._IDENTITY_STEMS
    assert "file" not in gate_module._IDENTITY_STEMS

    for name in ("order_id", "order_ids", "ORDER_ID", "file_id", "file_ids"):
        assert is_identity_name(name) is False, name


def test_no_pattern_is_empty_so_an_anonymous_name_is_not_an_identity() -> None:
    """空名之所以不被报成身份字段，靠的是「三档比的都是非空串」——这个前提要单独钉。

    `_IDENTITY_SUFFIXES` 里**有** `""`（那是「词根本身」那一档），所以 `folded.endswith(stem)`
    对空 `folded` 成立与否，全看词根有没有空串：`"".endswith("")` 是 True，只要有任何一个
    `stem + suffix` 塌成空串，`is_identity_name` 就会把**每个**名字（含 `query`）判成身份字段。
    那是过度拒绝而不是放过越权，但它是「第一个真工具注册不上」的形状，且没人能从报错看出根因是
    名单里多了一个空串——所以钉在这里，而不是在函数里加一道挡不住任何东西的空名早退。
    """
    patterns = {
        stem + suffix
        for stem in gate_module._IDENTITY_STEMS
        for suffix in gate_module._IDENTITY_SUFFIXES
    }
    assert "" not in patterns
    assert "" not in gate_module._IDENTITY_EXACT
    assert "" not in gate_module._IDENTITY_MARKERS


def test_a_name_that_folds_to_nothing_is_the_shape_gates_business() -> None:
    """`"_"` 与 `"报销"` 归一后是空串，身份闸不表态，形状闸拒掉它。

    报错要说清该修什么：一个「里没有 ASCII 字母数字」的名字被报成**身份字段**，读者会去删
    参数、换成 `my_ref` 之类，而真正的修法是改成 ASCII 标识符。上一那条用例钉的是「为什么
    这里返回 False」，这一条钉的是「返回 False 之后确实有人接住」。
    """
    for name in ("_", "报销", "---", "  ", ""):
        assert canonical(name) == ""
        assert is_identity_name(name) is False

        with pytest.raises(ValueError, match="不合规"):
            check_identifier("参数名", name)


def test_the_shape_gate_is_what_catches_a_homoglyph() -> None:
    """同形字是归一化的**已知失效点**，所以它必须被形状闸而不是名单接住。

    这条用例断的是两件事的合取：名单确实认不出它（不要假装归一化能挡同形字），而形状闸能拒
    掉它。只断后者看不出为什么需要前者；只断前者会把这个洞写成许可。
    """
    # 这里的第三个字母是西里尔 U+0435，不是拉丁 e——这正是这条用例要的形状，
    # 因此这一行豁免 ruff 的同形字检查（它守的是「不小心写错」，不是「故意构造」）。
    spoofed = "usеr_id"  # noqa: RUF001

    assert is_identity_name(spoofed) is False
    with pytest.raises(ValueError, match="不合规"):
        check_identifier("参数名", spoofed)


@pytest.mark.parametrize(
    "name",
    ["kb_search", "order_query", "a", "search_flight_2", "x" * 64],
)
def test_a_snake_case_identifier_is_accepted(name: str) -> None:
    check_identifier("工具名", name)


@pytest.mark.parametrize(
    "name",
    ["", "  ", "_", "9kb", "KB_Search", "kb-search", "kb search", "kb.search", "x" * 65, "报销"],
)
def test_an_identifier_a_vendor_would_bounce_is_rejected_early(name: str) -> None:
    with pytest.raises(ValueError, match="不合规"):
        check_identifier("工具名", name)


def test_echoed_names_are_escaped_and_bounded() -> None:
    """名字进报错之前要能看出边界：换行与引号是模型可影响的字节，而这条消息会进日志。"""
    assert echo("query") == "'query'"
    assert "\n" not in echo("a\nb")
    assert echo("a\nb") == "'a\\nb'"

    bounded = echo("x" * (ECHO_MAX_CHARS + 40))
    assert len(bounded) <= ECHO_MAX_CHARS + 4
    assert "…" in bounded


def test_the_identity_scan_walks_into_the_shapes_that_are_rejected_anyway() -> None:
    """嵌套位置：`items` / `additionalProperties` 今天都会被形状闸拒掉，但身份扫描要先到。

    判据若只走 `properties` 一条边，那么「先去支持 array」就等于顺手关掉身份闸而用例仍全绿。
    """
    offenders = identity_offenders(
        {
            "filter": {"type": "object", "properties": {"user_id": {"type": "string"}}},
            "rows": {
                "type": "array",
                "items": {"type": "object", "properties": {"kbId": {"type": "string"}}},
            },
            "extra": {
                "type": "object",
                "additionalProperties": {
                    "type": "object",
                    "properties": {"deptIds": {"type": "string"}},
                },
            },
        }
    )

    assert offenders == ("extra.deptIds", "filter.user_id", "rows.kbId")
    assert identity_offenders({"period": {"type": "string"}}) == ()


def test_prefix_items_and_a_boolean_additional_properties_are_both_walked() -> None:
    """`prefixItems` 装的是一串声明、`additionalProperties` 可以是布尔——两种都不是「名字表」。

    按 `Sequence` 展开会把字符串拆成单字符（Python 的老坑，`tool.py` 里也记过一处）；硬按声明取
    则会在 `additionalProperties: false` 上炸——而那是真服务器最常见的写法之一。
    """
    offenders = identity_offenders(
        {
            "pair": {
                "type": "array",
                "prefixItems": [
                    {"type": "string"},
                    {"type": "object", "properties": {"kb_id": {"type": "string"}}},
                ],
            },
            "extra": {"type": "object", "additionalProperties": False},
            "odd": {"type": "object", "additionalProperties": "not-a-declaration"},
        }
    )

    assert offenders == ("pair.kb_id",)


def test_an_unusually_deep_declaration_is_refused_instead_of_blowing_the_stack() -> None:
    """深度是这条递归唯一的边界，而 `json.loads` 出来的深度没人担保。

    不限深度就会在注册期撞上 `RecursionError`——它不是 `AppError`，穿出去是 500「未知异常」，
    而真相只是「这份声明我们守不住」。正对照取的是**边界内一层**：只测超限看不出比较符写反。
    两侧的层数差一是因为叶子那份声明（`{"type": "string"}`）本身也算一跳：走到它时深度已经
    比参数名那一跳多 1。
    """

    def nest(level: int, leaf: dict[str, Any]) -> dict[str, Any]:
        declaration: dict[str, Any] = {"type": "object", "properties": leaf}
        for _ in range(level):
            declaration = {"type": "object", "properties": {"outer": declaration}}
        return declaration

    leaf = {"user_id": {"type": "string"}}
    limit = gate_module._MAX_SCHEMA_DEPTH

    found = identity_offenders({"deep": nest(limit - 2, leaf)})

    assert len(found) == 1
    assert found[0].startswith("deep.outer")
    assert found[0].endswith(".user_id")

    with pytest.raises(ValueError, match="嵌套"):
        identity_offenders({"deep": nest(limit - 1, leaf)})


def test_the_scan_survives_a_non_string_key_and_a_non_mapping_schema() -> None:
    """字典的键可以是任何可哈希对象（`{None: {...}}` 在 Python 里合法），声明也可以是标量。

    这两处在注册期都会被拒，但扫描排在拒绝之前跑，所以它自己不能先炸——炸了报错就指向
    「扫描的逻辑有 bug」而不是「这个 schema 我们守不住」。
    """
    assert identity_offenders({None: {"type": "string"}, 1: "not-a-mapping"}) == ()
