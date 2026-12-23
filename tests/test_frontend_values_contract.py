"""前端**调用点字面量** ↔ 后端真值源的跨语言对拍（契约档第二道）。

`tests/test_frontend_contract.py` 读的是 `api/enums.ts` 的枚举契约块，因此它只证「镜像抄对了」。
界面里还有第二族抄件，它们不在那份文件里，对第一道闸完全隐形：

- `shared/labels.ts` 的译名表（键是后端 value，值是中文话术）；
- `features/jobs/jobTone.ts` 的状态集合（配色分档）；
- `shared/guards.ts`、`api/jobs.ts`、`main.ts` 里的放行集 / 终态集 / 会话失效码集；
- 三处 `switch` 与几处 `code === '...'` 的分派字面量；
- `sse/frameParser.ts` 声明的帧载荷 interface（每格键名都是后端字段的手抄）。

**这些清单都不写枚数**：本文件第一版在第一条上写死过一个数，而它当天就已经比 `POOL_TRUTH`
少几条——计数句没有任何闸读，加一张表就静默变旧（`CLAUDE.md` 规矩 25 的自指计数那一族）。

**为什么这一族必须有一发闸**：`labels.ts` 的表声明成 `Readonly<Record<string, string>>` 而不是
`Record<JobStatus, string>`，所以 TS **没有**穷尽性检查——少抄一档、多抄一档、键名打错一个字母，
`vue-tsc` 与 `vite build` 双双绿。漂了的形状是「那一档永远渲染不出来」：译名表落空会退回原样值
（这是刻意的宽进），配色集合落空会退回 `neutral`（也是刻意的），于是**没有任何一层会说不**。
本闸第一版就是靠这条判据现量出 `jobTone.ts` 里躺着五枚后端从不发射的名字
（`queued` / `waiting` / `chunking` / `embedding` / `discarded`，见 `docs/progress/p8-round1.md`
「管理端三面、接线与替身值域对拍的读数」）。

三条口径（承第一道闸）：

- **真值只从 Python 对象读**，不从 `docs/*.md` 抽。文档漂了有 `tests/test_api_docs.py`，
  本闸若也读文档，就会「文档与代码一起错而闸仍绿」。
- **登记表双向钉**：表里挂死条目红、源里长出新表未登记也红。理由是同一条——未登记的新表
  读起来像「已覆盖」，而它一格都没比对过。
- **不 skip**：文件不在场即红（规矩 24）。

盲区（明登记，不伪装成已覆盖）：本闸读**源码文本**，不执行 TypeScript，也不起浏览器。所以
「键集对、值也合法，但某一档的中文话术写反了」不在射程内（那是 review 与真跑的事）；
分派字面量按文件登记（见 `DISPATCH_TRUTH`），跨族顶替（把帧名写进错误码 `switch`）能过的
只有恰好同名的那一格——`stream_aborted` 同时是 `RefusalReason` 的一档，这是已知重叠，不掩盖。
帧载荷那一族（见 `FRAME_TRUTH`）只比对**键名集合**，不比对每格的类型与可空性，理由写在那张表下方。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from enum import Enum
from pathlib import Path
from typing import Final, get_args

import pytest

from kb.api import chat, stream
from kb.db.models import enums as db_enums
from kb.services.acl import guards as acl_guards
from kb.services.agent import outcome as agent_outcome
from kb.services.generation import outcome
from kb.services.knowledge_bases import writes as kb_writes
from kb.services.mcp import ledger as mcp_ledger
from kb.services.retrieval import citations, query
from kb.services.retrieval import trace as trace_board

# 单一真值源的复用：错误码全集那套 AST 扫描住在第一道闸里。这里 import 而不是抄一遍——
# 本闸存在的理由恰恰是「不许有第二份真值」，扫两遍就把两条可能分叉的管道写进了判据。
from test_frontend_contract import _backend_error_codes

_ROOT: Final[Path] = Path(__file__).resolve().parents[1]
_FRONT: Final[Path] = _ROOT / "frontend" / "src"
_LABELS: Final[str] = "shared/labels.ts"
_JOB_TONE: Final[str] = "features/jobs/jobTone.ts"

#: 异常处理器直接交给 `error_envelope()` 的两枚码：它们不是 `AppError.code` 类属性，
#: 故 `_backend_error_codes()` 抽不到（`enums.ts` 的注释把这一点写明并为此单列一族）。
#: 点名而不另开一遍全仓扫描，是因为全仓扫会命中 docstring 里的引用（`core/errors.py`
#: 有一句正是在**解释** `internal_error`），那是注释不是发射点。
#: 配套判据：`test_the_named_handler_codes_are_still_literals_in_src`。
_HANDLER_CODES: Final[frozenset[str]] = frozenset({"http_error", "internal_error"})

#: 界面**自己造**的码：没有后端真值源，因为后端从没打算发它们。
#: 登记在此而不是混进上表，是为了「这四枚是本机兜底」这件事在名单上看得见。
_LOCAL_CODES: Final[frozenset[str]] = frozenset(
    {
        "network_error",  # fetch 抛在传输层
        "unexpected_response",  # 拿回来的不是信封
        "stream_protocol_error",  # 帧形违例
        "internal_error",  # 处理器码，界面拿它当「没拿到裁决」的兜底
    }
)


def _values(enum_cls: type[Enum]) -> frozenset[str]:
    return frozenset(str(member.value) for member in enum_cls)


def _tool_trace_detail_keys() -> frozenset[str]:
    """工具账 `detail` 的键集：**实例化后现量**，不抄六枚字面量。

    为什么不能按 `dataclasses.fields(ToolTrace)` 取：那一族有**七**枚字段，而 `as_detail()`
    只交六枚——`tool` 落在 `audit_log.target_id` 列（`services/agent/ledger.py`），不在 detail 里。
    抄字段表会让窄读多要求一格永远填不满的 `tool`，于是每一行真账都被读成「轨迹缺格」。
    这也是本闸登记的唯一稳妥读法：读**投影函数返回了什么**，而不是读对象有什么。
    """
    trace = agent_outcome.ToolTrace(step=1, call_id="call_probe", tool="kb_search")
    return frozenset(trace.as_detail())


def _read(relative: str) -> str:
    path = _FRONT / relative
    assert path.is_file(), f"前端源不在场：frontend/src/{relative}（本闸不 skip）"
    return path.read_text(encoding="utf-8")


def _frontend_sources() -> dict[str, str]:
    """`frontend/src` 下全部 `.ts` / `.vue`，键是相对 `src` 的 POSIX 路径。"""
    assert _FRONT.is_dir(), "frontend/src 不在场"
    return {
        path.relative_to(_FRONT).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(_FRONT.rglob("*"))
        if path.suffix in {".ts", ".vue"}
    }


# --- 译名表 -------------------------------------------------------------------

#: 表名 → 后端真值。**全列**（枚数写在这里就是一笔会自己变旧的债）。
#: 由 `test_the_registration_table_covers_every_pool_in_labels` 双向钉住
#: （源里多一张未登记的表即红）。
POOL_TRUTH: Final[dict[str, frozenset[str]]] = {
    "VERSION_STATUS_LABELS": _values(db_enums.VersionStatus),
    "JOB_STATUS_LABELS": _values(db_enums.JobStatus),
    "JOB_KIND_LABELS": _values(db_enums.JobKind),
    "KB_STATUS_LABELS": _values(db_enums.KnowledgeBaseStatus),
    "DOCUMENT_SOURCE_LABELS": _values(db_enums.DocumentSource),
    "ACL_LEVEL_LABELS": _values(db_enums.AclLevel),
    "PRINCIPAL_TYPE_LABELS": _values(db_enums.PrincipalType),
    "ROLE_LABELS": _values(db_enums.UserRole),
    "USER_STATUS_LABELS": _values(db_enums.UserStatus),
    "CHUNK_KIND_LABELS": _values(db_enums.ChunkKind),
    "CHANNEL_LABELS": _values(db_enums.SessionChannel),
    "MESSAGE_ROLE_LABELS": _values(db_enums.MessageRole),
    "REFUSAL_LABELS": _values(outcome.RefusalReason),
    "DEGRADED_CODE_LABELS": _values(outcome.GenerationCode),
    "DROP_REASON_LABELS": _values(citations.DropReason),
    "SEARCH_DEGRADED_LABELS": _values(query.DegradedReason),
    # 问答档位的中文话术。真值源同样是 `api/chat.py:ChatMode`（一枚 `Literal`），
    # 与枚举族不同源但同判据：表键集必须**等于**后端能下发的档位集。
    "CHAT_MODE_LABELS": frozenset(get_args(chat.ChatMode)),
    # MCP 一台的结论四档。真值源是 `services/mcp/ledger.py:McpVerdict`（也是 `Literal`，
    # 且**不在** `db/models/enums.py`——账在进程内存里，没有一列携带它）。
    # 判据仍是「相等」而不是「子集」，为的是第四档：`never_probed` 只由读端渲染、
    # 写入方一次都不发它，所以「账里没有这一台」这一档最容易在译名表里被省掉——
    # 省掉不会崩，只会让管理端那一格显示一枚英文原样串，而读者无从判断那是错误还是状态。
    # 四枚常量与该 `Literal` 的逐字相等另由 `tests/test_mcp_ledger.py` 钉（两闸各拍一段）。
    "MCP_VERDICT_LABELS": frozenset(get_args(mcp_ledger.McpVerdict)),
    # 归因榜四档的中文话术。真值源是 `services/retrieval/trace.py:TraceStage`——
    # 它**不在** `db/models/enums.py`（那一列是 `VARCHAR` + 模型侧冻结取值常量，迁移 0008
    # 的口径三），所以与 `CHAT_MODE_LABELS` / `MCP_VERDICT_LABELS` 同侧登记。
    # 判据仍是「相等」：少一档就是后端发来一列没有中文的英文串，多一档就是一个后端
    # 永不产出的分支——两样都不崩，都只是静默（全局硬规矩 10）。
    "TRACE_STAGE_LABELS": _values(trace_board.TraceStage),
}

_POOL = re.compile(
    r"const (?P<name>[A-Z][A-Z0-9_]+):"
    r" Readonly<Record<string, string>> = \{\n(?P<body>.*?)\n\};",
    re.DOTALL,
)
_POOL_MEMBER = re.compile(r"^  ([A-Za-z_][A-Za-z0-9_]*): ", re.MULTILINE)


def _pools(source: str) -> dict[str, list[str]]:
    """表名 → 键序列（**保留次序与重复**，重复键要另一发判）。"""
    return {
        match.group("name"): _POOL_MEMBER.findall(match.group("body"))
        for match in _POOL.finditer(source)
    }


#: 本闸每一族判定都写成「吃源文本的纯函数 + 一发读盘的空壳用例」。
#: 不是为了好看：下面 `_MUTATIONS` 那几发反证必须调用**同一段比较逻辑**，
#: 若反证自己重抄一遍 `assert`，判定被改松时反证会照样绿——假牙齿比没牙齿坏。


def _check_pool(source: str, pool: str) -> None:
    """键集**等于**成员表：少一档是那档没有话术，多一档是凭空造出一个后端不会发的键。

    用相等而不是子集：后端加一档时，界面必须被强迫表态。刻意留空（不写这一格）在这里是红的，
    要「原样显示」就得明写在 `render()` 的兜底里，而不是让某一族悄悄少一行。
    """
    keys = set(_pools(source)[pool])
    truth = POOL_TRUTH[pool]

    assert keys == truth, (
        f"{pool} 漂移：表里独有 {sorted(keys - truth)}，后端独有 {sorted(truth - keys)}"
    )


@pytest.mark.parametrize("pool", sorted(POOL_TRUTH))
def test_each_label_pool_equals_the_backend_value_set(pool: str) -> None:
    _check_pool(_read(_LABELS), pool)


def test_the_registration_table_covers_every_pool_in_labels() -> None:
    """双向完整性：源里有未登记的表、或表里挂着源已删的条目，都红。

    这一发是本闸的完整性来源。没有它，「有人新写一张 `TENANT_STATUS_LABELS`」会安静地
    待在第一发的 `parametrize` 名单之外，一格都不比对。
    """
    found = set(_pools(_read(_LABELS)))

    assert found == set(POOL_TRUTH), (
        f"未登记：{sorted(found - set(POOL_TRUTH))}；已消失：{sorted(set(POOL_TRUTH) - found)}"
    )


def test_no_label_pool_declares_the_same_member_twice() -> None:
    """重复键不报错，只让后一份静默顶掉前一份（JS 对象字面量的语义）。

    与第一道闸的「同名族出现两次」同判据：改名残留最容易长成这一格。
    """
    for name, keys in _pools(_read(_LABELS)).items():
        duplicates = {key for key in keys if keys.count(key) > 1}
        assert not duplicates, f"{name} 里 {sorted(duplicates)} 出现了不止一次"


# --- 状态集合 -----------------------------------------------------------------

_STATUS_SET = re.compile(
    r"const (?P<name>[A-Z][A-Z0-9_]+):"
    r" ReadonlySet<string> = new Set<string>\(\[(?P<body>[^\]]*)\]\);",
    re.DOTALL,
)

#: 「哪枚集合对拍哪个真值源」的唯一名单。键是 `frontend/src` 相对路径 + 常量名。
SET_TRUTH: Final[dict[str, frozenset[str]]] = {
    f"{_JOB_TONE}:RUNNING_STATUSES": _values(db_enums.JobStatus) | _values(db_enums.VersionStatus),
    f"{_JOB_TONE}:DONE_STATUSES": _values(db_enums.JobStatus) | _values(db_enums.VersionStatus),
    f"{_JOB_TONE}:DEAD_STATUSES": _values(db_enums.JobStatus) | _values(db_enums.VersionStatus),
    f"{_JOB_TONE}:IN_PROGRESS_STATUSES": _values(db_enums.JobStatus)
    | _values(db_enums.VersionStatus),
    # 管理面放行集的真值在服务端那枚常量上（`guards.py` 明写它被四枚闸共读），
    # 所以这里读**它**而不是读 `UserRole` 全集：抄一份 `{'kb_admin','super_admin'}`
    # 就是本闸要挡的第二个真值源。
    "shared/guards.ts:ADMIN_ROLES": frozenset(
        str(member.value) for member in acl_guards._ADMIN_ROLES
    ),
    # 审计读端的放行集是**另一枚常量**，与上面那枚互不包含（交集只有 `super_admin`）。
    # 登记成两行而不是复用：把它们并成一枚集合就是菜单那一格 `adminOnly` 曾犯的错——
    # 「能改东西」与「能看每个人的操作记录」在服务端是两个判定，界面无权取并集也无权取交集。
    "shared/guards.ts:AUDIT_READER_ROLES": frozenset(
        str(member.value) for member in acl_guards._AUDIT_READER_ROLES
    ),
    # 第三枚放行集：MCP 管理面。它与上面两枚**同时是真子集**，因此子集判据在这一枚上
    # 只挡「界面多写一枚后端不认的角色」（那会画出一个必吃 403 的入口），挡不住
    # 「服务端把那枚常量放宽而界面没跟」——那一向要等 `test_the_status_buckets...` 之外的
    # 真栈读数，登记在此是为了让「三枚独立常量」这件事在闸里有三个载体而不是一句散文。
    "shared/guards.ts:MCP_ADMIN_ROLES": frozenset(
        str(member.value) for member in acl_guards._MCP_ADMIN_ROLES
    ),
    "api/jobs.ts:TERMINAL_JOB_STATUSES": _values(db_enums.JobStatus),
    "main.ts:SESSION_GONE_CODES": _backend_error_codes(),
}

#: 带自有字面量的集合里唯一一枚「展开契约块」的。单独登记是为了「源里长出第二枚这类集合」
#: 仍会被 `test_the_registration_table_covers_every_literal_set` 抓到，而不是悄悄绕过本闸。
#: `sse/frameParser.ts:KNOWN_FRAMES` **不在**这里：它写成 `new Set<string>(SSE_FRAME_NAMES)`，
#: 没有字面量数组，本族正则压根不收它——它的对拍由
#: `test_the_parser_handles_every_frame_the_emitter_declares` 负责。
DERIVED_SETS: Final[frozenset[str]] = frozenset({"api/enums.ts:KNOWN_ERROR_CODES"})


def _literal_sets(sources: dict[str, str]) -> dict[str, list[str]]:
    """`{文件:常量名: [字面量…]}`，只收**带引号成员**的集合（派生集合体里没有引号）。"""
    found: dict[str, list[str]] = {}
    for relative, source in sources.items():
        for match in _STATUS_SET.finditer(source):
            members = re.findall(r"'([^'\\]*)'", match.group("body"))
            found[f"{relative}:{match.group('name')}"] = members
    return found


def _check_status_set(sources: dict[str, str], name: str) -> None:
    """集合里的每一档都必须真被后端枚举名表里的一档对应。

    判据是**子集**而不是相等：`DONE_STATUSES` 只有两档，而作业与版本两族合起来有十二档，
    要求相等会把「有意只画一部分」判成漂移。子集挡的正是本闸立项时量到的那一族——
    写了一枚后端压根没有的名字，于是那一支**永不命中**且没有任何一层会说不。
    """
    relative = name.split(":")[0]
    members = _literal_sets({relative: sources[relative]})[name]
    assert members, f"{name} 解析出零成员——模板失效还是集合真被清空了？"
    truth = SET_TRUTH[name]

    assert set(members) <= truth, f"{name} 里有后端不存在的值：{sorted(set(members) - truth)}"


@pytest.mark.parametrize("name", sorted(SET_TRUTH))
def test_each_status_set_contains_only_real_members(name: str) -> None:
    relative = name.split(":")[0]
    _check_status_set({relative: _read(relative)}, name)


def _check_set_registration(sources: dict[str, str]) -> None:
    """双向完整性（与译名表同判据）：新写一枚字面量集合而未登记，当场红。"""
    found = set(_literal_sets(sources))

    assert found == set(SET_TRUTH) | DERIVED_SETS, (
        f"未登记：{sorted(found - set(SET_TRUTH) - DERIVED_SETS)}；"
        f"已消失：{sorted((set(SET_TRUTH) | DERIVED_SETS) - found)}"
    )


def test_the_registration_table_covers_every_literal_set() -> None:
    _check_set_registration(_frontend_sources())


def test_a_derived_set_still_has_no_literals_of_its_own() -> None:
    """派生登记的前提是「它真的只是展开」。有人往 `KNOWN_ERROR_CODES` 里补一枚字面量，
    本发就把它推回 `SET_TRUTH` 去点名真值源——否则它会顶着「派生」的名义躲过对拍。
    """
    for name in DERIVED_SETS:
        members = _literal_sets(_frontend_sources()).get(name, [])
        assert not members, f"{name} 登记为派生集合，却自有 {members}"


def test_the_status_buckets_do_not_double_classify() -> None:
    """四枚桶两两不相交。

    `jobToneOf` 是**顺序**判定（先 `DONE` 再 `DEAD` 再 `RUNNING`），所以同一档落进两个桶
    不报错，只让后写的那个桶静默失效——一次 `failed` 被前桶抢走配色，与「桶写坏了」同形。
    """
    buckets = {
        name.split(":")[1]: set(_literal_sets({_JOB_TONE: _read(_JOB_TONE)})[name])
        for name in SET_TRUTH
        if name.startswith(_JOB_TONE)
    }
    assert len(buckets) == 4, f"配色桶数量变了：{sorted(buckets)}"
    names = sorted(buckets)
    for index, left in enumerate(names):
        for right in names[index + 1 :]:
            overlap = buckets[left] & buckets[right]
            assert not overlap, f"{left} 与 {right} 共有 {sorted(overlap)}：判定次序会吞掉一边"


# --- 分派字面量 ---------------------------------------------------------------

_CASE = re.compile(r"case '([a-z_]+)':")
#: 纯形状判据，所以**会把一次类型窄化数成分派点**：形参叫 `code`、全等、右侧是小写串字面量，
#: 这三件事写在一起就命中（`typeof` 那一式正是这个形状，捕到的是那个类型名）。
#: 不改正则去排除（那会把 `x.code === 'a'` 这类真分派一起放掉），也不往登记表里塞类型名
#: 当错误码——撞上了就改**调用点**的写法。2026-12-20 审计窄读那一处的现量与裁定
#: 抄录在 `docs/progress/p8-round2.md` 格 5-B §4（同族的自污染另有三次，见规矩 25 与格 5-A §4）。
_CODE_EQ = re.compile(r"code === '([a-z_]+)'")

#: 每一处分派点的真值源。登记到**文件**粒度而不是全仓一个宇宙：全仓并集会把
#: 「把帧名写进错误码分支」放行（`stream_aborted` 同时是 `RefusalReason` 的一档），
#: 点名之后跨族顶替只剩同名那一格，且那一格在 docstring 里已明登记。
DISPATCH_TRUTH: Final[dict[str, dict[str, frozenset[str]]]] = {
    "features/documents/UploadDialog.vue": {
        "case": _backend_error_codes() | _HANDLER_CODES | _LOCAL_CODES
    },
    "features/kb/KbForm.vue": {
        "case": _values(kb_writes.KbResult),
        "code": _backend_error_codes() | _HANDLER_CODES | _LOCAL_CODES,
    },
    "sse/frameParser.ts": {"case": frozenset(stream.FRAME_NAMES)},
    # `router.ts` 只在「这两枚说明服务端压根没答」那一支比码，故真值源是本机码。
    "router.ts": {"code": _LOCAL_CODES},
    "features/documents/DocDetailPage.vue": {"code": _backend_error_codes() | _HANDLER_CODES},
    "features/documents/AclPanel.vue": {"code": _backend_error_codes() | _HANDLER_CODES},
    # 历史消息那一族只比一枚码：404「这场对话读不到」与 200 空页「这场对话没有消息」必须分开渲染。
    # 其余码不在这里分派（编排把 `code` 原样交给页面显示排障话术，不分支）。
    "features/qa/useQaMessages.ts": {"code": _backend_error_codes() | _HANDLER_CODES},
    # 归因榜那一块也只比一枚码，且比的理由与上一格同形：**404「这一条读不到榜」与
    # 200 + `stages: []`「这一条没有可出示的榜」必须分开渲染**，并成一句就把「该重试」与
    # 「该去查这一答是不是走了不产榜的链」混成同一个动作（规矩 10）。
    # 其余码不分派（交兜底那句排障话术），所以这里不许出现第四道闸之外的任何一枚字面串。
    "features/qa/RetrievalTraceBlock.vue": {"code": _backend_error_codes() | _HANDLER_CODES},
    # 工具账的窄读：那一处 `switch` 分派的不是错误码，而是 `audit_log.detail` 的**键名**，
    # 所以真值源是写侧那枚投影（`ToolTrace.as_detail()`），不是任何枚举——
    # 键集在 `docs/api.md` 的 `detail` 键表里也有一张，两处若分叉，先失守的是这一枚。
    # 判据仍是子集（本闸统一口径），于是它挡的是「界面多要求一格后端不发的键」，
    # 那会让每一行真账都被读成「轨迹缺格」而不是「这不是工具账」。
    "features/audit/toolTrace.ts": {"case": _tool_trace_detail_keys()},
    # 结论配色：真值源是 `services/mcp/ledger.py:McpVerdict`（一枚 `Literal`，不是枚举类——
    # 没有一行库表携带它）。按 `get_args()` 现量而不抄字面串，理由与 `CHAT_MODE_LABELS` 同。
    # 这一族特别值得钉：`never_probed` **只由读端渲染、写入方一次都不发**，所以它不在任何
    # 枚举里，抄一份「后端可能下发的三档」就会恰好漏掉它——而漏掉的症状是分支永不命中，
    # 不是编译错。
    "features/mcp/verdictTone.ts": {"case": frozenset(get_args(mcp_ledger.McpVerdict))},
    # 探针在 HTTP 层没走通时的三句话：分派的是**错误码**，真值源因此是后端码表而不是 MCP 那枚
    # `Literal`。这一格值得点名登记的理由与 `KbForm.vue` 同族：写错一枚码的症状不是崩溃而是
    # 「永远走 default 那句兜底」，于是 409（等一下再点）与 404（声明已过期）被并成同一句话。
    "features/mcp/McpServersPage.vue": {
        "case": _backend_error_codes() | _HANDLER_CODES | _LOCAL_CODES
    },
}


def _dispatch_read(relative: str, source: str) -> dict[str, set[str]]:
    """一枚文件里读到的分派字面量，按 `case` / `code` 两族归组。"""
    del relative  # 只按形状读，归属由 DISPATCH_TRUTH 点名
    return {
        "case": set(_CASE.findall(source)),
        "code": set(_CODE_EQ.findall(source)),
    }


def _check_dispatch(relative: str, source: str) -> None:
    """界面按字符串分派的地方，用的必须是那一族的后端真值。

    写错一枚的坏形状不是崩溃而是**分支永不命中**：错误码打错，那条错误的处置退化成兜底那句
    「按服务端的话处置」，与「我们本来就没打算管这一档」逐字同形（规矩 10）。
    """
    found = _dispatch_read(relative, source)
    for kind, truth in DISPATCH_TRUTH[relative].items():
        seen = found[kind]
        assert seen, f"{relative} 的 {kind} 分派一格都没读到——判据坏了还是分派被删了？"
        unknown = seen - truth
        assert not unknown, f"{relative} 在分派后端没有的值：{sorted(unknown)}"


def test_every_dispatched_literal_is_a_value_the_backend_can_send() -> None:
    for relative in DISPATCH_TRUTH:
        _check_dispatch(relative, _read(relative))


def test_the_dispatch_registration_covers_every_dispatch_site() -> None:
    """双向完整性：新写一处 `case '...'` / `code === '...'` 而未登记，当场红。

    这一发让「加了一个分支没告诉闸」变成一次显式的登记表改动，而不是一次静默越闸。
    """
    sources = _frontend_sources()
    found = {
        relative: kinds
        for relative, source in sources.items()
        for kinds in [_dispatch_read(relative, source)]
        if kinds["case"] or kinds["code"]
    }
    for relative, kinds in found.items():
        registered = DISPATCH_TRUTH.get(relative, {})
        for kind in ("case", "code"):
            if kinds[kind]:
                assert kind in registered, f"{relative} 有 {kind} 分派但未登记真值源"
    for relative in DISPATCH_TRUTH:
        assert relative in found, f"{relative} 登记了分派，源里却已没有分派点"


# --- 帧载荷 interface ----------------------------------------------------------

_FRAMES = "sse/frameParser.ts"

#: 载荷 interface 所在的文件就是上面那份。它们与 `KNOWN_FRAMES` 白名单不同族：帧名对不对由
#: `_check_frames` 管，这里管的是**每一格字段名抄没抄对**。
_INTERFACE = re.compile(
    r"export interface (?P<name>[A-Za-z][A-Za-z0-9_]*) \{\n(?P<body>.*?)\n\}",
    re.DOTALL,
)
#: 成员行：两空格缩进 + 名 + 可选的 `?` + 冒号 + 空格。注释行以 `/` 起、方法行名后是 `(`，
#: 两者都进不来（`FrameSink` 因此即使被点名也只会读出零成员，见 `FRAME_TRUTH` 下方）。
#: 那枚可空标记的写法是 `\?` **再跟一个量词**（`(?P<optional>\?)?`）——漏掉外层那个 `?` 就成了
#: 「必须有一个字面问号」，于是一整族静默读出空集。`test_the_probe_reads_what_it_claims_to_read`
#: 的「每一枚点名项都有成员」正是挡这一发的：本闸第一版就写丢了它。
_IFACE_MEMBER = re.compile(r"^  (?P<key>[A-Za-z_][A-Za-z0-9_]*)(?P<optional>\?)?: ", re.MULTILINE)
#: 同一件事的**宽**版本：连非导出声明一起数。它只服务
#: `test_the_frame_probe_reads_what_it_claims_to_read` 那条「解析器不是瞎的」的判定——
#: `_INTERFACE` 只认 `export interface`，于是「新写一枚非导出的载荷 interface」会静默绕开
#: 完整性判定，而那句 docstring 若写「每一枚 interface」就是超售（2026-12-22 现量到）。
#: 本文件不打算把它放宽到「连非导出一起对拍」：非导出声明不是线协议（见下表）。
_IFACE_ANY = re.compile(r"^\s*(?:export )?interface (?P<name>[A-Za-z][A-Za-z0-9_]*)", re.MULTILINE)

#: 分帧器里**非导出**的 interface：本机拼装的中间形状，不是后端下发的载荷，
#: 故刻意不进 `FRAME_TRUTH`（射程本身由下面那发宽窄差集钉）。
#: 它与 `FRAME_INTERFACES_NOT_PINNED` 的分工不同——那一表是「导出但无后端真值源」，
#: 这一表是「根本不进解析射程」。空着的含义是「今天没有非导出声明」，由那一发完整性判定钉住。
_IFACES_NOT_EXPORTED: Final[frozenset[str]] = frozenset({"ParsedBlock"})


def _emitted_payload(frame: str) -> dict[str, object]:
    """把 `encode_sse` 交回的那一帧拆成 dict——**读客户端真收到的键集**，不读函数签名。

    为什么不按 `inspect.signature(stream.meta_frame)` 取形参名：那五枚形参恰好与函数体里
    那五枚字典键同名，于是「签名对而拼装错」这一发会被判成绿。真值只能是发射器的产物。
    拆法与 `frameParser.ts:parseBlock` 同一条规矩（取 `data:` 冒号后的内容，整行是一条 JSON）。
    """
    data_lines = [
        line.removeprefix("data:") for line in frame.split("\n") if line.startswith("data:")
    ]
    assert len(data_lines) == 1, f"探针帧的 data 行不是一行：{data_lines}"
    payload = json.loads(data_lines[0].lstrip())
    assert isinstance(payload, dict), f"探针帧的 data 不是对象：{payload!r}"
    return payload


def _probe_done_frame() -> dict[str, object]:
    """一发真的终帧。`role` 取 `MessageRole.ASSISTANT.value` 而不抄 `"assistant"`——
    发射点的两枚身份列就叫这两个名字，抄字面量等于在本闸里放第二份真值（规矩 16 的同族）。
    """
    probe = outcome.AnswerOutcome(
        content="探针正文",
        citations=(
            outcome.AnswerCitation(
                number=1,
                chunk_id=2,
                document_id=3,
                version_id=4,
                ordinal=0,
                title="探针来源",
                kind="text",
            ),
        ),
    )
    return _emitted_payload(
        stream.done_frame(
            outcome=probe,
            role=db_enums.MessageRole.ASSISTANT.value,
            ordinal=0,
        )
    )


def _frame_truths() -> dict[str, frozenset[str]]:
    done = _probe_done_frame()
    citations = done["citations"]
    assert isinstance(citations, list) and citations, "探针终帧没有引用行：Citation 那一族没得比对"
    first = citations[0]
    assert isinstance(first, dict), "探针终帧的引用项不是对象"
    meta = _emitted_payload(
        stream.meta_frame(
            session_id=1,
            message_id=2,
            model="probe-model",
            acl_version=3,
            # 档位串取自后端常量而不是字面量：它同时是本闸 `CHAT_MODES` 那一条的真值源。
            chain=chat.CHAT_MODE_FIXED,
        )
    )
    error = _emitted_payload(stream.error_frame(ValueError("探针")))
    return {
        "MetaFrame": frozenset(meta),
        "DoneFrame": frozenset(done),
        "Citation": frozenset(first),
        "StreamErrorFrame": frozenset(error),
    }


#: 界面声明的帧载荷 → 发射器此刻真正交出的键集（**导入期现量**，不抄清单）。
#: 为什么这一族必须钉：`vue-tsc` 只按 interface 校验**读写点**，而界面读
#: `answer.meta.chain` 之前先要有人把它写进 interface——少抄一格时 TS 侧的症状是
#: 「那个属性不存在」，可**多一格、错一格**（后端换名而界面留旧名）在界面不读它时全绿，
#: 读了它则恒 `undefined`，画出来是一格空白而不是错误。
#: 已知盲区（明登记）：本族只比对**键名集合**，不比对每格的类型与可空性。现量到一处这类差异：
#: `AnswerOutcome.requested_model` 与 `model` 在默认值上是空串 / `None`，`column_values()`
#: 因此**可能**交出 `null`，而 `frameParser.ts` 把两格都声明成非空的 `string`。
#: 生产路径今天到底会不会交出 `null` 没量过（那要看 `answer()` 有没有把链首填上），
#: 故登记不修；把可空性一起钉进本族属独立一格。
FRAME_TRUTH: Final[dict[str, frozenset[str]]] = _frame_truths()

#: 载荷之外、界面上仍然声明的 interface。`FrameSink` 是**我们自己的回调面**，
#: 后端没有任何东西与它对拍，所以它不进 `FRAME_TRUTH` 而不是漏了。
FRAME_INTERFACES_NOT_PINNED: Final[frozenset[str]] = frozenset({"FrameSink"})


def _frame_interfaces(source: str) -> dict[str, list[str]]:
    """interface 名 → 成员键序列（保留次序，重复由另一发判）。"""
    return {
        match.group("name"): [key for key, _optional in _IFACE_MEMBER.findall(match.group("body"))]
        for match in _INTERFACE.finditer(source)
    }


def _check_frame_keys(source: str, name: str) -> None:
    """界面声明的键集**等于**发射器交出的键集。"""
    interfaces = _frame_interfaces(source)
    assert name in interfaces, f"分帧器里已没有 `export interface {name}`——改名就同批改登记表"
    keys = set(interfaces[name])
    truth = FRAME_TRUTH[name]

    assert keys == truth, (
        f"{name} 与后端帧形不再同集：界面独有 {sorted(keys - truth)}，"
        f"后端独有 {sorted(truth - keys)}"
    )


@pytest.mark.parametrize("name", sorted(FRAME_TRUTH))
def test_each_declared_frame_interface_is_the_emitted_key_set(name: str) -> None:
    _check_frame_keys(_read(_FRAMES), name)


def _check_frame_registration(source: str) -> None:
    """双向完整性（与译名表、状态集合同判据）：新声明一枚 interface 而未点名，当场红。

    射程是**导出**声明（`_INTERFACE` 只认 `export interface`）；非导出那几枚由
    `test_the_frame_probe_reads_what_it_claims_to_read` 末尾的宽窄差集管，两发合起来才叫闭合。
    """
    found = set(_frame_interfaces(source))

    assert found == set(FRAME_TRUTH) | FRAME_INTERFACES_NOT_PINNED, (
        f"未登记：{sorted(found - set(FRAME_TRUTH) - FRAME_INTERFACES_NOT_PINNED)}；"
        f"已消失：{sorted((set(FRAME_TRUTH) | FRAME_INTERFACES_NOT_PINNED) - found)}"
    )


def test_the_frame_registration_covers_every_declared_interface() -> None:
    _check_frame_registration(_read(_FRAMES))


def _check_frame_duplicates(source: str) -> None:
    """一枚 interface 里同名两格 → 红。判定住这里，正反两路共用（与 `_check_pool` 同律）。

    **立项前提 2026-12-22 被现量否证过一次**：本发第一版的 docstring 写「同名两格不报错，
    只让后一份静默顶掉前一份」，那是对象字面量的行为（`{a: 1, a: 2}` 静默取后者）。
    interface 里同名两格由 `vue-tsc` 报 **TS2300 Duplicate identifier**——本机 tsc 现量。
    这一发于是**不是**「挡住一件 TS 挡不住的事」，而是**把那条 TS 纪律钉进 `make test` 的射程**
    （`make frontend-build` 不在 `make test` 里，也不在 Python 工具链里——
    见 `rules/web.md` 第一节）。
    那句话必须按这个口径写：把它说成独有能力，下一次有人重构 TS 侧就会顺手删掉这一发。
    """
    for name, keys in _frame_interfaces(source).items():
        duplicates = {key for key in keys if keys.count(key) > 1}
        assert not duplicates, f"{name} 里 {sorted(duplicates)} 出现了不止一次"


def test_no_frame_interface_declares_the_same_key_twice() -> None:
    _check_frame_duplicates(_read(_FRAMES))


# --- 五帧的载荷去哪了（帧名维度的完整性）----------------------------------------

#: 帧名 → 钉住键集的 interface 名。`Citation` 不对应一枚帧名（它是 `done` 里的嵌套行），
#: 所以它出现在 `FRAME_TRUTH` 而**不**出现在这张表里。
FRAME_PAYLOAD_INTERFACES: Final[dict[str, str]] = {
    "meta": "MetaFrame",
    "done": "DoneFrame",
    "error": "StreamErrorFrame",
}
#: 有载荷、但载荷是**内联断言**（`frameParser.ts:dispatch` 里那句
#: `(payload as { text?: unknown }).text`），没有声明 interface，因此键集无人比对。
#: 登记成「刻意如此」而不是漏了——与 `FRAME_INTERFACES_NOT_PINNED` 同一纪律（2026-12-22 补：
#: 本族第一版只登记了 `FrameSink`，那是 interface 维度的完整性，帧名维度上 delta 是瞎的）。
FRAME_PAYLOADS_INLINE: Final[frozenset[str]] = frozenset({"delta"})
#: 无载荷帧：`encode_sse` 只发 `event: ping`，键集恒空，没有可比对的东西。
FRAME_PAYLOADS_EMPTY: Final[frozenset[str]] = frozenset({"ping"})


def _check_frame_payload_coverage(declared: set[str]) -> None:
    """发射器每发一帧，本闸对它的载荷**要么比对、要么明写为什么不比对**。

    挡的形状：后端加一帧 `tool`，前端在 `switch` 里补一个分支（于是 `_check_frames` 照绿），
    但它的载荷一格都没比对过——帧名维度的完整性与 interface 维度的完整性不是同一件事。
    """
    covered = set(FRAME_PAYLOAD_INTERFACES) | FRAME_PAYLOADS_INLINE | FRAME_PAYLOADS_EMPTY

    assert covered == declared, (
        f"载荷口径不闭合：无口径 {sorted(declared - covered)}，"
        f"已无此帧 {sorted(covered - declared)}"
    )
    # 指向的 interface 必须真在键集表里，否则这张表指着一枚已被删的声明而两发判定都绿。
    dangling = sorted(set(FRAME_PAYLOAD_INTERFACES.values()) - set(FRAME_TRUTH))
    assert not dangling, f"载荷表指向未进 `FRAME_TRUTH` 的 interface：{dangling}"


def test_every_emitted_frame_has_a_payload_verdict_or_a_declared_gap() -> None:
    _check_frame_payload_coverage(set(stream.FRAME_NAMES))


# --- 「走了哪条链」那一格只许读服务端签发的那一枚 --------------------------------

#: 界面里渲染**服务端签发链路**的每一处调用点（相对 src 的路径 → 必须逐字在场的表达式）。
#: 为什么要有这一发：`FRAME_TRUTH` 钉的是键集，钉不住**界面读哪一格**——把
#: `chatModeLabel(answer.meta.chain)` 改成回显页面的 `mode`，七道前端闸 + `vue-tsc` +
#: `make test` 全绿，而这一格存在的全部理由（客户端自报不等于服务端事实）当场被破。
#: 「写了新面而不登记 → 当场红」这一族此前只在 `test_frontend_form_gate.py` 那种
#: 全仓扫描式黑名单上兑现过，这里是第一枚「读了另一格就红」的正向锚。
#: 数量判**恰为一**（与 `tests/test_frontend_markdown_gate.py` 同律）：两枚说明有人加了
#: 第二处渲染，零枚说明锚点已被顺手改掉——两者都不该静默。
CHAIN_READ_SITES: Final[dict[str, str]] = {
    "features/chat/AnswerDoneBlock.vue": "chatModeLabel(answer.meta.chain)",
}


def _check_chain_read_sites(source: str, relative: str) -> None:
    anchor = CHAIN_READ_SITES[relative]
    count = source.count(anchor)

    assert count == 1, (
        f"{relative} 里 `{anchor}` 命中 {count} 次（应为恰 1 次）："
        "0 次是这一格改了读法，>1 次是多出一处渲染"
    )
    # 同一文件里绝不许出现「把页面选的档位画进回答元信息」的形状。
    # 按调用式扫而不是按裸名扫：`mode` 这个词在别处另有含义（同 `password_length_issue` 那一课）。
    echoed = re.findall(r"chatModeLabel\(\s*(?!answer\.meta\.chain)[\w.]+\s*\)", source)
    assert not echoed, f"{relative} 用 {echoed} 渲染链路——那一格只许读服务端回的 `meta.chain`"


def test_the_chain_cell_reads_the_server_issued_frame_field() -> None:
    for relative in sorted(CHAIN_READ_SITES):
        _check_chain_read_sites(_read(relative), relative)


# --- 分帧器管了几种帧 ----------------------------------------------------------


def _handled_frames(source: str) -> set[str]:
    """分帧器实际接住的帧名。

    `meta` 在 `switch` 之前用 `if` 单独判（它是「恒首帧」那条纪律的兑现点），所以两处都读。
    """
    return set(_CASE.findall(source)) | set(re.findall(r"parsed\.event === '([a-z_]+)'", source))


def _check_frames(source: str) -> None:
    """`frameParser` 处理的帧名必须**等于** `kb.api.stream` 的全部发射名。

    第一道闸证的是 `enums.ts` 抄对了；这里证的是**分帧器真的都管了**。少一帧不会红：
    未进 `switch` 的帧名走 `default: return`，也就是安静地丢一帧。
    """
    handled = _handled_frames(source)
    declared = set(stream.FRAME_NAMES)

    missing = sorted(declared - handled)
    extra = sorted(handled - declared)
    assert handled == declared, f"分帧器与发射器不再同集：只管了 {missing}，多管了 {extra}"


def test_the_parser_handles_every_frame_the_emitter_declares() -> None:
    _check_frames(_read(_FRAMES))


# --- 点名项自己还站得住吗 -------------------------------------------------------


def test_the_named_handler_codes_are_still_literals_in_src() -> None:
    """`_HANDLER_CODES` 是本闸唯一**手抄**的后端事实，所以给它一发反证。

    不这么写就会长成第二种坏法：后端把 `internal_error` 改名，登记表还留着旧名，于是界面
    继续「认识」一枚没人再发的码，而真正的新码反倒不在放行集里。这一发不求完备
    （完备就是重做一遍 AST 扫描），只求「这两个字面量仍在 `src/kb` 里以带引号的形式出现」。
    """
    blob = "\n".join(
        path.read_text(encoding="utf-8") for path in (_ROOT / "src" / "kb").rglob("*.py")
    )
    for code in _HANDLER_CODES:
        assert f'"{code}"' in blob or f"'{code}'" in blob or f'"{code}"' in blob, (
            f"{code} 在 src/kb 里已没有字面量形态——是改名了？那就同时改本闸的名单"
        )


def test_the_probe_reads_what_it_claims_to_read() -> None:
    """防「判据自己坏掉」：本闸的解析器都必须在现树上读到非空结果。

    空集会让上面每一条**恒真**（`⊆` 对空集成立、集合相等对两个空集成立），
    于是整道闸从对拍退化成什么都不断言，而摘要照旧全绿。

    **帧载荷那一族另立一发**（`test_the_frame_probe_reads_what_it_claims_to_read`）：
    本发是「第一个失败的 assert 就终止」的形状，而 RED 期译名表那一条必然先红——
    把帧族的非空判定并进来，它会在整段实现落地前**永远读不到**，
    于是这一格在最需要它的时候（判据刚写完、还没人验过）恰好是瞎的。
    """
    pools = _pools(_read(_LABELS))
    # 这里**不钉枚数**：写死一个「14」会让下一次正常加表变成修一个不相关的常数，
    # 而那一格的原始目的只是「解析器不是瞎的」。结构判定给得出同一件事：
    # 张数与登记表相等、每张表至少解析出一个成员。
    assert len(pools) == len(POOL_TRUTH) > 0
    assert all(len(members) > 0 for members in pools.values()), "有空表：解析器没读到内容"

    sets = _literal_sets(_frontend_sources())
    assert len(sets) == len(SET_TRUTH) + len(DERIVED_SETS)
    assert sum(len(v) for k, v in sets.items() if k not in DERIVED_SETS) > 0

    seen = {
        kind
        for relative, source in _frontend_sources().items()
        for kinds in [_dispatch_read(relative, source)]
        for kind, values in kinds.items()
        if values
    }
    assert seen == {"case", "code"}, f"分派形状读不到预期的两族：{sorted(seen)}"


def test_the_frame_probe_reads_what_it_claims_to_read() -> None:
    """帧载荷那一族同样不能是瞎的，且它必须**独立成发**。

    `_INTERFACE` 若因缩进或大括号换行而一格读不到，
    `test_each_declared_frame_interface_is_the_emitted_key_set` 会红在「interface 不在场」上，
    但 `_check_frame_registration` 的「已消失」那一半会把它误读成「前端删了载荷」——
    所以这里先证「读到的是全部声明，且每一枚点名项都有成员」。
    """
    source = _read(_FRAMES)
    interfaces = _frame_interfaces(source)
    assert len(interfaces) == len(FRAME_TRUTH) + len(FRAME_INTERFACES_NOT_PINNED), (
        f"分帧器里解析出的 interface 与两张名单的并不上：{sorted(interfaces)}"
    )
    for name in sorted(FRAME_TRUTH):
        assert interfaces[name], f"{name} 一个成员都没读到：`_IFACE_MEMBER` 的缩进判据坏了"
    # 真值侧也不能是空集——它由发射器现量，空集意味着 `encode_sse` 交回了空对象。
    assert all(len(keys) > 0 for keys in FRAME_TRUTH.values()), "后端帧形读出空集"

    # 射程本身也要量一次：宽窄两版解析的差集**恰等于**登记表里的非导出声明。
    # 少了这一发，「`_INTERFACE` 只认 `export`」就是一句没写在 docstring 里的超售——
    # 有人新写一枚非导出的载荷 interface，完整性判定与上面那条计数都会照绿（2026-12-22 现量：
    # 本文件当时有 6 枚 interface 声明而闸只读到 5 枚，缺席那枚是 `ParsedBlock`）。
    every = set(_IFACE_ANY.findall(source))
    assert every - set(interfaces) == set(_IFACES_NOT_EXPORTED), (
        f"非导出声明与登记表不符：只在源码 {sorted(every - set(interfaces))}，"
        f"只在名单 {sorted(set(_IFACES_NOT_EXPORTED) - every)}"
    )


# --- 变异：证明这些断言有牙齿 ---------------------------------------------------

#: 每发变异是「(源文件, 原文锚点, 变异后, 该红的那一发判定)」。
#: 判定以 `Callable[[str], None]` 的形式点名**真函数**，而不是在反证里重抄一遍比较——
#: 重抄的话，判定被改松时反证会照样绿，那是假牙齿（理由写在 `_check_pool` 上方）。
_MUTATIONS: Final[dict[str, tuple[str, str, str, Callable[[str], None]]]] = {
    # 译名表少一档 / 多一档：相等判定必须红。
    "add_a_label": (
        _LABELS,
        "  everyone: '全员',\n",
        "  everybody: '全员',\n",
        lambda mutated: _check_pool(mutated, "PRINCIPAL_TYPE_LABELS"),
    ),
    "drop_a_label": (
        _LABELS,
        "  stale: '已过期',\n",
        "",
        lambda mutated: _check_pool(mutated, "VERSION_STATUS_LABELS"),
    ),
    # 状态集合里写一枚后端没有的名字：子集判定必须红。本闸立项时现量到的正是这一发
    # （`jobTone.ts` 曾带着 `chunking` / `embedding` / `waiting` 三档）。
    "invented_status": (
        _JOB_TONE,
        "'parsing', 'indexing'",
        "'parsing', 'indexing', 'embedding'",
        lambda mutated: _check_status_set(
            {_JOB_TONE: mutated}, f"{_JOB_TONE}:IN_PROGRESS_STATUSES"
        ),
    ),
    # 一枚未登记的同类集合：完整性判定必须红。挡的是「新写一张表就绕过了闸」。
    "unregistered_set": (
        _JOB_TONE,
        "const DONE_STATUSES:",
        "const RETRY_STATUSES: ReadonlySet<string> = new Set<string>(['retrying']);"
        "\nconst DONE_STATUSES:",
        # 完整性判定读的是**整棵树**，所以变异只换掉那一枚文件，其余按原样并进去。
        lambda mutated: _check_set_registration({**_frontend_sources(), _JOB_TONE: mutated}),
    ),
    # 分派码打错一个字母：分派判定必须红。
    "typo_code": (
        "features/documents/UploadDialog.vue",
        "case 'unsupported_format':",
        "case 'unsupported_fomat':",
        lambda mutated: _check_dispatch("features/documents/UploadDialog.vue", mutated),
    ),
    # 分帧器把 ping 改成一枚没人发的名字：帧覆盖判定必须红（两族判定都该红，取覆盖那一族）。
    "drop_frame": (
        _FRAMES,
        "case 'ping':",
        "case 'pong':",
        lambda mutated: _check_frames(mutated),
    ),
    # 帧里摘掉一格：界面从此读 `undefined`，画出来是一格空白而不是一句报错。
    # 这一枚锚点选的是**后端在发而界面没抄**那一族的原型（`MetaFrame` 曾整格漏掉 `chain`）。
    "drop_a_frame_key": (
        _FRAMES,
        "  acl_version: number;\n",
        "",
        lambda mutated: _check_frame_keys(mutated, "MetaFrame"),
    ),
    # 新声明一枚载荷而不点名：完整性判定必须红（与 `unregistered_set` 同判据、不同族）。
    "unregistered_frame": (
        _FRAMES,
        "export interface MetaFrame {",
        "export interface BogusFrame {\n  zzz: string;\n}\n\nexport interface MetaFrame {",
        lambda mutated: _check_frame_registration(mutated),
    ),
    # **反方向**：界面多抄一格而后端不发。上面那枚 `drop_a_frame_key` 证的是「后端在发而界面少抄」，
    # 两支的症状不同（前者画成空白，后者读成 `undefined` 且永不报错），而相等判定本该同时抓住两者——
    # 只证一支就是「比较被写成子集」时反证照样绿（本仓 2026-12-21 量过同族形状）。
    "add_a_frame_key": (
        _FRAMES,
        "  acl_version: number;\n",
        "  acl_version: number;\n  bogus_field: string;\n",
        lambda mutated: _check_frame_keys(mutated, "MetaFrame"),
    ),
    # interface 里同名两格：重复判定必须红。立项前提已由 TS2300 改写，见 `_check_frame_duplicates`。
    "duplicate_frame_key": (
        _FRAMES,
        "  session_id: number;\n",
        "  session_id: number;\n  session_id: number;\n",
        _check_frame_duplicates,
    ),
    # 把服务端签发的那一格换成回显页面选择：回显不变量必须红。
    # 这一枚是本格最想要的牙齿——它是那一格存在的全部理由，而键集闸对它完全失明
    # （键名一个都没变，变的只是**读哪一格**）。
    "echo_client_mode": (
        "features/chat/AnswerDoneBlock.vue",
        "chatModeLabel(answer.meta.chain)",
        "chatModeLabel(mode)",
        lambda mutated: _check_chain_read_sites(mutated, "features/chat/AnswerDoneBlock.vue"),
    ),
    # 元信息那一格里出现第二处同族渲染：恰为一枚的数量判定必须红。
    "second_chain_site": (
        "features/chat/AnswerDoneBlock.vue",
        "chatModeLabel(answer.meta.chain)",
        "chatModeLabel(answer.meta.chain) / chatModeLabel(answer.meta.chain)",
        lambda mutated: _check_chain_read_sites(mutated, "features/chat/AnswerDoneBlock.vue"),
    ),
}


@pytest.mark.parametrize("name", sorted(_MUTATIONS))
def test_a_mutated_literal_would_actually_be_reported(name: str) -> None:
    """每发变异都必须让对应判定红——**在内存里改，不落盘**。

    不写盘是刻意的：本闸跑在 `make test-cov` 那一通的中途，变异若没还原，下一通就会拿一份
    被改脏的契约当基线。写盘还原要额外一发「逐字相同」的断言才敢信，而纯文本变异让这件事
    根本不需要被保证。
    """
    relative, needle, replacement, check = _MUTATIONS[name]
    original = _read(relative)
    # 判**恰为一次**而不是「在场」：`replace(..., 1)` 在锚点重复命中时会静默改到第一处，
    # 而第一处未必是判据点名要动的那一格——同族现量读数在 `docs/progress/p8-round3.md` 格 8
    # （`docs/api.md` 的小节标题命中三次）。命中两次以上时这一发红，而不是给出一条假的牙齿证据。
    assert original.count(needle) == 1, (
        f"变异锚点命中 {original.count(needle)} 次，改不到判据那一格：{name} / {needle!r}"
    )
    mutated = original.replace(needle, replacement, 1)
    assert mutated != original, f"{name} 改完逐字未变"

    with pytest.raises(AssertionError):
        check(mutated)


def test_the_mutations_are_not_no_ops() -> None:
    """变异的三件前置：锚点在、替换与原文不同、且**当前树上的真判定是绿的**。

    第三件是这一族的守恒项：若真判定本身已经红了，上面那发就退化成「红确实让红变红」，
    什么也不证。所以这里显式跑一遍未变异的判定，当场要求它们各自通过。
    「锚点唯一」在这里也数一遍（而不是只数 `in`）：两发变异共用一枚锚点时，
    第一处改完第二处就不在场了——那种形状下 `in` 会绿而判定早已改不动目标格。
    """
    for name, (relative, needle, replacement, check) in _MUTATIONS.items():
        source = _read(relative)
        assert source.count(needle) == 1, (
            f"{name} 的锚点在 {relative} 里命中 {source.count(needle)} 次"
        )
        assert needle != replacement, f"{name} 的替换与原文一样，那是假反证"
        check(source)
