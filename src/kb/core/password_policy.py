r"""口令策略的**唯一入口**：长度那一档 + 可猜性那六档，合成一句话术。

调用方只有名册写侧那两处（`services/roster/users.py:create_user` 建号、
`services/roster/seed.py:seed_root_bundle` 冷启动），这一点由
`tests/test_core_password_policy.py` 按**调用式**钉成闸而不是写在注释里。
材料（词根表、键盘行表、归一化、四条形状判据）住在 `password_lexicon.py`，
本模块只做「按什么次序问、问出哪一档就怎么说」。

四条只在本模块成立的口径。

**一、策略只有一个入口，长度仍是唯一那枚长度判据。** 长度住在
`credentials.password_length_issue`（CLAUDE.md 硬规矩 19 点名），本模块**调用**它而不重写它，
并且把它排在最前——不合格的长度先拿长度那句话。次序是硬的：`tests/test_roster_users.py` 与
`tests/test_roster_seed.py` 已有按 `PASSWORD_MIN_CHARS` 锚消息的用例，颠倒次序会让它们
红在别处，而「短且弱」那一格真正该说的是短。

**二、六档各回一句，互不顶替**（规矩 10；身份那一档按登录名与租户各一句，故共七句）。
「口令太弱」这种合并话术丢掉的是「该改哪一个」这条线索：命中名单的人要换个不含常见词根的串，
整串数字的人要补一个字母，键盘行的人要换掉一整个手位——三件事的修法不同，共用一句就等于没给方向。
每档各一枚 `if`、各回一句，且**任何一句都不许出现提交的那一串**：`ValidationError` 的 detail
会进日志（`core/errors.py`），而这一族天然会回显（「命中了 `password2026`」就是在回显口令），
所以话术只说形状不说内容。判据是 `tests/test_core_password_policy.py`
的 `test_no_refusal_echoes_the_candidate`，它跑遍全部七句而不是只挑一档。

**三、登录侧不调它。** 库里可能留着策略落地之前写下的口令，登录期加判据会把一枚
`verify_password` 验得过的凭据变成登不进来——那是把「策略升级」实现成「拒绝服务」，
与 `password_length_issue` 的 docstring 同一条判据。日后要强制升级，形状是登录成功后
回一个「该改口令了」的信号（而改口令端点今天不存在，`users.py` 口径六）。
这一条由 `test_the_login_side_still_does_not_judge_passwords` 按 `login.py` 的 AST 钉住。

**四、六档的次序是「从最具体到最泛」**，不是随手排的：整串纯数字包含整串连续序列，
整串连续又包含键盘行一段，于是把「递增」排在「纯数字」之前，读者拿到的才是能改的那一句。
`test_each_cause_has_its_own_sentence` 逐档验一次锚，改次序必红——改次序就是改判据的分工。

**未落的三半要点名，别按「已落可猜性」读成「强度已校」**：
一、字符类配额（必须含大写/数字/符号）不落，理由原封不动抄在
`credentials.py` 的 `PASSWORD_MIN_CHARS` 注释里（中文口令、密码管理器给的单一类长串是确定误伤）；
二、名单不是泄露语料，覆盖的是「常见词根 + 年份尾巴」那一型（见 `password_lexicon.py` 口径二）；
三、「与历史口令复用」今天**没有可判的载体**——库里只有加盐散列，同口令两次不同串
（`tests/test_core_credentials.py` 的 `test_two_hashes_of_the_same_password_are_different_strings`
正是这条），唯一算得出的形状是「新口令 == 本人刚交的旧口令」，而那需要一枚改口令端点。
所以本模块的签名里**没有** `previous=` 这类参数：加一个没人能填的参数等于记一笔假账，
这一条由 `test_there_is_no_reuse_judge_because_there_is_no_previous_password_carrier` 钉着。
"""

from __future__ import annotations

from typing import Final

from kb.core import password_lexicon as lexicon
from kb.core.credentials import PASSWORD_MIN_CHARS, password_length_issue

#: 真正能命中的名单：按当前长度下界筛过。下界改天放宽，这一枚自己变宽（不需要有人记得回来补条目），
#: 所以它必须是派生 + 筛的结果而不是一份手抄列表——理由见 `password_lexicon.py` 口径一。
COMMON_WEAK_PASSWORDS: Final[frozenset[str]] = lexicon.weak_password_entries(PASSWORD_MIN_CHARS)


