"""导入链的闭合守卫：`JobKind`、注册表、生产者，三方按 AST 调用图对拍（2026-12-13 步 K）。

为什么不是改个测试常量就算完：`tests/test_process_worker.py::EXPECTED_UNCLAIMED` 是字面量元组，
它红的是「还剩几员没人领」，红不了「某一员有 handler 却永远排不出来」。后一半才是步 K 真正的
风险，而且它当天就出现了——`hop_parse` 在注册的前一天仍然没有排 CHUNK 的那一行：PARSE 被领走、
IR 落进桶里、job 判 `succeeded`、版本永远停在 `parsing`，MySQL 与桶两侧零报错，启动块也不报
（那一格已经注册，`## UNCLAIMED JOB KINDS` 只点名未注册的）。**「有实现没接线」与「有接线没生产者」
在运行时长得一模一样，都不报错**，所以只能静态钉。

**「生产者」按调用可达算，不按「文件里出现过 `enqueue`」算**——这是实测出来的，不是设计偏好：
把 `hop_parse.py` 里 `_queue_chunk(...)` 那一行删掉而留着函数定义，文件级探针仍然数到
`hop_parse.py` 排 CHUNK，于是三条主断言全绿，而断的正是本文件开头那个形状。所以探针从注册表里
的构造函数与受理入口出发走一遍调用图，**够不着的排点不算排点**。

**根集在 2026-12-13 步 Q 长出一类新成员**：`api/acl.py` 的三枚端点。它自己不排 job，但它是框架
调用的入口，而它调的 `services/acl/grants.py` 排——把根落在端点上而不是服务层，是为了让「端点
断开了与派发之间那一行」也变成一条会红的形状（详见 `_ENTRY_FILES` 的注释）。

断言清单（缺任何一条其余几条退化成装饰）：

1. **完备**：`JobKind` 每一员要么在注册表里、要么被点名（防「加了个枚举档就自动被照顾到了」）
2. **注册 ⇒ 有可达的生产者**：本文件存在理由
3. **被排出来 ⇒ 有 handler**：反向，防半接线（排了没人领，运行时只打印一次就再没人提）
4. **`_PRODUCERS` 表 ↔ 可达实测**：逐文件比，表漂了当场红（同 `test_api_docs.py` 按 AST 对拍的理由）
5. **没有挂空的排点**：函数体内排 job 却没人调它 ⇒ 红（上面那发注入由这条杀）
6. **派发调用点恰好四处（三个文件）** + **非字面量排点只有一处**：间接那一员的两个前提
7. **可达闭包**：注册表每一格都能从受理入口走过去（挡「两条 hop 互为下游的死环」）
8. **探针自检**：让 2/3/4/5 不至于因为「探针挂了」而恒绿

**不证的事**：作业**跑得起**（handler 内部逻辑归各 `test_workers_*.py`）、领取序正确
（归 `test_workers_claim.py`）、端到端真能从上传走到可引用（归 `test_mainline_lite.py` 的
注册链那条）。本文件只保证「链子没有断口和多余口」——闭合是必要条件，不是充分条件。
"""

from __future__ import annotations

import ast
import dataclasses
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

from kb.db.models.enums import JobKind

_SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "kb"
_WORKER_ENTRY = "processes/worker.py"

#: 「不是 handler，却排得出 job（或走到排点）」的入口文件。它的模块级**公有**函数算根——公有是
#: 硬的：私有函数够不着就不算排点——注入 I2（删掉一行调用、留着函数定义）靠的就是这条。
#:
#: 两格不是同一种根，这个区别是 2026-12-13 步 Q 落下来的，别把它抹平：
#: - `services/ingest/intake.py` 是**直接排点**：它自己 `enqueue(kind=JobKind.PARSE)`，
#:   第 7 节那条拓扑闭包要拿它当种子（换成 `api/documents.py` 的话种子是空集，整格全红）。
#: - `api/acl.py` 是**框架调用的根**：它自己不排 job，排点在它调的 `services/acl/grants.py` 里。
#:   把根落在端点而不是 `grants.py` 上是有意的——落在服务层等于宣布「这两个函数有人调」不需要证，
#:   而「端点忘了调派发那一步」正是本文件开头那一族的形状（不报错，只是授权永远不生效）。
_ENTRY_FILES: frozenset[str] = frozenset({"services/ingest/intake.py", "api/acl.py"})

