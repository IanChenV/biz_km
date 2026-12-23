"""真嵌入 + 真语料的检索基线探针：**手工跑**，一次烧几十次 embedding 调用。

路线图上「阶段 1 任务 1」要的那组数字今天不存在，原因不是缺算子（`evaluation/metrics.py`
四个指标已实现、`tests/test_eval_golden.py` 已在钉它们），而是**唯一的评测通路用的是
`StubEmbedder`**——它的向量全部共线，dense 路与问句内容无关，于是那张表里的 recall 恒 1.0、
`dense_hits` 只反映「该身份可见的行数」。换掉 embedder 是把这套尺子接到真语义空间上的动作，
而它必须与金标闸**并存**：金标的价值正是确定性、可离线、炸了就是回归；本探针的价值是
「线上那套语义空间实际召得回什么」。两条链共用同一批算子与同一份期望集粒度。

六条会写错的口径：

1. **一次只换掉一个变量**。默认档下本探针与金标闸的差只有两处：embedder 换成 `BailianEmbedder`、
   语料换成 `evaluation/policies/` 那批政策文档（现量 51 篇：最初 10 篇抄自外部，其余 41 篇是
   2026-12-21 分辨力那一轮自写的——「真」在这里只读作「外部执笔」那一半）。
   数据库仍是 SQLite、索引仍是 Milvus Lite、四个算法常数仍留模块默认、`profile` 仍传 `None`。
   多换一样，「基线低」就有第二种解释，而那正是这一格最不该产出的东西。真 MySQL / 真 RustFS /
   真 Milvus standalone 那一档**不在这里**（整链的前置是另一族，见 `rules/evaluation.md`）。

   **今天有四处是可以动的，每一处都必须在报告里自报**：候选窗（`--candidate-width`）、
   消融列（`--ablate`）、重排器（`--reranker`）、语料（`docs=`）。
   **第五处是 2026-12-23 为 A/B 加的 `--embedding-model`**，它比前四条重：前四条换的是
   「走完几段 / 用什么走 / 测哪批文档」，这一条换的是**向量空间本身**，所以它只能进
   `Settings` 那一份 overrides（写侧 spec、读侧钉选、报告头三处各自跟着动），不许就地改
   已有 Settings——那种写法会让三处里只有一处跟着动，症状是每条用例 recall 恒 0 而不是报错。
   前两条不是「放宽」——
   收窄窗口正是这一轮的**目的**（分辨力前置），而消融是「同一条链跑四段」而不是换一条链，
   它换的是**走完几段**而不是**用什么走**。第三条是本轮最贵的一格：默认恒等替身，
   而恒等替身下「加不加那一列」在数据上等价，所以报告头**必须**印出当时挂着的东西叫什么
   （`WorldFacts.reranker` 因此是必填）；第四条留给离线用例喂自造语料。
   凡是动过这些的档，都要求它由 `dataclasses.replace(from_settings(settings), …)` 派生而不是
   裸构造（裸的会把集合名与语义空间钉选一起换成默认值，症状是「每条用例都跑挂」而不是
   「你换了集合」），且报告头要印出那一轮实际用掉的值——判定吃的那个数与那几十次 RPC
   发的必须是同一个。
2. **世界是一次性的，不碰任何既有库与既有集合**。SQLite 与 Lite 文件都落在临时目录里，
   探针因此永远碰不到 `./data/milvus_kb.db`；只有 `MILVUS_URI` 非空（真服务端）时才复用后端，
   且那时**必须**显式给一个集合名，并且那个集合**必须是空的**，否则拒绝启动（退 2）。
   理由是静默的：往别人用过的集合里灌同一批 `chunk_id`，检索会召回到上一轮残留的行，
   读数看着完全正常，而没人会再去看集合名。`--collection` 同时注入 Settings，所以
   `RetrievalConfig.from_settings` 与真正建出来的集合不会是两个字。
   **换模型那一档把这道闸从「顺便挡一下」升成唯一保障**（2026-12-23 现量）：
   `qwen3.7-text-embedding` 与 `text-embedding-v4` **都交回 1024 维**，所以「两枚模型维度不同、
   会在 `ensure_collection` 撞车」那个前提不成立——混灌在 schema 上毫无阻力，且第 1 条那句
   「拿两个向量空间做点积」的读数看着完全正常。隔离只剩集合名 + 「非空即退 2」这一处
   （Lite 那一路另有「一次性临时文件」那层，两种机制不同，别互为见证）。
3. **凭据只从进程环境读，且不读 `.env`**（`Settings(_env_file=None)`，与 `probe_embeddings.py`
   同一口径）。报告里只有坐标、计数、指标、指纹——没有正文、没有上游原文、没有 key。
   逐用例的失败只记 `type(exc).__name__` 与 `FailureKind`：`str(exc)` 在 SDK 客户端 repr 里
   可能带 key，而这份报告是要贴进台账的。代价是偶尔得再跑一发才看清原文，这是刻意的那一侧。
4. **档位有三档，而语料侧身份只有两个**。报告吃 `staff / partial / blind`（权限序），
   提问者的 asker 键是 `staff / clerk / outsider`。中间那一档**不是** `asks_as`：
   `partial` 问的是**同一批题**，只换一个权限更窄的人，所以语料侧不需要多一类标注
   （`CORPUS_IDENTITIES` 一字未动，那是与 P5 金标共享的闭集）。
   2026-12-21 之前这里只有两档，卡点在**种世界那一侧**而不是标注那一侧：当时 `seed_world`
   给每一篇文档同一个 `owner_dept_id`，于是任何两个部门的成员可见集完全相同
   ——正文里写了不同适用范围也没用。现在按主体组分派归口部门（core / finance / legal），
   第三档只挂 core，于是它的隐身是**世界的属性**（`SeededWorld.pair_groups`），
   标注里没有第二份真值源。
   `_identity_tiers()` 仍在语料侧冒出第三个 `asks_as` 时**当场抛**而不是把它塞进某一档——
   那一抛管的是「有人往标注里加了第四档」，与上面那句「第三档不进语料侧」是同一件事的两面。
   沿革记在 `policy_corpus.py` 的 `BLIND_SUFFIX` 与 `docs/progress/p8-round1.md` 的格 4。
5. **降级码逐格记账，不并进 `error`**。`retrieve_by_text` 交回的 `DegradedReason` 说的是
   「这一格换了一把尺子」，与「这一格压根没跑」是两个动作；两者在报告里也各成一截尾巴。
6. **消融四列共用同一次 embedding，且末列就是主表那一格**。`--ablate` 时每条 staff 用例走
   `build_text_query` 一次 + `retrieve_staged` 四次，所以四列之间只差「走完几段链路」——
   各列自己 embed 一遍就会让「向量的抖动」混进列间差，而那正是这张表要说的那句话。
   末列（`reranked`）**复用**为主表读数而不是再跑一次：跑两次就有两个数，而报告只有一张主表，
   读者无法知道它来自哪一次。blind 档不进消融表——它期望集为空，进均值只会把四列一起抹平。
   检索侧走的是**生产的同一个函数体**（`retrieve` 就是 `stage=reranked` 的那次调用），
   所以「消融量的是线上那条链」是结构事实，不是注释。
   消融表下面那三条名次位移腿（`dense→fused` / `sparse→fused` / `fused→reranked`）**吃同一批
   列读数**，不另跑一次检索也不在这里重算指标——算两遍就有对不上的一天。恒等替身档下第三条腿
   逐字为零是**算术必然**，那条判定支（`judge` 的位移两支）把它钉成闸而非附注。

`print` 在 `tools/` 是允许的（CLI 脚本，不是可测内核）。脚本**只写自己那笔临时文件**，
默认退出即删（`--keep-scratch` 留着查），不改配置、不写文档。
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType, TracebackType
from typing import Any, BinaryIO

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from ..core.config import Settings
from ..db.base import Base
from ..db.models import (
    Chunk,
    Department,
    DepartmentMembership,
    Document,
    DocumentVersion,
    KnowledgeBase,
    Tenant,
    User,
)
from ..db.models.enums import AclLevel
from ..evaluation import EvalCase, EvalDataset
from ..evaluation.policy_corpus import (
    GROUP_CORE,
    GROUP_FINANCE,
    GROUP_LEGAL,
    PARTIAL_VISIBLE_GROUPS,
    POLICY_BLIND_BLUEPRINTS,
    POLICY_BLUEPRINTS,
    POLICY_DOC_VERSIONS,
    POLICY_STAFF_BLUEPRINTS,
    PolicyDoc,
    build_policy_dataset,
    corpus_fingerprint,
    dept_group_of,
    load_policy_docs,
)
from ..llm.embeddings import BailianEmbedder
from ..llm.rerank import BailianReranker, RerankHit
from ..llm.wiring import (
    default_profile_from_settings,
    embedding_retry_policy_from_settings,
    embedding_spec_from_settings,
    read_retry_policy_from_settings,
    rerank_base_url_from_settings,
    rerank_spec_from_profile,
)
from ..services.acl import materialize_document_acl
from ..services.chunking import ChunkConfig, chunk_document
from ..services.indexing import (
    ChunkWriteTarget,
    VectorWriteTarget,
    vectorize_version,
    write_chunks,
)
from ..services.parsing import ParseLimits, digest_document, parse_document
from ..services.retrieval import retrieve_by_text
from ..services.retrieval.ask import build_text_query
from ..services.retrieval.config import RetrievalConfig
from ..services.retrieval.pipeline import STAGES, retrieve_staged
from ..services.retrieval.principals import principals_for_user
from ..services.storage import ObjectNotFoundError, ensure_bucket, load_ir, store_ir
from ..vectorstore import client as vc
from .retrieval_baseline_read import (
    ABLATION_STAGES,
    RERANKER_IDENTITY,
    STAGE_RERANKED,
    TIER_BLIND,
    TIER_PARTIAL,
    TIER_STAFF,
    AblationReading,
    CaseReading,
    Verdict,
    WorldFacts,
    ablation_reading,
    exit_code_for,
    judge,
    movement_readings,
    report_lines,
)

__all__ = ["main", "run_probe"]

#: 必须显式加这个旗标。缺它就直接退 2，一个上游调用都不发。
CONFIRM_FLAG = "--run"

#: 后端标签进报告头。两档的数**不许互抄**：Lite 的 BM25 IDF 只在 segment 内统计，
#: 服务端不是（`CLAUDE.md` 已记），所以同一份语料在两侧可以给出不同的分。
BACKEND_LITE = "milvus-lite"
BACKEND_SERVER = "milvus-server"

#: 一次性目录的前缀；`--keep-scratch` 时人要去这个前缀下找。目录里的两个文件名也是常量，
#: 因为 `run_probe` 与 `_prepare` 分别在两处拼它们——写歪一处就是「报告说种了，其实库是空的」。
SCRATCH_PREFIX = "kb-retrieval-baseline-"
SQLITE_FILE = "baseline.db"
LITE_FILE = "milvus.db"

#: 报告时间戳的格式。**带时区**：这批数要贴进台账并与别的轮次比，无时区的「今天 10:30」
#: 在跨机对照时是废的。时钟取 UTC 而不是本地，理由同一条。
STAMP_FORMAT = "%Y-%m-%d %H:%M:%S UTC"

#: 世界内的固定坐标。一次性库里 `slug` 叫什么都不影响判定，但写成常量而不是拼墙上时间，
#: 是为了让「同一份语料两次种出形状相同的世界」这件事可读、可比。
TENANT_SLUG = "baseline"
TENANT_NAME = "基线"
KB_SLUG = "policy"
KB_NAME = "政策语料"
OWNER_USERNAME = "owner-baseline"
#: 每个身份一个提问者；用户名由身份名拼出来（`staff` → `asker-staff`）。
ASKER_PREFIX = "asker-"
#: 平铺部门的名字。写成常量而不是拼身份名：`department.name` 会进主体串的显示，
#: 拼出来的那个会在换身份名时跟着变，而这不是任何人想要的不稳定性。
#:
#: **第三档落地时这里从两名变成四名**（2026-12-21 格 5）：原来的 `policy-eligible` 一名
#: 装不下「部分有权」——一个部门要么整片看得见要么整片看不见，于是有权与部分有权
#: 在同一名下必然同形。现在的形状是**按主体组建部门**（core / finance / legal 三枚平铺），
#: 有权 asker 用 `department_membership` 兼挂三枚（看得全），第三档 asker 只挂 core（看得窄），
#: 无权 asker 独处在 `policy-outside`（什么都看不见）。
#: 不用部门树做这件事的理由是**方向**：`principals._department_ids` 只向上取祖先，
#: 所以「父部门看子部门文档」在这套展开里不成立——要收权得靠成员关系而不是层级。
DEPT_BLIND = "policy-outside"

#: 只有这两类失败说明「上游对这个请求形状说了不行」（承 `probe_embeddings.py` 第 2 条）。
#: 其余异常同样记账，但前缀不同——把 401 写成「被拒」会让人去改请求形状而不是改凭据。
_REJECTING_KINDS: frozenset[str] = frozenset({"bad_request", "context_too_long"})

#: 沿 `__cause__` / `__context__` 找状态码的层数上限。与 `llm/classify` 同一取舍：
#: 防异常环，且不假装无限。
_MAX_CAUSE_DEPTH = 5


class ProbePrerequisiteError(RuntimeError):
    """前置不齐（旗标、配置、凭据、语料、后端、集合非空、旗标互相矛盾）。一律退 **2**。"""


#: 名单漂移的当场闸。读数层刻意只放字符串（它不许连着向量层，见 `retrieval_baseline_read`
#: 那枚常量的注释），代价就是两处名单可能分叉——而分叉的形状不是报错，是**少一列**：
#: `judge` 会把它判成「消融表与四列名单不符」，读起来像语料或链路的问题。所以在这里 import 期
#: 对拍一次，**顺序也拍**（列序 = 链路序，反了就把「加这一段值不值」读成相反的那句话）。
#: 这一句住在类之后：写在 `__all__` 旁边会引用还没定义的它，那是 NameError 而不是守卫。
if tuple(stage.value for stage in STAGES) != ABLATION_STAGES:  # pragma: no cover - 结构守卫
    msg = f"消融名单与链路枚举不符：链路 {tuple(s.value for s in STAGES)}，读数层 {ABLATION_STAGES}"
    raise ProbePrerequisiteError(msg)


#: 重排器的两档。**默认恒等**：换真重排就是同时动第二个变量（口径 1），所以它必须是显式旗标，
#: 而不能是「探针里改成真的更合适」。
RERANKER_BAILIAN = "bailian"
RERANKER_CHOICES: tuple[str, ...] = (RERANKER_IDENTITY, RERANKER_BAILIAN)


#: 第三档的 asker 键名。**它不是语料侧的 `asks_as`**——第三档问的是同一道题，
#: 只是换一个「权限更窄的人」问。把它塞进 `CORPUS_IDENTITIES` 会同时改到 P5 那四篇的
#: 词汇表（那是一张共享闭集），而语料侧根本没有多出一类标注。
PARTIAL_IDENTITY = "clerk"
#: 第三档读数行的 id 后缀。必须与 staff 行的 id **不同**：`judge` 的正对照按 case_id 建索引，
#: 两档同名会让「谁是谁的对照」变成字典后写覆盖先写。
PARTIAL_SUFFIX = "-partial"

#: 主体组 → 部门名。三枚组名来自 `policy_corpus`（那是正文归口的分派结果，语料侧已钉），
#: 部门名住在这里（那是种世界那一侧的坐标，不该渗进纯函数层）。
DEPT_BY_GROUP: Mapping[str, str] = MappingProxyType(
    {
        GROUP_CORE: "policy-core",
        GROUP_FINANCE: "policy-finance",
        GROUP_LEGAL: "policy-legal",
    }
)

#: 第三档**看得见**的主体组，从语料侧那张表读，不在探针里另抄一份（两个真值源会漂移，
#: 而漂移的症状是「报告说隐了身，实际隐的是别的组」）。
_PARTIAL_VISIBLE: frozenset[str] = frozenset(PARTIAL_VISIBLE_GROUPS)


@dataclass(frozen=True, slots=True)
class SeededWorld:
    """种完之后的世界坐标。

    `resolver` 与 `pair_labels` 是「标注里的 `(文档键, 版本号)`」与「库内
    `(document_id, version_id)`」之间唯一的桥；`resolver` 解不出来的那一格，
    `build_policy_dataset` 会自己点名报错——本探针不重复那道检查。
    """

    tenant_id: int
    kb_id: int
    asker_ids: Mapping[str, int]
    resolver: Mapping[tuple[str, int], tuple[int, int]]
    pair_labels: Mapping[tuple[int, int], str]
    #: 版本对 → 主体组名（`core` / `finance` / `legal`）。第三档的隐身判据只读这张表：
    #: 「这道题的哪几格期望证据对它不可见」是**世界的属性**，不是问句的属性。
    #: 缺省空表 = 世界没登记归属，于是 `_common` 不切分，`judge` 会以
    #: 「没有任何一格标出隐身证据」判无结论——**空表不会悄悄交出一份看起来正常的第三档**。
    #: 位置在**最后**：前面几样都是必填，带默认值的字段排在中间会让整个构造签名错位。
    db_chunks: int
    indexed_rows: int
    pair_groups: Mapping[tuple[int, int], str] = MappingProxyType({})


@dataclass(slots=True)
class SeedOutcome:
    """一次种世界的结果。

    `notes` 非空即「上游或链路在种索引阶段说过不行」，整轮交不出基线。刻意**不**在这里区分
    「拒了」与「坏了」再交两个字段：两样都进 `WorldFacts.rejections`，前缀已写明是哪一步、
    哪一类，判定表只看「有没有」。分两格会逼 `judge` 为两种上游坏法写两条分支，
    而动作是同一个——重跑并读那一行前缀。
    """

    world: SeededWorld | None = None
    notes: list[str] = field(default_factory=list)


def build_context(**overrides: object) -> Settings:
    """探针的配置口径：进程环境变量优先，且**不读 `.env`**（第 3 条）。

    写成模块里随处可见的 `get_settings()` 会静默读 `.env`——于是「这批数对应哪把 key、
    打在哪个集合」重新变成猜的，而那正是台账要钉住的两件事。
    """
    values: dict[str, Any] = {"_env_file": None, **overrides}
    return Settings(**values)


def _identity_tiers() -> Mapping[str, str]:
    """语料侧身份 → 报告档位。**两张表各自只允许一个 `asks_as`**，否则当场抛。

    放宽成「多枚都算 staff」会让第三档静默并进第一档的均值里，而报告照旧只交四个数——
    那是本探针最贵的一种错（它交的是基线，不是 pass/fail）。
    """
    staff = {item.asks_as for item in POLICY_STAFF_BLUEPRINTS}
    blind = {item.asks_as for item in POLICY_BLIND_BLUEPRINTS}
    if len(staff) != 1 or len(blind) != 1:
        raise ProbePrerequisiteError(
            f"两档模型的前提被语料改动打破：staff 侧 {sorted(staff)}、blind 侧 {sorted(blind)}。"
            "补一档要先决定它的世界形状怎么造（见模块 docstring 第 4 条），不是在报告里多一行"
        )
    clash = staff & blind
    if clash:
        raise ProbePrerequisiteError(f"同一身份同时出现在有权与无权两张表里：{sorted(clash)}")
    table: dict[str, str] = {next(iter(staff)): TIER_STAFF, next(iter(blind)): TIER_BLIND}
    return MappingProxyType(table)


_IDENTITY_TIERS: Mapping[str, str] = _identity_tiers()

#: 语料侧两档 + 运行期第三档，合成** asker 键 → 报告档位**这一张表。
#: 第三档不在 `_IDENTITY_TIERS` 里，因为那一枚键不是 `asks_as`（见 `PARTIAL_IDENTITY` 的注释）；
#: 分两张表而不在 `_identity_tiers` 里塞进去，是为了让那张派生函数继续只证「语料没多写一档」。
_ASKER_TIERS: Mapping[str, str] = MappingProxyType(
    {**_IDENTITY_TIERS, PARTIAL_IDENTITY: TIER_PARTIAL}
)
if len(_ASKER_TIERS) != len(_IDENTITY_TIERS) + 1:  # pragma: no cover - 结构守卫
    msg = f"第三档的 asker 键 {PARTIAL_IDENTITY!r} 与语料侧身份撞名，两档会互相顶替"
    raise ProbePrerequisiteError(msg)

#: 语料侧有权档的那枚身份名（`asks_as="staff"` 那一枚）。第三档跑的是**同一批题**，
#: 所以要从这里取而不是硬编码字符串——把题面换成另一枚身份时，第三档跟着换，不会掉队。
_STAFF_ASKER: str = next(key for key, value in _IDENTITY_TIERS.items() if value == TIER_STAFF)

#: `case_id → asks_as`。从蓝图表派生，**不写死**：写死的那一份会在补题之后继续说「这一条没跑」。
#: 两张表的 case_id 互不相同（负档带 `-blind` 后缀），重了就下面这个字典静默丢一条，
#: 所以条数在这里对一次拍。
_IDENTITY_BY_CASE: Mapping[str, str] = MappingProxyType(
    {item.case_id: item.asks_as for item in POLICY_BLUEPRINTS}
)
if len(_IDENTITY_BY_CASE) != len(POLICY_BLUEPRINTS):
    msg = f"蓝图表里有重名 case_id：{len(POLICY_BLUEPRINTS)} 条折成 {len(_IDENTITY_BY_CASE)} 条"
    raise ProbePrerequisiteError(msg)


def tier_for(asks_as: str) -> str:
    """语料侧身份 → 报告档位。**未登记的身份当场抛**，不回落任何一档。

    回落会把「新加的那一档没进报告」读成「这一档没数据」，而实际是它压根没跑。
    """
    tier = _ASKER_TIERS.get(asks_as)
    if tier is None:
        known = "、".join(f"{key}→{value}" for key, value in sorted(_ASKER_TIERS.items()))
        raise ProbePrerequisiteError(
            f"身份 {asks_as!r} 不在探针登记的三档里（现量：{known}）——"
            "补一档要在登记处补，不是在报告里多一行"
        )
    return tier


def runners_for_case(case_id: str) -> tuple[str, ...]:
    """一道题由**谁**问。有权档的那 16 题跑两人（同事 + 第三档），负档那 16 题只跑局外人。

    第三档复用有权档的题面而不是新造一批题，是这一档全部意义的来源：同一道题、同一个
    期望集，只有可见范围变了，于是 `staff` 与 `partial` 两行的差**就是权限的价**。
    给第三档另配题，那张表读起来就又只剩「检索难不难」了。
    """
    identity = identity_for_case(case_id)
    if tier_for(identity) is TIER_STAFF:
        return (identity, PARTIAL_IDENTITY)
    return (identity,)


def identity_for_case(case_id: str) -> str:
    """用例 id → 语料侧身份。不在蓝图表里的 id **抛**，不默认 `staff`。"""
    asks_as = _IDENTITY_BY_CASE.get(case_id)
    if asks_as is None:
        raise ProbePrerequisiteError(f"用例 {case_id!r} 不在两张蓝图表里——数据集与标注分叉了")
    return asks_as


class _IdentityReranker:
    """恒等重排：只为让链路走通且**不产生降级码**。这是**默认档**。

    `reranker=None` 会让每次检索带 `rerank_unavailable`，那个码渗进读数，就把「重排坏了」
    读成基线特征。截断归检索层的 `rerank_visible`，所以这里不看 `query` 也不看 `top_n`。
    分数按名次递减：全 1.0 会让上层的同分次序变成「取决于实现」，而那是另一种不可复现。

    **挂着它时消融表不含重排收益**：恒等映射不改变次序，所以末列与融合列同数是算术必然，
    把它读成「重排没有收益」是本探针最贵的一种错。因此 `--reranker` 是一枚显式旗标，
    而报告头把当时挂着的东西印出来（`WorldFacts.reranker` 必填就为这一格）。
    """

    def rerank(
        self, *, query: str, documents: tuple[str, ...], top_n: int
    ) -> tuple[RerankHit, ...]:
        del query, top_n
        return tuple(
            RerankHit(index=index, score=1.0 - index / 100.0) for index in range(len(documents))
        )


class _MemoryResponse:
    """`ObjectResponse` 协议的最小内存实现（`read` / `close` / `release_conn` / `with`）。"""

    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def close(self) -> None:
        return None

    def release_conn(self) -> None:
        return None

    def __enter__(self) -> _MemoryResponse:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        exc_tb: TracebackType | None,
        /,
    ) -> bool | None:
        self.close()
        return None


class _MemoryStorage:
    """IR 桶的内存替身。

    **为什么不是真 RustFS**：这一格量的是「真向量在真语料上召得回什么」，对象存储只是
    IR 往返的容器，与指标无关；接真桶多一枚前置而不多一条证据。走的是**生产的网关函数**
    （`ensure_bucket` / `store_ir` / `load_ir`）而不是自拼读写，所以「分块吃回读出来的 IR」
    这条接缝仍然是真的——`parsing.node_lines` 那句「正文渲染只允许走 node_lines」在内存对象上
    永远成立，绕一圈摘要才验得到。方法名与参数名与 `ObjectStorage` 协议逐一对齐，
    否则 mypy 不认它是实现。
    """

    def __init__(self) -> None:
        self._objects: dict[tuple[str, str], bytes] = {}
        self._buckets: set[str] = set()

    def bucket_exists(self, bucket_name: str) -> bool:
        return bucket_name in self._buckets

    def make_bucket(self, bucket_name: str) -> None:
        self._buckets.add(bucket_name)

    def put_object(
        self,
        bucket_name: str,
        object_name: str,
        data: BinaryIO,
        length: int,
        content_type: str = "application/octet-stream",
    ) -> Any:
        del content_type
        payload = data.read()
        # 长度不符在写侧就拦：网关把 `length` 交给 SDK 做流控，替身少了这一查就等于允许
        # 「实际写了 100 字节却记 50」这种只在真 S3 上才暴露的形状错误
        if len(payload) != length:
            raise ValueError(f"put_object 长度不符：声明 {length} 字节，收到 {len(payload)} 字节")
        self._objects[(bucket_name, object_name)] = payload

    def get_object(self, bucket_name: str, object_name: str) -> _MemoryResponse:
        payload = self._objects.get((bucket_name, object_name))
        if payload is None:
            raise ObjectNotFoundError("对象不存在")
        return _MemoryResponse(payload)

    def remove_object(self, bucket_name: str, object_name: str) -> None:
        self._objects.pop((bucket_name, object_name), None)


def open_scratch_engine(url: str) -> Engine:
    """文件 SQLite + 开外键 + 建表。

    开 `foreign_keys` 是金标那侧的同一选择（差别是那边没开，见 `rules/evaluation.md`
    「两档的 FK 语义不是同一套」——这里开是因为本探针要**真删**吗？不是：本探针不删行。
    开它是因为 `write_chunks` 与 `materialize_document_acl` 的身份列必须真被数据库拦住，
    否则「坐标写歪」这一族会静默进表并在检索里变成查不到）。

    **必须文件库**而不是 `sqlite://`：内存库随连接关闭即销毁，种子那一段提交完就没了。
    顶层那批 `from ..db.models import ...` 已经把全部映射登记进 `Base.metadata`
    （现量 21 张表），所以这里不需要第二处 import 动作。
    """
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    return engine


def build_embedder(settings: Settings, *, transport: Any | None = None) -> BailianEmbedder:
    """真向量通路：与 worker 完全同一构造口径，注入缝只有传输层（`client=`）。

    `spec` 取 `embedding_spec_from_settings`——模型、维度、批大小、单次超时同源，
    于是「探针用的批口径」与「线上写的批口径」不会分叉。
    """
    return BailianEmbedder(
        api_key=settings.require_dashscope_key(),
        base_url=settings.dashscope_base_url,
        spec=embedding_spec_from_settings(settings),
        client=transport,
    )


def build_reranker(settings: Settings, kind: str) -> tuple[Any, str]:
    """（重排器, 报告里印的那个名字）。默认档是恒等替身，真重排要显式点名（口径 1）。

    返回**两样**而不是只返回重排器：`WorldFacts.reranker` 吃的是名字，而「名字」必须由装配点
    交出来——让调用方自己再读一遍 `settings.rerank_model` 就有两个真值来源，分叉的方向是
    「报告说跑了真重排，实际挂的是替身」。真重排那一档交的是**档位里的模型名**（`profile.
    rerank_model`）而不是厂商名：`bailian` 说的是通路，`qwen3-rerank` 说的才是那份次序是谁排的。

    构造形状与 `api/wiring.make_reranker` 逐字一致（`base_url` 走
    `rerank_base_url_from_settings` 而不是 `dashscope_base_url`，重试走读侧那条单次尝试），
    差别只在**这里没有 `Request`**：那个函数要 `request.app.state.settings`，而探针的配置
    来自 `Settings(_env_file=None)`。所以是「照装配点抄一遍参数表」，抄漏 `base_url` 那一格的
    下场与生产同一条——404 折成一次 `rerank_failed` 降级，答案照出、排序变差、报告照旧全绿。
    `api/wiring` 里另两枚（`make_chat` / `make_decision_client`）需要 `Request` 而探针直接构造
    上游客户端，是本仓既有的先例（`tools/probe_first_token.py` import 上层）。

    注入缝只有「monkeypatch 本模块的 `BailianReranker`」这一条：`transport=` 是 embeddings
    那一条通路的替身，把它复用给重排会让一次注入同时换掉两条链，而本探针一次只许动一个变量。
    """
    if kind == RERANKER_IDENTITY:
        return _IdentityReranker(), RERANKER_IDENTITY
    if kind != RERANKER_BAILIAN:
        raise ProbePrerequisiteError(
            f"未知的重排器档 {kind!r}（可选：{'、'.join(RERANKER_CHOICES)}）——"
            "加一档要先决定它进报告头的那行字写什么，不是在 CLI 多一个 choice"
        )
    profile = default_profile_from_settings(settings)
    spec = rerank_spec_from_profile(profile, settings)
    try:
        reranker = BailianReranker(
            api_key=settings.require_dashscope_key(),
            base_url=rerank_base_url_from_settings(settings),
            spec=spec,
            retry=read_retry_policy_from_settings(settings),
        )
    except Exception as exc:  # 装不出来是运维配错，退 2 而不是让每条用例各挂一次
        raise ProbePrerequisiteError(f"重排器装不出来：{failure_note(exc)}") from exc
    return reranker, spec.model


def probe_config(settings: Settings, candidate_width: int | None) -> RetrievalConfig:
    """全局口径，或**只把候选窗收窄**的那一份。

    必须由 `from_settings` 派生再 `replace`，不能裸构造：裸的那一份同时把集合名换成默认值、
    把语义空间钉选换成空串、把维度校验换成 0（三样都是 `from_settings` 才给的），症状是
    「每条用例都跑挂」而红话指向检索链（`docs/progress/p8-round3.md` 格 1 §3 第 2 句）。
    `replace` 会重跑 `__post_init__`，于是「窗比截断还窄」这种冲突在**发第一次 RPC 之前**
    就炸——那正是它该退 2 而不是退 1 的理由：这是旗标敲错，不是基线低。

    **`hnsw_ef_search` 不跟窗口一起缩**（一律留全局那一档）：路线图那句
    「`hnsw_ef_search` 取 `max(candidate_width, 8)`」按示意处理，不是照抄。理由是 ef 是
    HNSW 图自己的扫描深度，决定「索引愿意找多远」；candidate_width 是「拿回来几行交给融合」。
    把 ef 钉到窗上会让收窄窗口同时收窄搜索半径，于是 dense 列的下降**混合了两个变量**——
    而这张表唯一的用处就是逐段分离变量。它也不改变离线替身能看到的形状（`sweep.py` 那条
    「ef 是不可观测轴」的定案），真要量 ef 得另开一格扫它，不是顺手跟着窗口动。
    """
    base = RetrievalConfig.from_settings(settings)
    if candidate_width is None:
        return base
    try:
        return replace(base, candidate_width=candidate_width)
    except Exception as exc:
        raise ProbePrerequisiteError(
            f"候选窗 {candidate_width} 与其余检索参数冲突：{failure_note(exc)}"
            "（宽度不得小于 `rerank_top_n`，`hnsw_ef_search` 不得小于宽度）"
        ) from exc


def failure_note(exc: BaseException) -> str:
    """异常 → 一行短串。**只有类型名、`FailureKind` 与状态码**（第 3 条）。

    不拼 `str(exc)`：SDK 的客户端 repr 与部分上游 4xx 回显里带凭据或请求正文，
    而这条串会进报告。公开（不出 `__all__`，但不出私有名）是因为 `main` 的两条兜底也要用它，
    而那里同样不许打印原文。
    """
    kind = getattr(exc, "kind", None)
    note = type(exc).__name__
    if kind is not None:
        note = f"{note} kind={kind}"
    status = status_of(exc)
    return note if status is None else f"{note} status={status}"


def status_of(exc: BaseException) -> int | None:
    """沿 `__cause__` / `__context__` 找 HTTP 状态码。401 与 429 要能分开：前者查 key，后者等额度。

    两个来源都要认：openai 系挂在 `.status_code`，`httpx.HTTPStatusError` 只挂在
    `.response.status_code`（`llm/classify.py` 两类都认，这里同它）。只读前者会让第二种状态码
    在报告里变成 `status=None`，判别链在那一发上整个没读数。
    """
    current: BaseException | None = exc
    for _ in range(_MAX_CAUSE_DEPTH):
        if current is None:
            return None
        for holder in (current, getattr(current, "response", None)):
            status = getattr(holder, "status_code", None)
            if isinstance(status, int) and not isinstance(status, bool):
                return status
        current = current.__cause__ or current.__context__
    return None


def _seed_note(step: str, exc: BaseException) -> str:
    kind = getattr(exc, "kind", None)
    verb = "上游拒了" if str(kind) in _REJECTING_KINDS else "链路坏了"
    return f"{step}：{verb} {failure_note(exc)}"


def import_version(
    session: Session,
    storage: _MemoryStorage,
    settings: Settings,
    *,
    tenant: Tenant,
    document: Document,
    version_no: int,
    doc: PolicyDoc,
) -> DocumentVersion:
    """一篇文档的一版走完「解析 → IR 落桶 → **回读** → 分块 → 写 chunk 行」。

    与金标种子同一条次序，且同样**不手写任何一行 `Chunk`**：这一格要的是生产链跑出来的块，
    手写块会让基线退化成自己造给自己测的装置。
    """
    version = DocumentVersion(tenant_id=tenant.id, document_id=document.id, version_no=version_no)
    session.add(version)
    session.flush()

    parsed = parse_document(
        doc.text.encode("utf-8"),
        file_name=doc.filename,
        mime_type="text/markdown",
        limits=ParseLimits.from_settings(settings),
    )
    digest = digest_document(parsed)
    bucket = settings.s3_bucket
    ensure_bucket(storage, bucket=bucket)
    location = store_ir(
        storage,
        digest=digest,
        bucket=bucket,
        tenant_id=tenant.id,
        document_id=document.id,
        version_id=version.id,
    )
    version.ir_bucket = location.bucket
    version.ir_object_key = location.object_key
    version.ir_sha256 = location.sha256
    version.ir_size_bytes = location.size_bytes
    version.content_sha256 = digest.content_sha256
    version.parser = parsed.parser
    version.parser_version = parsed.parser_version
    session.flush()

    config = ChunkConfig.from_settings(settings)
    plan = chunk_document(load_ir(storage, location), config)
    write_chunks(
        session,
        plan,
        ChunkWriteTarget(
            tenant_id=tenant.id,
            document_id=document.id,
            version_id=version.id,
            embedding_model=settings.embedding_model,
            is_active=False,
        ),
        config.digest(),
    )
    return version


def seed_world(
    settings: Settings,
    session: Session,
    client: Any,
    embedder: BailianEmbedder,
    docs: Sequence[PolicyDoc],
    *,
    clock: datetime,
) -> SeedOutcome:
    """把语料逐版种进一次性世界：物化 ACL 后真 embed 进索引，再激活现行版。

    部门按**主体组**建而不是按提问者建：core / finance / legal 三枚归口组各一枚，外加无权档
    独占的那一枚，全部**平铺**（无父子）。差别全在成员关系条数上——有权档兼挂三组所以看全，
    第三档只挂 core 所以看窄，无权档一组都不挂所以什么都看不见。平铺就够——
    `principals._department_ids` 无条件并入 seeds，所以不写 `department_closure` 行也展开得开
    （金标同一取舍）。

    任一版本失败就**停下来交空世界 + notes**：继续跑会把「少种了三篇」的世界读成「基线低」。
    `session.rollback()` 是必须的——半截的 chunk 行配上空的 `document_acl` 是一个自洽性
    比空世界更坏的状态（检索会召回到没有主体集的行，而那是本探针最想挡的假读数）。
    """
    storage = _MemoryStorage()
    tenant = Tenant(name=TENANT_NAME, slug=TENANT_SLUG)
    session.add(tenant)
    session.flush()
    kb = KnowledgeBase(tenant_id=tenant.id, name=KB_NAME, slug=KB_SLUG)
    session.add(kb)
    session.flush()

    # 部门按**主体组**建，而不是按身份建：三枚组名部门 + 一枚无权部门，平铺（无父子）。
    # 平铺就够——`principals._department_ids` 无条件并入 seeds，所以不写 `department_closure`
    # 行也展开得开（金标同一取舍）；而收权那一半靠的是**成员关系条数**，不是层级。
    group_depts = {
        group: _make_department(session, tenant, name) for group, name in DEPT_BY_GROUP.items()
    }
    blind_dept = _make_department(session, tenant, DEPT_BLIND)
    # owner 挂在 core 组：它的 `user:<id>` 那一支主体只影响「自己建的文档」，
    # 而建档归口是下面按组分派的 `owner_dept_id`，两件事不该互相背书。
    owner_dept = group_depts[GROUP_CORE]
    owner = _make_user(session, tenant, OWNER_USERNAME, primary_dept_id=owner_dept.id)

    # 每档两个用户里的「问的人」那一位：只有 owner 的话，「看得见」可能来自
    # `user:<owner>` 那一支，档位基线那条支路就没被任何一条用例走过（金标同一条理由）
    staff_asker = _make_user(
        session, tenant, f"{ASKER_PREFIX}{_STAFF_ASKER}", primary_dept_id=group_depts[GROUP_CORE].id
    )
    # **有权档兼挂三组**（2026-12-21 格 5）：分组之前它挂一枚部门就能看全库，
    # 分组之后只看 core 就成了「部分有权」。这一步不是装饰——不补成员关系，
    # 第一档与第三档的差就同时包含「多两个部门」与「换了个人」，那张表读不出权限的价。
    for extra in (GROUP_FINANCE, GROUP_LEGAL):
        session.add(
            DepartmentMembership(
                tenant_id=tenant.id, user_id=staff_asker.id, department_id=group_depts[extra].id
            )
        )
    session.flush()
    # 无权档独处在 `policy-outside`：那枚部门里**只有提问者**，没有任何文档归口到它。
    # 它的部门不能取三组里任何一组——取了它就不是「无权」而是「部分有权」，
    # 而 blind 档那 16 行零召回（整个正对照结构的支点）会当场变成越权。
    askers: dict[str, int] = {
        _STAFF_ASKER: staff_asker.id,
        **{
            identity: _make_user(
                session, tenant, f"{ASKER_PREFIX}{identity}", primary_dept_id=blind_dept.id
            ).id
            for identity in sorted(_IDENTITY_TIERS)
            if identity != _STAFF_ASKER
        },
        # 第三档的 asker 只属于 core 一枚：**这一行是整个第三档的定义所在**。
        # 它与有权档同属一枚部门，差的全在成员关系条数上，于是两档之间的差只剩权限。
        PARTIAL_IDENTITY: _make_user(
            session,
            tenant,
            f"{ASKER_PREFIX}{PARTIAL_IDENTITY}",
            primary_dept_id=group_depts[GROUP_CORE].id,
        ).id,
    }

    resolver: dict[tuple[str, int], tuple[int, int]] = {}
    pair_labels: dict[tuple[int, int], str] = {}
    pair_groups: dict[tuple[int, int], str] = {}
    embed_retry = embedding_retry_policy_from_settings(settings)

    for doc in docs:
        # 归口部门 → 主体组 → 该组的部门。**这是分派发生的地方**：正文那行归口不直接建主体，
        # 中间隔一层组名，是为了让「三档」与「十三枚部门名」脱钩（见 `policy_corpus` 那三张名单）。
        group = dept_group_of(doc.owner_departments)
        document = Document(
            tenant_id=tenant.id,
            kb_id=kb.id,
            title=doc.title,
            acl_level=AclLevel.DEPARTMENT.value,
            created_by=owner.id,
            owner_dept_id=group_depts[group].id,
        )
        session.add(document)
        session.flush()
        try:
            for version_no in range(1, POLICY_DOC_VERSIONS[doc.key] + 1):
                version = import_version(
                    session,
                    storage,
                    settings,
                    tenant=tenant,
                    document=document,
                    version_no=version_no,
                    doc=doc,
                )
                materialize_document_acl(
                    session, tenant_id=tenant.id, document_id=document.id, now=clock
                )
                vectorize_version(
                    session,
                    client,
                    target=VectorWriteTarget(
                        tenant_id=tenant.id,
                        document_id=document.id,
                        version_id=version.id,
                        collection=settings.milvus_collection,
                        embedding_model=settings.embedding_model,
                        embedding_dim=settings.embedding_dim,
                    ),
                    embedder=embedder,
                    now=clock,
                    retry=embed_retry,
                )
                # 「向量算完了」与「这一版对外生效」是两件事，`vectorize_version` 不碰它。
                # 不激活 ⇒ 每次检索的候选全被引用侧的 VERSION_INACTIVE 拦掉，基线会假成 0。
                version.is_active = True
                resolver[(doc.key, version_no)] = (document.id, version.id)
                pair_labels[(document.id, version.id)] = doc.key
                pair_groups[(document.id, version.id)] = group
        except Exception as exc:  # 种到第几篇失败必须交出来，不能半截当真世界
            session.rollback()
            return SeedOutcome(notes=[_seed_note(f"种索引 {doc.key}", exc)])

    session.commit()
    db_chunks = int(
        session.execute(
            select(func.count()).select_from(Chunk).where(Chunk.tenant_id == tenant.id)
        ).scalar_one()
    )
    # 规矩 12：落库块数与索引回读行数**是两个数**，合成一格就放弃了本探针唯一顺带验到的交叉计数
    indexed_rows = vc.count_chunks(
        client, collection=settings.milvus_collection, tenant_id=tenant.id
    )
    return SeedOutcome(
        world=SeededWorld(
            tenant_id=tenant.id,
            kb_id=kb.id,
            asker_ids=MappingProxyType(dict(askers)),
            resolver=MappingProxyType(dict(resolver)),
            pair_labels=MappingProxyType(dict(pair_labels)),
            pair_groups=MappingProxyType(dict(pair_groups)),
            db_chunks=db_chunks,
            indexed_rows=indexed_rows,
        )
    )


def _make_department(session: Session, tenant: Tenant, name: str) -> Department:
    department = Department(tenant_id=tenant.id, name=name, parent_id=None, level=1)
    session.add(department)
    session.flush()
    return department


def _make_user(session: Session, tenant: Tenant, username: str, *, primary_dept_id: int) -> User:
    user = User(tenant_id=tenant.id, username=username, primary_dept_id=primary_dept_id)
    session.add(user)
    session.flush()
    return user


def _asker_view(session: Session, world: SeededWorld, identity: str) -> Any:
    """提问者身份 → 主体视图。**每一格重算**而不是按身份缓存一次：四列之间若主体集变了，
    缓存会把那件事从读数里抹掉，而消融表最不该掩盖的正是「比的东西偷偷不止一样」。
    """
    return principals_for_user(
        session, tenant_id=world.tenant_id, user_id=world.asker_ids[identity]
    )


def _common(case: EvalCase, identity: str, world: SeededWorld) -> dict[str, Any]:
    """一格里**与链路无关**的部分：坐标、档位、期望集、隐身集、硬负例集。四列共享的就是这几样。

    `tier_for(identity)` 排在这里，于是「没登记的身份」在发任何 RPC 之前就抛（口径 4）。

    硬负例集从 `case.distractors` 读，**不是调用方另塞一份**：这一列一旦有第二个真值来源，
    「用例上标了一套、读数按另一套算」就是规矩 10 禁的那一格（两个数都动不了，而表上看不出串了）。
    四列共享的正是这几样，所以它只能有一个来源。

    **第三档在这里把期望集切成两半**：归口组在 `_PARTIAL_VISIBLE` 里的那些进 `expected`，
    其余进 `hidden`。切分的输入是**世界的归属**（`world.pair_groups`）而不是标注里再写一份
    「这一档能看哪几篇」——后者是第二个真值源，且它一旦与世界分叉，症状是
    「隐身那一半压根没索引」被读成「权限收住了」。坐标解不出归属时**当场抛**而不是当成可见：
    当成可见会让第三档静默退回两档，而那是这一格唯一的失败模式。
    """
    tier = tier_for(identity)
    case_id = f"{case.case_id}{PARTIAL_SUFFIX}" if tier == TIER_PARTIAL else case.case_id
    visible = case.expected
    hidden: tuple[tuple[int, int], ...] = ()
    if tier == TIER_PARTIAL and world.pair_groups:
        shown: list[tuple[int, int]] = []
        ghost: list[tuple[int, int]] = []
        for pair in case.expected:
            try:
                group = world.pair_groups[pair]
            except KeyError:
                raise ProbePrerequisiteError(
                    f"{case_id}：期望坐标 {pair} 没有主体组归属——世界与标注分叉了"
                ) from None
            (shown if group in _PARTIAL_VISIBLE else ghost).append(pair)
        visible, hidden = tuple(shown), tuple(ghost)
    return {
        "case_id": case_id,
        "tier": tier,
        "k": case.k,
        "expected": visible,
        "hidden": hidden,
        "forbidden": case.forbidden,
        "distractors": case.distractors,
        # 第三档的正对照是**同一道题的有权那一行**（不是负档那条）。
        # 有权行自己不当自己的对照：`judge` 用 `control` 建 staff 索引，自指会把那一格读成
        # 「这行是别人的对照」，而它是别人的对照的来源。
        "control": case.positive_control or (case.case_id if tier == TIER_PARTIAL else None),
    }


def _fold(result: Any, **common: Any) -> CaseReading:
    """一次检索结果 → 一格读数。失败由调用点折成 `error`，这里只管**跑成了**那一支。"""
    return CaseReading(
        **common,
        recalled=_recalled_pairs(result),
        dense_hits=result.dense_hits,
        sparse_hits=result.sparse_hits,
        fused_candidates=result.fused_candidates,
        acl_dropped=result.acl_dropped,
        degraded=tuple(str(getattr(code, "value", code)) for code in result.degraded),
    )


def read_case(
    settings: Settings,
    session: Session,
    client: Any,
    embedder: BailianEmbedder,
    world: SeededWorld,
    case: EvalCase,
    *,
    identity: str,
    reranker: Any,
    config: RetrievalConfig | None = None,
) -> CaseReading:
    """一条用例一次**完整链路**检索，折成 `CaseReading`。异常进 `error` 而不外抛。

    外抛会让一条问句决定整轮的存亡；而「这一格跑挂了」与「这一格召不回」是两种读数，
    前者作废结论、后者是数据（判定表分开看它们）。

    `config` 是**候选窗的显式覆盖**：留空走 `RetrievalConfig.from_settings`，即生产的默认排序口径。
    评测收窄窗口时它必须一路传到这一次 RPC，而不是只改报告头上那个数——那两者相差一整档，
    只有前者才是读数（`retrieval_baseline_read` 口径 6）。

    `reranker` 是**必填**的：没有它，报告头那句「这一轮挂的是恒等替身」就没有来源，
    而那一行与真正跑的那次重排必须是同一个东西。
    """
    common = _common(case, identity, world)
    cfg = config if config is not None else RetrievalConfig.from_settings(settings)
    try:
        result = retrieve_by_text(
            client,
            embedder=embedder,
            retry=read_retry_policy_from_settings(settings),
            text=case.question,
            tenant_id=world.tenant_id,
            principal_view=_asker_view(session, world, identity),
            config=cfg,
            # 档位不传 ⇒ 按全局默认发 RPC，与金标同一契约：评测口径不该由探针替每个库决定
            profile=None,
            reranker=reranker,
            kb_ids=(world.kb_id,),
        )
    except Exception as exc:  # 单条问句的失败是读数，不是整轮崩溃
        return CaseReading(**common, error=failure_note(exc))
    return _fold(result, **common)


def read_case_stages(
    settings: Settings,
    session: Session,
    client: Any,
    embedder: BailianEmbedder,
    world: SeededWorld,
    case: EvalCase,
    *,
    identity: str,
    reranker: Any,
    config: RetrievalConfig | None = None,
) -> Mapping[str, CaseReading]:
    """一条用例 → 四列读数，**只 embed 一次**。`--ablate` 的那张表从这里出。

    为什么不是「跑四次 `read_case`」：那会发四次查询 embedding，于是列间差里混着向量差
    （真上游的 embedding 不逐位可复现，而「同一条链路各段值不值」与「这条路稳不稳」是两个
    问题）。这里把 `build_text_query` 交出的那一对（查询, **套完档位的**配置）喂给
    `retrieve_staged` 四次，四列之间只差走完几段。

    装配失败（对账不过、空问题）时**四列各记同一条 `error`**而不是交三列：少一列会被
    `judge` 折成「消融表与名单不符」，而真实原因是这一格压根量不了。把装配错误写成缺列
    会把人指向语料，写成四列同挂才说得出「先修装配」。
    """
    common = _common(case, identity, world)
    cfg = config if config is not None else RetrievalConfig.from_settings(settings)
    try:
        query, resolved = build_text_query(
            embedder=embedder,
            retry=read_retry_policy_from_settings(settings),
            text=case.question,
            tenant_id=world.tenant_id,
            principal_view=_asker_view(session, world, identity),
            config=cfg,
            profile=None,
            kb_ids=(world.kb_id,),
        )
    except Exception as exc:
        return MappingProxyType(
            {stage: CaseReading(**common, error=failure_note(exc)) for stage in ABLATION_STAGES}
        )

    readings: dict[str, CaseReading] = {}
    for stage in STAGES:
        try:
            result = retrieve_staged(client, query, stage=stage, config=resolved, reranker=reranker)
        except Exception as exc:  # 单列量不了是那一格的读数，其余三列仍是数据
            readings[stage.value] = CaseReading(**common, error=failure_note(exc))
            continue
        readings[stage.value] = _fold(result, **common)
    return MappingProxyType(readings)


def _recalled_pairs(result: Any) -> tuple[tuple[int, int], ...]:
    """交付次序上的版本对。**缺坐标当场抛**，不让 `None` 流进指标。

    拿 `None` 比期望集是「永不相等且零报错」，整张表的 recall 会静默变 0.0——金标那边
    同一条理由。抛出去会落进 `read_case` 的 `except`，于是这一格记成「跑挂」而不是「零召回」，
    那正是想要的分派。
    """
    pairs: list[tuple[int, int]] = []
    for chunk in result.chunks:
        if chunk.document_id is None or chunk.version_id is None:
            raise AssertionError(
                f"交付行 chunk_id={chunk.chunk_id} 没带版本坐标——索引的 output_fields 少了列"
            )
        pairs.append((chunk.document_id, chunk.version_id))
    return tuple(pairs)


def collection_is_occupied(client: Any, *, collection: str) -> bool:
    """集合里**已有任何租户的行**吗。探针写进去之前要求答案为否（第 2 条）。

    用 `chunk_id >= 0` 这个恒真谓词而不是租户谓词：要挡的正是「别的租户/别的轮次留下的行」，
    按租户数就会把它们当成空集。`limit=1` 让它在别人真有几百万行的集合上也只花一次 RPC。
    显式 `Strong`：这里读的是「别人刚写进去的东西」，弱档会把一个非空集合读成空的，
    于是探针在同一个集合上再灌一遍——那正是它要挡的那件事。
    """
    if not client.has_collection(collection_name=collection):
        return False
    rows = client.query(
        collection_name=collection,
        filter="chunk_id >= 0",
        output_fields=["chunk_id"],
        limit=1,
        consistency_level=vc.CONSISTENCY_LEVEL,
    )
    return bool(list(rows)[:1])


def run_probe(
    settings: Settings,
    *,
    scratch_root: Path,
    client: Any,
    transport: Any | None = None,
    docs: Sequence[PolicyDoc] | None = None,
    config: RetrievalConfig | None = None,
    candidate_width: int | None = None,
    ablate: bool = False,
    reranker_kind: str = RERANKER_IDENTITY,
) -> tuple[tuple[str, ...], Verdict]:
    """跑一整轮，交（报告行, 判定）。退出码由调用方从判定折出来。

    `transport` 是上游传输层的注入缝（与 `probe_embeddings.py` 同一形状）；`client` 由调用方
    开并传进来，**不在这里开第二个 Lite 客户端**——同一个进程里对同一个 Lite 文件建两个
    `MilvusClient` 的行为没有验过，而这一轮的结论要建在它上面。
    `docs` 让离线用例能喂一份自造语料跑判定表，不是给运维的后门。

    窗口有两个入口，**互斥**：`config` 给调用方（测试）整份配置，`candidate_width` 只给那一个数
    （CLI 的 `--candidate-width`）。同时给就不知道报告头上那个覆盖率是谁说的，所以当场抛。
    两者都留空走全局口径。它们都同时喂给每一次检索与 `WorldFacts`，所以那个覆盖率与那几十次
    RPC 用的是同一个数。

    `ablate` 把 staff 档的每一格拆成四列（`read_case_stages`），末列**就是**逐用例表那一行的复用
    ——不重跑，否则同一张表同一格会有两个数。`reranker_kind` 决定挂恒等替身还是真重排器，
    它的返回值一并写进 `WorldFacts.reranker`，于是报告头与链路吃的是同一个事实。
    """
    if config is not None and candidate_width is not None:
        raise ProbePrerequisiteError(
            "config 与 candidate_width 只能给一个：前者是整份配置，后者是只改那一个数"
        )
    corpus = tuple(load_policy_docs() if docs is None else docs)
    if not corpus:
        raise ProbePrerequisiteError("语料为空——没有文档的世界测不了检索")
    cfg = config if config is not None else probe_config(settings, candidate_width)
    reranker, reranker_label = build_reranker(settings, reranker_kind)
    fingerprint = corpus_fingerprint(corpus)
    clock = datetime.now(UTC).replace(tzinfo=None)

    engine = open_scratch_engine(f"sqlite:///{scratch_root / SQLITE_FILE}")
    session = Session(engine)
    rows: list[CaseReading] = []
    columns: dict[str, list[CaseReading]] = {stage: [] for stage in ABLATION_STAGES}
    dataset: EvalDataset | None = None
    try:
        outcome = seed_world(
            settings,
            session,
            client,
            build_embedder(settings, transport=transport),
            corpus,
            clock=clock,
        )
        notes = list(outcome.notes)
        world = outcome.world
        if world is not None:
            dataset = build_policy_dataset(dict(world.resolver))
            embedder = build_embedder(settings, transport=transport)
            rows, columns = _read_all(
                settings,
                session,
                client,
                embedder,
                world,
                dataset,
                config=cfg,
                ablate=ablate,
                reranker=reranker,
            )
        facts = _facts(
            settings,
            clock=clock,
            corpus=corpus,
            dataset=dataset,
            world=world,
            notes=notes,
            fingerprint=fingerprint,
            candidate_width=cfg.candidate_width,
            reranker=reranker_label,
        )
        # 空表与「跑了一列都不满」是两个答案：前者压根没有那一节，后者有表且判据咬人。
        ablation: tuple[AblationReading, ...] = (
            tuple(ablation_reading(stage, columns[stage]) for stage in ABLATION_STAGES)
            if ablate
            else ()
        )
        # 位移表**吃同一批 columns**，不重跑也不重算指标：折一遍就是两列名次怎么交错，
        # 而「RRF 到底赢没赢」那一问只有在这里才答得上——四列各自的分数答不了它。
        movement = movement_readings(columns) if ablate else ()
        verdict = judge(rows, facts, ablation=ablation, movement=movement)
        labels = dict(world.pair_labels) if world is not None else {}
        return (
            report_lines(
                rows,
                facts,
                verdict,
                pair_labels=labels,
                ablation=ablation,
                movement=movement,
            ),
            verdict,
        )
    finally:
        session.close()
        engine.dispose()


def _read_all(
    settings: Settings,
    session: Session,
    client: Any,
    embedder: BailianEmbedder,
    world: SeededWorld,
    dataset: EvalDataset,
    *,
    config: RetrievalConfig,
    ablate: bool,
    reranker: Any,
) -> tuple[list[CaseReading], dict[str, list[CaseReading]]]:
    """逐用例表 + （可选）消融四列。拆出来是因为 `run_probe` 已经在管事务与生命周期。

    **staff 档走四列、其余两档只走完整链路**：消融表回答的是「链路各段有没有分辨力」，
    而 blind 档的召回**天生是 0**（那正是它存在的理由）。把它并进来会让四列出现
    「dense 比 reranked 差」这种由权限而非排序造成的差，那张表就废了。
    第三档同理不进四列：它的**分母**与前两档不同（只看可见期望），并进去等于
    把两道不同的题算成同一列。`ablation_reading` 也只折 staff 档，两侧口径一致。

    开了消融时 staff 档那一次 `build_text_query` 也**只跑一遍**：末列 `reranked` 直接充当
    逐用例表那一行。重跑一遍完整链路会把「同格两个数」的不一致风险留在报告里。

    一道题可以交回多行（有权档那 16 题同时喂 staff 与第三档），所以这里返回**列表**而不是
    一行；行数与 `declared_cases` 的对账在 `_facts` 里用同一个 `runners_for_case` 算，
    两处共用一份计划，于是「跑漏一档」一定会被那一条理由抓到。
    """
    main_rows: list[CaseReading] = []
    columns: dict[str, list[CaseReading]] = {stage: [] for stage in ABLATION_STAGES}
    for case in dataset.cases:
        for identity in runners_for_case(case.case_id):
            main_rows.extend(
                _read_one(
                    case,
                    identity,
                    settings,
                    session,
                    client,
                    embedder,
                    world,
                    reranker,
                    config=config,
                    ablate=ablate,
                    columns=columns,
                )
            )
    return main_rows, columns


def _read_one(
    case: EvalCase,
    identity: str,
    settings: Settings,
    session: Session,
    client: Any,
    embedder: BailianEmbedder,
    world: SeededWorld,
    reranker: Any,
    *,
    config: RetrievalConfig,
    ablate: bool,
    columns: dict[str, list[CaseReading]],
) -> list[CaseReading]:
    """一格的读法：消融开且是**有权档** → 四列同出；否则一次完整链路。

    单独成函数只是为了让内层那道身份循环不套到四层深——它不改任何判据，
    `abled` 仍然只认 `TIER_STAFF`，而第三档恰恰**不该**进那张表（理由见 `_read_all`）。
    """
    if not (ablate and tier_for(identity) == TIER_STAFF):
        return [
            read_case(
                settings,
                session,
                client,
                embedder,
                world,
                case,
                identity=identity,
                reranker=reranker,
                config=config,
            )
        ]
    stages = read_case_stages(
        settings,
        session,
        client,
        embedder,
        world,
        case,
        identity=identity,
        reranker=reranker,
        config=config,
    )
    for stage, reading in stages.items():
        columns[stage].append(reading)
    return [stages[STAGE_RERANKED]]


def _facts(
    settings: Settings,
    *,
    clock: datetime,
    corpus: Sequence[PolicyDoc],
    dataset: EvalDataset | None,
    world: SeededWorld | None,
    notes: Sequence[str],
    fingerprint: str,
    candidate_width: int,
    reranker: str,
) -> WorldFacts:
    """把世界的账目折成 `WorldFacts`。

    `docs` 取**加载到的语料篇数**而不是种成功的版本数：世界没种成时 `WorldFacts` 仍然要能
    构造（它的 `docs >= 1` 说的是「这份报告在量哪套东西」），而 notes 已经会把这一轮判成
    `rejected`。把两件事混成一格会让「没种成」变成构造期异常，交不出一份能贴进台账的报告。

    `candidate_width` 由调用方从**这一轮真的传下去的那份 config** 里取，不在这里重算
    `RetrievalConfig.from_settings`：评测档收窄窗口时，报告头上那个数必须是检索实际吃掉的宽度，
    重新从 settings 推一遍会让「覆盖 6%」这行字与那次 RPC 无关——而它是唯一的分辨力前置判据。

    `reranker` 同理，取的是 `build_reranker` 交回的标签而不是 `reranker_kind` 旗标本身：恒等替身
    报告 `identity`，真重排器报告**实际 model 名**。这一行是消融表的限定语——少了它，
    「末列与第三列相同」会被读成「重排没有收益」。
    """
    backend = BACKEND_LITE if settings.use_milvus_lite else BACKEND_SERVER
    return WorldFacts(
        stamp=clock.strftime(STAMP_FORMAT),
        backend=backend,
        collection=settings.milvus_collection,
        embedding_model=settings.embedding_model,
        embedding_dim=settings.embedding_dim,
        reranker=reranker,
        docs=len(corpus),
        chunks=0 if world is None else world.db_chunks,
        indexed_rows=0 if world is None else world.indexed_rows,
        candidate_width=candidate_width,
        # 对账的是**计划里的行数**而不是用例数：有权档那 16 题现在交回两行。
        # 用同一个 `runners_for_case` 求，于是「计划 48 行、实收 32 行」这种掉档一定会显形，
        # 而不是安静地少一档报告还说自己齐了。
        declared_cases=(
            sum(len(runners_for_case(case.case_id)) for case in dataset.cases)
            if dataset is not None
            else sum(len(runners_for_case(item.case_id)) for item in POLICY_BLUEPRINTS)
        ),
        indexable_pairs=frozenset() if world is None else frozenset(world.resolver.values()),
        corpus_sha=fingerprint,
        dataset_sha="" if dataset is None else dataset.dataset_sha256,
        rejections=tuple(notes),
    )


@dataclass(frozen=True, slots=True)
class _Args:
    run: bool
    collection: str | None
    keep_scratch: bool
    #: 后三样**都带默认值**，于是既有调用点 `_Args(run=…, collection=…, keep_scratch=…)`
    #: 一字不改仍然说得通：默认即「不收窄、不消融、挂恒等替身」= 上一轮那把尺子。
    candidate_width: int | None = None
    ablate: bool = False
    reranker: str = RERANKER_IDENTITY
    #: 换 embedding 模型那一档（任务 2 的 A/B）。**`None` 是「这一轮没换」**而不是「换成默认名」：
    #: 报告头要分得开「读了 Settings 默认」与「有人显式钉了一枚」，那是两个实验。
    embedding_model: str | None = None


def _parse_args(argv: Sequence[str] | None) -> _Args:
    parser = argparse.ArgumentParser(
        prog="kb.tools.probe_retrieval_baseline",
        description="真嵌入 + 真语料的检索基线（一次烧几十次 embedding 调用，须显式加旗标）",
    )
    parser.add_argument(
        CONFIRM_FLAG,
        action="store_true",
        help="确认要打上游。不加它一个调用都不发（退 2）",
    )
    parser.add_argument(
        "--collection",
        default=None,
        help="集合名。留空=一次性 Lite 文件里的默认名；MILVUS_URI 非空时**必填且须为空集合**",
    )
    parser.add_argument(
        "--keep-scratch",
        action="store_true",
        help="保留临时目录（SQLite 库与 Lite 文件），供跑完再查",
    )
    parser.add_argument(
        "--candidate-width",
        type=int,
        default=None,
        help="收窄候选窗到这个条数（分辨力档）。留空=生产默认宽度。"
        "0 或负数不是「不限制」，会在构造期被拒（退 2）",
    )
    parser.add_argument(
        "--ablate",
        action="store_true",
        help="多跑三列消融（dense / sparse / +RRF），与完整链路那列同表对比。"
        "staff 档每格多三次检索 RPC，不额外烧 embedding",
    )
    # 刻意不用 choices=：那会让一次敲错变成 argparse 自己的 SystemExit，绕开「前置不齐」
    # 那句会把人指到该改哪个旗标的话术。判名交给 build_reranker，它抛 ProbePrerequisiteError。
    parser.add_argument(
        "--reranker",
        default=RERANKER_IDENTITY,
        help=f"重排器档位，{' / '.join(RERANKER_CHOICES)}。默认挂恒等替身，"
        "此时消融末列与融合列相同，**表里不含重排收益**",
    )
    parser.add_argument(
        "--embedding-model",
        default=None,
        help="把写侧与读侧一起换成这枚 embedding 模型（A/B 档）。留空=用 Settings 里的生产名。"
        "换名不是换参数：向量空间随之换掉，所以**必须**配一枚没灌过的空集合（第 2 条）",
    )
    parsed = parser.parse_args(argv)
    width = parsed.candidate_width
    return _Args(
        run=bool(parsed.run),
        collection=str(parsed.collection) if parsed.collection else None,
        keep_scratch=bool(parsed.keep_scratch),
        # 不给 `--candidate-width` 与给一个数必须分得开：前者是「这一轮不收窄」，
        # 后者是「收到 N」。用 0 当哨兵会把第一种读成第二种，`bool(width)` 也挡不住负数。
        candidate_width=None if width is None else int(width),
        ablate=bool(parsed.ablate),
        reranker=str(parsed.reranker),
        # **保留原串**：`if parsed.embedding_model else None` 会把 `""` 折成「没给」，
        # 于是「显式要一枚空名字」与「省掉旗标」在 prepare 里就分不开了（同 `--candidate-width`
        # 那句「不给 与 给一个数必须分得开」）。判空交给 prepare 的前置层，那里才说得出该动谁。
        embedding_model=(None if parsed.embedding_model is None else str(parsed.embedding_model)),
    )


def prepare(
    args: _Args,
) -> tuple[Settings, Path, Any]:
    """四道前置：配置 → 凭据 → 语料 → 后端与集合。交（Settings, 临时目录, 索引客户端）。

    次序承 `probe_first_token` 那条读数：裸 traceback 既不给人退 2 也不说该动哪个变量。
    临时目录**总是**建（SQLite 永远是一次性文件库），Lite 模式下再把 `milvus_lite_path`
    指进同一目录，于是「一次性」这件事只有一处需要清理。

    新旗标的**名字与符号**在这里查，不等到 `run_probe`：那两件事不需要 Settings、不需要凭据、
    也不该先建一份临时目录再告诉你敲错了。跨字段那一层（窗比截断窄、窗比 ef 大）仍在
    `probe_config` 里由 `RetrievalConfig` 自己判——它才是那个口径的持有者。
    """
    if args.reranker not in RERANKER_CHOICES:
        raise ProbePrerequisiteError(
            f"重排档位 {args.reranker!r} 不在名单里：只认 {' / '.join(RERANKER_CHOICES)}"
        )
    if args.candidate_width is not None and args.candidate_width < 1:
        raise ProbePrerequisiteError(
            f"候选窗必须是正整数，{args.candidate_width} 不是——「不收窄」请省掉这个旗标"
        )
    if args.embedding_model is not None:
        # 两档各是一个动作：空串「静默退回生产模型」会让那张 A/B 表读起来是两枚模型的差，
        # 而世界其实只写了一个空间；含空白的名字要到 `EmbeddingSpec` 才抛，那时已经烧完
        # 一次 embedding 并且退 1 而不是退 2（`kb-upstream-probe` 第 2 条：旗标敲错不该走到上游）。
        name = args.embedding_model.strip()
        if not name:
            raise ProbePrerequisiteError(
                "embedding 模型名不能为空——「用生产默认」请省掉 --embedding-model"
            )
        if any(ch.isspace() for ch in name):
            raise ProbePrerequisiteError(
                f"embedding 模型名 {args.embedding_model!r} 含空白，不是一个合法名字"
            )

    overrides: dict[str, Any] = {}
    if args.collection:
        # init 参在 pydantic-settings 里优先级最高，所以 `--collection` 顶得过 `MILVUS_COLLECTION`
        overrides["milvus_collection"] = args.collection
    if args.embedding_model is not None:
        # **唯一的一处注入**：值只进 Settings，写侧 spec、读侧钉选、报告头三处各自从
        # 那份 Settings 派生。就地改 `settings.embedding_model` 会让三者里只剩两个跟着动，
        # 症状是「每条用例 recall 恒 0」而红话指向检索链（由 AST 闸钉住，见 tests 同名用例）。
        overrides["embedding_model"] = args.embedding_model.strip()
    try:
        settings = build_context(**overrides)
    except Exception as exc:  # 配置无效要说人话，不要裸 traceback（规矩 23 同族）
        raise ProbePrerequisiteError(f"配置无效：{failure_note(exc)}") from exc
    try:
        settings.require_dashscope_key()
    except Exception as exc:
        raise ProbePrerequisiteError(
            f"缺凭据：{failure_note(exc)}（探针不读 .env，请把 DASHSCOPE_API_KEY 放进进程环境）"
        ) from exc

    try:
        corpus = load_policy_docs()
    except Exception as exc:
        raise ProbePrerequisiteError(f"语料不可用：{failure_note(exc)}") from exc
    if not corpus:
        raise ProbePrerequisiteError("语料目录里没有文档——这不是「没命中」，是没东西可测")

    root = Path(tempfile.mkdtemp(prefix=SCRATCH_PREFIX))
    if settings.use_milvus_lite:
        # Lite 的文件也换进临时目录：默认值 `./data/milvus_kb.db` 是**主索引**，
        # 在它上面跑探针等于把真向量灌进线上集合，而那正是第 2 条要挡的事
        settings = build_context(milvus_uri="", milvus_lite_path=str(root / LITE_FILE), **overrides)
    elif not args.collection:
        _drop_scratch(root)
        raise ProbePrerequisiteError(
            "MILVUS_URI 非空（真服务端）时必须显式给 --collection，且那个集合得是空的——"
            "把基线灌进线上集合是不可逆的"
        )

    client = vc.open_client(settings)
    try:
        if collection_is_occupied(client, collection=settings.milvus_collection):
            raise ProbePrerequisiteError(
                f"集合 {settings.milvus_collection} 里已有行——换一个空集合名（第 2 条）"
            )
    except ProbePrerequisiteError:
        _close(client)
        _drop_scratch(root)
        raise
    return settings, root, client


def _close(client: Any) -> None:
    """客户端关闭是尽力而为：Lite 与服务端的 `close` 语义没在同一处钉过，报错不该盖掉结论。"""
    closer = getattr(client, "close", None)
    if callable(closer):
        closer()


def _drop_scratch(root: Path) -> None:
    """清一次性目录，**清不干净要说出来**——那是 `ignore_errors=True` 的另一半。

    旗标本身必须留着：Lite 在 `close()` 之后仍可能有一次后台落盘，删到一半撞
    `Directory not empty` 时，让「清理」去掀掉已经算出来的结论是更坏的形状（探针的正文
    只住在 stdout）。但静默收下残留等于「每跑一次泄漏一份临时目录」这件事没人知道——
    三通真跑里有两通留下了 `<目录>/milvus.db/collections/<集合>` 的空壳（**成因未定**，
    一个只建集合再立刻删的最小复现本机清得干干净净，读数与判据在台账格 5）。
    """
    shutil.rmtree(root, ignore_errors=True)
    if root.exists():
        print(f"临时目录没清干净，残留在 {root}（不影响上面的结论；占盘请手工清）", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    """退 **0** 交出了一组可用的数；**1** 跑了但结论不成立；**2** 前置不齐。"""
    args = _parse_args(argv)
    if not args.run:
        print(
            f"未加 {CONFIRM_FLAG}：本探针会为每篇真文档逐版真调 embedding，"
            "并给每条用例发一次查询 embedding。一个调用都没发，退 2。",
            file=sys.stderr,
        )
        return 2

    try:
        settings, root, client = prepare(args)
    except ProbePrerequisiteError as exc:
        print(f"前置不齐：{exc}", file=sys.stderr)
        return 2

    try:
        lines, verdict = run_probe(
            settings,
            scratch_root=root,
            client=client,
            candidate_width=args.candidate_width,
            ablate=args.ablate,
            reranker_kind=args.reranker,
        )
    except ProbePrerequisiteError as exc:
        # 语料为空、窗口与档位敲错那几支都会从 `run_probe` 里抛；它们与「前置不齐」是
        # 同一个动作（退 2 且一个调用都不该发），不另开一档
        print(f"前置不齐：{exc}", file=sys.stderr)
        return 2
    finally:
        _close(client)
        if not args.keep_scratch:
            _drop_scratch(root)

    for line in lines:
        print(line)
    code = exit_code_for(verdict)
    print()
    print(f"退出码 {code}（结论：{verdict.outcome.value}）")
    if root is not None and args.keep_scratch:
        print(f"一次性目录留在 {root}（--keep-scratch）")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
