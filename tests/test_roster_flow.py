r"""串链（P7 第二轮 步 E'，**Lite 档**）：引导 → 登录 → 名册 → 导入 → 授权 → 召回 → 停权与撤权。

这条链此前从没在一次用例里跑完过。本轮十三格各自有替身级与真库读数，而它们之间的**接缝**恰好没人看：
B' 在册那句「起真进程 → 登录拿 cookie → 召回一篇文档 → 登出后立刻召不回」属本轮收口，
C' 在册那句「CLI 建第一个管理员 → 登录拿 cookie → 建部门树 → 授权 → 召回得到那篇文档」整链没跑，
`processes/bootstrap.py` 自己的模块头也明写「『引导 → 建第二个部门 → 挂归属』的两档串链属整轮收口，
不在本入口的验收里」。**本文件是那三句共同的兑现方**（真栈档 `test_roster_flow_server.py`
同判据、不同读数）。三句引文今天仍逐字可查：台账那两句按**追加式**保留为 B' / C' 的交付态读数，
`bootstrap.py` 的模块头在它后面挂了「2026-12-17 各有下文」而没有覆掉原句——
所以这里引的是**写下承诺时的那一句**，不是当前的待办状态。

链的形状被一条现量决定，写在最前面因为它决定了后面每一发：
**`document.acl_level` 零生产写者、恒为列默认 `department`**——上传端点不收这个 Form 参数
（`api/documents.py:upload_document` 只有 `file` 与 `kb_id`），也没有改档位的端点，
所以链上那篇文档的主体基线**永远是**两个串的并集：`department:<上传者主部门>` 与
`user:<上传者>`（`services/acl/principals.py` 的 `effective_document_principals`
第一条规则：档位给基线、授权只做加法）。
于是：若让引导出来的 root（挂在**根部门**）上传，`department:<根>` 会沿查询侧的祖先链
覆盖全租户，「授权给研发」这一环**不可观测**、负对照恒假。裁决是**上传者是叶子部门成员
（alice，挂前端）、授权者是管理员（root）**——这条链因此第一次同时用两道身份，
而「为什么不能都让 root 做」就是这一段。

八发用例：**前七发各钉链上一段，射程不重叠**，第八发不测产品而测本文件的 import 表：

1. `test_the_bootstrap_admin_walks_login_roster_grant_to_a_subtree_recall` —— 阶段 0→8 的正链，
   一发走完不拆（拆开等于把接缝重新塞回分段用例的那个缝隙，继承步 AD 的纪律）。
2. `test_a_sibling_subtree_member_does_not_recall_the_granted_document` —— 兄弟子树（市场）召不回，
   **带同用例正对照**；钉「祖先链 + 显式授权」是承重件而不是 everyone 兜底。
3. `test_stopping_a_user_revokes_the_live_ticket_so_the_same_cookie_gets_401` —— 阶段 9，
   断的是 **401 与 403 的分界**而不是任一码；同批读回库里的 `revoke_reason`。
4. `test_logging_out_revokes_the_ticket_and_the_same_cookie_is_refused_at_once` —— 阶段 10 登出半，
   含「撤一张已撤的票」那一支（它不判 CSRF，且不来自任何 rowcount）。
5. `test_the_last_active_super_admin_cannot_be_stopped_through_the_roster_write` ——
   D' 口径八在链上，带对照格（先建出第二枚超管，同一支写就该放行）。
6. `test_the_grant_revocation_puts_acl_version_back_on_the_pre_grant_number` —— 撤权：
   `acl_version` 逐字回到加前那个数（步 S 的判据第一次落在带自建身份的链上）。
7. `test_a_role_change_alone_does_not_move_the_recall_set` —— 角色不进主体计算，
   两个方向各读一次：看得见的人命中集合逐字不变、看不见的人升成 `kb_admin` 仍然看不见。

8. `test_the_imported_fixtures_are_live_in_this_module` —— **不跑链、不碰产品**，钉的是本文件
   的 import 表：夹具搬去 `roster_flow_world` 之后，autouse 那一枚漏 import 不会报错只会静默污染。

**四条纪律**，前三条继承自步 AD（它们是「串链用例自己不心虚」的前提）：

- 全程不手写 `Document` / `DocumentVersion` / `Chunk` / 索引行 / `Tenant` / `User` / `Department`，
  只走公开入口——**唯一的库面写是 `knowledge_base` 那一行**（全仓零写者，判据与理由在
  `roster_flow_support.seed_kb`，且它属 P8 首格的范围，不是这里的遗漏）。
- 每个负断言都有**同一次用例内**的正对照：召不回配「同事召得回」，401 配「未停权者同一句查询 200」。
  没有正对照的负断言恒真——它挡不住 worker 停了、集合空了、handler 装配坏了这三种完全不同的故障。
- 召回按 `(document_id, version_id)` **集合**断，不按次序：Lite 上 COSINE 与向量长度无关
  （`StubEmbedder` 的假向量都沿同一根轴 ⇒ 所有行同分），次序在替身级不是事实。
- **驱动器只走位**：`roster_flow_support.run_chain` 里没有一枚 bool，阶段行数、正负例、401/403
  全留在这里说话。真栈档读到与替身级不同的数时，红要落在被测的那一跳上，而不是落在支持件里。

**本档只到替身级，且刻意不主张四件事**（真栈档分开发言）：

- **撤销可见性等价**（规矩 13）：Lite 上没有那个约 0.2s 的窗口，「撤完立刻召不回」在真服务端
  还有另一条一致性理由，这里量不到也证不了。
- **`FOR UPDATE` 的实际串行性**：SQLite 上它是 no-op；本档也**不量并发交错**（步 AD/AE 同一裁决：
  只写判据不量交错，**别读成「死锁已排除」**）。
- **答案质量与问答那一跳**：链走到 `POST /v1/search` 为止，不走到 `POST /v1/chat/stream`。
  这是**范围不是遗漏**：生产默认档位名在当前凭据上恒回 403（`rules/model-access.md`），
  把它挂进收口链会把「名册与会话串通了」与「百炼账号有没有该模型权限」混成一团。
  P8 若要「登录后问一题」，那格自己承担档位名。
- **`acl_version` 的语义是内容指纹而不是单调计数**（`services/acl/index_state.py`）。
  所以第 6 发那句「回到加前那个数」成立的前提是**主体集合恰好回到加前的集合**，
  而这不是巧合而是撤权那支的定义；若日后有人把它改成递增序号，这一发会红在
  「撤权后版本号变了」而不是红在「没回到」，红话指错了方向——所以这里同时断「加权动过」与「撤权回到」。

夹具两处偏离出厂默认，各有一条会静默的口径：
**`identity_source="session"` 从 `app.state.settings` 读**（`api/identity.py` 装配点、
`api/auth.py` 两处），所以注入一份 `Settings` 就换档，不必动 env、不必 `cache_clear()`；
**票一律从原始 `Set-Cookie` 头取而不走 cookie jar**——登出与撤销都会把 cookie 置成
`Max-Age=0`，jar 里的票在这些点上**已经没了**，而服务端那句 401 对
「没带票 / 票查无 / 票已撤 / 票过期」**逐字同句**，于是「jar 帮我们带回票」与
「我们拿着一枚死票再打一次」在 jar 上同形。
`base_url` 仍然是 https（`auth_cookie_secure` 默认 `True`），但它在这里只负责
「链不跑在 http 上」这个形状，**不负责替我们保管票**——计划原文写的是后者，实现时否证。

**支撑面在本步切成三份文件**，切法按「坏法是不是同族」而不是按行数平均：两档共用的字面量、
对外动作形状与链驱动器住 `roster_flow_support.py`，库面窄读住 `roster_flow_reads.py`，
Lite 那台世界（夹具 + 本档四枚量具）住 `roster_flow_world.py`。动因与各自口径写在那两份的模块头。
这里只补一条**跨文件才存在的坑**，而它在拆分当次就现场炸了一发：夹具搬进
`roster_flow_world.py` 之后，本文件必须把**整条依赖链**import 进来——`world` 与 `empty_index`
两枚夹具，**以及它们形参里的 `settings` 与 `index`**。只 import 那两枚的话，八发用例一起红在
`fixture 'settings' not found`（2026-12-17 拆分后首通读数，八条 error 全在 setup 期）：
pytest 解析夹具依赖按**消费方模块**的注册表说话，不按定义方模块——「import 了夹具」不等于
「import 了夹具能跑」。上一版本文件那句散文只说了 autouse 那一半，因此把这条写成了推理，
现量把它换成读数。
`empty_index` 那一行另有**第二种坏法，而且不红**：漏掉它，autouse 的生效范围（「所在模块或其
conftest」）失效，每发用例从上一发残留的索引行起步，最先被那种污染炸到的恰好是「撤权后召得回」
那一发，红话指向权限层。所以最后一发用例专门钉这两半
（`test_the_imported_fixtures_are_live_in_this_module`），它不测产品，测的是本文件的 import 表。

三处档位相关的重复件，登记为债而不是顺手合并：`_index_rows` / `_acl_versions` / `_principal_union`
在真栈档同名同语义，但那份的入参来自显式 `Strong` 读（规矩 13 要求两者不同形，所以不下沉）；
CLI 的替身化三枚 `monkeypatch` 住在 `roster_flow_world`，与 `test_process_bootstrap.py` 那处副本并存
（**这里刻意不写 grep 判据**：上一版写了一条，而那句话本身就命中它要数的模式，
于是「两处副本」这条读数会随复述涨成三处——本仓「判据自污染」那一族）；
引导那一跳本身在两档各跑一次。
"""

