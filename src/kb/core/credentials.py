"""口令的散列与校验：stdlib `hashlib.scrypt`，零新依赖，串形自描述。

为什么是 scrypt 而不是 bcrypt / argon2：本轮的口径是「不为此加依赖」。`hashlib.scrypt`
由 OpenSSL 提供，是 CPU 与内存双向都硬的函数，参数写进串里就能日后进迁移；
而 passlib / argon2-cffi 都是新的二进制依赖（本仓对平台二进制依赖的态度写在
`docs/progress.md` 那条 pdfplumber 选型沿革里——不是「绝不带」，是「带了要能验」）。

五处会被人顺手写歪的地方：

1. **不提供参数旋钮。** `hash_password` 没有 `n=` / `iterations=` 这类默认参数。
   「别调小 n 迁就测试」如果靠 review 守，就一定守不住：签名上只要有旋钮，
   下一个赶时间的人会在某个调用点传一个小 n，而**那颗哈希从此看起来是合法的**——
   串形里明写着 `n=1024`，验也验得过，只有拿它去抗离线爆破时才发现抗不住。
   轮换参数属「改本文件常量 + 全库重算」，不属加一个默认参数。
2. **`maxmem` 必须显式给。** OpenSSL 的默认上限是 32MB，而本参数组合需要
   128·r·n = 128·8·32768 = 32MiB，**刚好撞上**——不传 `maxmem` 时那一次调用直接抛
   `ValueError`，不是「慢一点」而是「不工作」。成本本机现量：散列 0.0741s、
   校验 0.0721s（2026-12-16，开发机，同一枚参数；2026-12-15 那次量到的是 0.074s，
   两次独立测量同量级）。**秒数只能现量、不要当常数引用**：同一棵树连跑两通测试
   已经量到过 3.49s 的差（`docs/progress/p7-round2.md` 的步 A'-3e 那一节），这里同理；
   **生产机未量**，是在册未验项。
3. **验端的内存天花板是本模块唯一的反 DoS 闸。** 串形自带参数 = 写那一列的人控制着我们
   这次调用要分配多少内存（`password_hash` 一旦有通路被写入，比如日后名册端点写错列，
   就是这条）。所以 `parse_password_hash` 在算之前先按 `_MAX_WORK_MEMORY` 拒掉超限的参数组合，
   而不是把天花板交给 OpenSSL。`_MAX_R` / `_MAX_P` 只是让拒绝的理由更清楚的快速检查。
4. **0.074s 是成本不是收益。** 一次登录烧掉约 74ms 的 CPU，意味着这个端点本身就是一个
   便宜的放大面（约 13 QPS 吃满一核）。本轮**不落限流**（2026-12-16 用户裁决），
   代价改写成部署面的一句硬要求：进程与界面都不得直接暴露公网。这笔债点名在 CLAUDE.md
   的「仍在后面」，**写成未验项而不是「已缓解」**。
5. **校验失败一律返回 `False`，不抛。** `verify_password` 吃的是库里的一列，那一列可能是
   历史遗留、手工写入或被截断的串。让它抛 `ValueError` 的下场是一次登录变成 500
   （`core/errors.py` 没有 `ValueError` 映射，规矩 21），而正确的下场是「与口令错逐字同句的 401」。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import secrets
from typing import Final

#: 串形前缀。换算法（如日后真上 argon2）时改它，旧串仍能按自己的前缀验——
#: 这正是「自描述」的全部意义：轮换不需要一次全库改写。
ALGORITHM_PREFIX = "scrypt"

#: 现行参数。`n` 必须是 2 的幂且 > 1（OpenSSL 的硬约束）。
SCRYPT_N: Final = 2**15
SCRYPT_R: Final = 8
SCRYPT_P: Final = 1
SCRYPT_DKLEN: Final = 32
#: 每串随机盐的字节数。16 字节足以让「同口令不同串」成立，且不撑破列宽。
SALT_BYTES: Final = 16

#: 我们自己产出与校验时的内存上限（字节）。见模块头第 2 条。
SCRYPT_MAXMEM: Final = 128 * 1024 * 1024
#: **验端**愿意为单次调用分配的最大内存。它比 `SCRYPT_MAXMEM` 宽一档（4 倍），
#: 意思是「接受比现行更强的参数」，而同时是硬顶：超了就拒。两条方向不同的口径共用一个数，
#: 所以这里写清——放宽它是安全性决策，不是性能调优。
_MAX_WORK_MEMORY: Final = 512 * 1024 * 1024

#: 验串时接受的参数界。超出即拒（返回 `False`），不等 OpenSSL 先分配再失败。
_MAX_R: Final = 16
_MAX_P: Final = 8
_MAX_DKLEN: Final = 64
_MIN_DKLEN: Final = 16
_MIN_SALT_BYTES: Final = 8
_MAX_SALT_BYTES: Final = 64

#: 与 `api/identity.py` 的 `_ASCII_DIGITS` 同一条理由，同一形状：**不用 `str.isdigit()`**——
#: 它对全角数字与阿拉伯-印度数字返回 `True`，而 `int()` 照样认它们，于是 `n` 字段可以
#: 用四种写法表示同一个数；`int()` 还额外认前导空白、`+` 与下划线分组（`2_0_4_8`）。
#: 参数是**安全参数**，它的可读形状必须是唯一的，否则「同一条串两次解析出不同 n」这种事
#: 会在日志里长得像幻觉。（这里是第二份正则而不是 import 那一枚：`api/` 反过来依赖 `core/`，
#: 把身份头的形状闸挪进口令层等于给两个无关的判据建一条依赖边。）
_ASCII_DIGITS: Final = re.compile(r"\A[0-9]+\Z")

#: 串形：算法、n、r、p、盐、派生钥，六段，`$` 分隔。
_FIELD_COUNT: Final = 6
_SEPARATOR = "$"


def _memory_for(n: int, r: int) -> int:
    """这一组参数需要多少内存：OpenSSL 的公式是 128·r·n 字节，再加 1MB 余量。"""
    return 128 * r * n + 1024 * 1024


def _encode(raw: bytes) -> str:
    """标准 base64，不含换行。`$` 不在 base64 字母表内，所以分隔符不会与内容撞车。"""
    return base64.b64encode(raw).decode("ascii")


def _decode(text: str) -> bytes:
    """严格解码：字母表外的字符（含 `%`、空格、另一个 `$`）一律抛，由调用方翻成不可用。"""
    return base64.b64decode(text.encode("ascii"), validate=True)


def hash_password(password: str) -> str:
    """按现行参数散列，返回 `scrypt$n$r$p$salt_b64$hash_b64`。

    空口令**照样散列**——「不许给空口令建凭据」是策略，属登录期与建号期
    （`services/auth/login.py`、步 D' 的 CLI），不属这一层。这一层是纯函数：
    在这里加一条 if，等于让「什么算空口令」有两份判据（`""` 算而 `" "` 算不算？），
    而两份判据迟早分叉。
    """
    salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
        maxmem=_memory_for(SCRYPT_N, SCRYPT_R),
    )
    return _SEPARATOR.join(
        (
            ALGORITHM_PREFIX,
            str(SCRYPT_N),
            str(SCRYPT_R),
            str(SCRYPT_P),
            _encode(salt),
            _encode(digest),
        )
    )


def parse_password_hash(stored: str | None) -> tuple[int, int, int, bytes, bytes] | None:
    """拆成 `(n, r, p, salt, digest)`；任何不对的形状返回 `None`，不抛。

    单独暴露它是为了让用例能断「结构非法」而不是只能断「验不过」——
    否则「参数越界」与「口令错」这两种下场在测试里长得一模一样，
    而前者是我们的串形坏了、后者是用户输了错字，**该红的是不同的那一发**。
    """
    if not stored:
        return None
    parts = stored.split(_SEPARATOR)
    if len(parts) != _FIELD_COUNT or parts[0] != ALGORITHM_PREFIX:
        return None
    for field in parts[1:4]:
        if not _ASCII_DIGITS.match(field):
            return None
    try:
        n = int(parts[1])
        r = int(parts[2])
        p = int(parts[3])
        salt = _decode(parts[4])
        digest = _decode(parts[5])
    except (binascii.Error, UnicodeEncodeError, ValueError):
        return None
    if n < 2 or n & (n - 1):  # n 必须是 2 的幂且 >= 2
        return None
    if r < 1 or r > _MAX_R or p < 1 or p > _MAX_P:
        return None
    if not _MIN_SALT_BYTES <= len(salt) <= _MAX_SALT_BYTES:
        return None
    if not _MIN_DKLEN <= len(digest) <= _MAX_DKLEN:
        return None
    # 模块头第 3 条：天花板在这里生效，且在**分配之前**。
    if _memory_for(n, r) > _MAX_WORK_MEMORY:
        return None
    return (n, r, p, salt, digest)


def verify_password(password: str, stored: str | None) -> bool:
    """常量时间比对。`stored` 为 `None`、空串或形状非法一律 `False`（模块头第 5 条）。

    `dklen` 取的是**串里那一版**的长度而不是现行常量：一条 `dklen=64` 的历史串仍然验得过，
    这是「参数可以轮换、历史串不作废」的兑现方式。
    """
    parsed = parse_password_hash(stored)
    if parsed is None:
        return False
    n, r, p, salt, expected = parsed
    try:
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
            maxmem=_memory_for(n, r),
        )
    except ValueError:
        # 被 OpenSSL 拒（参数组合越界、熵源异常等）：那是「这条串不可用」，不是「服务坏了」。
        # 翻成 500 会让库里的一行坏数据变成一次全站故障。
        return False
    return hmac.compare_digest(actual, expected)


#: 「用户不存在」那一支照样要付一次 scrypt 的开销，否则**响应时间本身就是账号枚举器**：
#: 存在的账号慢 74ms、不存在的账号快 0ms，这比错误消息泄露得多——而消息那一半
#: 已经由 `services/auth/login.py` 的三支同句挡住了，时间这一半只能靠这条串。
#:
#: 它是**冻结的字面量**而不是模块加载期现算：现算等于让每次
#: `import kb.core.credentials` 付 74ms，而它被 `api/auth.py`、`services/auth/login.py`
#: 与每一枚用例的收集期导入（`pkgutil.walk_packages` 那一族闸会把它算进全仓）。
#:
#: 生成方式（本机跑一次，参数与本文件常量同值；口令内容没有意义，'x' 不对应任何账号）：
#:
#:     uv run python -c "from kb.core.credentials import hash_password; print(hash_password('x'))"
#:
#: 它的自测在 `tests/test_core_credentials.py`：`parse_password_hash` 必须解析成功，
#: 且 `verify_password` 对它的任一错误口令都要**真的算一遍**再返回 False。
#: 写成垃圾串的那一刻那一发就红——这是它唯一的守门方式，因为没有闸读这一行。
DUMMY_PASSWORD_HASH: Final[str] = (
    "scrypt$32768$8$1$0BluENZ23v6kHvXANZ3z8Q==$3fsVQOwNn7FFpkD2ywEzbpSGFVso8PmdpKcJ+EwV51A="
)

__all__ = [
    "ALGORITHM_PREFIX",
    "DUMMY_PASSWORD_HASH",
    "SALT_BYTES",
    "SCRYPT_DKLEN",
    "SCRYPT_MAXMEM",
    "SCRYPT_N",
    "SCRYPT_P",
    "SCRYPT_R",
    "hash_password",
    "parse_password_hash",
    "verify_password",
]
