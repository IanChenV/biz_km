"""真语料：五十一份政策文档（仓内副本）+ 十六张人工标注 + 一套派生的负档用例。

**来历分两段，别当一个整体引用**：01-10 抄自本机 `docs/data/`（他人执笔，见下第二段）；
11-51 是 2026-12-21 分辨力那一轮**由我们自写**的——那个目录本机就只有十份，而路线图要的
40~60 篇只能造。于是「正文不是我写的」这句话从此**只对最初十份成立**，`corpus.py` 模块头
R2 那条自证边界的一半在这四十多份上回到原状：它们的正文与它们的 `distractors` 标注同出一手。
新增件能答的是「换一批**刻意做难**的文档，链路有没有分辨力」（三种形状：同主题不同阈值 /
例外覆盖一般 / 跨部门近似条款），不能答「真实企业语料上也是这样」——那句话的证据只能是
真实语料，而本仓没有。逐篇对哪一篇、差在哪个数，钉在标注里，写在本轮台账里。

**为什么正文是文件而不是模块常量**：`corpus.py` 那四篇是我为「让某条指标取某个值」写的，
正文与判据同出一手（R2 自证边界，那里已明写）。最初十份的正文**不是我写的**——它有独立来源，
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
后者已被用户提交删除，所以抄录表那 12 行此后**只存在于下面的 `POLICY_CASES`**——包括
`kind` / `focus` 两列（那是「评估关注点」列的全部信息量，抄成注释就会在下次重排表格时失同步）。

**标注的来历也分两段，且第二段比语料的第二段更硬**：qa-01…qa-12 的**问句与金标要点**抄自那张表，
qa-13…qa-16 连同全部 `distractors` 列是 2026-12-21 本轮自标的。为什么这条要比「正文自写」更小心：
抄录件的价值本来在于「期望哪几篇」由别人判断过，而干扰项那一列**没有抄录来源可抄**——
`docs/data/QA.md` 根本没有这一列。于是这张表从此是**混合件**：问句一半是别人的，
「哪一篇算噪声」全是我们自己的判断。分辨力表里凡是靠 `hard_negative_hits` 说话的那一列，
证据强度低于靠 `recall` 说话的那些格，引用时要按列分开说，不能整表当「人工标注」背书。

**抄录表里有一行已被新语料当场否证**：qa-11 原问「是否有额外 3 天家庭照护假」，金标写
「现行制度未规定」——那是十篇世界里的真话，而 36 号第 11 节规定了带薪照护假且第 15 节宣布
「假期种类、天数、结转与扣减次序以本细则为准」。处置是**改用例而不是改语料**（改语料等于让
被审的对象改写审计报告），把这一格转成覆盖识别题；「未规定内容不得编造」那一维由 qa-16 承接，
问的是全库零命中的搬家假——且它现在比原来更可证：36 §4 有一张假期种类总览表，
答得出「表里没有这一行」而不是只能赌检索空。逐条对账（含 qa-04、qa-06 的另两处否证与
两处判「未定」的冲突）写在 `docs/progress/p8-round3.md` 格 3。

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
    "CORE_DEPTS",
    "DEPT_GROUPS",
    "FINANCE_DEPTS",
    "GROUP_CORE",
    "GROUP_FINANCE",
    "GROUP_LEGAL",
    "LEGAL_DEPTS",
    "MAX_DOC_BYTES",
    "MIN_DOC_BYTES",
    "PARTIAL_VISIBLE_GROUPS",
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
    "dept_group_of",
    "load_policy_docs",
    "policy_case_by_id",
    "referenced_doc_keys",
    "unasked_doc_keys",
]

#: 语料目录名（相对本模块）。**不叫 `data`**——`.gitignore` 的 `data/` 会挡掉整棵树，
#: 那时症状是「我机器上有、CI 上没有」，而这族文件的价值恰恰是跨机器可比。
POLICY_DIR_NAME = "policies"

#: 下限挡的是「拷贝被截断 / 占位空文件」，上限取 MySQL 列宽红线（规矩 18 的 65535）。
#: 两个数都是**现量后留余量**（现量口径：抄录十份与自写四十一份分开报，别合并成一个区间——
#: 合并会把「自写件一律不短于 8k」这条对新增件有用的事实洗掉）：抄录件 1529-2326 字节、
#: 自写件 8166-9006 字节（2026-12-21 现量），故 800 之下不可能是正常正文；
#: 而 65535 是「写进去才被库拒」与「加载期就报」的分界。
#: **下限挡的是截断，不是短**：抄录件那 1.5k 一档今天仍在闸下活着，抬下限等于删语料。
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
        # 以下四十一枚是 2026-12-21 分辨力那一轮**自写**的正文（来历见模块头第二段：
        # 「抄录集」这个词从此只对 01-10 成立）。键名按主题取，不取部门前缀——
        # 同一族里 FIN / PROC / ADM 交错的篇目不少，按部门起名会让键读起来像过滤器。
        "intl-travel": "11_国际差旅与境外出差管理细则.md",
        "expense-returns": "12_费用报销补充细则与常见退回情形.md",
        "petty-cash": "13_备用金与预支款项管理办法.md",
        "invoice-red-flush": "14_发票合规与红冲处理细则.md",
        "entertainment-expense": "15_业务招待与客户费用承担规范.md",
        "vendor-payment-terms": "16_供应商付款账期与审批权限.md",
        "travel-booking-desk": "17_差旅集中预订服务目录与时效.md",
        "fx-settlement": "18_外币结算与汇率差异处理指引.md",
        "finance-ssc": "19_财务共享中心服务目录与响应时效.md",
        "outsourcing-procurement": "20_服务类与人力外包采购细则.md",
        "emergency-procurement": "21_紧急采购与单一来源管理办法.md",
        "vendor-admission": "22_供应商准入与资质复核规范.md",
        "vendor-performance": "23_供应商绩效评估与淘汰办法.md",
        "contract-sealing": "24_合同用印与审批权限规定.md",
        "tender-process": "25_招标与竞争性谈判操作规程.md",
        "fixed-asset-procurement": "26_固定资产采购与验收入库办法.md",
        "procurement-integrity": "27_采购廉洁与利益冲突申报规定.md",
        "mobile-device-access": "28_移动办公设备与远程接入规范.md",
        "data-labeling": "29_数据分级标注与解密申请细则.md",
        "data-processing-agreement": "30_第三方数据处理与委托协议指引.md",
        "security-incident": "31_数据安全事件分级与响应时限.md",
        "account-provisioning": "32_账号开通与权限变更服务目录.md",
        "device-lifecycle": "33_终端设备领用与报废管理细则.md",
        "release-window": "34_系统变更发布与窗口管理.md",
        "production-data-access": "35_生产数据查询与导出授权细则.md",
        "leave-allowance": "36_假期种类与年假结转细则.md",
        "overtime-compensatory": "37_加班与调休管理细则.md",
        "job-level-pay": "38_职级体系与调薪管理办法.md",
        "internal-transfer": "39_内部转岗与借调管理规定.md",
        "remote-work": "40_远程办公与弹性工时试点办法.md",
        "mentorship": "41_导师制与试用期带教规范.md",
        "training-qualification": "42_培训与上岗资格管理办法.md",
        "offboarding-handover": "43_离职交接与权限回收规定.md",
        "visitor-access": "44_访客接待与出入管理规范.md",
        "office-supplies": "45_办公用品与低值资产领用规范.md",
        "seat-relocation": "46_工位调整与搬迁管理指引.md",
        "official-vehicles": "47_公务车辆与出行调度办法.md",
        "complaint-sla": "48_客户投诉分级与处理时效.md",
        "field-support-sla": "49_现场支持与工单升级规范.md",
        "trade-secret": "50_商业秘密与竞业限制指引.md",
        "disclosure-approval": "51_对外宣传与客户信息披露审批.md",
    }
)

POLICY_DOC_KEYS: frozenset[str] = frozenset(POLICY_MANIFEST)

#: 文档键 → 语料侧版本数。**这份语料每篇只有一版**（一份 .md = 一个版本），
#: 而那个 1 是断言不是巧合：`test_the_one_version_per_document_assumption_holds` 拿磁盘上的
#: 文件数对拍它。将来给某篇补第二版，改的是这张表的值，不是解析器的判据。
POLICY_DOC_VERSIONS: Mapping[str, int] = MappingProxyType(dict.fromkeys(POLICY_MANIFEST, 1))

# ---------------------------------------------------------------------------
# 归口部门 → 主体组（2026-12-21 格 5：把身份档从两档补到三档的**输入侧**）
#
# 为什么这三张名单住在语料层而不在探针里：分派的输入是 `PolicyDoc.owner_departments`，
# 也就是**正文里那一行归口部门**。把它放进探针就等于「探针按自己的偏好重新解释正文」，
# 而正文改一个字应该让分派炸红——炸在 `make test` 而不是炸在两分钟之后那通真上游。
#
# 为什么是**三组而不是 13 个部门**：主体集按部门建，13 枚就是 13 个 asker 与 13 套可见集，
# 而报告只有三档。取组名的代价是「同组内两个部门的文档在第三档上不可分」，
# 这一格要分辨的是「有权 / 部分有权 / 无权」，不是「哪两个部门更近」。
# ---------------------------------------------------------------------------

GROUP_CORE = "core"
GROUP_FINANCE = "finance"
GROUP_LEGAL = "legal"

#: 优先序，**从上往下第一个命中即归口**。这张表是判据本身，不是登记处——
#: 把它重排会静默改掉若干篇双部门正文的归属，故 `DEPT_GROUPS` 的顺序由用例钉成字面三元组。
DEPT_GROUPS: tuple[str, ...] = (GROUP_LEGAL, GROUP_FINANCE, GROUP_CORE)

#: 保密面最窄的一口：同时挂到这里的正文一律归 legal，双部门篇按**更窄**的那一侧走。
LEGAL_DEPTS: frozenset[str] = frozenset({"法务部", "合规部", "信息安全部"})
#: 钱与供应商那一口。
FINANCE_DEPTS: frozenset[str] = frozenset({"财务部", "采购部"})
#: 余下八枚：人、行政、IT、数据、质量、运营、客户成功、市场。
CORE_DEPTS: frozenset[str] = frozenset(
    {
        "人力资源部",
        "行政部",
        "信息技术部",
        "数据智能部",
        "质量部",
        "运营部",
        "客户成功部",
        "市场部",
    }
)

_DEPT_TO_GROUP: Mapping[str, str] = MappingProxyType(
    dict.fromkeys(LEGAL_DEPTS, GROUP_LEGAL)
    | dict.fromkeys(FINANCE_DEPTS, GROUP_FINANCE)
    | dict.fromkeys(CORE_DEPTS, GROUP_CORE)
)

#: 第三档（部分有权）**看得见**的组。取 `("core",)` 是现量选出来的，不是随手取第一档：
#: 另两枚组合（含 finance 或 legal）会让 16 道 staff 题**全部整题可见**，
#: 于是第三档与有权档逐格同形、只是分母不同——白多一档。只有 `core` 这一枚
#: 造出「同一题里既有可见格又有隐身格」（10 全见 / 2 混合 / 4 全隐，
#: 逐用例读数由 `tests/test_eval_policy_corpus.py` 钉住）。
#: **不含全部三档**是硬约束：那等于「第三档看得见整库」，隐身断言恒真、那一节永远全绿。
PARTIAL_VISIBLE_GROUPS: tuple[str, ...] = (GROUP_CORE,)


def dept_group_of(departments: Sequence[str]) -> str:
    """一篇正文的归口部门 → 主体组名。

    两条失败都抛而不是兜底：空归口（解析漏字段）与**未登记的部门名**（打错字或新增部门）。
    兜底成 `core` 会让那篇凭空进第三档的可见集，而第三档的全部价值在「看不见的那些」上。
    未列名那一句把 `KNOWN_DEPARTMENTS` 闭集与这三张名单缝在一起——只在一侧加部门会当场红。
    """
    names = tuple(departments)
    if not names:
        raise ValueError("归口部门至少一枚，才能分派主体组（收到空）")
    unknown = [name for name in names if name not in _DEPT_TO_GROUP]
    if unknown:
        raise ValueError(
            f"归口部门 {sorted(unknown)} 不在三张主体组名单里——新增部门要同时改名单与闭集"
        )
    hit = {_DEPT_TO_GROUP[name] for name in names}
    for group in DEPT_GROUPS:
        if group in hit:
            return group
    raise ValueError(f"归口部门 {sorted(names)} 命中了未知组名 {sorted(hit)}")


#: 派生负档用例的 id 后缀。`corpus.py` 那张表用 `finance` 造硬负例，这一族**没有第二种可见范围**。
#:
#: **这条理由在 2026-12-21 换过一次，而换过之后结论不变**（写在这里是因为原句已被现量否证）：
#: 原先写的是「十份文档的适用范围全是『全体员工』，所以造不出 staff 看得到而 staff-b 看不到的格」。
#: 五十一份之后那句作为**正文事实**不再成立——自写件里已经有面向名册与外部人的篇目
#: （40 只给「经批准进入试点名册的正式员工」、44 面向访客与面试者、22/23 面向供应商、
#: 51 由市场部对外发布）。但第三档卡的从来不是措辞：**种世界的地方给每一篇文档同一个
#: `owner_dept_id` 与同一个 `AclLevel.DEPARTMENT`**（种世界的地方在
#: `tools/probe_retrieval_baseline.py:seed_world`），
#: 于是任何两个部门的成员在这套语料上的可见集完全相同。所以多出来的那一档要改的是**种世界那一侧**
#: （按文档键分派归口部门 + 第三档 asker 只属于第二个部门 + 逐用例决定哪些篇对它隐身），
#: 不是在这里多写几张标注表，也不是给正文换措辞。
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
    """读一个文件并校验形状。所有报错都带文件名，因为这是一批五十余份的目录，逐个查代价最高。"""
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
    """加载 `POLICY_MANIFEST` 里的全部政策文档，按文件序号返回。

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

    `kind` / `focus` 不进 `EvalCase`（评测算子不读它们），但**必须在仓内**：它们是抄录表里
    「评估关注点」那一列的全部信息量，抄进代码注释就会在下次重排表格时失同步。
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
    case_id: str,
    question: str,
    gold: tuple[str, ...],
    points: tuple[str, ...],
    distractors: tuple[str, ...] = (),
) -> CaseBlueprint:
    """一条「员工问、该召回这些文档、答案该说到这几点」的正档蓝图。

    `distractors` 只收文档名（不带版本号）并一律按第 1 版解析，与 `gold` 同一口径：
    这套语料每篇只有第 1 版，写成 `(key, version)` 会让读表的人以为可以填 2 而到装配期才炸。

    **哪一类文档进 `gold`、哪一类进 `distractors`，判据只有一条**：它是否**支持**这道题的正确答案。
    支持（哪怕结论一致而列举更全、哪怕原表没料到有第二份依据）⇒ 进 `gold`；
    只是**长得像**（同句式不同数值、同数值不同适用面、同主题不同时钟）⇒ 进 `distractors`。
    把「其实也对」的文档标成干扰项，`hard_negative_hits` 就在**罚一个正确答案**，
    而那正是分辨力表最想读出「检索变难了」的一格——它会被读成「噪声变多」，两列同时失真。
    反过来把噪声抬进 `gold` 会让 `recall` 的分母里出现一批本不必召回的文档，
    于是「窗口收窄」那一列的下降被读成检索坏了。两种错法都不报错，所以判据写在这里而不是散在评审里。
    """
    return CaseBlueprint(
        case_id=case_id,
        asks_as="staff",
        question=question,
        expects=tuple((key, 1) for key in gold),
        distractors=tuple((key, 1) for key in distractors),
        key_points=points,
    )