from __future__ import annotations

import ast
from collections.abc import Mapping
from pathlib import Path

import roster_flow_reads as rr
import roster_flow_support as rf
from documents_flow_support import (
    PRINCIPAL_USER,
    QUERY,
    document_pointer_of,
    drain,
    succeeded_only,
    version_flags_of,
)
from kb.core import credentials
from kb.db.models.enums import VersionStatus
from roster_flow_world import (  # 四枚夹具名缺一不可：见模块头那条跨文件的坑
    _WORKER_ID,
    RosterWorld,
    _acl_versions,
    _chain,
    _index_rows,
    _principal_union,
    empty_index,
    index,
    settings,
    world,
)

# ------------------------------------------------------------------ 阶段 0→8


def test_the_bootstrap_admin_walks_login_roster_grant_to_a_subtree_recall(
    world: RosterWorld,
) -> None:
    """CLI 建出来的那个人真登得进来，并用那张票把文档授给研发子树、让子树里三个人各自召回到它。

    这一发是整条链的存在理由：B' 与 C' 各自在册那句等待说的是同一件事的两半，
    而此前两半分别在自己的单元档里成立，从没在同一条链上同时可见。
    它同时是**本档唯一一发同时读库、读索引、读 HTTP 三面**的用例，
    所以三个面的坐标在这里第一次被放在一起比对（回执 id 与库内 id、库内主体串与索引主体串）。
    """
    # --- 阶段 0：引导落下的四行。CLI 只报「成功」与三枚主键，行数与档位由这里读库
    tenant_id = rr.tenant_id_of(world.factory, rf.TENANT_SLUG)
    assert tenant_id is not None, "CLI 退 0 而库里没有那个租户"
    root = rr.user_row_of(world.factory, tenant_id=tenant_id, username=rf.ROOT_USERNAME)
    assert root is not None, "库里读不到 CLI 声称建好的那个人：两条量具指的不是同一个人"
    root_id, root_role, root_status, root_primary = root
    assert (root_role, root_status) == (rf.ROLE_SUPER_ADMIN, rf.STATUS_ACTIVE)
    assert root_primary == rr.department_id_of(
        world.factory, tenant_id=tenant_id, name=rf.ROOT_DEPARTMENT_NAME
    ), "那枚 super_admin 没挂在根部门上：祖先链那一族读数会跟着错位"
    #: 自描述串形：前缀 + 六段。**只断形状不看内容**——那一列是可校验的口令散列，
    #: 断言里出现它的任何一段都是把凭据写进日志（`password_hash_of` 的 docstring 同一条红线）
    stored = rr.password_hash_of(world.factory, root_id)
    assert stored.startswith(f"{credentials.ALGORITHM_PREFIX}$"), "库里那一行不是自描述串形"
    assert len(stored.split("$")) == 6, "不是 `scrypt$n$r$p$salt$hash` 那一形"

    # --- 阶段 1→8：一次走到底（阶段划分与坐标全在 `roster_flow_support.run_chain`）
    reading = _chain(world)

    # --- 阶段 1：库里存的是摘要不是票，且 root 此刻恰好一张现役票
    rr.session_digest_is_not_the_ticket(
        world.factory, user_id=reading.root_id, ticket=reading.root_ticket
    )
    sessions_before = rr.flow_sessions_of(world.factory, reading.root_id)
    assert len(sessions_before) == 1, "CLI 之后那一发登录写出了不是一张票"
    assert sessions_before[0][0] is None, "刚签出去的票已经带着撤销时间"
    #: 负对照：错口令 ⇒ 同句族那一枚 401，且**一行会话都不落库**
    refused = rf.login_response(
        world.client,
        tenant=rf.TENANT_SLUG,
        username=rf.ROOT_USERNAME,
        password="not-the-password-at-all",
    )
    assert refused.status_code == 401, f"错口令不是 401：{refused.status_code} {refused.text}"
    assert refused.json()["error"]["code"] == rf.CODE_INVALID_CREDENTIALS
    assert len(rr.flow_sessions_of(world.factory, reading.root_id)) == len(sessions_before), (
        "拒登那一支写出了会话行：它是拒绝路径，落不了库（`services/auth/login.py` 模块头第四条）"
    )

    # --- 阶段 2：树。两个数并排才把「漏的是哪一层」说出来（闭包少写祖先行时部门计数仍对）
    assert rr.department_rows_of(world.factory, reading.tenant_id) == (
        rf.DEPARTMENT_ROWS_AFTER_BUILD,
        rf.CLOSURE_ROWS_AFTER_BUILD,
    ), "部门或闭包的行数与推的那个不符：若差在闭包，祖先链那一族读数全指向检索层"

    # --- 阶段 3：归属边（Core 侧 `insert()` 写的，构造点判据看不见它 ⇒ 必须真读库）
    eng_id = reading.dept_ids[rf.DEPT_ENG]
    fe_id = reading.dept_ids[rf.DEPT_FE]
    be_id = reading.dept_ids[rf.DEPT_BE]
    alice_id = reading.member_ids["alice"]
    assert rr.membership_ids_of(world.factory, alice_id) == tuple(sorted((fe_id, be_id))), (
        "alice 的归属边不是「前端 + 后端」：阶段 8 那条『并集不是主部门单值』的读数失去载体"
    )

    # --- 阶段 6：四跳跑到激活，且归属部门是受理期快照而不是现值
    assert reading.upload_kinds == rf.UPLOAD_JOB_SEQUENCE, "上传那一轮的 kind 序列与预期不符"
    assert reading.grant_kinds == rf.GRANT_JOB_SEQUENCE, "授权没派出一轮 ACL_RECOMPUTE"
    assert version_flags_of(world.factory, reading.version_id) == (
        True,
        VersionStatus.READY.value,
    ), "那一版没被激活"
    assert document_pointer_of(world.factory, reading.document_id)[0] == reading.version_id
    assert rr.owner_dept_of(world.factory, reading.document_id) == fe_id, (
        "归属部门没快照成前端：阶段 3 之后 alice 多了一条归属边，若那一列跟着现值走，主体基线就会漂"
    )

    # --- 阶段 7：库侧与索引侧两半，同一批主体（规矩 16：`acl_version` 与 `principals` 同批）
    #: 两枚主体类型串来自两份支持件，**不是漏改**：`"user"` 在 `documents_flow_support` 里已有主人
    #: （`test_documents_flow.py` 用它提交授权体），本链只新增 `"department"` 那一枚。
    #: 在 `roster_flow_support` 里再抄一份同值字面量，会把「两档链提交的是同一档主体类型」
    #: 这件事从共享变成巧合——改一边时另一边不会红。
    pairs = rr.acl_pairs_of(world.factory, reading.document_id)
    assert (rf.PRINCIPAL_DEPARTMENT, str(fe_id)) in pairs, "档位那一支基线没落库"
    assert (PRINCIPAL_USER, str(alice_id)) in pairs, "作者那一支基线没落库"
    assert (rf.PRINCIPAL_DEPARTMENT, str(eng_id)) in pairs, "显式授权没落库"
    assert all(":" not in ref for _, ref in pairs), (
        "`document_acl` 存了索引侧的复合串（步 Q 那个 bug 的形状）：授权加了永不上效"
    )
    rows = _index_rows(world, reading.document_id)
    assert rows, "四跳没写出索引行，后面三发召回全是空集"
    index_refs = _principal_union(rows)
    assert f"{rf.PRINCIPAL_DEPARTMENT}:{eng_id}" in index_refs
    assert f"{PRINCIPAL_USER}:{alice_id}" in index_refs
    assert len(_acl_versions(rows)) == 1, "同一篇文档的不同行停在不同 `acl_version` 上"

    # --- 阶段 8：三个正例。次序不可断（Lite 上同分），只断命中集合
    for name in ("alice", "bob", "carol"):
        assert reading.document_id in reading.recall[name], (
            f"{name} 召不回：祖先链或显式授权没起作用，而 HTTP 面回的是 200"
        )


