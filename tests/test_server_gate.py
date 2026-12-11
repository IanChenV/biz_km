"""`tests/server_gate.py` 的三条判据，以及「服务端模块都走这一个闸」的结构断言。

本文件**不受门控**：它测的是门控本身，如果它也跟着 skip，清单 20 就成了一个从不执行的一次性
断言。默认 `make test` 必须跑到它。

三条判据对应三种「看起来正常」：

1. 旗标缺失 → `Skipped`（我们的）而不是 `Failed`：门禁不能依赖容器在跑。
2. 旗标在而地址空 → 导入期**抛**。这一支被写坏成 skip 时，服务端欠账会静默变成「本轮没红」，
   R4 要挡的就是它。红落在哪一段是实测出来的（collection error 而**不是** failure，见
   `test_the_readiness_gap_breaks_the_whole_run`）——这条不只是措辞：把它写成 failure 的
   人会去找异常基类，而基类在这条路径上根本不改变形状。
3. 两者齐备 → 放行。只判「键存在」不判「值非空」的话，`MILVUS_URI=` 会让 `open_client`
   退回 Lite，断言全在错误的后端上跑。

结构断言（`test_every_server_module_routes_through_the_shared_gate`）挡的是另一种漂移：
有人在新的 `*_server.py` 里自己拼一遍 `if RUN_INTEGRATION != 1: pytest.skip(...)`，
那个文件就永远不会因为「地址没配」而红，而它的名字看起来和别的服务端用例一样。
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from server_gate import SERVER_SKIP_REASON, ServerNotReadyError, module_gate

TESTS_DIR = Path(__file__).resolve().parent
SERVER_SUFFIX = "_server.py"
#: 实测（2026-12-11）：收集中断的退出码是 2，而「用例跑完但有失败」是 1。写成 `!= 0`
#: 就分不清这两种红，而后者恰恰说明门控没挡在收集之前
EXIT_INTERRUPTED_BY_COLLECTION_ERROR = 2
#: 本轮交付的两条。写成字面量而不是「 glob 到了几个」，是为了让「文件被删掉」也看得见——
#: 删一个服务端用例与写一个不受门控的服务端用例，对门禁的影响是同一件事：欠账静默消失
EXPECTED_SERVER_MODULES = ("test_consistency_window_server.py", "test_index_reconcile_server.py")


# --- 判据 1：旗标缺失必须 skip，不是失败 --------------------------------------


@pytest.mark.parametrize("flag", [None, "", "0", "true", "yes"])
def test_a_missing_or_wrong_flag_skips_instead_of_failing(flag: str | None) -> None:
    """`RUN_INTEGRATION=1` 是唯一放行值。

    把 "true" / "yes" 也算放行是常见的「好心」，但那会让 `RUN_INTEGRATION=true` 这种敲错的
    命令行真的去连一个没起的容器，报错形状变成 ConnectionError 而不是「你没开集成」。
    """
    with pytest.raises(pytest.skip.Exception) as excinfo:  # type: ignore[attr-defined]
        module_gate(flag=flag, milvus_uri="http://127.0.0.1:19530")
    assert SERVER_SKIP_REASON in str(excinfo.value)


def test_the_skip_is_a_module_level_skip_not_a_per_test_one() -> None:
    """skip 必须带 `allow_module_level=True`。

    漏掉这个参数时，在 import 期调用 `pytest.skip()` 抛的是
    `Skipped(...)` 但 pytest 会连带报「skip() called outside of a test」的告警并按收集错误处理，
    摘要里看到的是 error 而不是 skipped 计数——运维会去查环境，而真相只是没开旗标。
    """
    source = (TESTS_DIR / "server_gate.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "skip"
    ]
    assert len(calls) == 1, f"门控里应只有一处 pytest.skip，实际 {len(calls)} 处"
    keywords = {str(kw.arg) for kw in calls[0].keywords}
    assert "allow_module_level" in keywords, "服务端 skip 必须是 module 级"


# --- 判据 2：旗标在而地址缺失必须失败 ------------------------------------------


@pytest.mark.parametrize("milvus_uri", ["", "   ", "\t"])
def test_the_gate_fails_when_the_flag_is_on_but_the_uri_is_blank(milvus_uri: str) -> None:
    """清单 20 的正身：`RUN_INTEGRATION=1` 而 `MILVUS_URI` 空 → 导入期抛，不是 skip。

    三种空白都算：`MILVUS_URI=" "` 过得了「键存在性」判定，却在 `open_client` 里被
    `strip()` 成空串而退回 Lite 分支。判据取 strip 后的真值，与连接层看到的是同一个。
    """
    with pytest.raises(ServerNotReadyError) as excinfo:
        module_gate(flag="1", milvus_uri=milvus_uri)
    # 报错要能自我说明：只看这行的人得知道是「前置没起」，不是「断言失败」
    assert "MILVUS_URI" in str(excinfo.value)
    assert "Lite" in str(excinfo.value)


def test_the_readiness_gap_is_our_own_check_and_never_a_skip() -> None:
    """`ServerNotReadyError` 是 `AssertionError` 子类，且**不是** pytest 的 skip 异常后代。

    后半个断言才是这一支的重点：`pytest.skip.Exception` 继承 `BaseException` 而**不**是
    `Exception`，任何「顺手 `except Exception` 兜一层」的代码都兜不住它，它一路往上就是
    「这一轮没跑」；而它一旦被接进 `except BaseException` 或某个收集钩子，`ServerNotReadyError`
    就可能重新退化成 skip。M7 变异（把「旗标在而地址缺」改回 skip）由上一条用例挡住，
    这条挡的是它的另一种写法——换一棵仍会「算作没跑」的异常树。

    继承 `AssertionError` 的理由**不是**「pytest 会把它报成 failure」：实测在模块导入期
    抛异常时，无论基类是 `AssertionError` 还是 `RuntimeError`，摘要都是
    `ERROR collecting` + `Interrupted: 1 error during collection`、退出码 2（两种基类
    逐行同形）。留这个基类只在门控日后被移进 fixture / 测试体时才有效果。
    """
    assert issubclass(ServerNotReadyError, AssertionError)
    assert not issubclass(ServerNotReadyError, pytest.skip.Exception)  # type: ignore[attr-defined]


def test_the_readiness_gap_breaks_the_whole_run(tmp_path: Path) -> None:
    """清单 20 的端到端那一半：真跑一个「旗标在而地址缺」的服务端模块，整轮必须红。

    上面那些用例都只在函数级调 `module_gate`，验的是判据；**「模块导入期抛」到 pytest 摘要
    之间还有一层**——收集中断。R4 要拦的形状是「`RUN_INTEGRATION=1` 却没跑，摘要里只是
    没红」，而那一层断的是 process 退出码与非零输出，函数级断言替不了它。

    走子进程与 `tests/test_agent_tool.py:1004` 同一口径：`pytest.main()` 在同一进程里跑会
    把当前会话的插件、`addopts` 与 `sys.path` 一起带进去，测的就不是「一个干净的
    `*_server.py`」。探针里放一条 `assert False` 的用例，是为了区分两种红：
    **收集中断**（本条要的，那条用例根本没被执行）与「用例跑完了但失败」
    （退出码 1，摘要里是 failures）——只断「非零」的话，后者也算过。
    """
    probe = tmp_path / "test_an_unreachable_server_module.py"
    probe.write_text(
        "from server_gate import module_gate\n"
        "\n"
        "module_gate(flag='1', milvus_uri='')\n"
        "\n"
        "\n"
        "def test_a_body_that_must_never_run() -> None:\n"
        "    raise AssertionError('探针正文被执行了：门控没有挡在收集之前')\n",
        encoding="utf-8",
    )

    outcome = subprocess.run(
        [sys.executable, "-m", "pytest", str(probe), "-q", "--no-header", "-p", "no:cacheprovider"],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(tmp_path),
        env={"PYTHONPATH": str(TESTS_DIR), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"},
    )

    combined = outcome.stdout + outcome.stderr
    assert outcome.returncode == EXIT_INTERRUPTED_BY_COLLECTION_ERROR, combined
    assert "ServerNotReadyError" in combined, combined
    assert "Interrupted" in combined, combined
    assert "must_never_run" not in combined, combined
    assert "skipped" not in combined.lower(), f"这一支退化成 skip 了：{combined}"


# --- 判据 3：两者齐备才放行 ----------------------------------------------------


@pytest.mark.parametrize("milvus_uri", ["http://127.0.0.1:19530", "  http://host:19530  "])
def test_the_gate_passes_when_the_prerequisite_is_in_place(milvus_uri: str) -> None:
    assert module_gate(flag="1", milvus_uri=milvus_uri) is None


# --- 结构断言：所有 `*_server.py` 共用这一个闸 ---------------------------------


def test_every_server_module_routes_through_the_shared_gate() -> None:
    """每个 `*_server.py` 必须调用 `module_gate`，且**不得**自带 skip。

    按 AST 数调用而不是按子串搜源码：`SERVER_SKIP_REASON` 这句话本身含有「skip」字样，
    按文本数会把注释与常量算成违规（与 `tests/test_workers_claim.py` 的事务配额同一口径）。
    """
    present = sorted(path.name for path in TESTS_DIR.glob(f"*{SERVER_SUFFIX}"))
    for name in EXPECTED_SERVER_MODULES:
        assert name in present, f"缺少服务端用例 {name}（本轮交付的两条服务端欠账）"

    for name in present:
        tree = ast.parse((TESTS_DIR / name).read_text(encoding="utf-8"))
        called = {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        skipped = {
            node.func.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        }
        assert "module_gate" in called, f"{name} 未走共享门控"
        assert "skip" not in skipped, f"{name} 自己拼了 skip，绕过了「旗标在而前置缺失要失败」"
        assert "importorskip" not in skipped, f"{name} 用 importorskip 静默跳过服务端断言"


@pytest.mark.parametrize("suffix", ["_mysql.py", "_server.py"])
def test_each_prerequisite_suffix_has_files(suffix: str) -> None:
    """两个「按前置分文件」的后缀各自都得有用例。

    它们共用同名旗标 `RUN_INTEGRATION` 而前置完全不同（真 MySQL 8.4 / 真 Milvus standalone），
    所以对照表住在 CLAUDE.md。这条挡的是另一半：某个后缀被登记了而用例被删光——那族欠账
    其实没清，文档却还留着「已实测」。名字挡住，内容留给各自的门控。
    """
    assert list(TESTS_DIR.glob(f"*{suffix}")), f"后缀 {suffix} 已登记却没有任何用例"
