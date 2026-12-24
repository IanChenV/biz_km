r"""口令的「可猜性」材料：弱口令词根表、键盘行表、归一化、四条形状判据。

本模块**只出事实不出裁决**——每个判定函数回答「这一串是不是这个形状」，
而「是不是因此拒掉它、对用户怎么说」全部住在 `credentials.py`。
分成两层的理由与 `core/credentials.py` 把「散列」和「长度策略」分开同一条：
形状判据是可枚举的算法，话术是策略，混在一起就没人能说清「改一句话术」算不算改判据。

五条只在本模块成立的口径。

**一、名单是派生的，不是抄来的。** 词根表与尾部表做笛卡尔积，再加一小撮
手写全串，条目数随两张表相乘而长。这么写的直接好处是**下界改天时名单自己变宽**：
真正筛掉「password」这种经典弱口令的是长度下界（8 字符进不了门）而不是名单，
抄一份现成的 100 条 top-100 列表进来，在一座下界为 12 的库里大部分条目是死条目，
而读代码的人会以为字典那一档已经做了。筛法见 `weak_password_entries`。

**二、这份名单不是泄露语料。** NIST SP 800-63B §5.1.1.2 要求 blocklist 含**被泄露过的口令**，
而本仓没有任何泄露语料，也不打算在这一步引入一份需要外部下载、需要人维护的数据文件。
所以本表覆盖的是「人直接敲了一个常见词 + 年份尾巴」这一型，不覆盖「曾在某次泄露里出现过」
那一型。这条射程边界必须写在模块头而不是留给下一位发现——替换成本表为真语料是**另一格决策**
（数据从哪来、多久更新、谁审它），登记在 `docs/handoff/2026-12-22-在册未收口项.md`。

**三、归一只吃分隔符，不吃字母替换。** 大小写与 `-_.@#` 加空白会被抹掉，因为人在口令里敲它们
多半是排版习惯（`Password-2026` 与 `password2026` 是同一个决定；顺带地，
`pass@word2026` 也落进同一格——把符号当分隔符的人，和把符号当排版的人，撞的是同一个词根）。
但**不做 leet 还原**：`p@ssw0rd2026` 抹掉 `@` 之后是 `pssw0rd2026`，仍然不等于任何条目，
于是放行。「0→o、1→i、$→s」的替换表是无底洞，做完还得回答「为什么只有这三个而 `|`→`l` 没有」，
代价是每一条在册口令都要重新过一遍。词根表里那枚 `passw0rd` 是**一条具体的已知写法**，
不是替换规则——两者的区别正是本条要说清的。
这一档的取舍在 `tests/test_core_password_policy.py` 钉成反向对照，不许被读成「变体也挡了」。

**四、`normalize_password_shape` 与入库归一是两件事。** 用户名与租户标识落库前走
`services/roster` 那几发 strip/lower（`utf8mb4_0900_ai_ci` 在列侧还会再折一次大小写），
而口令**从不入库明文**——这里的归一只活在一次请求的生命周期里，用来把「同一种可猜形状」
映到同一个可比串。不要把它当成「口令被规范化后存储」的证据，也不要拿它去比对库里的东西。

**五、形状判据一律返回 bool，不返回命中的子串。** 返回子串会诱导调用方把它拼进拒止消息，
而 `ValidationError` 的 detail 会进日志（`core/errors.py`），于是「命中了 `qwertyuiop`」
这句话就是在回显用户口令的一部分。消息怎么写住 `credentials.py`，这一层不给原料。
"""

from __future__ import annotations

from itertools import pairwise
from typing import Final

#: 归一化吃掉的字符：分隔符与空白。字母、数字、其余符号一律保留。
_SEPARATORS: Final = frozenset("-_.@# \t\n")

#: 常见词根。**刻意不收** `qwerty` 一族（那是键盘行那一档的证据，收进名单会让两档互相顶替）。
COMMON_WEAK_STEMS: Final[frozenset[str]] = frozenset({
    "password",
    "passwd",
    "passw0rd",  # 这里的 0 是「原样敲错」那一型，不是 leet 规则：本模块没有替换表（口径三）
    "passphrase",
    "admin",
    "administrator",
    "superadmin",
    "iloveyou",
    "letmein",
    "welcome",
    "changeme",
    "trustno1",
    "sunshine",
    "princess",
    "football",
    "baseball",
    "dragon",
    "monkey",
    "master",
    "gateway",
    "company",
    "corporate",
    "tenant",
    "template",
    "knight",
})