# ------------------------------------------------------------------ 阶段 8 的负例


def test_a_sibling_subtree_member_does_not_recall_the_granted_document(
    world: RosterWorld,
) -> None:
    """市场（研发的兄弟子树）召不回；同一句查询、同一篇文档，研发直属召得回。

    **这一发的强度完全取决于上传者是谁**：若由 root（挂根部门）上传，`department:<根>`
    沿查询侧祖先链覆盖 dave ⇒ 断言恒真，而断言恒真的负例比没有负例更坏
    （它挡住的是「有人把这一发改成断 dave 召得回」，而真正的越权读不出来）。
    所以本发与第 1 发共用同一条驱动器，而那条驱动器的上传者写死在叶子部门。

    断的是**命中集合整体为空**而不是「不含那一篇」：链上只有这一篇文档，
    于是空集就是「没有别的文档替他兜住可见性」的证据，而不含那一篇则允许
    「索引里有第三篇他看得见」这种解释混进来。

    **不用 `dense_hits` 当分辨器**：主体集是被推进 Milvus 检索表达式的
    （`vectorstore/filters.py`），并在结果侧再判一次，所以 dave 的 `dense_hits` 本来就是 0
    ——「命中后被 ACL 丢掉」这一档在这条链上**结构性地读不出来**。
    正对照因此不能换成「dave 命中了但被丢」，只能是「同一句查询换个人就有」。
    """
    reading = _chain(world)
    assert reading.recall["dave"] == frozenset(), (
        "市场召得回：祖先链或授权范围放宽了，而那正是事实一（`acl_level` 恒为 department）"
        "要避开的形状"
    )
    #: 正对照：同一条查询、同一篇文档，唯一变量是身份
    assert reading.document_id in reading.recall["carol"], (
        "研发直属也召不回：那这一发的「dave 召不回」就不是权限读出来的，而是索引本来就空"
    )