#: 「两半都空」的点名豁免。**只**在断言 3 上生效，且成员要过
#: `test_the_exempted_kinds_are_fully_unwired`——否则这里变成藏身处。
#: `REINDEX_ALL` 从 P6 起就是这一族（全库重索引属后续轮，见 `docs/progress/p6-round2.md` 的步表）。
#: `CONTACT_SYNC` 是 P7 第一轮 2026-12-15 步 A 落的一格，**它是中间态**：枚举与迁移已就位（0006），
#: handler 与排点要到同轮的步 E / 步 F，所以此刻确实两半都空。装第六格那次提交必须把它从
#: 这里摘掉——那条豁免闸会在「摘晚了」时红（它反查全树不许出现 `contact_sync` 的字面量排点），
#: 于是「先加排点、后摘豁免」这种顺序错没有藏身处。
_WITHOUT_HANDLER: frozenset[str] = frozenset(
    {
        JobKind.REINDEX_ALL.value,
        JobKind.CONTACT_SYNC.value,
    }
)

#: 间接排出那一员：`kind` 是变量（`plan_for(trigger).job_kind`），只能按派发调用点算。
_INDIRECT_KIND = JobKind.ACL_RECOMPUTE.value

#: kind value → 排它的源文件（相对 `src/kb`）。值不是装饰：断言 4 拿它与可达实测逐文件比。
#: 「没人排」的 kind 不写在这里（写进 `_WITHOUT_HANDLER`），两处各表一个意思迟早只改一处。
#: `ACL_RECOMPUTE` 一支列的是**调用点**而不是机制文件自身：`dispatch_acl_change` 体内那句
#: `enqueue(kind=kind)` 不是字面量，探针算不出它产哪一员；它由第 6 节两条单独钉。
#: 三个调用点各自的身份（步 Q 之前只有前两个）：受理层排首版主体集（没有它 EMBED 必 409 至死）、
#: `hop_index` 排激活后的重写、`services/acl/grants.py` 排「加了/撤了一条 grant」——最后这一格是
#: **改授权**那一侧的第一个生产者，在它落地之前「授权写端有入口但重算没人排」是真实形状。
_PRODUCERS: dict[str, frozenset[str]] = {
    JobKind.PARSE.value: frozenset({"services/ingest/intake.py"}),
    JobKind.CHUNK.value: frozenset({"workers/hop_parse.py"}),
    JobKind.EMBED.value: frozenset({"workers/hop_chunk.py"}),
    JobKind.INDEX.value: frozenset({"workers/hop_embed.py"}),
    _INDIRECT_KIND: frozenset(
        {
            "services/ingest/intake.py",
            "services/acl/grants.py",
            "workers/hop_index.py",
        }
    ),
}

_DISPATCH_MODULE = "workers/dispatch.py"
_DISPATCH_FUNCTION = "dispatch_acl_change"
_ENQUEUE_FUNCTION = "enqueue"
_REGISTRY_FUNCTION = "build_handlers"
_KIND_SYMBOL = "JobKind"

#: 图节点：`(源文件相对 src/kb, 模块级函数名)`。
_Key = tuple[str, str]


@dataclasses.dataclass(frozen=True)
class _Facts:
    """一次解析全树得到的七张表，字段语义见 `_load()`。"""

    modules: Mapping[str, ast.Module]
    funcs: Mapping[_Key, ast.FunctionDef | ast.AsyncFunctionDef]
    imports: Mapping[str, Mapping[str, str]]
    kinds: Mapping[_Key, frozenset[str]]
    dispatchers: frozenset[_Key]
    edges: Mapping[_Key, frozenset[_Key]]
    stray: Mapping[_Key, str]


# ---------------------------------------------------------------------------
# 语法树与调用图
# ---------------------------------------------------------------------------


