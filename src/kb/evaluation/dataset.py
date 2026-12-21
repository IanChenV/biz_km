"""评测数据集的形状与构造期校验：一条用例该看到什么，只能有一种写法。

**为什么校验在构造期、且只在这里**：⑤ 的金标表按 `case_id` 取格，而判据（`metrics.py`）
是纯函数——两者都不看「这条用例配得对不对」。把校验推到 runner 里，一条空期望的用例就会
先跑完检索、再在 `recall_at_k` 抛 `ValueError`，看起来像「指标坏了」；把校验推到 ⑤ 的用例
里，src 侧的 ④ 扫参与将来的 P6 看板各有一份校验，而三份迟早漂移。**语料是人对打的**，
所以挡错配的闸必须在语料旁边。

**为什么 `expected` 是 `(document_id, version_id)` 对而不是 `chunk_id`**：`chunk_id` 是 MySQL
自增主键，重建一次版本就换一批号；`ordinal` 耦合分块配置（`CHUNK_RULES_REVISION` 抬号就整体
位移）。两者都不能当静态期望写进被跟踪的语料。版本级判据也是本轮真正要回答的那一件事：
「该找到的那一篇找到了没有」。「需要两块拼接才完整」这类**形状**要求由 ④ 的 `spans.py` 从
真块行判结构，不由期望集表达——那样指标就不必读 chunking 配置。

**为什么删掉了计划里的 `must_refuse` 布尔**（一处刻意的偏离）：「本题应拒答」与
`expected_refusal is not None` 是同一件事的两个真值来源。留一个布尔，`(False,
NO_RELEVANT_SOURCES)` 与 `(True, None)` 两种矛盾组合都能构造成功，而数据集级校验要替它们
猜哪一个是作者的本意。单字段之后那种形状在结构上不存在。

**为什么「应拒答」的用例必须 `key_points` 为空**：`key_points` 是「答案该说到哪几件事」，
拒答题没有该说到的事，只有一句该拒。留着它就变成两个真值来源，且第二个来源（拒答码）在
⑦ 的 judge 眼里会被读成「答案没覆盖要点」——一条本来正确的拒答被判成不合格。

**为什么空 `expected` 只允许配 `NO_RELEVANT_SOURCES`**：`ALL_CITATIONS_DROPPED` 的期望**非空**
——那些块本该被召回，只是引用回查把它们全摘了。「召回了但全被摘」与「库里就没有」的**唯一
可观测区别**正是期望集非空（`outcome.py` 的那两条码就是为了分开处置人）。把前者写成空期望，
金标里这两格就变成同一个数，而这恰好是权限链坏掉时最想看清的那一格。

**`positive_control` 把「每条负断言必须有同用例内的正对照」从自觉变成闸门**（R2 的结构化
处置）。一条「局外人召不回」的用例，在没有正对照时与「检索整体坏了」完全同形——`mainline_lite`
那轮已经把这条写成了用例内的纪律，这里让它在数据集构造期就挡下来。
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from kb.services.generation.outcome import GenerationCode, RefusalReason
from kb.services.retrieval.query import DegradedReason

__all__ = ["EVAL_CODE_VALUES", "EvalCase", "EvalDataset"]

#: 用例 id 的形状。**ASCII 小写**是硬要求：id 要进金标表的键、进事件名、进文件名，
#: 而 `utf8mb4_0900_ai_ci` 折叠大小写（CLAUDE.md 实测 `'a'='A'` 为真）——今天允许大写会让
#: 两条只差大小写的用例在真库里同键，而在 Python 的 dict 里是两个。
_CASE_ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]*")

#: `expected_codes` 允许取的码值。`DropReason` **不在**其中：那是引用回查的逐条原因，
#: 由 `citation_drop` 事件账记录，不是一条用例「指望出现」的降级证据。
EVAL_CODE_VALUES: frozenset[str] = frozenset(
    {member.value for member in GenerationCode} | {member.value for member in DegradedReason}
)


def _require_case_id(value: object, *, side: str) -> str:
    if not isinstance(value, str) or not _CASE_ID_PATTERN.fullmatch(value):
        raise ValueError(f"{side} 必须是匹配 {_CASE_ID_PATTERN.pattern} 的字符串（收到 {value!r}）")
    return value


def _require_positive_int(value: object, *, side: str) -> int:
    """坐标列必须是正整数。`bool` 单独挡：`expected=((True, 1),)` 是「把标志位传进了 id 位」
    的形状，它算出来是一个**合法但永不存在**的 `(document_id, version_id)`，于是那条用例
    永远召回不到期望项——比报错难查得多。"""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{side} 必须是正整数（收到 {value!r}）")
    return value


def _normalized_pairs(raw: object, *, side: str) -> tuple[tuple[int, int], ...]:
    """`(document_id, version_id)` 元组序列 → 去重校验后的元组。

    重复的一对**不静默折掉**：折掉会让「作者写了两次同一条」看起来与「作者确实只期望一条」
    一样，而前者往往是漏写另一条的表征。
    """
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Iterable):
        raise ValueError(
            f"{side} 必须是 (document_id, version_id) 的序列（收到 {type(raw).__name__}）"
        )
    pairs: list[tuple[int, int]] = []
    for item in raw:
        if isinstance(item, (str, bytes)) or not isinstance(item, Sequence) or len(item) != 2:
            raise ValueError(f"{side} 的每一项都必须是二元组（收到 {item!r}）")
        doc = _require_positive_int(item[0], side=f"{side} 的 document_id")
        version = _require_positive_int(item[1], side=f"{side} 的 version_id")
        pairs.append((doc, version))
    if len(set(pairs)) != len(pairs):
        raise ValueError(f"{side} 里有重复的 (document_id, version_id)")
    return tuple(pairs)


def _normalized_texts(raw: object, *, side: str) -> tuple[str, ...]:
    """字符串序列 → 元组，逐条去首尾空白并拒空串。

    空串要拒：`key_points=("",)` 与 `key_points=()` 在「要点覆盖」的比值上完全不同
    （前者多出一个永不被覆盖的要点），而它们在编辑器里长得一样。
    """
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Iterable):
        raise ValueError(f"{side} 必须是字符串序列（收到 {type(raw).__name__}）")
    texts: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise ValueError(f"{side} 的每一项都必须是字符串（收到 {item!r}）")
        stripped = item.strip()
        if not stripped:
            raise ValueError(f"{side} 里不能有空串或纯空白项")
        texts.append(stripped)
    return tuple(texts)


def _normalized_codes(raw: object) -> tuple[str, ...]:
    codes = _normalized_texts(raw, side="expected_codes")
    stale = sorted({code for code in codes if code not in EVAL_CODE_VALUES})
    if stale:
        raise ValueError(
            f"expected_codes 含未知降级码：{'、'.join(stale)}。"
            "码值集来自 GenerationCode 与 DegradedReason，改名等于清空金标这一格"
        )
    return codes


def _normalized_refusal(value: object) -> RefusalReason | None:
    if value is None:
        return None
    if isinstance(value, str) and not isinstance(value, RefusalReason):
        # 裸串在这里收成枚举，而不是放过去让后面的 `is not` 判断骗人：
        # `expected_refusal="no_relevant_sources" is RefusalReason.NO_RELEVANT_SOURCES` 为真
        # （StrEnum），但把 `value is not None` 写成 `bool(value)` 的分支就会因此多一条活路。
        # 收编之后只有一种写法能进字段。
        try:
            return RefusalReason(value)
        except ValueError as exc:
            raise ValueError(
                f"expected_refusal 不是 RefusalReason 的取值（收到 {value!r}）"
            ) from exc
    if isinstance(value, RefusalReason):
        return value
    raise ValueError(
        f"expected_refusal 必须是 RefusalReason 或 None（收到 {type(value).__name__}）"
    )


@dataclass(frozen=True, slots=True)
class EvalCase:
    """一条评测用例：一个问题、它该看到哪些版本、它**不该**看到哪些、以及一个正对照。"""

    case_id: str
    question: str
    k: int
    expected: tuple[tuple[int, int], ...]
    forbidden: tuple[tuple[int, int], ...] = ()
    # 干扰项：「会召回、但不算证据」的那些版本。**不是负断言**——它不要求召不回，只要求召回了
    # 也别把它数进命中。它存在的唯一理由是把 `recall` 掉下来分成两种读数：检索坏了，
    # 还是硬负例变多了。少这一列，分辨力表就只能说「掉了」而不能说为什么掉。
    distractors: tuple[tuple[int, int], ...] = ()
    key_points: tuple[str, ...] = ()
    expected_codes: tuple[str, ...] = ()
    expected_refusal: RefusalReason | None = None
    positive_control: str | None = None

    def __post_init__(self) -> None:
        _require_case_id(self.case_id, side="case_id")

        if not isinstance(self.question, str) or not self.question.strip():
            raise ValueError("question 必须是非空字符串")
        object.__setattr__(self, "question", self.question.strip())

        object.__setattr__(self, "k", _require_positive_int(self.k, side="k"))

        object.__setattr__(self, "expected", _normalized_pairs(self.expected, side="expected"))
        object.__setattr__(self, "forbidden", _normalized_pairs(self.forbidden, side="forbidden"))
        object.__setattr__(
            self, "distractors", _normalized_pairs(self.distractors, side="distractors")
        )
        object.__setattr__(
            self, "key_points", _normalized_texts(self.key_points, side="key_points")
        )
        object.__setattr__(self, "expected_codes", _normalized_codes(self.expected_codes))
        object.__setattr__(self, "expected_refusal", _normalized_refusal(self.expected_refusal))

        if set(self.expected) & set(self.forbidden):
            raise ValueError(
                f"{self.case_id}：同一对坐标既在 expected 又在 forbidden，"
                "这条用例的两个判据永远互相矛盾"
            )

        # 干扰项与另两列的交集各挡一次。挡的理由不同，所以不合成一条：
        # 「既期望又当干扰项」让 `recall` 与 `hard_negative_hits` 抢同一个分子（规矩 10 禁的
        # 那种合并计数）；「既禁召回又是干扰项」直接自相矛盾——禁召回要求它不出现，
        # 干扰项预设它会出现。放过去都不报错，产物是一张看起来正常的分辨力表。
        distractor_set = set(self.distractors)
        if distractor_set & set(self.expected):
            raise ValueError(
                f"{self.case_id}：同一对坐标既在 expected 又在 distractors，"
                "它到底算命中还是只算噪声没有答案"
            )
        if distractor_set & set(self.forbidden):
            raise ValueError(
                f"{self.case_id}：同一对坐标既在 forbidden 又在 distractors，"
                "「不该召回」与「会召回但不算证据」不能同时成立"
            )

        if self.expected_refusal is None:
            if not self.key_points:
                raise ValueError(f"{self.case_id}：非拒答用例必须有金标准答案要点")
            if not self.expected:
                raise ValueError(f"{self.case_id}：非拒答用例必须有期望证据")
        elif self.key_points:
            raise ValueError(f"{self.case_id}：拒答用例不得带答案要点（两个真值来源）")

        if not self.expected and self.expected_refusal is not RefusalReason.NO_RELEVANT_SOURCES:
            raise ValueError(
                f"{self.case_id}：空期望只允许配 no_relevant_sources；"
                "all_citations_dropped 的期望必须非空，否则与「库里没有」不可区分"
            )

        if not self.expected and self.distractors:
            raise ValueError(
                f"{self.case_id}：空期望的用例不得带 distractors——拒答档的正确读数是"
                "「什么都没召回」，命中干扰项既不算错也不算对，那一格从此没有定义"
            )

        # 负断言 = 「召不回」或「不该出现」。它们都需要一个正对照在同一条用例里成立，
        # 否则断的是检索坏了，不是权限收住了（R2）。
        is_negative = not self.expected or bool(self.forbidden)
        if is_negative:
            if self.positive_control is None:
                raise ValueError(
                    f"{self.case_id}：负断言必须带 positive_control，"
                    "指向一条 expected 非空的同数据集用例"
                )
            if self.positive_control == self.case_id:
                raise ValueError(f"{self.case_id}：positive_control 不得自指")
        elif self.positive_control is not None:
            raise ValueError(
                f"{self.case_id}：本题没有负断言，positive_control 必须为 None"
                "（留着会让正对照的引用关系失去意义）"
            )

    @property
    def has_expected_evidence(self) -> bool:
        """本题是否有「该被召回」的证据。⑤ 用它决定这一格钉 recall 还是钉「必须召不回」。"""
        return bool(self.expected)


@dataclass(frozen=True, slots=True)
class EvalDataset:
    """一组用例。构造期补两条「只有跨用例才看得见」的校验。"""

    cases: tuple[EvalCase, ...]

    def __post_init__(self) -> None:
        if isinstance(self.cases, (str, bytes)) or not isinstance(self.cases, Iterable):
            raise ValueError(f"cases 必须是用例序列（收到 {type(self.cases).__name__}）")
        materialized = tuple(self.cases)
        object.__setattr__(self, "cases", materialized)

        if not materialized:
            # 「零用例的数据集跑通了」是本轮最想要的假绿：全绿且什么都没测。
            raise ValueError("cases 不能为空：空数据集会跑出一片绿的无意义成功")

        ids = [case.case_id for case in materialized]
        if len(set(ids)) != len(ids):
            dupes = sorted({name for name in ids if ids.count(name) > 1})
            raise ValueError(f"case_id 必须唯一，重复：{'、'.join(dupes)}")

        by_id = {case.case_id: case for case in materialized}
        for case in materialized:
            control = case.positive_control
            if control is None:
                continue
            target = by_id.get(control)
            if target is None:
                raise ValueError(f"{case.case_id} 的 positive_control 指向不存在的用例 {control!r}")
            if not target.has_expected_evidence:
                raise ValueError(
                    f"{case.case_id} 的 positive_control 指向 {control}，"
                    "而那一格自己没有期望证据——正对照必须是「问对了就召得回」的那条"
                )

    def case_ids(self) -> tuple[str, ...]:
        """声明序的用例 id。⑤ 的金标表按它对齐，不用 `set`（`set` 的迭代序进字面值）。"""
        return tuple(case.case_id for case in self.cases)

    def case_by_id(self, case_id: str) -> EvalCase:
        for case in self.cases:
            if case.case_id == case_id:
                return case
        raise KeyError(f"数据集中没有用例 {case_id!r}")

    @property
    def dataset_sha256(self) -> str:
        """「语料被改过」的哨件。**不是**等价判定，也**不是**重切闸。

        编码沿 `services/acl/index_state.py:acl_version_of` 的口径：**逐段带长度前缀**。
        不带前缀的话 `key_points=("甲", "乙丙")` 与 `key_points=("甲乙", "丙")` 拼出同一个串
        ——那正是本仓为 `acl_version` 定下长度前缀的同一条理由，且这里的输入是**人写的正文**，
        撞车概率比主体 ref 更高。

        集合类字段（期望、禁召回、干扰项、要点、码）编码前**先排序**：重排一份期望集是零语义改动，
        不该抬哨件——否则一次纯整理性的重排会让 ⑤ 的基线表看起来「语料变了，全部重抄」。
        用例**列表**同样按 id 排序后拼接：`cases` 的次序不影响任何一格的判据。

        与 `ChunkConfig.digest()` 的分工要说清：那个是**重切闸**（内容变了就必须重算），
        这个只是「有人动过语料」的提醒。它不进任何谓词，也不触发任何重建。
        """
        return hashlib.sha256(
            "\n".join(_case_text(case) for case in sorted(self.cases, key=_sort_key)).encode()
        ).hexdigest()


def _sort_key(case: EvalCase) -> str:
    return case.case_id


def _field(name: str, value: str) -> str:
    return f"{name}={len(value)}:{value}"


def _pairs_text(pairs: Iterable[tuple[int, int]]) -> str:
    return "".join(f"{doc}/{ver}," for doc, ver in sorted(pairs))


def _texts_text(texts: Iterable[str]) -> str:
    return "".join(f"{len(text)}:{text}," for text in sorted(texts))


def _case_text(case: EvalCase) -> str:
    """一条用例的规范文本。字段集合与**次序**都在这里，改它们会抬哨件（有意如此）。"""
    return "".join(
        (
            _field("id", case.case_id),
            _field("q", case.question),
            _field("k", str(case.k)),
            _field("want", _pairs_text(case.expected)),
            _field("ban", _pairs_text(case.forbidden)),
            # 有意抬哨件的一格：加一列标注就等于换一组读数来源，基线表要一起重抄。
            _field("dist", _pairs_text(case.distractors)),
            _field("points", _texts_text(case.key_points)),
            _field("codes", _texts_text(case.expected_codes)),
            _field("refusal", "" if case.expected_refusal is None else case.expected_refusal.value),
            _field("control", case.positive_control or ""),
        )
    )
