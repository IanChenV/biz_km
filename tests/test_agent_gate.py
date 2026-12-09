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
