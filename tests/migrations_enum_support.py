"""ENUM 取值序的离线核对件（P7 第二轮 步 A'-1b）。

为什么单开一份：MySQL 的 ENUM 落库存的是**序号**，所以「既有取值的序号不许变」是物理契约，
而双流离线比对**看不见**它——把模型与迁移的取值一起挪到中间，两侧仍逐字符相等、门禁全绿
（2026-12-15 P7 第一轮 读数 A-1 第一次量到，实数在 `docs/archive/p7-round1.md.2026-12-15.md`；
同日步 A'-1b 复验：同一形状两侧同改，等价比对仍是绿的，红的只有本文件接住的那条）。
盲区修在比对本身，而不是给每一族各补一条守卫：一族一条的做法会让「新加的那一列没人管」成为
默认状态，所以这里读的是**流里出现的全部 ENUM 声明**——起点是 `SCHEMA_0001_ENUMS` 的键集，
后续 revision 新声明的列自动进射程（`enum_histories` 按流内次序收，不靠名单点名）。

判据的形状（**互为前缀**，不是「只能变长」）：

- 新串以旧串开头 = 末尾追加 ⇒ 既有行的序号不变，安全；
- 旧串以新串开头 = 从尾部摘值 ⇒ 存活取值的序号仍不变，安全（但库里若已有被摘那一档的行，
  会撞 1265，那是**离线看不见的一半**，`tests/test_migrations.py` 的降级那条只管得到它）；
- 其余任何形状（挪中间、改中间、摘中间）⇒ 至少一个存活取值的序号变了，必须红。

`SessionChannel = (web, robot, api)` 摘掉中间的 `robot` 会把 `api` 从 2 挪成 1，
而 `DocumentSource = (upload, manual, robot)` 摘掉末尾的 `robot` 不动任何存活序号——
**同族两列答案相反**，位置才是判据，所以这份文件按声明序读而不是按集合读。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

#: (表名, 列名)
EnumKey = tuple[str, str]
#: 按书写序的取值列表——**顺序即序号**，所以它是元组不是集合
EnumValues = tuple[str, ...]
StepKind = Literal["declare", "modify", "add", "drop"]

_QU = r"[`']?"
#: 列表项的开头：`(` 或 `,` 之后紧跟列名再跟 `ENUM(`。约束项以 CONSTRAINT / PRIMARY /
#: UNIQUE / KEY / FOREIGN 开头，撞不上这个形状；ENUM 标签内部也没有「逗号 + 裸标识符 + ENUM(」
_CREATE_ENUM_ITEM = re.compile(rf"(?:\(|,)\s*{_QU}(\w+){_QU}\s+ENUM\(([^)]*)\)", re.IGNORECASE)
_CREATE_HEAD = re.compile(rf"\ACREATE TABLE {_QU}(\w+){_QU}\b", re.IGNORECASE)
_ALTER_HEAD = re.compile(rf"\AALTER TABLE {_QU}(\w+){_QU}\b", re.IGNORECASE)
_ALTER_ENUM = re.compile(
    rf"\b(MODIFY|CHANGE|ADD)\s+(?:COLUMN\s+)?{_QU}(\w+){_QU}\s+ENUM\(([^)]*)\)",
    re.IGNORECASE,
)
_ALTER_ANY = re.compile(
    rf"\b(MODIFY|CHANGE|ADD|DROP)\s+(?:COLUMN\s+)?{_QU}(\w+){_QU}", re.IGNORECASE
)
_DROP_TABLE = re.compile(rf"\ADROP TABLE {_QU}(\w+){_QU}\b", re.IGNORECASE)


@dataclass(frozen=True)
class EnumStep:
    """某列在迁移流里被改写的一次。`values` 在 `drop` 时是它被撤掉前那份。"""

    kind: StepKind
    values: EnumValues


@dataclass(frozen=True)
class EnumColumn:
    """一列 ENUM 从 `0001` 到 head 的完整改写史（按流内次序）。"""

    key: EnumKey
    steps: tuple[EnumStep, ...]

    @property
    def dropped(self) -> bool:
        """终态是「已被撤掉」。DROP TABLE 撤的是**整表**，所以也算这一列 dropped。"""
        return bool(self.steps) and self.steps[-1].kind == "drop"

    @property
    def last_values(self) -> EnumValues:
        for step in reversed(self.steps):
            if step.kind != "drop":
                return step.values
        return ()


#: `0001_initial` 建出来的每一枚 ENUM 列及其取值序，**逐字冻结**。
#: 它冻结的是「历史」，不是「现在的模型」：改 `migrations/versions/0001_initial.py` 里任何
#: 一串 ENUM 都会让这份常量对不上，因为已经落过库的序号无法重算——那是「改初始迁移」这个动作
#: 唯一的可核对代价。模型侧后来追加的值不在这里（在这里反而是错的）。
SCHEMA_0001_ENUMS: dict[EnumKey, EnumValues] = {
    ("outbox_event", "status"): ("pending", "sent", "dead"),
    ("tenant", "status"): ("active", "suspended"),
    ("user", "role"): ("member", "dept_admin", "kb_admin", "auditor", "super_admin"),
    ("user", "status"): ("active", "disabled", "left"),
    ("user", "source"): ("wecom", "manual"),
    ("external_identity", "platform"): ("wecom", "dingtalk", "feishu"),
    ("knowledge_base", "status"): ("active", "archived"),
    ("qa_session", "channel"): ("web", "robot", "api"),
    ("document", "source"): ("upload", "manual", "robot"),
    ("document", "status"): ("draft", "active", "archived"),
    ("document", "acl_level"): ("private", "department", "public"),
    ("qa_message", "role"): ("user", "assistant"),
    ("acl_grant", "principal_type"): ("user", "department", "label", "everyone"),
    ("document_acl", "principal_type"): ("user", "department", "label", "everyone"),
    ("document_acl", "source"): ("level", "grant"),
    ("document_version", "status"): ("pending", "parsing", "indexing", "ready", "failed", "stale"),
    ("feedback", "vote"): ("up", "down"),
    ("feedback", "triage"): ("new", "confirmed", "in_progress", "resolved", "rejected"),
    ("chunk", "kind"): ("text", "table", "code", "list", "image_caption"),
    ("ingest_job", "kind"): ("parse", "chunk", "embed", "index", "acl_recompute", "reindex_all"),
    ("ingest_job", "status"): ("pending", "running", "succeeded", "failed", "canceled"),
}


def _statements(raw: Sequence[str]) -> list[str]:
    """剥注释、压空白，返回可判形状的语句列表。

    与 `tests/test_migrations.py` 的 `_clean_statements` 同一条剥离口径（同一个注释正则），
    但不共用：那份文件归一化的是「两侧可比」，这一份只关心「谁在第几位」。
    """
    out: list[str] = []
    for chunk in raw:
        body = re.sub(r"--[^\n]*", "", chunk)
        body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
        body = re.sub(r"\s+", " ", body).strip().rstrip(",")
        if body:
            out.append(body)
    return out


def _split_values(raw: str) -> EnumValues:
    return tuple(item.strip().strip("'") for item in raw.split(","))


def enum_declarations(stream: Sequence[str]) -> dict[EnumKey, EnumValues]:
    """读一侧 CREATE TABLE 里全部 ENUM 列的声明序（**按书写序**，不排序）。"""
    found: dict[EnumKey, EnumValues] = {}
    for statement in _statements(stream):
        head = _CREATE_HEAD.match(statement)
        if head is None:
            continue
        table = head.group(1)
        for column, values in _CREATE_ENUM_ITEM.findall(statement):
            key = (table, column)
            if key in found:
                raise AssertionError(f"{table}.{column} 的 CREATE TABLE 命中两条，基线无法定位")
            found[key] = _split_values(values)
    if not found:
        raise AssertionError("一条 ENUM 都没读到：量具失效，不是「本库没有枚举」")
    return found


def enum_histories(migration: Sequence[str]) -> dict[EnumKey, list[EnumStep]]:
    """按流内次序读出每列 ENUM 的改写史。认不出的形状一律 `AssertionError`。

    与折叠器同一 doctrine（归一化把真差异洗掉，比红得更早更糟）：这里静默跳过一条
    「看不懂的 ALTER」，就等于允许「迁移改了一列而它根本不在射程里」。
    """
    histories: dict[EnumKey, list[EnumStep]] = {}

    def record(key: EnumKey, step: EnumStep) -> None:
        histories.setdefault(key, []).append(step)

    for statement in _statements(migration):
        create = _CREATE_HEAD.match(statement)
        if create is not None:
            table = create.group(1)
            for column, values in _CREATE_ENUM_ITEM.findall(statement):
                record((table, column), EnumStep("declare", _split_values(values)))
            continue

        alter = _ALTER_HEAD.match(statement)
        if alter is None:
            dropped_table = _DROP_TABLE.match(statement)
            if dropped_table is not None:
                table = dropped_table.group(1)
                for key in [item for item in histories if item[0] == table]:
                    record(key, EnumStep("drop", histories[key][-1].values))
            continue

        table = alter.group(1)
        enum_change = _ALTER_ENUM.search(statement)
        if enum_change is not None:
            verb = enum_change.group(1).upper()
            column, values = enum_change.group(2), enum_change.group(3)
            if verb == "CHANGE":
                raise AssertionError(
                    f"{table}.{column} 的 ALTER 走的是 CHANGE：它同时改**列名**与**取值序**，"
                    "这一份只判后者，接住它得先决定改名那一半归谁。本文件不猜"
                )
            kind: StepKind = "modify" if verb == "MODIFY" else "add"
            record((table, column), EnumStep(kind, _split_values(values)))
            continue

        action = _ALTER_ANY.search(statement)
        if action is None:
            raise AssertionError(f"读不出形状的 ALTER：{statement[:160]!r}")
        verb, column = action.group(1).upper(), action.group(2)
        key = (table, column)
        if verb == "DROP":
            if key in histories:
                record(key, EnumStep("drop", histories[key][-1].values))
            continue
        if key in histories and "ENUM(" not in statement.upper():
            raise AssertionError(
                f"{table}.{column} 本是 ENUM 列，却被 {verb} 改成别的类型：取值序不再是契约。"
                "要么这一列的枚举史要显式收尾，要么本份要学它的新形状，别静默跳过"
                f"\n实得：{statement[:160]!r}"
            )
    return histories


def ordinal_shift(before: EnumValues, after: EnumValues) -> int | None:
    """两次声明之间第一个**序号变了**的下标；互为前缀时返回 None。

    「互为前缀」是「存活取值的序号不变」的充要条件：短的那串必须是长的那串的开头。
    两串**长度本来就允许不同**（末尾追加多一个、末尾摘值少一个），所以按短的走到头，
    不写 `strict=True`——那会把两种合法形状当场判错。
    """
    for index, (old, new) in enumerate(zip(before, after, strict=False)):
        if old != new:
            return index
    return None
