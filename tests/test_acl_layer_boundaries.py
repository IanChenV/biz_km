"""`services/acl` 的两条层边界，按 AST 查而不是按文本查。

为什么值得单独立一个文件：这一层的失效形态全是**不报错**的那一类。判定逻辑散到第二处，
改漏一处就是越权可见；`acl_grant` 之外有人直写 `document_acl`，撤销就出现一条没人走的路径；
反过来 ACL 层一旦够到存储客户端，「权限规则」与「Milvus 字段形状」就会在同一个函数里长大，
下一次换索引实现时没人知道哪一半该跟着改。

两条用例都刻意数 **AST 节点**而不是数源码文本：这一层的 docstring 成段在讲
`vectorstore/schema.py`、`client.py:56-57` 这些路径名（为了说清口径来自哪一层），
按子串判定会把解释本身数成违规——`test_workers_claim.py` 的 `_transaction_calls` 撞过同一件事。
"""

from __future__ import annotations

import ast
from pathlib import Path

from kb.services import acl as acl_pkg

#: `services/acl` 不得 import 的上游。每一条各自挡一种耦合：
#: - `kb.vectorstore`：主体集要变成什么字段形状，是索引层的事（`index_state` 只吐
#:   `AclIndexState`，由 `services/indexing` 去拼 RPC）。ACL 层够到客户端，规则就会开始
#:   按 ARRAY 的容量与字段名长。
#: - `kb.core.config` / `Settings`：与 `workers/` 同一条边界。时钟、集合名、预算一律由调用方
#:   传入，否则这一层没法在无配置、无连接的环境里被重放（分块层靠这条边界拿到「纯函数」）。
#: - `kb.services.indexing`：反向依赖成环——indexing 已经是这里的消费者。
_BANNED_PREFIXES: tuple[str, ...] = (
    "kb.vectorstore",
    "kb.core.config",
    "kb.services.indexing",
)


def _acl_modules() -> list[Path]:
    root = Path(acl_pkg.__file__).resolve().parent
    return sorted(root.glob("*.py"))


def _imported_modules(path: Path) -> set[str]:
    """一个文件里出现的全部**绝对**模块名（`import a.b` 与 `from a.b import c` 同视）。

    相对 import 必须折算成绝对名，否则整条用例可以被 `from ...vectorstore import client`
    绕过——`node.module` 在这种写法里是 `"vectorstore"` 而不是 `"kb.vectorstore"`，
    `startswith(_BANNED_PREFIXES)` 认不出来，于是「ACL 层够不到索引」这条边界挡得住绝对写法
    却挡不住相对写法。本仓 `services/acl` 今天全用绝对 import（`from kb.db...`）与同包
    相对（`.principals`），所以折算是为了**下一个文件**，不是为了修当前的越界。

    `from ... import client` 这种「module 为 None、名字在 alias 上」的形状也要收：
    它在语义上与 `from ...vectorstore import client` 完全相同，漏掉就是第二个绕法。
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
                # 只有 `from . 的某处 import 名字` 才走到这里：名字本身就是子模块
                found.update(f"{base}.{alias.name}" for alias in node.names)
    return found


def _anchor(level: int) -> str:
    """把 `level` 个点折成它指向的包名。

    以一个 `kb/services/acl/*.py` 为例：一个点 = `kb.services.acl`，两个点 = `kb.services`，
    三个点 = `kb`。0 点是绝对 import，不需要锚点。
    """
    if level <= 0:
        return ""
    parts = acl_pkg.__name__.split(".")
    # level=1 停在当前包，每多一个点往上退一层；退过根就按根算（那种 import 编译不过）
    return ".".join(parts[: max(1, len(parts) - (level - 1))])


def test_the_acl_layer_never_reaches_the_vector_store_or_settings() -> None:
    """`services/acl` 只依赖模型与自身；索引侧形状与配置都在边界之外。

    按模块名前缀判定，不按 `sys.modules`——别的测试早就把 `kb.vectorstore` 拉进进程了，
    查模块表会恒真（同 `test_the_worker_layer_never_imports_settings`）。
    """
    offenders: list[str] = []
    for path in _acl_modules():
        for module in sorted(_imported_modules(path)):
            if module.startswith(_BANNED_PREFIXES):
                offenders.append(f"{path.name} imports {module}")
        # 前缀挡的是模块名；`from kb.core.settings_shim import Settings` 这种绕法只留下
        # 被 import 的**符号名**，所以符号名单独再查一遍。
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            for alias in node.names:
                if alias.name == "Settings":
                    offenders.append(f"{path.name}:{node.lineno} imports Settings")
    assert offenders == []


def test_relative_imports_reach_the_banned_prefix_check(tmp_path: Path) -> None:
    """把禁线改成可绕过的那种写法，必须仍然被认出来。

    这条不测现网代码（现在全绿），测的是**探测器本身**：上一条按 `startswith` 判定，
    而相对 import 的 `node.module` 是 `"vectorstore"`——不折算就永远不匹配 `"kb.vectorstore"`，
    于是这条边界只挡得住绝对写法。写一条正向用例（真的塞一个相对 import 进 `services/acl`）
    会红整轮门禁且要在 src 里留一段坏代码，所以在这里喂临时文件给同一个解析函数。
    """
    source = tmp_path / "bypass_probe.py"
    source.write_text(
        "from ...vectorstore import client\n"
        "from ... import vectorstore\n"
        "from .principals import principal_ref\n",
        encoding="utf-8",
    )
    modules = _imported_modules(source)

    # 两种相对写法（带模块名 / `from X import 名字`）折成同一个绝对名，
    # 而集合里不该再留下任何没折算的裸名——留着就说明 `startswith` 会漏
    assert modules == {"kb.vectorstore", "kb.services.acl.principals"}, modules
    # 折出来要真的落在禁线上——这才是这条用例要证的那件事。
    # 同包那条不算越界，所以命中集合必须恰好只有一项。
    assert {m for m in modules if m.startswith(_BANNED_PREFIXES)} == {"kb.vectorstore"}


#: 允许构造 `DocumentAcl` 行的源文件。**加一个文件是一次显式裁决**，不该由顺手改动代劳：
#: `acl_grant` + 文档事实是唯一真相，`document_acl` 是它的投影，多一个写入点就多一条
#: 「改了 acl_grant 但这行没人删」的收权路径——那正是撤销不生效的形状。
#: 这条集合在 P3-3 第一轮从空集变成一项，而「今天它是空集」那个形状本身就是 P3-2 留下的缺口
#: （`document_acl` 零生产者 → 生产里的 EMBED 必读不到主体而 409）。现在应当且只应当有这一项。
_ACL_ROW_WRITERS: frozenset[str] = frozenset({"materialize.py"})


def _constructed_models(path: Path) -> set[str]:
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


def test_only_the_designated_module_materialises_document_acl() -> None:
    """数的是**构造调用**，不是 import——`index_state.py` 合法地 import 它来读。

    模型定义本身（`db/models/acl.py` 的 `class DocumentAcl`）不在扫描范围内：这里只扫
    `services/acl`，而类声明也不是 `ast.Call`。
    """
    writers = {path.name for path in _acl_modules() if "DocumentAcl" in _constructed_models(path)}

    assert writers == set(_ACL_ROW_WRITERS)
