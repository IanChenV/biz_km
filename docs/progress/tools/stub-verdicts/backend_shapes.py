"""后端那一头的判定读数：真 router 上「一次坏几枚就报几枚、按声明序、空串不等于省略、field 是 loc 串」。

    uv run python docs/progress/tools/stub-verdicts/backend_shapes.py

**为什么要有它，且为什么要挂真 router**（2026-12-24 格 49）：替身层从格 49 起把「越界就 422」
当成与后端同形的不变量，而那句话的**主语是后端**——它到底一次交回几条 `problems`、按什么序、
`?page_size=`（空串）算不算给了坐标、`field` 到底写不写前缀，此前只活在会话记忆里。本件把这几句
变成可复跑的读数，与 `stub_verdicts.mjs`（量替身那一头）成对：两头各跑一遍，差额就是形状差本身。

第一版**不挂真 router**，用一份「与 `api/audit.py` 逐字同形的注解」自建最小端点。那一版量出的
BIGINT 那一族是不可迁移的：自建那份漏了 `le=BIGINT_SIGNED_MAX`，于是它说「`9223372036854775807`
被接受」而真端点根本不这么判。这属规矩 24 那一族（RED 档不检验判据自身的自洽性）——**读数没错，
错的是它读的是另一棵树**。所以现款把真 `create_app()` 挂上，注解从 `src/kb/api/*.py` 现读，
本件里**一个区间数字都不写**（写了就是第三份真值源）。

**期望值从替身那一侧的表抄过来**：下面每一行的期望字段序就是替身声称的后端形状——
查询串来自 `frontend/src/dev/queryParams.ts` 那七张表，体来自 `frontend/src/dev/fixtures.ts` 的
`bodyShape` 调用点与 `streamFixtures.ts` 的 `wireIssues`。跑绿证的是「替身抄对了」；跑红要先判
哪一侧错——**别顺手把期望改成实际值**（那正是本件要抓的那族漂移在量具自身上的重演）。
已知会红的两格刻意留着并写明，都不是待修：
`/v1/audit?actor_id=0&action=` 在真服务端按签名序交 `[action, actor_id]`（串与整数交替声明），
而替身分两族读、交回 `[actor_id, action]`；`POST /v1/chat/stream` 的坏 JSON 那一格期望写的是
**后端实测的偏移**（`body.19`），而替身那一侧的偏移按引擎取（V8 从 `SyntaxError.message` 读、
JavaScriptCore 退成串尾），所以 `stub_verdicts.mjs` 对那一格只拍前缀不拍数字。两格都在
`queryParams.ts` / `streamFixtures.ts` 的注释里登记过，本件把差额读出来而不是抹平，
按规矩 10「两件事不许互相顶替」。

**退码三态**：`0` = 每格都有结论且与期望一致；`1` = 跑通了但有格不符（要么后端改了形状，
要么期望写歪，两者都要人判）；`2` = 量具自己坏了（建栈失败、路由对不上、某格压根没走到判定）。

**不覆盖什么**（逐样点名，别把这一件读成「后端判定有闸」）：

- 它是**手工档**，不在 `make test` 也不在 CI 里。常载体闸是
  `tests/test_frontend_stub_verdicts.py`，它拍的是**静态形状**（端点 × 参数名的成员关系、
  以及 `dev/` 里每一枚 `problemEntry` 的 field 字面是否带 loc 前缀），拍不出「一次坏两枚时交回
  几条」——那需要真发请求，而那正是本件的存在理由。
- **`reason` 那一格本件一格都不拍**。两侧的理由不同族（替身的查询档是自造短码、体档是手抄的
  pydantic 整句；后端恒为整句），而页面不许按它分支——拍它等于给一条刻意不同形的口径立闸。
  本件只拍 `field` 的**名字与顺序**，那是被按键查的一格。
- 写端只覆盖**形状判定**那一跳：库里没有文档行、没有知识库行，所以「422 还是 404」在本件里
  恰好是承重的那一格（形状判定排在存在性之前），而 409 / 403 / 幂等去重一档结构性不可达。
- `POST /v1/documents`（multipart）一格都没有：它先撞 `Settings` 的存储凭据长度判定，
  那一发交回的是**不带 `meta` 的 422**（本件塞了 `s3_access_key` / `s3_secret_key` 才绕开），
  而替身对 multipart 的判定另有 `fixtures.ts` 的 `uploadDoc`，两侧从未在同一档上对拍过。
- 200 的那些格**只证「没被参数校验挡住」**，不证返回内容：库里只有名册种子，审计表是空的。
- 身份走 `trusted_headers` 且用 `super_id`，所以 401 / 403 两档在本件里结构性不可达——
  那两档的放行集读数在 `tests/test_api_audit.py`（它同时钉着「拒了就不读表」）。
- **`{}` 与「压根没体」是两档**（`POST /v1/knowledge-bases` 前者交 `body.name` 一枚，
  后者也交一枚，而**非对象体** `7` / `[]` / `null` 交三枚）。本件跑 `{}` 与 `7` 两档；
  「无体」那一档替身并不到（`bodyOf` 把一切非对象读成 `{}`），差额登记在 `fixtures.ts` 的
  `bodyShape` 文件头，不在这里假装对齐。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from typing import Any

#: 本件住 `docs/progress/tools/stub-verdicts/`，所以仓根在**上四级**。
REPO = Path(__file__).resolve().parents[4]
#: 裸跑（`uv run python …`）**不经** pytest 的 `pythonpath = ["src"]`，所以两条都要自己接上：
#: `src` 里是 `kb`，`tests` 里是 `roster_support`（它自己再 import `factories`）。少任何一枚，
#: 本件在 import 期就退 2——而「量具坏了」与「后端改了形状」在只读摘要行时最容易混，
#: 所以那两档分成两句不同的话打印。
for _probe_path in (REPO / "src", REPO / "tests"):
    sys.path.insert(0, str(_probe_path))

#: 每格：`(说明, 方法, 路径含查询串, 体原文（None = 不带体）, 期望状态, 期望 problems 的 field 按序)`。
#: 字段序**来自后端签名的声明序**，替身那一侧的表自称与它一致——这正是本件要读的东西。
CASES: tuple[tuple[str, str, str, str | None, int, tuple[str, ...]], ...] = (
    # ---------------- 查询串与路径：一次报全部 ----------------
    # 两枚整数坐标同时坏，交回的是两条而不是一条（早退写法只会交出第一条）。
    ("audit 两枚整数同时越界", "GET", "/v1/audit?page_size=0&before_id=-3", None,
     422, ("query.page_size", "query.before_id")),
    ("audit 空串与非法整数同时坏", "GET", "/v1/audit?page_size=&before_id=abc&actor_id=", None,
     422, ("query.page_size", "query.before_id", "query.actor_id")),
    # **一格已知不同形**（见模块头）：签名里串与整数交替声明，所以后端交 `[action, actor_id]`，
    # 而替身按「整数一族先、串一族后」交 `[actor_id, action]`。字段集相同、次序不同。
    ("audit 一串一整数同时坏（替身不同形）", "GET", "/v1/audit?actor_id=0&action=", None,
     422, ("query.action", "query.actor_id")),
    # 路径坐标排在查询坐标之前：后端签名里 `request_id` 就是第一枚参数。
    ("轨迹 空白路径坐标 + 越界页大小", "GET", "/v1/audit/requests/%20?page_size=0", None,
     422, ("path.request_id", "query.page_size")),
    # **路径坐标那一族替身根本不判**：替身用 `(\d+)` 认路径，非数字那一段连 handler 都进不去，
    # 于是交回 `null`（放行到真 fetch）而真服务端 422 `path.kb_id`。这一格是
    # `tests/test_frontend_stub_verdicts.py` 里那张「路径坐标登记表」的**实测对照**——登记而不是修。
    ("路径坐标非数字", "GET", "/v1/knowledge-bases/abc", None, 422, ("path.kb_id",)),
    # 坐标先判、存在性后判：坏坐标 + 查无此条是 422 而不是 404（否则端点成了存在性预言机）。
    ("不存在的会话带坏坐标", "GET", "/v1/qa-sessions/999999/messages?page_size=0", None,
     422, ("query.page_size",)),
    ("知识库列表两枚越界", "GET", "/v1/knowledge-bases?page_size=0&after_id=-2", None,
     422, ("query.page_size", "query.after_id")),
    ("文档列表整数三枚各坏一种", "GET", "/v1/documents?page_size=0&before_id=&kb_id=abc", None,
     422, ("query.page_size", "query.before_id", "query.kb_id")),
    ("名册用户页大小非整数", "GET", "/v1/users?page_size=abc", None, 422, ("query.page_size",)),
    ("名册部门游标为零", "GET", "/v1/departments?after_id=0", None, 422, ("query.after_id",)),
    ("问答历史游标为空串", "GET", "/v1/qa-sessions?before_id=", None, 422, ("query.before_id",)),
    ("消息序号下界是 0 而非 1", "GET", "/v1/qa-sessions/1/messages?after_ordinal=-1", None,
     422, ("query.after_ordinal",)),
    # ---------------- 体：逐格交回、按签名序、非对象体也算 ----------------
    # 建库：`{}` 只缺那一枚无默认值的格，而**非对象体**连有默认值的两格一起算 missing。
    ("建库 空对象", "POST", "/v1/knowledge-bases", "{}", 422, ("body.name",)),
    ("建库 体是整数（替身读成空对象，同三条）", "POST", "/v1/knowledge-bases", "7", 422,
     ("body.name", "body.slug", "body.description")),
    ("建库 三格类型全歪", "POST", "/v1/knowledge-bases",
     '{"name":7,"slug":7,"description":7}', 422,
     ("body.name", "body.slug", "body.description")),
    ("建库 名超长 + 描述超长", "POST", "/v1/knowledge-bases",
     f'{{"name":"{"n" * 201}","description":"{"d" * 1001}"}}', 422,
     ("body.name", "body.description")),
    ("建库 标识不合规（服务层那一档不带 problems）", "POST", "/v1/knowledge-bases",
     '{"name":"探针库","slug":"Bad Slug"}', 422, ()),
    ("建库 名全空白（同上，另一枚服务层档）", "POST", "/v1/knowledge-bases",
     '{"name":"   "}', 422, ()),
    # 改库：三格全必填，所以 `{}` 就交三条；`status` 是枚举，档外值与「非串」同一条。
    ("改库 空对象", "PUT", "/v1/knowledge-bases/1", "{}", 422,
     ("body.name", "body.description", "body.status")),
    ("改库 名超长 + 状态未知", "PUT", "/v1/knowledge-bases/1",
     f'{{"name":"{"n" * 201}","description":null,"status":"nope"}}', 422,
     ("body.name", "body.status")),
    ("改库 体是数组", "PUT", "/v1/knowledge-bases/1", '["a"]', 422,
     ("body.name", "body.description", "body.status")),
    # 授权写端：**体校验排在存在性之前**——库里的文档 id 只有 1 枚而它不存在，仍交 422 不交 404。
    ("授权 空对象（且文档不存在）", "POST", "/v1/documents/1/acl", "{}", 422,
     ("body.principal_type", "body.principal_id", "body.reason")),
    ("授权 三格全歪", "POST", "/v1/documents/1/acl",
     '{"principal_type":"nope","principal_id":null,"reason":7}', 422,
     ("body.principal_type", "body.principal_id", "body.reason")),
    ("授权 只有 reason 坏", "POST", "/v1/documents/1/acl",
     '{"principal_type":"user","principal_id":1,"reason":7}', 422, ("body.reason",)),
    # 下面四格是 2026-12-24 补替身 `reason` / `principal_id` 判据时一并量的：`reason` **不是可空格**
    # （替身前一行写的是 `allowNull: true`，方向是演宽），且只有下界 1 与上界 255；`principal_id`
    # 是 `Body(gt=0, strict=True)`，所以 0、负数、布尔、数字串四档都拒。
    ("授权 reason 为 null", "POST", "/v1/documents/1/acl",
     '{"principal_type":"user","principal_id":1,"reason":null}', 422, ("body.reason",)),
    ("授权 reason 空串", "POST", "/v1/documents/1/acl",
     '{"principal_type":"user","principal_id":1,"reason":""}', 422, ("body.reason",)),
    ("授权 reason 256 字（255 字则过形状、倒在 404）", "POST", "/v1/documents/1/acl",
     '{"principal_type":"user","principal_id":1,"reason":"' + "理" * 256 + '"}', 422, ("body.reason",)),
    ("授权 principal_id 为零", "POST", "/v1/documents/1/acl",
     '{"principal_type":"user","principal_id":0,"reason":"探针"}', 422, ("body.principal_id",)),
    ("授权 principal_id 是布尔（strict 档）", "POST", "/v1/documents/1/acl",
     '{"principal_type":"user","principal_id":true,"reason":"探针"}', 422, ("body.principal_id",)),
    # 登录：三枚空串各交一条（不是并成一句「表单无效」），替身的键表按这个序显示。
    ("登录 三格全空串", "POST", "/v1/auth/login",
     '{"tenant":"","username":"","password":""}', 422,
     ("body.tenant", "body.username", "body.password")),
    ("登录 空对象", "POST", "/v1/auth/login", "{}", 422,
     ("body.tenant", "body.username", "body.password")),
    ("登录 类型歪（租户缺席、用户名空串、口令非串）", "POST", "/v1/auth/login",
     '{"tenant_id":0,"username":"","password":1}', 422,
     ("body.tenant", "body.username", "body.password")),
    # 流式：四格里只有 `question` 无默认值，所以 `{}` 交一条而 `null` 体交四条。
    ("流式 空对象", "POST", "/v1/chat/stream", "{}", 422, ("body.question",)),
    ("流式 体是 null", "POST", "/v1/chat/stream", "null", 422,
     ("body.question", "body.session_id", "body.kb_ids", "body.mode")),
    ("流式 对象但 question 与 mode 为 null", "POST", "/v1/chat/stream",
     '{"question":null,"session_id":null,"kb_ids":null,"mode":null}', 422,
     ("body.question", "body.mode")),
    ("流式 kb_ids 元素级 loc 是父名接下标", "POST", "/v1/chat/stream",
     '{"question":"探针","kb_ids":[1,"x",true],"mode":"fixed"}', 422,
     ("body.kb_ids.1", "body.kb_ids.2")),
    ("流式 kb_ids 非数组", "POST", "/v1/chat/stream",
     '{"question":"探针","kb_ids":5,"mode":"fixed"}', 422, ("body.kb_ids",)),
    # 坏 JSON 的 loc 是**字符偏移**而不是字段名（替身那一侧只对齐前缀，见模块头）。
    ("流式 坏 JSON（期望是后端实测偏移）", "POST", "/v1/chat/stream",
     '{"question": "x" , ,}', 422, ("body.19",)),
    # **本仓唯一一枚交裸 `body` 的端点**：恰好一枚体字段且未嵌入，FastAPI 把 loc 写成 `("body",)`。
    # 替身对这条路零覆盖，所以这一行读的是「例外只在这一格」这件事本身。
    ("改主部门 体是对象（裸 body 那一档）", "PUT", "/v1/users/3/departments", "{}", 422, ("body",)),
    # ---------------- 该被接受的形状（方向相反，缺了就分不清演严与演宽） ----------------
    ("页大小恰好等于上界", "GET", "/v1/audit?page_size=500", None, 200, ()),
    ("越上界一枚就拒", "GET", "/v1/audit?page_size=501", None, 422, ("query.page_size",)),
    ("带小数点的整数串", "GET", "/v1/audit?page_size=20.0", None, 200, ()),
    ("下划线分隔的整数串", "GET", "/v1/audit?page_size=20_0", None, 200, ()),
    ("布尔串不当整数", "GET", "/v1/audit?page_size=true", None, 422, ("query.page_size",)),
    ("游标取满 BIGINT 上界", "GET", "/v1/audit?before_id=9223372036854775807", None, 200, ()),
    ("游标越 BIGINT 上界", "GET", "/v1/audit?before_id=9223372036854775808", None,
     422, ("query.before_id",)),
    ("省略就是不过滤", "GET", "/v1/audit", None, 200, ()),
    ("流式 question 只有空白（后端今天也不挡）", "POST", "/v1/chat/stream",
     '{"question":"   ","session_id":null,"kb_ids":null,"mode":"fixed"}', 200, ()),
)


def _build() -> tuple[Any, dict[str, str]]:
    """真 app + 名册种子 + `trusted_headers` 的超管身份。建不起来一律退 2。"""
    try:
        from sqlalchemy import create_engine
        from starlette.testclient import TestClient

        import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
        import roster_support as rs
        from kb.core.config import Settings
        from kb.core.db_sync import build_session_factory
        from kb.db.base import Base
        from kb.main import create_app
    except Exception as error:  # noqa: BLE001  # 量具的导入面坏了就是坏，别分类
        print(f"退 2：依赖导入失败——{type(error).__name__}: {error}")
        raise SystemExit(2) from error

    tmp = tempfile.mkdtemp(prefix="kb-backend-shapes-")
    engine = create_engine(f"sqlite:///{Path(tmp) / 'shapes.db'}")
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    world = rs.seed_world(factory)
    # 存储凭据那两枚是**量具的前提**而不是被测物：少它们 `/v1/documents` 一系会先撞
    # `Settings` 的长度判定并交回不带 `meta` 的 422，于是「field 顺序」这一族全读不出来。
    app = create_app(
        Settings(
            _env_file=None,
            identity_source="trusted_headers",
            s3_access_key="probe-access",
            s3_secret_key="probe-secret",
        ),
        session_factory=factory,
    )
    client = TestClient(app, raise_server_exceptions=False)
    headers = {
        "x-tenant-id": str(world.tenant_id),
        "x-user-id": str(world.super_id),
    }
    return client, headers


def _problems(body: dict[str, Any]) -> list[tuple[str, str]]:
    meta = body.get("meta") or {}
    return [(str(item.get("field")), str(item.get("reason"))) for item in meta.get("problems") or []]


def main() -> int:
    client, headers = _build()
    rows: list[tuple[str, int, tuple[str, ...], int, tuple[str, ...]]] = []
    broken = 0
    for label, method, url, payload, want_status, want_fields in CASES:
        request_headers = dict(headers)
        kwargs: dict[str, Any] = {"headers": request_headers}
        if payload is None:
            if method != "GET":
                print(f"退 2：非 GET 的格子必须给体——[{label}]")
                return 2
        else:
            kwargs["content"] = payload
            request_headers["content-type"] = "application/json"
        response = client.request(method, url, **kwargs)
        status = int(response.status_code)
        if status == 404 and payload is not None:
            # 带体的格子撞 404 = 这条路不在后端路由树上了（本件点名的路径写歪或已被移走），
            # 期望那一格无从判起。**404 在 GET 那一族是合法读数**（不存在的会话仍要先过坐标判定），
            # 所以这一支只挡带体的格子——不然量具会把自己的前提当成结论。
            broken += 1
            print(f"**量具坏** {label} ⇒ 404（这条路不在后端路由树上了，期望那格无从判起）")
            continue
        if status not in (200, 422):
            # 401/403/500 都说明本件的**前提**坏了（身份接缝、放行集、或后端在抛我方 bug），
            # 而不是「判定形状变了」。
            broken += 1
            print(f"**量具坏** {label} ⇒ {status}（本件只认 200/422 两档，其余是前提坏了）")
            continue
        fields = tuple(field for field, _ in _problems(response.json())) if status == 422 else ()
        rows.append((label, status, fields, want_status, want_fields))

    print(f"读到 {len(rows)} 格（{len(CASES)} 格在册），量具坏 {broken} 格")
    for label, status, fields, want_status, want_fields in rows:
        same = status == want_status and fields == want_fields
        print(
            f"{'一致' if same else '**不符**'} {label} ⇒ {status} [{', '.join(fields)}]"
            + ("" if same else f"  期望 {want_status} [{', '.join(want_fields)}]")
        )
    if broken:
        return 2
    drifted = sum(1 for r in rows if r[1] != r[3] or r[2] != r[4])
    print(f"{len(rows)} 格，其中与期望不符 {drifted} 格")
    return 1 if drifted else 0


if __name__ == "__main__":
    raise SystemExit(main())
