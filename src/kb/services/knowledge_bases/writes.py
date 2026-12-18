r"""知识库的写侧：建档、改名/改档/归档。

`knowledge_base` 是「权限与档位的绑定单位」（`db/models/content.py` 模块头），而 2026-12-17
之前它**零生产写者**：构造点只有 `content.py` 的类声明本身（判据
`git grep -n "KnowledgeBase(" HEAD -- src/kb` → 1 行；为什么不能对工作树跑、以及
`tools/probe_first_token.py` 那一处误标的更正，写在同包 `__init__.py` 的模块头
（`services/knowledge_bases/__init__.py`）。
本模块是第一次有写端，也是
`KnowledgeBaseStatus.ARCHIVED` 的**全仓第一个写者**（此前该枚举成员只在定义处与
`intake.py` 的一处比较里出现，没有任何通路把行写成它）——那条连带写在口径五。

七条只在知识库写侧成立的口径。

**一、角色闸是本模块每一枚业务函数的第一句，且闸住在服务层而不是端点里。**
非管理员拿一个不存在的 `kb_id` 必须得到 403 而不是 404/422，否则「这个库 id 存在吗」
成了一条不需要权限的探针（`require_document_admin` 那句「闸排在文档读之前」同形，
`create_department` 的守卫次序同判）。闸排在服务层的理由与名册侧相同：端点挡的是走界面的
那一发，服务层挡的是共同的下游（脚本、将来的 CLI）。两枚写端都设同一枚
`require_knowledge_base_admin`（`kb_admin` / `super_admin`，用户已裁），两枚读端都不设——
**同一件事的两面写在 `reads.py` 口径一**。

**二、`slug` 可不填，缺省由 `name` 派生；派生算法只产出 ASCII 小写。**
三条理由叠在这里，最后一条是本轮现量的：其一，界面上「标识」不该是必填（填不出 slug 的人占多数）；
其二，折叠是**必需**而不是整洁——生产库 `utf8mb4_0900_ai_ci` 折叠大小写与重音
（CLAUDE.md 规矩 14，实测先例在 `tests/test_auth_mysql.py`），于是 `HR` 与 `hr` 撞同一个
`(tenant_id, slug)` 键，不折叠就是「替身级两行、真库 1062」那一族；折叠做在**写入前**而不是
比对时套 `func.lower()`，因为这一列上本来就有唯一键，我们要的是「两种写法落成同一个值」
而不是「两个值都落得下去」。

其三，也是不跑一次想不到的那件：**纯中文库名在这套算法下必然落到摘要那一支**
（NFKD 分解后去音符、非 `[a-z0-9]` 全折成 `-`、首尾 `-` 剥掉，整串因此为空）。
所以那一支不是边角而是主路径之一，它必须**确定性**：随机后缀会让「重发同一发 POST」建出
第二个库，重放判定从此结构性失效；按 `name` 取 sha256 前 12 位十六进制，让同名重投回到
同一个 slug，再叠上口径三，双击提交只有一次建档。
代价点名：于是界面会看到 `kb-3f2a1c…` 这样的标识，读起来不像名字——所以列表与详情一律回显
`name`，`slug` 只在「撞号」那句话里出现。`_SLUG_FALLBACK_DIGEST_CHARS = 12` 是
48 位十六进制空间下的生日界，够用且被 `KB_SLUG_MAX_LENGTH` 装得下（`len("kb-") + 12`）；
真撞上了下场不是静默而是 409 `slug_taken`（口径三），所以它是**可发现**的坏而不是可积累的坏。

**三、撞那条唯一键分两档，绝不合并（规矩 10）。**
- 库里那一行的 `name` 与这次 strip 后**逐字相同** ⇒ `already`，200，回库里那一行
  （与 `create_department` 口径三、`create_user` 的 `already` 同一族：本端点没有删除通路，
  HTTP 客户端在响应丢失后的标准动作是重发同一发 POST）。
- `name` 不同 ⇒ 409 `conflict` + `detail.reason="slug_taken"`，话术里给占用的那个 slug 本身，
  **不给占用者的 id**：出路只有一条（换一个标识），不需要知道那一行是谁——
  与 `closure_self_row_missing` 那类「坏处在库里、要点名到哪一行」的判定相反，
  与部门深度那格（只带上界与父所在层）同向。
  两档不合并的理由是动作不同：`already` 之后客户端该继续往下走（拿这个 id 去传文档），
  `slug_taken` 之后客户端必须改请求重发。

**name 的比较做在 Python 侧而不是 SQL 谓词里**，这是本模块唯一一处跨引擎确定性来自构造：
`slug` 两档都是 lowercase-ASCII（显式那档由 `checked_kb_slug` 拒掉大写与非 ASCII，派生那档
由算法保证），所以 `WHERE slug = :s` 上的折叠是 no-op；而 `name` 里一定有中文与大小写差异，
放在谓词里就会「SQLite 判 already、真库判 slug_taken」（或反向）。

**四、INSERT 包 `begin_nested()`，与 `users._insert_user` 同判而不是 `departments` 的不包。**
差别来自「数据库挡不挡得住」而不来自风格：`knowledge_base` 上**真有**那条
`uq_knowledge_base_tenant_slug`，而 `_find_slug` 那次判定与 INSERT 之间一定有一道缝
（并发建档，或 SQLite 上锁本就是 no-op）。撞键后**复核再判**：读到的那行 name 相同 ⇒ 那是
同一发提交被并发跑赢了，按 `already` 收；name 不同 ⇒ 409；**一条都没读到 ⇒ 原样上抛换 500**——
那是我们没预料到的约束（外键、schema 漂了），粉成幂等成功就是规矩 12 的反面
（`_apply_edges` 那处「任何 IntegrityError 都当幂等跳过」是同一条错误的先例）。
提交点仍只有 `core/db_sync.py:get_session` 一处，`tests/test_app.py::_COMMIT_QUOTA`
不添格子（新文件默认配额 0）。

**但「savepoint 只回滚这一段」在 SQLite 上是假的，除非判定写在 savepoint 之内。**
方言机制的 canonical 在 `.claude/rules/acl.md`「文档授权的写侧」（裸 `sqlite3` 那一族量具），
本模块不复述它，只登记**经 SQLAlchemy 这一侧**的两处新读数：

- 判据挪进 `with` 之内是必须的。最初的写法（出 savepoint → 回读 → 判 409）留下一条**已落库**
  的行配一句「本次改动未生效」——`tests/test_api_knowledge_bases.py` 里
  `test_a_vanished_create_is_reported_not_applied` 那句「409 之后列表应当为空」当场红，
  红的是实现不是用例。异常穿过 `__exit__` 走 `ROLLBACK TO SAVEPOINT`，那一发才真的什么都没写下。
- **触发条件不是「会话有没有事务」而是「驱动在 savepoint 之前有没有为写语句真 BEGIN 过」**：
  先发一句 `SELECT` 再进 savepoint，`session.in_transaction()` 回 `True` 而
  `session.connection().connection.in_transaction` 回 `False`，那一行照样穿过外层 `rollback()`
  活下来；先做一次 `flush()`（真 INSERT）再进 savepoint，驱动 `in_transaction` 两侧都 `True`
  且 rollback 撤得掉。**本端点恰好是前者**（`_find_slug` 那一族读之后才写），所以这不是边角料。
  逐档读数与判据在 `docs/progress/p8-round1.md`「知识库替身级 HTTP 面与 savepoint 边界的读数」。

MySQL 那一侧是另一种形状（pymysql 的 autocommit 关闭 ⇒ `SAVEPOINT` 落在真事务里，`RELEASE`
只是出栈，外层回滚兜得住），兑现方是 `tests/test_knowledge_bases_mysql.py`
的 `test_releasing_a_savepoint_does_not_commit_on_the_real_engine`。

连带点名，同一枚形状还住在 `services/roster/users.py:_insert_user`、
`services/roster/memberships.py:_apply_edges` 与 `services/acl/grants.py:_write_grant_row`：
那三处**savepoint 之后自己不再判失败**（所以不会写出「说未生效而库里改了」那种假回执），
但「同一发请求里的后续失败挡不住已经 RELEASE 出去的那一行」在 SQLite 上同样成立，
且 2026-12-18 在本仓现量过（两枚 savepoint 各插一行归属边 → `session.rollback()` →
同会话与新建会话都读到 2 行，同一节台账里）。
归属替换那一族因此最尖：它是「先 DELETE 再逐条 INSERT」的循环，每条 INSERT 一枚 savepoint，
第五条插失败时前四条**已经在库里**，而 `get_session` 的回滚碰不到它们。
**在册未修**，属独立一格，不在本轮射程（改它要连名册那批用例一起复跑，
且要一起判「SQLite 与 MySQL 的原子边界是否该由应用层统一」）。

复核那一读**不看 `deleted_at`**，与前面两读不同形，理由是那条唯一键本身不看它：
软删行仍然占着键位，若复核对它闭眼，就会「撞了键却说不出撞了谁」而抛成 500。
这一支今天不可达（本包零墓碑写者，那条判据与它的自污染分解写在 `reads.py` 文件头口径二，
此处不复述以免把一个数抄成两个），
但它是删除通路到来时唯一会当场变红的那一处，所以写在这里而不是等它坏。

**五、`status` 只接受枚举成员，脏值在写入侧就被拒（422）而不是被宽容。**
「运维想手工塞一档」是另一件事（那走 SQL，且 `enums.py` 会拒绝成员外的构造）。
本模块**不许**把成员外的值写回去：写进去之后它在两种方言上是两种坏法（规矩 11），
而那两种坏法都发生在我们自己刚刚写下的数据上。读侧反过来照原样交出去（`reads.py` 口径三）——
写严读宽，方向不能颠倒。
连带的那件必须说清：**归档只挡新上传，不收回已入库文档的可见性。**
`KnowledgeBase.status` 的读者全仓现量一处（判据
`grep -rn "KnowledgeBase.status" src/kb/ --include='*.py'` 五条命中里四条是散文，
落进 SQL 的只有 `intake.py:_require_writable_kb` 那一句 `select(cast(…))`）；
`services/acl/materialize.py` 与 `services/retrieval/**` 一律**不读**它
（`retrieval/principals.py` 文件头那句「日后若要读 `KnowledgeBase.status`，得按同一条规矩加 CAST」
是期货不是现状）。所以下场是：归档一个库之后里面的文档仍然搜得到、仍然能问答，
只是再也传不进新东西。**这是缺一格而不是裁决**——补它要先判「归档是否级联软删文档」，
与部门删除那一格同族（`departments.py` 口径四），属独立一格，登记在
`docs/progress/p8-round1.md`。界面因此必须在归档确认框里把这句写明，别让人以为归档 = 下线。

**六、建档只写 `created_by`，`owner_id` 与 `profile_id` 一律留空。**
`created_by` 取 `ActorContext` 的操作人（绝不吃请求体——能写归属字段就能伪造审计主体，
且事后不可追，`api/acl.py` 模块头那句）。`owner_id` 是「负责人」而不是「创建人」：
给它一个写端要先回答「谁能指定别人当负责人」「负责人多出哪些权」，而今天
**没有任何一处读它**（判据 `grep -rn "owner_id" src/kb/services/ src/kb/api/ --include='*.py'`
命中的全是 `owner_dept_id`），所以把它写成 `created_by` 的副本是**造一个看起来像功能的空字段**。
`profile_id` 同理：绑档位要回答「档位不存在时建档还是改档」「换档位是否触发重灌」，
且 `model_profile` 在新库里零行——属独立一格。两列都在详情里回显（`profile_id` 那一格
恒 `null` 是诚实的，因为它确实是「回落默认档位」的现状），`owner_id` 不回显（见 `KbRow`）。

**七、`slug` 建后不可改。** 它是 `(tenant_id, slug)` 那个键，改名与改标识是两件事；
PUT 只替 `name` / `description` / `status` 三格。今天没有任何外部引用以 slug 为键
（HTTP 路径全用数值 id），所以「改标识会断链」还不是代价而是**将来的**代价——
把它留到独立一格比现在就开一列便宜。

两条共有纪律不在这里重述（见本包 `__init__.py`）：只 flush 不 commit、回读判定不信 rowcount。
"""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from kb.core.errors import ConflictError, NotFoundError, ValidationError
from kb.db.models import KnowledgeBase
from kb.db.models.content import (
    KB_DESCRIPTION_MAX_LENGTH,
    KB_NAME_MAX_LENGTH,
    KB_SLUG_MAX_LENGTH,
)
from kb.db.models.enums import KnowledgeBaseStatus

