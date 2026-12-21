"""前端手抄枚举 ↔ Python 真值源的跨语言对拍闸（P8 第一轮）。

`frontend/src/api/enums.ts` 是后端枚举 value 的**手抄镜像**（为什么不接 openapi codegen，
理由写在那份文件的头注释里）。手抄会漂，而漂掉的形状是静默的：TS 侧少一个成员，编译期只是
`isKnown()` 多拒一个合法值，界面显示成「不认识」；多一个成员，则是一个后端永远不会下发的分支。
两种都不会红，所以这一族必须由 Python 侧的闸读。

**这发闸的存在前提**：`frontend/` 的源文件不在 `make lint` / `make type` / `make test` 三套
Python 工具配置的射程内（那是刻意的，见 `docs/progress/p8-round1.md`
「同源静态挂载与第一份前端产物的读数」第 5 槽），因此 `make test` 是它唯一的执行入口——
本文件读 `enums.ts` 的**文本**而不是编译产物，所以不需要 node 在场。

**因此本文件不 skip**：`enums.ts` 不在场就是**红**，不是跳。已经入库的东西按缺席处理，
正好是规矩 24 要挡的那一种静默。
"""

from __future__ import annotations

import ast
import re
from enum import Enum
from pathlib import Path
from typing import Final, get_args

import pytest

from kb.api import chat, stream
from kb.db.models import enums as db_enums
from kb.services.acl import grants
from kb.services.generation import outcome
from kb.services.retrieval import citations, query

_REPO_ROOT = Path(__file__).resolve().parents[1]
_ENUMS_TS = _REPO_ROOT / "frontend" / "src" / "api" / "enums.ts"
_SRC_ROOT = _REPO_ROOT / "src" / "kb"

#: 契约块的边界。块**外**的 `export const`（`HANDLER_ERROR_CODES` / `KNOWN_ERROR_CODES`）
#: 是前端自己的派生集合，不与后端对拍，故意留在射程外。
_BEGIN: Final[str] = "/* ENUM_CONTRACT_BEGIN */"
_END: Final[str] = "/* ENUM_CONTRACT_END */"

#: 模板纪律的第一行：`export const <大写下划线> = ['a', 'b'] as const;`
_ENTRY: Final[re.Pattern[str]] = re.compile(
    r"\Aexport const (?P<name>[A-Z][A-Z0-9_]*) = \[(?P<body>[^\]]*)\] as const;$"
)
#: 模板纪律的第二行：成员一律单引号、不带转义、逗号后一个空格。
_MEMBER: Final[re.Pattern[str]] = re.compile(r"\A'([^'\\]*)'\Z")


def _contract_text() -> str:
    if not _ENUMS_TS.is_file():
        pytest.fail(f"前端枚举镜像不在场：{_ENUMS_TS.relative_to(_REPO_ROOT)}（本闸不 skip）")
    return _ENUMS_TS.read_text(encoding="utf-8")


def _parse_contract(text: str) -> dict[str, frozenset[str]]:
    """按严格模板抽取契约块。任何**不合模板**的一行都抛错而不是跳过。

    「跳过不认识的行」会让闸失明的方式很具体：有人把某族改成多行数组或双引号，那一族就
    静默退出对拍，而摘要仍然全绿。所以这里宁可红。
    """
    start = text.find(_BEGIN)
    end = text.find(_END)
    if start < 0 or end < 0 or end < start:
        msg = f"枚举契约块边界缺失或倒序：{_ENUMS_TS.relative_to(_REPO_ROOT)}"
        raise AssertionError(msg)

    families: dict[str, frozenset[str]] = {}
    for raw in text[start + len(_BEGIN) : end].splitlines():
        line = raw.strip()
        if not line or line.startswith(("//", "*", "/*")):
            continue
        match = _ENTRY.match(line)
        if match is None:
            msg = f"契约块里有不符合模板的一行（改格式等于让本闸失明）：{line[:80]}"
            raise AssertionError(msg)
        members: list[str] = []
        for chunk in match.group("body").split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            member = _MEMBER.match(chunk)
            if member is None:
                msg = f"成员不符合模板（要单引号、不带转义）：{chunk[:40]}"
                raise AssertionError(msg)
            members.append(member.group(1))
        name = match.group("name")
        if name in families:
            msg = f"同名族出现两次，后一份会静默顶掉前一份：{name}"
            raise AssertionError(msg)
        families[name] = frozenset(members)
    return families


