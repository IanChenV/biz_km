"""口令散列层：`core/credentials.py` 的五处「顺手写歪」各自落在哪一发上。

本文件刻意**几乎不跑真 scrypt**。理由不是省时间（虽然也省），而是「跑真算」这件事
本身证不了什么：`verify_password(x, hash_password(x)) is True` 只说明实现自洽，
不说明串形、参数天花板、列宽、轮换兼容任意一条还成立。所以这里把重活拆开：

- 结构非法、参数越界、列宽是否够长——全部走 `parse_password_hash`，它在**分配之前**就判完，
  因此这些用例是零成本的，也就没有「为省时间把断言删掉」的诱惑。
- 「拒登那一支真的算了 scrypt」——用 monkeypatch 换上计数替身，断的是**调用发生了**
  以及递进去的参数，而不是墙钟。拿响应时间当判据的用例在 CI 上永远是噪声。
- 只有「同口令两次不同串」与「一次完整往返」这两条必须真算，一共三到四发。

与 `tests/test_core_db_sync.py` 同一取向：这一层是纯函数，所以本文件不需要 engine、Session
或任何上游替身。
"""

from __future__ import annotations

import base64
import hashlib
from typing import Any

import pytest

from kb.core.credentials import (
    _MAX_DKLEN,
    _MAX_R,
    _MAX_SALT_BYTES,
    ALGORITHM_PREFIX,
    DUMMY_PASSWORD_HASH,
    SALT_BYTES,
    SCRYPT_DKLEN,
    SCRYPT_N,
    SCRYPT_P,
    SCRYPT_R,
    hash_password,
    parse_password_hash,
    verify_password,
)
from kb.db.models.auth import PASSWORD_HASH_MAX_LENGTH


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _scrypt_string(
    *,
    n: int,
    r: int,
    p: int,
    password: str = "hunter2",
    salt: bytes = b"0123456789abcdef",
    dklen: int = 16,
) -> str:
    """手工拼一条**自描述**的串，用来喂「旧参数仍可验」与「越界参数被拒」两族。

    不复用 `hash_password` 是必须的：它只产出现行参数，于是「串形带参数」这件事
    在测试里就只能靠读代码相信，而那些用例断的恰恰是「按串里的参数算」。
    """
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=dklen, maxmem=64 * 1024 * 1024
    )
    return "$".join((ALGORITHM_PREFIX, str(n), str(r), str(p), _b64(salt), _b64(digest)))


# --------------------------------------------------------------------- 串形与往返


def test_a_hash_round_trips_and_only_the_same_password_verifies() -> None:
    stored = hash_password("hunter2")

    assert verify_password("hunter2", stored) is True
    # 口令差一个字符、差大小写、前后带空白都是 False——最后那一支要紧：库里存的是原样串，
    # 若哪天有人在校验前 strip，`"hunter2 "` 会变成一张通行证
    assert verify_password("Hunter2", stored) is False
    assert verify_password("hunter2 ", stored) is False
    assert verify_password("hunter", stored) is False


def test_two_hashes_of_the_same_password_are_different_strings() -> None:
    """盐随机。固定盐的写法不报错，只是让「同口令」在全库里长成一摸一样的串。"""
    first = hash_password("hunter2")
    second = hash_password("hunter2")

    assert first != second
    assert parse_password_hash(first) is not None
    assert parse_password_hash(second) is not None
    # 两条串都能验同一个口令：分叉的是盐，不是判据
    assert verify_password("hunter2", first) is True
    assert verify_password("hunter2", second) is True


def test_the_parsed_shape_is_the_current_parameters_and_widths() -> None:
    parsed = parse_password_hash(hash_password("hunter2"))

    assert parsed is not None
    n, r, p, salt, digest = parsed
    assert (n, r, p) == (SCRYPT_N, SCRYPT_R, SCRYPT_P)
    assert len(salt) == SALT_BYTES
    assert len(digest) == SCRYPT_DKLEN