from ..acl.guards import positive_id, require_knowledge_base_admin
from .reads import KbRow, find_kb_by_slug, read_kb_row

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

#: 派生不出可用 slug 时的回落前缀与摘要长度（口径二）。
#: 长度取 12 是给 48 位十六进制留足生日界余量，同时让 `kb-` + 摘要远小于 `KB_SLUG_MAX_LENGTH`，
#: 于是「回落支」永远不会自己再撞一次列宽。
_SLUG_FALLBACK_PREFIX = "kb-"
_SLUG_FALLBACK_DIGEST_CHARS = 12


class KbResult(StrEnum):
    """一次写操作的**前态**。四值都是 200。

    形状与 `roster/users.py:UserResult` 同一族，四档不合并成两档的理由是动作不同：
    `already` 说的是「这个标识上已经躺着同名的一行，别建第二遍」，`unchanged` 说的是
    「这次 PUT 与账上一字不差」——前者意味着客户端可以接着往下走（拿这个 id 去传文档），
    后者意味着它提交的就是现状（界面上不该弹「已保存」而该什么都不弹）。
    """

    CREATED = "created"
    ALREADY = "already"
    UPDATED = "updated"
    UNCHANGED = "unchanged"


@dataclass(frozen=True, slots=True)
class KbChange:
    """写操作的回执。字段全部是**回读出来的库里现值**，不是请求回显。

    这个区分在 `already` 那一档才真正承重：`slug` 是派生出来的，回显请求会让调用方以为
    账面上躺着他填的那串；而 `status` 走窄读 + CAST，回显请求等于把「我们写进去的」
    当成「库里现在的」（规矩 12 的「回读再判定」在这一层的形状就是这个字段表）。
    """

    result: KbResult
    knowledge_base_id: int
    name: str
    slug: str
    description: str | None
    status: str