def _relative_target(importer: str, node: ast.ImportFrom) -> str | None:
    """把 `from ..services.acl import X` 按 importer 所在目录解成 `services/acl.py`。

    必须带 level 解：`from .dispatch` 写在 `workers/hop_parse.py` 里指的是
    `workers/dispatch.py`，只把点号抹掉会解成根下的 `dispatch.py`。**解错了不报错**，
    表现为「某条边不存在」→ 可达集少一格 → 断言 4 红在不相干的 kind 上（更坏的一种：两侧
    同时少，全绿）。
    """
    if node.level == 0 or node.module is None:
        return None
    segments = importer.split("/")[:-1]
    up = node.level - 1
    if up > len(segments):
        return None
    base = segments[: len(segments) - up] if up else segments
    return "/".join([*base, *node.module.split(".")]) + ".py"


def _callee_name(call: ast.Call) -> str | None:
    """`enqueue(...)` 与 `queue.enqueue(...)` 都认（属性调用是一种真实写法，别只认裸名）。"""
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _job_kind_name(node: ast.expr) -> str | None:
    """`JobKind.PARSE` → `"parse"`。取 **value** 不取属性名：本仓成员名恰好等于大写 value，
    按名字比会在「将来有人写 `NEW = "other"`」时静默错配。成员名不在枚举里让它 KeyError 抛出去——
    折成 None 会把 `enqueue(kind=JobKind.TYPO)` 记成「一处非字面量排点」，红在不相干的断言上。
    """
    if not (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)):
        return None
    if node.value.id != _KIND_SYMBOL:
        return None
    return JobKind[node.attr].value


def _scan_function(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
) -> tuple[frozenset[str], bool, list[str], frozenset[str]]:
    """看一个模块级函数（含其闭包）的体内**直接**出现了什么。

    `ast.walk` 一并覆盖嵌套的 `handle`——真正的排点都写在闭包里，只看函数体第一层会数出零。
    返回四样：字面量排出的 kind、是否调了派发、非字面量排点的表达式原文、调用到的名字集合。
    """
    produced: set[str] = set()
    dispatched = False
    stray: list[str] = []
    names: set[str] = set()
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        callee = _callee_name(node)
        if callee is None:
            continue
        names.add(callee)
        if callee == _DISPATCH_FUNCTION:
            dispatched = True
        if callee != _ENQUEUE_FUNCTION:
            continue
        keyword = next((item for item in node.keywords if item.arg == "kind"), None)
        if keyword is None:  # pragma: no cover - `enqueue` 的 kind 是必填参数
            continue
        resolved = _job_kind_name(keyword.value)
        if resolved is None:
            stray.append(ast.unparse(keyword.value))
        else:
            produced.add(resolved)
    return frozenset(produced), dispatched, stray, frozenset(names)


def _resolve(facts: _Facts, importer: str, callee: str) -> _Key | None:
    """同文件优先，其次沿 import 绑定找定义；包的 re-export 经 `__init__.py` 再跳一次。

    BFS 而不是只看一层：`from ..services.indexing import vectorize_version` 指的是
    `services/indexing/__init__.py` 里的一条 re-export，真定义在 `vectorize.py`。只跟一层会把
    这条边丢掉——**边丢了不报错，只是可达集少一格**。每一步都是代码里真写着的一条 import，
    所以宁可多走也不按名字猜。
    """
    if (importer, callee) in facts.funcs:
        return (importer, callee)
    pending = [importer]
    seen = {importer}
    while pending:
        module = pending.pop()
        bound = facts.imports.get(module, {}).get(callee)
        if bound is None:
            continue
        candidates = [bound]
        if bound.endswith(".py"):
            init = f"{bound[: -len('.py')]}/__init__.py"
            if init in facts.modules:
                candidates.append(init)
        for target in candidates:
            if (target, callee) in facts.funcs:
                return (target, callee)
            if target not in seen:
                seen.add(target)
                pending.append(target)
    return None