def test_hash_password_exposes_no_cost_knobs() -> None:
    """模块头第一条：**签名里没有 n / r / p / dklen / maxmem**。

    这条断的是「旋钮不存在」而不是「默认值正确」——后者上一发已经断了。判据走签名而不是
    读源码：`hash_password(pw, n=1024)` 今天抛 TypeError，而哪天有人补一个 `n: int = SCRYPT_N`
    它就变成合法调用点，且**产出的串看着完全正常**（串形里明写着 1024），只有抗爆破时
    才发现抗不住。那是本模块最坏的一种静默。
    """
    import inspect

    params = inspect.signature(hash_password).parameters

    assert list(params) == ["password"], f"散列函数多出了参数：{list(params)}"
    assert "n" not in params and "maxmem" not in params


# --------------------------------------------------------------------- 结构非法：返 False 不抛


@pytest.mark.parametrize(
    "stored",
    [
        None,
        "",
        "   ",
        # 段数不对（少一段 / 多一段）
        "scrypt$32768$8$1$0BluENZ23v6kHvXANZ3z8Q==",
        "scrypt$32768$8$1$0BluENZ23v6kHvXANZ3z8Q==$aaa$bbb",
        # 换了算法前缀：旧串要按自己的前缀验，不是按我们的现行常量
        "argon2id$32768$8$1$0BluENZ23v6kHvXANZ3z8Q==$aaa",
        # 参数段不是 ASCII 数字：全角与下划线分组是 int() 认而判据不认的两族
        "scrypt$３２７６８$8$1$0BluENZ23v6kHvXANZ3z8Q==$aaa",  # noqa: RUF001  # 全角数字是被测 payload 本身
        "scrypt$2_0_4_8$8$1$0BluENZ23v6kHvXANZ3z8Q==$aaa",
        "scrypt$+32768$8$1$0BluENZ23v6kHvXANZ3z8Q==$aaa",
        "scrypt$ 32768$8$1$0BluENZ23v6kHvXANZ3z8Q==$aaa",
        # 非 ASCII 字符：`base64.b64decode(..., validate=True)` 之前先撞上编码
        "scrypt$32768$8$1$0BluENZ23v6kHvXANZ3z8Q==$café",
        # 合法数字但结构坏：n 不是 2 的幂、r/p 出界
        "scrypt$32767$8$1$0BluENZ23v6kHvXANZ3z8Q==$aaa",
        "scrypt$1$8$1$0BluENZ23v6kHvXANZ3z8Q==$aaa",
        f"scrypt$1024${_MAX_R + 1}$1$0BluENZ23v6kHvXANZ3z8Q==$aaa",
        "scrypt$1024$0$1$0BluENZ23v6kHvXANZ3z8Q==$aaa",
        "scrypt$1024$8$0$0BluENZ23v6kHvXANZ3z8Q==$aaa",
    ],
    ids=[
        "none",
        "empty",
        "blank",
        "too_few_fields",
        "too_many_fields",
        "other_algorithm",
        "fullwidth_digits",
        "underscore_grouping",
        "plus_sign",
        "leading_space",
        "non_ascii_b64",
        "n_not_power_of_two",
        "n_below_two",
        "r_over_max",
        "r_below_one",
        "p_below_one",
    ],
)
def test_a_malformed_string_is_unusable_rather_than_an_error(stored: str | None) -> None:
    """模块头第 5 条：**库里那一列是什么都有可能**，而它不该变成 500。

    三件事一起断：解析器不抛、返回 `None`、校验器返回 `False`。少断后两条的写法
    （只 `assert not verify_password(...)`）挡不住「解析器改成抛异常而校验器没接住」——
    那恰恰是 `core/errors.py` 没有 `ValueError` 映射、用户侧直接 500 的那一族（规矩 21）。
    """
    assert parse_password_hash(stored) is None
    assert verify_password("hunter2", stored) is False


def test_a_digest_outside_the_accepted_width_is_rejected() -> None:
    """派生钥长度出界：太短是弱串，太长是越界，两向都不收。

    下限 `_MIN_DKLEN`（16）与上限 `_MAX_DKLEN`（64）之间才谈参数轮换——
    「接受更强的历史串」不能顺手变成「接受任意长的一串」，那正是列宽那一发要钉的东西。
    """
    short = _scrypt_string(n=1024, r=1, p=1, dklen=8)
    assert parse_password_hash(short) is None
    assert verify_password("hunter2", short) is False

    # 上限之内的一发必须过（否则下面那发宽度用例就没有对照）
    at_max = _scrypt_string(n=1024, r=1, p=1, dklen=_MAX_DKLEN)
    assert parse_password_hash(at_max) is not None
    assert verify_password("hunter2", at_max) is True


