"""`services/acl` 的层边界，按 AST 查而不是按文本查。

为什么值得单独立一个文件：这一层的失效形态全是**不报错**的那一类。判定逻辑散到第二处，
改漏一处就是越权可见；`acl_grant` 之外有人直写 `document_acl`，撤销就出现一条没人走的路径；
反过来 ACL 层一旦够到存储客户端，「权限规则」与「Milvus 字段形状」就会在同一个函数里长大，
下一次换索引实现时没人知道哪一半该跟着改。步 Q 那一批加了两条，各挡一半：
`acl_grant` 是真相，它有第二个写入点的那一刻起，「改授权但不派重算」就成了静默失效的形状；
而把那个写者 re-export 进包入口，坏的不是口径而是**进程起不来**（且按插入位置决定 CI 抓不抓得到）。

每条用例都刻意数 **AST 节点**而不是数源码文本：这一层的 docstring 成段在讲
`vectorstore/schema.py`、`client.py:56-57` 这些路径名（为了说清口径来自哪一层），
按子串判定会把解释本身数成违规——`test_workers_claim.py` 的 `_transaction_calls` 撞过同一件事。
"""

from __future__ import annotations

import ast
from pathlib import Path

import kb as kb_pkg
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


def _bound_names(tree: ast.AST, symbol: str) -> set[str]:
    """本文件里**所有绑定到 `symbol` 这个类的局部名**。

    这是两条写入点用例唯一的承重处，也是 `AclGrant` 那条第一版写漏的地方：只按字面量匹配
    调用点时，`from kb.db.models import AclGrant as _AG` 之后写 `_AG(...)` 完全绕得过去而门禁
    仍绿（2026-12-13 实测：原实现报 passed）。**换名是改授权写侧时最顺手的写法**——一次 import
    五六个模型时没人会给每个都保留原名，所以这里必须解析绑定而不是匹配字面量。

    `Assign` 那一支管的是 `Clone = AclGrant` 之后 `Clone(...)`：它不是 import，绑定发生在文件内部。

    不收 `import kb.db.models as m` 之后 `m.AclGrant(...)` 那种：末段仍是 `AclGrant`，由
    `_call_refers_to` 的属性分支直接命中，不需要模块别名表（变异复验过，见下面那条用例）。
    """
    names: set[str] = {symbol}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                # 只认末段等于 symbol 的：`from . import acl` 之类不该把 `acl` 算进来
                if alias.name.split(".")[-1] == symbol:
                    names.add(alias.asname or symbol)
        elif isinstance(node, ast.Assign) and _call_refers_to(node.value, names):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
    return names


def _call_refers_to(node: ast.AST, names: set[str]) -> bool:
    """一个表达式是不是在指 `names` 里的某个名字（`X(...)` 的 X、`m.X` 的 X）。"""
    if isinstance(node, ast.Name):
        return node.id in names
    if isinstance(node, ast.Attribute):
        return node.attr in names
    return False