def _load() -> _Facts:
    """一次读完 `src/kb/**/*.py`，建出 `_Facts` 那七张表。

    只收**模块级**函数作为节点：闭包由父函数的 `ast.walk` 覆盖，把 `handle` 单列会让
    「它排了什么」出现两份互不相干的答案。边走 `_resolve`：解不出定义的名字（`session.execute`
    这类外部件，以及装饰器）就不建边，不另立一本「失踪名」账——那本账的绝大多数成员本来就该
    失踪，读数没有信息量，而「遍历有没有真跑起来」由探针自检按出边总数判。
    """
    modules: dict[str, ast.Module] = {}
    funcs: dict[_Key, ast.FunctionDef | ast.AsyncFunctionDef] = {}
    imports: dict[str, dict[str, str]] = {}
    for path in sorted(_SRC_ROOT.rglob("*.py")):
        rel = path.relative_to(_SRC_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        modules[rel] = tree
        for node in ast.walk(tree):
            # 缩进为 0 才算节点：`ast.walk` 把闭包里的 `handle` 也带出来，那些属于外层函数
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.col_offset == 0:
                funcs[(rel, node.name)] = node
        bound: dict[str, str] = {}
        for node in tree.body:
            if not isinstance(node, ast.ImportFrom):
                continue
            target = _relative_target(rel, node)
            if target is None:
                continue
            for alias in node.names:
                bound[alias.asname or alias.name] = target
        imports[rel] = bound
    staged = _Facts(
        modules=modules,
        funcs=funcs,
        imports=imports,
        kinds={},
        dispatchers=frozenset(),
        edges={},
        stray={},
    )
    kinds: dict[_Key, frozenset[str]] = {}
    dispatchers: set[_Key] = set()
    stray: dict[_Key, str] = {}
    edges: dict[_Key, frozenset[_Key]] = {}
    for key, fn in funcs.items():
        produced, dispatched, here_stray, names = _scan_function(fn)
        if produced:
            kinds[key] = produced
        if dispatched:
            dispatchers.add(key)
        for expression in here_stray:
            stray[key] = expression
        linked: set[_Key] = set()
        for callee in names:
            linked_target = _resolve(staged, key[0], callee)
            if linked_target is not None and linked_target != key:
                linked.add(linked_target)
        edges[key] = frozenset(linked)
    return _Facts(
        modules=modules,
        funcs=funcs,
        imports=imports,
        kinds=kinds,
        dispatchers=frozenset(dispatchers),
        edges=edges,
        stray=stray,
    )


@lru_cache(maxsize=1)
def _facts() -> _Facts:
    """缓存一次全树解析。用例只读源码不写，所以缓存藏不住任何变化。"""
    return _load()


def _registry() -> dict[str, _Key]:
    """`build_handlers` 返回的字典：kind value → handler 构造函数的节点 `(文件, 名字)`。

    注册表只从入口层的字面量字典读，不从测试里再抄一份 kind 清单——抄来的那份是第二真值源，
    注册表改了它不会跟着改（`EXPECTED_UNCLAIMED` 正有这个毛病：它红的是数量不是形状）。
    """
    tree = _facts().modules[_WORKER_ENTRY]
    fn = next(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == _REGISTRY_FUNCTION
        ),
        None,
    )
    assert fn is not None, f"找不到 {_REGISTRY_FUNCTION}()"
    table = next(
        (
            node.value
            for node in ast.walk(fn)
            if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict)
        ),
        None,
    )
    assert table is not None, f"{_REGISTRY_FUNCTION} 没有返回字典字面量"
    out: dict[str, _Key] = {}
    for key, value in zip(table.keys, table.values, strict=True):
        rendered = "<字典展开（**kwargs）>" if key is None else ast.unparse(key)
        kind = _job_kind_name(key) if key is not None else None
        assert kind is not None, f"注册表键不是 JobKind 字面量：{rendered}"
        builder = _callee_name(value) if isinstance(value, ast.Call) else None
        assert builder is not None, f"{kind} 的注册值不是构造函数调用"
        origin = next((rel for rel in _facts().modules if (rel, builder) in _facts().funcs), None)
        assert origin is not None, f"{builder} 在 src/kb 下没有定义"
        out[kind] = (origin, builder)
    return out


def _registered() -> dict[str, str]:
    """kind value → handler 来源文件（`_registry()` 的投影，给按文件比较的几条用）。"""
    return {kind: origin for kind, (origin, _) in _registry().items()}


