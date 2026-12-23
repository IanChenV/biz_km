r"""审计日志的读端：按租户分页列账、按 `request_id` 读一次请求的全部账。

`audit_log` 自 `0001_initial` 起有表有形，写者两族（`services/auth/audit.py` 的登录/登出、
`services/agent/ledger.py` 的工具轨迹），而 2026-12-20 之前 `src/` 里**一条读回来的语句都没有**
——唯一的读者是测试。本模块是那第一批读者，兑现的是路线图阶段 2 第 6 项「审计可查」。

零迁移、零新配置、零新依赖：三处既有索引（`(tenant_id, created_at)` / `(action)` /
`(request_id)`）与 `(target_type, target_id)` 恰好覆盖下面两种查询形状，不为此加列。

六条只在读侧成立的口径。

**一、角色闸在本层，不在端点，且排在任何审计读之前——包括空页早退那一支。**
`require_audit_reader` 放行 `{auditor, super_admin}`（用户 2026-12-20 裁定，`kb_admin` 刻意不在：
「能改东西」与「能看所有人的 ip / 登录时刻 / 工具轨迹」是两件事）。放端点侧的失效形状写在
`.claude/rules/acl.md`「角色闸住服务层，不住端点」：新增第二枚审计端点时忘写那一行，
**忘写报 200 而不是 403，零痕迹**。这一格也是 `auditor` 第一次改变任何一格的判定结果——
在此之前它填进 `user.role` 不读不写任何东西。

**二、排序键 = 游标键 = `id`，不用 `created_at`。**
`created_at` 只有**秒精度**（`server_default=func.now()` 不带 fsp，两个写者都不传这一列），
所以同一秒内多行必然并列；而 `(created_at DESC, id DESC)` 的复合排序配**只带 `id` 的游标**
会跳行。反例不只是可构造，**已现量**（2026-12-20，SQLite + 三行手工 id）：页大小 1，库内三行
`A(created_at=10, id=3)`、`B(created_at=11, id=2)`、`C(created_at=11, id=1)`，
实测降序是 `[2, 1, 3]` 即 **`B, C, A`**（同秒内按 `id` 降序，
`created_at` 更早的 `A` 因此沉到最后）；
第一页给 `B` 与 `next_before_id=2`，第二页谓词 `id < 2` 只剩 `C`，第三页空 ——
**`A` 永远读不到**（现量「两页可达 `{1,2}`，漏掉 `{3}`」）。
（**本条初稿把那三行的降序写成 `B, A, C`**——结论对、序是编的：漏行这件事不需要真跑就能推，
于是我把「`A` 因为 `created_at` 更早而排第二」当成了显然。现量后它是 `[2,1,3]`。
留这一句是因为它恰好是这一格要防的那类错：**为一个还没写的设计造一个没跑过的例子**。）
所以排序键退回插入序（`BigIntPK` 自增单调），
与 `qanswer/reads.py` 口径五「会话列表为什么不用 `last_message_at`」是同一处裁决的第二次兑现。
**id 序是「拿到自增值的次序」而不是「提交的次序」**：两笔并发写在两个事务里可能以与提交序
相反的顺序出示。这不是时间戳序的替代品，是一次明确的降级，界面文案不得把列表说成「按时间排」。
（本条初稿写的是复合排序，并有一句「第一次按 `(tenant_id, created_at)` 的列序读」——
**两句都已收回**：前者被上面的反例否证，后者在排序键换成 `id` 之后不再成立，而且要更进一步：
正因为排序键是 `id`，这一读法与那枚复合索引的关系**比初稿说的更弱**。那句「更可能的计划是
主键倒扫」是预测，**已于 2026-12-20 在真 MySQL 8.4 上被否证**
（`tests/test_api_audit_mysql.py::test_the_list_shape_buys_the_tenant_prefix_and_pays_a_filesort`：
几百行规模上挑的是 `ix_audit_log_tenant_created_at`，`Extra` 里带 `Using filesort`）。
结论方向不变而根据换了：那一读确实**不靠** `created_at` 排序（排序由 filesort 承担），
所以那张索引建的唯一理由（「某租户某段时间做了哪些操作」）今天**没有**被本格兑现，
因为它要的时间范围过滤不在射程内（见文件末尾「今天没交付的格子」）。
**别拿 `key_len` 当「`created_at` 没参与」的证据**：同一档变异现量把排序键换成
`created_at.desc()` 之后 `key_len` 逐字不变（它只量定位前缀），变的是 `Extra`。
计划读数与库版本、行数规模绑定（5 行时优化器确实改挑主键倒扫），换版本要重读而不是改断言。）

**三、空页有三种成因，因此端点回 200 空列表而不是 404。**
详情端的谓词是 `(tenant_id, request_id)` 而**不含 `action`**，空页可能是：① 这次请求走固定
管线、压根没产生审计行；② 这个 id 是客户端编的；③ 这次请求产生的审计行 `request_id` 是 NULL
——auth 那一族写的是 `request_id=request_id or None`，任何不经 `main.py` 中间件的调用（服务层
直调、探针、测试造的世界）落库就是 NULL，而 SQL 里 `request_id = X` 永远匹配不到 NULL。
①与③在库里都是**真实存在过的请求**，报 404 等于让界面说出一句假话。要区分②与①③需要另一次
存在性判定，属另一格（未验项）；本格由界面文案承担「这一次没有可出示的审计行」且**不暗示 id 无效**。

**四、`detail` 原样交出，读端不重做脱敏判定。**
遮罩已经做在构造那一刻（`services/agent/outcome.py` 的 `summarize_arguments` 把过不了 ASCII
白名单 fullmatch 的串折成 `<masked:N chars>`——**判据不是「含不含空白」**：中文与超长值同样被遮，
只有 `[A-Za-z0-9_-]{1,32}` 那一种形状原样进账），在读端再写一遍「这个能不能显示」就是第二个
真值来源，且它红的时候恰恰说明
库里写的与代码认的不同——那种事该由写侧测试挡。认不出的形状（JSON 列里躺着非对象值）交 `null`
而不是抛也不是收敛成 `{}`：`{}` 说的是「确实一项都没有」，`null` 说的是「这一格读不出」（规矩 10），
与 `qanswer/reads.py` 口径四同一分界。**不修数据也不报警**——本仓没有「读端顺手写回」的通路。

**但 `null` 今天不是生产可达的形状**，这一格按实测写而不是按列形写（2026-12-20 冒烟现量）：
列声明是 `JSON, nullable=False, default=dict`，而两族写者**都显式传一个真 dict**
（`auth/audit.py:record_auth_event` 的 `detail: dict[str, object]` 是必填参，
`agent/ledger.py` 传 `entry.as_detail()`）。所以 `null` 那一支只在「库里躺着脏值」时走到——
DBA 手改、或第三族写者绕构造点，不是「某类正常账没有 detail」。同一次冒烟里那个 `{}`
是我自己构造行时**省略了 `detail=`** 才落进去的（吃的是 Python 侧列默认），
两族写者也不会产出它。**界面因此不许把 `null` 渲染成「本次操作无详情」**——那一格真正该说的是
「这一格读不出」，而它与「没有详情」在库里目前都不可达（`docs/api.md` 的字段表按这个口径写）。

**五、坏坐标分治，且判据在本地写一份。**
整数坐标（`actor_id`）**不可信** ⇒ 空页且**不发审计表那一读**（闸在先，`user.role` 那一读照跑）。
「不可信」的界是 `BIGINT_SIGNED_MAX`：越界整数在 SQLite 绑定参数期就抛 `OverflowError`
（2026-12-20 现量：`Python int too large to convert to SQLite INTEGER`），而它不在
`core/errors.py` 的映射表里 ⇒ 用户侧 500（真 MySQL 上它只是匹配空集，
**同一件事两个方言两种坏法**）。
**界线两侧不能混**：`2**62` 是**合法**坐标（小于上界），它照实进 SQL 并返回空页——
「这一格查无其行」与「这一格压根不是坐标」是两种事实，收敛成一种就没法回答
「是不是我把谓词写错了」。同一次冒烟的逐档读数：`2**63` / `0` / `-1` / `True` / `"7"` 不触表，
`2**62` / `2**63-1` 触表回空，`None` 是「不过滤」哨兵而不是坏值（它触表并返回全量）。
串坐标（`action` / `target_type` / `request_id`）**不做长度早退**：
串在两方言上都不存在绑定期溢出，未知值自然匹配不到行，而 HTTP 侧的上界由端点的 pydantic 注解挡
这次请求。
**真库那一档（2026-12-20）给这一族添了两件，方向相反**：
`utf8mb4_0900_ai_ci` **折叠大小写与重音**——只差大小写的两枚 `request_id` 在一枚等值谓词下是
同一个键，所以「两笔请求的账并成一条轨迹」不是设想而是可达形状（`main.py` 的白名单允许大写且
不抹平，本层**刻意不挡**：挡它要在读侧造第二份 id 判据）。同族另一向是 **NO PAD**：尾随空格
**不**参与折叠，`"auth_login "` 与 `"auth_login"` 是两个值——于是 `read_request_trail` 那句
「判空白用 strip、进谓词用原值」在真库上照样成立，但它成立的理由是
「库里可能有带空白的行而原值匹配不到」，
**不是**「反正折叠会把空格吃掉」。
库里**没有 `action` 的注册表**（两族写者各写各的串），所以「这枚动作名不认识」不能翻成
422——那要在 `src/` 造第二份动作清单。同一条纪律下三份判据在场（`services/documents/reads.py`
公开一枚、`services/ingest/progress.py` 私有一枚、本模块私有一枚）：公开那枚的理由是**同包**共用，
而跨包共用会把两种不同的下场（那边翻 404，这边翻空页）钉在一起，沿用 `progress.py` 写下的裁定。
**计数不在这里附判据命令**：本文件曾在注释里复举被数的形状，两次都被自己的判据抓到（真值 3 与 1，
读数 2 与 2）。份数与名单由 `tests/test_api_audit.py` 按 AST 数节点钉住。

**六、不取 `FOR UPDATE`。**
与 `acl/grants.py:list_grants` 同一个理由：本层全是只读投影，没有一处「读前态 → 算差集 → 写」
的算术，取锁只会把 `document` / `user` 主行的锁按住整个响应期。这张表上另有一层：它是**只追加**
表（`db/models/audit.py` 模块头第 1 条：没有 `updated_at`，任何改审计行的路径本身就是漏洞），
所以没有任何并发写者会改掉我们正读的那一行——规矩 15 那句「挡不住别人已经改完」在这里
说明的是它**不够**而不是它必要。

今天没交付的格子，逐格给归属（别读成已做）：**跨面跳转**——这一格从 `0009_qa_message_request_id`
起要拆成两侧读，别再并成一句「两侧都无 `request_id` 列」：`qa_message.request_id` 今天有列有索引、
一次问答的两行盖同一串，所以**从一枚审计行落到那一次问答的消息**在库里能 JOIN，缺的是那一枚读端；
反方向**从一次问答跳到它的工具账**今天有读端（就是本模块 `read_request_trail`）而缺的是跳转本身——
消息行的 `request_id` 不进问答历史那枚读端的字段表，而即便交出去，本模块两枚读端都排在
`require_audit_reader` 之后，**答案的所有者本人通常读不到自己那次的工具账**。
两格同时写进 `docs/api.md`「关联 id」一节与本轮台账；**人名联查**——`actor_id` 交出的是裸整数，
被 `ondelete="SET NULL"` 抹平的行照样列出（「谁干的」查无此人是一种事实而不是缺数据），要显示
`display_name` 得另开一次 `user` 读，属名册那一族；**按 `detail` 内容过滤**、**审计导出**、
**保留期清理**一律不做（前两格无索引且要写方言相关的表达式，最后一格按模型模块头归运维层）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from kb.db.models.audit import AuditLog
from kb.db.models.common import BIGINT_SIGNED_MAX
from kb.services.acl.guards import require_audit_reader
from kb.workers.checks import require_positive_id

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


@dataclass(frozen=True, slots=True)
class AuditRow:
    """`audit_log` 一行里要出示的那十列。

    **没有 `tenant_id`**：租户由身份层决定而不是由响应回显，既有端点没有一个回它。
    `id` 改名 `audit_id` 与 `session_id` / `grant_id` / `knowledge_base_id` 同一族命名——
    一枚裸 `id` 出到界面上，下一个人在详情链接里就要猜它指向哪张表。
    `detail` 的类型是 `dict | None` 而不是 `dict`：口径四那条「读不出」要有地方落。
    注意那一支**今天从两族写者都到不了**（列 `nullable=False` 且两处都显式传真 dict），
    它是脏值形状而不是「某类账没有详情」——理由与界面口径同在口径四末段。
    """

    audit_id: int
    actor_id: int | None
    request_id: str | None
    action: str
    target_type: str | None
    target_id: str | None
    detail: dict[str, Any] | None
    ip: str | None
    user_agent: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class AuditPage:
    """一页审计账，降序（最新在前）。游标形状照 `QaSessionPage`（DESC + `before_id`）。

    `next_before_id` 的契约与文档列表逐字相同：**空页 ⇒ `None`，非空页 ⇒ 本页末项**，
    末页也给数——「停不停」由 `has_more` 判，两种信号合并成一种会让「恰好整页的末页」
    与「还有下一页」在响应上同形。
    """

    items: tuple[AuditRow, ...]
    has_more: bool
    next_before_id: int | None


@dataclass(frozen=True, slots=True)
class AuditTrailPage:
    """一次请求的全部审计行，升序（早 → 晚）。

    **升序而不是抄列表那枚 DESC 是故意的**，与 `QaMessagePage` 同一条理由：读一次请求的账要按
    发生的次序读。`request_id` 非空时两族写者共用同一列，所以一页里可能同时有 `auth_login`
    与 `agent_tool_call`——那是同一次请求的两面，不是脏数据。
    一次请求内的先后**只有 `id` 与 `detail["step"]` 可依据**（`created_at` 秒级并列，口径二）。
    """

    items: tuple[AuditRow, ...]
    has_more: bool
    next_after_id: int | None


#: 窄读的字段表，两枚读端共用（一份 `AuditRow` ⇒ 一份列表）。
#: 抄两份的下场是将来加一格时只改一处，红话落在另一个调用点上
#: （先例 `knowledge_bases/reads.py:_KB_COLUMNS`）。
#: **不 `cast(..., String())`**：这张表没有一枚 ENUM 列（`action` / `target_type` 是自由串，
#: `db/models/enums.py` 十五枚无一被它使用），规矩 11 那一族在这一格上不可达。
#: 也因此本面比问答面少一道 `ENUM_CONTRACT` 对拍闸——那是射程，不是遗漏。
_AUDIT_COLUMNS = (
    AuditLog.id,
    AuditLog.actor_id,
    AuditLog.request_id,
    AuditLog.action,
    AuditLog.target_type,
    AuditLog.target_id,
    AuditLog.detail,
    AuditLog.ip,
    AuditLog.user_agent,
    AuditLog.created_at,
)


def _detail_mapping(raw: object) -> dict[str, Any] | None:
    """JSON 列 → dict，认不出的交 `null`（口径四）。

    只判「是不是 dict」，不判键与值的形状：`detail` 的键由两族写者各自决定
    （`{expires_at}` 与 `{step, call_id, ok, elapsed_ms, arguments, codes}`），在这里补一份
    schema 就是第二个真值源，而它第一次红的时候说明的是库里有一行写者不认的账。
    """
    return dict(raw) if isinstance(raw, dict) else None


def _to_audit_row(row: Any) -> AuditRow:
    """窄读的一行 → `AuditRow`，逐字段收敛，不给调用方留 `Any`。"""
    return AuditRow(
        audit_id=int(row.id),
        actor_id=None if row.actor_id is None else int(row.actor_id),
        request_id=None if row.request_id is None else str(row.request_id),
        action=str(row.action),
        target_type=None if row.target_type is None else str(row.target_type),
        target_id=None if row.target_id is None else str(row.target_id),
        detail=_detail_mapping(row.detail),
        ip=None if row.ip is None else str(row.ip),
        user_agent=None if row.user_agent is None else str(row.user_agent),
        created_at=row.created_at,
    )


def _page_size_or_raise(page_size: object) -> int:
    """`page_size` 必须是正整数。放行 0 的下场不是报错而是**游标停住**。

    多取一行变成 `limit(1)`，空数组配 `has_more=true`，翻页的客户端永远停在同一位置
    （`documents/reads.py` 与 `qanswer/reads.py` 逐字同判，两枚读端共用而不各写一遍）。
    """
    if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size < 1:
        raise ValueError(f"page_size 必须是正整数（收到 {page_size!r}）")
    return page_size


def _plausible_id(value: object) -> bool:
    """`value` 是否可能是某一行的主键（口径五）。越界与非整数一律「不可能」。"""
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    return 1 <= value <= BIGINT_SIGNED_MAX


def _clamp_cursor(name: str, value: object) -> int:
    """整数游标：形状错是装配错（裸 `ValueError`），取值越界夹到 `BIGINT_SIGNED_MAX`。

    夹的是**游标比较值**而不是再加一条列上界——越界整数在 SQLite 绑定参数期就抛
    `OverflowError`（⇒ 500），而真 MySQL 上它匹配空集，两种下场都不是「翻到头」。
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 是整数游标（收到 {value!r}）")
    return min(max(value, 0), BIGINT_SIGNED_MAX)