def test_a_salt_outside_the_accepted_width_is_rejected() -> None:
    too_short = "$".join((ALGORITHM_PREFIX, "1024", "1", "1", _b64(b"1234567"), _b64(b"x" * 32)))
    assert parse_password_hash(too_short) is None
    assert verify_password("hunter2", too_short) is False


def test_an_over_memory_parameter_combination_is_refused_before_allocating() -> None:
    """模块头第 3 条：**验端的内存天花板是本模块唯一的反 DoS 闸**。

    `n=2**22, r=8` 需要 128·8·4194304 = 4GiB。它结构完全合法（2 的幂、r/p 在界内、
    盐与摘要宽度都对），所以挡住它的不是形状判据而是 `_MAX_WORK_MEMORY`。
    这一发不调用 `verify_password`——真要算会分配 4GiB 或直接被 OpenSSL 拒，
    而判据要在**分配之前**就成立，所以断的是 `parse_password_hash` 返回 `None`。
    """
    huge = "$".join(
        (ALGORITHM_PREFIX, str(2**22), "8", "1", _b64(b"0123456789abcdef"), _b64(b"x" * 32))
    )
    assert parse_password_hash(huge) is None
    assert verify_password("hunter2", huge) is False


# --------------------------------------------------------------------- 参数轮换


def test_a_string_hashed_with_older_parameters_still_verifies() -> None:
    """串形自描述的**兑现方式**：按串里那一组参数算，不按现行常量。

    写成 `verify_password(pw, stored)` 里「顺手」用 `SCRYPT_N` 重算的实现对今天的库是绿的，
    等到第一次调参数（把 n 抬到 2**17）就会让全库旧口令一夜之间全部失效——而那正是
    「轮换参数」这一条存在的理由。所以这里拿一组**与现行常量不同**的参数当真值。
    """
    assert (SCRYPT_N, SCRYPT_R, SCRYPT_P) != (1024, 1, 1)
    old = _scrypt_string(n=1024, r=1, p=1)

    assert verify_password("hunter2", old) is True
    assert verify_password("wrong", old) is False


def test_a_non_default_dklen_is_compared_at_its_own_length() -> None:
    """`dklen` 也取自串里：一条 `dklen=48` 的历史串不能被截成 32 再比。

    截断比的写法（`dklen=SCRYPT_DKLEN`）在短串上是**假绿**：48 字节的 base64 解出 48 字节，
    算出 32 字节，`compare_digest` 长度不同直接 False，看起来像「口令不对」而不是「我们算错了」。
    """
    assert SCRYPT_DKLEN < _MAX_DKLEN
    longer = _scrypt_string(n=1024, r=1, p=1, dklen=48)

    assert verify_password("hunter2", longer) is True


# --------------------------------------------------------------------- DUMMY 那一支


def test_the_frozen_dummy_hash_is_a_real_current_shape() -> None:
    """`DUMMY_PASSWORD_HASH` 必须是**合法现行串形**，不是随手敲的字符串。

    它是那枚常量唯一的自测：没有闸读它，写歪的下场不是报错而是「用户不存在」那一支
    在 `parse_password_hash` 里直接返回 `None`、`verify_password` 立刻 False——
    那一发于是比真校验**快 74ms**，响应时间变回账号枚举器，而这正是它存在的唯一理由。
    """
    parsed = parse_password_hash(DUMMY_PASSWORD_HASH)

    assert parsed is not None, "DUMMY_PASSWORD_HASH 已经不是合法的现行串形"
    n, r, p, salt, digest = parsed
    assert (n, r, p) == (SCRYPT_N, SCRYPT_R, SCRYPT_P)
    assert len(salt) == SALT_BYTES
    assert len(digest) == SCRYPT_DKLEN


