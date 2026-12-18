"""替身发出的**枚举值**对拍后端真值源（P8 第一轮）。

`tests/test_frontend_stub_contract.py` 比的是键集：替身有没有多一格、少一格。
键集挡不住的是这一族——**键对、值错**。2026-12-18 写授权面时在同一个函数里现量两发：

- 撤成功的分支回 `result: 'created'`（应为 `revoked`）。两枚都在合法值域里，
  所以「值 ∈ 四档」这种检查也放行，只有「哪条分支回哪一档」挡得住。
- `absent` 分支把请求里的 `grant_id` 原样回显（应为 `null`）。真值源
  `src/kb/services/acl/grants.py` 的 `GrantChange` 明写 `absent` 是「没有行可给」。

两发的症状都不是红，而是界面在 DEV 下说假话：撤掉一条票之后面板弹「已新增一条授权」，
以及「库里刚有一条被撤掉」而那条压根不存在。替身是**界面唯一能跑到的服务端**，
它撒谎时没有别的层会发现——跑到真后端要等真 MySQL 那一档，而那一档今天仍受阻。

四条判据，真值全在 `src/kb/services/acl/grants.py`（不在文档、不在 TS）：

1. 每一处 `grantWriteBody` 的第一参必须是 `GrantResult` 的成员（与 Python 现量对撞）。
2. **(所在函数, result) 的组合是登记表**，双向对拍：多一枚少一枚都红。今天是
   `addGrant` 的 created / already 与 `revokeGrant` 的 revoked / absent。
3. `absent` ⇒ `grant_id` 参数逐字是 `null`。
4. `already` / `absent` 的 `job_id` 逐字是 `null`，`created` / `revoked` 逐字**不是** `null`
   （口径二：四种结果只有两种派发）。

已知盲区（登记而不是修）：

- 只读 `grantWriteBody` 一族。`status` / `kind` / `mime_type` 那一族值没有对拍；
  别指望自动推广——每族的「哪条分支回哪一档」不同形，授权这一族的特殊性恰恰是
  「四档里两档不派发、其中一档连 id 都不给」。
- 判据读**源码文本**，不执行替身。所以它证的是「写出来的分支回什么」，
  不证「那些分支真能被走到」（后者要在 JS 侧跑起来，本轮未接 vitest，属明登记的缺口）。
- 前两参的字面量形状是模板：写成变量（`grantWriteBody(resultOf(body), ...)`）就地抛错，
  不猜。猜会把「值取决于运行时」这一族悄悄读成合规。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final, Literal

import pytest

from kb.services.acl import grants

_REPO_ROOT = Path(__file__).resolve().parents[1]
_FIXTURES = _REPO_ROOT / "frontend" / "src" / "dev" / "fixtures.ts"

#: 被检查的投影构造器名。改名要同改这里——只靠「读到零处」不会红，故另有 `_scan` 那一类问题。
_BUILDER: Final[str] = "grantWriteBody"

_Kind = Literal["domain", "branch", "coordinates", "scan"]

#: 登记表：分支住在哪个函数、回哪一档。判据取自 `src/kb/services/acl/grants.py`
#: 的 `GrantResult` 四成员与模块头「四种结果只有两种派发」。
_SHAPES: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("addGrant", "created"),
        ("addGrant", "already"),
        ("revokeGrant", "revoked"),
        ("revokeGrant", "absent"),
    }
)

#: 「库里没有新增行」的档：`grant_id` 必须逐字 `null`。
#: `already` 不在列——它回的是**已存在那一行**的 id（契约给了 id，只是不再派发）。
_NO_ROW_RESULTS: Final[frozenset[str]] = frozenset({"absent"})

#: 不派发 `ACL_RECOMPUTE` 的两种「账面没改变」。
_NON_DISPATCHING: Final[frozenset[str]] = frozenset({"already", "absent"})

_FUNCTION_HEAD: Final[re.Pattern[str]] = re.compile(
    r"^(?:export )?function ([A-Za-z_$][\w$]*)\(", re.MULTILINE
)
_LITERAL: Final[re.Pattern[str]] = re.compile(r"\A'([a-z_]+)'\Z")
#: 后两参允许的原文：`null`、一枚坐标（`grantId` / `exists.grant_id`）、
#: 或「坐标加常量偏移」的作业号形状。读不出形状就抛，不按位置猜。
_ARGUMENT: Final[re.Pattern[str]] = re.compile(r"\A(?:null|[\w.]+(?: \+ [\w.]+)?)\Z")

_ENTRY_RE = re.compile(rf"\b{_BUILDER}\(")


class _ShapeError(RuntimeError):
    """调用点写成了读不出来的形状。抛而不是跳过：跳过等于替身重新获得自由。"""


def _split_top_level(text: str) -> list[str]:
    parts: list[str] = []
    buffer: list[str] = []
    depth = 0
    for char in text:
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        if char == "," and depth == 0:
            parts.append("".join(buffer).strip())
            buffer = []
            continue
        buffer.append(char)
    parts.append("".join(buffer).strip())
    return parts


def _enclosing_function(position: int, heads: list[tuple[int, str]]) -> str:
    """按「最后一个在前面的函数头」归属；落到所有头之前 → `<模块顶层>`（登记表对不上，故红）。"""
    owner = "<模块顶层>"
    for start, name in heads:
        if start >= position:
            break
        owner = name
    return owner


def _receipt_sites(source: str) -> list[tuple[str, str, str, str]]:
    """每处 `grantWriteBody(...)` → (所在函数, result, grant_id 参数原文, job_id 参数原文)。

    读**原文**而不是剥字符串后的文本：本闸判的正是字符串字面量，而那族键集闸的
    `_strip_comments_and_strings` 会把它们清空——两把闸的读法相反，所以这里不复用。
    代价是注释里出现的 `grantWriteBody(` 也算一处调用，这是有意的：
    「注释描述的通路」与「登记表里的通路」在本仓不许分叉。
    """
    heads = [(head.start(), head.group(1)) for head in _FUNCTION_HEAD.finditer(source)]
    sites: list[tuple[str, str, str, str]] = []
    for call in _ENTRY_RE.finditer(source):
        open_index = call.end() - 1
        depth = 0
        close_index = -1
        for index in range(open_index, len(source)):
            char = source[index]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    close_index = index
                    break
        if close_index == -1:
            msg = f"{_BUILDER} 的调用括号配不上"
            raise _ShapeError(msg)
        args = _split_top_level(source[open_index + 1 : close_index])
        if len(args) != 3:
            msg = f"{_BUILDER} 应当恰好三参，读到 {len(args)} 参：{args}"
            raise _ShapeError(msg)
        literal = _LITERAL.match(args[0])
        if literal is None:
            msg = (
                f"{_BUILDER} 的第一参必须是单引号小写字面量（替身不许自己算 result），"
                f"读到：{args[0][:40]}"
            )
            raise _ShapeError(msg)
        for offset, text in enumerate(args[1:], start=2):
            if _ARGUMENT.match(text) is None:
                msg = f"{_BUILDER} 第 {offset} 参读不出形状：{text[:40]}"
                raise _ShapeError(msg)
        sites.append(
            (
                _enclosing_function(call.start(), heads),
                literal.group(1),
                args[1],
                args[2],
            )
        )
    return sites


def _fixtures_text() -> str:
    if not _FIXTURES.is_file():
        pytest.fail(f"应答表不在场：{_FIXTURES.relative_to(_REPO_ROOT)}（本闸不 skip）")
    return _FIXTURES.read_text(encoding="utf-8")


def _problems(source: str) -> list[tuple[_Kind, str]]:
    """四条判据一次跑完，按类别返回人话。空列表 == 全绿。"""
    try:
        sites = _receipt_sites(source)
    except _ShapeError as error:
        return [("scan", str(error))]
    if not sites:
        return [("scan", f"{_BUILDER} 在应答表里一处都读不到——是扫描坏了，不是替身干净")]

    truth = {value.value for value in grants.GrantResult}
    problems: list[tuple[_Kind, str]] = []
    for owner, result, grant_argument, job_argument in sites:
        label = f"{owner} 的 '{result}' 分支"
        if result not in truth:
            problems.append(("domain", f"{label} 不在后端值域里（真值 {sorted(truth)}）"))
        if result in _NO_ROW_RESULTS and grant_argument != "null":
            problems.append(
                ("coordinates", f"{label}把 grant_id 回成了 `{grant_argument}`，契约要求 null")
            )
        expects_job = result not in _NON_DISPATCHING
        if expects_job and job_argument == "null":
            problems.append(("coordinates", f"{label} 没派发作业，这一档必须排一次 ACL_RECOMPUTE"))
        if not expects_job and job_argument != "null":
            problems.append(
                ("coordinates", f"{label} 派发了 `{job_argument}`，而这两档恒不派发")
            )

    registered = {(owner, result) for owner, result, _, _ in sites}
    for absent in sorted(_SHAPES - registered):
        problems.append(("branch", f"登记表里有、替身里没有的分支：{absent}"))
    for extra in sorted(registered - _SHAPES):
        problems.append(("branch", f"替身里长出未登记的分支：{extra}"))
    return problems


def _of_kind(kind: _Kind, source: str | None = None) -> list[str]:
    text = _fixtures_text() if source is None else source
    return [row for entry, row in _problems(text) if entry == kind]


def test_the_answer_table_emits_only_documented_grant_results() -> None:
    """判据一：替身回的每一枚 `result` 都在后端 `GrantResult` 的值域里。"""
    assert _of_kind("domain") == []


def test_every_grant_result_branch_is_the_one_the_contract_gives_it() -> None:
    """判据二：分支 ↔ 档位 的对应关系是登记表，双向对拍。

    上一发挡不住「用了合法值但用错分支」——今天那发 `revoked` 写成 `created` 恰好合法，
    承重的是这一发。
    """
    assert _of_kind("branch") == []


def test_the_coordinate_columns_follow_the_branch() -> None:
    """判据三与四：`absent` 不给 id；两种「没改变」不派发，另两档必须派发。"""
    assert _of_kind("coordinates") == []


def test_the_scan_actually_reads_the_answer_table() -> None:
    """防「现量本身坏掉」：读到四处、且函数名归属正确。

    前三发全按 kind 过滤，所以 `_receipt_sites` 返回空表时它们会一起假绿。
    """
    sites = _receipt_sites(_fixtures_text())
    assert len(sites) == 4
    assert sorted({owner for owner, _, _, _ in sites}) == ["addGrant", "revokeGrant"]


# --------------------------------------------------------------------------- 闸的牙齿


def test_a_revoked_branch_written_as_created_is_caught() -> None:
    """今日实修的第一发：撤成功写成 `created` 必须红，且只红在「分支」那一发。"""
    mutated = _fixtures_text().replace(
        "return ok(grantWriteBody('revoked', grantId, 5200 + grantId));",
        "return ok(grantWriteBody('created', grantId, 5200 + grantId));",
    )
    assert mutated != _fixtures_text(), "变异锚点串变了，本发要同批改"

    problems = _problems(mutated)
    assert any(kind == "branch" for kind, _ in problems), "revoked 写成 created 竟然全绿"
    assert not any(kind == "domain" for kind, _ in problems), "created 合法，不该由值域那一发抓到"


def test_an_echoed_grant_id_on_the_absent_branch_is_caught() -> None:
    """今日实修的第二发：`absent` 回显入参 id 必须红。"""
    mutated = _fixtures_text().replace(
        "return ok(grantWriteBody('absent', null, null));",
        "return ok(grantWriteBody('absent', grantId, null));",
    )
    assert mutated != _fixtures_text(), "变异锚点串变了，本发要同批改"

    assert _of_kind("coordinates", mutated) == [
        "revokeGrant 的 'absent' 分支把 grant_id 回成了 `grantId`，契约要求 null"
    ]


def test_a_dropped_branch_is_caught_rather_than_forgotten() -> None:
    """有人把 `revoked` 那一支删掉（改成走 absent 的早退），登记表必须喊。"""
    mutated = _fixtures_text().replace(
        "return ok(grantWriteBody('revoked', grantId, 5200 + grantId));",
        "return ok(grantWriteBody('absent', null, null));",
    )
    assert mutated != _fixtures_text(), "变异锚点串变了，本发要同批改"

    assert any("登记表里有、替身里没有" in row for row in _of_kind("branch", mutated))


def test_an_unregistered_branch_is_caught() -> None:
    """新分支必须来这里登记，不能悄悄多长一条通路。"""
    mutated = _fixtures_text().replace(
        "function addGrant(",
        "function addGrantShadow() {\n  return grantWriteBody('already', 1, 1);\n}\n"
        "function addGrant(",
        1,
    )

    kinds = _problems(mutated)
    assert any(kind == "branch" and "未登记的分支" in text for kind, text in kinds)
    # 同一处还犯了「already 派发作业」，两族都得响。
    assert any(kind == "coordinates" and "恒不派发" in text for kind, text in kinds)


def test_a_computed_result_is_an_error_not_a_skip() -> None:
    """第一参写成变量 → 报 scan 类问题。静默放行等于让替身自己算档位。"""
    mutated = _fixtures_text().replace(
        "return ok(grantWriteBody('created', grant.grant_id, 4200 + grant.grant_id));",
        "return ok(grantWriteBody(resultOf(body), grant.grant_id, 4200 + grant.grant_id));",
    )
    assert mutated != _fixtures_text(), "变异锚点串变了，本发要同批改"

    problems = _problems(mutated)
    assert [kind for kind, _ in problems] == ["scan"]
    assert "单引号小写字面量" in problems[0][1]
    # 三类断言各自过滤 kind，所以坏形状不会冒充「全绿」——这一句把它们逐一确认到底。
    for kind in ("domain", "branch", "coordinates"):
        assert [text for entry, text in problems if entry == kind] == []


def test_the_shape_reader_hates_an_extra_argument() -> None:
    """arity 不对就抛，不按位置错配往下读（错配会读出一个看着对的假合规）。"""
    with pytest.raises(_ShapeError, match="恰好三参"):
        _receipt_sites("function f() {\n  return grantWriteBody('created', 1);\n}\n")


def test_a_read_shape_outside_the_template_is_reported() -> None:
    """kind 为 `scan` 时，前三发都空——坏形状必须显式落到一个类别里，不许蒸发。"""
    problems = _problems("function f() {\n  return grantWriteBody('created', f(a, b), null);\n}\n")

    assert [kind for kind, _ in problems] == ["scan"]
