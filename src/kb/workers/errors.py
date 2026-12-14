"""任务层的错误类型。

分界沿用 `services/indexing/errors.py`：**数据边界事实**用 `AppError` 子类（有 code 与
http_status，P6 的端点与后台列表直接映射），**形状错误**用 `ValueError`（那是调用方代码
的 bug，不该伪装成 4xx）。混用的代价是排查方向错——把「有人把 `datetime.now(UTC)` 传进来了」
说成 409，运维会去查数据库而不是查那次提交。

形状错误（列宽、正负、naive/aware）在 `checks.py` 里直接抛 `ValueError`，不进本文件。

**2026-12-14 步 AC 起本文件两种永久性都有**：`JobStateError` / `LeaseLostError` 走
`runner` 的重试通道（退避后 `fail`），`JobDocumentDeletedError` 走永久通道（第一轮 `abandon`
落 `rejected`）。这一点值得单独记一句而不是留在类里：此前这里三条全是可重试的，
「worker 层的错误 = 该再跑一次」是本文件旧 docstring 的隐含读法，而 `is_permanent`
是按**类**声明的——新写一条时「它继承的是哪个基类」就是那个判定本身。
"""

from __future__ import annotations

from ..core.errors import AppError, PermanentFailureError

__all__ = ["JobDocumentDeletedError", "JobStateError", "LeaseLostError"]


class JobStateError(AppError):
    """库里的现状与结算/回收的前提对不上。HTTP 409。

    三种触发都是「两侧不一致，该修的是调用方」：job 行不存在、要结算的行不在 running、
    入队时给出的键与既有行冲突到无法调和。与 `ChunkWriteStateError` 同族——走到这一步
    说明 MySQL 自己矛盾了，或者有人绕过了这一层直接改表。
    """

    http_status = 409
    code = "job_state"


class LeaseLostError(JobStateError):
    """结算者已不是当前持有者。HTTP 409，但单独一个类型。

    它与「行不存在」必须能分开判：前者意味着**两个 worker 同时跑完了同一条 job**——租约
    太短、handler 卡死过、或者时钟不一致，是必须被点名的事件；后者只是调用方手里的 id 是猜的。
    合成一个类型的话，运维只能靠读错误文本分诊，而错误文案是最先被人顺手改掉的东西。
    """

    code = "job_lease_lost"


class JobDocumentDeletedError(PermanentFailureError):
    """这一跳指向的文档已经软删，跑它没有任何出路。HTTP 409，但**带永久标记**。

    它是 `workers/` 里第一个 `PermanentFailureError` 子类（此前本文件只有可重试的两条），
    与上面那两条的分界是**永久**而不是状态码：`deleted_at` 不会因退避消失，
    重跑第 2、3 轮读到的还是同一块墓碑。判反的代价要说清楚——把它当可重试，
    worker 会带着它跑完整条链能跑的动作然后落 `failed`：PARSE 那一支白下载一次原件，
    EMBED 那一支白烧完整版 embedding（最贵的一跳），且终态从 `rejected` 变成 `failed`，
    运维据此去查「上游抖动」而真正的事实是「有人删了这篇」。反向判反（把该重试的挂上标记）
    的代价在 `core/errors.py:PermanentFailureError` 那条里，两句话不是同一条理由。

    **它只在 worker 通路上产，不经任何 HTTP 出口**，因此在 `docs/api.md` 里挂
    「已定义但尚未对外」那张表而不是可达码表（`tests/test_api_docs.py` 按 AST 覆盖全集，
    且两张表不许共用一个码）。

    **与 `services/indexing/vectorize.py` 的 `vector_write_state` 是同一条事实的两个码，
    这不是重复而是分工**（CLAUDE.md 规矩 10）：那一支说的是「MySQL 的现状与写侧声明不符」
    （缺版本行、归属不符、墓碑在场三件事共用一条 409，**不带**永久标记），它的读者不只
    worker——`tests/test_mainline_lite.py` 与 `tests/eval_seed.py` 直调 `vectorize_version`，
    那条判定因此必须留着，摘掉就等于让那两个入口失去 fail-closed。本码的产地在 handler 入口，
    排在任何字节读与 RPC 之前，于是 worker 通路上的判定**先**到这里：同样一篇已删文档，
    走 worker 第一轮落 `rejected` 且一颗 embedding 都不烧，走直调仍是那条非永久 409。
    窗口里（入口判定之后、`vectorize_version` 之前被并发删掉）落的还是那一支，
    下一轮重跑时入口判定接管并判死——**两码各挡一段，不互相顶替也不合并**。
    """

    http_status = 409
    code = "job_document_deleted"
