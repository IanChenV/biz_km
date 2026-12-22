"""Agentic 层的四条边界 + MCP 层的同一族边界，按 AST 查而不是按文本查。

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

**本文件的射程自 2026-12-22 起是两层而不是一层**（任务 6 的 E）：第 5 节把同一族边界套到
`src/kb/services/mcp/**` 上。它**不复用** `_BANNED_PREFIXES` 与 `_ALLOWED_NON_STDLIB`，
理由写在那一节的注释里——一句话版是：`langchain_mcp_adapters` 与 `mcp` 是这一层存在的理由，
而它们在 agent 那一侧恰好是「不在名单里的第三方」探针的样本，两份名单共用一条都判不对。
**因此「agent 层的 import 禁线」这个说法从此要按族点名**：说「agent 层」就只覆盖第 1~4 节，
说 MCP 层要指名第 5 节，别说「src 全树」（`services/retrieval/**` 等仍不在本文件射程内）。
"""

from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

from kb.services import agent as agent_pkg
from kb.services import mcp as mcp_pkg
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
#:   第二套上游客户端」在 2026-12-22 之前只有模块头口径 + review。**该格已补**（同文件第 5 节，
#:   任务 6 的 E）：MCP 层有自己一份禁线，且它**不是**本表的一份副本，差异逐条写在第 5 节开头。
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


def _mcp_modules() -> list[Path]:
    """`services/mcp/**` 的全部模块。

    包名从 `mcp_pkg.__file__` 取而不是写死 `"src/kb/services/mcp"`：本文件其余几发都是这个写法，
    而写死的相对路径在从别的工作目录跑 pytest 时会静默扫到空集合——空 offenders 于是恒成立。
    """
    root = Path(mcp_pkg.__file__).resolve().parent
    return sorted(root.rglob("*.py"))


def _anchor(level: int, *, pkg_name: str = agent_pkg.__name__) -> str:
    """把 `level` 个点折成它指向的包名（一个点 = 当前包，依此类推）。

    `pkg_name` 默认是 `kb.services.agent`——本文件前四节全部围绕它。第 5 节扫 `services/mcp/**`
    时必须显式换过去：两个包名**段数相同**（都是 `kb.services.X`），所以只有**单点**相对 import
    会折错，`from ..` 与 `from ...` 两支折出来一模一样（这一句由
    `test_the_mcp_anchor_folds_a_single_dot_to_the_mcp_package` 钉住，不靠推理）。

    这个参数不是「更严谨」，它挡的是一类具体的静默，而且比「撞空」更难查：
    `from .ledger import McpLedger` 写在 MCP 层里，用 agent 的锚点折出来是
    `kb.services.agent.ledger`——**那个模块真存在**（agent 的审计轨迹账，与 MCP 的会话账毫无关系）。
    于是两件事同时成立：禁线若将来指向 `kb.services.mcp` 下面的某一格，它永远不命中；
    而反向若指向 `kb.services.agent`，一次纯包内 import 会被报成「MCP 依赖 agent 的账」，
    把人支到另一个包去改。折错锚点的代价因此是**两个方向都错**，不是一个方向漏判。
    """
    if level <= 0:
        return ""
    parts = pkg_name.split(".")
    return ".".join(parts[: max(1, len(parts) - (level - 1))])


