"""`request_id` 一路传到底的**调用点**清点（任务 3 的 U1，2026-12-24）。

为什么这条必须是静态闸而不是行为用例：这一族漏传的表现是「作业行的 `request_id` 永远 NULL」——
不报错、不红、不影响任何终态，只有拿 id 找回一条链时才发现它从来不存在。行为用例只能验
「已经接上的那几处接对了」，验不出「新长出来的第九处没接」；而新长出来的那一处恰恰是
未来某个人加排点时的默认结局（`enqueue` 的 `request_id` 有签名默认值 `None`，漏传就是静默通过）。
所以清点按 AST 扫全树、按 `(文件, 函数, 被调名)` 点名，**加一处它就红**——与
`tests/test_job_chain_closed.py` 的派发调用点清单同一族做法。

三张断言各挡一种坏法，少一张其余退化成装饰：

1. **清单对拍**：九处排点 + 三处端点，一处不多一处不少。新增调用点未登记 ⇒ 红。
2. **关键字在场**：每一处都真传了 `request_id=`。删掉那一行（留着函数定义、留着形参）⇒ 红，
   这正是行为用例全绿而链已断的那一发。
3. **传的是引用不是字面量**：挡 `request_id=None` 这种「接线了但永远 NULL」的形状——
   它在断言 2 上绿，而它与漏传在库里逐字同形。

**不证的事**：传下去的**值**对不对（`job.request_id` 还是 `actor.request_id` 还是别的什么）——
那是行为档的事，在 `tests/test_workers_{parse,chunk,handlers,index}.py` 的继承用例与
`tests/test_api_documents.py` 的端点用例里。本文件只保证「这一路上没有断口」。
"""

from __future__ import annotations

import ast
import dataclasses
from collections.abc import Callable
from pathlib import Path

_SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "kb"

#: 排作业的入口。`dispatch_acl_change` 也在清单里因为它自己再调 `enqueue`——
#: 透传位断在这一跳，四档触发点排出的作业就全部 NULL，而四个调用方看起来都传对了。
_QUEUE_CALLEES = frozenset({"enqueue", "dispatch_acl_change"})

#: HTTP 端点调的服务层入口（0010 起收 `request_id` 形参）。端点漏传 ⇒ 服务层拿到签名默认值
#: `None`，于是整条链从第一跳起就是空的，而 `ActorContext.request_id` 明明非空。
_ENTRY_CALLEES = frozenset({"accept_upload", "add_grant", "revoke_grant"})

_KW = "request_id"

#: 九处排点，按 `(相对 src/kb 的文件, 模块级函数, 被调名)` 点名。闭包算进父函数
#: （四跳的排点都写在 `handle` 里，与 `test_job_chain_closed.py` 同一归属口径）。
_EXPECTED_QUEUE_SITES: frozenset[str] = frozenset(
    {
        # 导入链四跳：每一跳排下一跳时继承上游那一行的 id（worker 侧没有请求上下文）
        "workers/hop_parse.py:_queue_chunk:enqueue",
        "workers/hop_chunk.py:_queue_embed:enqueue",
        "workers/hop_embed.py:_queue_index:enqueue",
        # INDEX 再排一条别的族，且继承的不是自己这一跳的
        "workers/hop_index.py:build_index_handler:dispatch_acl_change",
        # 派发层自己是唯一的 `enqueue(kind=<变量>)`，它是链上「透传」而不是「来源」的一格
        "workers/dispatch.py:dispatch_acl_change:enqueue",
        # 受理层：两条作业（PARSE 与 ACL_RECOMPUTE）带同一枚 id
        "services/ingest/intake.py:accept_upload:enqueue",
        "services/ingest/intake.py:accept_upload:dispatch_acl_change",
        # 授权写端一对，与 grant 写入同事务派发
        "services/acl/grants.py:add_grant:dispatch_acl_change",
        "services/acl/grants.py:revoke_grant:dispatch_acl_change",
    }
)

#: 三处端点：`actor.request_id` 进服务层的唯一接缝（身份永不来自客户端自报，见规矩 19）
_EXPECTED_ENTRY_SITES: frozenset[str] = frozenset(
    {
        "api/documents.py:upload_document:accept_upload",
        "api/acl.py:create_document_grant:add_grant",
        "api/acl.py:delete_document_grant:revoke_grant",
    }
)