# ------------------------------------------------------------------ 阶段 9


def test_stopping_a_user_revokes_the_live_ticket_so_the_same_cookie_gets_401(
    world: RosterWorld,
) -> None:
    """停权那一刻撤销现役票 ⇒ 同一张 cookie 再打是 **401**，而不是读侧那句 403。

    断的是**分界**而不是任一码：`api/identity.py` 在解析身份时就抛 `session_expired`（401），
    而 `services/retrieval/principals.py` 那句「已离职或停用」的 403 是**票还活着**时的兜底。
    两族都是「这个人看不见了」，但修复动作在两头（前者是会话撤销，后者是主体计算），
    所以合并成一族读数的话，「撤销写在停权那一刻」（C' 把 B' 那句在册改口的落点）
    就永远读不出来——它的唯一证据是**码**。

    同批读回库里的 `revoke_reason`：它必须与登出那一支**分码**（规矩 10），
    `disabled` 与 `logout` 合并计数就再也答不出「这批人是自己走的还是被查出来的」。

    正对照是同一条查询、另一个人：bob 未停权 ⇒ 200 且照旧命中。
    """
    reading = _chain(world)
    alice_id = reading.member_ids["alice"]
    fe_id = reading.dept_ids[rf.DEPT_FE]

    stopped = rf.write_user(
        world.client,
        reading.root_ticket,
        user_id=alice_id,
        display_name=None,
        role=rf.ROLE_MEMBER,
        status=rf.STATUS_DISABLED,
        primary_dept_id=fe_id,
    )
    assert stopped.status_code == 200, f"停权那一发没成：{stopped.status_code} {stopped.text}"
    assert rr.user_role_status_of(world.factory, alice_id) == (
        rf.ROLE_MEMBER,
        rf.STATUS_DISABLED,
    ), "端点回了 200 而库里那一行没落到停权档（规矩 12：不信回执，回读再判）"

    sessions = rr.flow_sessions_of(world.factory, alice_id)
    assert len(sessions) == 1, "链上那一发登录之外还有第二张票：本发读的撤销原因就有歧义"
    revoked_at, reason = sessions[0]
    assert revoked_at is not None, "停权那一发没撤销现役票（B' 那句在册改口没落地）"
    assert reason == rf.REVOKE_DISABLED, f"撤销原因不是 disabled：{reason}"

    refused = rf.search_response(
        world.client, reading.member_tickets["alice"], kb_id=reading.kb_id, query=QUERY
    )
    assert refused.status_code == 401, (
        f"下场不是身份接缝那一支而是 {refused.status_code}："
        f"若它是 403，说明会话没被撤销、请求走到了读侧兜底"
    )
    assert refused.json()["error"]["code"] == rf.CODE_SESSION_EXPIRED

    #: 同一枚人、正确口令，重新登录也进不来——而码**不是**同句族那一枚
    relogin = rf.login_response(
        world.client, tenant=rf.TENANT_SLUG, username="alice", password=rf.MEMBER_PASSWORD
    )
    assert relogin.status_code == 401, f"停权者还能登录：{relogin.status_code} {relogin.text}"
    assert relogin.json()["error"]["code"] == rf.CODE_ACCOUNT_STOPPED, (
        "读到的不是 `account_stopped`：那一支排在口令校验之后，"
        "所以只有交对口令的人才听得到它，与同句族那六支分码（规矩 10）"
    )

    #: 正对照：没被停权的人，同一条查询照旧命中
    assert reading.document_id in rf.recall_ids(
        world.client, reading.member_tickets["bob"], kb_id=reading.kb_id, query=QUERY
    ), "bob 也召不回：那 alice 那一发 401 就不是停权读出来的"


# ------------------------------------------------------------------ 阶段 10 登出半