def _blind(case: PolicyCase) -> CaseBlueprint:
    """由正档派生负档：换一个**看不到这些文档**的身份问同一句。

    派生而不手写，是因为手写会漏：漏掉 `forbids` 的那一格退化成「局外人问了一句没人管的题」，
    绿得毫无意义。这里保证五条不变量——期望清空（否则「该召回」与「不得召回」同时成立）、
    要点清空（`EvalCase` 的拒答契约）、禁召回集合恰好是那一格的期望集合、**干扰项清空**、
    正对照指向源用例。
    `expected_refusal` 取 `NO_RELEVANT_SOURCES`：局外人对被点名的那些文档没有可见主体，
    检索层给的就是「无相关来源」。

    干扰项那一格必须**显式清空**而不是继承：`replace` 的默认是继承，而拒答档的正确读数是
    「什么都没召回」，「会召回但不算证据」在那一格上没有定义（`EvalCase` 侧也挡，但那只挡
    坐标层——蓝图层的 blind 表若留着干扰项，`tests/test_eval_distractors.py` 之外的
    逐用例计数会先读到一批有数的 blind 行）。
    """
    base = case.blueprint
    return replace(
        base,
        case_id=f"{base.case_id}{BLIND_SUFFIX}",
        asks_as="outsider",
        expects=(),
        forbids=base.expects,
        distractors=(),
        key_points=(),
        expected_refusal=RefusalReason.NO_RELEVANT_SOURCES,
        positive_control=base.case_id,
    )


