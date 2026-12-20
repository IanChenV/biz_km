r"""审计账的 HTTP 面：按租户列账、按一次请求读轨迹。两枚只读端点。

业务判断全在 `services/audit/reads.py`（排序键、空页成因、脏值下场、越界分治），
这里只做三件事：把 URL 与查询串翻成参数、把值对象渲染成信封、把形状挡在 pydantic 里。
抄的是 `api/qa_sessions.py` 的**形状**（同为「一枚 DESC 列表 + 一枚 ASC 明细」），不是判据。

六条只在端点成立的口径。

**一、页大小的默认值与上界住在这一层。** `reads.py` 明写「默认值与上界不住在那一层」——
服务层只判「是不是正整数」，因为它要挡的是绕开 pydantic 的直调方，而它不该替 HTTP 决定
「不带 `page_size` 时给多少」。数值与 `api/qa_sessions.py` 同取 100 / 500，但**是另一套私有常量**
（跨族不共用先例见 `api/documents.py` 那套 20 / 100）：合并成一套公共常量，下一次「审计页想放宽到
2000」就会顺手改掉问答历史的成本项。越界**报 422 不夹取**（理由 canonical 在 `api/documents.py`：
游标上夹取会让 `has_more` 与实际条数跟着两套数走）。

**二、空串过滤器一律 422，而不是「等价于没填」。** `?action=` 与不填 `action` 是两件事：
前者说「请筛动作名等于空串的那些行」，后者说「不按动作筛」。让前者静默折成不过滤，
界面上一条漏填的下拉框就会把「筛不到」显示成「这个人没做过任何动作」——规矩 10 的「码不许互相顶替」
在查询串上的同族。**但未知值仍然不判**：库里没有 `action` 的注册表（两族写者各写各的串），
把「这枚动作名不认识」翻成 422 要在 `src/` 造第二份动作清单，而那份清单第一次过时时
症状是「筛得出旧名字筛不出新名字」。于是三种输入三种下场：缺失 ⇒ 不过滤，空串 ⇒ 422，
非空未知值 ⇒ 200 空页。

**三、`request_id` 路径坐标给双界，且空白那一支用 `pattern` 而不是先 strip。**
长度上界 import 自 `services/agent/context.py` 的 `REQUEST_ID_MAX_CHARS`（不再抄一个 64；
它等于列宽这一条由 `tests/test_agent_context.py` 反射钉漂移，与 `main.py` 同源）。
「全是空白」的路径值必须在装配期就挡掉——`reads.py` 对空白抛裸 `ValueError`，
而按规矩 21 那越过 pydantic 逃出来的 `ValueError` 是我方 bug，生产侧是 500。
**判据写成「至少含一个非空白字符」而不是 strip 后判非空**：strip 会改写真正进谓词的值，
而 `reads.py` 口径五那条纪律是「判空白用 strip、进谓词用原值」——端点只负责挡「压根没给坐标」，
不负责归一化。

**四、`actor_id` 越界在这里是 422，在服务层是空页，两侧不互相顶替。**
`reads.py` 的 `_plausible_id` 对越界整数交空页且**不发审计表那一读**（挡的是直调方，
那些调用点没有 pydantic 在前面）；HTTP 侧同一格由 `Query(gt=0, le=BIGINT_SIGNED_MAX)` 挡成 422，
理由是「`?actor_id=0`」是一次可纠正的客户端错误，而不是一个查询结果。
与 `api/fields.py:DocumentIdPath` 那条「端点挡这次请求、服务层挡绕开它的调用方」同一族。

**五、端点侧不写角色闸，但不因此少一道闸。** `require_audit_reader` 调在服务层第一句
（`.claude/rules/acl.md`「角色闸住服务层，不住端点」）。这一格的风险是**反向的**：
端点作者以为「反正服务层会挡」而把某一支读端绕开服务层自己拼 select，那种漏写报 200 而不是 403、
零痕迹。所以本模块承重的用例不是「够格的人能读到」，而是**不够格的人打这两枚端点都得 403，
且审计表一次都没被读**（判据在 `tests/test_api_audit.py`）。

**六、成功码恒 200，空页也是 200 + 空数组。** 延续 `api/roster.py` 模块头第四条与
`api/qa_sessions.py` 第三条。**这里没有 404 这一档**：`audit_log` 的坐标不对外宣称存在性——
「这一页没有账」「这个 `request_id` 没产生账」「这个人的 `actor_id` 查无此人」三种事实在响应上
同形（空数组），差异只在 `meta.has_more` 与请求参数上。要区分它们得另开存在性判定，属另一格
（`reads.py` 口径三）。

`meta` 键复用既有两枚游标（`next_before_id` / `next_after_id`），**不新增第 6 枚**，
因此 `frontend/src/api/envelope.ts` 一字不改（对拍闸见
`tests/test_frontend_stub_contract.py::test_the_meta_interface_matches_the_backend_meta_universe`）。
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Path, Query

from ..core.db_sync import SessionDep
from ..db.models.audit import ACTION_MAX_LENGTH
from ..db.models.common import BIGINT_SIGNED_MAX
from ..services.agent.context import REQUEST_ID_MAX_CHARS
from ..services.audit import AuditRow, list_audit_log, read_request_trail
from .identity import ActorDep

router = APIRouter(tags=["audit"])

#: 本模块两枚端点共用的分页形状，理由与「不并入 qa_sessions 那套常量」同在模块头第一条。
_PAGE_SIZE_DEFAULT = 100
_PAGE_SIZE_MAX = 500

#: 路径里的一次请求坐标。**串而不是整数**：`request_id` 是关联键不是主键，
#: 一个 `uuid4().hex` 或网关带进来的串。不带 `strict=True` 的整型路径注解那条教训在这里不适用
#: ——本枚没有「路径值永远是字符串所以要放宽」这一说，它本来就是字符串。
_RequestIdPath = Annotated[str, Path(min_length=1, max_length=REQUEST_ID_MAX_CHARS, pattern=r"\S")]

#: 两枚自由串过滤器。**只有长度上界**（= 列宽 `ACTION_MAX_LENGTH`，`target_type` 在模型里
#: 声明用的也是同一枚常量），不给取值名单——见模块头第二条末段。
_ActionFilter = Annotated[str | None, Query(min_length=1, max_length=ACTION_MAX_LENGTH)]
_TargetTypeFilter = Annotated[str | None, Query(min_length=1, max_length=ACTION_MAX_LENGTH)]


@router.get("/v1/audit")
def read_audit_log(
    actor: ActorDep,
    session: SessionDep,
    page_size: Annotated[int, Query(ge=1, le=_PAGE_SIZE_MAX)] = _PAGE_SIZE_DEFAULT,
    before_id: Annotated[int | None, Query(gt=0, le=BIGINT_SIGNED_MAX)] = None,
    action: _ActionFilter = None,
    target_type: _TargetTypeFilter = None,
    actor_id: Annotated[int | None, Query(gt=0, le=BIGINT_SIGNED_MAX)] = None,
) -> dict[str, Any]:
    """列**本租户**的审计账，自增 id 倒排（最新在前）。够格的角色只有两档。

    排序键是 `audit_log.id` 而**不是 `created_at`**（`reads.py` 口径二，那里有实测的漏行反例）：
    `created_at` 只到秒，同秒多行必然并列。后果要如实说——**这一列不能读成「按时间排」**，
    并发写下 id 序是「拿到自增值的次序」而不是提交次序，界面文案因此不许承诺时间序。

    过滤器只有三枚，与既有三处索引一一对上（`action` / `target_type` / `actor_id`）。
    **不开第四种**：`ip`、`user_agent`、`detail` 无索引，按它们筛会退化成全表扫，
    而 `detail` 是 JSON 列——表达式在两个方言上不同形。
    **也不接受裸 `target_id`**：`target_type` 与 `target_id` 是一对，
    `session` 那一族装会话 id、`tool` 那一族装工具名，同名不同物；先选类型再解释 id 才有意义。

    `data.entries` 每行固定十格，逐列以 `docs/api.md` 的字段表为准（元素内部没有机器闸）。
    **行里没有 `tenant_id`**：租户由身份层决定而不是由响应回显，既有端点没有一个回它。
    """
    page = list_audit_log(
        session,
        tenant_id=actor.tenant_id,
        operator_id=actor.actor_user_id,
        page_size=page_size,
        action=action,
        target_type=target_type,
        actor_id=actor_id,
        before_id=before_id,
    )
    return {
        "success": True,
        "data": {"entries": [_audit_row(item) for item in page.items]},
        "meta": {"has_more": page.has_more, "next_before_id": page.next_before_id},
    }


@router.get("/v1/audit/requests/{request_id}")
def read_audit_trail(
    actor: ActorDep,
    session: SessionDep,
    request_id: _RequestIdPath,
    page_size: Annotated[int, Query(ge=1, le=_PAGE_SIZE_MAX)] = _PAGE_SIZE_DEFAULT,
    after_id: Annotated[int | None, Query(gt=0, le=BIGINT_SIGNED_MAX)] = None,
) -> dict[str, Any]:
    """读**一次请求**留下的全部审计行，升序（早 → 晚）。

    方向与列表那枚刻意相反（与 `GET /v1/qa-sessions/{id}/messages` 同一条理由）：
    看一次请求干了什么要按发生的次序读。续翻读 `meta.next_after_id`，停不停判 `has_more`。

    一次请求可能同时有两族账——登录/登出那一族与 agent 工具轨迹那一族共用
    `audit_log.request_id` 这一列。它们在同页出现是**同一次请求的两面**，不是脏数据；
    这也是路线图那句「工具轨迹可见性」今天的落点：`detail` 里的
    `step / call_id / ok / elapsed_ms / arguments / codes` 六键原样交出（`reads.py` 口径四），
    端点不重做脱敏、也不收敛成摘要——遮罩已经做在构造那一刻。

    **空轨迹是 200 + 空数组，不是 404**（`reads.py` 口径三）：三种成因里「这次请求走固定管线
    没产生账」与「审计行的 `request_id` 落成了 NULL（不经中间件的直调通路就是这么长的）」
    都是**真实存在过的请求**，报 404 等于让界面说一句假话；而客户端编的 id 与这两种在库里不可区分。
    界面文案因此只能说「这一次没有可出示的审计行」，**不得暗示 id 无效**。
    """
    page = read_request_trail(
        session,
        tenant_id=actor.tenant_id,
        operator_id=actor.actor_user_id,
        request_id=request_id,
        page_size=page_size,
        after_id=after_id,
    )
    return {
        "success": True,
        "data": {"entries": [_audit_row(item) for item in page.items]},
        "meta": {"has_more": page.has_more, "next_after_id": page.next_after_id},
    }


def _audit_row(row: AuditRow) -> dict[str, Any]:
    """`AuditRow` → 对外十格。

    显式逐键而不是 `dataclasses.asdict`，与 `api/qa_sessions.py:_session_row` 同一条理由：
    值对象没有构造期闸，`asdict` 会把「服务层多取一列」静默变成「对外多承诺一列」——
    而 `tests/test_api_docs.py` 的字段表闸只比 `data` 顶层。

    三格的可空性各有说法，**不许在端点折档**（规矩 10）：`detail` 为 `null` 说的是
    「这一格读不出」而不是「本次操作无详情」（`reads.py` 口径四，且那一支今天从两族写者都到不了，
    只在库里躺着脏值时走到）；`actor_id` 为 `null` 说的是「被 `SET NULL` 抹平了」——
    「谁干的」查无此人是一种事实而不是缺数据；`request_id` 为 `null` 说的是这一行没带关联键，
    因此**它没有对应的轨迹页**，界面不许给这一行渲染跳转。

    时间是 naive UTC 的 ISO 串，不带 `Z` 也不带 `+00:00`（库里存的就是裸值）——
    界面侧只许走 `frontend/src/api/time.ts` 那一根管子，否则按本地时区解析会差整小时数。
    """
    return {
        "audit_id": row.audit_id,
        "actor_id": row.actor_id,
        "request_id": row.request_id,
        "action": row.action,
        "target_type": row.target_type,
        "target_id": row.target_id,
        "detail": row.detail,
        "ip": row.ip,
        "user_agent": row.user_agent,
        "created_at": row.created_at.isoformat(),
    }


__all__ = ["read_audit_log", "read_audit_trail", "router"]