def test_logging_out_revokes_the_ticket_and_the_same_cookie_is_refused_at_once(
    world: RosterWorld,
) -> None:
    """登出后同一张票立刻召不回，且**重放那一发**回 `revoked: False` 而不是又撤一次。

    B' 那句「登出后立刻召不回」此前只在单元档里成立（`test_api_auth.py` 读原始
    `Set-Cookie` 头），本发把它放在**带着真实身份接缝的链**上：链上还有另一篇文档、
    另一个知识库、另三个人的现役票，所以「立刻」在这里的意思是
    「同一台库、同一个索引、同一条 HTTP 通路上，下一发就是 401」，而不是夹具里只有一张票。

    三档语义各读一次（`api/auth.py` 模块头第四条）：真撤掉一张 ⇒ `revoked: True`；
    撤一张已撤的票 ⇒ 200 + `revoked: False` 且**不判 CSRF**（所以本发那一枚重放**故意不带头**）；
    没带 cookie ⇒ `revoked: False`（那一档由 `ticket_of` 的存在证明，不在本发）。

    第二档是链上唯一能读到「返回值不来自 rowcount」的地方：那条 UPDATE 的谓词带
    `revoked_at IS NULL`，重放时匹配 0 行，而两种方言报的都是匹配数（规矩 12 那条改口的现量），
    所以「撤没撤到」只能由写前点读与写后回读判出来——本发断的就是**回执**而不是任何计数。
    """
    reading = _chain(world)
    bob_id = reading.member_ids["bob"]
    ticket = reading.member_tickets["bob"]

    done = rf.logout(world.client, ticket, reading.member_csrf["bob"])
    assert done.status_code == 200, f"登出没成：{done.status_code} {done.text}"
    body = done.json()
    assert set(body["data"]) == rf.LOGOUT_DATA_KEYS, f"登出回执键集漂移：{sorted(body['data'])}"
    assert body["data"]["revoked"] is True, "登出那一发没真撤掉票"

    sessions = rr.flow_sessions_of(world.factory, bob_id)
    assert len(sessions) == 1
    assert sessions[0][0] is not None, "回执说撤了而库里那一行没动（规矩 12）"
    assert sessions[0][1] == rf.REVOKE_LOGOUT, f"撤销原因不是 logout：{sessions[0][1]}"

    refused = rf.search_response(world.client, ticket, kb_id=reading.kb_id, query=QUERY)
    assert refused.status_code == 401, (
        f"登出后同一张票还能用（{refused.status_code}）：服务端会话撤不回，那就是自包含令牌的形状"
    )
    assert refused.json()["error"]["code"] == rf.CODE_SESSION_EXPIRED

    #: 重放那一发：**不带 CSRF 头**，读的正是「库里查无此票 ⇒ 幂等退且不判 CSRF」那一支
    replay = rf.logout(world.client, ticket, None)
    assert replay.status_code == 200, f"重放不是幂等退：{replay.status_code} {replay.text}"
    assert replay.json()["data"]["revoked"] is False, "重放被当成又撤了一次"
    assert rr.flow_sessions_of(world.factory, bob_id) == sessions, "重放改写了第一次留下的原因"

    #: 正对照：另一个人（没登出、没停权）同一句查询照旧命中
    assert reading.document_id in rf.recall_ids(
        world.client, reading.member_tickets["alice"], kb_id=reading.kb_id, query=QUERY
    ), "alice 也召不回：那 bob 那一发 401 就不是登出读出来的"


# ------------------------------------------------------------------ 口径八在链上