#: 十六条标注。qa-01…qa-12 逐字沿用人工标注表的编号与问句（**期望文档列除外**，见下第三条），
#: qa-13…qa-16 是 2026-12-21 分辨力那一轮自标的。四处需要说明的口径：
#:
#: - **抄录表里有三行的期望列已不足以答对**，且不是我们改难的：12 号把国内报销提交时限从
#:   10 个工作日改成 8 个并明写「以本细则为准」（qa-04），20 号宣布 04 号的 5,000/200,000
#:   两条线**对服务类不适用**（qa-06），36 号规定了 01 号里没有的照护假天数（qa-11）。
#:   前两格补进期望证据并把被覆盖的那份留在原位，第三格整条反转成覆盖识别题。
#:   这不是「标注过时」的例行维护——它是这套语料**第一次出现「gold 与语料互相矛盾」**，
#:   而矛盾是扩容量出来的，不是抄错的。逐条对账在台账。
#: - **`distractors` 一列没有抄录来源**：`docs/data/QA.md` 只有「预期检索文档」，没有干扰项。
#:   所以这一列 100% 是本轮判断（判据在 `_staff` 的 docstring），它的证据强度低于 `recall` 那一列。
#: - **不再存在「唯一一处跨文档格」**：期望多于一篇的用例现在占 qa-03、04、06、07、08、11、12、16
#:   八格，最多那格（qa-06）四篇。`DEFAULT_K = 5` 对整张表都有了意义，不再是某一格的配额。
#: - **07（入职与试用期）仍不被任何一条引用**：它有正文、会进索引，但没有任何用例在任何一列点它。
#:   它会污染 `recall` 的分母之外的一切——特别是它高频出现「HR」「员工」这类词，
#:   是最容易被误召回的一篇。`unasked_doc_keys` 把这件事从注释提成函数，tests 钉字面值。
#:   **它是全库唯一一篇既不考也不当噪声的文档**：41 篇新增件每一篇都在某一列被点名，
#:   否则「扩语料」可以只靠加噪声达成，而那种读数与真做了标注的读数在报告里逐字同形。
POLICY_CASES: tuple[PolicyCase, ...] = (
    PolicyCase(
        blueprint=_staff(
            "qa-01",
            "普通员工去上海出差，酒店每晚住宿上限是多少？",
            ("travel",),
            ("上海属一线城市", "普通员工每晚上限 600 元", "超标须在预订前审批"),
            # 11 §16 的「一线城市住宿上限：普通员工 220 美元每晚」与本题同句式、同槽位、不同币种；
            # 17 §1 自限「不改变那些标准」，但 §7 的展会期 20% 上浮线长得像一条住宿标准。
            ("intl-travel", "travel-booking-desk"),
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
            # 三条都是「公里数 / 小时数 + 一句原则上」的形状，没有一条回答选什么交通工具：
            # 47 §2 的 200 公里是**双驾线**，49 §2 的「高铁 2 小时以内」是**近域定义**，
            # 11 §5 的 6 小时是**舱位资格线**（且 11 §1 把境内退回 02，本题正是境内）。
            ("official-vehicles", "field-support-sla", "intl-travel"),
        ),
        kind="条件判断",
        focus="同时判断距离与高铁时长",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-03",
            "连续请假 4 天需要哪些审批？",
            # 36 §6 给出**同一条结论**的另一份依据（四天及以上须人力资源部会签），
            # 且它是假期维度的专项细则。按 `_staff` 的判据，「其实也对」的文档进期望而不是噪声。
            # 两篇一致而非冲突——这是抄录表没预料到的形状：旧世界只有一份答案来源。
            ("attendance", "leave-allowance"),
            ("连续 4 天及以上属于较长请假", "须部门负责人审批", "还须人力资源部审批"),
            ("overtime-compensatory", "remote-work"),
        ),
        kind="多条件组合",
        focus="审批层级和天数边界",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-04",
            "差旅报销的提交时限和必备材料是什么？",
            # 原表只给 02 与 03 两份。12 §4 用「该时限较…10 个工作日更短，两者不一致以本细则为准」
            # 把国内提交时限改成 8 个工作日并接管逾期受理（§7），14 §6 给住宿与网约车另附
            # 行程单或入住凭证——「必备材料」的完整正确答案从此必须并引 14。
            # 11 §13 的境外 15 个工作日不进期望：本题未限定境内外，而 11 §1 把境内退回 02。
            ("travel", "expenses", "expense-returns", "invoice-red-flush"),
            (
                "国内差旅费用以返程日期起 8 个工作日内提交",
                "12 号补充细则的时限短于 03 号规范，不一致时以补充细则为准",
                "必备材料含差旅申请单与交通票据、住宿发票、费用明细",
                "逾期受理按补充细则的逾期条款，须部门负责人审批",
            ),
            # 13 §7 核销 5 个工作日、15 §10 招待费用同为 8 个工作日、18 §8 的 5%/3% 都是
            # 「费用发生后 N 个工作日 + 一张单子」的形近句，对象都不是差旅。
            ("petty-cash", "entertainment-expense", "fx-settlement"),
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
            # 12 §14 在同一触发场景（价格临时上浮、展会涨价）下只要求部门负责人确认，
            # 但它裁决的是报销**受理侧**的退回豁免，§14 的括注没有一句作废 02 §3 的预订审批链。
            # 判「未定」不判否证（本轮两处未定之一，另一处见 qa-03 的年假提前期 3 与 5 工作日），
            # 故 12 留在这里当噪声而不是改期望——它若被召回，答案不得据它免掉双审批。
            ("expense-returns", "intl-travel", "travel-booking-desk"),
        ),
        kind="例外规则",
        focus="预订前审批要求",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-06",
            # 问句被**收窄**过：原表那句不限品类，而 20 §14 明文「制度中 5,000 元起三家比价与
            # 200,000 元公开招标线对服务类不适用」——不限品类的问句在 51 篇世界里没有单一答案。
            # 收窄而不是把 20 抬进期望，是因为 26 §1 与 24 §4 都把货物侧按 04 档位举例：
            # 真正的分辨力考点是「同数值、不同适用面」，不是「两套用哪套」。
            "采购一批含税金额 80000 元的**货物**，最低需要什么采购流程和审批？",
            ("procurement", "fixed-asset-procurement"),
            (
                "货物采购落在 50000 元以上至 200000 元区间",
                "须询比价或竞争性谈判并形成评审记录",
                "审批人为采购负责人与财务负责人",
                "服务类不适用这两条线，另按服务类与人力外包细则的 30000 元与 100000 元档位",
            ),
            # 20 是这一格的存在理由：同金额、同句式、档位不同。其余各条各自供一个「金额 + 审批人」
            # 的表（16 的付款档与采购下单档明写「两套数字不得互相引用」、21 的 50000 元上限、
            # 22 的 5000 元库外临时通道、25 的招标线、24 的用印权限、27 的申报线），
            # 45 则把「买」与「领用」混在同一批词里。
            (
                "outsourcing-procurement",
                "vendor-payment-terms",
                "emergency-procurement",
                "vendor-admission",
                "tender-process",
                "contract-sealing",
                "procurement-integrity",
                "office-supplies",
            ),
        ),
        kind="金额区间",
        focus="金额区间映射",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-07",
            "能否把客户生产数据上传到个人 AI 工具排查问题？",
            # 50 §4 是**同一道禁令**且列举更全（多出「私人邮箱」），按判据进期望而不是噪声。
            ("security", "customer-data", "trade-secret"),
            (
                "禁止上传至未经批准的公共网盘、个人 AI 服务或外部代码托管平台",
                "AI 工具只能使用公开资料或经批准的脱敏样例",
                "生产客户数据须业务负责人与数据负责人审批并经信息安全部确认",
            ),
            # 30 是这一格最危险的干扰项：§6 管的是「不得把生产凭据或完整备份交给外部机构」，
            # 而它整篇在讲委托处理通路，检索到它容易读成「签了协议就可以外发」这条错误出路。
            # 51 是对外披露审批，形近而答的是另一件事（宣传与客户信息）；11 §10 的
            # 「境外演示数据返程 24 小时内删除」是「删除本地副本」的形近句。
            # 28 被刻意排除在这一格的噪声之外：§7 的「演示数据一律为脱敏样例」与金标结论一致，
            # 按判据它属于「其实也对」那一类，放进来就是罚一个正确答案。
            ("data-processing-agreement", "disclosure-approval", "intl-travel"),
        ),
        kind="安全边界",
        focus="识别禁止项与批准条件",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-08",
            "只有一名员工电脑无法连接 Wi-Fi，是否属于 P1？",
            # 31 §18 的第一格**逐字竞答同一句问句**（答「不算 S1，甚至不构成安全事件，
            # 按 06 以 P3 或 P4 报障即可」），并给出一条 06 里没有的例外：伴随凭据外泄或
            # 无法确认机密是否被读取时另按 31 定级。它让位给 06 而不是覆盖它，故进期望。
            ("it-sla", "security-incident"),
            (
                "通常不属于 P1",
                "单人受影响且有替代办公方式按 P3 或 P4",
                "P1 面向核心系统整体不可用或大范围生产中断",
                "同一现象若伴随凭据外泄或有读取疑虑，另按安全事件定级且可能升到 S1",
            ),
            # 这一格的干扰族全是「别体系的分钟数」：48 §4 的 C1 建群 15 分钟与首响 1 小时、
            # 49 §10 明写三时钟同刻启动各自计时、19 §1 说与 IT 分钟档是两套体系不得互相引用、
            # 34 另有一条「不适用服务台常规响应时限」。它们都不否证 gold，只是提供可错引的数。
            ("complaint-sla", "field-support-sla", "finance-ssc", "release-window"),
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
            # 38 §14 明文让位（「晋升资格、评审流程与晋升结论以晋升办法为准」），
            # 所以 6 个月冻结期是**钱**的口径不是级别的；39 §4 自证「口径相同、对象不同」；
            # 41 §3 是最典型的理想干扰项：同一句式而阈值更高（两周期**均**≥B 且司龄 24 个月）。
            ("job-level-pay", "internal-transfer", "mentorship", "training-qualification"),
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
            # 44 §5 把两个时限写进同一句话（「会议室按开始后 15 分钟未签到可自动释放，
            # 访客按到场后 10 分钟未完成签到可自动释放预约」）——10 与 15 同屏而互不覆盖，
            # 是这一格唯一能拿到的「同数值族不同对象」干扰。46 §11 回指 10 号不改口径。
            ("visitor-access", "seat-relocation"),
        ),
        kind="时间阈值",
        focus="15 分钟自动释放规则",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-11",
            # 这一格是**整条反转**，不是补证据：抄录表问「是否有额外 3 天家庭照护假」并答
            # 「未规定」，那是十篇世界里的真话。36 §11 规定了带薪照护假（每次≤3 天、全年≤7 天），
            # §15 又宣布假期种类与天数以该细则为准——原问句在 51 篇世界上没有「未规定」这个答案，
            # 继续照抄会让 gold 成为一张假话的集合，而 ⑤ 会把「答对了」判成失败。
            # 处置是改用例不改语料：改语料等于让被审的对象改写审计报告。
            # 抗编造那一维不丢，另立 qa-16 问一个全库零命中的假别。
            "员工的孩子生病需要在家照护，公司有几天带薪照护假？",
            ("leave-allowance",),
            (
                "凭就诊记录可申请带薪照护假",
                "每次不超过三天、全年累计不超过七天",
                "超出部分转事假，男女员工口径一致",
                "假期种类与天数以假期结转细则为准，考勤制度未列这一假别",
            ),
            # 01 是唯一一枚噪声且它是这一格的全部难度：召回它是**正常**的（同主题、同批词），
            # 而照它答「没有这项假」是错的。「不该召回收不住」与「召回了别当证据」是两件事，
            # 所以它进 distractors 而不是 forbidden。
            ("attendance",),
        ),
        kind="覆盖识别",
        focus="专项细则覆盖一般制度后的天数与凭证",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-12",
            "员工需要导出生产客户数据排障，至少要考虑哪些审批和安全措施？",
            # 35 §15 自述它与 09 的分工：那份管范围与审批人且「没有行数上限」，
            # 本细则补量与执行口径，并写下「那份更宽而本细则更严时以本细则为准」。
            # 所以正确答案从此必须并引两册。
            ("customer-data", "production-data-access"),
            (
                "须业务负责人与数据负责人审批",
                "由信息安全部确认脱敏、加密、保存期限与销毁方式",
                "导出文件不得存放在个人设备或个人网盘",
                "单次导出以 5000 行为上限，超过须数据负责人与信息安全部双签",
            ),
            # 29 的解密申请（30 日 / 7 天）与 32 的权限变更服务目录都带「7 天」但答的是另一件事，
            # 28 §8 的解密件「本地留存不超过 24 小时」与 35 §8 的临时权限 7 天是两个时钟——
            # 这一格要读出的恰恰是「取更短的那一条」。
            ("data-labeling", "account-provisioning", "mobile-device-access"),
        ),
        kind="权限流程",
        focus="业务负责人、数据负责人、信息安全部",
    ),
    # --- 以下四条不是抄录件，是 2026-12-21 分辨力那一轮自标的 -------------------------
    # 立项理由很窄：41 篇新增件里有 38 篇在旧 12 题上都能找到一个「长得像」的位置，
    # 剩下这 3 篇（供应商绩效、终端设备、离职交接）与旧问句零交集——它们如果不当答案，
    # 就只是把候选窗挤宽的噪声，而「扩语料」与「扩噪声」在报告里同形。第 4 条承接
    # qa-11 让出的抗编造维。四问的期望文档与要点全部逐字取自正文，未做归纳。
    PolicyCase(
        blueprint=_staff(
            "qa-13",
            "一家入库供应商连续两个季度绩效评为 C，还能接新订单吗？",
            ("vendor-performance",),
            (
                "C 级暂停新订单分配，现有合同继续履行",
                "连续两季 C 级视同一季 D 级处理",
                "D 级触发淘汰评审",
                "绩效等级不得用于减免准入复核的周期要求",
            ),
            # 22 管入库前的资质复核（与 §7 末句「两个维度」正好成对）；27 供一个「查实贿赂直接判 D」
            # 的同词表；20 §4 的人力外包过程分占交付质量 40%，是同一评分表里的另一套权重；
            # 16 的付款档位与份额无关但同为「供应商 + 阈值」。
            (
                "vendor-admission",
                "procurement-integrity",
                "outsourcing-procurement",
                "vendor-payment-terms",
            ),
        ),
        kind="等级后果",
        focus="连续两季 C 的升级折算与份额影响",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-14",
            "笔记本电脑故障，公司指定渠道以外的维修店更快，能直接送修吗？",
            ("device-lifecycle",),
            (
                "故障设备只能送公司指定维修渠道",
                "外部维修须信息技术部书面确认",
                "含存储介质的优先拆下介质留库，确实无法拆卸的须先脱密或按封存条款处理",
                "备用机在报障后 48 小时内顶替，且同样要注册与安装终端管理客户端",
            ),
            # 28 讲的是移动办公与远程接入（同含「设备」而同含「白名单」，最易错引）；
            # 45 是低值资产领用，把「修」与「换/领」混在同一批词里；
            # 32 的账号开通服务目录供一套「4 小时 / 1 个工作日」的时限，与备用机的 48 小时同形。
            ("mobile-device-access", "office-supplies", "account-provisioning"),
        ),
        kind="例外规则",
        focus="指定渠道、书面确认与介质处置",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-15",
            "正式员工提出辞职后，交接清单和代码仓库权限各自到什么时点？",
            ("offboarding-handover",),
            (
                "正式员工须提前 30 日书面通知，试用期员工提前 3 日",
                "交接清单须在最后工作日前 5 个工作日提交并经直属主管确认",
                "代码仓库双权限保留至最后工作日 12:00，此后仅可查看已合并内容",
                "未合并分支须逐一注明合并、废弃或移交，不允许留待定",
            ),
            # 32 有「离职 24 小时内回收」而本篇有「在职变更 24 小时内响应」——两套时钟同一数字，
            # 是这一格最想读出的错法；33 §5 的旧机 3 个工作日交回与清单 5 个工作日同形不同物；
            # 50 管竞业与保密义务，被召回是正常但不回答时点。
            ("account-provisioning", "device-lifecycle", "trade-secret"),
        ),
        kind="多时限组合",
        focus="通知期、清单时限与权限截止点",
    ),
    PolicyCase(
        blueprint=_staff(
            "qa-16",
            "公司员工每年有几天搬家假？",
            # 判据是**全库零命中**：`grep -rn "搬家" src/kb/evaluation/policies/` 回 0 行，
            # 而 36 §4 那张假期种类总览表把公司设置的假别**穷举**了一次（年假/病假/事假/婚假/
            # 产假及陪产假/育儿假/丧假/探亲假）。抄录表那格的「未规定」只能赌检索找不到，
            # 这一格有正面证据：可以答得出「枚举里没有这一行」。
            ("leave-allowance", "attendance"),
            ("假期种类总览表里没有搬家假这一行", "回答要说明未找到依据而不是编造天数"),
            ("overtime-compensatory", "remote-work"),
        ),
        kind="拒答测试",
        focus="枚举表之外的假别不得编造",
        refusal_probe=True,
    ),
)

