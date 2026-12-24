"""权限触发点 → 一条 `ACL_RECOMPUTE` 作业：要不要排队只在这里判一次。

`services/acl/recompute.py` 从 P1 起就带着 `plan_for` / `enqueues_job` / `dedupe_key` 这套
「计划与键的词汇」，但**零消费者**——计划表画好了而没人照着排队，等于撤销仍然没有路径生效。
本模块是那张表进 `workers/` 的唯一入口，也是 `enqueues_job()` 的第一个消费者。

放在 `workers/` 而不是 `services/acl/`：判据是「**排任务**这件事不进权限判定层」，而不是「跨层
import 被禁」——后者是本模块 2026-12-13 之前的自陈，且本来就已不成立（`services/ingest/keys.py`、
`intake.py`、`activation.py` 都借了 `workers/checks.py` 的形状守卫，而步 K 起 `intake.py` 还直接
import 了本模块）。真实边界因此更窄也更可守：
**今天连 `services/acl/**` 也不再是零 import 本模块**（2026-12-13 步 Q：`acl/grants.py` 在加/撤
授权的同一事务里调本模块的 `dispatch_acl_change`，这是 `services/acl` 第一个 `workers/*` import）。
所以这条边界不能再读成「权限层不碰队列」，它剩下的内容是**排 ACL 作业只有本模块一个入口**。
撒「任务队列进每个权限调用点」这件事由
**位置**挡住——授权侧要排队就得调 `dispatch_acl_change`，它顺手把 `enqueues_job()` 那道「该不该排」的
判定一起做了，没有第二个地方能自己拼一行 `ingest_job`。

四条口径：

1. **不该排队返回 `None`，不抛错。** 四个组织事件（部门移动、调岗、标签改归属、离职）的计划
   是「只让查询期主体缓存失效」，落一行 job 反而是**错**的：排队会把收权推迟到「有 worker 领到
   它」那一刻，而那个窗口里文档照旧可见。调用方读 `None` 为「本次没有异步动作」。
2. **`batch` 必填，键的三段缺一不可。** `ingest_job` 的终态行只改状态、不删行，因此
   `(tenant_id, dedupe_key)` 的唯一约束与 outbox 那条同样是**永久**的。键里若只有
   (触发点, 文档)，「一周后同一文档又收了一次权」会被判成重复事件丢掉——撤销静默不生效，
   正是最难查的那类越权。完整推理在 `recompute.dedupe_key` 的 docstring 里，这里只留消费点。
3. **payload 只带 `trigger`，不带业务事实。** 与 `handlers.py` 第一条成对：快照是排队那一刻的
   意图，handler 跑起来时主体集可能又变了。`document_id` 走**列**而不是塞进 payload——它是
   `queue._require_target` 的校验对象（不存在 / 跨租户 → 409），也是领取快照里的坐标；
   藏在 payload 里就没人校验它属不属于本租户。
4. **`version_id` 恒为 `None`。** ACL 的作用域是文档（`document_acl.document_id`），索引重写
   覆盖该文档**全部版本**的行（含 `is_active=False` 的历史行）。带 version_id 会把 EMBED 那套
   「一版一条」的坐标语义混进来，而「只刷这一版」恰是撤销滞留的形状。

只 flush 不 commit（`enqueue` 自己就是只 flush，本层不越过它）：改档位与排任务必须在调用方
同一个 unit of work 里一起落住或一起回滚。「档位已写进 MySQL 而任务丢了」没有重试入口——
那批索引会一直停在旧主体集上，而库面上看着完全正确。

**调用方（2026-12-13 步 Q 更新）**：三个文件共四处（`grants.py` 加与撤各一处），
且**都真能被领到**（五个 kind 已全部注册进 `processes/worker.py:build_handlers`）。
`services/ingest/intake.py` 在受理同一事务里派 `AclTrigger.DOCUMENT_LEVEL_CHANGED`，
是**第一个在时间上跑通的**——一篇新文档的主体集必须有人第一次排出来，否则 EMBED 在烧
第一颗 embedding 之前读 `document_acl` 必然 409，退避到烧满 `max_attempts` 落 `failed`，
而 INDEX 永远排不出来；`workers/hop_index.py`（步 I）在版本激活后派
`AclTrigger.VERSION_ACTIVATED`，走的是同一批事实的「索引侧对齐」语义。两者不重叠也不互相兜底：
前者保证有集合，后者保证新版生效时索引行跟着刷。第三个是 `services/acl/grants.py`（同日步 Q），
**第一次在「改授权」这一侧接上派发**——`GRANT_ADDED` / `GRANT_REVOKED` 两档此前有档位、零生产者，
「管理员撤了权，文档照旧可见」就是那一格的形状。剩下一个入口是名册变更（本轮步 C' 的
`services/roster/`；2026-12-15 之前这里写的是「通讯录回调（P7）」，回调一族随三家 IM 整族作废）。

接入时必须带的信息：`batch` 在同批事件内稳定、跨批不同。**可复算串优先**，两处已落的都是它
（`intake:{version_id}` / `grant:{grant_id}`），uuid 只在「事件本身没有可复算坐标」时才用——
**今天没有任何生产派发点走那一支**（`grep -rn "uuid" src/kb/services/acl/grants.py` 只命中一句
「不用 uuid4」的理由，三处 batch 都是可复算串）。2026-12-15 之前这里举的例子是「P7 的企微事件 id」，
回调一族随三家 IM 整族作废，那个例子因此从「以后的」变成「不再有」。理由不是省一行：
uuid 让重放**多排一个作业**——同 sha 重传走去重命中不建
新 version，带 uuid 却每次都排得出新 job，而那一版内容一点没变；`grant:{grant_id}` 配上
`add_grant` 的「已存在就不派发」才是真幂等。`enqueue` 的回读幂等**只在 batch 可复算时才是保护**。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..services.acl import (
    AclTrigger,
    dedupe_key,
    enqueues_job,
    plan_for,
)
from .checks import require_positive_id
from .queue import enqueue

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from ..db.models import IngestJob

__all__ = ["TRIGGER_PAYLOAD_KEY", "dispatch_acl_change"]

#: `payload` 里唯一的键：这条 job 因哪个触发点排起来。
#:
#: 与 `handlers.EXPECTED_CHUNKS_KEY` 同类，但**有生产者**（就是本模块）。键名写在派发侧而不是
#: handler 侧，因为「谁负责写它」在这里；handler 只读它做对账留痕，不参与判定（见那里的
#: `_report_acl_drift`）。注册点若要把这个键名喂给 handler，从本模块 import。
TRIGGER_PAYLOAD_KEY = "trigger"


def dispatch_acl_change(
    session: Session,
    *,
    tenant_id: int,
    trigger: AclTrigger,
    document_id: int,
    batch: str,
    request_id: str | None = None,
) -> IngestJob | None:
    """按触发点排一条 `ACL_RECOMPUTE`；该触发点不排队就返回 `None`。

    `request_id` 是**透传位**而不是本层的判定：本模块不知道「这一发是谁叫我排的」，那是调用点
    （HTTP 侧的 `grants.py` / `intake.py` 手里有 `ActorContext`，worker 侧的 `hop_index.py` 手里
    只有上游作业那一行）唯一知道的事。透传而不是在这里造，理由与 `enqueue` 那条「不兜底」同：
    造出来的 id 会把「没有请求」说成「有一个我们造的请求」。

    形参带默认值 None **不是为了「四个调用点可以分批改」**（那批已在本轮一次改完），而是留给
    合法没有请求的通路：0010 之前的历史作业行、以及没有 `ActorContext` 的调用方。而「留口子」与
    「漏接」在库里同形——那一行都是 NULL——所以漏接一处的表现是那一路径排出的作业**永远 NULL 而
    没有任何地方会说这件事**。清点因此按 AST 扫全树、按 `(文件, 函数, 被调名)` 点名十二处
    （九处排点 + 三处端点），漏掉一处或新长一处未登记都当场红：
    `tests/test_request_id_call_sites.py`（与 `handlers.py` 那几张配额表同一族做法）。

    返回的是 `enqueue` 的那一行——**新建的或既有的那一条，两者不可区分**（同批内第二次派发，
    比如一次导入既改了档位又加了授权，会回读同一行）。本层不为「到底新排了几条」开接口：
    调用方要这个数就自己带个计数器进 `batch`，或在派发点记日志。把它做成返回值的一部分会让
    「既有的那条也算一次派发成功」这种读法混进每个入口，而那正是幂等**应该**看起来的样子。

    守卫的顺序是硬的：三个形状守卫排在任何查询之前。`dedupe_key` **不能**替掉前两条——实测
    `document_id=True` 会通过它的 `<= 0` 判定并把键拼成 `...:grant_added:True:x`（与
    `7` 是两个键 ⇒ 同一文档排两条 job，而幂等正是这个键唯一的作用），`document_id="7"` 则
    在里面抛裸 `TypeError`。两类都不是 4xx，也指不回是哪一列。
    """
    tenant = require_positive_id("tenant_id", tenant_id)
    document = require_positive_id("document_id", document_id)
    resolved = _require_trigger(trigger)
    if not enqueues_job(resolved):
        return None

    plan = plan_for(resolved)
    kind = plan.job_kind
    if kind is None:  # pragma: no cover - 与上面那句读的是同一张表的同一列
        # 只在有人把 `enqueues_job` 或计划表改成两者不一致时到这儿。留着是为了让**那种**改动
        # 报成一句指向计划表的话，而不是把 None 交给 `enqueue` 的 `_require_kind` 去拒。
        raise ValueError(
            f"触发点 {resolved.value} 的计划自相矛盾：enqueues_job 为真而 job_kind 为空"
        )

    if not isinstance(batch, str):
        # `dedupe_key` 先做 `batch.strip()`，None 进去是一句裸 AttributeError
        raise ValueError(f"batch 必须是字符串（收到 {type(batch).__name__}）")
    key = dedupe_key(resolved, document, batch=batch)

    return enqueue(
        session,
        tenant_id=tenant,
        kind=kind,
        dedupe_key=key,
        payload={TRIGGER_PAYLOAD_KEY: resolved.value},
        document_id=document,
        version_id=None,
        request_id=request_id,
    )


def _require_trigger(value: object) -> AclTrigger:
    """把触发点收进枚举。**必须在这儿做**，不能指望 `plan_for` 替你报错。

    `AclTrigger` 是 `StrEnum`，实例与它的 value 哈希相同（实测 `hash(...) == hash("grant_added")`，
    且 `PLAN_TABLE` 按裸串取值命中）。于是传裸串时 `enqueues_job` 照样放行，一路走到
    `dedupe_key` 取 `trigger.value` 才炸一句 `AttributeError: 'str' object has no attribute
    'value'`——既不是 4xx（`core/errors.py` 只映射 `AppError`），也不指向触发点这一格。
    一次构造期转换顺带做完两件事：认 value（裸串在这里就变成成员），以及把**不认识**的值以
    `ValueError` 挡在任何查询与写入之前。与 `queue._require_kind` 同一个形状、同一句文案结构。
    """
    if isinstance(value, AclTrigger):
        return value
    try:
        return AclTrigger(value)  # type: ignore[arg-type]
    except ValueError as exc:
        raise ValueError(f"trigger 必须是 AclTrigger 或其 value（收到 {value!r}）") from exc