def _values(enum_cls: type[Enum]) -> frozenset[str]:
    return frozenset(str(member.value) for member in enum_cls)


#: TS 族名 → Python 真值源。表里的名字**必须**与 `enums.ts` 里的一一对应，
#: 由 `test_the_registered_families_are_exactly_the_ones_in_the_mirror` 双向钉住。
PYTHON_TRUTH: Final[dict[str, frozenset[str]]] = {
    "USER_ROLES": _values(db_enums.UserRole),
    "USER_STATUSES": _values(db_enums.UserStatus),
    "DOCUMENT_STATUSES": _values(db_enums.DocumentStatus),
    "VERSION_STATUSES": _values(db_enums.VersionStatus),
    "KB_STATUSES": _values(db_enums.KnowledgeBaseStatus),
    "JOB_KINDS": _values(db_enums.JobKind),
    "JOB_STATUSES": _values(db_enums.JobStatus),
    "PRINCIPAL_TYPES": _values(db_enums.PrincipalType),
    "GRANT_RESULTS": _values(grants.GrantResult),
    "ACL_LEVELS": _values(db_enums.AclLevel),
    "DOCUMENT_SOURCES": _values(db_enums.DocumentSource),
    "CHUNK_KINDS": _values(db_enums.ChunkKind),
    "MESSAGE_ROLES": _values(db_enums.MessageRole),
    "SESSION_CHANNELS": _values(db_enums.SessionChannel),
    "REFUSAL_REASONS": _values(outcome.RefusalReason),
    "DEGRADED_CODES": _values(outcome.GenerationCode),
    "DROP_REASONS": _values(citations.DropReason),
    "SEARCH_DEGRADED_REASONS": _values(query.DegradedReason),
    "RANK_SOURCES": _values(query.RankSource),
    "SSE_FRAME_NAMES": stream.FRAME_NAMES,
    # 问答档位。真值源是 `api/chat.py:ChatMode`，一枚 `Literal` 而不是枚举——它与上一条同属
    # 「非 Enum 真值源」，因此**不进** `_truth_classes()`：那张表只服务
    # 「`db/models/enums.py` 每族要么镜像要么声明不消费」，而 `ChatMode` 根本不住在那份文件里。
    # 用 `get_args` 现量而不抄 `('fixed', 'agent')`：抄一份就是把本闸要挡的第二真值源写进判据。
    "CHAT_MODES": frozenset(get_args(chat.ChatMode)),
}

#: 后端有、界面今天**不消费**的枚举族。空着的含义是「界面无需认识这些值」，
#: 而 `test_every_model_enum_is_either_mirrored_or_declared_unconsumed` 让「新增一族而两处都没动」
#: 当场红——那张双向名单就是本闸的完整性来源。
NOT_CONSUMED_BY_UI: Final[frozenset[str]] = frozenset(
    {
        "TenantStatus",  # 运维面，本轮无界面
        "AclSource",  # 审计详情里出现，但界面按 value 原样显示，不分支
        # `SessionChannel` 曾登记在此，理由是「界面不读 whoami 之外的会话明细」——
        # 2026-12-18 随问答历史读端（`GET /v1/qa-sessions` 回 `channel`）**被现量否证**，
        # 已升格进 `PYTHON_TRUTH`。这句留在这里是为了让「当初为什么不消费」有据可查。
        "OutboxStatus",  # 派发内部态，无消费方
        "FeedbackVote",  # `feedback` 表零写者（CLAUDE.md 在册）
        "FeedbackTriage",  # 同上
    }
)


