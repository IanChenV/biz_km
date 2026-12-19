"""`tests/server_gate.py` 的三条判据，以及「服务端模块都走这一个闸」的结构断言。

本文件**不受门控**：它测的是门控本身，如果它也跟着 skip，清单 20 就成了一个从不执行的一次性
断言。默认 `make test` 必须跑到它。

三条判据对应三种「看起来正常」（2026-12-13 步 L 的 L2 之后，「抛」那一支的前置从一样变成
最多四样，判据的条数没变——一条链的三种形状不会因为前置变多而长出第四种）：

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
import inspect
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
#: 服务端欠账逐个点名，**不写条数**（口径见 `.claude/rules/http-entry.md` 末节：加一枚就红在
#: 计数句上，而那份红没有信息量——名单本身才是真值）。写成字面量而不是「glob 到了几个」，是为了
#: 让「文件被删掉」也看得见——删一个服务端用例与写一个不受门控的服务端用例，对门禁是同一件事。
#: 前置数不等：`test_mainline_stack_server.py`（2026-12-13 步 L）、`test_documents_flow_server.py`
#: （2026-12-15 步 AD）、`test_roster_flow_server.py`（2026-12-17 步 E'）与
#: `test_agent_flow_server.py`（2026-12-19 P8 第一轮格 6-B）要四样齐，另两处只看 `MILVUS_URI`。
#: **最后一枚是步 F' 补的，不是 E' 落的**：E' 建文件时上面那条结构断言**已经**覆盖了它
#: （`present` 按 glob 取，新文件必然被要求走 `module_gate`），所以门禁当场全绿——
#: 缺的是**反方向**那一半，而它是静默的：这份字面量管「删掉要看得见」，没点名就等于删掉看不见。
#: E' 两处登记都没做（本字面量与 rules 那张对照表），F' 一并补。canonical 在
#: `.claude/rules/evaluation.md`「测试后缀 ↔ 前置环境 ↔ 门控的对照表」那一节，
#: 口径句是那里那句「两处都点名、都不写条数」。
EXPECTED_SERVER_MODULES = (
    "test_consistency_window_server.py",
    "test_index_reconcile_server.py",
    "test_mainline_stack_server.py",
    "test_documents_flow_server.py",
    "test_roster_flow_server.py",
    "test_agent_flow_server.py",
)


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


# --- 判据 2 与 3 的延伸：一样前置扩到四样（步 L 的整链用例） ---------------------

READY_URI = "http://127.0.0.1:19530"
#: 三个**可选**前置对应的环境变量名。报错要报变量名，运维照着一行补齐即可，不必读源码。
#: 键是 `module_gate` 的 kwarg 名——两边同名不是巧合而是判据的一部分：漏配一个 kwarg
#: （比如把 `s3_access_key` 写成 `access_key`）会让 TypeError 冒充「前置没配」。
OPTIONAL_PREREQUISITES = {
    "mysql_password": "MYSQL_PASSWORD",
    "s3_access_key": "S3_ACCESS_KEY",
    "dashscope_api_key": "DASHSCOPE_API_KEY",
}


@pytest.mark.parametrize(("kwarg", "env_var"), sorted(OPTIONAL_PREREQUISITES.items()))
@pytest.mark.parametrize("blank", ["", "   ", "\t"])
def test_the_gate_fails_when_an_optional_prerequisite_is_passed_but_blank(
    kwarg: str, env_var: str, blank: str
) -> None:
    """传了就判，且判据与 `milvus_uri` 完全同一条（strip 后非空）。

    三种空白都必须拦，理由各不相同却没有一种长成「前置没配」这句话：

    - `MYSQL_PASSWORD` 空 ⇒ `mysql_sync_dsn` 拼出 `mysql+pymysql://kb:@host:3306/kb`，
      服务端回的是 1045（`using password: NO`）——一个凭据症状，不是配置症状。
    - `S3_ACCESS_KEY` 空 ⇒ `ObjectStoreConfig.from_settings` 在**构造期**抛 `ValueError`
      （低于服务端下限那条），装配根炸成一坨；更坏的一支是 RustFS 缺凭据只 WARN 并回落到
      内置账号（`rules/vectorstore.md`，2026-12-08 实测），于是「上传真字节」测的是另一对身份。
    - `DASHSCOPE_API_KEY` 空 ⇒ `Settings.require_dashscope_key()` 抛裸 `RuntimeError`，
      而 embedding 不参与降级链，那一跳没有兜底。
    """
    with pytest.raises(ServerNotReadyError) as excinfo:
        module_gate(flag="1", milvus_uri=READY_URI, **{kwarg: blank})
    assert env_var in str(excinfo.value)


@pytest.mark.parametrize("kwarg", sorted(OPTIONAL_PREREQUISITES))
def test_an_unpassed_prerequisite_is_not_checked(kwarg: str) -> None:
    """`None`（省略）与空串不是同一个意思：**没问** ≠ **问了且没配**。

    这条是「两个既有调用点一字不改」能成立的唯一保证。若把 `None` 也当空白，
    `test_consistency_window_server.py` 与 `test_index_reconcile_server.py` 会在没起 MySQL
    的机器上从 skip 变成红——而它们断的撤销窗口与对账三态压根不碰 MySQL 与真 key。

    顺带按 `inspect.signature` 核对 kwarg 形状：签名里必须是**只关键字 + 默认 None**。
    写成位置参或必填参，两个既有调用点会被连带拦住（它们只传两样），那不再是「收紧门控」
    而是门控自己把既有服务端欠账改成了常红。
    """
    param = inspect.signature(module_gate).parameters[kwarg]
    assert param.kind is inspect.Parameter.KEYWORD_ONLY, f"{kwarg} 必须只能按关键字传"
    assert param.default is None, f"{kwarg} 必须有 None 默认值，否则既有调用点会被连带拦住"
    assert module_gate(flag="1", milvus_uri=READY_URI) is None


def test_the_gate_passes_when_every_prerequisite_is_in_place() -> None:
    """四样齐备 → 放行（步 L 的整链用例就是这一格）。"""
    assert (
        module_gate(
            flag="1",
            milvus_uri=READY_URI,
            mysql_password="a-generated-one-off-password",
            s3_access_key="a-generated-one-off-access-key",
            dashscope_api_key="a-one-off-api-key",
        )
        is None
    )


def test_the_gate_judges_configuration_and_never_connectivity() -> None:
    """四样前置全给「明显连不上」的值仍然放行——门控判的是**配了没有**。

    这是刻意的分层，不是偷懒：栈坏了而配置齐备时用例会**真红**，而红话指向的是连接层
    （1045 / Connection refused / 401），运维知道去查栈。把连通性探测塞进门控，
    「栈坏了」就会在摘要里长成「这一轮没跑」——那正是 CLAUDE.md 规矩 24 与
    `rules/evaluation.md` 那条「skip 得没有声音」要挡的同一种静默，只是换了个入口。
    """
    assert (
        module_gate(
            flag="1",
            milvus_uri="http://127.0.0.1:1",
            mysql_password="wrong-on-purpose",
            s3_access_key="no-such-access-key",
            dashscope_api_key="sk-not-a-real-key",
        )
        is None
    )


def test_a_module_can_name_its_own_prerequisite_set_in_the_skip_line() -> None:
    """旗标缺失时的 skip 话术可以由调用方改写，默认值不变。

    默认那句只提 `MILVUS_URI`（两个既有模块确实只欠这一样）。整链用例欠四样，
    照抄默认话术会让 `-rs` 摘要**少报三项前置**——它不是错，但是不完整，
    而「看摘要就能补上前置」正是那句话存在的全部理由。
    """
    with pytest.raises(pytest.skip.Exception) as excinfo:  # type: ignore[attr-defined]
        module_gate(flag=None, milvus_uri=READY_URI, skip_reason="本模块还要 MYSQL_PASSWORD")
    assert "MYSQL_PASSWORD" in str(excinfo.value)
    assert SERVER_SKIP_REASON not in str(excinfo.value)


# --- 结构断言：所有 `*_server.py` 共用这一个闸 ---------------------------------


def test_every_server_module_routes_through_the_shared_gate() -> None:
    """每个 `*_server.py` 必须调用 `module_gate`，且**不得**自带 skip。

    按 AST 数调用而不是按子串搜源码：`SERVER_SKIP_REASON` 这句话本身含有「skip」字样，
    按文本数会把注释与常量算成违规（与 `tests/test_workers_claim.py` 的事务配额同一口径）。
    """
    present = sorted(path.name for path in TESTS_DIR.glob(f"*{SERVER_SUFFIX}"))
    for name in EXPECTED_SERVER_MODULES:
        assert name in present, f"缺少服务端用例 {name}（点名在册的服务端欠账）"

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


def test_the_gate_reads_no_env_and_imports_no_client() -> None:
    """门控只吃调用方传进来的值：不许 `os.environ`，不许 import 任何客户端或 `kb`。

    按 AST 数 import 的顶层名（`from __future__` 那句里也有 `import`，搜子串会误报）。
    两条各自挡一种漂移：**读 env** ⇒ 判据从「解析后的 Settings 值」退回「键存在性」，
    `MILVUS_URI=" "` 与 `MYSQL_PASSWORD=` 这两种形状就会漏过去（那是这条闸最初的立项理由）；
    **import 客户端** ⇒ 门控悄悄长成连通性探测，上一条「只判配置不判连通」的分层随之塌掉。
    白名单写成字面量集合，加一项是一次显式决定，不是顺手补的依赖。
    """
    tree = ast.parse((TESTS_DIR / "server_gate.py").read_text(encoding="utf-8"))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            roots.add(node.module.split(".")[0])
    assert roots == {"__future__", "pytest"}, f"门控多带了依赖：{sorted(roots)}"
    assert not any(
        isinstance(node, ast.Attribute) and node.attr in {"environ", "getenv"}
        for node in ast.walk(tree)
    ), "门控不得读环境变量：判据必须是调用方传入的 Settings 值"


@pytest.mark.parametrize("suffix", ["_mysql.py", "_server.py"])
def test_each_prerequisite_suffix_has_files(suffix: str) -> None:
    """两个「按前置分文件」的后缀各自都得有用例。

    它们共用同名旗标 `RUN_INTEGRATION` 而前置完全不同（真 MySQL 8.4 / 真 Milvus standalone），
    所以对照表住在 CLAUDE.md。这条挡的是另一半：某个后缀被登记了而用例被删光——那族欠账
    其实没清，文档却还留着「已实测」。名字挡住，内容留给各自的门控。
    """
    assert list(TESTS_DIR.glob(f"*{suffix}")), f"后缀 {suffix} 已登记却没有任何用例"
