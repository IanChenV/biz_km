"""`hop_dedupe_key` 的拼串形状与白名单：幂等键的**唯一**产地在这里被钉住。

这个函数只有三行有效代码，值得单独一份文件的原因不是覆盖率，是它坏了以后的形状：
键拼错不报错。`enqueue` 只按 `(tenant_id, dedupe_key)` 做幂等，一个「多了一段」「少了一段」
的键照样入库，只是**再也不会命中**——表现是「重放一次就重烧一遍 embedding」，
而 cost 记账上看不出异常。所以这里的断言全都是**字面串**与**结构**，不是行为。

三类会被人改错的形状各有独立用例，别合并：
段数与次序（`{kind}:{version}:a{round}`）、白名单四员（漏一个 = 那一跳没有键）、
`attempt` 必带（去掉它 = 永久失败后重排被幂等吃掉且零报错）。

`keys.py` 与 `states.py` 对裸串的取舍**刻意不同**，由
`test_a_bare_string_is_not_a_hop_even_though_states_accepts_one` 钉住，
否则下一个人会「顺手统一」成一样的判据。
"""

from __future__ import annotations

import re

import pytest

from kb.core.errors import AppError
from kb.db.models.enums import JobKind
from kb.services.ingest.keys import FIRST_ATTEMPT, HOP_KINDS, hop_dedupe_key
from kb.services.ingest.states import entry_states

#: 键的白名单字符集：小写枚举 value + 十进制整数 + 常量前缀 `a`。
#: 与 `workers/queue.py` 的 `_require_dedupe_key`（挡空白与超长）不是同一件事：
#: 那条管「能不能入库」，这条管「拼出来的还是不是导入链的键」。
_KEY_SHAPE = re.compile(r"^[a-z_]+:\d+:a\d+$")

#: `HOP_KINDS` 的串序**就是**链路次序。改顺序只影响报错文本里那份清单的可读性，
#: 因此除了字面串序没有别的判据看得见它。
_EXPECTED_HOPS: tuple[str, ...] = ("parse", "chunk", "embed", "index")


def test_the_key_is_exactly_kind_version_round() -> None:
    """唯一一次「这个串长什么样」的人读声明。

    不要把它改成 `assert key == f"{kind.value}:{vid}:a1"`——那样等于用被测实现验被测实现。
    """
    assert hop_dedupe_key(JobKind.PARSE, 9) == "parse:9:a1"
    assert hop_dedupe_key(JobKind.INDEX, 9, 3) == "index:9:a3"


def test_the_default_attempt_is_the_first_round() -> None:
    """默认值承重的是「受理侧没有既有行」这一句，不是 `1` 这个数字本身。

    `attempt` 只能取自 job 行（自报的值在租约易主后就是错的），而受理时压根没有行，
    所以恒为 `FIRST_ATTEMPT`。把它改成 `0` 会让「同一版第一轮 PARSE」在重切重排那天
    与 `handlers` 里取 `attempts`（从 1 起）算出的键**指向同一次执行的两种写法**——
    那正是 docstring 里「两个键指向同一轮」的形状。
    """
    assert FIRST_ATTEMPT == 1
    assert hop_dedupe_key(JobKind.CHUNK, 3) == hop_dedupe_key(JobKind.CHUNK, 3, FIRST_ATTEMPT)
    assert hop_dedupe_key(JobKind.CHUNK, 3) == "chunk:3:a1"


def test_the_hop_whitelist_is_pinned_in_chain_order() -> None:
    assert tuple(kind.value for kind in HOP_KINDS) == _EXPECTED_HOPS


def test_the_whitelist_excludes_exactly_the_non_hop_kinds() -> None:
    """补集按**集合**钉，不是「HOP_KINDS 有四员」。

    `JobKind` 加一员而没进白名单，这条会红并逼出一个判断：它是导入链的一跳，
    还是 `ACL_RECOMPUTE` 那种「键形状不同、另有产地」的作业。只数数量的话，
    「删掉 EMBED 同时留下两个非跳成员」也算通过。

    `CONTACT_SYNC`（P7 第一轮 2026-12-15 落 0006）走的是第二条：它不是四跳之一，压根没有
    version 坐标——它的键是租户级时间桶，形状与 `hop_dedupe_key` 的 `kind:{version}:a{attempt}`
    不同族。把它放进来是**必须的**而不是可选的：`hop_dedupe_key` 的签名要求 version_id，
    通讯录作业给不出，放行只会造出一枚没人能解释的键。
    """
    assert set(HOP_KINDS) <= set(JobKind)
    assert {kind.value for kind in set(JobKind) - set(HOP_KINDS)} == {
        "acl_recompute",
        "reindex_all",
        "contact_sync",
    }


@pytest.mark.parametrize("kind", [JobKind.ACL_RECOMPUTE, JobKind.REINDEX_ALL, JobKind.CONTACT_SYNC])
def test_a_non_hop_kind_is_refused_before_it_reaches_the_queue(kind: JobKind) -> None:
    """`ACL_RECOMPUTE` 的键含 batch 段、`REINDEX_ALL` 与 `CONTACT_SYNC` 压根没有 version 坐标。

    放它们过白名单的后果是**两种形状混进同一个函数**，而混形的键在 `enqueue` 眼里
    与普通键无异——它照样入库，只是再没有一处能解释那一段数字是什么。
    """
    with pytest.raises(ValueError, match="hop_dedupe_key 只接受导入链的跳") as excinfo:
        hop_dedupe_key(kind, 7)

    assert kind.value in str(excinfo.value)