def _roots(facts: _Facts) -> frozenset[_Key]:
    """调用图的根：注册表里那五个构造函数节点 + 受理入口的模块级公有函数。

    刻意**不**把 hop 模块的全部模块级函数当根：`_queue_chunk` 之所以算数，是因为
    `build_parse_handler` 走得到它。把整模块拉进根集等于退回文件级探针——那正是注入 I2
    要杀的形状（实测：文件级探针 7 条全绿）。
    """
    roots = set(_registry().values())
    for rel in _ENTRY_FILES:
        for node in facts.modules[rel].body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name.startswith("_"):  # 私有函数不是入口，够不着就不算排点
                continue
            roots.add((rel, node.name))
    return frozenset(roots)


def _reachable(facts: _Facts) -> set[_Key]:
    seen: set[_Key] = set()
    pending = list(_roots(facts))
    while pending:
        here = pending.pop()
        if here in seen:
            continue
        seen.add(here)
        pending.extend(facts.edges.get(here, ()))
    return seen


def _producing_keys(facts: _Facts) -> set[_Key]:
    """从根走得到的排点函数（含「调了派发」这一族）。节点而不是文件——投影会藏形状。"""
    return {key for key in _reachable(facts) if facts.kinds.get(key) or key in facts.dispatchers}


def _produced_files(facts: _Facts) -> dict[str, set[str]]:
    """kind value → 可达排点所在文件集。与 `_PRODUCERS` 同形状。"""
    out: dict[str, set[str]] = {}
    for key in _producing_keys(facts):
        for kind in facts.kinds.get(key, frozenset()):
            out.setdefault(kind, set()).add(key[0])
        if key in facts.dispatchers:
            out.setdefault(_INDIRECT_KIND, set()).add(key[0])
    return out


# ---------------------------------------------------------------------------
# 1. 完备：每一员都被点名
# ---------------------------------------------------------------------------


def test_every_job_kind_is_either_registered_or_exempt() -> None:
    """每一员 kind 都要落到两堆之一：注册表里的与 `_WITHOUT_HANDLER` 点名的，不许有第三种。

    这里刻意不写「几员」——数量由 `JobKind` 与两张清单现算，写进散文就多一处要跟着改的账
    （口径同 `rules/http-entry.md` 那条「散文不写端点总数」）。

    挡住的是「往 `JobKind` 加一员就当它自然被照顾到了」。加枚举而不注册不排点，运行时的表现
    与步 K 之前一模一样（job 在 pending 里烂掉且没人报），而这次连启动块都不提它——那块按
    「全部 kind 减去已注册的」算，从没被排出来过的新 kind 压根不在它的视野里。
    """
    registered = set(_registered())
    unaccounted = {item.value for item in JobKind} - registered - _WITHOUT_HANDLER
    assert unaccounted == set(), f"这些 kind 既没注册也没被点名：{sorted(unaccounted)}"
    assert registered & _WITHOUT_HANDLER == set(), "豁免集里的成员竟有 handler"


# ---------------------------------------------------------------------------
# 2. 注册 ⇒ 有可达的生产者
# ---------------------------------------------------------------------------


def test_every_registered_kind_has_a_producer() -> None:
    """接进注册表的每一格都必须有人排它，且那个排点**从根走得到**。本文件存在的理由。

    与 `EXPECTED_UNCLAIMED` 的分工是镜像的：那块红「排了没人领」，这条红「有人能领却没人排」。
    前者运维看得见（启动块打印），后者全仓没有一处会说话——`claim_next_jobs` 只是永远领不到，
    handler 一次都不跑，日志干净得像没活干。

    一格都不豁免：`_WITHOUT_HANDLER` 只服务于反方向（断言 3）。「注册了却排不出来」没有正当理由——
    真要留半接线状态，正确动作是先别注册。`hop_acl` 自己排不出东西（它是链路终点）不构成反例：
    这条只要求「有人排 ACL_RECOMPUTE」，那由 `hop_index` 与受理层满足。
    """
    produced = set(_produced_files(_facts()))
    missing = sorted(set(_registered()) - produced)
    assert missing == [], f"注册了但没有任何可达的生产者：{missing}"