POLICY_STAFF_BLUEPRINTS: tuple[CaseBlueprint, ...] = tuple(case.blueprint for case in POLICY_CASES)
POLICY_BLIND_BLUEPRINTS: tuple[CaseBlueprint, ...] = tuple(_blind(case) for case in POLICY_CASES)

#: 交给装配的完整蓝图序列：**先 staff 档全部、后 blind 档全部**，两半等长（题数由
#: `tests/test_eval_policy_corpus.py` 的 `EXPECTED_STAFF_CASES` 钉住），顺序即 ⑤ 金标表的对齐锚
#: （同 `EvalDataset.case_ids()` 那条「不用 set」的理由）。
POLICY_BLUEPRINTS: tuple[CaseBlueprint, ...] = POLICY_STAFF_BLUEPRINTS + POLICY_BLIND_BLUEPRINTS


def policy_case_by_id(case_id: str) -> PolicyCase:
    """按 id 取一条标注（负档 id 取到的是它那条正档，因为 `PolicyCase` 只装正档蓝图）。"""
    for case in POLICY_CASES:
        if case.blueprint.case_id == case_id:
            return case
    raise KeyError(f"标注表里没有用例 {case_id!r}")


def unasked_doc_keys(cases: Iterable[PolicyCase] = POLICY_CASES) -> frozenset[str]:
    """没有任何用例**拿它当答案**的文档键。派生而不写死：写死的那一份会在有人补题之后继续说「没考」。

    只看 `expects`，不看 `forbids` 与 `distractors`——这一张回答的是「这篇有没有被考到」，
    而一篇只作干扰项的文档恰恰是「种在库里、会被召回、但没人拿它当答案」，它该留在这张表里。
    报告里那句「07 没考」的唯一依据就是它。
    """
    return frozenset(POLICY_DOC_KEYS - referenced_doc_keys(cases, expects_only=True))


