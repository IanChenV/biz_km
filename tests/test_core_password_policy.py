"""口令策略的**可猜性**那一半：字典、结构退化、与身份同串。

在册那句是「长度那一半有，复杂度没有」（`docs/handoff/2026-12-22-在册未收口项.md`
「口令复杂度/字典/复用检查零机制」）。本文件把那一半补上，但**补的不是字符类配额**——
`core/credentials.py` 第 6 条当年的裁决原话是「复杂度本步不落，是判定不是没做完」，
理由站得住：字符类要求（必须含大写/数字/符号）挡不住真正的弱口令，而误伤是确定的
（中文口令、密码管理器给的单一类长串、带空格的短词组）。所以这一族换的是判据：

    问「这一串猜得到吗」，而不是问「这一串长什么样」。

由此得出六档，各配一句**互不顶替**的话术（规矩 10）：常见弱口令名单、整串连续序列、
键盘行连续段、整串纯数字、低熵重复、与身份同串。最后一档按登录名与租户标识**各回一句**，
所以是六档七句——「换个与租户无关的」与「换个与登录名无关的」是两种改法。

四处形状要在这里说明，因为它们看起来像少写了：

- **名单按整串相等判，不按包含判**；身份那一档同理。反向对照
  `test_identity_is_matched_whole_not_as_a_substring` 与
  `test_the_lexicon_matches_whole_strings_not_substrings` 各钉一侧。包含式判据会拒掉
  「角色名 + 词」式的运维口令，而本仓自己的在册口令就是那个形状
  （`tests/test_bootstrap_mysql.py` 的 `username="second-admin"` 配
  `password="second-admin-password"`，是一发断**建号成功**的真库档用例）。
- **归一只吃大小写与分隔符，不吃 leet 替换**（`p@ssw0rd2026` 仍放行）。这是射程不是遗漏：
  替换表是无底洞，做完还得回答「为什么没有 0→o 而 @ 有」，而名单的真实收益在
  「直接敲了个常见词」那一档。`test_leet_variants_are_out_of_scope_and_stay_open` 把
  这条边界钉成一发断言，免得下一位把「名单已上」读成「变体也挡了」。
- **经典弱口令里有相当一部分是被长度那一档拒的**（`password`、`admin123`），不是被名单拒的。
  这不是名单写漏了，而是「名单里必须有它们」这个直觉本身在下界为 12 的库里站不住——
  两发用例把这件事摊开：`test_the_entry_filter_is_real_and_not_a_hand_copied_list`
  与 `test_a_classic_short_weak_string_is_refused_by_length_not_by_the_lexicon`。
- **登录侧不调它**（`test_the_login_side_still_does_not_judge_passwords`）。库里可能留着
  策略落地之前写下的口令，登录期加判据会把一枚验得过的凭据变成登不进来——那是把
  「策略升级」实现成「拒绝服务」，与 `password_length_issue` 的 docstring 同一条判据。

「复用」那一档今天**没有可判的载体**，本文件不假装它有：库里只有加盐散列，
而同口令两次散列不同串（`tests/test_core_credentials.py`
的 `test_two_hashes_of_the_same_password_are_different_strings` 正是这条），
于是「与历史口令相同」在只有摘要的前提下算不出来；唯一算得出的形状是「新口令 == 提交者
自己刚交的旧口令」，而那需要一枚改口令端点——`services/roster/users.py` 口径六写了它不存在。
判据 `test_there_is_no_reuse_judge_because_there_is_no_previous_password_carrier` 钉住这件事。

本文件全部零 DB、零网络，且**零真 scrypt**（策略判在散列之前，与 `test_core_credentials.py`
同一取向）。
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from typing import Final

import pytest

from kb.core import password_lexicon as lex
from kb.core.credentials import PASSWORD_MIN_CHARS, password_length_issue
from kb.core.password_policy import (
    COMMON_WEAK_PASSWORDS,
    password_guessability_issue,
    password_policy_issue,
)

_SRC_ROOT: Final = Path(__file__).resolve().parents[1] / "src" / "kb"
_LOGIN_MODULE: Final = _SRC_ROOT / "services" / "auth" / "login.py"

#: 每一档话术里唯一承担区分职责的那几个字。测试锚这一层而不是整句：
#: 整句锚会把「措辞整理」变成一次改判据，而本仓已经有「锚串漂了要人跑来改测试」的先例。
CAUSE_ANCHORS: Final[tuple[str, ...]] = (
    "常见",
    "递增",
    "键盘",
    "数字",
    "重复",
    "登录名",
    "租户",
)

#: **在册口令的正向对照表**：今天真在测试与运维通路里当建号口令用的串。
#: 这一发是本文件最值钱的一发——新增任何一档判据，第一个要问的是「会不会把
#: 已经写着这些口令的十二份用例一起炸掉」。逐条点名来源，是为了让「改这一档」的人
#: 能顺着名字回到那个用例去看它在断什么，而不是只看一串无主的字符串。
#: 真库那一档（`test_bootstrap_mysql.py`）默认门禁里是 skip 且 skip 不进 `passed` 数
#: （规矩 24），所以只跑全库的话，把那一档的口令判成弱口令可以一整通都是绿的。
IN_BOOK_PASSWORDS: Final[dict[str, str]] = {
    "correct-horse-battery": "tests/test_api_roster.py 与 tests/test_api_auth.py",
    "correct horse battery": "tests/test_roster_seed.py 的 GOOD_PASSWORD",
    "another right horse battery staple": "tests/test_roster_seed.py 的 OTHER_PASSWORD",
    "bootstrap-hq-tenants-2026": "tests/roster_flow_support.py 的 ROOT_PASSWORD",
    "roster-flow-members-2026": "tests/roster_flow_support.py 的 MEMBER_PASSWORD",
    "bootstrap-real-84-schema": "tests/test_bootstrap_mysql.py 的 _PASSWORD",
    "bootstrap-replayed-different": "tests/test_bootstrap_mysql.py 的 _OTHER_PASSWORD",
    "second-admin-password": "tests/test_bootstrap_mysql.py 的 _SECOND_PASSWORD",
    "kb-apidocs-gate": "tests/test_api_docs.py 的 _FIXTURE_PASSWORD",
    "kb-apidocs-roster-pw": "tests/test_api_docs.py 的 _ROSTER_PASSWORD",
    "strawberry-fields-42": "tests/test_roster_users.py 的 _PASSWORD",
}

#: 每句各一条**必定命中**的构造样本（长度都过下界，否则测的是长度那一档而不是这一档）。
#: 六档七句：身份那一档按登录名与租户各回一句（规矩 10 要的是「该改哪一个」，
#: 而这两件事的改法不同），所以下面是七枚键而不是六枚。
#: 登录名与租户那两条要在调用时把同串当上下文传进去（见 `test_each_cause_has_its_own_sentence`）。
CAUSE_SAMPLES: Final[dict[str, str]] = {
    "常见": "Password-2026",
    # 刻意用字母而不是数字：`123456789012` 看着像递增，其实 `9→0` 那一步是 -9，
    # 于是它由「纯数字」那一档拒（第一次就是这么写的，读数见下面那一发的注释）。
    # 十枚数字排不出 ≥12 的整串连续，所以这一档在数字上永远只能靠字母补。
    "递增": "abcdefghijkl",
    "键盘": "qwertyuiop12",
    "数字": "138001380000",
    "重复": "abababababab",
    "登录名": "operations-lead",
    "租户": "acme-corp-tenant",
}


def _anchors_of(message: str) -> set[str]:
    """把一句拒止话术映射到它声称的那一档。

    单独一个函数是为了让「两档共用一个锚」这种坏法**只在这一处**暴露：真共用时
    `test_each_cause_has_its_own_sentence` 会看到一条句子映到两枚锚并当场红。
    """
    return {cause for cause in CAUSE_ANCHORS if cause in message}


def _callers(symbol: str) -> set[str]:
    """src/ 下把 `symbol` 当函数调的文件（相对 `src/kb` 的路径）。

    **按调用式走 AST 而不是按裸名 grep**——本仓那一族已量过四发：裸名会把定义、`__all__`
    与散文引用算进来，于是「现量两枚」这种句子在下一棵树上变成七枚，读起来像有人
    多加了五处调用。走 AST 的额外好处是「`password_length_issue` 出现在注释里」不算调用
    （本文件与 `password_policy.py` 的 docstring 都点了那个名字）。
    """
    hits: set[str] = set()
    for path in sorted(_SRC_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if name == symbol:
                hits.add(str(path.relative_to(_SRC_ROOT)))
                break
    return hits


# --------------------------------------------------------------------- 判序与长度那半


def test_the_length_verdict_still_speaks_first() -> None:
    """不合格的长度必须拿到**长度那句话**，而不是可猜性那六句之一。

    这一发钉的是两件事。一是次序：可猜性判据跑在长度之后，所以短口令的读数永远是
    「至少 12 个字符」。二是**复用而不是重写**：`password_policy_issue` 内部调
    `password_length_issue`，本文件不改那枚函数，CLAUDE.md 硬规矩 19 那句
    「口令长度只住 `core/credentials.password_length_issue`」因此仍然为真。
    """
    short = "01234567890"  # 11 位，且同时是纯数字 + 递增——判序写反会拿到别的句子
    assert password_length_issue(short) is not None
    message = password_policy_issue(short, login_name="root")
    assert message is not None
    assert "字符" in message and str(PASSWORD_MIN_CHARS) in message, message
    assert not _anchors_of(message), f"短口令拿到了可猜性那一档的句子：{message}"


def test_the_length_rule_has_exactly_one_caller_and_it_is_the_policy_entry() -> None:
    """长度判据在 src/ 里只有 `core/password_policy.py` 一处调用方。

    这是「策略只有一个入口」的**机器版本**：原先靠 `services/roster` 那两份 docstring
    里各写一句「全仓唯一」，而 docstring 不是闸——有人在端点里补一发 `len(password) < 12`
    不会有任何东西变红（那一发还会正好落在 pydantic 之前，于是症状是「界面上建不出的
    口令，CLI 建得出」那一族的反面）。改成「调用方恰好是策略入口自己」之后，
    第二份长度判据一出现就红，而红的这一句直接指着要合并成一份。
    """
    assert _callers("password_length_issue") == {"core/password_policy.py"}


# --------------------------------------------------------------------- 名单与它的边界


def test_the_entry_filter_is_real_and_not_a_hand_copied_list() -> None:
    """筛子真在跑：候选表里**确实有**短于下界的经典条目，而它们不在有效名单里。

    立这一发的坏法很具体：下界是 12，而 `password`、`admin123` 这些最经典的弱口令
    全都短到下界之外——把它们抄进名单，名单看起来有几十条，实际一条都命中不了，
    而读代码的人会以为字典那一档已经做了（规矩 10 那句「缺证据要写成未验项」的反面）。
    所以名单由「词根与尾部」派生再按当前下界筛：下界哪天改成 8，名单自己变宽，
    不需要有人记得回来补条目；而这一发保证那条筛法不是空跑。
    """
    assert COMMON_WEAK_PASSWORDS, "有效名单为空——多半是词根表被清空或归一函数改过"
    below_floor = sorted(
        entry for entry in lex.WEAK_PASSWORD_CANDIDATES if len(entry) < PASSWORD_MIN_CHARS
    )
    assert below_floor, "候选表里已经没有短条目了：派生规则或下界改过，这一发的前提不再成立"
    assert "password" in below_floor, below_floor
    assert not set(below_floor) & COMMON_WEAK_PASSWORDS
    assert all(len(entry) >= PASSWORD_MIN_CHARS for entry in COMMON_WEAK_PASSWORDS)


def test_a_classic_short_weak_string_is_refused_by_length_not_by_the_lexicon() -> None:
    """`password` 这一发仍然被拒，但**拒它的是长度那一档**。

    与上一发成对：它把「名单不挡短串」这件事从结构断言变成行为断言，并且顺带钉住
    策略的组合次序——直接问 `password_guessability_issue` 会得到 `None`，
    所以「口令强度已校」这句话只对 `password_policy_issue` 成立，不对那一半成立。
    """
    assert password_guessability_issue("password") is None
    message = password_policy_issue("password")
    assert message is not None and "字符" in message, message


def test_the_lexicon_is_derived_from_stems_and_tails() -> None:
    """候选必须来自「词根与尾部」的派生，而不是散落字面量。

    钉结构而不是钉枚数：枚数没有闸读，写进句子就是一份会自己变旧的债（规矩 25）。
    派生式写法的好处正是这一发要用的——`admin2026admin` 这类不在表里的形状应当放行，
    而 `admin12345678` 必须在，判据只有一条派生规则。
    """
    derived = {
        lex.normalize_password_shape(f"{stem}{tail}")
        for stem in lex.COMMON_WEAK_STEMS
        for tail in lex.COMMON_WEAK_SUFFIXES
    }
    assert derived <= lex.WEAK_PASSWORD_CANDIDATES
    assert set(lex.COMMON_WEAK_LITERALS) <= lex.WEAK_PASSWORD_CANDIDATES
    reachable = {entry for entry in derived if len(entry) >= PASSWORD_MIN_CHARS}
    assert reachable <= COMMON_WEAK_PASSWORDS
    assert reachable, "派生集合为空：词根或尾部表被清空了"


def test_case_and_separator_variants_hit_the_same_entry() -> None:
    """归一化吃掉大小写与分隔符——`Password-2026` 与 `password2026` 是同一个决定。

    不做这一层的话，名单只能挡住「原样敲」的人，而真正省事的那位会敲 `Password.2026`
    并以为躲过了字典。归一只动**不承载熵**的那些字符（`-`、`_`、`.`、`@`、`#`、空白），
    不动字母与数字。
    """
    for variant in ("Password-2026", "password_2026", "PASSWORD.2026", "password2026"):
        assert password_guessability_issue(variant) is not None, variant


def test_leet_variants_are_out_of_scope_and_stay_open() -> None:
    """`p@ssw0rd2026` **放行**。这一发断的是「没做」，不是「做错了」。

    反向对照的用意：如果哪天有人顺手加了 `0→o`、`@→a` 的替换表，这一发会红，
    而红是对的方向——那需要先回答「替换表算不算一份新策略、谁维护它」，不是一次顺手补充。
    写成断言而不是注释，是因为注释挡不住顺手。
    """
    assert password_guessability_issue("p@ssw0rd2026") is None


def test_the_lexicon_matches_whole_strings_not_substrings() -> None:
    """整串相等才拒：`strawberry-fields-42` 含词片段但**不是**弱口令。

    包含式判据的下场是「一句正常话被当成弱口令」，而本产品没有自助注册——被拒的是
    管理员替同事设的那一发，症状是「为什么建不出来」而话术说不清哪里错了。
    """
    assert password_guessability_issue("strawberry-fields-42") is None
    assert password_guessability_issue("kb-apidocs-roster-pw") is None


# --------------------------------------------------------------------- 结构那一族


def test_digit_only_strings_are_refused_while_one_letter_opens_them() -> None:
    """整串纯数字拒；补一个字母就放行。

    这一发最容易被读成「字符类配额」，所以把边界写白：**不要求混合，只拒「整串同一类」**。
    区别在代价：类配额会让 `Tr0ub4dor&3` 与「中文口令很好记啊啊」之间的一整片合法空间变成
    非法，而「整串数字」拒掉的只有 `138001380000` 这一型——它的搜索空间是 10^n 而不是
    一个字符表^n，长度在这里不补回熵。含汉字那一档照样放行（第三条断言）。
    """
    assert password_guessability_issue("138001380000") is not None
    assert password_guessability_issue("13800138000a") is None
    assert password_guessability_issue("密码是很长的一串") is None


@pytest.mark.parametrize(
    "candidate",
    [
        "123456789012",  # 升序数字：长度 12，过得了长度那一档
        "abcdefghijkl",
        "zyxwvutsrqpo",
        "ab-cd-ef-gh-ij-kl",  # 降序之外还叠一层分隔符——归一化必须先跑，否则这一型整族放行
    ],
)
def test_arithmetic_runs_are_refused(candidate: str) -> None:
    """码点连续升序 / 降序的整串拒。**只有整串是序列时才拒**——见下面那一发。

    没有「降序数字」那一例是故意的：十个数字码排不出 12 位整串递减，硬凑会造出一串
    其实由「纯数字」那一档拒掉的样本，测的就不再是这一档。
    """
    assert password_guessability_issue(candidate) is not None


def test_a_run_inside_a_longer_string_is_not_an_arithmetic_run() -> None:
    """`knight-2026-ab` 里躺着 `ab` 与 `2026`，但它不是序列口令，必须放行。

    与上一发成对：只测「整串是序列会拒」的判据，写成「含连续两枚就算」也能全绿，
    而那样就会拒掉一切带数字的常规口令。两发合起来才把「整串」这两个字钉住。
    """
    assert password_guessability_issue("knight-2026-ab") is None


@pytest.mark.parametrize("candidate", ["qwertyuiop12", "poiuytrewq12", "asdfghjkl;9x"])
def test_keyboard_rows_are_refused_in_both_directions(candidate: str) -> None:
    """键盘行正序与逆序都拒，且要能认出 `;` 那一格仍在主字母行上。

    键盘行是「长度够但完全可猜」最典型的一型（`qwertyuiopas` 12 位，过长度、不是纯数字、
    不是码点序列）。逆序那一支单列，是因为只写正向的那版判据看起来很正常而漏一半。
    第三发 `asdfghjkl;9x` 钉的是**按子串判**：整串不是键盘序列，但前 10 枚是——
    这一档与「整串连续」那一档的不对称是刻意的，理由写在 `password_lexicon.py`。
    """
    assert password_guessability_issue(candidate) is not None


@pytest.mark.parametrize("candidate", ["aaaaaaaaaaaa", "abababababab", "0x0x0x0x0x0x"])
def test_low_entropy_repeats_are_refused(candidate: str) -> None:
    """全同字符、以及短单元整数次重复，都算低熵结构。

    `correct horse battery staple` 那种「一个常见短语」不在这一档也不在名单里，
    是**在册的放行**（见正向对照那一发）——本档判的是「整串由极小的单位生成」，
    与「含常见词」是两件事。
    """
    assert password_guessability_issue(candidate) is not None


def test_each_cause_has_its_own_sentence() -> None:
    """逐句对照：七句话术**两两不同且各指自己的锚**（规矩 10）。

    合并话术的下场不是难看，是「该动哪个旋钮」这条线索没了：管理员看到「口令太弱」时
    无法区分「换个不含常见词的」与「别用纯数字」，而这两件事的修法不同。
    断言按锚集合而不是按整句写死：措辞可以整理，一码一句不能。

    **这一发同时是「样本是否真命中那一档」的探针**：它第一次跑时红在「递增」那一格拿到
    了「只由数字组成」那句，因为 `123456789012` 里 `9→0` 是 -9、整串并不是等差串。
    只看「会不会拒」看不见这件事——判据与档位错位是静默的，只有锚集合这一层分得开。
    """
    messages = {
        cause: password_policy_issue(
            sample,
            login_name=sample if cause == "登录名" else "alice",
            tenant_slug=sample if cause == "租户" else "acme",
        )
        for cause, sample in CAUSE_SAMPLES.items()
    }
    assert all(message is not None for message in messages.values()), messages
    sentences = list(messages.values())
    assert len(set(sentences)) == len(sentences), f"两档共用了同一句话：{sentences}"
    for cause, message in messages.items():
        assert _anchors_of(message or "") == {cause}, f"{cause} 那一档的锚不对：{message}"


def test_no_refusal_echoes_the_candidate() -> None:
    """任何一句拒止话术里都不得出现口令原文。

    `docs/api.md` 的 422 那行在册写着「两侧都绝不回显口令」，而长度那一档天然安全
    （它只报字符数）。可猜性这一族**天然不安全**——「命中了名单里的 `password2026`」
    这句话在整串相等时就是在回显口令，而 `ValidationError` 的 detail 会进日志
    （`core/errors.py`）。所以这一发跑遍全部七句而不是只挑一档。
    """
    for cause, sample in CAUSE_SAMPLES.items():
        message = password_policy_issue(
            sample,
            login_name=sample if cause == "登录名" else "alice",
            tenant_slug=sample if cause == "租户" else "acme",
        )
        assert message is not None, cause
        assert sample not in message, f"{cause} 那一档回显了口令：{message}"


# --------------------------------------------------------------------- 身份那一档


def test_identity_equality_is_refused_for_both_carriers() -> None:
    """口令整串等于登录名或租户标识时拒——两档各一句，不共用「太弱」。

    这一档是六档里唯一**需要上下文**的，也是唯一今天就有载体的（建号时登录名与租户
    都在手上）。它同时是 NIST SP 800-63B §5.1.1.2 里「context-specific terms」那一半的
    兑现——该条口径此处**按文档转述引用，未在本机核对原文**（2026-12-24 网络受限，
    `pages.nist.gov` 取不到）。
    """
    assert password_guessability_issue("operations-lead", login_name="operations-lead") is not None
    refused = password_guessability_issue("acme-corp-tenant", tenant_slug="acme-corp-tenant")
    assert refused is not None
    # 比对跑在归一化形状上，所以 `Alice` 与登录名 `alice-` 算同串
    assert "登录名" in (password_guessability_issue("Alice", login_name="alice-") or "")
    # 而**低于下界的同串**走策略入口时拿到的是长度那句话：身份那一档到不了，
    # 不是因为判据写了长度，而是因为长度排在它前面（口径一与口径四）
    short = password_policy_issue("alice", login_name="alice")
    assert short is not None and "字符" in short and "登录名" not in short, short


def test_identity_is_matched_whole_not_as_a_substring() -> None:
    """`second-admin-password` 配登录名 `second-admin` **必须放行**。

    这一发钉的是一次真实裁决而不是抽象洁癖：本仓自己的真库档用例
    （`tests/test_bootstrap_mysql.py`，`username="second-admin"` 配 `_SECOND_PASSWORD`）
    断的就是这一发建号成功。改成包含式判据会把它炸红，而炸开的理由是「我们把角色名
    写进了口令」这种在运维里极其常见的形状——按规矩 21 那族的取向，宁缺毋滥。
    """
    assert password_guessability_issue("second-admin-password", login_name="second-admin") is None


# --------------------------------------------------------------------- 在册口令不能被炸


def test_every_in_book_operational_password_still_passes() -> None:
    """逐条核对在册的建号口令：新增的六档**一枚都不许拒**。

    为什么单独立一发而不是靠 `make test` 全绿：真库档在默认门禁里是 skip，
    而 skip 不进 `passed` 数（规矩 24）——只跑全库的话，把那一档的口令判成弱口令
    可能一整通都是绿的，直到某个人去跑真栈。这一发把「在册口令」当契约摊开，
    改任何一档判据都要先过它。
    """
    for candidate, source in IN_BOOK_PASSWORDS.items():
        assert len(candidate) >= PASSWORD_MIN_CHARS, f"{candidate} 已经不是可用的在册口令：{source}"
        assert password_guessability_issue(candidate) is None, f"{source} 的 {candidate!r} 被拒"


# --------------------------------------------------------------------- 接线与射程


def test_the_policy_is_wired_into_both_writers_and_nowhere_else() -> None:
    """`password_policy_issue` 在 src/ 里的调用方恰好是建号那两处（名册写侧 + 冷启动引导）。

    接线由闸说话而不是由 docstring 说话：原先那两句「全仓唯一一处判据」挡的是**重复实现**，
    挡不住**漏接**——把 `seed.py` 的调用改成直接调长度那枚，长度那半仍然全绿
    （`test_a_short_password_is_refused_before_any_hashing` 只看短口令），
    而弱口令悄悄进了库。这一发要求两枚调用方都在册，且不许出现第三枚。
    """
    assert _callers("password_policy_issue") == {
        "services/roster/users.py",
        "services/roster/seed.py",
    }


def test_the_login_side_still_does_not_judge_passwords() -> None:
    """登录侧不调任何策略判据，只把 `PASSWORD_MAX_CHARS` 当请求体上界。

    射程与 `password_length_issue` 的 docstring 同一条：库里可能留着策略落地前写下的口令，
    登录期加判据 = 把一次策略升级实现成拒绝服务。这一发按源码 AST 判
    （按词族扫会抓到 `login.py` 里那句「不判复杂度」的否认句——正是在册提醒的那个形状）。
    """
    tree = ast.parse(_LOGIN_MODULE.read_text(encoding="utf-8"))
    called = {
        node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    forbidden = {"password_policy_issue", "password_guessability_issue", "password_length_issue"}
    assert not forbidden & called, f"登录侧出现了策略判据：{forbidden & called}"
    assert "PASSWORD_MIN_CHARS" not in names


def test_there_is_no_reuse_judge_because_there_is_no_previous_password_carrier() -> None:
    """「复用」那一档今天**不存在**，本发钉它不要被人顺手加进来。

    两件事叠在一起才使这一档不可判，逐条写在 `docs/handoff/2026-12-22-在册未收口项.md`：
    一、库里只有加盐散列（策略层拿不到明文历史），同口令两次不同串，所以跨历史比对算不出来；
    二、唯一的可判形状是「新口令 == 本人刚交的旧口令」，而那要有改口令端点——
    `services/roster/users.py` 口径六明写 `update_user` 的签名里没有 `password`。
    所以这里断的是**策略入口没有 `previous=` 这类参数**：加一个没人能填的参数就是死代码，
    而它会读起来像「复用检查已落」——那正是本文件开头要挡的那类假账。
    """
    signature = inspect.signature(password_policy_issue)
    assert set(signature.parameters) == {"password", "login_name", "tenant_slug"}, signature
    signature = inspect.signature(password_guessability_issue)
    assert set(signature.parameters) == {"password", "login_name", "tenant_slug"}, signature
