"""Agentic 层的四条边界，按 AST 查而不是按文本查。

这一层的失效形态全是**不报错**的那一类，四条各挡一种：

1. **决策步绕过 `run_call`**（定案 4 / R3）。`ChatOpenAI` 的构造点只允许在 `llm/chat.py`：
   有人在 `services/agent/**` 里顺手 `ChatOpenAI(...)`，代码运行完全正常，只是重试、降级、
   熔断与 `CallReport` 账目一起静默失效——这种形状运行时看不出来，只有 import 图看得出来。
2. **langchain 消息词汇渗进 agent 层**（定案 3）。两套词汇的转换点只允许在 `llm/toolcall.py`；
   一旦 `services/` 里有人直接 `AIMessage(...)`，`ChatMessage` 那个「加 `tool_calls` 带默认值」
   的破窗就有人去开（`chat.py` 的裸 `(role, content)` 推导会**静默丢弃**新字段），而
   `ChatMessage` 只有两个字段这件事本身就成了下一条用例要钉的东西。
3. **agent 层拿到 `Settings`**（定案 8）。节点函数只能收已翻译好的标量与策略对象，
   否则「每步决策的预算从哪来」有两个答案，而 `test_retrieval_config.py` 那条子进程断言
   会把整张 agent import 图算进检索层。
4. **`agent/tools/__init__.py` 把演示数据与真网关并列导出**（定案 10 / R11）。装配点因此可以
   写 `from kb.services.agent.tools import MockExpenseGateway`，而「谁接了假数据」不再是一次
   可 grep 的 import。这一条**只能按 AST 查**：那个 `__init__.py` 的 docstring 里逐字写着
   `from kb.services.agent.tools.mock import MockExpenseGateway`（它是给读者的正确写法示例），
   按子串判定守卫会当场红在一个**说明文本**上。

与 `test_acl_layer_boundaries.py` 同样按 **AST 节点**数，不按子串：本仓这一层为了说清口径来源，
docstring 里成段写着 `langchain_openai`、`ChatOpenAI`、`Settings` 这些名字，
按子串判定会把解释本身数成违规。
"""

from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

from kb.services import agent as agent_pkg
from kb.services.agent import tools as tools_pkg

#: `services/agent/**` 不得 import 的上游。
#:
#: 前三项是**供应商 SDK 与其传输层**：它们进了 agent 层，就意味着那一步调用不再经过
#: `llm/call.py`——`classify → policy → run_call` 这一条链整条被跳过。
#: `langchain_core.messages` 单独一条：它进 agent 层不会绕过失败控制，但会绕过定案 3，
#: 而那条的失效形态是「字段被静默丢弃」，比越权更难查。
#: `kb.core.config` 是定案 8，与 `workers/`、`services/acl` 同一条边界。
_BANNED_PREFIXES: tuple[str, ...] = (
    "langchain_openai",
    "langchain_core",
    "openai",
    "dashscope",
    "httpx",
    "httpx2",
    "kb.core.config",
)

#: 只允许在 `llm/toolcall.py` 出现的构造名。扫的是**调用**而不是 import：
#: `services/retrieval/ask.py` 合法地 import `kb.llm.*`，而这里要挡的是「谁造消息对象」。
_MESSAGE_CONSTRUCTORS: frozenset[str] = frozenset({"AIMessage", "ToolMessage", "RemoveMessage"})