def _construction_sites(path: Path, symbol: str) -> list[int]:
    """一个文件里 `<symbol>(...)` 的行号。按 AST 的 **Call 节点**判，不按文本。

    按文本会数进 docstring：这一层的说明里成段出现 `DocumentAcl` 与 `AclGrant`，而本文件开头
    那句「数 AST 节点而不是数源码文本」讲的正是同一件事。
    只数**被调用**的位置，因此 `select(AclGrant)` 与 `session.get(AclGrant, …)` 这些读法不算
    写入点——它们是本层合法的一部分（`materialize._read_grants` 就靠那个读）。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = _bound_names(tree, symbol)
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and _call_refers_to(node.func, names)
    ]


def test_only_the_designated_module_materialises_document_acl() -> None:
    """数的是**构造调用**，不是 import——`index_state.py` 合法地 import 它来读。

    模型定义本身（`db/models/acl.py` 的 `class DocumentAcl`）不在扫描范围内：这里只扫
    `services/acl`，而类声明也不是 `ast.Call`。
    """
    writers = {
        path.name for path in _acl_modules() if _construction_sites(path, "DocumentAcl") != []
    }

    assert writers == set(_ACL_ROW_WRITERS)


# --- `acl_grant` 的写者：定案 4 的另一半（2026-12-13 步 Q） ---------------------

#: 允许构造 `AclGrant` 行的文件，**相对 `src/kb` 根**。
#: 为什么这一条扫全仓而上一条只扫 `services/acl`：两条边界挡的是相反方向的漏水。
#: `document_acl` 怕的是「ACL 层里又冒出一个写入点」，越界者本来就在这层内；
#: `acl_grant` 怕的是「有人绕过 `services/acl` 直接改真相」——那种代码天然长在**别处**
#: （后台脚本、导入链路、P7 回调），只扫本层等于不扫。定案 4 说撤销的唯一含义是删
#: `acl_grant` 行，多一个写入点就多一条「写了 grant 但没人派发重算」的路径，而它的表现是
#: **授权静默不生效**：不报错，只是那个人召不回。
#: 加一项是一次显式裁决，且必须同时带上派发点——`services/acl/grants.py` 的
#: `add_grant` / `revoke_grant` 是 `GRANT_ADDED` / `GRANT_REVOKED` 目前唯一的生产调用方。
_GRANT_ROW_WRITERS: frozenset[str] = frozenset({"services/acl/grants.py"})


def _src_modules() -> list[Path]:
    """`src/kb` 下全部 .py，按相对根的路径报告（报告形状要能直接指向文件）。"""
    root = Path(kb_pkg.__file__).resolve().parent
    return sorted(root.rglob("*.py"))


def _relative(path: Path) -> str:
    return str(path.resolve().relative_to(Path(kb_pkg.__file__).resolve().parent))


def test_only_the_designated_module_writes_acl_grant_rows() -> None:
    """全仓只有一个 `AclGrant` 构造点，且在 `services/acl/grants.py`。

    不主张的两件事，各自有别的用例守着：`revoke_grant` 走批量 `delete()` 而不是构造，
    本条看不见它也不需要看见（撤销语义由 `test_api_acl.py` 与 `test_api_acl_server.py`
    那条往返钉住）；`db/models/acl.py` 里的类声明不是 `ast.Call`，不会被误数成写入点。
    """
    files = _src_modules()
    # 非空转对照：根路径若算错（挪目录、或 `kb_pkg.__file__` 变成软链），
    # 空扫描会让下面那条相等断言**恒真**——门禁自己变成装饰。
    assert len(files) > 50, f"只扫到 {len(files)} 个文件，src 根算错了"
    assert Path(kb_pkg.__file__).resolve() in files

    writers = {_relative(path) for path in files if _construction_sites(path, "AclGrant")}
    assert writers == set(_GRANT_ROW_WRITERS)
    # 允许的文件内部也不许悄悄多出一个构造点（那样「唯一写者」会退化成「其中一个写者」）
    assert (
        len(
            _construction_sites(
                Path(kb_pkg.__file__).resolve().parent / "services/acl/grants.py",
                "AclGrant",
            )
        )
        == 1
    )


def test_the_write_site_detector_survives_renamed_bindings(tmp_path: Path) -> None:
    """测**探测器**，与 `test_relative_imports_reach_the_banned_prefix_check` 同一用意。

    上一条按名字判定，而名字是可以换的。四种写法各挡一个真形状：直接调用、`as` 别名 import、
    文件内再赋值、全限定属性——前三种是 2026-12-13 逐个塞进 `services/acl/principals.py` 实测过的
    （只有别名那种让原实现报 passed），现在把它们固化在这里，免得下次改动把绑定解析又简化掉。

    两种**不该**命中的也一起断：`select(AclGrant)` 与 `session.get(AclGrant, 1)` 是读，
    本层合法存在（`materialize._read_grants`）；`delete(AclGrant)` 虽是写，但它不经过构造点，
    撤销语义归 `test_api_acl.py` 那条往返管——把它数进来会让「唯一构造点」这个判据变模糊。
    """
    writes = tmp_path / "writes.py"
    writes.write_text(
        "from kb.db.models import AclGrant\n"
        "from kb.db.models.acl import AclGrant as _AG\n"
        "from kb import db as _db\n"
        "Clone = AclGrant\n"
        "AclGrant(tenant_id=1)\n"
        "_AG(tenant_id=1)\n"
        "Clone(tenant_id=1)\n"
        "_db.models.acl.AclGrant(tenant_id=1)\n",
        encoding="utf-8",
    )
    reads = tmp_path / "reads.py"
    reads.write_text(
        "from kb.db.models import AclGrant\n"
        "from sqlalchemy import select, delete\n"
        "session.get(AclGrant, 1)\n"
        "session.execute(select(AclGrant))\n"
        "session.execute(delete(AclGrant))\n"
        "# 注释里也写一次 AclGrant(...)，它不该被数进来\n",
        encoding="utf-8",
    )

    assert len(_construction_sites(writes, "AclGrant")) == 4
    assert _construction_sites(reads, "AclGrant") == []

    # 符号名是参数不是常量：同一份探测器要能管 `DocumentAcl`，且不许串味
    other = tmp_path / "other.py"
    other.write_text(
        "from kb.db.models import DocumentAcl\n\nDocumentAcl(tenant_id=1)\n",
        encoding="utf-8",
    )
    assert len(_construction_sites(other, "DocumentAcl")) == 1
    assert _construction_sites(other, "AclGrant") == []
    assert _construction_sites(writes, "DocumentAcl") == []


def test_the_acl_package_does_not_reexport_the_grants_module() -> None:
    """`__init__.py` 不得 import `grants`：挂进包入口就把本包与 `workers.dispatch` 接成环。

    前四条挡的是「谁写哪张表」「谁够到哪一层」，这一条挡的是**形状正确但装不起来**的改动：
    有人觉得 `grants` 是 `services/acl` 的公有面之一（它确实是 `acl_grant` 的唯一写者），
    于是顺手补一行 re-export——那不会让任何业务用例变红，它让**进程起不来**。而它的下场按插入
    位置分两种，只有一种会被 CI 抓到（2026-12-13 两种各复现一次）：按字母序插在既有 import 块里
    → `import kb.main` 当场 `ImportError: cannot import name 'AclTrigger' from partially
    initialized module 'kb.services.acl'`；追加在文件末尾 → `import kb.main` **仍是绿的**，
    只有先 import `kb.workers.dispatch` 的那条通路报 `dispatch_acl_change` 同名错误——于是
    「这条改动有没有坏」取决于测试收集的先后，而不是链路本身，正是这一族最难查的形状。

    判据按 AST 折算后的绝对名，不按文本：`from .grants import …`、`from kb.services.acl import
    grants as …` 与本包内 `from ..acl.grants import …` 三种写法都归一到
    `kb.services.acl.grants`（复用上面那对 `_imported_modules` / `_anchor`，不新开解析器）。
    两种插法都会拦，但红的形状不同（2026-12-13 各跑一次）：按序插 → 本文件在**收集期**就
    `ImportError`（测试模块自己 import 了 `kb.services.acl`），整个文件报 ERROR；追加到末尾 →
    走到下面这条断言红。后者才是这条用例存在的理由——那一种 `import kb.main` 仍退 0，
    没有这条闸就只有真去起一次 worker 才发现。
    """
    imported = _imported_modules(Path(acl_pkg.__file__).resolve())

    assert "kb.services.acl.grants" not in imported, (
        "grants 顶层 import kb.workers.dispatch，而 dispatch 顶层 import 本包 —— "
        "挂进 services/acl/__init__.py 会成环，两种下场见本用例 docstring"
    )
    # 正对照：本包入口确实 import 同包子模块。少了这一句，上面那条会因为「解析器什么都没折出来」
    # 而恒真（同一个 _anchor 算错根就会造成那种假绿）。
    assert "kb.services.acl.materialize" in imported
    assert "kb.services.acl.principals" in imported
