r"""知识库的读写通路：建档、列表、详情、改名/改档/归档。

2026-12-17 之前 `knowledge_base` 这张表**零生产写者、零 HTTP 通路**：`src/` 里唯一的构造点命中是
`db/models/content.py` 的类声明本身（判据 `git grep -n "KnowledgeBase(" HEAD -- src/kb` → 1 行），
所以库里的行只能来自测试夹具（判据 `grep -rln "KnowledgeBase(" tests/` → 3 份）或手写的 SQL。
`POST /v1/documents` 却从受理那一刻起就要求一个已存在的 `kb_id`
——**容器没有生产者，而内容要先指认容器**。本包是第一次补上写端，也是界面「选库」那一格的数据源。

两条读数口径要钉在这里，因为本包交付态的第一版把这两句写错过：

- **`tools/probe_first_token.py` 不是来源，是消费者。** 它的 `--kb-id` 是必填参数，
  `check_coordinates` 只做三处窄 SELECT 取 `id`（`Coordinates` 那份 docstring 明写「只读不写」），
  那一行不在库里就把它记进 `missing` 并退 2。它**以**一张已有的行**为前提**，而不是造出一张；
  把它列进行的来源是把方向读反了。
- **构造点判据只能对 HEAD 跑，不能对工作树跑。** 裸 `grep -rn` 在工作树上除了真构造点与类声明，
  还会抓到本包与 `writes.py` 模块头引用这条判据的散文，**且每多写一句引用就多一行**
  （规矩 25 那族「判据抓到它自己要排除的东西」在本包的第一发）——所以这里刻意不写行数：
  那不是一个可复现的数，它是本包 docstring 长度的函数。`git grep … HEAD` 读的是提交对象而不是
  工作树，因此对本包自身的编辑免疫，那才是这条结论该钉的量具。

为什么不放进 `services/acl`，也不并进 `services/documents`

`services/acl` 的射程是**权限判定**：它的每一枚函数回答的是「这个人能不能做这件事」
（`guards.py` 五枚闸）或「这个人看得见哪些主体」（`principals.py`）。知识库是一个**业务实体**，
它的规则（标识怎么派生、撞键算重放还是算冲突、归档改的是哪一格）与权限判定无关——
`require_knowledge_base_admin` 住在 `acl/guards.py` 而 `create_knowledge_base` 住在本包，
正是这条分界：**闸在被调的一侧，实体在被建的一侧**。这与 `services/roster/` 的立项理由是同一句
（逐字写在 `roster/departments.py` 模块头），不复述。

不并进 `services/documents` 是因为方向相反：文档是**归属于**库的（`document.kb_id` 那条
`ondelete="RESTRICT"` 的外键），把被引用方的生命周期放进引用方的包里，将来加「空库能不能删」
这一格时就要在文档模块里判知识库的事。分文件按主体分，不按调用次序分。

两模块各管一侧，别互相抄

- `reads.py`：**读侧三条口径**（读端不设角色闸、归档的库仍在列表、`status` 走窄列 + CAST）。
  四枚读数：`read_kb_row`（写侧与详情共用的窄读）、`find_kb_by_slug`（重放判定）、
  `list_knowledge_bases`（游标列表）、`read_knowledge_base_detail`（七键详情，含现算的文档数）。
- `writes.py`：**写侧七条口径**（闸是第一句、slug 派生只产 ASCII 小写、撞键分两档不合并、
  INSERT 包 savepoint 且撞键后复核、`status` 写侧只认枚举成员、只写 `created_by`、
  slug 建后不可改）。它是 `KnowledgeBaseStatus.ARCHIVED` 的全仓第一个写者。

两条共有纪律，写在这里而不是抄两份

1. **只 flush，不 commit**（规矩 5）。提交点仍是 HTTP 层的 `core/db_sync.py:get_session`；
   数量由 `tests/test_app.py` 的 `_COMMIT_QUOTA` 按 AST 钉，**新文件默认配额 0**，
   所以本包任何一处写 `session.commit()` 当场红，不需要有人记得去查。
   `create_knowledge_base` 里那枚 `begin_nested()` 是 savepoint 而不是提交点，
   它回滚的只有 INSERT 那一段（口径四）。
2. **不信 rowcount，写完回读再判定**（规矩 12）。两枚写端都以「回读到的那一行」构造回执，
   回读为空 ⇒ 409 `kb_write_not_applied` 而不是 200（镜射
   `services/documents/removal.py:_stamp_tombstone` 那句处置）。
   `unchanged` / `already` 的判定也做在 Python 侧的字段比较上，不做在「UPDATE 影响了几行」上。

与 `services/roster/` 的一处**相反**口径，必须点名否则会被顺手抄错：名册写端**一个 ACL 作业都不派**
（主体集在查询期现算，名册写的是它的输入），而本包今天也**一派不派**，理由却不同——
`knowledge_base` 不是主体集的来源，它是文档的归属容器，改库名与改可见性没有关系。
将来若加「归档级联收回文档可见性」那一格（`writes.py` 口径五末尾登记的在册缺口），
**那一格必须同批接上派发**，且它接的是文档族的重算通路而不是本包。

今天没交付、且刻意不留占位符号的四格，逐格给归属而不是留人猜：
`owner_id`（无人读它，且「谁能指定别人当负责人」未裁 → `writes.py` 口径六）、
`profile_id` 的写入通路（绑档位要先判「档位不存在时怎么办」，且新库里 `model_profile`
零行 → 同上）、`slug` 改名（唯一键的持有者，改它是另一族判据 → 口径七）、
以及知识库本身的删除通路（本包一个墓碑都不写；软删要连带裁「库非空时能不能删」，
而 `document.kb_id` 那条外键是 `RESTRICT`，属独立一格）。
墓碑那一格的判据住在 `reads.py` 文件头口径二，**本文件不复述那条命令**——
复述一次就多一处「散文被自己那条 grep 抓到」，见那里那格。

本包 re-export 公共面，import 链向下（`acl.guards` / `db.models`），没有任何模块反向 import 本包，
因此不存在 `services/acl.grants` 那一族因循环而留在包外的情况。
"""

from .reads import (
    KbDetail,
    KbEntry,
    KbPage,
    KbRow,
    find_kb_by_slug,
    list_knowledge_bases,
    read_kb_row,
    read_knowledge_base_detail,
)
from .writes import (
    KbChange,
    KbResult,
    checked_kb_description,
    checked_kb_name,
    checked_kb_slug,
    checked_kb_status,
    create_knowledge_base,
    derive_kb_slug,
    update_knowledge_base,
)

__all__ = [
    "KbChange",
    "KbDetail",
    "KbEntry",
    "KbPage",
    "KbResult",
    "KbRow",
    "checked_kb_description",
    "checked_kb_name",
    "checked_kb_slug",
    "checked_kb_status",
    "create_knowledge_base",
    "derive_kb_slug",
    "find_kb_by_slug",
    "list_knowledge_bases",
    "read_kb_row",
    "read_knowledge_base_detail",
    "update_knowledge_base",
]