# ---------------------------------------------------------------------------
# 3-4. 表 ↔ 代码，两个方向
# ---------------------------------------------------------------------------


def test_every_produced_kind_is_registered() -> None:
    """排得出来的每一员都必须在注册表里，否则那些 job 只在库里堆着。

    这条是「注册数不是 handler 数」那个中间态的闸：五份 hop 都写完而注册表只装两格时，另外三格
    的 job 会被受理与上一跳照常排出来。半接线比不接线难查，因为**排点侧看起来一切正常**——
    回执里有 `job_id`，库里真有那一行，只有永远不动的 status 是线索。
    """
    stranded = sorted(set(_PRODUCERS) - set(_registered()) - _WITHOUT_HANDLER)
    assert stranded == [], f"排得出来但没人领：{stranded}"
    also = sorted(set(_produced_files(_facts())) - set(_registered()) - _WITHOUT_HANDLER)
    assert also == [], f"代码排得出来但没注册（表也没记，等于两处同时漂）：{also}"


def test_the_producer_table_matches_the_code_file_by_file() -> None:
    """表与可达实测逐文件对拍，两个方向都红：表写了而排点断了 / 代码新排一处而表没写。

    为什么不直接只测 AST：可达探针只认 `enqueue(kind=JobKind.X)` 这种字面量，认不出派发那一支
    产的是哪一员（那由计划表说话）。表是人写的意图、探针是机器读的事实，两者对拍才同时守住
    「意图还成立」与「事实没漂」。

    比的是**文件集**不是集合大小：两处排点对调在计数上看不出来，而那是彻头彻尾的断链。
    """
    actual = _produced_files(_facts())
    for kind in sorted(set(_PRODUCERS) | set(actual)):
        expected = set(_PRODUCERS.get(kind, frozenset()))
        assert actual.get(kind, set()) == expected, (
            f"{kind} 的排点文件集与表不符：实测 {sorted(actual.get(kind, set()))} vs 表 "
            f"{sorted(expected)}"
        )


def test_the_exempted_kinds_are_fully_unwired() -> None:
    """豁免必须是「两半都空」，不能是「一半空着、另一半藏在这张表里」。

    `_WITHOUT_HANDLER` 在断言 3 上是放行口，所以它自己要有闸：不在注册表（第 1 节已断）、
    不在 `_PRODUCERS`、可达探针读不出它的排点，且**全树任何位置**都不许出现它的字面量排点
    （包括不可达的）。否则「有生产者没 handler」这种最该红的形状会顺着放行口漏过去，而那条
    形状的表现正是本文件开头那一句：什么都不报。
    """
    facts = _facts()
    actual = _produced_files(facts)
    for kind in _WITHOUT_HANDLER:
        assert kind not in _PRODUCERS, f"{kind} 被豁免却仍登记了生产者"
        assert actual.get(kind, set()) == set(), f"{kind} 被豁免却被代码排出来"
        anywhere = {key[0] for key, produced in facts.kinds.items() if kind in produced}
        assert anywhere == set(), f"{kind} 出现了排点（哪怕不可达）：{sorted(anywhere)}"


# ---------------------------------------------------------------------------
# 5. 挂空的排点
# ---------------------------------------------------------------------------


def test_no_enqueue_site_hangs_off_the_call_graph() -> None:
    """任何函数体里只要排了 job，它自己就必须被根走得到。

    断言 2/3/4 读的都是「kind → 文件集」的**投影**，而投影藏形状：`_queue_chunk` 那行调用删掉以后
    文件仍在表里、CHUNK 仍算产出（`hop_chunk` 那边也排 CHUNK 时更是全绿）。这条把投影还原成节点：
    排点函数逐个点名，够不着就是死代码——它不会跑，也就不会报错，只让链路上留一个没人补的缺口。
          这正是本步实测到的那条 bug 的形状，注入复验见
      `docs/progress/p6-round2-readings.md` 的「步 K 的读数」。

    机制文件自身不在射程里：`workers/queue.py:enqueue` 不排任何 kind（它排调用方给的参数），
    `workers/dispatch.py` 排的是变量，由第 6 节两条单独管。
    """
    facts = _facts()
    live = _producing_keys(facts)
    hanging = sorted(
        f"{rel}:{name}"
        for (rel, name) in set(facts.kinds) | facts.dispatchers
        if (rel, name) not in live
    )
    assert hanging == [], f"这些排点函数没人调用（等于没写）：{hanging}"