def test_the_last_active_super_admin_cannot_be_stopped_through_the_roster_write(
    world: RosterWorld,
) -> None:
    """最后一枚现役 `super_admin` 不能经名册写端停权，而**建出第二枚之后同一支写就放行**。

    本发不跑链：它钉的是名册写侧那道闸（D' 口径八），与文档、索引、召回无关，
    而跑链会让「谁把这一发弄红的」从一道闸变成十二段。它与名册单元档的分工是——
    那边按函数与替身夹具钉「闸的形状」，这边钉「**经 HTTP 面、用一枚真票、在链上的世界里**
    这道闸仍然拦得住」，也就是它没被身份接缝或角色闸提前吃掉。

    对照格是必需的，否则断言恒真：库里只有一枚超管时，任何「不能停」的实现都绿；
    先建出第二枚超管，同一支写放行，才把「闸在数人」与「闸在拒一切停权」分开。

    两枚 409 是**两个 reason 而同一个码**：`self_change_refused`（不能动自己）与
    `last_super_admin_refused`（动了就没人能动）——换操作者就能成的那一枚与换谁都不成的那一枚
    必须分开（规矩 10）。而统一信封只出 `code` 与 `message`、`detail` 不外发，
    所以链上唯一可得的分辨证据是**两句 message 不相等**。
    """
    tenant_id = rr.tenant_id_of(world.factory, rf.TENANT_SLUG)
    assert tenant_id is not None, "夹具里的引导没落库"
    root_row = rr.user_row_of(world.factory, tenant_id=tenant_id, username=rf.ROOT_USERNAME)
    assert root_row is not None
    root_id = root_row[0]
    root_ticket, _root_csrf = rf.login(
        world.client,
        tenant=rf.TENANT_SLUG,
        username=rf.ROOT_USERNAME,
        password=rf.ROOT_PASSWORD,
    )
    root_dept = rr.department_id_of(
        world.factory, tenant_id=tenant_id, name=rf.ROOT_DEPARTMENT_NAME
    )
    #: 本发不跑链，所以下面那条「票还活着」的正对照要自己有一枚真知识库行
    #: （种子件的理由与那条零写者判据在 `roster_flow_support.seed_kb`）。
    kb_id = rf.seed_kb(world.factory, tenant_id=tenant_id)
    live = rf.search_response(world.client, root_ticket, kb_id=kb_id, query=QUERY)
    assert live.status_code == 200, (
        f"CLI 建的人登录之后那张票本来就不可用：{live.status_code} {live.text}"
        "——下面那句 401 因此恒真，本发什么都没读到"
    )

    # --- 建一个 kb_admin：建到非默认角色要过角色闸，只有 super 过得了，所以这一发必须先有 root
    rf.create_member(
        world.client,
        root_ticket,
        username="eve",
        password=rf.MEMBER_PASSWORD,
        primary_dept_id=root_dept,
        role=rf.ROLE_KB_ADMIN,
    )
    eve_row = rr.user_row_of(world.factory, tenant_id=tenant_id, username="eve")
    assert eve_row is not None
    #: 回读而不是信建号回执（规矩 12）：下面那句「eve 有资格发这一支写」的前提是她的档位真落成了
    assert eve_row[1:3] == (rf.ROLE_KB_ADMIN, rf.STATUS_ACTIVE), f"eve 的档位没落库：{eve_row[1:3]}"
    eve_ticket, _eve_csrf = rf.login(
        world.client, tenant=rf.TENANT_SLUG, username="eve", password=rf.MEMBER_PASSWORD
    )

    refused = rf.write_user(
        world.client,
        eve_ticket,
        user_id=root_id,
        display_name=None,
        role=rf.ROLE_SUPER_ADMIN,
        status=rf.STATUS_DISABLED,
        primary_dept_id=root_dept,
    )
    self_refused = rf.write_user(
        world.client,
        root_ticket,
        user_id=root_id,
        display_name=None,
        role=rf.ROLE_SUPER_ADMIN,
        status=rf.STATUS_DISABLED,
        primary_dept_id=root_dept,
    )
    assert refused.status_code == 409, f"最后一枚超管被停了：{refused.status_code} {refused.text}"
    assert self_refused.status_code == 409, f"自我停权被放行：{self_refused.status_code}"
    refused_body = refused.json()["error"]
    self_body = self_refused.json()["error"]
    assert refused_body["code"] == self_body["code"] == "conflict"
    assert refused_body["message"] != self_body["message"], (
        "两枚 reason 合成了一句话：`detail` 不外发，所以界面再也分不出"
        "「换个操作者就成」与「换谁都不成」"
    )
    assert rr.user_role_status_of(world.factory, root_id) == (
        rf.ROLE_SUPER_ADMIN,
        rf.STATUS_ACTIVE,
    ), "被拒的那一发仍然改了库（规矩 12 的反面）"

    # --- 对照格：第二枚超管在场，同一支写就该放行
    rf.create_member(
        world.client,
        root_ticket,
        username="mallory",
        password=rf.MEMBER_PASSWORD,
        primary_dept_id=root_dept,
        role=rf.ROLE_SUPER_ADMIN,
    )
    allowed = rf.write_user(
        world.client,
        eve_ticket,
        user_id=root_id,
        display_name=None,
        role=rf.ROLE_SUPER_ADMIN,
        status=rf.STATUS_DISABLED,
        primary_dept_id=root_dept,
    )
    assert allowed.status_code == 200, (
        f"有了第二枚超管仍然拒绝：{allowed.status_code} {allowed.text}"
        "（那一支的判据是「集合恰好等于目标自己」，不是「目标在册且数不出别人」）"
    )
    assert rr.user_role_status_of(world.factory, root_id) == (
        rf.ROLE_SUPER_ADMIN,
        rf.STATUS_DISABLED,
    )
    #: 停权那一刻同批撤销现役票 ⇒ root 那张票也死了（与第 3 发同一条机制，换一个人）。
    #: 同一枚 kb、同一句查询、同一张票，与上面那句 200 逐字同参——变量只有 `user.status`。
    revoked = rr.flow_sessions_of(world.factory, root_id)
    assert [row[1] for row in revoked] == [rf.REVOKE_DISABLED], f"撤销原因不对：{revoked}"
    after = rf.search_response(world.client, root_ticket, kb_id=kb_id, query=QUERY)
    assert after.status_code == 401, f"被停的超管那张票还能用：{after.status_code}"
    assert after.json()["error"]["code"] == rf.CODE_SESSION_EXPIRED


# ------------------------------------------------------------------ 阶段 10 撤权半