def derive_kb_slug(name: str) -> str:
    """由库名派生标识。纯函数，不查库。

    次序是硬的：NFKD 分解 → 丢掉组合记号（重音）→ 小写 → 非 `[a-z0-9]` 的连续段折成一枚 `-`
    → 剥首尾 `-` → 按列宽截断后再剥一次尾 `-`（截断可能正好切在字母中间留个尾巴）。
    结果为空就走摘要那一支——**不是**返回空串，也**不是**抛错：中文名是常规输入而不是错输入。

    先 NFKD 再丢 `Mn` 类而不是直接 `encode("ascii", "ignore")`：后者会把「 café 」里的
    `é` 整枚吃掉变成 `caf`，前者折成 `cafe`。中文两条都折成空，所以那一支不受这个选择影响，
    但这个差别会在带重音的英文名上现形，而 `utf8mb4_0900_ai_ci` 恰好**也**折叠重音
    （CLAUDE.md 规矩 14）——`café` 与 `cafe` 在键上本来就是同一个，派生成 `cafe` 才对得上。
    """
    decomposed = unicodedata.normalize("NFKD", name)
    marks_stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    lowered = marks_stripped.lower()
    pieces: list[str] = []
    pending_dash = False
    for char in lowered:
        if ("a" <= char <= "z") or ("0" <= char <= "9"):
            if pending_dash and pieces:
                pieces.append("-")
            pieces.append(char)
            pending_dash = False
        else:
            pending_dash = True
    candidate = "".join(pieces)[:KB_SLUG_MAX_LENGTH].rstrip("-")
    if candidate:
        return candidate
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()
    return f"{_SLUG_FALLBACK_PREFIX}{digest[:_SLUG_FALLBACK_DIGEST_CHARS]}"


