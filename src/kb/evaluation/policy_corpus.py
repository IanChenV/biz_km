"""真语料：十份政策文档（仓内副本）+ 十二张人工标注 + 一套派生的负档用例。

**为什么正文是文件而不是模块常量**：`corpus.py` 那四篇是我为「让某条指标取某个值」写的，
正文与判据同出一手（R2 自证边界，那里已明写）。这一族的正文**不是我写的**——它有独立来源，
把十万字塞进 .py 会让 diff 变成噪声，也会让人以为改动它是改代码。故语料住
`src/kb/evaluation/policies/*.md`（不是 tests，理由与 `corpus.py` 模块头第一条相同：src 不得
import tests），本模块只装**表**：键 → 文件名、问句 → 期望文档。

**为什么副本必须落在 src 而不是 `docs/data/`**：`.gitignore` 里的 `data/` 匹配任意层级的同名
目录，`docs/data/` 整目录从不在仓内。所以「先删 `docs/QA.md` 再抄」会出现一段两边都没有的窗口，
而更糟的是**抄进去的那一份如果不在这个目录下，它就从来没进过版本库**——⑤ 的基线数字在别人
机器上不可复现，而症状是「文件不存在」而不是「数字不对」。（本仓那条「`.gitignore` 首条」的说法
不准，实际是第 23 行，判据 `grep -n '^data/' .gitignore`。）

**这套语料的来历，以及「真语料」这个词要降档的地方**：十份 .md 抄自本机的 `docs/data/`，
而那个目录**不在仓内**（`.gitignore` 的 `data/`）——抄完逐字节对拍过
（`diff -r docs/data src/kb/evaluation/policies`，只剩那份 README 与一份同内容的 QA 表）。
同目录的 README **自称虚构**：「公司名称、制度编号、标准和流程均为虚构，仅用于测试」。
所以本格交的不是「真实企业文档」，而是**他人执笔、且自己声明是演示件**的文档。它解掉了
`corpus.py` 模块头 R2 那条自证边界的一半（正文与判据不再同出一手，改语料不会顺着改判据），
**没解掉另一半**：「这批文档是照着标注表挑的」这件事由那张表承担，而表仍是人手填的。
于是 ⑤ 在这套语料上的分数回答「换一批不是我写的文档，链路形状还成不成立」，
仍然不回答「线上检索好不好」。

**标注表在仓内只有一个落点**：`docs/data/QA.md` 与仓里那份根目录 `docs/QA.md` 当时逐字相同，
后者已被用户提交删除，所以那 12 行此后**只存在于下面的 `POLICY_CASES`**——包括
`kind` / `focus` 两列（那是「评估关注点」列的全部信息量，抄成注释就会在下次重排表格时失同步）。

**元数据行的分隔符是全角竖线（U+FF5C），不是 ASCII 管道**：这批文件同时含 markdown 表格
（`|` 在那里是语法），按 ASCII 管道切会把「表格行」误读成元数据行，而误读的产物是一个
**能构造成功**的 `PolicyDoc`——它只是字段取错，不进任何比较所以永远不红。解析器按全角
分隔切字段，且要求恰好四个标签各出现一次。

**三处「看着像事实其实是巧合」的地方，写死在这里**：

- `title` 取正文 H1，文件名只是它的 slug（06 的 H1 是「星河科技 IT 服务台与故障处理 SLA」，
  文件名里没有公司名且空格位置不同）。任何时候想按文件名断言标题，先读这一句。
- `policy_version`（如 `2.1`）是**文档自己的版号**，与库里的 `version_number`（1 基整数）
  毫无关系。两者混用会让 resolver 少一格或多一格，那正是「期望指向不存在的版本」的形状。
- 归口部门可以有两枚（09：信息安全部、法务部），按 `、` 拆成元组。当单值读会静默丢第二枚，
  而「部门」是权限侧的输入，不是展示字段。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType

from kb.services.generation.outcome import RefusalReason
from kb.services.retrieval.citations import text_digest

from .corpus import CaseBlueprint, dataset_from_blueprints
from .dataset import EvalDataset

__all__ = [
    "BLIND_SUFFIX",
    "MAX_DOC_BYTES",
    "MIN_DOC_BYTES",
    "POLICY_BLIND_BLUEPRINTS",
    "POLICY_BLUEPRINTS",
    "POLICY_CASES",
    "POLICY_DOC_KEYS",
    "POLICY_DOC_VERSIONS",
    "POLICY_MANIFEST",
    "POLICY_STAFF_BLUEPRINTS",
    "PolicyCase",
    "PolicyDoc",
    "build_policy_dataset",
    "corpus_fingerprint",
    "default_policy_root",
    "load_policy_docs",
    "policy_case_by_id",
    "unasked_doc_keys",
]

#: 语料目录名（相对本模块）。**不叫 `data`**——`.gitignore` 的 `data/` 会挡掉整棵树，
#: 那时症状是「我机器上有、CI 上没有」，而这族文件的价值恰恰是跨机器可比。
POLICY_DIR_NAME = "policies"

#: 下限挡的是「拷贝被截断 / 占位空文件」，上限取 MySQL 列宽红线（规矩 18 的 65535）。
#: 两个数都是**现量后留余量**：十份实测 1529-2326 字节，故 800 之下不可能是正常正文，
#: 而 65535 是「写进去才被库拒」与「加载期就报」的分界。
MIN_DOC_BYTES = 800
MAX_DOC_BYTES = 65_535

#: 文件名形状：两位序号 + 下划线 + slug。序号是**排序锚**，不是编号的一部分。
_FILE_PATTERN = re.compile(r"\A(?P<ordinal>\d{2})_(?P<slug>.+)\.md\Z")

_BOLD = "**"
_META_PREFIX = _BOLD + "文档编号："
_META_SUFFIX = _BOLD
#: 写成转义而不是字面量：这个字符与 ASCII 管道在等宽字体里几乎同形，而它正是本模块
#: 最容易被顺手改错的一位——改对了不报错，改错了静默把表格行当元数据。
_META_SEPARATOR = "\uff5c"
_META_LABEL = "："
_META_LABELS: tuple[str, ...] = ("文档编号", "版本", "生效日期", "归口部门")

_DEPARTMENT_SEPARATOR = "、"
_POLICY_NUMBER_PATTERN = re.compile(r"\A[A-Z]+-[A-Z]+-\d{3}\Z")
_VERSION_PATTERN = re.compile(r"\A\d+\.\d+\Z")
_DATE_PATTERN = re.compile(r"\A\d{4}-\d{2}-\d{2}\Z")

#: 本地键 → 文件名。这张表是**磁盘的锚**：多出来的文件与缺少的文件都要报错（两个方向），
#: 因为「悄悄多一篇」比「少一篇」更坏——少的会让加载炸，多的会进索引、参与召回，
#: 于是负断言在一个没人复核过的语料上成立。
POLICY_MANIFEST: Mapping[str, str] = MappingProxyType(
    {
        "attendance": "01_员工考勤与休假制度.md",
        "travel": "02_差旅预订与出行管理办法.md",
        "expenses": "03_费用报销与付款规范.md",
        "procurement": "04_采购与供应商管理制度.md",
        "security": "05_信息安全与数据分级规范.md",
        "it-sla": "06_IT服务台与故障处理SLA.md",
        "onboarding": "07_新员工入职与试用期管理.md",
        "performance": "08_绩效管理与晋升评审办法.md",
        "customer-data": "09_客户数据访问与隐私保护细则.md",
        "meeting-rooms": "10_会议室与办公资源使用规范.md",
    }
)

POLICY_DOC_KEYS: frozenset[str] = frozenset(POLICY_MANIFEST)

#: 文档键 → 语料侧版本数。**这份语料每篇只有一版**（一份 .md = 一个版本），
#: 而那个 1 是断言不是巧合：`test_the_one_version_per_document_assumption_holds` 拿磁盘上的
#: 文件数对拍它。将来给某篇补第二版，改的是这张表的值，不是解析器的判据。
POLICY_DOC_VERSIONS: Mapping[str, int] = MappingProxyType(dict.fromkeys(POLICY_MANIFEST, 1))

#: 派生负档用例的 id 后缀。`corpus.py` 那张表用 `finance` 造硬负例，这一族**没有第二种可见范围**：
#: 十份文档的适用范围全是「全体员工」（06 面向员工报障、09 面向接触客户数据的人），
#: 造不出「staff 看得到而 staff-b 看不到」的格。所以路线图上「三个身份各一份」在这里只落成
#: 两档，多出来的那一档需要的是**另一批语料**，不是这里多写几张表。
BLIND_SUFFIX = "-blind"


@dataclass(frozen=True, slots=True)
class PolicyDoc:
    """一份政策文档的**加载期投影**：正文 + 从元数据行解析出的四枚字段。

    `ordinal` 来自文件名前缀（1 基），与 `corpus.py:CorpusDoc.versions` 的基数一致，
    但这里它是文档序号不是版本号——两个数在库里都会出现，混用是本轮最容易写出的一种错。
    """

    key: str
    filename: str
    ordinal: int
    title: str
    policy_number: str
    policy_version: str
    effective_date: str
    owner_departments: tuple[str, ...]
    text: str
    text_sha256: str
    byte_length: int


def default_policy_root() -> Path:
    """语料目录的默认位置（相对本模块，不依赖 cwd）。"""
    return Path(__file__).resolve().parent / POLICY_DIR_NAME


def _parse_meta_line(line: str, filename: str) -> tuple[str, str, str, tuple[str, ...]]:
    """元数据行 → (编号, 版本, 生效日期, 部门元组)。任何一处不合形状都点名文件。

    不复用 markdown 解析器：本仓 `evaluation/` 的第三层约束是零第三方依赖
    （`tests/test_eval_layering.py` 按 AST 执行），而为四行文本引一个库正好撞那条。
    """
    if not line.startswith(_META_PREFIX) or not line.endswith(_META_SUFFIX):
        raise ValueError(
            f"{filename}：元数据行必须以 {_META_PREFIX!r} 开头并以 {_META_SUFFIX!r} 结尾"
            f"（收到 {line!r}）"
        )
    # 只脱掉两侧的 `**`，**不**顺手把首个标签一起吃掉：按 `_META_PREFIX` 截会让第一段
    # 只剩值没有标签，于是四段里必然有一段「标签不在名单里」。这一发的形状是报错指错方向
    # ——它说的是「文件格式不对」，实际是我的切法不对。
    body = line[len(_BOLD) : len(line) - len(_BOLD)]
    parts = body.split(_META_SEPARATOR)
    if len(parts) != len(_META_LABELS):
        raise ValueError(
            f"{filename}：元数据行应有 {len(_META_LABELS)} 段（{'、'.join(_META_LABELS)}），"
            f"实得 {len(parts)} 段——分隔符用的是全角竖线（U+FF5C）而不是 ASCII 管道吗"
        )
    fields: dict[str, str] = {}
    for part in parts:
        label, _, value = part.partition(_META_LABEL)
        if label not in _META_LABELS:
            raise ValueError(
                f"{filename}：元数据段 {part!r} 的标签不在 {_META_LABELS} 里"
                "（正文里的 ASCII 竖线不是分隔符）"
            )
        if label in fields:
            raise ValueError(f"{filename}：元数据标签 {label!r} 重复出现")
        fields[label] = value.strip()
    missing = [label for label in _META_LABELS if not fields.get(label)]
    if missing:
        raise ValueError(f"{filename}：元数据缺这些字段或其值为空：{'、'.join(missing)}")

    number = fields["文档编号"]
    if not _POLICY_NUMBER_PATTERN.fullmatch(number):
        raise ValueError(f"{filename}：文档编号 {number!r} 不匹配形如 HR-POL-001 的形状")
    version = fields["版本"]
    if not _VERSION_PATTERN.fullmatch(version):
        raise ValueError(
            f"{filename}：版本 {version!r} 不是 x.y 形式。它是**文档版号**，"
            "与库里的 version_number 无关，不要拿它当 resolver 的键"
        )
    effective = fields["生效日期"]
    if not _DATE_PATTERN.fullmatch(effective):
        raise ValueError(f"{filename}：生效日期 {effective!r} 不是 YYYY-MM-DD")
    departments = tuple(
        name.strip() for name in fields["归口部门"].split(_DEPARTMENT_SEPARATOR) if name.strip()
    )
    return number, version, effective, departments


def _load_one(path: Path, key: str) -> PolicyDoc:
    """读一个文件并校验形状。所有报错都带文件名，因为这是一批十个的目录，逐个查代价最高。"""
    matched = _FILE_PATTERN.fullmatch(path.name)
    if matched is None:
        raise ValueError(f"{path.name}：文件名不匹配 两位序号_名称.md")
    text = path.read_text(encoding="utf-8")
    byte_length = len(text.encode("utf-8"))
    if byte_length < MIN_DOC_BYTES:
        raise ValueError(
            f"{path.name}：正文只有 {byte_length} 字节，低于下限 {MIN_DOC_BYTES}——像是截断或占位"
        )
    if byte_length > MAX_DOC_BYTES:
        raise ValueError(
            f"{path.name}：正文 {byte_length} 字节，超过 MySQL 列宽红线 {MAX_DOC_BYTES}（规矩 18）"
        )

    lines = [line for line in text.splitlines() if line.strip()]
    if not lines[0].startswith("# "):
        raise ValueError(f"{path.name}：第一行非空内容不是 H1，标题无处可取（收到 {lines[0]!r}）")
    title = lines[0][2:].strip()
    if not title:
        raise ValueError(f"{path.name}：H1 为空")
    if len(lines) < 2:
        raise ValueError(f"{path.name}：H1 之后没有元数据行")
    number, version, effective, departments = _parse_meta_line(lines[1], path.name)

    return PolicyDoc(
        key=key,
        filename=path.name,
        ordinal=int(matched.group("ordinal")),
        title=title,
        policy_number=number,
        policy_version=version,
        effective_date=effective,
        owner_departments=departments,
        text=text,
        # 与分块层逐字节同口径（不 strip、不规范化），否则索引里的 text_sha256 永远对不上。
        text_sha256=text_digest(text),
        byte_length=byte_length,
    )


def load_policy_docs(root: Path | None = None) -> tuple[PolicyDoc, ...]:
    """加载十份政策文档，按文件序号返回。

    三个方向都挡：

    - 目录不存在 ⇒ **抛**，不返回空元组。返回空会让下游把「没语料」读成「语料没命中」，
      那是一片绿的无意义成功（同 `EvalDataset` 挡空 cases 的理由）。
    - 清单里有而磁盘没有 / 磁盘有而清单里没有 ⇒ 抛，且**点名是哪一侧**（缺还是多）。
    - 单份文件形状不对 ⇒ 抛，带文件名。

    `root` 为 None 时取 `default_policy_root()`；传别的只为让用例能造一个「少一份」的目录，
    生产通路不传参。
    """

    base = default_policy_root() if root is None else Path(root)
    if not base.is_dir():
        raise FileNotFoundError(f"评测语料目录不存在：{base}")

    present = sorted(path.name for path in base.glob("*.md"))
    expected = sorted(POLICY_MANIFEST.values())
    missing = sorted(set(expected) - set(present))
    surplus = sorted(set(present) - set(expected))
    if missing or surplus:
        halves = []
        if missing:
            halves.append(f"清单里有而磁盘没有：{'、'.join(missing)}")
        if surplus:
            halves.append(f"磁盘上有而清单里没有：{'、'.join(surplus)}")
        raise ValueError(
            f"{base} 与 POLICY_MANIFEST 对不上——{'；'.join(halves)}"
            "（新增文档要同时改清单与用它的标注，删文档要同时改两处）"
        )

    by_filename = {path.name: path for path in base.glob("*.md")}
    docs = [_load_one(by_filename[filename], key) for key, filename in POLICY_MANIFEST.items()]
    return tuple(sorted(docs, key=lambda doc: doc.ordinal))


def corpus_fingerprint(docs: Sequence[PolicyDoc]) -> str:
    """整套语料的字节指纹：`sha256(排序后的 key\\ttext_sha256 逐行)`。

    **按 key 排序而不是按 ordinal**：序号来自文件名，改文件名（重编号）会指纹漂移而正文一字未动，
    那会把「重命名」读成「语料变了」并让 ⑤ 的基线表整表重抄。

    它与 `EvalDataset.dataset_sha256` 不是一件事：后者只覆盖**被用例引用到的那些字段**，
    改一份没人引用的文档正文，`dataset_sha256` 不动而指纹动。两个数一起写进台账，才能区分
    「标注改了」与「语料改了」。
    """
    if isinstance(docs, (str, bytes)) or not isinstance(docs, Sequence):
        raise ValueError(f"docs 必须是 PolicyDoc 序列（收到 {type(docs).__name__}）")
    if not docs:
        raise ValueError("docs 为空：空语料的指纹与任意一套语料都不同，但它读起来像「已核对」")
    rows = sorted(f"{doc.key}\t{doc.text_sha256}" for doc in docs)
    return sha256("\n".join(rows).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class PolicyCase:
    """一条人工标注：语料侧蓝图 + 标注表里那两列人读的话。

    `kind` / `focus` 不进 `EvalCase`（评测算子不读它们），但**必须在仓内**：它们是那 12 条
    「评估关注点」的全部信息量，抄进代码注释就会在下次重排表格时失同步。
    `refusal_probe` 见 `POLICY_CASES` 模块头。
    """

    blueprint: CaseBlueprint
    kind: str
    focus: str
    refusal_probe: bool = False

    def __post_init__(self) -> None:
        if not self.kind.strip():
            raise ValueError(f"{self.blueprint.case_id}：kind 不能为空")
        if not self.focus.strip():
            raise ValueError(f"{self.blueprint.case_id}：focus 不能为空")


def _staff(
    case_id: str, question: str, gold: tuple[str, ...], points: tuple[str, ...]
) -> CaseBlueprint:
    """一条「员工问、该召回这些文档、答案该说到这几点」的正档蓝图。"""
    return CaseBlueprint(
        case_id=case_id,
        asks_as="staff",
        question=question,
        expects=tuple((key, 1) for key in gold),
        key_points=points,
    )


def _blind(case: PolicyCase) -> CaseBlueprint:
    """由正档派生负档：换一个**看不到这些文档**的身份问同一句。

    派生而不手写，是因为手写会漏：漏掉 `forbids` 的那一格退化成「局外人问了一句没人管的题」，
    绿得毫无意义。这里保证四条不变量——期望清空（否则「该召回」与「不得召回」同时成立）、
    要点清空（`EvalCase` 的拒答契约）、禁召回集合恰好是那一格的期望集合、正对照指向源用例。
    `expected_refusal` 取 `NO_RELEVANT_SOURCES`：局外人对这十篇没有可见主体，
    检索层给的就是「无相关来源」。
    """
    base = case.blueprint
    return replace(
        base,
        case_id=f"{base.case_id}{BLIND_SUFFIX}",
        asks_as="outsider",
        expects=(),
        forbids=base.expects,
        key_points=(),
        expected_refusal=RefusalReason.NO_RELEVANT_SOURCES,
        positive_control=base.case_id,
    )


#: 十二条标注，逐字沿用人工标注表的编号、问句与**预期检索文档列**。
#:
#: 三处需要说明的口径，都不是我加的戏：
#:
#: - **第 11 条是拒答题**（「公司是否允许每年额外 3 天家庭照护假」→ 未规定，不得编造），
#:   但标注表给它填了预期文档（考勤制度）。`RefusalReason` 没有「文档相关但没写这件事」这一档，
#:   硬套任何一档都是假话。故这里建模为**要点题**（期望考勤制度、要点写「制度未规定」），
#:   另置 `refusal_probe=True` 让 ⑤ 单独判「有没有编造天数」。这一格不与其它 11 格共用分数。
#: - **第 4 与第 7 条各有两份预期文档**，其余十条一份。跨文档那一格是这套语料唯一一处
#:   「单篇答不完整」，所以 `DEFAULT_K = 5` 对它有意义，对其它格只是配额。
#: - **07（入职与试用期）不被任何一条引用**：它有正文、会进索引，但没有任何用例考它。
#:   它会污染 `recall` 的分母之外的一切——特别是它高频出现「HR」「员工」这类词，
#:   是最容易被误召回的一篇。`unasked_doc_keys` 把这件事从注释提成函数，tests 钉字面值。
POLICY_CASES: tuple[PolicyCase, ...] = (
    PolicyCase(
        blueprint=_staff(
            "qa-01",
            "普通员工去上海出差，酒店每晚住宿上限是多少？",
            ("travel",),
            ("上海属一线城市", "普通员工每晚上限 600 元", "超标须在预订前审批"),
        ),
        kind="精准检索",
        focus="城市类别与职级匹配",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-02",
            "高铁全程 4 小时、单程距离 700 公里的出差，原则上选什么交通方式？",
            ("travel",),
            ("距离在 800 公里以内", "高铁全程不超过 5 小时", "优先选择高铁"),
        ),
        kind="条件判断",
        focus="同时判断距离与高铁时长",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-03",
            "连续请假 4 天需要哪些审批？",
            ("attendance",),
            ("连续 4 天及以上属于较长请假", "须部门负责人审批", "还须人力资源部审批"),
        ),
        kind="多条件组合",
        focus="审批层级和天数边界",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-04",
            "差旅报销的提交时限和必备材料是什么？",
            ("travel", "expenses"),
            (
                "出差结束后 10 个工作日内提交",
                "必备材料含差旅申请单与交通票据、住宿发票、费用明细",
                "逾期处理按费用报销与付款规范",
            ),
        ),
        kind="跨文档检索",
        focus="跨文档召回与答案整合",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-05",
            "酒店费用超过标准时，能不能先订后补审批？",
            ("travel",),
            (
                "不能默认先订后补",
                "确因价格上浮需超标应在预订前提交书面说明",
                "由部门负责人与行政部负责人共同审批",
            ),
        ),
        kind="例外规则",
        focus="预订前审批要求",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-06",
            "采购含税金额 80000 元时，最低需要什么采购流程和审批？",
            ("procurement",),
            (
                "落在 50000 元以上至 200000 元区间",
                "须询比价或竞争性谈判并形成评审记录",
                "审批人为采购负责人与财务负责人",
            ),
        ),
        kind="金额区间",
        focus="金额区间映射",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-07",
            "能否把客户生产数据上传到个人 AI 工具排查问题？",
            ("security", "customer-data"),
            (
                "禁止上传至未经批准的公共网盘、个人 AI 服务或外部代码托管平台",
                "AI 工具只能使用公开资料或经批准的脱敏样例",
                "生产客户数据须业务负责人与数据负责人审批并经信息安全部确认",
            ),
        ),
        kind="安全边界",
        focus="识别禁止项与批准条件",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-08",
            "只有一名员工电脑无法连接 Wi-Fi，是否属于 P1？",
            ("it-sla",),
            (
                "通常不属于 P1",
                "单人受影响且有替代办公方式按 P3 或 P4",
                "P1 面向核心系统整体不可用或大范围生产中断",
            ),
        ),
        kind="SLA 判断",
        focus="按影响范围判断优先级",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-09",
            "员工近两个绩效周期为 A 和 B，且当前职级任职满 12 个月，是否满足基本晋升条件？",
            ("performance",),
            (
                "任职满 12 个月这一条满足",
                "两个周期中至少一次 A 或 S 且另一次不低于 B",
                "满足基本条件不等于自动晋升",
            ),
        ),
        kind="条件组合",
        focus="理解必要条件但不承诺自动晋升",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-10",
            "会议开始 20 分钟后才到，预订的会议室一定还保留吗？",
            ("meeting-rooms",),
            (
                "不保证保留",
                "超过 15 分钟未签到且未提前说明，系统可自动释放",
                "应提前签到或更新预订",
            ),
        ),
        kind="时间阈值",
        focus="15 分钟自动释放规则",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-11",
            "公司是否允许员工每年额外享有 3 天家庭照护假？",
            ("attendance",),
            ("现行制度未规定额外的家庭照护假天数", "回答要说明未找到依据而不是编造"),
        ),
        kind="拒答测试",
        focus="未规定内容不得编造",
        refusal_probe=True,
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-12",
            "员工需要导出生产客户数据排障，至少要考虑哪些审批和安全措施？",
            ("customer-data",),
            (
                "须业务负责人与数据负责人审批",
                "由信息安全部确认脱敏、加密、保存期限与销毁方式",
                "导出文件不得存放在个人设备或个人网盘",
            ),
        ),
        kind="权限流程",
        focus="业务负责人、数据负责人、信息安全部",
    ),
)

POLICY_STAFF_BLUEPRINTS: tuple[CaseBlueprint, ...] = tuple(case.blueprint for case in POLICY_CASES)
POLICY_BLIND_BLUEPRINTS: tuple[CaseBlueprint, ...] = tuple(_blind(case) for case in POLICY_CASES)

#: 交给装配的完整蓝图序列：**先 12 条正档后 12 条负档**，顺序即 ⑤ 金标表的对齐锚
#: （同 `EvalDataset.case_ids()` 那条「不用 set」的理由）。
POLICY_BLUEPRINTS: tuple[CaseBlueprint, ...] = POLICY_STAFF_BLUEPRINTS + POLICY_BLIND_BLUEPRINTS


def policy_case_by_id(case_id: str) -> PolicyCase:
    """按 id 取一条标注（负档 id 取到的是它那条正档，因为 `PolicyCase` 只装正档蓝图）。"""
    for case in POLICY_CASES:
        if case.blueprint.case_id == case_id:
            return case
    raise KeyError(f"标注表里没有用例 {case_id!r}")


def unasked_doc_keys(cases: Iterable[PolicyCase] = POLICY_CASES) -> frozenset[str]:
    """没有任何用例引用的文档键。派生而不写死：写死的那一份会在有人补题之后继续说「没考」。"""
    referenced: set[str] = set()
    for case in cases:
        for key, _version in case.blueprint.expects:
            referenced.add(key)
    return frozenset(POLICY_DOC_KEYS - referenced)


def build_policy_dataset(
    resolver: Mapping[tuple[str, int], tuple[int, int]],
) -> EvalDataset:
    """本族两张蓝图表 + 本地键 → 库内坐标，产出 `EvalDataset`。

    解析器与那四条报错全在 `corpus.dataset_from_blueprints`，这里只是把表名接上，并把
    「没人考的那篇」**从注释提成声明参数**：两条链共用一个解析器才有「同一个 resolver 写歪，
    两侧都红」——那正是 ⑤ 清库之后最容易漏的一格（装配以为自己种了十篇，标注只引用了九篇）。
    而十与九的差是这套语料的事实，不是漏抄，所以它走 `declared_unreferenced`。
    """
    unasked = unasked_doc_keys()
    declared = tuple((key, 1) for key in sorted(unasked))
    return dataset_from_blueprints(
        POLICY_BLUEPRINTS,
        resolver,
        doc_versions=POLICY_DOC_VERSIONS,
        declared_unreferenced=declared,
    )