# ---------------------------------------------------------------------------
# 6. 间接生产者：派发
# ---------------------------------------------------------------------------


def test_the_dispatch_call_sites_are_exactly_four() -> None:
    """`dispatch_acl_change` 在生产代码里只有四个调用点，分布在三个文件、三种身份。

    这是 `_PRODUCERS[_INDIRECT_KIND]` 的节点版对应物，也是「排 ACL 作业只有本模块一个入口」
    （`rules/acl.md`）在调用侧的清点：多一个入口等于多一份「什么时候该重刷主体集」的判据。
    四处各自的身份——`intake.accept_upload` 排首版主体集（步 B，没有它 EMBED 必 409 至死）、
    `hop_index` 排激活后的重写（步 I）、`grants.add_grant` / `grants.revoke_grant` 排
    `GRANT_ADDED` / `GRANT_REVOKED`（步 Q，**改授权那一侧的第一个生产者**：在它之前
    `acl_grant` 有表有形零写者，「写了 grant 但主体永远召不回」这条根本无处发生）。

    第四处之后这条不再是「2 + 2 个 hop」的形状，而是**两个文件各两处**——`grants.py` 那一对
    刻意分开数，因为「加与撤共用一个派发点」是错的形状：两者的 trigger 不同，合并成一个函数
    就等于把幂等键的 `batch` 段（`grant:{grant_id}`）与前后态判定搅在一起。
    剩下的第四类触发点（P7 通讯录回调）属后续轮，届时这条要连带改，`docs/api.md` 与
    `rules/acl.md` 的叙述也得跟着走。

    顺带它是探针的存在证明之一：`dispatchers` 非空说明 `ast.walk` 真的走进了闭包
    （hop 那两处的调用写在 `handle` 里，不在模块级第一层）。
    """
    facts = _facts()
    sites = {f"{rel}:{name}" for (rel, name) in facts.dispatchers}
    assert sites == {
        "services/acl/grants.py:add_grant",
        "services/acl/grants.py:revoke_grant",
        "services/ingest/intake.py:accept_upload",
        "workers/hop_index.py:build_index_handler",
    }, f"派发调用点与本轮交付不符：{sorted(sites)}"
    assert (_DISPATCH_MODULE, _DISPATCH_FUNCTION) in _reachable(facts), "派发机制不在可达集里"


def test_the_only_non_literal_enqueue_is_in_dispatch() -> None:
    """全仓 `enqueue(kind=<非字面量>)` 只有一处，且就是 `dispatch_acl_change`。

    可达探针靠「字面量 `JobKind.X`」认排点。若有人在别处写 `enqueue(kind=some_variable)`，
    那一处对断言 2/3/4/5 **完全隐形**——不是漏报一个 kind，而是凭空多出一条没人登记的生产边。
    这条把「隐形」这个类别本身封住：只允许一个成员，就是那个已由上两条交代过去向的间接生产者。
    """
    stray = {f"{rel}:{name} = {expr}" for (rel, name), expr in _facts().stray.items()}
    assert stray == {f"{_DISPATCH_MODULE}:{_DISPATCH_FUNCTION} = kind"}, (
        f"出现了未登记的间接排点：{sorted(stray)}"
    )


def test_dispatch_only_ever_queues_acl_recompute() -> None:
    """间接生产者只产一员：计划表里非空的 `job_kind` 必须全是 `ACL_RECOMPUTE`。

    上一条承认了「AST 读不出 `kind=kind`」，这条补回那个缺口。哪天有人给某个触发点配一条
    `REINDEX_ALL` 计划，`dispatch_acl_change` 就多产一员，而注册表、生产者表、启动块一处都不提它
    （三者读的都是字面量或表）。这里读**运行时那张表**：计划表本来就以对象形式存在于
    `services/acl/recompute.py`，按 AST 扫等于把它的语义重抄一遍——那才是真会漂的东西。
    """
    from kb.services.acl import AclTrigger, plan_for

    kinds = {plan_for(item).job_kind for item in AclTrigger}
    assert kinds - {None} == {JobKind.ACL_RECOMPUTE}, f"派发还会排出别的 kind：{kinds}"