def checked_kb_name(name: str) -> str:
    """库名的形状判据：必须是字符串、strip 后非空且不超列宽。

    存 **strip 之后**的串（与 `roster/departments.py:_checked_name` 同判据）：两侧空白在界面上
    看不出来，却会让「研发部」与「研发部␣」派生出同一个 slug——那时口径三判的是
    `slug_taken`（name 不等）而不是重放，客户端会撞进一句它改不了的 409。
    长度按码点数：MySQL 的 `VARCHAR(200)` 在 utf8mb4 下数的也是字符。
    """
    if not isinstance(name, str):
        raise ValidationError(f"name 应为字符串，收到 {type(name).__name__}")
    token = name.strip()
    if not token:
        raise ValidationError("知识库名不能为空白")
    if len(token) > KB_NAME_MAX_LENGTH:
        raise ValidationError(f"知识库名不得超过 {KB_NAME_MAX_LENGTH} 字，收到 {len(token)} 字")
    return token


def checked_kb_description(description: str | None) -> str | None:
    """描述的形状判据：`None` 与「strip 后为空」都收成 `None`。

    收 None 而不是收空串是本仓的一般偏好（缺失用 None；`chunk.chunking_config_sha256`
    那类谓词列的反例写在 `db/models/content.py` 的列注释里，这一列不进谓词所以不跟）。
    于是 `PUT` 传 `"   "` 与传 `null` 是同一件事——清空。不这么做的下场是界面上清不掉描述，
    而 `unchanged` 判定会把它算成一次改动。
    """
    if description is None:
        return None
    if not isinstance(description, str):
        raise ValidationError(f"description 应为字符串或 null，收到 {type(description).__name__}")
    token = description.strip()
    if len(token) > KB_DESCRIPTION_MAX_LENGTH:
        raise ValidationError(
            f"知识库描述不得超过 {KB_DESCRIPTION_MAX_LENGTH} 字，收到 {len(token)} 字"
        )
    return token or None