def password_policy_issue(
    password: str,
    *,
    login_name: str | None = None,
    tenant_slug: str | None = None,
) -> str | None:
    """建号侧唯一的口令判定：不合格回一句话术，合格回 `None`。**绝不调用于登录侧**（口径三）。

    长度先判、可猜性后判，两档各自的原因见上面模块头的第一条与第四条。
    `login_name` / `tenant_slug` 是**可选的上下文而不是可选的参数语义**：传了才判那一档。
    `services/roster/users.py` 今天不传 `tenant_slug`——它手上只有 `tenant_id`，为这一档
    加一次库读等于把策略判据接进数据库，属另一格；引导侧两处坐标都在手上（`slug` 在
    `seed_root_bundle` 开头就算出来了），所以只有它判全六档。这条不对称是射程，
    登记在 `docs/handoff/2026-12-22-在册未收口项.md` 对应那一节。
    """
    length_issue = password_length_issue(password)
    if length_issue is not None:
        return length_issue
    return password_guessability_issue(password, login_name=login_name, tenant_slug=tenant_slug)


def password_guessability_issue(
    password: str,
    *,
    login_name: str | None = None,
    tenant_slug: str | None = None,
) -> str | None:
    """可猜性那一半：六档逐档问，命中即回那一句。**不判长度**（长度只有一个入口，口径一）。

    返回值要么 `None`，要么一句**不含 `password` 任何片段**的话术（口径二）。
    全部判据跑在归一化后的形状上，归一不吃 leet——那是射程而不是遗漏，
    见 `password_lexicon.py` 口径三与它的反向对照用例。
    """
    shape = lexicon.normalize_password_shape(password)

    if shape in COMMON_WEAK_PASSWORDS:
        return "口令命中常见弱口令名单（词根加年份或顺序数尾巴那一型），请换一串无规律的"

    if lexicon.is_arithmetic_sequence(shape):
        return "口令整串是连续递增或递减的一串，长度在这里补不回熵，请改用无规律的字符"

    if lexicon.has_keyboard_run(shape):
        return "口令含键盘上相邻的一长段（正向或反向手位），请改用无规律的字符"

    if lexicon.is_digit_only(shape):
        return "口令整串只由数字组成，请至少混入字母"

    if lexicon.is_low_entropy_repeat(shape):
        return "口令由极短的片段重复而成，实际可选范围远小于长度"

    return _identity_issue(shape, login_name=login_name, tenant_slug=tenant_slug)


def _identity_issue(
    shape: str,
    *,
    login_name: str | None,
    tenant_slug: str | None,
) -> str | None:
    """最后一档：与身份同串。两枚坐标各回一句，不并成「太弱」（规矩 10）。

    **整串相等才算**，包含一律放行。这一条不是保守而是被现量逼出来的：本仓自己的真库档用例
    `tests/test_bootstrap_mysql.py` 里 `username="second-admin"` 配的就是
    `password="second-admin-password"`，且那一发断的是建号成功——「角色名 + 词」是运维里
    极其常见的口令形状，按包含判会把它炸红。NIST SP 800-63B §5.1.1.2 那句
    「context-specific terms」在本格只兑现到整串相等，且该条口径此处是**按文档转述引用、
    未在本机核对原文**（2026-12-24 网络受限，`pages.nist.gov` 取不到）。

    比对同样跑在归一化形状上，所以 `Alice` 与 `alice-` 都算与登录名 `Alice-` 同串；
    低于长度下界的同串（如口令 `root`）在上一档就被拒了，这一档天然只在 ≥12 时才可及。
    """
    if login_name is not None and shape == lexicon.normalize_password_shape(login_name):
        return "口令与登录名同串（仅大小写或分隔符不同也算），请改用与之无关的一串"
    if tenant_slug is not None and shape == lexicon.normalize_password_shape(tenant_slug):
        return "口令与租户标识同串，请改用与之无关的一串"
    return None


__all__ = [
    "COMMON_WEAK_PASSWORDS",
    "password_guessability_issue",
    "password_policy_issue",
]