def _filter_text(name: str, value: object) -> str:
    """串过滤值只判类型，不判取值、不 strip（口径五）。

    不 strip 与 `main.py:_resolve_request_id` 同一取向：这些是**不透明串**，归一化反而要新答
    一个「去掉的空格算不算字符」的问题。`"auth_login "` 的下场是空页，那是对的——库里那一行
    写的就是 `auth_login`。非字符串才是我方装配错（规矩 21）。
    """
    if not isinstance(value, str):
        raise ValueError(f"{name} 必须是字符串（收到 {value!r}）")
    return value


def list_audit_log(
    session: Session,
    *,
    tenant_id: int,
    operator_id: int,
    page_size: int,
    action: str | None = None,
    target_type: str | None = None,
    actor_id: int | None = None,
    before_id: int | None = None,
) -> AuditPage:
    """按租户分页列审计账，插入序倒排 + 整数游标。

    过滤维度只有三枚，与既有索引一一对上：`action`（`ix_audit_log_action`）、
    `target_type`（`ix_audit_log_target` 的前导列）、`actor_id`（`ix_audit_log_actor_id`）。
    **不新造第四种过滤**：`ip` / `user_agent` / `detail` 三列无索引，按它们筛会退化成全表扫，
    而 `detail` 是 JSON 列——表达式在两个方言上不同形（属另一格）。
    `target_type` 与 `target_id` 是一对：后者同名不同物（`session` 那一族装会话 id，
    `tool` 那一族装工具名），所以界面上必须先选类型再解释 id，端点**不接受裸 `target_id`**。

    分页六条口径逐条镜射 `qanswer/reads.py:list_qa_sessions`（游标不页号、无 total、
    `has_more` 靠多取一行、越界分治、`page_size < 1` 挡）。**页大小的默认值与上界不住在这一层**，
    住在 `api/audit.py`：pydantic 挡这次请求，服务层挡绕开 pydantic 的直调方。
    """
    require_audit_reader(session, tenant_id=tenant_id, user_id=operator_id)
    tenant = require_positive_id("tenant_id", tenant_id)
    size = _page_size_or_raise(page_size)

    conditions = [AuditLog.tenant_id == tenant]
    if action is not None:
        conditions.append(AuditLog.action == _filter_text("action", action))
    if target_type is not None:
        conditions.append(AuditLog.target_type == _filter_text("target_type", target_type))
    if actor_id is not None:
        if not _plausible_id(actor_id):
            # 空页且不触库（口径五）：这一枚是**过滤坐标**而不是调用方自称，
            # 坏值说「库里没有这个人的账」，不说「你不会填数」。
            return AuditPage(items=(), has_more=False, next_before_id=None)
        conditions.append(AuditLog.actor_id == actor_id)
    if before_id is not None:
        conditions.append(AuditLog.id < _clamp_cursor("before_id", before_id))

    rows = session.execute(
        select(*_AUDIT_COLUMNS)
        .where(*conditions)
        # 排序键与游标键同一列（全序自洽，链才不重不漏；口径二）
        .order_by(AuditLog.id.desc())
        .limit(size + 1)
    ).all()

    items = tuple(_to_audit_row(row) for row in rows[:size])
    return AuditPage(
        items=items,
        has_more=len(rows) > size,
        next_before_id=None if not items else items[-1].audit_id,
    )