def checked_kb_slug(slug: str) -> str:
    """调用方显式填的标识：只接受**已经是**规范形状的 ASCII 小写串，不做改写。

    拒而不折叠是判定而不是洁癖：把 `HR-2024` 悄悄存成 `hr-2024` 会让两个各填一种写法的
    管理员都以为标识是自己起的那个；而那一列上的唯一键在 `utf8mb4_0900_ai_ci` 下
    本来就把两种写法当同一个，所以「悄悄改写」与「撞号」之间没有第三条路可走。
    报错话术里给允许的形状，让人一次改对。

    首尾 `-` 与连续 `--` 一并拒（派生算法两种都不产）：否则同一个逻辑标识会有多个字面形状，
    而 slug 是键——键上的等价类多样性只会在某一天以「为什么有两个长得一样的库」的形式回来。
    """
    if not isinstance(slug, str):
        raise ValidationError(f"slug 应为字符串，收到 {type(slug).__name__}")
    token = slug.strip()
    if not token:
        raise ValidationError("slug 不能为空白；留空即由知识库名派生")
    if len(token) > KB_SLUG_MAX_LENGTH:
        raise ValidationError(f"slug 不得超过 {KB_SLUG_MAX_LENGTH} 字，收到 {len(token)} 字")
    if token != token.lower():
        raise ValidationError("slug 必须是小写（大写在库内大小写不敏感的排序规则下是同一个键）")
    if token.startswith("-") or token.endswith("-") or "--" in token:
        raise ValidationError("slug 的 `-` 只能出现在字母数字之间，且不重复")
    if not all(("a" <= ch <= "z") or ("0" <= ch <= "9") or ch == "-" for ch in token):
        raise ValidationError("slug 只允许小写字母、数字与 `-`（非 ASCII 请留空由名称派生）")
    if not any("a" <= ch <= "z" or "0" <= ch <= "9" for ch in token):
        raise ValidationError("slug 至少含一个字母或数字")
    return token


def checked_kb_status(status: str) -> str:
    """状态判据：只认 `KnowledgeBaseStatus` 的成员，返回它的 value。

    收串而不是收枚举再 `.value`：调用方（HTTP 层）拿到的是 JSON 里的字符串，
    而 `KnowledgeBaseStatus(raw)` 对成员外的值抛 `ValueError`——那是规矩 21 那一族
    （越过 pydantic 逃出来的 `ValueError` 是我方 bug ⇒ 生产侧 500）。
    所以这里自己判、自己换 422，并让枚举成员集合成为**唯一**真值（不另抄一份字面量名单，
    抄的那一份会在下一档加进来时静默过期）。
    """
    if not isinstance(status, str):
        raise ValidationError(f"status 应为字符串，收到 {type(status).__name__}")
    try:
        return KnowledgeBaseStatus(status).value
    except ValueError:
        allowed = ", ".join(member.value for member in KnowledgeBaseStatus)
        raise ValidationError(f"status 只能是 {allowed} 之一，收到 {status!r}") from None


def _change(result: KbResult, row: KbRow) -> KbChange:
    return KbChange(
        result,
        knowledge_base_id=row.knowledge_base_id,
        name=row.name,
        slug=row.slug,
        description=row.description,
        status=row.status,
    )