def test_the_grant_revocation_puts_acl_version_back_on_the_pre_grant_number(
    world: RosterWorld,
) -> None:
    """撤掉研发那条授权 ⇒ `acl_version` 逐字回到加前那个数，且研发直属召不回、作者仍召得回。

    步 S 那条判据（撤后 `acl_version` 逐字回到加前）此前只在真栈的 ACL 单元档里量过，
    本发把它落在**带自建身份的链**上，于是「回到」这件事第一次同时有三面读数：
    索引里的版本号、检索面的命中集合、库里的 `acl_grant` 行。

    **为什么必须断「加权动过」**：`acl_version` 是主体集合的内容指纹
    （`services/acl/index_state.py`），所以「撤权后等于加前」在一个**从不改版本号**的
    实现下同样成立——那一格就是恒真断言。本发因此先断「授权之后它变了」，
    再断「撤权之后它变回去」，两半缺一不可。
    加前那个数由驱动器的 `peek_after_upload` 缝读出（授权那发之前），
    缝的理由是索引读的形状**档位相关**：Lite 的 `query` 与真服务端的显式 `Strong`
    不是同一枚量具，所以驱动器不代读。

    负断言的正对照是**作者**：撤权撤掉的是部门那一支，不是把整篇文档从索引里抹掉
    ——若索引行没了，「carol 召不回」同样是绿的，而那是完全另一种坏法。
    """
    #: 存**整档**而不是拆成标量：`_acl_versions` 回的是元组，「恰好一档」与「那一档是几」
    #: 是两件事，压成一格就没法在红话里说清是哪一件坏了（第一版就是把两边一个当 list
    #: 一个当 tuple，断言恒假）。
    pre: list[tuple[int, ...]] = []

    def _peek(document_id: int) -> None:
        """在授权那发之前读一次索引：这是链上唯一能拿到「加前那一档」的时点。"""
        pre.append(_acl_versions(_index_rows(world, document_id)))

    reading = _chain(world, peek=_peek)
    assert len(pre) == 1 and len(pre[0]) == 1, f"授权前那一篇的 `acl_version` 不是恰好一档：{pre}"
    pre_version = pre[0][0]

    grant_ids = rr.grant_rows_of(world.factory, reading.document_id)
    assert grant_ids == (reading.grant_receipt_id,), (
        "回执里的 grant_id 与库里那一行不是同一个：撤权那一发就会撤错对象"
    )
    granted = _acl_versions(_index_rows(world, reading.document_id))
    assert len(granted) == 1, f"授权后同一篇文档停在不同版本上：{granted}"
    assert granted[0] != pre_version, (
        "授权没动版本号：那下面那句「回到加前」在一个从不改版本号的实现下同样成立"
    )

    rf.revoke_grant(
        world.client,
        reading.root_ticket,
        document_id=reading.document_id,
        grant_id=grant_ids[0],
    )
    rounds = drain(world.factory, world.handlers, worker_id=_WORKER_ID)
    assert succeeded_only(rounds) == list(rf.GRANT_JOB_SEQUENCE), (
        f"撤权那一轮跑的不是预期序列：{succeeded_only(rounds)}"
    )

    back = _acl_versions(_index_rows(world, reading.document_id))
    assert back == pre[0], f"`acl_version` 没逐字回到加前那个数：{back} ≠ {pre[0]}"
    assert rr.grant_rows_of(world.factory, reading.document_id) == (), "库里那一行没被撤"
    eng_id = reading.dept_ids[rf.DEPT_ENG]
    assert (rf.PRINCIPAL_DEPARTMENT, str(eng_id)) not in rr.acl_pairs_of(
        world.factory, reading.document_id
    ), "`document_acl` 里还留着研发那一支"

    carol_after = rf.recall_ids(
        world.client, reading.member_tickets["carol"], kb_id=reading.kb_id, query=QUERY
    )
    assert reading.document_id not in carol_after, "撤权之后研发直属仍召得回"
    #: 正对照：作者仍召得回（`user:<作者>` 那一支来自档位基线，撤授权不动它）
    assert reading.document_id in rf.recall_ids(
        world.client, reading.member_tickets["alice"], kb_id=reading.kb_id, query=QUERY
    ), "作者也召不回：那 carol 那一发就不是撤权读出来的，而是索引行整个没了"
    rows = _index_rows(world, reading.document_id)
    assert rows, "撤权把索引行删了：可见性的收回靠主体集合，不靠删行"
    assert f"{rf.PRINCIPAL_DEPARTMENT}:{eng_id}" not in _principal_union(rows)


# ------------------------------------------------------------------ 角色不进主体计算


def test_a_role_change_alone_does_not_move_the_recall_set(world: RosterWorld) -> None:
    """改角色不改可见性——两个方向各读一次，缺一半这条断言就是恒真。

    `principals_for_user` 那句「角色不参与主体计算」此前只在检索层的单元档里成立
    （`services/retrieval/principals.py`），链上第一次能问的是它的**对外后果**：
    管理员档位会不会顺带开一条「看得见全部」的旁路。

    所以本发读两个人：
    - **alice（本来就看得见）**：升 `kb_admin` 之后命中集合**逐字不变**——
      只断「仍看得见」是恒真的，逐字相等才把「多看见几篇」也挡掉。
    - **dave（本来看不见）**：升 `kb_admin` 之后**仍然看不见**——
      这一半才是「无管理员调试绕过路径进生产」（CLAUDE.md 硬规矩 2）在链上的读法。
      正对照是 carol（研发直属）同一句查询照旧命中。

    两发写都由 root 执行（改角色要过 `require_role_admin`，放行集只有 `super_admin`），
    而**被改的人自己的票始终不换**：换票就测不到「同一个人、同一个身份、可见性变了没有」，
    而是测到「新票的主体集算得对不对」——那是另一发用例。
    """
    reading = _chain(world)
    alice_id = reading.member_ids["alice"]
    dave_id = reading.member_ids["dave"]
    fe_id = reading.dept_ids[rf.DEPT_FE]
    mkt_id = reading.dept_ids[rf.DEPT_MKT]

    before_alice = set(reading.recall["alice"])
    before_dave = set(reading.recall["dave"])

    for user_id, dept_id in ((alice_id, fe_id), (dave_id, mkt_id)):
        promoted = rf.write_user(
            world.client,
            reading.root_ticket,
            user_id=user_id,
            display_name=None,
            role=rf.ROLE_KB_ADMIN,
            status=rf.STATUS_ACTIVE,
            primary_dept_id=dept_id,
        )
        assert promoted.status_code == 200, f"升角色没成：{promoted.status_code} {promoted.text}"
        assert rr.user_role_status_of(world.factory, user_id) == (
            rf.ROLE_KB_ADMIN,
            rf.STATUS_ACTIVE,
        ), "端点回 200 而库里角色没变：下面那两条「不变」就都失去前提"

    after_alice = rf.recall_ids(
        world.client, reading.member_tickets["alice"], kb_id=reading.kb_id, query=QUERY
    )
    assert after_alice == before_alice, "角色进了主体计算：升档多看见了东西"

    after_dave = rf.recall_ids(
        world.client, reading.member_tickets["dave"], kb_id=reading.kb_id, query=QUERY
    )
    assert after_dave == before_dave == frozenset(), (
        "给一个看不见的人升角色让他看见了：管理员档位开了旁路"
        "（硬规矩 2：无「管理员调试绕过」路径进生产）"
    )
    #: 正对照：同一句查询，研发直属仍然命中
    assert reading.document_id in rf.recall_ids(
        world.client, reading.member_tickets["carol"], kb_id=reading.kb_id, query=QUERY
    ), "谁都不命中：那上面两条「不变」就不是权限读出来的"


# ------------------------------------------------------------ 夹具守卫（不跑链）