#: 人给常见词加的那一层尾巴：年份、顺序数、以及中文语境里当吉利数用的那几枚。
COMMON_WEAK_SUFFIXES: Final[tuple[str, ...]] = (
    "",
    "1",
    "12",
    "123",
    "1234",
    "12345",
    "123456",
    "007",
    "000",
    "168",
    "520",
    "666",
    "888",
    "1314",
    "2024",
    "2025",
    "2026",
    "2027",
    "2028",
)

#: 派生规则盖不住的手写全串（整串本身就是一个常见短语，不是「词根 + 尾巴」）。
COMMON_WEAK_LITERALS: Final[frozenset[str]] = frozenset({
    "administrator1",
    "iloveyou5201314",
    "welcometomyhome",
})

#: **未按下界筛过**的全部候选（已归一）。短于下界的条目命中不了——那正是
#: `weak_password_entries` 存在的理由，所以这一枚不直接给策略用。
WEAK_PASSWORD_CANDIDATES: Final[frozenset[str]] = frozenset(
    {stem + tail for stem in COMMON_WEAK_STEMS for tail in COMMON_WEAK_SUFFIXES}
    | set(COMMON_WEAK_LITERALS)
)

#: 键盘主区的三行（含 `;`，它和字母同手同排；不含数字行——数字连续由
#: `is_arithmetic_sequence` 覆盖，收进来会让两档说同一件事）。
KEYBOARD_ROWS: Final[tuple[str, ...]] = ("qwertyuiop", "asdfghjkl;", "zxcvbnm")

#: 键盘行连续段的最小长度。8 是「一整个手位」的量级：`qwertyu` 这种 7 段
#: 在真实词里几乎不出现，而 `qwertyuiop` 是典型的「长度够但完全没熵」。
KEYBOARD_RUN_MIN: Final = 8

#: 形状判据共用的最短长度。低于它的串在策略里先被长度拒掉，判什么都是白费；
#: 写成参数而不是硬编码，是为了让单测能直接喂短串验判据本身。
_SHAPE_MIN_CHARS: Final = 8

_DIGITS: Final = frozenset("0123456789")

#: 重复单元的穷举上限。4 已经盖住 `abab…` / `0x0x…` / `love…` 那一族；
#: 再往上就会把「两个真词拼起来的口令」读成重复（`knightknight` 是两枚词，不是一枚单元）。
_MAX_REPEAT_UNIT: Final = 4


def normalize_password_shape(value: str) -> str:
    """把一串折成「可猜性比对」用的形状：小写 + 去掉分隔符与空白。

    不校验类型（调用方拿到的是已经过 pydantic 或入口 strip 的串），也不判长度——
    长度那一档只有一个入口，住在 `credentials.password_length_issue`。
    """
    lowered = value.lower()
    return "".join(ch for ch in lowered if ch not in _SEPARATORS)


def weak_password_entries(min_chars: int) -> frozenset[str]:
    """按「归一后至少 `min_chars`」筛过的名单。

    参数而不是常量，是为了把「名单宽度取决于长度下界」这条依赖写成函数签名——
    本模块 import 不到 `PASSWORD_MIN_CHARS`（真值住在 `credentials.py`，反向 import 会成环），
    而这个环**正是**我们想要的形状：下界是策略，名单是材料。
    短于 `min_chars` 的条目留在这里没用（永远命中不了），所以由调用方筛掉。
    """
    return frozenset(entry for entry in WEAK_PASSWORD_CANDIDATES if len(entry) >= min_chars)


def is_digit_only(shape: str) -> bool:
    """整串只有 ASCII 数字。**不用 `str.isdigit()`**：它把全角数字（U+FF12 那一族）
    与 `½` 也算数字，于是同一句判据会对「看起来不像」的串说话，
    而消息里那句「只由数字组成」就成了假话。
    """
    return len(shape) >= 1 and all(ch in _DIGITS for ch in shape)