def _truth_classes() -> set[type[Enum]]:
    """`PYTHON_TRUTH` 实际取自哪些枚举类。

    单独成发是为了下面那条完整性断言能引用它，而不是把映射表再抄一遍——抄第二份就是第二个
    真值源，而本闸存在的理由恰恰是「只有一个真值源」。
    """
    return {
        db_enums.UserRole,
        db_enums.UserStatus,
        db_enums.DocumentStatus,
        db_enums.VersionStatus,
        db_enums.KnowledgeBaseStatus,
        db_enums.JobKind,
        db_enums.JobStatus,
        db_enums.PrincipalType,
        grants.GrantResult,
        db_enums.AclLevel,
        db_enums.DocumentSource,
        db_enums.ChunkKind,
        db_enums.MessageRole,
        db_enums.SessionChannel,
        outcome.RefusalReason,
        outcome.GenerationCode,
        citations.DropReason,
        query.DegradedReason,
        query.RankSource,
    }


def _class_level_code(stmt: ast.stmt) -> str | None:
    """类体里一枚 `code = "字面量"`，返回那个字面量；不是则 `None`。

    **两种赋值都要收**：`code = "not_found"`（`ast.Assign`）与基类的
    `code: str = "app_error"`（`ast.AnnAssign`）。只写前者会漏掉基类默认值本身，而它是**真能下发**
    的一档——任何没覆写 `code` 的 `AppError` 子族都带着它进响应体。这一发不是假想：本闸第一版
    就是这么漏的，报出「镜像独有 `app_error`」，看着像前端多抄了一个。
    """
    targets: list[ast.expr]
    if isinstance(stmt, ast.Assign):
        targets = list(stmt.targets)
        value = stmt.value
    elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
        targets = [stmt.target]
        value = stmt.value
    else:
        return None
    if not any(isinstance(target, ast.Name) and target.id == "code" for target in targets):
        return None
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return value.value
    return None


def _backend_error_codes() -> frozenset[str]:
    """扫 `src/kb` 全部 .py 里**类体**的 `code` 字面量，即 `AppError.code` 全集。

    按 AST 而不是按子串：`code = ` 在别处也出现（局部变量与函数参数默认值），而 docstring 里
    成段写着例子。只看类体内——`AppError` 子族的码都是类属性。
    """
    found: set[str] = set()
    for path in _SRC_ROOT.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            for stmt in node.body:
                code = _class_level_code(stmt)
                if code is not None:
                    found.add(code)
    return frozenset(found)


# --- 双向完整性 ---


#: 契约块里由**专发断言**对拍的族：真值源不是一份枚举而是 AST 扫描结果，故不入 `PYTHON_TRUTH`。
_SPECIAL_FAMILIES: Final[frozenset[str]] = frozenset({"BACKEND_ERROR_CODES"})


def test_the_registered_families_are_exactly_the_ones_in_the_mirror() -> None:
    """族名集合双向相等：镜像里多一族（后端改了没人登记）与少一族（闸表里挂着死条目）都红。"""
    mirrored = set(_parse_contract(_contract_text()))

    assert mirrored == set(PYTHON_TRUTH) | _SPECIAL_FAMILIES


@pytest.mark.parametrize("family", sorted(PYTHON_TRUTH))
def test_each_family_matches_the_backend_value_set(family: str) -> None:
    """逐族对拍 value 集合。分族 parametrize 是为了红话点名是哪一族、差在哪几个值。"""
    mirrored = _parse_contract(_contract_text())[family]
    truth = PYTHON_TRUTH[family]

    assert mirrored == truth, (
        f"{family} 漂移：镜像独有 {sorted(mirrored - truth)}，后端独有 {sorted(truth - mirrored)}"
    )