#: agent 层够得到的**非标准库**前缀（标准库按 `sys.stdlib_module_names` 机械放行）。
#:
#: 两条第三方各有一个必须回答的问题，答案不同，而且都是设计不是遗漏：
#:
#: - **`sqlalchemy` 在这里**，只为 `ActorContext.session` 存在（同步 `Session`，与
#:   `services/indexing` 同一取向），且只是 TYPE_CHECKING import——运行时不进场，AST 看得见。
#: - **`langgraph` 在这里**（⑤）：`StateGraph` / `add_messages` / 那三个节点常数是图的骨架，
#:   没有别的通路。但它进名单**只进到这里为止**——`langgraph.checkpoint` 一族不在任何模块出现，
#:   那是定案 6「本轮零持久化」的运行时投影，`compile(checkpointer=None)` 显式写出来是同一件事
#:   的另一面。真有人接了 checkpointer，这条用例不会红，红的是那条显式传参（它带一段为什么）。
#: - **`langchain_mcp_adapters` 不在这里**（④ 的裁定）：桥吃的是已归一化的发现清单
#:   （`DiscoveredMcpTool`），因为协程化、内容块取文、`handle_tool_errors=False` 三件事都只在
#:   装配点做得动（`mcp.py` 的模块 docstring 逐条记了实测形状）。真包 import 因此住在装配点那一侧的
#:   `services/mcp/stdio.py`（2026-12-20 落地，这是 `src/` 第一次真 import 这两个包），
#:   agent 层只定义契约。**由此得出一条射程事实**：那条「不得 import 供应商 SDK」的 AST 闸按
#:   `_agent_modules()` 只覆盖 `services/agent/**`，**新包不在它的射程里**——所以「别在 MCP 层造
#:   第二套上游客户端」今天只有模块头口径 + review，没有结构闸（在册，补它属独立一格）。
#:   它是下面那条「不在名单里的第三方」用例的探针——**拿它而不是拿一个假包名**
#:   来验判据，是因为它正是那条边界上唯一有人会因为「反正 MCP 要接」而顺手加进来的名字。
#:
#: 两个包都**不在 `_BANNED_PREFIXES` 里**（禁线挡的是供应商 SDK 与其传输层，不是编排框架），
#: 所以「能不能进 agent 层」是一个需要显式回答的问题，而不是默认放行。
_ALLOWED_NON_STDLIB: tuple[str, ...] = (
    "sqlalchemy",
    "langgraph",
    "kb.core.errors",
    "kb.db",
    "kb.domain",
    "kb.llm",
    "kb.services",
)


def _agent_modules() -> list[Path]:
    root = Path(agent_pkg.__file__).resolve().parent
    return sorted(root.rglob("*.py"))


def _service_modules() -> list[Path]:
    root = Path(agent_pkg.__file__).resolve().parent.parent
    return sorted(root.rglob("*.py"))


def _anchor(level: int) -> str:
    """把 `level` 个点折成它指向的包名（一个点 = `kb.services.agent`，依此类推）。"""
    if level <= 0:
        return ""
    parts = agent_pkg.__name__.split(".")
    return ".".join(parts[: max(1, len(parts) - (level - 1))])


def _imported_modules(path: Path) -> set[str]:
    """一个文件里出现的全部**绝对**模块名，相对 import 先折算。

    折算是为了让 `from ...llm import chat` 与 `from kb.llm import chat` 走到同一个判定上。
    第三方包写不出相对 import，所以第 1、3 条禁线其实折不到；但 `kb.core.config` 折得到
    （`from ...core.config import Settings`），不折就是给禁线留一个写法绕法。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _anchor(node.level)
            if node.module:
                found.add(f"{base}.{node.module}" if base else node.module)
            elif base:
                found.update(f"{base}.{alias.name}" for alias in node.names)
    return found


def _top_level(names: set[str]) -> set[str]:
    return {name.split(".")[0] for name in names}


def _called_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name):
            names.add(func.id)
        elif isinstance(func, ast.Attribute):
            names.add(func.attr)
    return names


def _exported_names(path: Path) -> tuple[str, ...]:
    """`__init__.py` 在**模块级**造出的名字：import 带进来的，以及赋值出来的。

    两类都要查——`from .mock import MockExpenseGateway` 与 `__all__ = [...]` 都能让装配点少写
    一层路径，而这两种写的效果正是定案 10 要避免的那个。docstring 不算：那个文件里逐字写着
    `from kb.services.agent.tools.mock import MockExpenseGateway`，是给读者的**正确写法示例**。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for statement in tree.body:
        if isinstance(statement, ast.Import | ast.ImportFrom):
            names.extend(alias.asname or alias.name.split(".")[0] for alias in statement.names)
        elif isinstance(statement, ast.Assign):
            names.extend(target.id for target in statement.targets if isinstance(target, ast.Name))
    return tuple(names)


# ---------------------------------------------------------------- 1. 供应商 SDK 不进 agent 层