def _imported_modules(path: Path, *, pkg_name: str = agent_pkg.__name__) -> set[str]:
    """一个文件里出现的全部**绝对**模块名，相对 import 先折算。

    折算是为了让 `from ...llm import chat` 与 `from kb.llm import chat` 走到同一个判定上。
    第三方包写不出相对 import，所以第 1、3 条禁线其实折不到；但 `kb.core.config` 折得到
    （`from ...core.config import Settings`），不折就是给禁线留一个写法绕法。

    `pkg_name` 的取舍见 `_anchor`：MCP 层那一族要换锚点，**换的是锚而不是判据**。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _anchor(node.level, pkg_name=pkg_name)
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


# ------------------------------------------------------- 5. MCP 层的同一族边界（任务 6 的 E）

#: `services/mcp/**` 不得 import 的上游。**这不是 `_BANNED_PREFIXES` 的一份副本**，
#: 两处的差异每一条都有原因，共用一份则两处都判不对：
#:
#: - **少了 `langchain_core`**：消息词汇那条边界扫的是**构造名**而不是模块前缀，且它的 root 就是
#:   `services/`（`test_no_service_module_constructs_langchain_messages` 从上面第 2 节起一直覆盖
#:   整个服务层）。MCP 层今天已在它的射程里，在这里再列一次前缀等于把一件事写成两处——
#:   而两处的失效半径并不相同（前缀禁的是「拿到那套类型」，构造禁的是「造那条消息」）。
#: - **不能反向共用**：`langchain_mcp_adapters` 与 `mcp` 是这一层存在的理由，而它们在 agent 侧
#:   恰好是「不在名单里的第三方」探针的**靶子**（第 3 节那条用例拿 `langchain_mcp_adapters`
#:   验判据）。加进 `_ALLOWED_NON_STDLIB` 就拆掉那枚靶子；不加则这一层每 import 一次自己的
#:   传输层就红一次。两份名单各自独立，才各自答得上各自的问题。
#:
#: 留下的六枚全是「第二套上游客户端」那一族：前三枚是供应商 SDK，`httpx` / `httpx2` 是它们的
#: 传输层（**`httpx2` 是本仓 openai 客户端实际走的传输，不是凑数**——多处测试按名字点名它），
#: `kb.core.config` 与 agent 侧同一条边界（定案 8：配置只能由装配点翻译成标量交进来）。
_MCP_BANNED_PREFIXES: tuple[str, ...] = (
    "langchain_openai",
    "openai",
    "dashscope",
    "httpx",
    "httpx2",
    "kb.core.config",
)

#: MCP 层够不到的**上层**包。这一层是服务层：它只交「一条活会话 + 一轮会话账」，
#: 谁在 HTTP 上读它、探针的 409 怎么折成信封，都不许反过来被它知道。
#: 写窄到只挡 `kb.api` 会漏掉另一件事：`workers/` 与 `processes/` 才是持有 `Session`
#: 与提交点的那一族，服务层 import 它们就是拿依赖方向给自己开环。
_MCP_UPWARD_PREFIXES: tuple[str, ...] = (
    "kb.api",
    "kb.workers",
    "kb.processes",
    "kb.evaluation",
    "kb.main",
)


def test_the_mcp_layer_never_touches_a_vendor_sdk_or_settings() -> None:
    """MCP 层拿不到第二套模型客户端，也拿不到 `Settings`。

    立项理由写在 `services/mcp/stdio.py` 的模块头：MCP server 不是模型通路，它的失败已由
    `llm/tool_attempt.py` 在工具那一跳统一记账，本层再造一套重试 / 熔断就是规矩 6 要挡的第二入口。
    那句话此前**只有模块头口径 + review**——本发是它的结构闸（任务 6 的前置提醒那一格）。

    反假绿那一句照第 1 节同形：探测器和名单是两份代码，名单写坏或折叠漏一支时，
    承重的断言是「看见了 import」而不是「offenders 恰好为空」。
    """
    offenders: list[str] = []
    for path in _mcp_modules():
        modules = _imported_modules(path, pkg_name=mcp_pkg.__name__)
        for module in sorted(modules):
            if module.startswith(_MCP_BANNED_PREFIXES):
                offenders.append(f"{path.name} imports {module}")

    seen = {
        module
        for path in _mcp_modules()
        for module in _imported_modules(path, pkg_name=mcp_pkg.__name__)
    }
    assert seen, "探测器没认出任何 import"
    assert offenders == []


def test_the_mcp_layer_has_exactly_three_third_party_dependencies() -> None:
    """`{langchain_mcp_adapters, mcp, sqlalchemy}`，写死成集合。

    上一条按前缀挡，挡不住「有人顺手接了第三家 MCP 传输（比如 streamable_http 那族新依赖）」——
    那个名字不在禁线里，因为它既不是模型 SDK 也不是 `Settings`。这一条把它变成一次显式的加名单：
    红的人必须先回答「这一层为什么要多一个第三方」。

    两枚 MCP 生态包的分工是**契约与传输**：`mcp` 提供类型与客户端会话，`langchain_mcp_adapters`
    提供 `create_session` 与工具转换。真包 import **只住这一层**——`agent/mcp.py` 那枚桥吃的是
    已归一化的发现清单，所以它至今不认识这两个名字（第 2 节那条用例正是靠这一点成立）。

    **第三枚是 2026-12-22 的 D 格加进来的，且它不是放宽**：`services/mcp/reads.py` 的角色闸要
    一条 `Session`，于是 `Session` 出现在标注里（写的是 `if TYPE_CHECKING`，但本探测器**不分型别
    与标注**——那是刻意的：这一层确实读库，那一句窄读发生在运行时，只是 import 语句本身是标注）。
    把它列进来的代价是这条闸从此不再等于「本层不碰数据库」——那句话本来也不成立，且它从来不是
    这条闸的靶子（靶子是**第二套上游客户端**）。收益留在原处：多来**第四枚**名字照样当场红。
    与 `sqlalchemy` 同族而不同轴的是「本层不新增提交点」，那一格由
    `tests/test_app.py::_COMMIT_QUOTA` 的默认零配额钉，不由本发钉。
    """
    third_party: set[str] = set()
    for path in _mcp_modules():
        for module in _imported_modules(path, pkg_name=mcp_pkg.__name__):
            top = module.split(".")[0]
            if top not in sys.stdlib_module_names and not top.startswith("kb"):
                third_party.add(top)
    assert third_party == {"langchain_mcp_adapters", "mcp", "sqlalchemy"}


def test_the_mcp_layer_does_not_reach_up_into_the_entry_layers() -> None:
    """MCP 层不得 import `api/` `workers/` `processes/` `evaluation/` `main`。

    **与上一条分成两条，不合并计数**（规矩 10 在本文件里的落点）：一条报「多了一个第三方」，
    一条报「依赖方向倒了」，处置人是两批人；并成一条就会让「有人把探针端点写进服务层」
    读起来像「加了一枚依赖，去加名单」。

    这一格最容易被顺手写坏的形状是具体的：`POST /v1/mcp/servers/{server}/probe` 撞锁回 409，
    那把锁在本层（`ledger.probe_slot()` 抛 `ConflictError`），而「409」这个事实住在 HTTP 那侧的
    异常映射里。把映射搬进本层就是一次向上依赖，且让 `workers/` 复用探针时也得连带拖进 api。
    """
    offenders: list[str] = []
    for path in _mcp_modules():
        for module in sorted(_imported_modules(path, pkg_name=mcp_pkg.__name__)):
            if module.startswith(_MCP_UPWARD_PREFIXES):
                offenders.append(f"{path.name} imports {module}")
    assert offenders == []


def test_the_agent_layer_does_not_import_back_from_the_mcp_layer() -> None:
    """包级方向只有一条边：`services.mcp → services.agent`，反向为零。

    断两个方向而不是只断一个，是因为「单向」这件事有两种坏法而只有一种会被空名单测出来：
    agent 反过来 import MCP（造环，`api/chat.py` 同时装配两侧时当场炸），以及**两侧其实谁都不
    import 谁**（接线被撤掉，`assembly.py` 的 `mcp_tools` 形参退成恒空）。后者在只断反向的写法下
    是绿的，而它正是本格要挡的那个静默——所以正向那一支 `assert forward` 与反向的
    `assert reverse == []` 承重相同。

    **按 AST 而不是按子串，在这一格是必要的而不是风格**：`assembly.py` 的 docstring 里逐字写着
    `services/mcp/`（那是在解释「为什么不许 import 它」）。按子串扫，这条守卫会红在一段说明文本上，
    而修法是把说明改写——那是本文件第 4 条边界一开始就撞过的同一个坑。下面那句
    `prose_hits` 把这件事钉成事实：文本命中**恰有一处且正是 prose**，所以「零 import」与「有 prose」
    是两个不同的读数，只有前一个是依赖。
    """
    reverse: list[str] = []
    for path in _agent_modules():
        for module in _imported_modules(path):
            if module == mcp_pkg.__name__ or module.startswith(mcp_pkg.__name__ + "."):
                reverse.append(f"{path.name} imports {module}")

    agent_name = agent_pkg.__name__
    forward: list[str] = []
    for path in _mcp_modules():
        for module in _imported_modules(path, pkg_name=mcp_pkg.__name__):
            if module == agent_name or module.startswith(agent_name + "."):
                forward.append(f"{path.name} imports {module}")

    prose_hits = sorted(
        path.name for path in _agent_modules() if "services.mcp" in path.read_text(encoding="utf-8")
    )

    assert reverse == []
    # 四行逐格点名而不是断枚数：这一族「谁 import 了契约的哪一枚」就是包级方向的内容本身，
    # 断成 `len(forward) == 4` 会让「stdio 不再用 gate 而 wiring 多拿一枚 tool」互相顶替掉。
    # 首稿这里写的是两行（只有 `wiring.py`）——现量否证：`stdio.py` 早就吃 agent 的契约三枚，
    # 读数与它为什么不是两行写在 `docs/progress/p8-round3.md` 格 22 §5。
    assert sorted(forward) == [
        # D 格新增的一行：读端复用桥的 allowlist 判据（`allowlist_row_matches`）而不是自己
        # 再写一次 `startswith`。加它是一次**显式裁决**——两份名单合并的代价写在
        # `services/mcp/reads.py` 口径五：桥与账面会在「`dem` 能不能认领 `demo_ping`」上分家。
        "reads.py imports kb.services.agent.mcp",
        "stdio.py imports kb.services.agent.gate",
        "stdio.py imports kb.services.agent.mcp",
        "stdio.py imports kb.services.agent.tool",
        "wiring.py imports kb.services.agent.mcp",
    ], forward
    assert prose_hits == ["assembly.py"], prose_hits


def test_the_mcp_anchor_folds_a_single_dot_to_the_mcp_package(tmp_path: Path) -> None:
    """换锚点这一件事本身要测，而且要测出它的**射程**。

    三个 level 各喂一发：`from .` 折到 MCP 包，`from ..` 与 `from ...` 在两个锚点下**逐字相同**
    （两个包名段数一样）。这就是为什么这一族边界以前没人发现写错了锚点——它是三类里只有
    三分之一会出错的那种，而恰好是包内 import（最常见的那一支）落在那三分之一上。

    下面那两条差集断的是「只有单点那一支折错」这件事，而不是笼统断「两个视图不同」：
    后者在有人把 `_anchor` 改成完全不折叠时也会绿（那时两支都错，差集反而更大）。
    """
    probe = tmp_path / "anchor_probe.py"
    probe.write_text(
        "from .ledger import McpLedger\n"
        "from ..generation import outcome\n"
        "from ...db.models import common\n",
        encoding="utf-8",
    )
    mcp_view = _imported_modules(probe, pkg_name=mcp_pkg.__name__)
    agent_view = _imported_modules(probe)

    assert mcp_view == {
        "kb.services.mcp.ledger",
        "kb.services.generation",
        "kb.db.models",
    }, mcp_view
    assert (mcp_view - agent_view) == {"kb.services.mcp.ledger"}
    assert (agent_view - mcp_view) == {"kb.services.agent.ledger"}


def test_the_mcp_ban_list_still_blocks_a_second_vendor_client(tmp_path: Path) -> None:
    """判据本身要测：现网那五个文件全合规，因此把名单写成空元组上面三条**照样绿**。

    同第 3 节那发探针的形状：三枚该挡的一起喂，两枚该放行的一起喂——缺放行侧的话，
    「判据永远判违规」也能通过这条，而那条判据已经不再是它声称的东西。
    放行侧特意放了一枚**包内相对 import**：它同时验「锚点换过去了」与「禁线不拦自己人」。
    """
    probe = tmp_path / "mcp_ban_probe.py"
    probe.write_text(
        "import openai\n"
        "from httpx2 import AsyncClient\n"
        "from kb.core.config import Settings\n"
        "import mcp\n"
        "from .ledger import McpLedger\n"
        "from kb.core.errors import ConflictError\n",
        encoding="utf-8",
    )
    modules = _imported_modules(probe, pkg_name=mcp_pkg.__name__)
    flagged = sorted(m for m in modules if m.startswith(_MCP_BANNED_PREFIXES))
    allowed = sorted(m for m in modules if not m.startswith(_MCP_BANNED_PREFIXES))

    assert flagged == ["httpx2", "kb.core.config", "openai"], flagged
    assert allowed == ["kb.core.errors", "kb.services.mcp.ledger", "mcp"], allowed
