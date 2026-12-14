"""导入链服务层的错误类型（今天只有激活那一条）。

形状照 `services/indexing/errors.py`：**数据边界事实**用 `AppError` 子类（有确定的 code 与
http_status），**形状错误**用 `ValueError`（我方代码的 bug，规矩 21 → 500）。本层不复用
`states.py:StateConflictError` 表达「有别的版本在生效」，见下面那条反驳——两者处置不同。

放这里而不是塞进 `indexing/errors.py`：这一族说的是「一份文件凭什么进入对外可见」，
与「块与向量怎么写」是两个模块；`activation.py` 一个索引 RPC 都不发，让它去 import 索引层的
错误类型，等于把分层方向倒过来。
"""

from __future__ import annotations

from ...core.errors import PermanentFailureError

__all__ = ["ActiveVersionConflictError"]


class ActiveVersionConflictError(PermanentFailureError):
    """同一文档里已有别的版本在生效，本跳拒绝再放行一版。HTTP 409，**永久失败**。

    名字点的是**冲突的事实**（已有一版 active）而不是**发起的动作**（激活）：动作只有一个，事实
    有两种读法（指针被占 / 另有 active 行），detail 里 `occupier_version_id` 说的就是前者。

    409 在这里成立，但必须先反驳 `core/errors.py` 自己那段话——`PermanentFailureError` 的
    docstring 逐字写着：

        「409 一族都该判死」这句话里有两个方向相反的错：409 里大多数是**两侧读到不一致**
        （`JobStateError` / `LeaseLostError` / `StateConflictError` / `VectorWriteStateError`），
        那是竞争，退避之后重跑正是解法，判死等于把可自愈的抖动变成人工工单

    本码不在它说的那个多数里。「兄弟版本是 active」**不会因为退避而消失**——那一行是别的版本写的，
    重跑第 2 次、第 3 次读到的还是同一个事实，完全落在同一个 docstring 给的定义上（:33
    「重跑同一行、同一份输入，必然得到同一个结果」）。它是**代码缺口**（多版本替换没做，见
    `.claude/rules/ingest.md` 的未收口项），不是时序窗口。反过来，与它同码族的 `StateConflictError`
    （409、**不**永久）等的是前驱跑完，两者挂同一个 code 就是把「改 handler」与「等一等」压进
    一条日志（规矩 10）。这一对同为 409 而 `is_permanent` 相反，正是
    `tests/test_core_error_permanence.py` 那条「标记由族声明、不由状态码推断」的活样本。

    也不采纳 422（与 `ChunkUnstorableError` / `ChunkNothingToIndexError` 同码）：422 的语义是
    「内容/格式不合用」，而这里内容是好的、失败的是**状态**——用 422 就是拿一个码顶替另一个码。

    **判死而不是就地替换**是本轮的范围裁决（P6 第二轮步 I：只做首个版本生效）。索引侧的
    `is_active` 只有「置真」一条路（`vectorstore/client.py:activate_chunks`，恒写 True），
    MySQL 侧的降档投影不到 Milvus；就地换版会留下「MySQL 说新版生效、召回的是旧版」的双真相。
    今天生产里产不出这一支（`intake.py` 恒写 `version_no=1`，同 sha 重传走去重不建行），
    所以这道闸不是给常态设的，而是接上「重新导入产生 v2」那天**会先变红**的那条线。
    """

    http_status = 409
    code = "active_version_conflict"