@dataclasses.dataclass(frozen=True)
class _Site:
    """一处调用的两个事实：关键字在不在场、传进去的是不是字面量。"""

    passed: bool
    literal: bool


def _module_functions(module: ast.Module) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [
        node for node in module.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]


def _callee_name(call: ast.Call) -> str | None:
    """裸名与属性调用都认（`queue.enqueue(...)` 是一种真实写法，只认裸名会漏）。"""
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _call_sites() -> dict[str, list[_Site]]:
    """扫全树，返回 `{文件:函数:被调名: [每一处调用的形状]}`。

    只认**模块级**函数为节点，闭包由父函数的 `ast.walk` 覆盖——把 `handle` 单列会让同一函数
    的两处调用分到两个键上，而键集对拍要的是「谁写的这一行」。
    """
    sites: dict[str, list[_Site]] = {}
    wanted = _QUEUE_CALLEES | _ENTRY_CALLEES
    for path in sorted(_SRC_ROOT.rglob("*.py")):
        rel = str(path.relative_to(_SRC_ROOT))
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:  # pragma: no cover - 源码树不可能到这里
            raise AssertionError(f"探针解析不了 {rel}：它红的时候要先修探针") from None
        for fn in _module_functions(tree):
            for node in ast.walk(fn):
                if not isinstance(node, ast.Call):
                    continue
                callee = _callee_name(node)
                if callee not in wanted:
                    continue
                keyword = next((item for item in node.keywords if item.arg == _KW), None)
                sites.setdefault(f"{rel}:{fn.name}:{callee}", []).append(
                    _Site(
                        passed=keyword is not None,
                        literal=keyword is not None and isinstance(keyword.value, ast.Constant),
                    )
                )
    return sites


def _keys_where(sites: dict[str, list[_Site]], predicate: Callable[[_Site], bool]) -> list[str]:
    return sorted(key for key, calls in sites.items() if any(predicate(call) for call in calls))


def test_the_inventory_names_every_production_site() -> None:
    """清点认出的键集 == 十二处（九排点 + 三端点），逐字点名。

    这条同时是**探针的存在证明**：glob 漂了、`_SRC_ROOT` 指错、函数改成嵌套定义，都会让键集变空，
    而空集对一张十二格的表是红不是静默绿——与 `test_job_chain_closed.py` 那条自检同一取舍。
    """
    sites = _call_sites()
    queue = {key for key in sites if key.rsplit(":", 1)[1] in _QUEUE_CALLEES}
    entry = {key for key in sites if key.rsplit(":", 1)[1] in _ENTRY_CALLEES}
    assert queue == _EXPECTED_QUEUE_SITES, f"排作业调用点与本轮交付不符：{sorted(queue)}"
    assert entry == _EXPECTED_ENTRY_SITES, f"服务层入口调用点与本轮交付不符：{sorted(entry)}"


def test_every_queuing_site_passes_a_request_id() -> None:
    """十二处每一处都写了 `request_id=`。删掉任意一行（留着形参与定义）这一条点名它。

    漏传一处的代价分两种：端点那三处是「整条链从源头就是 NULL」，worker 那四处是「链在中途断一节
    而后半截查不回来」——两者都不会让任何既有行为用例变红，故由本条钉。
    """
    missing = _keys_where(_call_sites(), lambda call: not call.passed)
    assert missing == [], f"这些调用点没有传 request_id：{missing}"


def test_no_site_passes_a_literal_request_id() -> None:
    """传进去的必须是个引用，不能是 `None` 或任何常量串。

    「接了线但恒传 None」在库里与漏传逐字同形（NULL），在断言「关键字在场」上却是绿的——
    按 CLAUDE.md 规矩 10，这两种成因不许互相顶替，所以分开一条判。真要写「没有请求上下文」
    的通路（0010 之前的历史行、一次性 CLI），它走的是形参默认值而不是显式塞一个常量。
    """
    literal = _keys_where(_call_sites(), lambda call: call.literal)
    assert literal == [], f"这些调用点把 request_id 写成了字面量：{literal}"