def test_the_agent_layer_never_touches_a_vendor_sdk() -> None:
    """agent 层拿不到 SDK，就构造不出绕过 `run_call` 的那一步调用。

    按模块名前缀判定，不按 `sys.modules`——别的测试早就把 `langchain_openai` 拉进进程了，
    查模块表会恒真（同 `test_the_acl_layer_never_reaches_the_vector_store_or_settings`）。
    """
    offenders: list[str] = []
    for path in _agent_modules():
        modules = _imported_modules(path)
        for module in sorted(modules):
            if module.startswith(_BANNED_PREFIXES):
                offenders.append(f"{path.name} imports {module}")

    # 反假绿：扫描真的看见了 import。一条什么都认不出来的守卫会永远绿——
    # 把 `_imported_modules` 的分支写坏（比如漏掉 `ast.Import`）时，这条先红，
    # 而不是让上面那条以一个空 offenders 通过。
    seen = {module for path in _agent_modules() for module in _imported_modules(path)}
    assert seen, "探测器没认出任何 import"
    assert offenders == []


def test_a_relative_settings_import_is_still_recognised(tmp_path: Path) -> None:
    """把禁线改成可绕过的那种写法，必须仍然被认出来（测的是探测器，不是现网代码）。

    `from ...core.config import Settings` 的 `node.module` 是 `"core.config"`，
    不折锚点就永远不匹配 `"kb.core.config"`，于是这条边界只挡得住绝对写法。
    同时喂一条同包相对 import 作正对照：它**不该**命中禁线，否则守卫是在拦一切。
    """
    source = tmp_path / "bypass_probe.py"
    source.write_text(
        "from ...core.config import Settings\n"
        "from . import gate\n"
        "from kb.services.agent.tool import ToolSpec\n",
        encoding="utf-8",
    )
    modules = _imported_modules(source)

    assert modules == {
        "kb.core.config",
        "kb.services.agent.gate",
        "kb.services.agent.tool",
    }, modules
    assert {m for m in modules if m.startswith(_BANNED_PREFIXES)} == {"kb.core.config"}


def test_the_vendor_names_are_matched_at_top_level_too(tmp_path: Path) -> None:
    """`import langchain_openai.chat_models.base` 也得挡——只比精确模块名会漏掉子模块。"""
    probe = tmp_path / "vendor_probe.py"
    probe.write_text(
        "import langchain_openai.chat_models.base as conv\nimport openai\n",
        encoding="utf-8",
    )
    hit = _top_level(_imported_modules(probe)) & {"langchain_openai", "openai"}
    assert hit == {"langchain_openai", "openai"}


# ---------------------------------------------------------------- 2. 消息词汇只有一个转换处


def test_no_service_module_constructs_langchain_messages() -> None:
    """`services/**` 一个消息对象都不造。转换只住在 `llm/toolcall.py`（定案 3）。

    扫整个 `services/` 而不是只扫 `services/agent/`：检索层今天也不碰 langchain 类型，
    把范围写窄的话，将来在 `services/retrieval/` 里造一条 `ToolMessage` 就绕过了本用例。
    """
    root = Path(agent_pkg.__file__).resolve().parent.parent
    offenders: list[str] = []
    for path in _service_modules():
        built = sorted(_called_names(path) & _MESSAGE_CONSTRUCTORS)
        if built:
            offenders.append(f"{path.relative_to(root)} constructs {built}")
    assert offenders == []


def test_the_toolcall_module_is_the_only_message_translator() -> None:
    """反向核对：转换确实住在 `llm/toolcall.py`，而不是两条用例都因为「没东西可扫」而绿。

    光断 `services/` 里没有 `AIMessage(` 有一个空洞——把转换整体删掉它也通过。
    这一条断的是「那三个构造名在 `toolcall.py` 里真的在场」。
    """
    from kb.llm import toolcall

    called = _called_names(Path(toolcall.__file__))
    assert {"AIMessage", "ToolMessage", "RemoveMessage"} <= called
    # 并且 `chat.py` 那一侧只翻译提示方向，不碰 tool 消息
    from kb.llm import chat

    assert "ToolMessage" not in _called_names(Path(chat.__file__))