def create_knowledge_base(
    session: Session,
    *,
    tenant_id: int,
    actor_id: int,
    name: str,
    slug: str | None = None,
    description: str | None = None,
) -> KbChange:
    """建一个知识库。同标识同名按重放收（`already`），同标识异名撞 409。

    守卫次序是硬的：**角色闸 → 形状（name / description / slug）→ 重放判定 → 才碰写**。
    理由见口径一与 `create_department` 的同款次序。`slug` 显式与派生两档排在**重放判定之前**：
    派生要吃 strip 后的 `name`（口径二那句「两侧空白派生出同一个键」），
    顺序反过来就会拿一个还没判过形状的串去查库。

    新建行的 `status` 恒为 `active`：建档与归档是两个动作两套话术，
    「建一个已归档的库」没有场景，而给它一个入口会让「归档」不再是显式一步。
    """
    require_knowledge_base_admin(session, tenant_id=tenant_id, user_id=actor_id)
    checked_name = checked_kb_name(name)
    checked_description = checked_kb_description(description)
    target_slug = derive_kb_slug(checked_name) if slug is None else checked_kb_slug(slug)

    existing = find_kb_by_slug(session, tenant_id=tenant_id, slug=target_slug)
    if existing is not None:
        if existing.name == checked_name:
            return _change(KbResult.ALREADY, existing)
        raise _slug_taken(target_slug)

    return _insert_kb_row(
        session,
        tenant_id=tenant_id,
        actor_id=actor_id,
        name=checked_name,
        slug=target_slug,
        description=checked_description,
    )


def _insert_kb_row(
    session: Session,
    *,
    tenant_id: int,
    actor_id: int,
    name: str,
    slug: str,
    description: str | None,
) -> KbChange:
    """落那一行，连同它的回读判定，包在同一枚 savepoint 里。

    拆成独立函数与 `users._insert_user` / `grants._write_grant_row` 同判：这一段的三条不变式
    （savepoint 不是提交、撞约束要复核、回读落空要判）**各有一句理由**，混在编排里就变成
    「注释比代码长的一段」。

    **回读排在 `with` 之内而不是之后**，这是本模块一处实测出来的形状（口径四）：写在后面的 409
    会指着一条已经落库的行说「本次改动未生效」，那是假回执，而规矩 12 的回读判定的全部价值
    在于它可执行。方言机制不在这里重述，canonical 在 `.claude/rules/acl.md`「文档授权的写侧」。
    """
    try:
        with session.begin_nested():
            row = KnowledgeBase(
                tenant_id=tenant_id,
                name=name,
                slug=slug,
                description=description,
                # 口径六：只写 created_by（审计主体来自 ActorContext，不吃请求体）
                created_by=actor_id,
                status=KnowledgeBaseStatus.ACTIVE,
            )
            session.add(row)
            session.flush()
            new_id = int(row.id)
            after = read_kb_row(session, tenant_id=tenant_id, kb_id=new_id)
            if after is None:
                # 抛出 savepoint 之外 → `ROLLBACK TO SAVEPOINT`，那一发什么都没写下。
                raise _write_not_applied(new_id, stage="create")
    except IntegrityError:
        # 并发下有人先提交了同一发（或另一个管理员给异名库占了同一个键）。
        # 复核读不带 `deleted_at`，理由见口径四最后一段。
        occupant = _read_slug_occupant(session, tenant_id=tenant_id, slug=slug)
        if occupant is None:
            # 撞的不是那条唯一键：没预料到的约束或 schema 漂了，原样上抛换 500 + 日志。
            raise
        occupant_id, occupant_name = occupant
        if occupant_name == name:
            raced = read_kb_row(session, tenant_id=tenant_id, kb_id=occupant_id)
            if raced is not None:
                return _change(KbResult.ALREADY, raced)
        raise _slug_taken(slug) from None

    return _change(KbResult.CREATED, after)