def is_arithmetic_sequence(shape: str) -> bool:
    """整串是逐位 +1 或 -1 的序列（长度 ≥ `_SHAPE_MIN_CHARS` 才算）。

    **只看整串**是这一档的射程，也是它不误伤的理由：字母表里的连续段会自然出现在真词里
    （`knight-2026-ab` 尾巴那两枚、`default` 里的 `def`），一段连续不构成弱口令；
    整串都是序列才意味着「长度不再增加搜索空间」。与 `has_keyboard_run` 的
    整串/子串之别是**有意的不对称**，两边的理由各自写在 docstring 里。

    相邻对一律走 `pairwise` 而不是 `zip(s, s[1:], strict=True)`：后者**恒抛**——
    `strict=True` 比的是两个可迭代对象的长度，而 `s[1:]` 永远比 `s` 短一位，
    于是任何长度达标的串都到不了判定（不是判错，是直接炸）。
    本模块写歪过一次，是在 GREEN 那一通以十九发同文 `ValueError` 现形的
    （同一次读数为何不能只靠「会不会红」定位，见 CLAUDE.md 硬规矩 24 的 RED 那一条）。
    """
    if len(shape) < _SHAPE_MIN_CHARS:
        return False
    steps = {ord(b) - ord(a) for a, b in pairwise(shape)}
    return steps in ({1}, {-1})


def has_keyboard_run(shape: str, *, min_len: int = KEYBOARD_RUN_MIN) -> bool:
    """串里含 ≥`min_len` 的键盘行连续段（正向或反向）。

    与上一档相反，这一档**按子串判**：一行的连续 8 枚不会出现在英文或拼音词里
    （`qwertyui`、`sdfghjkl`、`zxcvbnm` 都不是任何词的片段），所以按子串判的误伤面
    实测为零，而按整串判会漏掉 `qwertyuiop12` 这一型——那恰恰是最常见的一种写法。
    不在任何一行的字符（数字、符号）打断连续段而不是被跳过：`q1w2e3r4` 不是同一件事。
    """
    if len(shape) < min_len:
        return False
    for direction in (1, -1):
        streak = 1
        for prev, cur in pairwise(shape):
            if _adjacent_on_row(prev, cur, direction=direction):
                streak += 1
                if streak >= min_len:
                    return True
            else:
                streak = 1
    return False


def is_low_entropy_repeat(shape: str) -> bool:
    """整串由 ≤`_MAX_REPEAT_UNIT` 枚字符整数次重复而成，或不同字符数 ≤2。

    后者单独有一支，是因为 `abababababac` 这种「差一枚就整除」的串仍然只有两枚字符，
    而整除判据会放过它。真实代价是拒掉了「只用两个字符构造的口令」——那种口令的
    搜索空间确实就是 12 位二元，拒它没有争议。
    """
    if len(shape) < _SHAPE_MIN_CHARS:
        return False
    if len(set(shape)) <= 2:
        return True
    return any(
        len(shape) % unit == 0
        and len(shape) // unit >= 3
        and shape == shape[:unit] * (len(shape) // unit)
        for unit in range(1, _MAX_REPEAT_UNIT + 1)
    )


def _adjacent_on_row(prev: str, cur: str, *, direction: int) -> bool:
    """`cur` 是否与 `prev` 在同一行上相邻（按 `direction` 给的正反向）。"""
    for row in KEYBOARD_ROWS:
        try:
            pos = row.index(prev)
        except ValueError:
            continue
        target = pos + direction
        return 0 <= target < len(row) and row[target] == cur
    return False


__all__ = [
    "COMMON_WEAK_LITERALS",
    "COMMON_WEAK_STEMS",
    "COMMON_WEAK_SUFFIXES",
    "KEYBOARD_ROWS",
    "KEYBOARD_RUN_MIN",
    "WEAK_PASSWORD_CANDIDATES",
    "has_keyboard_run",
    "is_arithmetic_sequence",
    "is_digit_only",
    "is_low_entropy_repeat",
    "normalize_password_shape",
    "weak_password_entries",
]
