r"""前端替身**抄的那一份判定形状**与后端声明逐端点对拍（P8 第三轮 格 50）。

`tests/test_frontend_stub_limits.py`（格 46）钉的是「抄来的**数字**等于后端」，它自己登记了两格
抓不到的东西：**「谁用哪个区间」漂了**（表里漏一枚坐标、给错端点、把 `ge=0` 抄成 1）与
**「少一道判定」**（替身压根没判那一格）。这两族的共同点是**没有数字可拍**——它们坏在成员关系上，
不坏在数值上。本格把这两族立成闸：真值取 `create_app().openapi()`，替身那一侧读
`frontend/src/dev/` 的源码文本。七条判据：

1. **查询坐标表 ↔ `paths[].parameters[]`**：表名序列等于后端整数 query 参数的**声明序**
   （序是承重的：一次坏两枚时真服务端按声明序全部交回），且逐枚拍 `min` / `max` / `fallback`。
2. **表的三向成员**：`queryParams.ts` 里导出的 `*_PARAMS` ↔ 本闸登记表 ↔ `dev/*.ts` 里
   `readInts(...)` 实际用到的那张表，三个方向都红；另拍每支调用点所在文件里有该端点的**路径锚**。
3. **路由覆盖名单**：后端带整数 query 参数的路由集合 == 已覆盖与未覆盖两名单之并，三向。后端新加
   一枚整数参数而无人接 → 红（那正是「少一道判定」长出来的形状）。
4. **路径坐标登记表**：后端带整数 path 参数的 (方法, 路径, 参数名) 全集逐枚点名，并标出替身
   那支 handler 的锚。**这一族替身结构性不判**（handler 按 `(\d+)` 认路径，非数字那段连
   handler 都进不去，于是交 `null` 放行到真 fetch，而后端 422 `path.kb_id`）——登记而不是修，
   实测对照在 `docs/progress/tools/stub-verdicts/backend_shapes.py` 的「路径坐标非数字」那格。
5. **`problemEntry` 的第一实参**必须带 loc 前缀（`query.` / `path.` / `body`），模板形只许
   名单里那几种；不带字面量的调用点（`problemEntry(field, …)`）只许出现在名单点名的那一处。
   这条拍的是「**字段名对不对得上后端按键**」，而 `field` 是**被按键查的**不是被读的：
   名字差一枚前缀，页面那段提示在生产上永远不出现而 DEV 全绿（2026-12-24 量到两枚死键表）。
6. **界面的两种键表**：提到 `problems` 的 `.vue` 逐枚点名；**字面键表**里每一枚引号键必须是 loc
   全名且属于该端点**真能交回**的那几枚 loc（后端改了字段名 → 死键 → 红），**分组累加器**
   （`t[problem.field] = bucket`，没有字面键）另拍一条：它的读侧那枚表达式必须带 loc 前缀。
   两族分开登记是因为**它们抄的东西不同**——键表抄的是字段名（会漂），累加器抄的是读写口径。
7. **体字段表 ↔ `components.schemas`**：每个 `bodyShape(` 调用点按 (方法, 路径) 对拍字段**序**、
   `required` ⇔ 无 `hasDefault`、`minLength`/`maxLength`、可空 ⇔ `anyOf` 含 `null`、枚举值集
   （经 `$ref` 解析）；流式那一族另拍 `empty` / `scalar` 两张表与 multipart 那一支的字面集合。

**真值源为什么是 openapi 而不是 `src/` 的模块属性**（格 46 那枚闸读的是后者）：这一格要拍的东西
恰好在投影上而不在符号上——「哪枚端点有哪几枚参数」「体里哪几格必填」「这一枚可不可空」都是
`Annotated[..., Query(...)]` / `Body(...)` 的投影，从模块对象读要自己重推一遍 pydantic 的规则。
openapi 是**同一些声明**的另一个视图，且 0.05s 建得出（无需库、无需凭据）。代价也点名：它是
**投影**，所以读不出 pydantic 的 `strict`（`principal_id` 拒布尔与数字串那一档在 JSON Schema 里
无痕）与 `pattern` 的服务层那半边——那两档由两份手工量具跑真请求覆盖。

**读 openapi 会踩的三枚坑，都在本闸里被显式处理**（写歪任何一枚都会静默少拍一半）：

1. **游标的下界是 `exclusiveMinimum: 0` 而不是 `minimum: 1`**——后端写的是 `Query(gt=0)`。
   只读 `minimum` 会把七张表的下界全读成「没有下界」。
2. **int64 上界在 `components.schemas` 里序列化成浮点** `9.223372036854776e+18`，即
   `BIGINT_SIGNED_MAX + 1`；`parameters[]` 那一侧是精确整数。所以**体那一族不拍上界**
   （拍就等于把「比后端严一格」写成断言），下界仍拍。
3. **可选标量是 `anyOf[{…}, {type: null}]`**，直接 `schema["type"] == "integer"` 会把每一枚
   可空参数与可空体字段都筛掉——恰好是这七张表里游标与 `description` 那一族。

刻意不做与射程边界（登记而不是修）：

- **本闸不执行替身**。它读源码文本 + openapi，证的是「抄下来的形状等于后端声明」，
  不证「那些分支真能被走到」「一次坏两枚时真交回两条」。后半边住在两份**手工档**里成对跑：
  `docs/progress/tools/stub-verdicts/backend_shapes.py`（后端那一头，挂真 `create_app()`）与
  `stub_verdicts.mjs`（替身那一头，真调 `devSeam.respond(...)`）。两枚都不在 `make test` 也不在
  CI（本轮未接 vitest），坏了不会有人被通知——这是**没有常载体闸**那一格的收窄，不是消除。
- **`reason` 那一格本闸一格都不拍**：两侧的理由不同族（替身查询档是自造短码、体档是手抄的
  pydantic 整句），而页面不许按它分支。拍它等于给一条刻意不同形的口径立闸。
- ** `/v1/ops/metrics` 的 `window_hours` 零覆盖**（判据三点名）：替身没有那支 handler，
  页面也没有那一面；补齐与 `dev/` 的其余零覆盖名单一起在册，见
  `docs/handoff/2026-12-22-在册未收口项.md`「替身与后端的判定形状差」一节。
- **名册写端与 `PUT /v1/users/{user_id}/departments` 的体零覆盖**（判据七的未覆盖名单）：
  后者是本仓**唯一**交回裸 `body`（不带第二段）的端点，那一档的形状由 `backend_shapes.py` 拍。
- 登录那一格的 `tenant` 判定排最后（判据七只拍形状）：**替身不看租户是谁**，那一格在册的演宽
  要先把租户装进替身世界，属「身份世界」而不是「判定形状」。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import pytest

from stub_verdict_shape import _of_kind, _problems
from stub_verdict_support import (
    _DEV_FILE_FLOOR,
    _INT64_CEILING,
    _QUERY_TABLES,
    _body_schema,
    _dev_sources,
    _field_schema,
    _path_ints,
    _query_ints,
    _query_tables,
    _spec,
    _view_sources,
)


def test_the_query_coordinate_tables_match_the_backend_declarations() -> None:
    """判据一：七张表的成员、序、下界、上界、缺省档逐枚对拍 openapi。"""
    assert _of_kind("query") == []


def test_the_coordinate_table_roster_is_three_way() -> None:
    """判据二：表名 ↔ 登记表 ↔ 调用点三向，且调用点的路径锚在盘上。"""
    assert _of_kind("roster") == []


def test_every_route_with_an_integer_query_param_is_claimed() -> None:
    """判据三：后端有整数坐标而替身无人认领 → 红；认领了而后端改了 → 也红。"""
    assert _of_kind("coverage") == []


def test_the_integer_path_coordinates_are_registered() -> None:
    """判据四：整数路径坐标全集 + 替身那支 handler 的锚。"""
    assert _of_kind("path") == []


def test_every_problem_field_carries_a_loc_prefix() -> None:
    """判据五：`problemEntry` 的 field 只许 `query.` / `path.` / `body` 三档与名单里的模板。"""
    assert _of_kind("loc") == []


def test_the_problem_key_tables_use_the_names_the_backend_returns() -> None:
    """判据六：界面的键表按 loc 全名建键，且每一枚键真在该端点能交回的集合里。"""
    assert _of_kind("view") == []


def test_the_body_shape_tables_match_the_openapi_schemas() -> None:
    """判据七：体字段表 ↔ `components.schemas`（序、必填、可空、长度、枚举）+ 未覆盖名单三向。"""
    assert _of_kind("body") == []


def test_the_gate_actually_reads_both_sides() -> None:
    """下限与自照：读到东西、且 openapi 那一侧确实在说话（否则上面七条全是空拍）。"""
    assert len(_query_tables(_dev_sources())) >= len(_QUERY_TABLES)
    assert len(_path_ints(_spec())) >= 12
    assert len(_dev_sources()) >= _DEV_FILE_FLOOR
    assert _of_kind("scan") == []


# --------------------------------------------------------------------------
# 牙齿：每一条判据都要能红，否则它是装饰
# --------------------------------------------------------------------------


def _mutated(dev: Mapping[str, str], rel: str, old: str, new: str) -> dict[str, str]:
    source = dict(dev)
    if old not in source[rel]:
        pytest.fail(f"变异用例的锚点不在 {rel} 里：{old}（用例写歪了，不是判据坏了）")
    source[rel] = source[rel].replace(old, new, 1)
    return source


def test_a_lower_bound_written_as_one_where_the_backend_says_zero_is_caught() -> None:
    """判据一的牙齿：把 `after_ordinal` 的下界从 0 改成 1（替身一度就是这么写的）→ 红。"""
    dev = _mutated(
        _dev_sources(),
        "dev/queryParams.ts",
        "{ name: 'after_ordinal', min: 0",
        "{ name: 'after_ordinal', min: 1",
    )
    assert [row for kind, row in _problems(front=dev) if kind == "query"]


def test_a_missing_query_coordinate_is_caught() -> None:
    """判据一的牙齿：从文档那张表里摘掉后端有的 `kb_id` → 红（这就是「少一道判定」）。"""
    dev = _mutated(
        _dev_sources(),
        "dev/queryParams.ts",
        "  { name: 'kb_id', min: 1, reason: 'not_a_positive_integer' },\n",
        "",
    )
    assert [row for kind, row in _problems(front=dev) if kind == "query"]


def test_a_new_coordinate_table_without_a_registry_row_is_caught() -> None:
    """判据二的牙齿：新写一张表而不登记 → 红；同时它没有调用点，另一发也红。"""
    text = (
        _dev_sources()["dev/queryParams.ts"]
        + "\nexport const NEW_LIST_PARAMS: readonly IntSpec[] = ["
        + "\n  { name: 'page_size', min: 1, max: 100, fallback: 20, reason: 'out_of_range' },"
        + "\n];\n"
    )
    dev = {**_dev_sources(), "dev/queryParams.ts": text}
    assert [row for kind, row in _problems(front=dev) if kind == "roster"]


def test_a_renamed_coordinate_table_is_caught_not_forgotten() -> None:
    """判据二的牙齿：把登记表点名的那张表改名 → 红在**表名三向**那一族。

    预期红位置点名：它**不**红在判据一——表整个不见了就没有坐标可对拍，那种形状只会由
    「表还在而成员变了」长出来（下面两发分别钉这两档）。红在 roster 那一族即成立。
    """
    dev = _mutated(
        _dev_sources(),
        "dev/queryParams.ts",
        "export const AUDIT_LIST_PARAMS",
        "export const AUDIT_PAGE_PARAMS",
    )
    rows = [row for kind, row in _problems(front=dev) if kind == "roster"]
    assert rows and any("AUDIT_LIST_PARAMS" in row for row in rows)


def test_a_new_coordinate_on_a_covered_route_is_caught_by_the_table() -> None:
    """后端在**已有表**那枚端点上多加一枚整数坐标 → 红在判据一（表的成员与序）。"""
    spec = json.loads(json.dumps(_spec()))
    _add_int_query(spec, "/v1/qa-sessions", "owner_id")
    rows = [row for kind, row in _problems(spec=spec) if kind == "query"]
    assert rows and any("owner_id" in row for row in rows)


def test_a_new_coordinate_on_an_unclaimed_route_is_caught_by_coverage() -> None:
    """判据三的牙齿：后端在一枚**替身没有坐标表**的端点上加整数坐标 → 红在覆盖名单。

    这两发分开写是因为判据三的射程是「路由」而不是「参数」：参数级由判据一接管。合成一发
    断言会把这一层分工藏起来——而下一个人改判据三时最需要知道的就是这件事。
    """
    spec = json.loads(json.dumps(_spec()))
    _add_int_query(spec, "/v1/documents/{document_id}/acl", "grant_id")
    assert [row for kind, row in _problems(spec=spec) if kind == "coverage"]


def _add_int_query(spec: dict[str, Any], path: str, name: str) -> None:
    """给 openapi 投影（本进程内的副本）添一枚整数 query 参数，模拟后端加了道判定。"""
    spec["paths"][path]["get"]["parameters"].append(
        {
            "name": name,
            "in": "query",
            "required": False,
            "schema": {"type": "integer", "exclusiveMinimum": 0},
        }
    )


def test_a_path_coordinate_the_backend_stopped_declaring_is_caught() -> None:
    """判据四的牙齿：后端把某枚路径坐标改成串 → 登记表那行要红，不许静默空拍。"""
    spec = json.loads(json.dumps(_spec()))
    for param in spec["paths"]["/v1/jobs/{job_id}"]["get"]["parameters"]:
        param["schema"] = {"type": "string"}
    assert [row for kind, row in _problems(spec=spec) if kind == "path"]


def test_a_bare_field_name_at_a_problem_entry_is_caught() -> None:
    """判据五的牙齿：把 `path.request_id` 写成裸名（2026-12-24 那两枚死键表的前身）→ 红。"""
    dev = _mutated(
        _dev_sources(),
        "dev/auditResponses.ts",
        "problemEntry('path.request_id'",
        "problemEntry('request_id'",
    )
    assert [row for kind, row in _problems(front=dev) if kind == "loc"]


def test_a_ui_key_written_as_a_bare_name_is_caught() -> None:
    """判据六的牙齿：`KbForm` 的键表退回裸名 → 红。这一枚就是本格抓到的原始缺陷。"""
    dev = _view_sources()
    rel = "features/kb/KbForm.vue"
    views = {**dev, rel: dev[rel].replace("'body.name': 'name'", "'name': 'name'", 1)}
    assert [row for kind, row in _problems(views=views) if kind == "view"]


def test_a_ui_key_for_a_field_the_backend_no_longer_returns_is_caught() -> None:
    """判据六的牙齿（方向相反）：后端改名而键表没跟 → 那枚键成了死键 → 红。

    两枚端点一起改：`KbForm` 的键表吃的是**建档与改写的并集**（登记表那条理由），所以只改一枚
    时另一枚仍供给 `body.name`，那**不是**漏拍而是这条射程应有的行为——先跑「只改一枚」那一发
    确认它绿，才证明「两枚一起改才红」这一发数的是并集。
    """
    spec = json.loads(json.dumps(_spec()))
    single = json.loads(json.dumps(spec))
    _rename_body_prop(single, "POST", "/v1/knowledge-bases", "name", "title")
    assert [row for kind, row in _problems(spec=single) if kind == "view"] == []
    _rename_body_prop(spec, "POST", "/v1/knowledge-bases", "name", "title")
    _rename_body_prop(spec, "PUT", "/v1/knowledge-bases/{kb_id}", "name", "title")
    rows = [row for kind, row in _problems(spec=spec) if kind == "view"]
    assert rows and any("body.name" in row for row in rows)


def _rename_body_prop(spec: dict[str, Any], method: str, path: str, old: str, new: str) -> None:
    """把一枚端点体里的字段改名（经 `$ref` 落到 components 上，**不硬钉生成出来的模型名**）。"""
    schema = _body_schema(spec, method, path)
    ref = spec["paths"][path][method.lower()]["requestBody"]["content"]["application/json"][
        "schema"
    ]["$ref"]
    props = spec["components"]["schemas"][ref.rsplit("/", 1)[-1]]["properties"]
    assert old in tuple(schema["properties"]), f"{method} {path} 的体里没有 `{old}`——用例的锚写歪了"
    props[new] = props.pop(old)


def test_dropping_a_declared_body_field_is_caught() -> None:
    """判据七的牙齿：把 `reason` 从授权那张表里摘掉（格 50 之前的形状）→ 红。"""
    dev = _mutated(
        _dev_sources(),
        "dev/fixtures.ts",
        "    ['reason', { kind: 'string', min: 1, max: GRANT_REASON_MAX }],\n",
        "",
    )
    assert [row for kind, row in _problems(front=dev) if kind == "body"]


def test_an_allow_null_written_where_the_backend_rejects_null_is_caught() -> None:
    """判据七的牙齿：给 `reason` 加 `allowNull`（第一版就这么错过）→ 演宽 → 红。"""
    dev = _mutated(
        _dev_sources(),
        "dev/fixtures.ts",
        "['reason', { kind: 'string', min: 1,",
        "['reason', { kind: 'string', allowNull: true, min: 1,",
    )
    assert [row for kind, row in _problems(front=dev) if kind == "body"]


def test_a_default_the_backend_does_not_declare_is_caught() -> None:
    """判据七的牙齿：给建库的 `name` 写 hasDefault（后端那格必填）→ 红。"""
    dev = _mutated(
        _dev_sources(),
        "dev/fixtures.ts",
        "['name', { kind: 'string', min: 1, max: KB_NAME_MAX }],\n    // 后两格",
        "['name', { kind: 'string', hasDefault: true, min: 1, max: KB_NAME_MAX }],\n    // 后两格",
    )
    assert [row for kind, row in _problems(front=dev) if kind == "body"]


def test_an_enum_list_that_diverged_from_the_backend_is_caught() -> None:
    """判据七的牙齿：替身按一枚与后端分家的枚举名单判 → 红。"""
    dev = _mutated(
        _dev_sources(),
        "dev/fixtures.ts",
        "['status', { kind: 'enum', values: KB_STATUSES }]",
        "['status', { kind: 'enum', values: PRINCIPAL_TYPES }]",
    )
    assert [row for kind, row in _problems(front=dev) if kind == "body"]


def test_a_constant_the_reader_cannot_resolve_is_an_error_not_a_skip() -> None:
    """读不出形状一律红：把上界改成 dev/ 里不存在的符号，七条判据不许静默通过。"""
    dev = _mutated(
        _dev_sources(),
        "dev/queryParams.ts",
        "max: DOCUMENTS_PAGE_SIZE_MAX",
        "max: DOCUMENTS_PAGE_SIZE_CAP",
    )
    kinds = [kind for kind, _ in _problems(front=dev) if kind == "scan"]
    assert kinds


def test_the_openapi_reader_sees_the_three_traps_it_claims() -> None:
    """判据自身的自洽性（规矩 24 那条 RED 档教训）：三枚坑必须**当场**被这套读法处理掉。

    预期红位置：这一发如果红，坏的是 `_unwrap` / `_bounds` / `_query_ints`，不是替身。
    """
    spec = _spec()
    cursor = next(
        row
        for row in _query_ints(spec["paths"]["/v1/knowledge-bases"]["get"])
        if row[0] == "after_id"
    )
    assert cursor[1] == 1, "游标的下界要从 exclusiveMinimum 换算出来"
    assert cursor[2] == _INT64_CEILING
    assert cursor[3] is None, "游标没有默认值——缺席就是不过滤"
    kb_schema = _body_schema(spec, "POST", "/v1/knowledge-bases")
    description = _field_schema(spec, kb_schema["properties"]["description"])
    assert description["nullable"] is True, "可选标量藏在 anyOf 里，直接读 type 会筛掉它"
    grant = _body_schema(spec, "POST", "/v1/documents/{document_id}/acl")
    principal_id = _field_schema(spec, grant["properties"]["principal_id"])
    assert principal_id["low"] == 1 and principal_id["type"] == "integer"
