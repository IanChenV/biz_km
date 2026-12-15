"""身份上下文：工具能看见的唯一一个「谁在问」。

「身份绝不来自模型」这条定案的全部重量落在这个文件上。`ToolSpec` 在注册期把身份类字段名黑名单
掉，`ResolvedTool.call` 在运行期把未知键拒掉，两道闸之间的交接件就是这里的 `ActorContext`：
装配点显式构造、显式传入，工具签名里只有它。

三条会在日后被人写歪的口径：

1. **身份只有一个来源。** `actor_user_id` 与 `principal_view.user_id` 必须相等，不等就拒构造。
   两处不等时「以谁为准」取决于工具先读哪一个字段，而两种读法都不报错——那正是权限最坏的
   形状：一次看起来成功的查询用错了主体集。
2. **必须是「一个具体的人」。** `actor_user_id` 不接受 `None`：业务工具查的是「我的」报销与
   订单，没有人就没有答案。放一个匿名进来，就等于让装配点自行决定「匿名按谁的身份查」，
   那是比「模型多塞一个 `user_id`」更直接的一条后门，而它在代码里长得完全正常。真要做
   匿名入口，先想清楚它拿哪些工具，再在这里开一个显式的、不带业务工具的形态。
   （2026-12-15 之前这里写的是「匿名/机器人入口」，机器人入口随三家 IM 整族作废；P8 换成
   自建 Web 界面，而它走的是已登录会话——所以「没有具体的人」这一档今天连候选生产者也没有，
   留着的是「别为它偷偷放开 `None`」这条判据本身。）
3. **`principal_view` 不由本层计算。** 它是 `services/retrieval/principals.py:principals_for_user`
   那份展开结果的载体（复用而不是新造身份抽象——多一个身份类型就多一个「两套判据各自演进」的
   机会）。本层只**携带**它，可见性仍然只在 `acl` 一处判：工具的 `citations` 走 `load_citations`
   那道 MySQL 闸，`kb_search` 走检索层已有的过滤。
4. **`request_id` 的宽度在这一层挡。** 它是 `audit_log.request_id` 的列宽，而它的来源是**上游
   trace 头**（P6 之后是外部可控字节）。不挡的下场是 SQLite 全绿、真库 INSERT 撞 1406，
   且报错发生在审计行而不是问答上——排查的人会先查权限，不会先查一个请求头。
   `actor_id` 反过来**不需要**闸：它是 `FK user.id`，`_require_positive` 之后落不进列只可能是
   那个用户根本不存在，那是引用完整性在说话而不是宽度。

`session` 在这里是**同步** `Session`，与 `services/indexing` 同一取向（理由见其 docstring：
worker 侧本来就是同步进程）。它是只读用的——工具写库属 P6，届时要么走 `queue`，要么把这条
字段的语义收紧成「只读投影」，不许在这里悄悄开始写。

**串行是一条结构约束，不是性能取舍**：这张对象会被若干工具与图节点共享引用，而同步 `Session`
既不是线程安全也不是可重入事务。⑤ 落地的 `tools` 节点按 `tool_calls` **原序串行**执行
（`tests/test_agent_nodes.py::test_the_tools_node_runs_the_calls_in_declared_order` 钉的就是
这条顺序，另外它还钉「审计 `step` 序 == 副作用序」——`audit_log.created_at` 只有秒精度，
那一列里的整数是唯一能定序的东西）。把工具改成并行分支（LangGraph 在同一超步里天然可以）
就会得到 `InvalidRequestError` 或半截回滚，且测试会先红在轨迹稠密性上而不是炸在库里。
真要并行，这个字段得先换成**工厂**而不是实例——先例是 `workers/heartbeat.py`：Session 工厂
必须由调用方注入，不能从 `session.get_bind()` 自己造。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from kb.services.retrieval.principals import PrincipalView

#: `audit_log.request_id` 的列宽（`db/models/audit.py` 的 `String(64)`）。
#:
#: 这里**照数值复制**而不是 import 模型常量，与 `chunking/draft.py` 同一条取向：这一层不把
#: ORM 类型带进运行时 import 图（`sqlalchemy` 今天只有 TYPE_CHECKING 一处，AST 用例的注释
#: 就是按那个写的）。漂移由 `tests/test_agent_context.py` 反射 `AuditLog.request_id.type.length`
#: 钉住——**这比行号注释可靠**：`draft.py` 那句「对齐 content.py:267」早就指错了（定义在 276），
#: 而行宽反射不会因为别人插了几行注释就骗人。
#:
#: 45 与 255 两列（`ip` / `user_agent`）本轮不写，属 P6 的 HTTP 装配面。
REQUEST_ID_MAX_CHARS = 64


def _require_positive(name: str, value: int) -> int:
    """非正的 id 一律在构造期拒。

    与 `principals_for_user` 同一口径（那里在**任何查询之前**拒，好让报错说「这个身份不合法」
    而不是「查不到」）。这里同理：一个 `tenant_id=0` 走到工具里，得到的是「什么都没查到」，
    而装配点的 bug 需要到答案里才看得出来。
    """
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        msg = f"{name} 不合法：须为正整数"
        raise ValueError(msg)
    return int(value)


def _require_view(value: Any) -> None:
    """`principal_view` 必须长得像 `principals_for_user` 的产出。

    鸭子判而不是 `isinstance`：这一层不希望在运行时就把检索层拖进 import 图（`__init__.py`
    的边界条款），也不在这里重拼主体串（拼法只在 `services/acl/principals.py:principal_ref`
    一处），而真正要挡的两件事——少传、传了个手搓的空集合——用属性存在性判就够。
    """
    if getattr(value, "user_id", None) is None:
        msg = "principal_view 不是 principals_for_user 的产出：缺 user_id"
        raise ValueError(msg)
    refs = getattr(value, "refs", None)
    if refs is None:
        msg = "principal_view 不是 principals_for_user 的产出：缺 refs"
        raise ValueError(msg)
    if not refs:
        # `refs` 恒含公开主体与 `user:{id}`（见 `_compose_refs`），所以为空只有一种成因：
        # 有人手搓了一个 view。让它过闸的下场是「这个人什么文档都看不到且每一步都不报错」。
        msg = "principal_view.refs 为空：主体集为空不是本层能接受的身份，它只会召回到零条"
        raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class ActorContext:
    """一次问答的身份与事务边界。

    frozen 是必需的而不是好看：这张对象会被若干工具与图节点共享引用，任何一处就地改它
    都会让「同一轮问答里前后两次看到的身份不一样」成为可能，而那正好是权限 bug 的形状。

    `repr=False` 的两条各有理由：`principal_view` 带的是这个人的部门与标签 id 清单，
    `session` 的 repr 带连接串——两个都不该出现在一条日志或异常文本里（`__repr__` 是唯一
    frozen 值对象会自己往外说的地方）。
    """

    tenant_id: int
    actor_user_id: int
    principal_view: PrincipalView = field(repr=False)
    request_id: str
    session: Session = field(repr=False)

    def __post_init__(self) -> None:
        _require_positive("tenant_id", self.tenant_id)
        _require_positive("actor_user_id", self.actor_user_id)
        _require_view(self.principal_view)
        if self.principal_view.user_id != self.actor_user_id:
            # 不回显两处各自的值：那是用户 id，而这条报错会进日志。
            msg = "身份有两个来源且不一致：actor_user_id 与 principal_view.user_id 必须同一个"
            raise ValueError(msg)
        if not isinstance(self.request_id, str) or not self.request_id.strip():
            msg = "request_id 不能为空：审计轨迹靠它把一次问答的若干工具行串起来"
            raise ValueError(msg)
        if len(self.request_id) > REQUEST_ID_MAX_CHARS:
            # 不回显长度之外的内容：`request_id` 来自上游 trace 头，那是一个外部可控的字节串。
            # 判的是**字符数**而不是字节数——列宽是 `String(64)`，utf8mb4 下按字符计。
            # 能在构造期挡住的，不留到 INSERT 撞 1406：那时报错发生在审计行上而不是问答上，
            # 排查的人会先查权限而不是先查一个 HTTP 头。
            msg = f"request_id 超过 {REQUEST_ID_MAX_CHARS} 个字符，装不进 audit_log.request_id"
            raise ValueError(msg)


__all__ = ["REQUEST_ID_MAX_CHARS", "ActorContext"]