# ---------------------------------------------------------------------------
# 7. 可达闭包：从受理入口走得到注册表每一格
# ---------------------------------------------------------------------------


def test_every_registered_kind_is_reachable_from_intake() -> None:
    """沿「注册格 → 该 handler 那一跳排出的 kind」做闭包，每一格都得从受理入口走得到。

    断言 2 只保证「每格有人排」，可排它的那一位自己可能不可达——两条 hop 互为下游形成一个没人
    进得去的环，表、注册、可达三样全对得上，链子是死的。今天的实测形状：
    `intake → PARSE → CHUNK → EMBED → INDEX →（hop_index 派发）ACL_RECOMPUTE`，五格全在闭包里。

    边退回**文件级**是有意的：断言 4 已逐文件钉过排点归属、断言 5 已逐个钉过排点不挂空，
    这一条要的只是拓扑，再引一份函数级真值源只会多一处可漂。
    """
    produced_by_file: dict[str, set[str]] = {}
    for kind, files in _PRODUCERS.items():
        for rel in files:
            produced_by_file.setdefault(rel, set()).add(kind)
    edges = {kind: produced_by_file.get(rel, set()) for kind, rel in _registered().items()}
    reachable: set[str] = {
        kind for rel in _ENTRY_FILES for kind in produced_by_file.get(rel, set())
    }
    pending = list(reachable)
    while pending:
        for nxt in edges.get(pending.pop(), set()):
            if nxt not in reachable:
                reachable.add(nxt)
                pending.append(nxt)
    unreachable = sorted(set(_registered()) - reachable)
    assert unreachable == [], f"从受理入口走不到的注册格：{unreachable}"


# ---------------------------------------------------------------------------
# 8. 探针自检
# ---------------------------------------------------------------------------


def test_the_probe_actually_reads_the_tree() -> None:
    """一份按 AST 的守卫**失效时是安静的**：glob 写错、相对 import 解错一层、函数改成嵌套定义，
    都会让可达集变空，于是断言 2 退化成「空集减空集」，而全仓最响的那条门禁就此恒绿。

    这里断的是探针**看到了东西**，不是链路的形状——所以它红的时候修的是本文件。四样各自对应一种
    静默失效：源树没读到 / 排点扫描没跑起来 / 调用图是空的 / 根集塌了。
    """
    facts = _facts()
    assert len(facts.modules) > 100, f"只扫到 {len(facts.modules)} 个源文件：_SRC_ROOT 或 glob 漂了"
    assert len(facts.funcs) > 400, f"只认出 {len(facts.funcs)} 个模块级函数"
    assert sum(1 for value in facts.edges.values() if value) > 50, "调用图没有出边：`_resolve` 挂了"
    assert facts.kinds and facts.dispatchers, "一个排点都没扫到：字面量或派发常量漂了"
    assert len(_roots(facts)) >= 6, f"根集塌了：{len(_roots(facts))} 个"
    registered = set(_registry())
    assert registered >= set(_PRODUCERS) - _WITHOUT_HANDLER, "注册表读出来的键集比生产者表还小"


def test_the_producer_table_has_no_ghost_files() -> None:
    """表里写的每个文件都得真存在，且里面真有一个排点函数。

    路径写错不报错：`_produced_files` 只会算出一个空集，于是断言 4 把它报成「表与实测不符」——
    红是红了，红话却指向不相干的 kind。这条先把它判成「那个文件根本没有排点」，指回真正的成因。
    """
    facts = _facts()
    files = {key[0] for key in facts.kinds} | {key[0] for key in facts.dispatchers}
    for kind, listed in _PRODUCERS.items():
        for rel in listed:
            assert rel in facts.modules, f"{kind} 的生产者文件不存在：{rel}"
            assert rel in files, f"{kind} 的生产者 {rel} 里没有任何排点函数"