def read_request_trail(
    session: Session,
    *,
    tenant_id: int,
    operator_id: int,
    request_id: str,
    page_size: int,
    after_id: int | None = None,
) -> AuditTrailPage:
    """一次请求的全部审计行，插入序升序 + 整数游标。

    谓词 `tenant_id + request_id` 与既有三处测试的读法逐字同形，是 `ix_audit_log_request_id`
    建索引的唯一理由第一次被生产通路兑现。**空结果不抛**（口径三）：这枚端点是审计页里唯一
    两种方向都可能对的地方——「没有账」既可能是这次没调工具，也可能是账落在一行
    `request_id IS NULL` 上（auth 族在直调通路上就是这么长的）。

    **真库那一档的读数（2026-12-20）**：谓词确实兑现了那枚索引（`ix_audit_log_request_id`，
    `key_len=259` = 整根 `varchar(64)` 都参与定位），而**租户键不在索引里**——它是回表之后
    `Using where` 再筛的。叠上口径五那条大小写折叠，跨租户的同名 id 会被**扫到**（只是不交出）：
    本端点的租户边界靠的是那一句谓词，不是索引形状。两枚锚
    `tests/test_api_audit_mysql.py::test_the_trail_shape_uses_the_request_id_index_and_refilters_tenant`
    与 `…::test_two_requests_whose_ids_differ_only_in_case_merge_into_one_trail`
    （后者现量两笔只差大小写的请求在详情页并成一条，且**没有任何一层挡它**）。

    `request_id` 空白即 `ValueError` 而不是空页：路径参数空白意味着调用方**没给坐标**，
    与「给了但不匹配」是两件事（`workers/checks.py:require_worker_id` 同判据）。
    **判空白用 strip、进谓词用原值**——这两件事不矛盾：中间件的白名单正则保证库里那一行的值
    不含前后空白（`main.py` 那句「不做 strip」），所以 strip 过的值照样匹配不到，
    而 `"   "` 与 `""` 在「没给坐标」这一格上是同一件事。
    不判长度（口径五）：串在两方言上都没有绑定期溢出，超过列宽的值匹配不到任何行。
    """
    require_audit_reader(session, tenant_id=tenant_id, user_id=operator_id)
    tenant = require_positive_id("tenant_id", tenant_id)
    size = _page_size_or_raise(page_size)
    key = _filter_text("request_id", request_id)
    if not key.strip():
        raise ValueError("request_id 不能为空白")

    conditions = [AuditLog.tenant_id == tenant, AuditLog.request_id == key]
    if after_id is not None:
        conditions.append(AuditLog.id > _clamp_cursor("after_id", after_id))

    rows = session.execute(
        select(*_AUDIT_COLUMNS)
        .where(*conditions)
        # 与列表那枚反向：读一次请求要按发生的次序读（`QaMessagePage` 同一条）
        .order_by(AuditLog.id.asc())
        .limit(size + 1)
    ).all()

    items = tuple(_to_audit_row(row) for row in rows[:size])
    return AuditTrailPage(
        items=items,
        has_more=len(rows) > size,
        next_after_id=None if not items else items[-1].audit_id,
    )


__all__ = [
    "AuditPage",
    "AuditRow",
    "AuditTrailPage",
    "list_audit_log",
    "read_request_trail",
]
