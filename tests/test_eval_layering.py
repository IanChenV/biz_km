"""评测层的三条禁线，按 **AST 节点**数，不按子串。

三条各挡一种「跑起来完全正常、边界已经没了」的形状：

1. **评测树够到 `kb.core.config`**（定案 2 / 定案 9）。阈值与网格一旦能从 `Settings` 读，
   金标就会经 `.env` 读到「跑它的那台机器」的值——基线在他机不可复现，而且**零报错**：
   数字看着都对，只是没人知道它们是哪个环境量出来的。运维调评测旋钮也不该是一个能发生的动作。
2. **评测树够到 `kb.api`**。评测是读路径的消费者，不是它的调用方；接了 REST 层就等于让
   指标依赖一个还没交付的出口（P6 名下），而 ⑤ 的金标要在 P6 之前就能跑。
3. **`tools/` 之外的树 import `kb.tools` 或任何评测库**（定案 1 / R11 的退出条款）。
   `ragas` / `deepeval` / `litellm` 被「好心」引进来那天没有闸可红——litellm 尤其危险，
   它自带客户端，是一条**不经 `classify → policy → breaker`** 的上游通道，而它的调用照样成功。

**为什么必须按 AST**：`evaluation/__init__.py` 的 docstring 里逐字写着 `kb.core.config`、
`kb.api`、`kb.tools`、`ragas`、`litellm`（它就是写给下一位读者看的禁止清单）。按子串判定的守卫
会当场红在那段**说明文本**上，于是有人会把 docstring 删掉或把判定改成读代码行——后者与按子串
等价，前者把唯一的边界说明一起删了。`test_the_banned_names_are_present_as_prose` 把这件事
写成可执行事实：那几个名字**在文件文本里在场**，而 AST 扫不出来。

**这条闸的真实边界**（与 CLAUDE.md 里分块层那条同一处理方式）：AST 只看得见**直接 import**。
`dataset.py` 直接 import `kb.services.retrieval.query`，那个包的 `__init__` 连带加载
`retrieval.ask` 与 `llm/*`，于是 `sqlalchemy` / `langchain` 确实在 import 图里。成立的是
「本树没有一处自己 import `Settings`」，不是「评测层能被单独打包」。
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import kb
from kb import evaluation as evaluation_pkg

#: 评测树不得够到的两处（定案 2）。
_CONFIG_BAN: tuple[str, ...] = ("kb.core.config",)
_EXIT_BAN: tuple[str, ...] = ("kb.api",)

#: `tools/` 之外的整棵 src 不得 import 的名字。评测库列了四个而非计划里点名的三个：
#: `ir_measures` 与 `ranx` 是同一批 dry-run 里被量的候选（CLAUDE.md 的 P5 段落记了否决依据），
#: 只写三个等于把「还剩两个没挡」留给下一个人的记性。
_LIBRARY_BAN: tuple[str, ...] = (
    "kb.tools",
    "ragas",
    "deepeval",
    "litellm",
    "ir_measures",
    "ranx",
)

#: 评测树够得到的非标准库前缀。标准库按 `sys.stdlib_module_names` 机械放行，**不写进名单**：
#: 名单一旦要人肉维护 `re` / `hashlib`，它就会为了通过而越加越宽，最后把 `litellm` 一起放进去。
#: 剩下的每一条因此都是「第三方或 kb 内部」，加一行等于承认一个新依赖。
#: `kb.evaluation` 自己在名单里是必需的——同包相对 import 折算后就是那个前缀。
_ALLOWED_NON_STDLIB: tuple[str, ...] = ("kb.evaluation", "kb.services")

_SRC_ROOT = Path(kb.__file__).resolve().parent.parent


def _owning_package(path: Path, root: Path) -> str:
    """文件**所属的包**的点分名（`__init__.py` 算包自身，普通模块算它所在的包）。

    相对 import 的锚点是「所属包」而不是「所属模块」：`from . import x` 在 `corpus.py` 里指向
    `kb.evaluation.x`。
    """
    parts = list(path.relative_to(root).with_suffix("").parts)
    # 两种写法都要剥掉最后一段：普通模块剥掉的是它自己的名字（锚点是所属包），
    # `__init__.py` 剥掉的是那个不是模块名的占位。不剥的话 `from ..core.config import Settings`
    # 的锚点会算成 `kb.evaluation.corpus`，禁线只剩绝对写法挡得住。
    parts.pop()
    return ".".join(parts)


def _anchor(package: str, level: int) -> str:
    """把 `level` 个点折成它指向的包名（一个点 = 当前包，两个点 = 上一级）。"""
    if level <= 0:
        return ""
    parts = package.split(".")
    keep = len(parts) - (level - 1)
    # 点得超出仓库根（`from .....x import y` 活在包名不足的文件里）：那不是 import 到 kb 之外，
    # 而是根本无法解析的语句。折成空串让它落回裸模块名，禁线因此看不见它——这种写法 import 不
    # 成功，测试期就会炸，不需要这条守卫替它兜。
    return ".".join(parts[:keep]) if keep > 0 else ""


def _imports_in(tree: ast.AST, package: str) -> set[str]:
    """一棵 AST 里出现的全部**绝对**模块名，相对 import 先折锚点。

    alias 也要展开一层（绝对与相对都展开）：`from kb import tools` 的 `node.module` 是 `"kb"`，
    只按模块名比禁线就漏掉了它；`from ..core import config` 的 `node.module` 是 `"core"`，
    不展开 alias 就永远拼不出 `"kb.core.config"`。展开后多出来的那几串正是该被抓住的形状。
    代价是集合里多几串无害的后缀名——禁线按前缀匹配、白名单也按前缀匹配，两种判定都对后缀不敏感。
    """
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _anchor(package, node.level)
            if node.module:
                qualified = f"{base}.{node.module}" if base else node.module
                found.add(qualified)
                found.update(f"{qualified}.{alias.name}" for alias in node.names)
            elif base:
                found.update(f"{base}.{alias.name}" for alias in node.names)
    return found


def _imported_modules(path: Path, root: Path = _SRC_ROOT) -> set[str]:
    return _imports_in(ast.parse(path.read_text(encoding="utf-8")), _owning_package(path, root))


def _evaluation_modules() -> list[Path]:
    return sorted(Path(evaluation_pkg.__file__).resolve().parent.rglob("*.py"))


def _tools_modules() -> list[Path]:
    return sorted((_SRC_ROOT / "kb" / "tools").rglob("*.py"))


def _src_modules(*, include_tools: bool) -> list[Path]:
    scanned = _SRC_ROOT / "kb"
    return [
        path
        for path in sorted(scanned.rglob("*.py"))
        if include_tools or (scanned / "tools") not in path.parents
    ]


def _offenders(paths: list[Path], banned: tuple[str, ...]) -> list[str]:
    hits: list[str] = []
    for path in paths:
        for module in sorted(_imported_modules(path)):
            if module.startswith(banned):
                hits.append(f"{path.relative_to(_SRC_ROOT)} imports {module}")
    return hits


def _write_probe(tmp_path: Path, source: str) -> set[str]:
    """把探针写进 `tmp_path/kb/evaluation/`，走**与真文件同一条**路径推导。

    不直接把包名当参数喂进去：那样这条探测器测的是 `_anchor` 的算术，测不到 `_owning_package`
    从文件路径剥层数那一半——而「判定永远看不见违规」恰恰坏在锚点算错上。
    """
    tree_dir = tmp_path / "kb" / "evaluation"
    tree_dir.mkdir(parents=True, exist_ok=True)
    probe = tree_dir / "probe.py"
    probe.write_text(source, encoding="utf-8")
    return _imported_modules(probe, root=tmp_path)


# ---------------------------------------------------------------- 1. 拿不到 Settings


def test_the_evaluation_tree_never_reaches_settings() -> None:
    """评测层的阈值只能是模块常量。

    按模块名前缀判定，不按 `sys.modules`——别的用例早就把 `kb.core.config` 拉进进程了
    （`tests/conftest.py` 起 `Settings`），查模块表会恒真。
    """
    seen = {module for path in _evaluation_modules() for module in _imported_modules(path)}
    assert seen, "探测器没认出任何 import"
    assert _offenders(_evaluation_modules(), _CONFIG_BAN) == []


def test_the_evaluation_tree_never_reaches_the_api_layer() -> None:
    assert _offenders(_evaluation_modules(), _EXIT_BAN) == []


# ---------------------------------------------------------------- 2. 评测库只许住 tools/


def test_no_module_outside_tools_imports_a_cli_or_an_eval_library() -> None:
    """R11 的退出条款：将来确需评测库，只能住 `tools/`，且住进去之前这条先要被人改名。

    扫描范围是**整棵 src** 而不是只有 `evaluation/`：`litellm` 落在 `services/retrieval/` 里
    与落在评测层一样是「第二条不经失败控制的上游通道」，把范围写窄就等于只挡住了最不着急的那条路。
    `tests/` 不在范围内，且这是事实不是偷懒——`tests/test_env_example.py` 与三个
    `tests/test_tools_probe_*.py` 合法地 import `kb.tools.*`（CLI 的测试只能这么写），
    把它们一起扫会让这条禁线写成就红，而「先红一步的守卫」的下场是有人给它加豁免。
    """
    modules = _src_modules(include_tools=False)
    assert len(modules) > len(_evaluation_modules())
    assert _offenders(modules, _LIBRARY_BAN) == []


def test_the_exempted_tree_is_the_one_that_actually_reads_settings() -> None:
    """豁免指的确实是 `tools/` 那棵树，而不是随手挑的一个目录。

    上面那条禁线今天扫不到任何违规——它挡的是**将来**：⑥ 的对账 CLI 与 ⑦ 的两个探针要读
    `Settings`（凭据与 `MILVUS_URI` 只允许在入口层进程序），那是本轮唯一允许带凭据的地方。
    所以这一条钉的是「形状已经在那棵树里」：`tools/` 现在就在 import `kb.core.config`，
    而把排除条件写成排除 `services/` 或排除 `api/`，后两个断言立刻红——那时豁免既没落到
    该落的地方，退出条款也没了落点。

    **`kb.core.config` 不进 `_LIBRARY_BAN`** 是有意的：`api/`、`main.py`、`services/*` 合法地读
    `Settings`（被禁的是**评测树**，见第 1 条），把它塞进那条 src 级禁线会让守卫红在几十处合规
    代码上，于是它的下场是有人加一张豁免表——而豁免表一旦存在就装得下任何东西。
    """
    tools = _tools_modules()
    assert _offenders(tools, _CONFIG_BAN) != []

    scanned = _src_modules(include_tools=False)
    # 排除条件真的排掉了东西：两个集合相等说明那个旗标是装饰
    assert len(_src_modules(include_tools=True)) > len(scanned)
    assert not any("kb/tools/" in str(path.relative_to(_SRC_ROOT)) for path in scanned)
    assert any("kb/api/" in str(path.relative_to(_SRC_ROOT)) for path in scanned)


# ---------------------------------------------------------------- 3. 判据本身


def test_a_relative_settings_import_is_folded_before_matching(tmp_path: Path) -> None:
    """`from ..core.config import Settings` 必须与绝对写法落到同一个判定上。

    不折锚点时它的 `node.module` 是 `"core.config"`，永远不匹配 `"kb.core.config"`——禁线就成了
    只挡一种写法的样子。同一份探针里喂三条**不该**命中禁线的相对 import 作正对照，否则
    「判定恒真」的写法也能过这条。
    """
    modules = _write_probe(
        tmp_path,
        "from ..core.config import Settings\n"
        "from ..core import config as cfg\n"
        "from .. import api\n"
        "from . import dataset\n"
        "from ..services.retrieval import query\n",
    )
    assert modules == {
        "kb.core",
        "kb.core.config",
        "kb.core.config.Settings",
        "kb.api",
        "kb.evaluation.dataset",
        "kb.services.retrieval",
        "kb.services.retrieval.query",
    }, modules
    # alias 展开是这条探测器存在的理由之一：`from ..core import config` 只能靠它拼出禁线全名
    assert {m for m in modules if m.startswith(_CONFIG_BAN)} == {
        "kb.core.config",
        "kb.core.config.Settings",
    }
    assert {m for m in modules if m.startswith(_EXIT_BAN)} == {"kb.api"}
    # 同包相对 import 是合规写法，不能被折成违规
    assert sorted(m for m in modules if m.startswith(_ALLOWED_NON_STDLIB)) == [
        "kb.evaluation.dataset",
        "kb.services.retrieval",
        "kb.services.retrieval.query",
    ]


def test_an_absolute_import_of_a_banned_library_is_caught(tmp_path: Path) -> None:
    """`from kb import tools` 这种「模块名不在禁线上、别名在」的形状也得抓住。

    探针同时喂一条真评测库与一条**已在白名单里**的 import 作双向对照：前者必须被算成违规，
    后者必须放行，否则这条测不出「判据写反」与「判据恒真」的区别。
    """
    modules = _write_probe(
        tmp_path,
        "from kb import tools\nimport ragas.metrics\nfrom kb.services.generation import outcome\n",
    )
    flagged = sorted(m for m in modules if m.startswith(_LIBRARY_BAN))
    assert flagged == ["kb.tools", "ragas.metrics"], modules
    allowed = sorted(
        m
        for m in modules
        if m.split(".")[0] not in sys.stdlib_module_names and m.startswith(_ALLOWED_NON_STDLIB)
    )
    assert allowed == ["kb.services.generation", "kb.services.generation.outcome"], modules


def test_the_allowlist_still_blocks_an_unlisted_import(tmp_path: Path) -> None:
    """白名单方向的判据：名单外的没过去，名单内的过去了。

    今天评测树全在名单内，所以把 `_ALLOWED_NON_STDLIB` 写成 `("litellm",)` 这种反向名单，
    下面那条「零第三方」用例照样绿，而它声称的东西已经变了。拿 `langgraph` 而不是拿一个假包名
    当探针：它是本轮唯一有人会因为「反正评测要跑图」而顺手 `import` 进来的真名字。
    """
    probe = tmp_path / "kb" / "evaluation"
    probe.mkdir(parents=True, exist_ok=True)
    source = probe / "allowlist_probe.py"
    source.write_text(
        "import langgraph.graph\nfrom kb.evaluation import dataset\nimport re\n",
        encoding="utf-8",
    )
    flagged = [
        module
        for module in sorted(_imported_modules(source, root=tmp_path))
        if module.split(".")[0] not in sys.stdlib_module_names
        and not module.startswith(_ALLOWED_NON_STDLIB)
    ]
    assert flagged == ["langgraph.graph"]


def test_the_banned_names_are_present_as_prose() -> None:
    """为什么这条闸只能是 AST：那几个名字**在评测层的文本里在场**。

    把判定换成「读文件找子串」，这条不变、上面三条立刻红在 docstring 上。红在说明文本上的守卫
    会被改成「跳过 docstring」，那与按子串等价且更脆；也会被改成删掉那段说明——三条禁线里
    有两条的理由就一起消失了。这条把那个下场写成一个断言，而不是只写在开头几行里。
    """
    init = Path(evaluation_pkg.__file__)
    init_text = init.read_text(encoding="utf-8")
    for name in (*_CONFIG_BAN, *_EXIT_BAN, "ragas", "deepeval", "litellm"):
        assert name in init_text, name
    # 折到「包.子模块」这一级再看集合：alias 展开会造出 `kb.evaluation.dataset.EvalCase` 这类
    # 后缀名，精确等值会把合规写法判红。而越界写法（`from ..core.config import Settings` 会添
    # `kb.core.config`）在这折叠下照样冒出来。
    reached = {".".join(module.split(".")[:3]) for module in _imported_modules(init)}
    assert reached == {"kb.evaluation.corpus", "kb.evaluation.dataset", "kb.evaluation.metrics"}, (
        "那个包 __init__ 的 import 面变了——先看它有没有顺手够向被禁的那两侧"
    )


# ---------------------------------------------------------------- 4. 零第三方依赖


def test_the_evaluation_layer_has_no_third_party_dependency_at_all() -> None:
    """评测树**一个第三方都不 import**（定案 1：P5 零新依赖）。

    白名单那条挡得住「新够到一个 kb 顶层包」，挡不住「名单被加宽」。这一条按**实际用到的集合**
    断言等于空集：多一个第三方就红，而红的人必须先回答「评测内核为什么要依赖它」。

    这也是 `src` 不得 import `tests` 的唯一技术防线——`tests/stubs.py` 的顶层名是 `stubs`，
    既不在标准库里、也不在白名单里，会被这条与上一条一起算成违规。
    """
    assert "re" in sys.stdlib_module_names and "kb" not in sys.stdlib_module_names
    third_party: set[str] = set()
    for path in _evaluation_modules():
        for module in _imported_modules(path):
            top = module.split(".")[0]
            if top not in sys.stdlib_module_names and not top.startswith("kb"):
                third_party.add(top)
    assert third_party == set()


def test_the_evaluation_layer_reaches_exactly_the_trees_it_owns() -> None:
    """够到的 kb 子树写死成集合：`{evaluation, services, vectorstore}`。

    与上一条同一个道理，方向不同：`from kb.db.models...` 与 `from kb.llm...` 都不算违规前缀，
    却会让评测层与真相源/上游之间多一条没人审过的边——「阈值不读 Settings」和「直接读 ORM 列」
    合起来能做出同样的假绿，而第二条不在上面任何一条禁线上。

    `kb.vectorstore` 是 P5 对账轮（`evaluation/reconcile.py`）添的，且只在 `TYPE_CHECKING` 下：
    对账内核要吃 `read_indexed_acl_principal_states` 的回包类型，那条边是定案 2 早已允许的
    （评测层可向下依赖 `vectorstore/*`）。**只加这一棵，不加 `kb.llm` / `kb.core`**——定案 2 给
    的是上界不是清单，把没在用的树预先写进白名单，等于把「谁审过这条边」这个问题的答案抹掉。
    """
    reached: set[str] = set()
    for path in _evaluation_modules():
        for module in _imported_modules(path):
            if module.startswith("kb."):
                reached.add(".".join(module.split(".")[:2]))
    assert reached == {"kb.evaluation", "kb.services", "kb.vectorstore"}