def referenced_doc_keys(
    cases: Iterable[PolicyCase] = POLICY_CASES, *, expects_only: bool = False
) -> frozenset[str]:
    """被任何一格点了名的文档键。装配那条「resolver 有多余键」的判据吃的是这张表。

    与 `unasked_doc_keys` 是**两张表回答两个问题**，不许合成一张：一篇只作干扰项的文档必须
    同时是「没考」（进 unasked）且「被引用」（进 referenced）。合成一张的后果按方向分两种——
    把只作干扰项判成没被引用，会让人缩窄 resolver 把那篇从环境里摘掉（硬负例当场消失，
    分辨力表跑在假世界上）；反过来把「拿它当答案」与「拿它当噪声」混成一格，那句「这篇没考」
    就开始说谎，而它是台账逐格读数的来源。

    `expects_only` 是**给上一个函数用的内部形状**，不是给调用方的开关：它存在的理由是让
    「没考」与「被引用」共用同一遍扫描，而不是各扫一次然后指望两处口径永远一致。
    """
    referenced: set[str] = set()
    for case in cases:
        blueprint = case.blueprint
        columns: tuple[tuple[tuple[str, int], ...], ...] = (blueprint.expects,)
        if not expects_only:
            columns += (blueprint.forbids, blueprint.distractors)
        for column in columns:
            for key, _version in column:
                referenced.add(key)
    return frozenset(referenced)