def _fixture_marker(source: Path, name: str) -> ast.FunctionDef | None:
    """在那份源码的顶层函数里找 `name`，并确认它带 pytest 夹具标记（否则返回 None）。

    判据是**装饰器名字**而不是私有属性：pytest 靠 `fixture(...)` 的调用注册夹具，而
    `_pytestfixturefunction` 那一枚 marker 是它的实现细节，版本一动这里就假红。
    """
    tree = ast.parse(source.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name != name:
            continue
        assert any(
            _decorator_ends_with(decorator, "fixture") for decorator in node.decorator_list
        ), f"`{name}` 在 `{source.name}` 里已不再是夹具"
        return node
    return None


def _decorator_ends_with(node: ast.expr, tail: str) -> bool:
    """认 `pytest.fixture` / `@fixture` 两种写法。"""
    cursor: ast.expr = node
    if isinstance(cursor, ast.Call):
        cursor = cursor.func
    if isinstance(cursor, ast.Attribute):
        return cursor.attr == tail
    return isinstance(cursor, ast.Name) and cursor.id == tail


def _autouse_flag(node: ast.FunctionDef) -> bool:
    """那枚夹具的标记里有没有 `autouse=True`。"""
    for decorator in node.decorator_list:
        if not isinstance(decorator, ast.Call):
            continue
        for keyword in decorator.keywords:
            if keyword.arg == "autouse":
                return isinstance(keyword.value, ast.Constant) and keyword.value.value is True
    return False


def test_the_imported_fixtures_are_live_in_this_module() -> None:
    """钉跨文件夹具链完整：本模块 import 的那几枚夹具，**连同它们的依赖一起**在册。

    为什么会有这一发：`world` / `empty_index` 自 2026-12-17 的文件拆分起住在
    `roster_flow_world.py`。跨文件用夹具在这里有两种坏法，一种响一种不响：

    其一**响**，但红话不在坏掉的那一行：pytest 解析夹具的形参按**消费方模块**的注册表说话，
    不按定义方模块。拆分后首通就是这个现场——只 import 了那两枚夹具，八发用例一起红在
    `fixture 'settings' not found`，而 `settings` 与 `index` 本身谁都没漏写，是链没跟着搬。
    所以本发不写死四枚名字，而是从**那边的源码算出依赖闭包**再对 import 表：日后在
    `world` 上加一枚夹具形参，这一发自己会长出那条要求，不需要有人记得来改这里。

    其二**不响**：`empty_index` 是 autouse，而 autouse 的生效范围是「它所在的模块或其 conftest」。
    漏那一行什么都不报，只是每发用例从上一发残留的索引行起步（集合是模块级的、库是用例级的），
    最先被炸的是「撤权后 `acl_version` 回到加前」那一发，红话指向权限层而不是指向夹具。

    为什么按 AST 而不是按行为造污染现场：要行为可见就得写两发有状态依赖的用例，
    而那种依赖本身就是 `empty_index` 该挡掉的东西（本仓「夹具替读者下结论」那一族的反面）。
    结构那半读源码即可，且它同时钉住「那边还是 autouse」——把旗标摘掉也红。
    """
    here = Path(__file__).resolve()
    world_source = here.with_name("roster_flow_world.py")

    imported = {
        alias.name
        for node in ast.parse(here.read_text(encoding="utf-8")).body
        if isinstance(node, ast.ImportFrom) and node.module == "roster_flow_world"
        for alias in node.names
    }
    args_by_fixture = _fixture_dependencies(world_source)
    entry_points = {"world", "empty_index"}
    missing = _fixture_closure(entry_points, args_by_fixture) - imported
    assert not missing, f"夹具链没 import 全，缺：{sorted(missing)}"

    chain_fixture = _fixture_marker(world_source, "world")
    empty_fixture = _fixture_marker(world_source, "empty_index")
    assert chain_fixture is not None and empty_fixture is not None, "那份文件里没有这两枚夹具"
    assert _autouse_flag(empty_fixture), "`empty_index` 不再是 autouse：索引污染会静默回来"
    assert not _autouse_flag(chain_fixture), "`world` 变成 autouse：每发都会重跑一次引导 CLI"

    # 上面判的是源码，这四句判的是**运行时真的绑到了东西**——否则「改了名字但 import 表没跟上」
    # 那种半改状态在两半里各绿一次。点名写而不是走 `globals()`：后者让 ruff 看不见使用。
    assert callable(world) and callable(empty_index), "import 到的不是可调用的夹具对象"
    assert callable(settings) and callable(index), "夹具依赖链上的那两枚没绑到可调用对象"


def _fixture_dependencies(source: Path) -> dict[str, tuple[str, ...]]:
    """该文件里每枚顶层夹具的形参名（只收**被 pytest.fixture 标过的**函数）。

    不收装饰器形态的细节：本发要的是「谁依赖谁」，而 autouse 那一维另有断言。
    """
    tree = ast.parse(source.read_text(encoding="utf-8"))
    result: dict[str, tuple[str, ...]] = {}
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        if not any(_decorator_ends_with(d, "fixture") for d in node.decorator_list):
            continue
        args = [a.arg for a in [*node.args.posonlyargs, *node.args.args]]
        result[node.name] = tuple(args)
    return result


def _fixture_closure(names: set[str], args_by_fixture: Mapping[str, tuple[str, ...]]) -> set[str]:
    """从入口夹具出发，沿形参名穿过**该文件自己的夹具**，交出整串传递闭包。

    只在该文件的夹具集内继续展开：`tmp_path` / `monkeypatch` 这类 pytest 内建夹具由框架给，
    不需要 import，把它们算进要求就是假阳性。
    """
    pending = set(names)
    seen: set[str] = set()
    while pending:
        current = pending.pop()
        if current in seen or current not in args_by_fixture:
            continue
        seen.add(current)
        pending.update(args_by_fixture[current])
    return seen