def update_knowledge_base(
    session: Session,
    *,
    tenant_id: int,
    actor_id: int,
    kb_id: int,
    name: str,
    description: str | None = None,
    status: str,
) -> KbChange:
    """全量替换 `name` / `description` / `status` 三格。`slug` 不在射程内（口径七）。

    次序：**角色闸 → 坐标形状 → 三格形状 → 才读那一行 → 比较 → 才写**。
    形状排在读之前，是因为「坏 body + 不存在的 id」该报的是 422（这次请求本身不合法），
    而不是用一次 404 替库回答「有没有那一行」——404 也是一种读端答复。

    **不取 `FOR UPDATE`**（`reads.py:read_kb_row` 那句同判）：这里不做差集算术，
    全量替换的并发语义就是后写覆盖。前态读到的行被别人改掉时，本发的
    `updated` / `unchanged` 可能说反，两档都是 200 且都不改数据。

    `unchanged` 走的是**三格逐个比**，不是「发一条 UPDATE 然后看 rowcount」——
    后者在本仓的通路上不可信（规矩 12：MySQL dialect 在连接期硬 OR 进 `CLIENT.FOUND_ROWS`，
    报的是匹配数，「写回同一个值」那一格上会与 SQLite 互相指对方错）。
    """
    require_knowledge_base_admin(session, tenant_id=tenant_id, user_id=actor_id)
    positive_id(kb_id, name="knowledge_base_id")
    checked_name = checked_kb_name(name)
    checked_description = checked_kb_description(description)
    checked_status = checked_kb_status(status)

    before = read_kb_row(session, tenant_id=tenant_id, kb_id=kb_id)
    if before is None:
        # 与 `services/ingest/intake.py:_require_writable_kb` 逐字同句：「不存在」「跨租户」
        # 「已软删」三档不分（可枚举性只对探测有意义，而知识库 id 是可以遍历的）。
        raise NotFoundError("知识库不存在")
    if (
        before.name == checked_name
        and before.description == checked_description
        and before.status == checked_status
    ):
        return _change(KbResult.UNCHANGED, before)

    # 谓词两条：`id` + `tenant_id`（规矩 14，不带 tenant 的写等于把跨租户的同 id 那行也翻一次）。
    # **不带 `deleted_at` 守卫**：这一列今天零写者（本包一个都不写），而带上它会让
    # 「将来的并发软删」静默 UPDATE 0 行——下面那次回读正是为此存在，不是仪式。
    session.execute(
        update(KnowledgeBase)
        .where(
            KnowledgeBase.id == before.knowledge_base_id,
            KnowledgeBase.tenant_id == tenant_id,
        )
        .values(
            name=checked_name,
            description=checked_description,
            status=checked_status,
        )
    )
    session.flush()

    after = read_kb_row(session, tenant_id=tenant_id, kb_id=before.knowledge_base_id)
    if after is None:
        raise _write_not_applied(before.knowledge_base_id, stage="update")
    return _change(KbResult.UPDATED, after)


def _write_not_applied(kb_id: int, *, stage: str) -> ConflictError:
    """写完回读为空 ⇒ 409，**不是**静默回一个 200 回执。

    形状镜射 `services/documents/removal.py:_stamp_tombstone` 那句「回读为空 ⇒ 409」。
    两种成因在这里故意不拆（`stage` 只说明是哪一支写的）：行被绕过 ORM 物删了，
    与我方谓词写坏了——两者的处置都是「这一发没落成，去查 MySQL」，拆两个码只会让运维
    多问一次「该查哪一份」。要的是「没写成」的证据，不是端点回 200 说「已建好」。
    """
    return ConflictError(
        "知识库写入后回读为空，本次改动未生效",
        detail={"reason": "kb_write_not_applied", "knowledge_base_id": kb_id, "stage": stage},
    )


def _slug_taken(slug: str) -> ConflictError:
    return ConflictError(
        f"标识 {slug} 在本租户内已被占用，请换一个标识",
        detail={"reason": "slug_taken", "slug": slug},
    )


def _read_slug_occupant(session: Session, *, tenant_id: int, slug: str) -> tuple[int, str] | None:
    """撞键复核：按 `(tenant_id, slug)` 取 `(id, name)`，**不过滤 `deleted_at`**。

    只取两列，因为这一支唯一要判的是「name 是否相同」。与 `find_kb_by_slug` 的谓词
    故意不同形（那边滤软删，因为它是列表与详情的读端），差别写在口径四末段。
    """
    row = session.execute(
        select(KnowledgeBase.id, KnowledgeBase.name).where(
            KnowledgeBase.tenant_id == tenant_id,
            KnowledgeBase.slug == slug,
        )
    ).one_or_none()
    if row is None:
        return None
    return int(row.id), str(row.name)


__all__ = [
    "KbChange",
    "KbResult",
    "checked_kb_description",
    "checked_kb_name",
    "checked_kb_slug",
    "checked_kb_status",
    "create_knowledge_base",
    "derive_kb_slug",
    "update_knowledge_base",
]