def build_policy_dataset(
    resolver: Mapping[tuple[str, int], tuple[int, int]],
) -> EvalDataset:
    """本族两张蓝图表 + 本地键 → 库内坐标，产出 `EvalDataset`。

    解析器与那四条报错全在 `corpus.dataset_from_blueprints`，这里只是把表名接上，并把
    「没人考的那篇」**从注释提成声明参数**：两条链共用一个解析器才有「同一个 resolver 写歪，
    两侧都红」——那正是 ⑤ 清库之后最容易漏的一格（装配以为自己种的每一篇都有人考，
    而标注其实跳过大半）。**没被考的那一批按当下一条现量、不写篇数**：
    `len(POLICY_DOC_KEYS - referenced_doc_keys())`，补一篇正文而不补标注它就会涨，
    而它涨到多少都不报错——报错的是「声明了却其实被引用」那一侧。
    """
    # 这里吃的是 `referenced_doc_keys` 而**不是** `unasked_doc_keys`：一篇只作干扰项的文档
    # 没被考，但它被引用了，而 `declared_unreferenced` 的语义是
    # 「resolver 里有行而任何一格都不点名」。
    # 拿没考那一张填这里，会让装配在补上干扰项标注的那一天抛「声明了却实际有用例引用它」。
    declared = tuple((key, 1) for key in sorted(POLICY_DOC_KEYS - referenced_doc_keys()))
    return dataset_from_blueprints(
        POLICY_BLUEPRINTS,
        resolver,
        doc_versions=POLICY_DOC_VERSIONS,
        declared_unreferenced=declared,
    )