def test_verifying_against_the_dummy_still_runs_one_scrypt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """与上一条配套：**跑一次**而不是「结构合法」。

    换掉 `hashlib.scrypt` 的模块属性，因此可以断「调用发生了几次、参数是不是串里那一组」。
    替身返回全零，所以任何口令都验不过——断的正是「算过，且算完才说不对」。
    这条用例是 `services/auth/login.py` 模块头第一条（每支拒登恰好一次 scrypt）在纯函数层的
    那一半；另一半（按调用点计数）在 `tests/test_api_auth.py`。
    """
    calls: list[dict[str, Any]] = []

    def _spy(*args: Any, **kwargs: Any) -> bytes:
        calls.append(kwargs)
        return b"\x00" * SCRYPT_DKLEN

    monkeypatch.setattr(hashlib, "scrypt", _spy)

    assert verify_password("anything", DUMMY_PASSWORD_HASH) is False
    assert len(calls) == 1
    assert calls[0]["n"] == SCRYPT_N
    assert calls[0]["dklen"] == SCRYPT_DKLEN
    # 结构非法时**一次都不算**：反 DoS 闸的含义是「不给越界串分配内存」，
    # 而不是「分配了再拒」
    calls.clear()
    assert verify_password("anything", "scrypt$999999$8$1$aaaa$bbbb") is False
    assert calls == []


# --------------------------------------------------------------------- 与列宽的同源


def test_the_loosest_accepted_shape_still_fits_the_column() -> None:
    """`db/models/auth.py:PASSWORD_HASH_MAX_LENGTH` 那句算法的真值。

    两个口径一起钉：**实际产出**的串（现行参数，`hash_password` 现算）与
    **解析器愿意接受**的最长串（`_MAX_SALT_BYTES` + `_MAX_DKLEN` + 参数段的最长十进制）。
    只钉前者会让「放宽 `_MAX_DKLEN`」这类改动静默通过，而那条改动决定的是库里能存下什么——
    超出列宽在真 MySQL 上是截断或 1406，不是「改一行常量」。

    「哪些参数组合算合法」这里**不自己重算**（不复刻 `_memory_for` 与那道内存上限）：
    判据就是 `parse_password_hash` 本身，测试只负责穷举候选并量最长的那一条。
    复刻一遍公式的写法会在有人调上限时跟着改测试，于是两遍一起错——而这条用例想挡的正是那个。
    """
    assert len(hash_password("hunter2")) <= PASSWORD_HASH_MAX_LENGTH

    widest_salt = _b64(b"\x00" * _MAX_SALT_BYTES)
    widest_digest = _b64(b"\x00" * _MAX_DKLEN)
    longest: str | None = None
    for exponent in range(1, 26):
        for r in range(1, _MAX_R + 2):
            candidate = "$".join(
                (ALGORITHM_PREFIX, str(1 << exponent), str(r), "8", widest_salt, widest_digest)
            )
            if parse_password_hash(candidate) is None:
                continue
            if longest is None or len(candidate) > len(longest):
                longest = candidate

    assert longest is not None, "解析器一个组合都不接受了，本用例的前提已经坏掉"
    assert len(longest) <= PASSWORD_HASH_MAX_LENGTH, (
        f"最松可接受串形 {len(longest)} 字符已逼近列宽 {PASSWORD_HASH_MAX_LENGTH}"
    )


# --------------------------------------------------------------------- maxmem 那条事实


def test_the_current_combination_needs_an_explicit_maxmem() -> None:
    """OpenSSL 的默认上限 32MB **刚好撞上**现行参数：不传 `maxmem` 不是慢，是不工作。

    这条断的是我们为什么在源码里写死那个 kwarg（模块头第 2 条）。它红了意味着上游改了默认值
    ——届时 `SCRYPT_MAXMEM` 那枚常量可以从「必须」降级成「想要」，但那是重读一遍 OpenSSL 发版
    说明的事，不是顺手删一行。
    """
    password = b"hunter2"
    salt = b"0123456789abcdef"

    with pytest.raises(ValueError):
        hashlib.scrypt(password, salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)

    # 显式给了就立刻能算出正确长度（真算一次，本文件唯一一处现行参数）
    digest = hashlib.scrypt(
        password,
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
        maxmem=128 * SCRYPT_R * SCRYPT_N + 1024 * 1024,
    )
    assert len(digest) == SCRYPT_DKLEN