def test_a_bare_string_is_not_a_hop_even_though_states_accepts_one() -> None:
    """两处对裸串的取舍相反，且都是刻意的，别「顺手统一」。

    `states.py` 收裸串：写者名会从日志与后台过滤条件里以字符串形态回来（`StatusWriter`
    也不是 `JobKind`，没有现成的枚举可转）。这里的入参**每个调用点手里都是枚举字面量**
    （`intake.py` 与 ⑤ 的三个 handler），收裸串不会多救任何人，只会把
    `"parse"` 与 `JobKind.PARSE` 变成两种合法写法——两种写法拼出的串相同，但只有一种
    能过 `kind in HOP_KINDS` 之外的静态检查。
    """
    assert entry_states("chunk") == entry_states(JobKind.CHUNK.value)  # type: ignore[arg-type]

    with pytest.raises(ValueError) as excinfo:
        hop_dedupe_key("parse", 1)  # type: ignore[arg-type]

    assert not isinstance(excinfo.value, AppError)
    assert "'parse'" in str(excinfo.value)


def test_an_unknown_kind_names_every_permitted_one() -> None:
    """报错要自带许可清单，否则调用方只能回源码数：这是四员还是五员。"""
    with pytest.raises(ValueError) as excinfo:
        hop_dedupe_key("chunking", 1)  # type: ignore[arg-type]

    message = str(excinfo.value)
    for hop in _EXPECTED_HOPS:
        assert hop in message


@pytest.mark.parametrize("value", [0, -1, True, False, "9", None, 1.5])
def test_a_bad_version_id_is_refused_and_names_the_argument(value: object) -> None:
    """`version_id` 的形状错误是编程错误，**不是** 409。

    `True` 这一档看着无害，实际是本函数最坏的一个静默形状：`bool` 是 `int` 子类，
    不挡就与 `1` 同为「正整数」，但 `f":{True}"` 渲染成 `:True`，于是「第 9 版的 PARSE」
    有了两种键写法而幂等只认串相等——重放会重烧一遍 embedding 且不报错。

    这里**不**验上界（int64 / 列宽）：`version_id` 取自自增主键，超界的唯一路径是我们
    自己造了个假 id，而那在 `_require_target` 的租户校验处先炸。在这里再挡一遍就是给
    同一个判据第二个产地，与 `keys.py:18-23` 那句「不再验字符集与列宽」同一条 doctrine。
    """
    with pytest.raises(ValueError, match="version_id 必须是正整数") as excinfo:
        hop_dedupe_key(JobKind.PARSE, value)  # type: ignore[arg-type]

    assert not isinstance(excinfo.value, AppError)


@pytest.mark.parametrize("value", [0, -3, True, "1", None])
def test_a_bad_attempt_is_named_as_attempt_not_as_version_id(value: object) -> None:
    """两个参数共用 `require_positive_id`，报错要点名**是哪一个**。

    只说「必须是正整数」时，调用方得自己数位置才知道写坏的是第三参——而 attempt 是那个
    有默认值的，最容易被漏看。
    """
    with pytest.raises(ValueError, match="attempt 必须是正整数") as excinfo:
        hop_dedupe_key(JobKind.EMBED, 4, value)  # type: ignore[arg-type]

    assert "version_id" not in str(excinfo.value)


@pytest.mark.parametrize("kind", list(HOP_KINDS))
@pytest.mark.parametrize(("version_id", "attempt"), [(1, 1), (7, 2), (2**62, 9)])
def test_every_key_the_function_emits_is_inside_the_whitelist(
    kind: JobKind, version_id: int, attempt: int
) -> None:
    """字符集是**白名单的性质**，`keys.py:20-23` 这句话由这条用例执行。

    它同时挡住两件事：键里冒出大小写不敏感的片段（MySQL 侧 `utf8mb4_0900_ai_ci` 会折叠，
    已实测 `'a'='A'` 为真，于是「换个大小写重传」重复排队），以及键里混进文件名或 slug
    （原始文件名当键会让一次改名变成一次新作业，且那条差异在 SQLite 上看不见）。
    """
    key = hop_dedupe_key(kind, version_id, attempt)

    assert _KEY_SHAPE.fullmatch(key) is not None, key
    assert key == key.lower()
    assert key.count(":") == 2, f"键必须是三段，多一段就换了产地: {key}"


def test_replaying_the_same_round_is_idempotent_and_a_new_round_is_not() -> None:
    """幂等语义的两个方向一起钉：只断「相同输入得相同串」测不出键里丢了 attempt。

    少了 `a{round}` 段，那条等式**照样成立**（同一版永远同一个键），而它的后果是
    「永久失败后运维重排」被幂等吃掉——`enqueue` 回读那条 `status=failed` 的旧行直接返回，
    新作业压根不进队，零报错。所以承重的是这一条负方向。
    """
    assert hop_dedupe_key(JobKind.PARSE, 12, 1) == hop_dedupe_key(JobKind.PARSE, 12, 1)
    assert hop_dedupe_key(JobKind.PARSE, 12, 1) != hop_dedupe_key(JobKind.PARSE, 12, 2)
    assert hop_dedupe_key(JobKind.PARSE, 12, 1) != hop_dedupe_key(JobKind.CHUNK, 12, 1)
    assert hop_dedupe_key(JobKind.PARSE, 12, 1) != hop_dedupe_key(JobKind.PARSE, 13, 1)


def test_the_key_does_not_carry_a_tenant_segment() -> None:
    """租户段属于**唯一索引**，不属于键。

    `ingest_job` 的约束是 `(tenant_id, dedupe_key)`（迁移 `0003`），把 tenant 再塞进串里
    不会多挡一次跨租重复，只会让同一版在两个租户视角下长成两个串——而排查时
    「键里为什么有租户号」没有人答得上来。加这一段是一次显式动作，得先说清它挡什么。
    """
    assert hop_dedupe_key(JobKind.EMBED, 5).split(":")[0] == "embed"