def test_chat_message_still_has_exactly_role_and_content() -> None:
    """`ChatMessage` 一个字段都不加（定案 3）。

    加 `tool_calls: tuple = ()` 的坏形状是：`chat.py` 拼 payload 时那个裸 `(role, content)`
    推导会**静默丢弃**它，请求照发、工具调用照丢，报错零条。把字段集写成字面断言，
    是想加字段的人必须先读到这条用例里那句「为什么不能加」，而不是顺手多一行。
    """
    from kb.llm import chat

    tree = ast.parse(Path(chat.__file__).read_text(encoding="utf-8"))
    declared = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "ChatMessage"
    )
    fields = tuple(
        stmt.target.id
        for stmt in declared.body
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)
    )
    assert fields == ("role", "content")


# ---------------------------------------------------------------- 3. agent 层的允许依赖


def test_the_agent_layer_still_reaches_only_our_llm_layer() -> None:
    """正对照 + 白名单：agent 允许够到 `kb.llm.*` 与 `kb.services.*`，别的 kb 包要显式加。

    只挡 SDK 会漏掉另一种绕过失败控制的写法：`from kb.services.generation.answer import answer`
    在 agent 层里是合法的，而 `from kb.llm.chat import ChatOpenAI` 也合法——**名字**合法，
    形状不合法。这一条按「允许的前缀」判定，把「新够到一个 kb 顶层包」变成一次显式的加名单，
    而不是让第 1 条用例（只认 SDK 名字）替它背书。

    **标准库按 `sys.stdlib_module_names` 机械放行**，不写进名单：`re` / `types` / `unicodedata`
    这类每个模块都会碰的东西一旦要人肉维护，名单就会为了通过而越加越宽，最后连 SDK 一起放进去。
    于是剩下的每一条**都是第三方或 kb 内部**，加一行就等于承认一个新依赖。
    """
    # 放行完全靠这张表：先钉它认得标准库、不认得 kb（表被换成空集合或写反判据时，
    # 这条守卫就从「挡新依赖」变成「挡一切」或「放行一切」，两种都不再是它声称的东西）
    assert "re" in sys.stdlib_module_names and "kb" not in sys.stdlib_module_names
    offenders: list[str] = []
    for path in _agent_modules():
        for module in sorted(_imported_modules(path)):
            if module.split(".")[0] in sys.stdlib_module_names:
                continue
            if not module.startswith(_ALLOWED_NON_STDLIB):
                offenders.append(f"{path.name} imports {module}")
    assert offenders == []


def test_the_allowlist_still_blocks_an_unlisted_third_party(tmp_path: Path) -> None:
    """判据本身要测，不能只测「现网恰好合规」。

    今天的 agent 层全在名单内，所以把 `_ALLOWED_NON_STDLIB` 写成 `("langchain", "openai")`
    这种反向名单，上面那条守卫**照样绿**，而它声称的东西已经变了。这一条喂一个不在名单里的
    第三方过去，要求它被算成违规——同时喂两条合法 import（一个 kb、一个**已在名单里的第三方**）
    作正对照，否则「判据永远判违规」的写法也能过。

    ⑤ 把 `langgraph` 加进名单之后，探针不能再拿 `langgraph` 顶替——它现在会被放行。这里拿
    `langchain_mcp_adapters`，并把 `langgraph` 一起塞进去当**放行侧的正对照**：于是这条同时钉住
    「名单里的过去了」与「名单外的没过去」，两个方向缺一个都测不出判据写反。
    """
    probe = tmp_path / "allowlist_probe.py"
    probe.write_text(
        "import langchain_mcp_adapters.multi_server as mcp\n"
        "import langgraph.graph\n"
        "from kb.llm import toolcall\n"
        "import re\n",
        encoding="utf-8",
    )
    flagged = [
        module
        for module in sorted(_imported_modules(probe))
        if module.split(".")[0] not in sys.stdlib_module_names
        and not module.startswith(_ALLOWED_NON_STDLIB)
    ]
    assert flagged == ["langchain_mcp_adapters.multi_server"]


