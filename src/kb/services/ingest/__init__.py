"""导入链的服务层：从「一坨上传字节」到「一条可被领走的 job」，以及这条链的状态语义。

五个模块，各自只有一件事：

| 模块 | 职责 |
|---|---|
| `states.py` | `document_version.status` 的迁移表——**唯一**声明处，按写者点名的六个边集 |
| `keys.py` | 导入链四跳的 `dedupe_key` 拼串——**唯一**拼串处 |
| `intake.py` | `accept_upload`：`document` + `document_version` + `store_raw` + `enqueue(PARSE)` |
| `activation.py` | `activate_version`：版本级 `is_active` 与现役指针的**唯一写者**，并物化主体集 |
| `progress.py` | `read_job_progress`：`ingest_job` 的窄读，HTTP 面读作业进度的**唯一**通路 |

`errors.py` 是本包的错误声明处（今天只有 `ActiveVersionConflictError` 一条，永久失败）。
后面还要落在这里的是 `cancel_pending_jobs` 的服务侧包装。今天这五个模块**就是**本包的全部。

前四个写「文档与版本」，`progress.py` 读「作业」——放进来而不是塞进 `workers/` 的理由与其余四个相同：
`workers/` 的两个出口按 `workers/__init__.py:66` 那条裁决**只给快照、不给 `IngestJob` 实体**，
而 HTTP 侧要的既不是 `ClaimedJob`（它没有 `status` / `finished_at`）也不该是实体。

为什么这几样要放在同一个包里，而不是塞进 `services/indexing`：`indexing` 管的是「块与向量怎么写」，
而这一层管的是「一份文件凭什么进入这条链、现在走到哪一档」。把迁移表放进 `indexing`，
`workers/hop_parse.py` 的 PARSE handler 就要为一个状态判断 import 索引层——而 PARSE 连一次
索引 RPC 都不发。

三条跨层口径（写错会静默出错，完整推理在各模块 docstring 里）：

1. **状态只有这一张表**。判据散到各跳自己 `if status == ...`，改一处漏四处，而漏的那一处
   表现是「文档卡在 INDEXING 不动」，与「worker 没跑」不可区分。表按**写者**点名，
   `INTAKE` 与 `SETTLE` 因此必须在场——它们都不是 job，恰是最容易被漏掉的两个写者。
2. **每一跳的入口集含它自己的出口值（自环）**。租约超时后 worker 重领同一条 job，而上一跳
   很可能已把状态推到出口；入口只认前驱档会让重放永久 409 直到烧尽 `max_attempts`。
3. **对象先于版本行，行先于提交**。`store_raw` 需要 `document_id` 建键，所以 `document` 先
   flush；版本行 / job 行任一步失败走 `delete_raw` 补偿。本层**只 flush 不 commit**，
   提交点只有 `core/db_sync.get_session` 与 `workers/runner.run_once`。

`Session` 与 ORM 模型允许出现在服务层（本包因此收 `session: Session`），但**不在**
`chunking` / `parsing` / `evaluation` 三个纯函数层——`intake.py` 因此从 `parsing.registry`
只取探测结论与 `FORMAT_MIMES`，不碰 IR 之外的东西。运行时同样不 import `Settings`：
把配置翻成标量是 HTTP 调用点的事（上传端点在 `api/documents.py`，本包不预设它的文件名），
同 `workers/handlers.py` 收标量而不收配置对象的口径。

`require_within_upload_cap` 从本包**公开**，是因为 `api/deps.py` 的有界读取要复用同一处判据与
同一句话。413 的文案写两处就会漂移成「上传上限」与「解析上限」两种说法，而它们指向的是
两个不同的配置项——与「ACL 判定只有一处」同一条理由。
"""

from __future__ import annotations

from .activation import ActivationResult, activate_version
from .errors import ActiveVersionConflictError
from .intake import (
    FIRST_VERSION_NO,
    INTAKE_STATUS,
    IntakeResult,
    accept_upload,
    require_within_upload_cap,
)
from .keys import FIRST_ATTEMPT, HOP_KINDS, hop_dedupe_key
from .progress import JobProgress, read_job_progress
from .states import (
    TRANSITIONS,
    Edge,
    StateConflictError,
    StatusWriter,
    authorize,
    entry_states,
    exit_states,
    require_entry,
)

__all__ = [
    "FIRST_ATTEMPT",
    "FIRST_VERSION_NO",
    "HOP_KINDS",
    "INTAKE_STATUS",
    "TRANSITIONS",
    "ActivationResult",
    "ActiveVersionConflictError",
    "Edge",
    "IntakeResult",
    "JobProgress",
    "StateConflictError",
    "StatusWriter",
    "accept_upload",
    "activate_version",
    "authorize",
    "entry_states",
    "exit_states",
    "hop_dedupe_key",
    "read_job_progress",
    "require_entry",
    "require_within_upload_cap",
]
