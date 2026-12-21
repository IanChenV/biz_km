r"""`POST /v1/chat/stream` 的 **agent 档**：`mode` 字段、唯一分派点、两条链的三处差异。

**证明范围**：SQLite 文件库 + `SearchStub` + `StubEmbedder` + `AgenticChatStub`（决策与生成两半都是
替身）。所以这一族证的是**接线**而不是「agent 答得好」——图内部的五道闸、审计形状、收缩与预算
住在 `tests/test_agent_*.py` 与 `tests/test_mainline_lite.py` 的第五段，真上游那一档属
`tests/test_api_agent_server.py`（**本轮不存在**，见文末「未验」）。

**为什么另起一个文件而不是往 `test_api_chat.py` 里加**：那一族证的是「哪些请求进得来、失败在哪一侧
说话、两行什么时候在账上」，与档位无关；把 agent 档塞进去会让「改 agent 接线」红在一堆固定管线的
用例上。共享的是**现场**而不是断言——`build_world(..., chat_factory=…)` 那一格是本文件唯一的借用，
代价登记在对面模块 docstring 里（改夹具会同时红在两族）。

三处差异是**既有实现的事实**，本文件把它们从注释升成断言（`api/chat.py` 模块 docstring 第五节点名
要求由这里钉）：

1. **不发流式 delta**：图里的 `complete()` 拿不到 `on_delta`，帧序是 `meta → done`。
2. **不消费会话历史**：`AgentRunner.run` 只吃问句，`AgentNodes` 的字段表里没有 `history` 这一格。
3. **审计行随答案同批提交**：`record_tool_traces` 只 flush，所以答案行 INSERT 失败时
   `audit_log` 一起回滚——这是取舍（孤儿行会让合规查询说假话），不是遗漏。

以及本格新增的一条口径：**分派按 `mode` 而不按 `turn.agent` 在不在**。按后者写，一次装配错误
（说 agent 而没带零件）会静默退化成「固定管线答了一遍」，症状是一条**看起来像读数**的假读数。
那条断言要手工构造一个 `_Turn`，而它有十五枚必填格——所以走「记录真件 + `dataclasses.replace`
派生矛盾态」，不手搓。
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import json
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, get_args

import pytest
from sqlalchemy import event, func, select

import kb.api.chat as chat_api
from kb.api.chat import CHAT_MODE_AGENT, CHAT_MODE_FIXED, ChatMode, _AgentTurn, _Turn
from kb.db.models.audit import AuditLog
from kb.llm.policy import model_chain
from kb.llm.wiring import default_profile_from_settings
from kb.services.agent.graph import AgentRunner
from kb.services.agent.ledger import AUDIT_ACTION, AUDIT_TARGET_TYPE
from kb.services.agent.nodes import AgentNodes
from kb.services.agent.tools.mock import MOCK_SEEDED_MONTH
from kb.services.generation.outcome import PRODUCED_COLUMNS, GenerationCode
from stubs import AgenticChatStub, assistant_with_calls
from test_api_chat import (
    ANSWER,
    QUESTION,
    URL,
    World,
    build_world,
    frame_of,
    frames_of,
    names,
)

#: 端点体里唯一那一枚 `mode` 常量。`CHAT_MODE_FIXED` 是**默认值**，所以它同时是「不传 mode」那一档
#: 的判据——两件事一个字面量，改一处两处一起变，这正是本文件不重抄它的原因。
_DECLARED_MODES: frozenset[str] = frozenset({CHAT_MODE_FIXED, CHAT_MODE_AGENT})

#: 未知异常对外的那一句话。与 `test_api_chat.py` 同源同值而**各写一份**：它是对外契约，
#: 两个文件各断一次比共享一枚常量更能挡住「一边改了另一边没改」。
_INTERNAL_MESSAGE = "服务内部错误"

#: agent 档的决策脚本：一句里两个事实来源（标准走知识库、本月报销走业务网关），
#: 与 `tests/test_mainline_lite.py` 第五段同一形状。写成**函数**而不是模块常量：
#: `add_messages` 按 id 合并，两发请求复用同一条消息对象会互相吃掉。
_AGENT_SEARCH_QUERY = "差旅报销 发票 额度标准"
_AGENT_MONTH = MOCK_SEEDED_MONTH.as_string()


def _agent_turn() -> Any:
    return assistant_with_calls(
        [
            ("kb_search", {"query": _AGENT_SEARCH_QUERY}, "call-kb"),
            ("expense_report", {"period": _AGENT_MONTH}, "call-expense"),
        ]
    )


#: 决策脚本的默认形态：第一拍要两个工具，第二拍不再要（兜住 `evaluate` 万一回 `decide` 的支路，
#: `DecisionStub` 越界取末项，所以这一条既不多花钱也不改变 `hop_count` 的读数）。
_DEFAULT_DECISIONS: Sequence[Any] = (_agent_turn(),)


def _module_tree() -> ast.Module:
    """`src/kb/api/chat.py` 的语法树。按**运行时文件**读而不是 `ast.parse(inspect.getsource(...))`：
    后者在 `.pyc` 与源码不同步时给的是旧字节，而那正是「改完忘了跑」的形状。
    """
    source = Path(chat_api.__file__).read_text(encoding="utf-8")
    return ast.parse(source, filename=str(Path(chat_api.__file__)))


def _mode_string_counts(tree: ast.Module) -> Counter[str]:
    return Counter(
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and node.value in ("fixed", "agent")
    )


@contextmanager
def agent_world(
    tmp_path: Path,
    decisions: Sequence[Any] = _DEFAULT_DECISIONS,
    *,
    pages: Sequence[object] | None = None,
    settings_kwargs: Mapping[str, Any] | None = None,
) -> Iterator[World]:
    """把 `build_world` 的注入件换成**同时有 `stream` 与 `invoke`** 的那一枚。

    生产侧是 `app.state.chat` **一格两读**（`api/wiring.py:make_chat` 取 `stream`、
    `make_decision_client` 取 `invoke`），所以替身只能占那一格——注入两个对象反而测不到真形状。
    `decisions` 与生成剧本因此由这一格**共同**决定，两者的观测面各自独立可读
    （`world.chat.decisions` / `world.chat.chat`）。

    `settings_kwargs` 原样透传给 `build_world`：这一格不替它加任何默认值——在这层落一份默认
    就是第二份出厂默认（与 `assembly.py` 第一条口径同族，Settings 改默认后静默不跟）。
    """

    def factory(settings: Any, script: list[Any]) -> AgenticChatStub:
        profile = default_profile_from_settings(settings)
        models = model_chain(profile)
        return AgenticChatStub(list(decisions), {name: [list(script)] for name in models})

    with build_world(
        tmp_path,
        pages=pages,
        chat_factory=factory,
        settings_kwargs=settings_kwargs,
    ) as world:
        yield world


def _audit_rows(session: Any, request_id: str) -> list[AuditLog]:
    """按 `id` 排序而不是按 `created_at`：那一列只有秒精度，一次问答串行跑两个工具落在同一秒是常态，
    唯一的定序依据是 `detail["step"]`（`services/agent/ledger.py` 那条口径）。
    """
    statement = select(AuditLog).where(AuditLog.request_id == request_id).order_by(AuditLog.id)
    return list(session.scalars(statement))


# --------------------------------------------------------------------------------------
# 档位的声明面：字面量只有一处，`Literal` 与常量互相钉
# --------------------------------------------------------------------------------------


def test_the_declared_modes_are_the_type_alias_members() -> None:
    """`ChatMode` 的成员集 == 模块级两枚常量的值集。

    两侧各自都有独立写法：有人加一档只加进 `Literal` 而忘了加常量（于是端点认它、
    代码里没人能引用它），也有人只加常量（于是引用得到但请求打进来是 422）。
    这条把两种坏法一起挡掉。
    """
    assert set(get_args(ChatMode)) == set(_DECLARED_MODES)
    assert len(_DECLARED_MODES) == 2


def test_the_mode_literals_appear_exactly_twice_each_and_all_inside_their_own_declaration() -> None:
    """`"fixed"` 与 `"agent"` 在源码里各出现**恰好两次**，且每次都能归到它自己的那一处声明上。

    两次的分布是承重的：一枚在 `ChatMode = Literal["fixed", "agent"]` 里，另一枚在
    `CHAT_MODE_FIXED: ChatMode = "fixed"`（或 agent 那枚）的**带注解赋值**里。
    于是「第三处字面量」=「有人在判断分支里手写了档位串」，那正是下面那条分派断言要挡的形状。

    **别把这条读成「字面量出现一次」**——那是一句被现量否证的话（端点默认值与类型别名是两处，
    它们不共用一个对象）。计数写死是因为**漂移的方向只有变大**，而变大时它一定指向一次真的改动。
    """
    tree = _module_tree()
    assert _mode_string_counts(tree) == Counter({"fixed": 2, "agent": 2})

    alias = _assignment(tree, "ChatMode")
    assert _mode_string_counts(alias) == Counter({"fixed": 1, "agent": 1})
    for name, value in (("CHAT_MODE_FIXED", "fixed"), ("CHAT_MODE_AGENT", "agent")):
        declared = _assignment(tree, name)
        assert _mode_string_counts(declared) == Counter({value: 1}), name
        assert isinstance(declared, ast.AnnAssign), name  # 带注解，不是裸赋值


def _assignment(tree: ast.Module, name: str) -> ast.stmt:
    """模块级那一条给 `name` 赋值的语句（`Assign` 或 `AnnAssign`）。找不到即红。"""
    for node in tree.body:
        targets: Sequence[ast.expr] = (
            [node.target] if isinstance(node, ast.AnnAssign) else getattr(node, "targets", ())
        )
        if any(isinstance(target, ast.Name) and target.id == name for target in targets):
            return node
    msg = f"模块级没有给 {name} 赋值的语句"
    raise AssertionError(msg)


def test_the_dispatch_compares_against_the_named_constant_and_never_a_bare_literal() -> None:
    """`_generate` 的比较对象是 `Name`（常量）而不是 `Constant`（字面串），且函数体内零裸档位串。

    两条一起断才有牙：只断「函数体里没有字面量」会放过「写成 `turn.mode == "agent"` 之外
    的另一种字面量」，只断「比较对象是 Name」会放过「函数里别处还有一枚」。
    合起来的含义是一句话：**档位串在源码里的产点只有声明那两处**，判定处一律引用常量。
    """
    tree = _module_tree()
    dispatch = next(
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_generate"
    )
    assert _mode_string_counts(dispatch) == Counter()

    condition = next(node for node in ast.walk(dispatch) if isinstance(node, ast.If))
    compare = condition.test
    assert isinstance(compare, ast.Compare)
    left = compare.left
    assert isinstance(left, ast.Attribute) and left.attr == "mode"
    assert isinstance(left.value, ast.Name) and left.value.id == "turn"
    for comparator in compare.comparators:
        assert isinstance(comparator, ast.Name), f"分派比较的是字面量而不是常量：{comparator}"


# --------------------------------------------------------------------------------------
# 装配那一格：字段表 == 调用点的关键字集，五枚闸值各自指回 `settings.agent_*`
# --------------------------------------------------------------------------------------


def test_the_agent_parts_call_site_matches_its_fields_and_reads_the_gates_from_settings() -> None:
    """`_AgentTurn(...)` 那一发调用的关键字集 == `_AgentTurn` 的字段表，且五枚闸值都读 Settings。

    三件一起钉，因为三件的坏法各不相同：

    - **漏一枚关键字**：`_AgentTurn` 的字段表里**一枚默认值都没有**（2026-12-21 现量八枚字段，
      含 `breaker` 与 `on_trace`；那句「漏 `on_trace` 不响——它默认 `None`」把下一跳的事实
      安到了这一跳上，已剥）。所以这一跳漏任何一枚都是响的，且响两次：本发的
      `keywords == fields` 当场红，运行期是 `TypeError`。**不响的是下一跳**——
      `build_agent_nodes` 的入参表里 `breaker` 与观测五格都有默认值，那是下一发用例的射程。
    - **闸值写成字面量**：`settings.agent_*` 改成 8 而生产仍按 3 跑，替身级全绿。
    - **`decision_client` 不是 `make_decision_client(...)` 的产物**：那一格的义务是「从
      `app.state.chat` 取 `invoke`」，换掉它就换掉了「一格两读」这条被钉住的形状。
    """
    tree = _module_tree()
    call = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_AgentTurn"
    )
    fields = {field.name for field in dataclasses.fields(_AgentTurn)}
    keywords = {keyword.arg for keyword in call.keywords}
    assert not call.args, "装配件按位置传，加字段时静默错位"
    assert keywords == fields

    gates = {
        "max_tool_calls": "agent_max_tool_calls",
        "tool_result_max_chars": "agent_tool_result_max_chars",
        "facts_max_chars": "agent_facts_max_chars",
        "budget_seconds": "agent_total_budget_seconds",
        "tool_timeout_seconds": "agent_tool_timeout_seconds",
    }
    by_name = {keyword.arg: keyword.value for keyword in call.keywords}
    for field, setting in gates.items():
        node = by_name[field]
        assert isinstance(node, ast.Attribute) and node.attr == setting, field
        assert isinstance(node.value, ast.Name) and node.value.id == "settings", field

    trace = by_name["on_trace"]
    assert isinstance(trace, ast.Call) and isinstance(trace.func, ast.Name)
    assert trace.func.id == "sink_for"

    decision = by_name["decision_client"]
    assert isinstance(decision, ast.Call) and isinstance(decision.func, ast.Name)
    assert decision.func.id == "make_decision_client"


def test_the_agent_parts_reach_the_assembly_call_site_by_keyword() -> None:
    """装配件到图之间还有一跳，而那一跳的漏传**不响**——故逐枚按关键字点名钉住。

    上面那发只证「`_AgentTurn` 那一发调用里有这些值」，值到图之间还隔着
    `build_agent_nodes(...)`，它的入参表里 `breaker` 与观测五格**都有默认值**
    （`assembly.py` 口径 ③④）。于是「装配拿到了 sink 而图没拿到」是一条类型合法、
    运行期零报错的通路：2026-12-19 现量过这一格——删掉那一行 `on_trace=agent.on_trace,`
    之后本文件 **16 passed**，症状只剩「一次 agent 问答零条 `tool_call` 事件」，
    而事件那一面在替身级没有读端（规矩 10 那一族）。五枚闸值同族但**更响一点**：
    漏传会落到 `assembly` 那侧的出厂默认，`settings.agent_max_tool_calls` 改了而图不跟。

    不按数量断言（入参表会随格增删），只按名字断「这几枚的值就是装配件里那一枚」。

    `breaker` 从 2026-12-21 起在这份名单里，而它在这一格**比 `on_trace` 更响**：写成
    `breaker=CircuitBreaker(...)`（在本跳现造一枚）不是漏传而是接错，
    `isinstance(node, ast.Attribute)` 当场红——那是这一族最像合法 Python 的坏法
    （`assembly.py` 口径 3 论证过「每请求一枚永远跳不了闸」）。
    它挡不住的是「递进来的是另一枚」，那一格由 `tests/test_api_agent_breaker.py` 按行为钉。
    """
    tree = _module_tree()
    call = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "build_agent_nodes"
    )
    by_name = {keyword.arg: keyword.value for keyword in call.keywords}
    forwarded = (
        "max_tool_calls",
        "tool_result_max_chars",
        "facts_max_chars",
        "budget_seconds",
        "tool_timeout_seconds",
        "breaker",
        "on_trace",
    )
    for field in forwarded:
        node = by_name.get(field)
        assert isinstance(node, ast.Attribute), (
            f"build_agent_nodes 漏传了 {field}，或它不是从装配件取的"
        )
        assert isinstance(node.value, ast.Name) and node.value.id == "agent", field
        assert node.attr == field, f"{field} 那格接的不是装配件里同名的那一枚"


def test_the_two_retry_slots_are_filled_by_two_different_factories() -> None:
    """`retry` 与 `tool_retry` 必须来自**不同的调用式**，逐枚点名函数名。

    这是 `chat.py:_run_agent` docstring 点名要钉的那一发。形状上两格都是 `RetryPolicy`，
    把 `tool_retry` 改成 `read_retry_policy_from_settings(turn.settings)`（与左邻逐字相同）
    类型合法、装配不响、`make test` 全绿——而 `read_*` 的 `max_attempts` 硬编码为 1
    （`llm/wiring.py` 那条读侧口径），于是「工具级重试」这件事在形状上存在、在次数上永远是 1，
    而唯一能让它现形的场景（一次连接超时之后该不该再打一遍）恰好是本轮接线要服务的那个。

    **只断两枚 dump 不相等是更弱的锚**：它放过「两枚都换成第三个工厂」那种改法（比如都填
    `retry_policy_from_settings`，读侧那格从此多打两次）。所以逐枚点名期望的函数名。

    顺带一句不要误读：默认 Settings 下两枚**确有取值差**（写侧 3 来自 `LLM_MAX_ATTEMPTS`，
    读侧 1 来自硬编码），但那是取值读数不是结构保证——运维把 `LLM_MAX_ATTEMPTS=1` 写进 `.env`
    就抹平它，而那一档是合法配置。本锚钉的是「两个来源」，不是「两个数」。
    """
    tree = _module_tree()
    call = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "build_agent_nodes"
    )
    by_name = {keyword.arg: keyword.value for keyword in call.keywords}
    expected = {
        "retry": "read_retry_policy_from_settings",
        "tool_retry": "retry_policy_from_settings",
    }
    for field, factory in expected.items():
        node = by_name.get(field)
        assert isinstance(node, ast.Call), f"build_agent_nodes 的 {field} 不是工厂调用"
        assert isinstance(node.func, ast.Name), field
        assert node.func.id == factory, f"{field} 应由 {factory}() 供，实际是 {node.func.id}()"
        # 两枚都只吃那一枚 Settings：换成第二处配置来源就是第二个真值源（规矩 23 那一族）。
        assert len(node.args) == 1 and not node.keywords, field
        arg = node.args[0]
        assert isinstance(arg, ast.Attribute) and arg.attr == "settings", field
        assert isinstance(arg.value, ast.Name) and arg.value.id == "turn", field


def test_the_openapi_schema_carries_the_mode_field_with_its_default_and_no_requirement(
    tmp_path: Path,
) -> None:
    """`mode` 在生成的 schema 里有枚举、有默认值、**不是必填**。

    这条断的是**客户端能读到的契约**，与上面三条断源码形状的不重叠：
    类型别名写对而端点标注写歪（例如漏 `Body()` 被推断成查询参数）时，源码那三条全绿，
    这一条红——而那一歪的症状是「体里传 `mode` 被静默忽略、永远走固定管线」。
    `required` 那半是防「加了必填字段而旧客户端全 422」，那是本格的向后兼容前提。
    """
    with agent_world(tmp_path) as world:
        spec = world.client.get("/openapi.json").json()

    node = _resolve(
        spec,
        spec["paths"][URL]["post"]["requestBody"]["content"]["application/json"]["schema"],
    )
    mode = node["properties"]["mode"]
    assert set(mode["enum"]) == set(get_args(ChatMode))
    assert mode["default"] == CHAT_MODE_FIXED
    assert "mode" not in node.get("required", [])


def _resolve(spec: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    """把 `$ref` 展开一层。`Body` 模型在 fastapi 里是**组件**，就地断会读到 `{"$ref": ...}`
    那一格里什么都没有，于是「字段不在」与「ref 没展开」两种情况同形。
    """
    if "$ref" not in node:
        return node
    name = node["$ref"].rsplit("/", maxsplit=1)[1]
    return dict(spec["components"]["schemas"][name])


# --------------------------------------------------------------------------------------
# 请求面：422 那一档、默认档、以及「显式 fixed == 不传」
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["hybrid", None])
def test_a_mode_outside_the_declared_set_is_refused_before_any_upstream_call(
    tmp_path: Path, mode: object
) -> None:
    """档位串不在声明集里 ⇒ 422 `validation_failed`，且**一次上游都没烧**、账上一行都没有。

    两半都断：只断状态码挡不住「先烧了一次决策再拒」，而那正是这一族最怕的形状——
    422 是免费的，上游往返不是。`None` 单列是因为它读起来像「没传」，
    而 `mode` 有默认值，所以显式 `null` 是一次**客户端笔误**而不是省略。
    """
    with agent_world(tmp_path) as world:
        response = world.post(mode=mode)
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "validation_failed"
        assert world.counts() == (0, 0)
        assert world.chat.decisions.hop_count == 0
        assert world.chat.chat.calls == []


def test_the_default_mode_never_reaches_the_decision_client(tmp_path: Path) -> None:
    """不传 `mode` 走固定管线：**delta 帧在场**，决策客户端一次都没被碰。

    这条与下面那条互为正反对照：这里断「默认档没有 delta 缺席」，那里断「agent 档没有 delta」。
    单独跑任何一条都不足以说明「两档真的分开了」——固定管线坏了也能让 agent 档没有 delta。
    """
    with agent_world(tmp_path) as world:
        world.arm(0, 1)
        frames = frames_of(world.post())
        assert names(frames).count("delta") >= 1
        assert world.chat.decisions.hop_count == 0


def test_an_explicit_fixed_mode_reproduces_the_implicit_one_frame_for_frame(tmp_path: Path) -> None:
    """显式 `mode="fixed"` 与省略 `mode` 在帧序、帧键集与落库行上**逐字相同**。

    两个世界分别建在两棵子目录里（各自的 SQLite 文件库都从 id 1 起），所以 `rows()` 可以直比、
    不需要归一化坐标。这条挡的是「默认值写歪」那一族：把默认值改成 `"agent"` 之后
    旧客户端**全绿**（它们的请求照样 200），而行为已经换了——只有把两种写法摆在一起比才看得见。
    """
    implicit_dir = tmp_path / "implicit"
    explicit_dir = tmp_path / "explicit"
    implicit_dir.mkdir()
    explicit_dir.mkdir()

    with agent_world(implicit_dir) as implicit:
        implicit.arm(0, 1)
        implicit_frames = frames_of(implicit.post())
        implicit_rows = implicit.rows()

    with agent_world(explicit_dir) as explicit:
        explicit.arm(0, 1)
        explicit_frames = frames_of(explicit.post(mode=CHAT_MODE_FIXED))
        explicit_rows = explicit.rows()
        assert explicit.chat.decisions.hop_count == 0

    assert [(name, sorted(data)) for name, data in implicit_frames] == [
        (name, sorted(data)) for name, data in explicit_frames
    ]
    assert implicit_rows == explicit_rows
    assert names(implicit_frames).count("delta") >= 1


# --------------------------------------------------------------------------------------
# agent 档的行为面：帧序、落账、审计、以及历史不进图
# --------------------------------------------------------------------------------------


def test_the_agent_tier_emits_meta_and_done_with_zero_delta_frames(tmp_path: Path) -> None:
    """agent 档的帧序**恰好**是 `["meta", "done"]`：零 delta、零 ping、零 error。

    这是差异 1 的断言形态。写成「没有 delta」不够——帧序里多出一枚 `ping` 或多出一枚 `error`
    都是接线错了，而那两种在「不含 delta」这条判据下全绿。
    **代价要点名**：客户端在整段生成期间看不到一个字，界面那一侧的流式体验因此只属于固定档
    （`rules/web.md` 的契约里这一格今天没有开关，属未收口）。
    """
    with agent_world(tmp_path) as world:
        world.arm(0, 1)
        frames = frames_of(world.post(mode=CHAT_MODE_AGENT))
        assert names(frames) == ["meta", "done"]
        assert world.chat.decisions.hop_count >= 1


def test_the_agent_turn_books_the_same_two_rows_and_the_same_done_contract(tmp_path: Path) -> None:
    """agent 档照样落两行，且 `done` 帧的键集与固定档**同一份投影**。

    两半各自挡一种坏法：账不落 = 「问答历史里查不到 agent 那一轮」（界面读端因此缺一整族）；
    键集漂 = 客户端按 `PRODUCED_COLUMNS` 写的解析在 agent 档上炸，而固定档全绿。
    **引用按结构断而不是按枚数**：枚数由召回现场决定（这里 `arm(0, 1)` 给两块），
    钉死枚数会让「改夹具的召回条数」红在一条与召回无关的断言上；
    结构那两条（编号稠密自 1、`chunk_id` 落在本世界种下的那两块里）才是不变量。
    """
    with agent_world(tmp_path) as world:
        world.arm(0, 1)
        frames = frames_of(world.post(mode=CHAT_MODE_AGENT))
        done = frame_of(frames, "done")

        assert world.counts() == (1, 2)
        booked = [(role, ordinal) for _, role, ordinal, _ in world.rows()]
        assert booked == [("user", 0), ("assistant", 1)]
        assert done["content"] == ANSWER
        assert world.rows()[-1][3] == done["content"]
        assert set(done) == set(PRODUCED_COLUMNS) | {"role", "ordinal"}

        citations = done["citations"]
        assert citations, "agent 档一条引用都没有——那说明 kb_search 没召回或引用层全摘"
        assert [item["number"] for item in citations] == list(range(1, len(citations) + 1))
        assert {item["chunk_id"] for item in citations} <= set(world.chunk_ids)


def test_the_agent_tier_writes_its_audit_rows_under_the_request_id(tmp_path: Path) -> None:
    """agent 档的 `audit_log` 真落库，两个字面值与步序、脱敏、降级码三样都在。

    这条是 `ledger.py` 那句「commit 时点归调用方」**第一次有 HTTP 侧的兑现方**：
    在此之前全仓没有任何端点走 `record_tool_traces`，所以「随答案同批提交」只是契约。
    三样各挡一种静默：字面值改名 = 清空看板的一个查询维度；`step` 缺席 = 同秒两行排不出序；
    脱敏漏了 = 用户问句原文进审计表（那是一张长期留存的表）。
    """
    with agent_world(tmp_path) as world:
        world.arm(0, 1)
        response = world.post(mode=CHAT_MODE_AGENT)
        assert response.status_code == 200, response.text
        request_id = response.headers["x-request-id"]

        with world.factory() as session:
            rows = _audit_rows(session, request_id)

        assert [row.action for row in rows] == [AUDIT_ACTION, AUDIT_ACTION]
        assert [row.target_type for row in rows] == [AUDIT_TARGET_TYPE, AUDIT_TARGET_TYPE]
        assert [row.target_id for row in rows] == ["kb_search", "expense_report"]
        assert [row.detail["step"] for row in rows] == [1, 2]
        assert [row.detail["call_id"] for row in rows] == ["call-kb", "call-expense"]
        # 检索那一发的参数含空白 ⇒ 整串遮掉，只留读数；业务工具那一发的 `period` 不含空白 ⇒ 原样。
        masked = f"<masked:{len(_AGENT_SEARCH_QUERY)} chars>"
        assert rows[0].detail["arguments"] == {"query": masked}
        assert rows[1].detail["arguments"] == {"period": _AGENT_MONTH}
        assert [row.detail["codes"] for row in rows] == [
            [],
            [GenerationCode.BUSINESS_DATA_SIMULATED.value],
        ]

        # 负断言：问句原文不许出现在审计里。`kb_search` 的 `query` 是模型自拟的检索串，
        # 与用户问句同源，所以这一条同时覆盖「脱敏有没有真生效」与「有没有顺手记正文」。
        dumped = json.dumps([row.detail for row in rows], ensure_ascii=False)
        assert QUESTION not in dumped
        assert ANSWER not in dumped


def test_a_failure_on_the_answer_row_takes_the_audit_rows_with_it(tmp_path: Path) -> None:
    """答案行 INSERT 失败 ⇒ `error` 帧 + 账上零行 + **审计行也零行**。

    差异 3 的断言形态。注入点是**第二条** `INSERT INTO QA_MESSAGE`（第一条是问题行，
    它排在首帧之前，打断它会走 peek 那一支而测不到这里），而审计行的 flush 发生在两条之间，
    所以「flush 过但没提交」这个状态被真实造出来了。

    **这一条不是「审计丢了」的告警，是把一次已裁的取舍钉住**：孤儿审计行会让合规查询说假话
    （「这次问答调过工具」而那次问答在账上不存在），比查不到更糟。要改就得改裁决，
    改裁决要连这条用例一起改——所以断言写的是**当前裁决的后果**而不是「理想行为」。
    """
    marker = "哨件正文不得外泄"

    with agent_world(tmp_path) as world:
        world.arm(0, 1)

        counter = {"messages": 0}

        def trip_on_second(
            _conn: Any,
            _cursor: Any,
            statement: str,
            _parameters: Any,
            _context: Any,
            _executemany: Any,
        ) -> None:
            if not statement.lstrip().upper().startswith("INSERT INTO QA_MESSAGE"):
                return
            counter["messages"] += 1
            if counter["messages"] == 2:
                raise RuntimeError(marker)

        event.listen(world.engine, "before_cursor_execute", trip_on_second)
        try:
            frames = frames_of(world.post(mode=CHAT_MODE_AGENT))
        finally:
            event.remove(world.engine, "before_cursor_execute", trip_on_second)

        assert names(frames) == ["meta", "error"]
        error = frame_of(frames, "error")
        assert error["code"] == "internal_error"
        assert error["message"] == _INTERNAL_MESSAGE
        assert marker not in json.dumps(error, ensure_ascii=False)
        assert counter["messages"] == 2, "注入点没打在该打的那一发上，这条用例是空转"
        assert world.counts() == (0, 0)
        with world.factory() as session:
            assert int(session.scalar(select(func.count()).select_from(AuditLog)) or 0) == 0


def test_the_agent_chain_never_sees_the_previous_turn(tmp_path: Path) -> None:
    """同一会话的第二发 agent 请求，**决策与生成两半都看不见第一发的问句**。

    差异 2 的断言形态，而它必须断在**替身收到的消息**上而不是断在源码里有没有 `history=`：
    后者的坏法是「参数名换了但历史照样进了 prompt」，那种改法在源码断言下全绿。
    两半分开断是因为它们是两条不同的通路——决策走 `decide_turn`，生成走 `build_prompt`，
    将来给 agent 补历史时**很可能只补一半**（补决策那一半最容易，因为它就在图的 state 里），
    而只补一半的症状是「模型知道上一轮问过什么、答案里却引不到上一轮的来源」。
    """
    first_question = "第一轮哨件问句：国际差旅的额度"
    with agent_world(tmp_path) as world:
        world.arm(0, 1)
        first = frames_of(world.post(mode=CHAT_MODE_AGENT, question=first_question))
        session_id = frame_of(first, "meta")["session_id"]
        assert first_question in world.rows()[0][3]

        # 两半都要按**下标切**再判：替身的 `calls` 是跨请求累积的，第一发自己的问句当然在其中
        # （第一版没切生成那一半，于是负断言恒红——红得对，但红在量具上而不是被测物上）。
        decisions_before = len(world.chat.decisions.calls)
        generations_before = len(world.chat.chat.calls)
        second = frames_of(
            world.post(mode=CHAT_MODE_AGENT, question=QUESTION, session_id=session_id)
        )
        assert names(second) == ["meta", "done"]

        fresh = world.chat.decisions.calls[decisions_before:]
        assert fresh, "第二发压根没走到决策，这条用例是空转"
        decision_text = json.dumps(
            [[_content_of(message) for message in history] for _, history, _, _ in fresh],
            ensure_ascii=False,
        )
        assert first_question not in decision_text

        fresh_generations = world.chat.chat.calls[generations_before:]
        assert fresh_generations, "第二发压根没走到生成，这条用例是空转"
        generation_text = json.dumps(
            [[_content_of(message) for message in messages] for _, messages in fresh_generations],
            ensure_ascii=False,
        )
        assert first_question not in generation_text
        # 正对照：第二发自己的问句**在**两侧都出现，否则上面两条负断言是恒真的。
        assert QUESTION in decision_text
        assert QUESTION in generation_text


def _content_of(message: Any) -> str:
    """一条 langchain 消息的正文，只取 `str`。

    不用 `str(message)`：那会把整条消息的 repr（含 `tool_calls`、含 id）拼进来，
    于是「哨件串出现在某条工具回灌里」也会被算成「历史进来了」，判据从此说不清它测的是什么。
    带 tool_calls 的那条正文是空串，它的信息在 `tool_calls` 里，而那一格不是历史。
    """
    content = getattr(message, "content", None)
    return content if isinstance(content, str) else ""


def test_the_graph_has_no_history_slot_so_the_claim_is_structural_not_a_choice() -> None:
    """「agent 档不喂历史」是**图那一侧的签名事实**，不是本文件忘了传。

    两条读数各自独立：`AgentRunner.run` 只收问句；`AgentNodes` 的字段表里没有任何名字含 `history`。
    补历史是一次**能力扩展**（要动字段表、要判「历史里带不带工具往返」），属阶段 1 之外——
    所以这条断言的意义是把「不做」写成一个**会红的登记**：将来真补上了，这条会红，
    而红话直接指向「上面那条行为断言的射程要重判」，不是静默地多了一个能力。
    """
    assert list(inspect.signature(AgentRunner.run).parameters) == ["self", "question"]
    fields = [field.name for field in dataclasses.fields(AgentNodes)]
    assert not any("history" in name for name in fields), fields


def test_the_dispatch_follows_the_mode_and_not_the_presence_of_the_parts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """分派只看 `mode`：零件在场而 `mode` 是固定档 ⇒ **必须**走固定管线；
    `mode` 是 agent 而零件缺席 ⇒ **必须抛**，不许静默兜底成「固定管线答一遍」。

    两支合起来才是这条口径。只写第二支（抛）挡不住「按 `agent is None` 分派」——那种写法在
    「说 agent 而没带零件」时确实抛，但在「带零件而说固定档」时会**跑去跑 agent**，
    症状是「客户端要固定管线、拿到的却是 agent 的读数」，而两档的引用数在替身级可能一模一样。

    `_Turn` 有十五枚必填格，所以不手搓：先用一个记录器替掉 `_generate` 把**真件**抓下来，
    再用 `dataclasses.replace` 派生两个矛盾态。记录器抛异常 ⇒ 线程收成 `RelayFailure` ⇒
    帧序 `["meta", "error"]` 且账上零行，顺带把「抓件这一步没有留下副作用」也断掉。
    """
    real_generate = chat_api._generate
    captured: list[_Turn] = []

    def recorder(turn: _Turn, session: Any, index: object, *, session_id: int, ordinal: int) -> Any:
        captured.append(turn)
        msg = "哨件：分派点已记录，本发中断"
        raise RuntimeError(msg)

    with agent_world(tmp_path) as world:
        world.arm(0, 1)
        monkeypatch.setattr(chat_api, "_generate", recorder)
        frames = frames_of(world.post(mode=CHAT_MODE_AGENT))
        assert names(frames) == ["meta", "error"]
        assert world.counts() == (0, 0)
        assert len(captured) == 1

        turn = captured[0]
        assert turn.mode == CHAT_MODE_AGENT
        assert turn.agent is not None

        class _FixedPipelineRanError(Exception):
            """哨件异常：证明固定管线那一支真被走到了。"""

        def fixed_only(
            _turn: _Turn, _session: Any, _index: object, *, session_id: int, ordinal: int
        ) -> Any:
            raise _FixedPipelineRanError

        monkeypatch.setattr(chat_api, "_run_fixed", fixed_only)
        with world.factory() as session:
            with pytest.raises(_FixedPipelineRanError):
                real_generate(
                    dataclasses.replace(turn, mode=CHAT_MODE_FIXED),
                    session,
                    world.index,
                    session_id=1,
                    ordinal=0,
                )

            with pytest.raises(RuntimeError, match="装配件缺席"):
                real_generate(
                    dataclasses.replace(turn, agent=None),
                    session,
                    world.index,
                    session_id=1,
                    ordinal=0,
                )