def test_the_agent_layer_has_exactly_two_third_party_dependencies() -> None:
    """`{sqlalchemy, langgraph}`，写死成集合而不是「不许出现 SDK」。

    上一条按前缀放行，因此它挡不住「名单被加宽」。这一条按**实际用到的集合**断言相等：
    多一个第三方就红，而红的人必须先回答「agent 层为什么要依赖它」。

    `sqlalchemy` 那一条只有理由撑着：`ActorContext.session` 携带**同步** `Session`，与
    `services/indexing` 同一取向（那里已论证过为什么不是 `AsyncSession`）。它是
    TYPE_CHECKING import，运行时不进场，但 AST 看得见，所以它出现在这里是对的。

    `langgraph` 是⑤ 的回答，且它只被两个文件 import（`graph.py` 的装配与 `state.py` 的
    `add_messages`）——上面那个集合断言只看顶层包名，看不出这一点，也看不出「哪个文件在 import
    它」。所以另有一条用例（`test_agent_graph.py::test_only_assembly_and_state_import_langgraph`）
    按 AST 数 import 了它的模块，把「编排框架的 API 只许出现在装配处」写成事实。**不是按字面数
    出现位置**：`evaluate.py` 与 `tool.py` 的 docstring 里逐字写着 `langgraph/graph/_branch.py:70`
    这类出处，按字面数会把 prose 算成依赖（那条用例的第一版就是这么红的）。留一个空位是给
    `langgraph.checkpoint`：本轮零持久化，那个子模块出现在这里就是定案 6 被推翻的地方。
    """
    third_party: set[str] = set()
    for path in _agent_modules():
        for module in _imported_modules(path):
            top = module.split(".")[0]
            if top not in sys.stdlib_module_names and not top.startswith("kb"):
                third_party.add(top)
    assert third_party == {"sqlalchemy", "langgraph"}


# ---------------------------------------------------------------- 4. 演示数据不被包名空间接走


def test_the_tools_package_reexports_no_name() -> None:
    """定案 10 / R11 的唯一技术防线：`agent/tools/__init__.py` 一个名字都不导出。

    `mock.py` 是演示数据，但它住在**可被生产装配点 import** 的 src 路径上（用户 2026-12-10 的话
    是「差旅系统到时候 mock 数据即可」，这把 mock 从测试替身升格成第一版的事实数据源）。包一旦替
    它转述一次，`from kb.services.agent.tools import MockExpenseGateway` 就与真网关的 import 长得
    一模一样，而「谁接了假数据」从一次 review 看得见的 import 退化成一行没人再看的 re-export。

    断两条而不是一条：AST 断「那个文件没写过 import」，运行时断「按全路径 import 之后包上仍然
    拿不到那个类」。前者的失效形态是有人改判据，后者的失效形态是有人从别处（比如 conftest）把
    名字塞进包命名空间——两条同时失效需要两次错。
    """
    init = Path(tools_pkg.__file__)
    assert _exported_names(init) == (), _exported_names(init)

    importlib.import_module("kb.services.agent.tools.mock")

    assert not hasattr(tools_pkg, "MockExpenseGateway")
    assert not hasattr(tools_pkg, "MockOrderGateway")
    # 子模块**在场**是 Python 绑定子模块属性的机制，不是转述。把它一起断掉，这条守卫就退化成
    # 「这个包什么都不 import」，而那个断言对一份真的转述了名字的 `__init__.py` 反而不成立。
    assert hasattr(tools_pkg, "mock")


def test_a_reexport_would_be_detected(tmp_path: Path) -> None:
    """探测器本身要测：光断现网那个文件是空的，挡不住「判据认不出 import」。

    一条什么都认不出来的守卫会永远绿——这正是本文件反复在挡的形状。喂一份真会转述名字的样本
    （相对 import + `__all__`），要求两种写法都被数出来；同一份样本的 docstring 里也写着那句
    import，它**不该**出现在结果里，否则第 4 条边界就是把说明文本当成了代码。
    """
    probe = tmp_path / "reexport_probe.py"
    probe.write_text(
        '"""装配点写 `from .mock import MockExpenseGateway` 是错的。"""\n'
        "from .mock import MockExpenseGateway\n"
        "from .order import OrderTool as _OrderTool\n"
        '__all__ = ["MockExpenseGateway"]\n',
        encoding="utf-8",
    )
    assert _exported_names(probe) == ("MockExpenseGateway", "_OrderTool", "__all__")
