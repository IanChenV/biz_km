r"""运维出口的读端：把已落库的账目行聚合成一次五区快照，只读、零提交。

零迁移、零新依赖、零新配置、零新表：**采集层早就在了**，就是 `ingest_job` / `knowledge_base` /
`document` / `document_version` / `chunk` / `qa_message` / `audit_log` / `user_session` 这八张表里
已经躺着的行。本模块是它们的**只读投影**，不是计数器、不是预聚合、不是进程内聚合器——
`core/observability.py` 那条 P5 定案 8（只 emit、不建聚合器）一字未动：
「不建聚合器」说的是别在进程里维护一份会漂的记忆，不是「不许读账目行的聚合」。

七条只在读侧成立的口径。

**一、角色闸在本层第一句，且排在八张表的任何一次聚合读之前。**
`require_ops_reader` 放行 `{auditor, super_admin}`，与 `require_audit_reader` **成员相同而常量独立**
（共享的是判定，不是裁决）。放端点侧的失效形状与审计那一格逐字相同：新增第二枚运维端点时忘写
那一行，**忘写报 200 而不是 403，零痕迹**。因此承重的用例不是「够格的人读得到」，而是
**不够格的人打这枚端点得 403 且八张表一次都没被读**
（量具 `before_cursor_execute`；caplog 在本仓恒空）。

**二、坐标校验住在闸内，本层不重判。**
`tenant_id` / `operator_id` 的正整数与 `BIGINT_SIGNED_MAX` 上界由 `_require_role` 兑现（它 import
的就是 `workers/checks.positive_id`）。本层再调一次 `require_positive_id` 会造出**第二份真值来源**，
而且坏法不同：`workers/checks.py` 那一枚抛裸 `ValueError`，越过 pydantic 之后按规矩 21 是 500，
而闸内那一枚翻成 422。审计读端写的是 `require_positive_id("tenant_id", ...)`，
本格**没有照抄**那一句，理由就在这两行里（沿革见本轮台账「被现量否证的句子」）。

**三、存量不折窗，流量才折窗。**
`window_hours` 只作用在第③区（问答）与第④区（活动）。第①区（队列）与第②区（内容账面）是**状态
存量**：把「积压多少」折进 24 小时，一条排了三天没人领的作业就会从视图里消失，而运维恰恰是要看它。
第⑤区（上游熔断）是进程内状态，与窗口无关。因此响应里 `window_hours` 只对两区有意义，
界面文案不得把五区笼统说成「最近 N 小时」。

**四、有界读，读满即抛，不静默截断（规矩 12）。**
第③区的分位数必须读回原值（MySQL 8.4 没有 `percentile_cont`），上界 `MAX_OPS_LATENCY_ROWS`；
读满即抛 `ValidationError`（422）并让人缩小窗口。静默截断会把「p95 是最新 2000 条的 p95」读成
「全窗口的 p95」——那是本出口最像真话的一种假话。其余各格全走 `count()` / `sum(case)` / `group by`，
出行数受**成员集合**约束而非受数据量约束。

**五、脏值与缺证据不许静默，也不许互相顶替（规矩 10、规矩 11）。**
ENUM 列（`ingest_job.status` / `kind`、`knowledge_base.status`、`document.status`、
`document_version.status`）一律 `cast(..., String())` 取值再自己判：整实体读在 SQLite 上会让
成员外的值在行加载期抛裸 `LookupError`（⇒ 500），在真 MySQL 上则被静默折成空串（⇒ 零报错且
它不等于任何一档）。认不出的值**只进计数不回显**（`Tally.unrecognized` /
`unrecognized_status_rows`），因为把脏串原样交给界面等于让库里一个手改的值变成对外文案。
自由串列（`audit_log.action`、`qa_message.refusal_reason`）没有枚举基线，`Tally.unrecognized`
交 `None` 而不是 0——「这一集不适用」与「一条脏值都没有」是两件事。
缺证据显式成格：`latency_missing`（窗口内答案里 `latency_ms` 为 NULL 的条数）、
`tokens_unaccounted`、`degraded_codes_unreadable`，以及 `UpstreamZone.instrumented`
**那一枚旗标本身**——它把「这里压根没有证据」做成响应里的一个字段，
而不是让空 `buckets` 去同时说两件事。
**`SUM()` 在空集上返回 NULL 而不是 0**，本层显式翻译（`_summed`），否则 `null` 会被界面读成
「这一格坏了」而它说的是「一条都没有」。

**六、一次快照是同一个读视图，但不是同一瞬间。**
十五次聚合读共用一条 Session 事务，而 InnoDB 的一致性读视图冻在第一句**触表**读上（规矩 15 的库侧
事实）。本层那句锚点是 `require_ops_reader` 里的角色闸窄读——它不带 `FOR UPDATE`，因此**就是**建立
视图的那一句（2026-12-21 现量
`tests/test_api_ops_metrics_mysql.py::test_the_snapshot_is_one_read_view_anchored_by_the_role_gate`；
本句此前写的是「五区
之间**可能不闭合**」，被那一发当场否证）。所以五区**读的是同一批行**：「我们自己读到半程」那种
形状在这条通路上结构上不存在。库本身在锚定那一刻是否闭合，取决于写者的事务边界，**不由本出口
担保**。真正不闭合的是**视图与 `now` 之间**：`now` 取在视图锚定之后，而 `deferred` /
`stale_running` / `active_sessions` 三格拿它去比锚定之前读到的行——差额是一通响应的时长，
不是一天的账。响应因此仍只能读成「一组读数」，**不许**读成「一次对账」，只是理由换了：
区间闭合，而它说的是**锚定那一刻的库**，不是读它的那一刻。做对账的是
`evaluation/reconcile.py` 那一族（MySQL 与 Milvus 两侧并排读），不在本出口。
同一次现量另交一条写法前提：**换 Session 才看得见新账**，而同一事务里**平铺的** `for update`
读到最新；把锁定读的谓词包进**派生表**会退回旧账且零报错（同一次现量的另半，与优化器计划绑定）。
动这一格之前先读那一发。

**七、不取 `FOR UPDATE`，且时钟只读一次。**
与 `acl/grants.py:list_grants`、`audit/reads.py` 口径六同一理由：本层没有一处
「读前态 → 算差集 → 写」的算术，取锁只会把 `document` / `user` 主行的锁按住整个响应期；
八张表都是**别的层在写**的表，运维读它们不需要阻止别人写。另一层：本端点是聚合，锁一行也锁不住「聚合窗口内的新增」。
时钟只读一次（同 `workers/loop.py` 那条「一轮只读一次时钟」）：`window_start`、`deferred` 的
「未到期」、`stale_running` 的租约界、`active_sessions` 的过期界**共用同一个 `now`**，
分两次读就会出现「按 A 时刻算窗口、按 B 时刻算租约」那种自相矛盾的快照。
`now` 取应用侧 `utc_now()`（naive UTC，与 `UTCDateTime` 存储口径一致）而不是 `func.now()`：
后者在 SQLite 与 MySQL 上不同形，且 MySQL 的 `now()` 取的是**会话时区**（`rules/migrations.md` 实测
偏移 8 小时）。**那句话在本通路上已有对照读数**（2026-12-21，
`tests/test_api_ops_metrics_mysql.py`）：把一条连接拨到 `+08:00` 再写 `now(6)` 进 `run_after`，
读端会把它数成 `deferred=1`、`oldest_pending_at` 落在 `generated_at` **之后**约 8 小时（界面积压
算出负数），且那条 `running` 行因 `locked_at` 在未来而**永不进** `stale_running`——同形状改用
`utc_timestamp(6)` 三格全部正常。对照那一发还量到一条**比读端更坏的连带**：worker 回收滞留作业的
谓词同形，所以那行**也不会被重领**。所以这不是「界面显示不准」而是「一行作业永久卡住」。

今天没交付的格子，逐格给归属（别读成已做）：**跨进程熔断视图**（`CircuitBreaker` 是进程内的
锁内字典，非分布式。HTTP 进程从 2026-12-21 起装配了**自己那一份**——构造点在 `main.create_app`，
经 `app.state.breaker` 由 `api/ops.py` 交出，所以第⑤区经 HTTP 是本副本的真读数；
而「几个副本合起来什么状况」仍然零实现，**不许把一份渲染成集群健康**）；**按小时的时序曲线**
（要 `date_format` 表达式，两方言不同形，且 `qa_message.created_at` 无索引）；**块与向量的对账**
（MySQL 里没有「这行有没有向量」的列，`chunk.embedding_model` 记的是语义空间而不是某行是否落进
Milvus，那是 reconcile 探针的活）；**保留期与清理**、**告警**、**Prometheus 文本出口**一律不做
（理由各自登记在 `docs/api.md` 与本轮台账）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import String, and_, case, cast, func, select

from kb.core.errors import ValidationError
from kb.db.models.audit import AuditLog
from kb.db.models.auth import UserSession
from kb.db.models.common import utc_now
from kb.db.models.content import Chunk, Document, DocumentVersion, KnowledgeBase
from kb.db.models.enums import (
    DocumentStatus,
    JobKind,
    JobStatus,
    KnowledgeBaseStatus,
    MessageRole,
    VersionStatus,
)
from kb.db.models.job import CLAIM_TIMEOUT_SECONDS, IngestJob
from kb.db.models.qa import QaMessage
from kb.services.acl.guards import require_ops_reader

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from kb.llm.breaker import BreakerBucket, CircuitBreaker

#: 窗口默认值与上界。**不进 `Settings`**：这不是部署差异而是本出口的读法上界，
#: 进配置就要动 `.env.example`（规矩 22 的禁写格）并给运维一枚能把读端打挂的旋钮。
#: 上界 168 = 七天，是「第③区那条无索引的 `qa_message.created_at` 扫得起」的经验边界，
#: 不是从上游量出来的数——真正的行数上界由 `MAX_OPS_LATENCY_ROWS` 兜。
DEFAULT_OPS_WINDOW_HOURS = 24
MAX_OPS_WINDOW_HOURS = 168

#: 第③区逐行读的原值条数上界。分位数必须读回原值（口径四），所以这一枚是**成本上界**而不是
#: 正确性上界：越界时报错让人缩窗口，而不是悄悄按最新一批算。与 `DEFAULT_QUERY_PAGE_LIMIT`
#: （向量侧批量上限，住在 `vectorstore/client.py`）**无关**，拿它当 MySQL 侧行数上界是第二个真值源。
MAX_OPS_LATENCY_ROWS = 2000

#: 本区显式成格的队列档位。**只列字面档位而不让界面去猜有几档**，是为了「新加一档而这里没跟上」时
#: 那一档的行会落进 `unrecognized_status_rows`（可见）而不是从响应里消失（静默）。
#: 对拍锚在 `tests/test_api_ops_metrics.py`（`JobStatus` 成员全集对 `_QUEUE_STATUSES`）。
_QUEUE_LIVE_STATUSES: tuple[str, ...] = (JobStatus.PENDING.value, JobStatus.RUNNING.value)
_QUEUE_TERMINAL_STATUSES: tuple[str, ...] = (
    JobStatus.SUCCEEDED.value,
    JobStatus.FAILED.value,
    JobStatus.CANCELED.value,
    JobStatus.REJECTED.value,
)
_QUEUE_STATUSES: frozenset[str] = frozenset(_QUEUE_LIVE_STATUSES + _QUEUE_TERMINAL_STATUSES)

#: 墓碑桶的键名：软删不是 `document` / `knowledge_base` 的**状态档位**（`DocumentStatus` 三档里没有
#: 它），所以它不能混进枚举 tally，否则界面会把「已删」显示成一种状态。
_SOFT_DELETED_BUCKET = "soft_deleted"


@dataclass(frozen=True, slots=True)
class Tally:
    """一族取值的计数。`entries` 的**次序即语义**，两种来源两种排法，界面不许重排。

    - 枚举行（`ingest_job.kind` 等）：按枚举声明序，成员即使计数为 0 也在场——
      「这一档今天零条」与「这一档不存在」是两件事，缺位会让界面渲染成空白而运维以为列被截断了。
    - 开放集（`audit_log.action`、`qa_message.refusal_reason`）：库里有什么就有什么，
      按 `(-count, key)` 排——自由串没有声明序，而按计数排让「最常用的动作」在第一行，
      这正是运维要看的那个次序。

    `unrecognized`：`int` 只对枚举行成立（脏值与未建模档位的合计），开放集交 `None`（不适用）。
    脏值**只计数不回显**（口径五）。
    """

    entries: tuple[tuple[str, int], ...]
    unrecognized: int | None


@dataclass(frozen=True, slots=True)
class QueueZone:
    """第①区：入库作业链的存量。六档状态显式成字段而不是一起塞进 tally——
    「队列多长」是本出口第一个被看的那一格，键名要稳定、要能被界面直接点名。"""

    pending: int
    running: int
    succeeded: int
    failed: int
    canceled: int
    rejected: int
    unrecognized_status_rows: int
    by_kind: Tally
    deferred: int
    """`status=pending` 且 `run_after > now` 的条数，即「排了队但还没到点」。"""

    oldest_pending_at: datetime | None
    """最早那条 pending 的入队时刻。`None` = 没有 pending 行（**不是**「一条都没读过」）。
    界面据此算积压时长，用的是与谓词同一个 `now`，因此 `generated_at - oldest_pending_at` 自洽。"""

    stale_running: int
    """`running` 且 `locked_at` 老于一整个租约（`CLAIM_TIMEOUT_SECONDS`）的条数。

    **这一格与 `running` 是包含关系而不是互补**：`running` 里还含 `locked_at IS NULL` 的行与租约
    未过期的行。别把两格相减当成「僵尸作业数」——`settle.reclaim_stale` 的谓词才是那个数，
    而且它会把行退回 pending，本层一条也不改。"""

    closed_in_window: int
    """窗口内**入队**、现在已终态的条数。窗口折在 `created_at` 而不是 `finished_at`：
    后者可空（`abandon` 写它而退回 pending 那一支不写），按它折窗会让一部分行整个消失。
    代价要说白：一条「上周排上、今早跑完」的作业不进这一格，所以它是**吞吐的下界**。"""


@dataclass(frozen=True, slots=True)
class ContentZone:
    """第②区：MySQL 侧的内容账面。`knowledge_base` 刻意没有 doc_count 列，本区就是它的第一读者。"""

    knowledge_bases: Tally
    knowledge_base_soft_deleted: int
    documents: Tally
    document_soft_deleted: int
    versions: Tally
    active_versions: int
    chunk_rows: int
    chunk_visible_rows: int
    """`chunk.is_active` 为真的行数，即「检索召得回」那一半。与 `chunk_rows` 的差额是
    CHUNK 刚落库还没被 EMBED 结算翻开的块，**不是**丢了的块。"""

    chunk_tokens_estimate: int
    """`sum(chunk.token_count)`。**估算不是计费口径**（规矩 18）：那一列由分块层的估算器写下，
    与上游 tokenizer 不同源。界面与文档必须带「估算」字样，不许拿它做容量或账单结论。"""


@dataclass(frozen=True, slots=True)
class AnswerZone:
    """第③区：窗口内的问答流量。只有这一区与第④区受 `window_hours` 影响（口径三）。"""

    questions: int
    answers: int
    degraded_answers: int
    refused_answers: int
    refusal_reasons: Tally
    latency_samples: int
    """参与分位数计算的行数（窗口内 answer 里 `latency_ms` 非 NULL 的那些）。
    与 `answers - latency_missing` 恒等，两条都给是因为它们各能独立崩。"""

    latency_missing: int
    latency_p50_ms: int | None
    latency_p95_ms: int | None
    latency_max_ms: int | None
    """三枚都是 **nearest-rank**（升序取第 `ceil(pct·n/100)` 个），不做插值：
    插值会造出一个库里从来没有过的读数。空集交 `None` 而不是 0——
    「没有样本」与「样本说 0 毫秒」是相反的两件事（规矩 10）。"""

    tokens_input: int
    tokens_output: int
    tokens_unaccounted: int
    """窗口内 answer 行里 `tokens_output` 为 NULL 的条数。读数不闭合时先看这一格，
    别看 `tokens_output` 本身——后者说的是「记下来多少」，不是「该记多少」。"""

    degraded_codes: Tally
    degraded_codes_unreadable: int
    """读不懂的降级码条目数：`degraded_codes` 是 JSON 列，逐行在 Python 侧数（JSON 在两种方言上都
    不是可分组标量，故不 GROUP BY）。非 list 的列值算 1 条，list 里非串的每个算 1 条。
    这一格非零说明有写者绕过了 `services/qanswer/records.py` 的构造点。"""


@dataclass(frozen=True, slots=True)
class ActivityZone:
    """第④区：窗口内谁在用。"""

    audit_rows: int
    audit_actions: Tally
    distinct_actors: int
    active_sessions: int
    """未撤销且未到期的会话行数。**这是「发出去多少张还活着的票」不是「有几个人在线」**：
    同一个人多端登录就是多行，而 `revoke_reason` 那一列至今无读端（`rules/acl.md` 在册项）。"""


@dataclass(frozen=True, slots=True)
class UpstreamZone:
    """第⑤区：本进程的熔断视图。空 `buckets` 有两种含义，靠 `instrumented` 分。"""

    instrumented: bool
    """本次调用有没有拿到一枚 `CircuitBreaker`。`False` 时 `buckets` 恒空，
    而它说的是「本进程没装配」，**不是**「上游都没问题」——界面必须渲染成前者（口径五的延伸：
    不许把没有证据渲染成坏消息的反面）。同一句否定反过来也成立：**`True` 加空 `buckets` 说的是
    「装配了，一次都没失败过」**。经 HTTP 恒 `True`（2026-12-21 起交的是 `app.state.breaker`），
    `False` 那一支从此只留给**直调而不传**的调用方，见模块头未交付清单。"""

    buckets: tuple[BreakerBucket, ...]


@dataclass(frozen=True, slots=True)
class OpsSnapshot:
    """一次五区快照。对外键序由 `api/ops.py` 的渲染函数决定，不在这里承诺。"""

    generated_at: datetime
    window_hours: int
    queue: QueueZone
    content: ContentZone
    answer: AnswerZone
    activity: ActivityZone
    upstream: UpstreamZone


def _window_hours_or_raise(window_hours: object) -> int:
    """窗口必须落在 1..`MAX_OPS_WINDOW_HOURS` 的整数。

    两支**刻意不同码**（同 `api/audit.py` 那句「两侧不互相顶替」）：
    类型不对（bool / 串 / 浮点）是我方装配错，按规矩 21 抛裸 `ValueError` → 生产侧 500 + 日志；
    取值越界是调用方给的数不合理（HTTP 侧由 pydantic 先挡成 422，这一支是给绕开它的直调方的），
    抛 `ValidationError` → 422 且带可纠正的话术。
    放行 0 的下场不是报错而是**整区空表**（`window_start == now`），读起来像「这一小时没人用过」。
    """
    if isinstance(window_hours, bool) or not isinstance(window_hours, int):
        raise ValueError(f"window_hours 必须是整数（收到 {window_hours!r}）")
    if not 1 <= window_hours <= MAX_OPS_WINDOW_HOURS:
        raise ValidationError(
            f"窗口小时数必须在 1 到 {MAX_OPS_WINDOW_HOURS} 之间（收到 {window_hours}）"
        )
    return window_hours


def _summed(value: Decimal | int | None) -> int:
    """`SUM()` 在空集上返回 NULL，显式翻成 0（口径五末段）。

    标注里两种非空形状来自两台引擎，不是防御性写法：MySQL 对整数列的 `SUM()` 回 `Decimal`
    （pymysql 把 DECIMAL 翻成 `Decimal`），SQLite 回 `int`。`COUNT()` 两方言都回 `int`。
    2026-12-21 在真库上量全四态——`sum(int 列)` 是 `Decimal`、`sum(case … else 0)` 是
    `Decimal('0')`、`count(*)` 是 `int`、空集是 `None`，而快照交出的对应字段 `type(...) is int`。
    SQLite 只给得出 `int` 与 `None` 那两态，所以「`Decimal` 也折得动」在替身级是一条**恒真**的断言
    （读数在 `tests/test_api_ops_metrics_mysql.py` 里 `sum` 形状那一发）。
    写成 `object` 会让这里过不了 mypy（`object` 不含 `__int__`），而 `Any` 会把这格真的判没。
    """
    return 0 if value is None else int(value)


def _counts_by_raw(rows: Sequence[Any]) -> dict[str, int]:
    """`(原始值, 条数)` 分组窄读结果 → dict。按位置取列而不是按名字，因为分组表达式没有 label
    （`case(...)` 在 MySQL 上会被现编一个列名，按名字取就是靠一个不稳定的东西）。"""
    counts: dict[str, int] = {}
    for row in rows:
        counts[str(row[0])] = int(row[1])
    return counts


def _enumerated(members: Sequence[str], counts: Mapping[str, int]) -> Tally:
    """枚举列的 GROUP BY 结果 → 按声明序的 tally + 未建模档位的合计（口径五）。

    匹配是**逐字相等**，不 strip、不比大小写。这一句要按列型说而不能按排序规则说：
    真 MySQL 上 ENUM 成员解析吃尾随空格（`'running  '` 落库就是 `running`，cast 回来是干净成员），
    而 `utf8mb4_0900_ai_ci` 的串等值不吃——所以这里看得见的脏值只剩「空串」与「成员外的整串」两种
    形状，两者都落进 `unrecognized`。逐格读数在 `tests/test_api_ops_metrics_mysql.py`
    （脏 status 那一发），它同时量到一条**只登记不修**的形状：同一行脏值进了
    `unrecognized_status_rows`，却对 `by_kind` 整个隐身——那一格的谓词只认 `pending` / `running`，
    脏值不是 live 档，于是 `by_kind.unrecognized` 回 0。「按 kind 看积压」对它是**瞎的**，
    而响应里没有任何一句话说这件事（规矩 10 缺的是第三句）。修它要动响应字段表，
    连带 `docs/api.md` 与键集闸，属独立一格。
    """
    modeled = frozenset(members)
    return Tally(
        entries=tuple((member, counts.get(member, 0)) for member in members),
        unrecognized=sum(count for raw, count in counts.items() if raw not in modeled),
    )


def _open(counts: Mapping[str, int]) -> Tally:
    """自由串列的 GROUP BY 结果 → 按 (-count, key) 排的 tally，`unrecognized` 交 `None`。"""
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return Tally(entries=tuple(ordered), unrecognized=None)


def _percentile(ordered: Sequence[int], pct: int) -> int | None:
    """nearest-rank 分位数（升序入参）。空集交 `None`，见 `AnswerZone` 的字段说明。

    秩用整数上取整 `(pct·n + 99) // 100` 而不是 `math.ceil(pct·n/100)`：后者走浮点除法，
    样本大到某个程度时会差一名——而差一名这件事没有任何闸读得到。
    """
    if not ordered:
        return None
    rank = (pct * len(ordered) + 99) // 100
    return ordered[min(max(rank, 1), len(ordered)) - 1]


def _status_bucket(deleted_at: Any, status: Any) -> Any:
    """把「软删行」与「状态档位」并到同一枚分组表达式里，一次 group by 数出两件事。

    不用两条语句的理由是成本（本区已经有四条语句），代价也要说白：
    **墓碑行自己的状态列在这一读法下不可见**——按状态数墓碑是另一格。
    表达式**只构造一次**并在 select 与 group_by 上复用同一个对象，这样 `ONLY_FULL_GROUP_BY`
    看到的分组表达式与被投影的逐字相同（写成两次独立构造在 MySQL 上会因文本不同而报 1055）。
    """
    return case((deleted_at.is_not(None), _SOFT_DELETED_BUCKET), else_=cast(status, String()))


def _read_queue(session: Session, tenant: int, window_start: datetime, now: datetime) -> QueueZone:
    """第①区：`ingest_job` 的存量，不折窗（口径三）。五次聚合读。"""
    job_status = cast(IngestJob.status, String())
    status_rows = session.execute(
        select(job_status, func.count()).where(IngestJob.tenant_id == tenant).group_by(job_status)
    ).all()
    statuses = _counts_by_raw(status_rows)

    job_kind = cast(IngestJob.kind, String())
    kind_rows = session.execute(
        select(job_kind, func.count())
        .where(IngestJob.tenant_id == tenant, IngestJob.status.in_(_QUEUE_LIVE_STATUSES))
        .group_by(job_kind)
    ).all()

    pending_row = session.execute(
        select(
            func.min(IngestJob.created_at).label("oldest_at"),
            func.sum(case((IngestJob.run_after > now, 1), else_=0)).label("deferred"),
        ).where(IngestJob.tenant_id == tenant, IngestJob.status == JobStatus.PENDING)
    ).one()

    stale_running = session.execute(
        select(func.count()).where(
            IngestJob.tenant_id == tenant,
            IngestJob.status == JobStatus.RUNNING,
            IngestJob.locked_at.is_not(None),
            IngestJob.locked_at < now - timedelta(seconds=CLAIM_TIMEOUT_SECONDS),
        )
    ).scalar_one()

    closed_in_window = session.execute(
        select(func.count()).where(
            IngestJob.tenant_id == tenant,
            IngestJob.created_at >= window_start,
            IngestJob.status.in_(_QUEUE_TERMINAL_STATUSES),
        )
    ).scalar_one()

    return QueueZone(
        pending=statuses.get(JobStatus.PENDING.value, 0),
        running=statuses.get(JobStatus.RUNNING.value, 0),
        succeeded=statuses.get(JobStatus.SUCCEEDED.value, 0),
        failed=statuses.get(JobStatus.FAILED.value, 0),
        canceled=statuses.get(JobStatus.CANCELED.value, 0),
        rejected=statuses.get(JobStatus.REJECTED.value, 0),
        unrecognized_status_rows=sum(
            count for raw, count in statuses.items() if raw not in _QUEUE_STATUSES
        ),
        by_kind=_enumerated(tuple(kind.value for kind in JobKind), _counts_by_raw(kind_rows)),
        deferred=_summed(pending_row.deferred),
        oldest_pending_at=pending_row.oldest_at,
        stale_running=int(stale_running),
        closed_in_window=int(closed_in_window),
    )


def _read_content(session: Session, tenant: int) -> ContentZone:
    """第②区：MySQL 侧的内容账面。四次聚合读，一条也不折窗（口径三）。"""
    kb_bucket = _status_bucket(KnowledgeBase.deleted_at, KnowledgeBase.status)
    kb_rows = session.execute(
        select(kb_bucket, func.count()).where(KnowledgeBase.tenant_id == tenant).group_by(kb_bucket)
    ).all()
    kb_counts = _counts_by_raw(kb_rows)
    kb_tombstones = kb_counts.pop(_SOFT_DELETED_BUCKET, 0)

    doc_bucket = _status_bucket(Document.deleted_at, Document.status)
    doc_rows = session.execute(
        select(doc_bucket, func.count()).where(Document.tenant_id == tenant).group_by(doc_bucket)
    ).all()
    doc_counts = _counts_by_raw(doc_rows)
    doc_tombstones = doc_counts.pop(_SOFT_DELETED_BUCKET, 0)

    version_status = cast(DocumentVersion.status, String())
    version_rows = session.execute(
        select(
            version_status.label("raw"),
            func.count().label("total"),
            func.sum(case((DocumentVersion.is_active, 1), else_=0)).label("active"),
        )
        .where(DocumentVersion.tenant_id == tenant)
        .group_by(version_status)
    ).all()

    chunk_row = session.execute(
        select(
            func.count().label("total"),
            func.sum(case((Chunk.is_active, 1), else_=0)).label("visible"),
            func.sum(Chunk.token_count).label("tokens"),
        ).where(Chunk.tenant_id == tenant)
    ).one()

    return ContentZone(
        knowledge_bases=_enumerated(
            tuple(status.value for status in KnowledgeBaseStatus), kb_counts
        ),
        knowledge_base_soft_deleted=kb_tombstones,
        documents=_enumerated(tuple(status.value for status in DocumentStatus), doc_counts),
        document_soft_deleted=doc_tombstones,
        versions=_enumerated(
            tuple(status.value for status in VersionStatus),
            _counts_by_raw([(row.raw, row.total) for row in version_rows]),
        ),
        active_versions=sum(_summed(row.active) for row in version_rows),
        chunk_rows=_summed(chunk_row.total),
        chunk_visible_rows=_summed(chunk_row.visible),
        chunk_tokens_estimate=_summed(chunk_row.tokens),
    )


def _read_answer(session: Session, tenant: int, window_start: datetime) -> AnswerZone:
    """第③区：窗口内的问答流量。两条聚合读 + 一条逐行有界读（口径四）。"""
    is_answer = QaMessage.role == MessageRole.ASSISTANT
    in_window = (QaMessage.tenant_id == tenant, QaMessage.created_at >= window_start)
    totals = session.execute(
        select(
            func.sum(case((QaMessage.role == MessageRole.USER, 1), else_=0)).label("questions"),
            func.sum(case((is_answer, 1), else_=0)).label("answers"),
            func.sum(case((and_(is_answer, QaMessage.is_degraded), 1), else_=0)).label("degraded"),
            func.sum(case((is_answer, QaMessage.tokens_input), else_=0)).label("tokens_in"),
            func.sum(case((is_answer, QaMessage.tokens_output), else_=0)).label("tokens_out"),
            func.sum(case((and_(is_answer, QaMessage.tokens_output.is_(None)), 1), else_=0)).label(
                "unaccounted"
            ),
            func.sum(case((and_(is_answer, QaMessage.latency_ms.is_(None)), 1), else_=0)).label(
                "latency_missing"
            ),
        ).where(*in_window)
    ).one()

    refusal_rows = session.execute(
        select(QaMessage.refusal_reason, func.count())
        .where(*in_window, is_answer, QaMessage.refusal_reason.is_not(None))
        .group_by(QaMessage.refusal_reason)
    ).all()

    answer_rows = session.execute(
        select(QaMessage.latency_ms, QaMessage.degraded_codes)
        .where(*in_window, is_answer)
        # 次序不影响读数（分位数与码计数都与行序无关），但 limit 要有确定次序才谈得上可重放
        .order_by(QaMessage.id.desc())
        .limit(MAX_OPS_LATENCY_ROWS + 1)
    ).all()
    if len(answer_rows) > MAX_OPS_LATENCY_ROWS:
        raise ValidationError(
            f"窗口内答案超过 {MAX_OPS_LATENCY_ROWS} 条，延迟分位数拒绝按截断后的样本计算；"
            "请缩小窗口小时数"
        )

    latencies = sorted(int(row.latency_ms) for row in answer_rows if row.latency_ms is not None)
    code_counts: dict[str, int] = {}
    unreadable = 0
    for row in answer_rows:
        codes = row.degraded_codes
        if not isinstance(codes, list):
            # 列默认写下的是 list，非 list 只能是脏值或绕过构造点的写者（口径五）
            unreadable += 1
            continue
        for code in codes:
            if isinstance(code, str):
                code_counts[code] = code_counts.get(code, 0) + 1
            else:
                unreadable += 1

    refusal_counts = _counts_by_raw(refusal_rows)
    return AnswerZone(
        questions=_summed(totals.questions),
        answers=_summed(totals.answers),
        degraded_answers=_summed(totals.degraded),
        refused_answers=sum(refusal_counts.values()),
        refusal_reasons=_open(refusal_counts),
        latency_samples=len(latencies),
        latency_missing=_summed(totals.latency_missing),
        latency_p50_ms=_percentile(latencies, 50),
        latency_p95_ms=_percentile(latencies, 95),
        latency_max_ms=latencies[-1] if latencies else None,
        tokens_input=_summed(totals.tokens_in),
        tokens_output=_summed(totals.tokens_out),
        tokens_unaccounted=_summed(totals.unaccounted),
        degraded_codes=_open(code_counts),
        degraded_codes_unreadable=unreadable,
    )


def _read_activity(
    session: Session, tenant: int, window_start: datetime, now: datetime
) -> ActivityZone:
    """第④区：窗口内的审计账与现役会话。三次聚合读。"""
    action_rows = session.execute(
        select(AuditLog.action, func.count())
        .where(AuditLog.tenant_id == tenant, AuditLog.created_at >= window_start)
        .group_by(AuditLog.action)
    ).all()

    distinct_actors = session.execute(
        select(func.count(func.distinct(AuditLog.actor_id))).where(
            AuditLog.tenant_id == tenant,
            AuditLog.created_at >= window_start,
            AuditLog.actor_id.is_not(None),
        )
    ).scalar_one()

    active_sessions = session.execute(
        select(func.count()).where(
            UserSession.tenant_id == tenant,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
        )
    ).scalar_one()

    action_counts = _counts_by_raw(action_rows)
    return ActivityZone(
        audit_rows=sum(action_counts.values()),
        audit_actions=_open(action_counts),
        distinct_actors=int(distinct_actors),
        active_sessions=int(active_sessions),
    )


def _read_upstream(breaker: CircuitBreaker | None) -> UpstreamZone:
    """第⑤区：把「没装配」与「装配了但一次都没调用」分开交出（口径五）。"""
    if breaker is None:
        return UpstreamZone(instrumented=False, buckets=())
    return UpstreamZone(instrumented=True, buckets=breaker.snapshot())


def read_ops_snapshot(
    session: Session,
    *,
    tenant_id: int,
    operator_id: int,
    window_hours: int = DEFAULT_OPS_WINDOW_HOURS,
    breaker: CircuitBreaker | None = None,
) -> OpsSnapshot:
    """一次五区运维快照。只读、零提交，闸在服务层第一句。

    `breaker` 是**注入缝而不是默认装配**：本层不造熔断器，也不从别处摸一枚过来。生产 HTTP 通路的
    调用方（`api/ops.py`）交的是 `app.state.breaker`（2026-12-21 起），所以第⑤区经 HTTP 是
    **本副本**的真读数；不传的直调方照旧拿到 `instrumented is False`。缝留在这里，是为了让
    「装不装」这个决定落在调用点而不是落在读端。而它交出的永远是**本进程那一份**状态：
    多副本部署下每个副本各一份，跨副本聚合零实现（模块头未交付清单第一条）。

    签名不吃 `ActorContext` 而是两个坐标，与 `services/audit/reads.py` 同形：
    本层要知道的是「哪个租户、谁来读」，不是「请求长什么样」。
    """
    require_ops_reader(session, tenant_id=tenant_id, user_id=operator_id)
    window = _window_hours_or_raise(window_hours)
    now = utc_now()
    window_start = now - timedelta(hours=window)

    return OpsSnapshot(
        generated_at=now,
        window_hours=window,
        queue=_read_queue(session, tenant_id, window_start, now),
        content=_read_content(session, tenant_id),
        answer=_read_answer(session, tenant_id, window_start),
        activity=_read_activity(session, tenant_id, window_start, now),
        upstream=_read_upstream(breaker),
    )


__all__ = [
    "DEFAULT_OPS_WINDOW_HOURS",
    "MAX_OPS_LATENCY_ROWS",
    "MAX_OPS_WINDOW_HOURS",
    "ActivityZone",
    "AnswerZone",
    "ContentZone",
    "OpsSnapshot",
    "QueueZone",
    "Tally",
    "UpstreamZone",
    "read_ops_snapshot",
]