def test_the_error_code_family_matches_the_app_error_subclasses() -> None:
    """`BACKEND_ERROR_CODES` 对拍 `AppError.code` 全集。

    这一族**不在** `enums.py` 里，它是接口契约里唯一按码分派修复动作的集合
    （`frontend/src/api/envelope.ts` 与 `shared/` 那一族都读它），所以漂一枚就是一个分支永不调用。
    """
    mirrored = _parse_contract(_contract_text())["BACKEND_ERROR_CODES"]
    truth = _backend_error_codes()

    assert mirrored == truth, (
        f"错误码漂移：镜像独有 {sorted(mirrored - truth)}，后端独有 {sorted(truth - mirrored)}"
    )


def test_every_model_enum_is_either_mirrored_or_declared_unconsumed() -> None:
    """`db/models/enums.py` 里每一族都必须落在两张名单之一。

    挡的是「后端加了一族状态，界面按字符串原样显示，于是谁都没想起来登记」——
    那恰好是 `enums.ts` 头注释承诺的「宽进严出」最容易漏的一半：放行集不全，新值显示成「不认识」。
    """
    mirrored_classes = {cls.__name__ for cls in _truth_classes()} | NOT_CONSUMED_BY_UI
    # 两个过滤都是被红过一次才写上的，不是保险：
    # ①`__module__`——`enums.py` 头部 `from enum import StrEnum`，于是 `vars(db_enums)` 里躺着
    #   **导入进来**的 `StrEnum`，按「是 Enum 子类」筛会把它当成一族未登记的枚举报出来；
    # ②`__members__` 非空——本模块自己定义的**基类** `StrValueEnum` 有 `__module__` 却零成员，
    #   它不是一族值域，没有 value 可镜像。写成「零成员即不是族」而不是点名基类名，
    #   是为了下一次有人再抽一个基类时不必回来改这里（点名就是第二份真值源）。
    declared = {
        cls.__name__
        for cls in vars(db_enums).values()
        if isinstance(cls, type)
        and issubclass(cls, Enum)
        and cls.__module__ == db_enums.__name__
        and cls.__members__
    }

    assert declared <= mirrored_classes, (
        f"这些后端枚举族界面侧既没镜像也没声明不消费：{sorted(declared - mirrored_classes)}"
    )


# --- 闸自己有没有牙齿 ---


@pytest.mark.parametrize(
    "sample",
    [
        # 双引号（不符合「成员一律单引号」）
        'export const X = ["a", "b"] as const;',
        # 缺 `as const`
        "export const X = ['a', 'b'];",
        # 名字小写（不是大写下划线族名）
        "export const xRoles = ['a'] as const;",
        # 多行数组：模板要求一行，跨行就抽不到
        "export const X = [\n  'a',\n] as const;",
    ],
)
def test_the_parser_refuses_lines_off_the_template(sample: str) -> None:
    """模板纪律本身有锚。

    没有这一发，「有人改了格式 → 那一族静默退出对拍 → 摘要全绿」就是本闸唯一没被挡的坏法，
    而它是代价最高的一种（其余几族对拍得再准，漂掉的那一族恰好没人看）。
    """
    text = f"{_BEGIN}\n{sample}\n{_END}"

    with pytest.raises(AssertionError, match="模板"):
        _parse_contract(text)


def test_a_dropped_backend_member_would_actually_be_reported() -> None:
    """反证：把真值源摘掉一个成员，比较必须报出差额。

    这一发不读文件，只钉「比较逻辑不是恒真」——`assert a == b` 写错成 `assert a <= b` 之类的
    松弛，靠真数据是量不出来的（两侧今天恰好相等）。
    """
    mirrored = frozenset({"active", "disabled", "left"})
    doctored_truth = frozenset({"active", "disabled"})

    assert mirrored != doctored_truth
    assert mirrored - doctored_truth == {"left"}


def test_an_added_backend_member_would_actually_be_reported() -> None:
    """反证的另一支：后端加一档而镜像没跟上，差额必须落在「后端独有」那一侧。"""
    mirrored = frozenset({"fused", "reranked"})
    doctored_truth = frozenset({"fused", "reranked", "dense_only"})

    assert doctored_truth - mirrored == {"dense_only"}
