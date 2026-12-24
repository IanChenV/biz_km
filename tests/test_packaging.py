"""交付面（镜像 + 公开件）的静态闸：跑在默认门禁里，**不需要 Docker 在场**。

为什么这一族断言值得存在，以及为什么不做成运行时用例：

镜像类的失败有两种。一种是「建不出来」——那由 `make build-image` 自己报，不需要 pytest
参与；另一种是「建得出来但内容不对」——把 `.env` 打进镜像、以 root 跑、健康检查打到一个
不存在的探针路径上、求职材料随 `COPY .` 进层。**后一种全都建得出来**，而且构建日志一个字
都不报错：它是内容级缺陷，只能在内容上断。所以本文件按文本结构断，不碰 docker CLI。

也**刻意不接进 `tests/server_gate.py`**：那套三态门控的四种前置（Milvus / MySQL / RustFS /
百炼）全是「解析后的 Settings 值」，而一枚已建好的镜像引用不是任何一项配置——把它塞进
`module_gate` 会让 `-rs` 摘要里的 skip 话术说谎（运维照话术补 Milvus，而本模块压根不看它）。
镜像的**运行时**冒烟因此走 `make smoke-image` 一次性人工通，读数进轮次台账，与
`docs/demo/` 那批截图同一档：是证据，不是门禁。
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = PROJECT_ROOT / "Dockerfile"
DOCKER_IGNORE = PROJECT_ROOT / ".dockerignore"
GITIGNORE = PROJECT_ROOT / ".gitignore"
MAKEFILE = PROJECT_ROOT / "Makefile"
HEALTH_MODULE = PROJECT_ROOT / "src" / "kb" / "api" / "health.py"

#: `make test-image` 在容器里导出的一枚标记，含义是「此刻这棵树是**工作树快照**而不是宿主工作树」。
#: 它存在的理由只有一个：让少数几枚以「盘上现在有什么」为前提的闸能分清**自己的前提不成立**与
#: **被测对象不合格**——前者要 skip 并带话术，后者要红。标记由 Makefile 写、由
#: `test_the_makefile_test_tier_copies_a_snapshot_not_the_secrets` 对拍，所以两侧不会各自漂移。
SNAPSHOT_MARKER = "KB_TEST_TREE_SNAPSHOT"

#: 无论本机此刻有没有这些路径，都必须出现在 `.dockerignore` 里：前一组是凭据形状
#: （`.env` 是唯一真凭据源，`*.pem` / `*.key` 是它的近亲），后一组是「本仓真实存在且体积
#: 或敏感性都不该进镜像」的目录。写死字面值的理由与 `test_compose_env.py` 钉默认端口同一句：
#: 这类断言没有任何运行时检查会替它报错。
ALWAYS_IGNORED = (".env", ".env.*", "*.pem", "*.key", "resume/", "data/", ".git/")

#: 「测试档不拷仓库内容」那一判据点名的东西：测试本体，与它读而不该进任何层的文档/结构件。
#: 判的是 COPY 源路径的**首段**（`COPY .claude/rules ./rules` 的首段是 `.claude`，按末段判会漏）。
#: 所以 `scripts` 在场不要求它被 `.dockerignore` 挡住：它在上下文里，只是没有 COPY 该带上它。
TEST_SURFACE_NAMES = ("tests", "docs", ".claude", ".github", "scripts")

#: 上一条成立的前提：那些文档件确实被挡在构建上下文之外。`.dockerignore` 的条目在这里已去掉尾斜杠，
#: 所以写 `"docs"` 而不是 `"docs/"`。摘掉任何一行都会让「拷进层」变成一条无代价的捷径，
#: 而那正是本文件另一族闸花力气拦的方向。
DOCKERIGNORE_PREMISE = ("docs", ".claude", ".github", "resume", "data")

#: 端口只有一个口径：`Makefile` 的 `run` / `run-web` 与编排文档都按 8000 写。
#: 镜像里换成别的值不会构建失败，只会让部署侧的 `HEALTHCHECK` 与端口映射同时指错方向。
APP_PORT = "8000"


def _dockerfile_text() -> str:
    assert DOCKERFILE.is_file(), "缺 Dockerfile（镜像档连口径都没有，不是「还没建」）"
    return DOCKERFILE.read_text(encoding="utf-8")


def _strip_comment(text: str) -> str:
    """去掉整行注释：本仓的 Dockerfile 注释写得比指令多，不剥就会把注释里的字当成在场。"""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def _instructions(text: str) -> list[tuple[str, str]]:
    """把 Dockerfile 折成 `(指令, 参数)`，含续行——`RUN` 那族跨行写法最容易被逐行解析切散。"""
    folded: list[str] = []
    buffer = ""
    for line in _strip_comment(text).splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.endswith("\\"):
            buffer += stripped[:-1] + " "
            continue
        folded.append((buffer + stripped).strip())
        buffer = ""
    if buffer.strip():
        folded.append(buffer.strip())
    out: list[tuple[str, str]] = []
    for entry in folded:
        head, _, rest = entry.partition(" ")
        out.append((head.upper(), rest.strip()))
    return out


def _ignore_entries() -> set[str]:
    if not DOCKER_IGNORE.is_file():
        return set()
    return {
        line.strip().rstrip("/")
        for line in DOCKER_IGNORE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#") and not line.startswith("!")
    }


def _healthchecks() -> list[str]:
    return [arg for verb, arg in _instructions(_dockerfile_text()) if verb == "HEALTHCHECK"]


def _stages(text: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """按 `FROM` 把 Dockerfile 切成「阶段名 → 该阶段的指令」，顺序即构建顺序。

    阶段名取 `AS xxx`；没带 `AS` 时用基座名顶上——本仓三枚阶段都带名，但未带名的写法也要能
    落位，否则下面按名点人的断言会在改名那天拿到空列表，而**空列表在 `for` 上等于恒真**。
    """
    stages: list[tuple[str, list[tuple[str, str]]]] = []
    for verb, arg in _instructions(text):
        if verb == "FROM":
            named = re.search(r"\bAS\s+([\w.-]+)", arg, re.I)
            stages.append((named.group(1) if named else arg, []))
        elif stages:
            stages[-1][1].append((verb, arg))
    return stages


def _stage_body(text: str, name: str) -> list[tuple[str, str]]:
    """点名列出的那一枚阶段的指令；找不到就红，绝不回空列表让人当「没有违规」读。"""
    hits = [body for stage, body in _stages(text) if stage == name]
    assert hits, f"Dockerfile 里没有 `AS {name}` 这一枚阶段"
    return hits[0]


# 下面两条探针用例都只看 `api/health.py` 里 `@router.get` 的那对字面路径。这成立的前提是
# 该 router **不带前缀**挂上 app（README 的 `curl -s localhost:8000/healthz` 是同一口径）；
# 哪天给它加 `/v1`，这两条会一起红，而那是**正确**的红——镜像里的探针确实会指到 404。


# --- Dockerfile 的结构口径 ---------------------------------------------------


def test_the_dockerfile_is_multi_stage() -> None:
    """必须至少两枚 `FROM`，且第一枚带 `AS`。

    单阶段镜像意味着构建期依赖（uv、wheel 缓存、前端 node_modules）全留在最终层里——
    那不只是体积，是把整套工具链交给任何能 pull 的人。
    """
    froms = [arg for verb, arg in _instructions(_dockerfile_text()) if verb == "FROM"]
    assert len(froms) >= 2, f"镜像应至少两阶段（构建 + 运行），实际 {len(froms)} 枚 FROM"
    assert re.search(r"\bAS\s+\w+", froms[0], re.I), "第一阶段 FROM 应带 `AS`，否则第二阶段无从指认"


def test_the_base_image_is_pinned_and_parameterised() -> None:
    """基座要么钉精确 tag 要么走 `ARG`，两者都不占即红。

    `FROM python:3-slim` 这类写法今天能建、明天内容就变了，而「镜像 tag 由运维 pin」这套口径
    （见 `docker/milvus.yml` 那句 `${MILVUS_IMAGE:?pin an explicit tag}`）在部署侧同样要求精确 tag。
    基座名**必须可覆盖**的理由与 Makefile 的 `LOCAL_MILVUS_IMAGE` 同一族：本机 Docker Hub
    不可达，mirror 前缀只能由调用方注入；把前缀写进 `Dockerfile` 就让部署侧拉到第三方副本。
    所以这一条同时钉两端：默认值要精确，名字要能盖。

    **第三种形态不是基座**：`FROM builder AS testbed` 指的是先前那枚阶段，它天生不带冒号。
    首版按「FROM 行是否含冒号」判，加了测试档阶段后本条就红了——那是规矩 24 说的
    「RED 档不检验判据自身的自洽性」：红在闸写歪，而不是红在镜像不对。所以这里按**已声明的
    阶段名**放行（点名而不是「不含斜号就放行」，否则 `FROM node` 这类未 pin 的基座会跟着漏）。
    """
    text = _dockerfile_text()
    match = re.search(r"^ARG\s+BASE_IMAGE\s*=\s*(\S+)\s*$", text, re.M)
    assert match, "基座镜像名必须是 `ARG BASE_IMAGE=<带 tag 的默认值>`：可覆盖，但默认要精确"
    default = match.group(1)
    assert ":" in default.rsplit("/", 1)[-1], f"基座默认值 {default} 未钉 tag"
    assert not default.endswith(":latest"), f"基座默认值 {default} 用了 latest"
    # `FROM` 处只允许三种形态：指回那枚 ARG、指回先前已声明的阶段，或自带精确 tag。
    # 写死一个未 pin 的基座名即红。
    declared: set[str] = set()
    for verb, arg in _instructions(text):
        if verb != "FROM":
            continue
        base = arg.split()[0] if arg.split() else ""
        named = re.search(r"\bAS\s+([\w.-]+)", arg, re.I)
        if named:
            declared.add(named.group(1))
        if base.startswith("$") or base in declared:
            continue
        assert ":" in base.rsplit("/", 1)[-1], f"FROM {arg} 绕过了 BASE_IMAGE 且未钉 tag"


def test_the_final_stage_does_not_run_as_root() -> None:
    """最后一枚 `USER` 必须存在且非 root。

    判据只看**最后一枚**——构建期 `USER root` 装系统包是正当写法，要求「全文无 root」会逼出
    `USER 0` 这类规避；而最终阶段漏 `USER` 的后果是容器逃逸时直接拿到 root，那才是这一格要的。
    """
    users = [arg for verb, arg in _instructions(_dockerfile_text()) if verb == "USER"]
    assert users, "Dockerfile 没有任何 USER 指令，容器将以 root 运行"
    final = users[-1].split(":")[0].strip()
    assert final not in {"root", "0"}, f"最终阶段仍是 {final}"


def test_the_healthcheck_probes_an_endpoint_that_actually_exists() -> None:
    """`HEALTHCHECK` 打的探针路径必须是 `health.py` 真注册的路由。

    这条是本文件里唯一「今天不报错、以后才炸」的闸：端点改名（`/healthz` → `/livez`）时
    Dockerfile 建得出来、容器起得来，只是永远 `unhealthy`——而编排里那句
    `depends_on: condition: service_healthy` 会把这种状态读成「服务没就绪」，
    运维去查应用，真相在另一个文件里。
    """
    declared = set(
        re.findall(r'@router\.get\("([^"]+)"\)', HEALTH_MODULE.read_text(encoding="utf-8"))
    )
    assert declared, "没从 health.py 解析到任何路由，正则失效（这条闸会变成空断言）"
    healthchecks = _healthchecks()
    assert healthchecks, "Dockerfile 无 HEALTHCHECK：容器 `running` 会被当成「应用可用」"
    probed = set(re.findall(r"/[A-Za-z0-9_./-]+", healthchecks[-1]))
    hit = probed & declared
    assert hit, f"HEALTHCHECK 探测的 {sorted(probed)} 均不是在册路由 {sorted(declared)}"


def test_the_healthcheck_uses_liveness_and_not_readiness() -> None:
    """探活打 `/healthz`（liveness），**不打** `/readyz`。

    `/readyz` 要连 MySQL 与 Milvus 才回绿。镜像单独跑冒烟时依赖栈可以不在场，这时
    「进程活着但依赖未接」是正确状态；把它当存活探针，容器会被编排器反复杀掉，
    而日志里一条应用错误都没有——这是最费人的一种循环。readiness 那一档的语义归部署侧。
    """
    healthchecks = _healthchecks()
    assert healthchecks, "无 HEALTHCHECK 可判——这条不写成空过，否则「没探针」在两个口径上都是绿"
    assert "/readyz" not in healthchecks[-1], "探针打的是 readiness，依赖不在场时会杀循环"


def test_the_image_exposes_the_port_the_rest_of_the_repo_assumes() -> None:
    exposed = [arg for verb, arg in _instructions(_dockerfile_text()) if verb == "EXPOSE"]
    assert APP_PORT in " ".join(exposed).split(), f"EXPOSE 未含 {APP_PORT}，与 run 目标脱钩"


def test_the_start_command_targets_the_app_module() -> None:
    """`CMD` 必须起 API，而不是 worker。

    两个进程入口在仓里同族（`kb.main:app` 与 `kb.processes.worker`），写错不会构建失败，
    只会交回一个「端口没人听」的镜像。worker 档由 compose 的第二个服务负责，不在这里。
    """
    cmds = [arg for verb, arg in _instructions(_dockerfile_text()) if verb in {"CMD", "ENTRYPOINT"}]
    assert cmds, "Dockerfile 无 CMD/ENTRYPOINT"
    joined = " ".join(cmds)
    assert "kb.main:app" in joined, f"CMD 未指向 kb.main:app：{joined}"
    assert "--reload" not in joined, "镜像里不该带热重载（那是 `make run` 的开发档）"


#: `COPY` 的旗标只有这几种带 `=` 的前缀形态；按前缀剔而不是按 `--` 剔，是因为
#: 「多阶段引用 `--from=` 的那一段」恰好也是唯一一个**不该**被当源检查的位置。
_COPY_FLAGS = ("--from=", "--chown=", "--chmod=", "--link")


def _copy_sources(text: str) -> list[str]:
    """列出每条 `COPY` 的**源**（不含目标，不含旗标）。多源 COPY 会一次出多条。"""
    sources: list[str] = []
    for verb, arg in _instructions(text):
        if verb not in {"COPY", "ADD"}:
            continue
        tokens = [t for t in arg.split() if not t.startswith(_COPY_FLAGS)]
        # 最后一个 token 是目标；只剩一个 token 时是 `COPY x` 的简写（目标是 WORKDIR），
        # 那也要查——它同样能把本地专属件带进层。
        sources.extend(tokens if len(tokens) <= 1 else tokens[:-1])
    return sources


def test_no_local_only_file_is_copied_into_the_image() -> None:
    """任何 `COPY` 的源都不得落在本地专属路径上。

    写这条是因为 `COPY . .` 是 Dockerfile 最短也最危险的写法：它把 `.env`（真凭据）与
    `resume/`（求职自评，且含受版权保护的第三方 PDF）一起送进层里，而 `.dockerignore`
    一旦漏一行，`docker build` 半个字都不会说。这里查的是**显式** COPY 源，
    `.dockerignore` 那半边由下面的用例查。

    两种坏法分开钉：逐枚点名只能抓住「写明了本地路径」的那一种，而 `COPY .` 不含任何一个
    被禁字符串——它把所有本地路径压成一枚点，于是名单再全也漏掉最该拦的那一条。所以本条
    先拦「源就是点」，再拦「源里出现被禁名字」。**这只在本仓当前的显式 COPY 写法下成立**：
    拦下 `.` 等于要求 `.dockerignore` 永远是第二道墙而不是第一道。
    """
    sources = _copy_sources(_dockerfile_text())
    bare = [s for s in sources if s in {".", "./"} or s.rstrip("/").endswith("/.")]
    assert not bare, f"COPY 用了整目录点写法，把 .dockerignore 变成唯一防线: {bare}"
    banned = ("resume", "data", ".env", "docs/demo", ".claude/worktrees", ".venv")
    offending = [s for s in sources if any(b in s for b in banned)]
    assert not offending, f"COPY 把本地专属件带进镜像: {offending}"


def test_copy_source_extractor_fires_on_a_dot_copy() -> None:
    """探测器自身的哨兵：把 `COPY . .` 喂进去它必须交出源，否则上一条是空断言。

    这一族「绿得没有信息」的形状在本仓已记过两次（`test_compose_env.py` 的反假绿哨件、
    `test_server_gate.py` 的「正则失效即红」）。`COPY . .` 恰好是最该被抓到的那一枚，
    而它不含任何一个被禁的字符串——所以这里钉「提取到 `.`」；名字命中的那半边在上一条里
    由「源就是点」那一格接住，两条缺任何一条，`COPY . .` 都会静默通过。
    """
    assert _copy_sources("COPY . .") == ["."]
    assert _copy_sources("COPY --from=builder /opt/venv /opt/venv") == ["/opt/venv"]
    assert _copy_sources("COPY a b c /dst/") == ["a", "b", "c"]
    assert _copy_sources("COPY .env /app/.env") == [".env"], "哨兵与上一条之间缺这一环就接不上"


# --- 容器内的测试档（`make test-image`）--------------------------------------


def test_the_test_tier_is_a_stage_before_runtime_that_carries_the_dev_group() -> None:
    """容器内跑测试靠一枚独立的 `testbed` 阶段：dev 依赖只进它，运行层照旧不带。

    验收原句是「`make test` 在容器内跑一遍」，而**运行阶段结构上跑不了它**——`builder` 那发是
    `uv sync --frozen --no-dev`，pytest 根本不在层里。所以要加一档，加的位置与带什么都有讲究：

    - **必须在 `runtime` 之前**：`docker build .` 默认建最后一枚阶段。把它挪到末尾等于悄悄换掉
      交付镜像，而本文件一族判据（`USER` / `HEALTHCHECK`）都按「最后一枚」取——阶段一挪，
      它们判的就是别人的东西，且全是绿。
    - **必须自己补一次带 dev 的 `uv sync`**：只写 `FROM builder AS testbed` 而不装，交回的是
      一枚「名字像测试档、里面没有 pytest」的壳。那种坏法**构建不报错**，只在跑的时候
      `command not found`，而那句话长得像环境问题不像镜像缺陷。
    - **`builder` 的 `--no-dev` 不许顺手删掉**：它是「部署层不带工具链」的唯一兑现方。

    这里判的是结构，不是「容器里真跑起来了」——后者是 `make test-image` 的运行时读数，
    两档不许互相顶替（规矩 10）。
    """
    text = _dockerfile_text()
    names = [stage for stage, _ in _stages(text)]
    assert "testbed" in names, f"没有测试档阶段，现量 {names}——容器内跑 make test 无处落脚"
    assert "runtime" in names, f"运行阶段不见了，现量 {names}"
    assert names.index("testbed") < names.index("runtime"), (
        f"`testbed` 落在 `runtime` 之后（{names}），默认构建目标会跟着换成交付镜像"
    )
    syncs = [
        arg for verb, arg in _stage_body(text, "testbed") if verb == "RUN" and "uv sync" in arg
    ]
    assert syncs, "testbed 阶段没有 `uv sync`，dev 依赖没进来——这枚阶段只是 builder 的别名"
    assert not [a for a in syncs if "--no-dev" in a], "testbed 阶段又 --no-dev，等于没装 pytest"
    builder_syncs = [
        arg for verb, arg in _stage_body(text, "builder") if verb == "RUN" and "uv sync" in arg
    ]
    assert [a for a in builder_syncs if "--no-dev" in a], (
        "builder 的 `--no-dev` 不见了：测试档补装 dev 依赖的方式是让运行层也带上它，那是拆交付口径"
    )


def test_the_shipped_stage_is_still_the_last_one() -> None:
    """最后一枚阶段必须仍是 `runtime`。

    上面那条按名字判次序，这一条按**位置**判——因为本文件其余镜像判据全是「取最后一枚」的形状
    （`users[-1]`、`_healthchecks()[-1]`）。新增阶段时那种最坏的情形不是它们变红，而是它们
    **继续变绿而判错了对象**：一条按位置取数的闸，在末尾多出一枚阶段时不会报警，只会安静改义。
    """
    names = [stage for stage, _ in _stages(_dockerfile_text())]
    assert names, "解析不到任何 FROM，`_stages` 的正则失效（这条闸会变成空断言）"
    assert names[-1] == "runtime", (
        f"最后一枚阶段是 {names[-1]} 而不是 runtime——按「最后一枚」取数的镜像判据现在判的是它"
    )


def test_the_test_tier_snapshots_the_worktree_instead_of_shipping_it() -> None:
    """测试档**不 COPY 仓库内容**；工作树在运行期以快照进容器。这一条钉的是那个决定，不是巧合。

    名字原是 `..._mounts_the_worktree_...`：第一版确实把树挂到 `/app`。两档都是实测才知道的差别，
    于是换了形状——挂载把 I/O 压在 virtiofs 上（同 47 发用例：宿主 10.9s / 挂载 84.6s /
    快照 32.1s），且会把镜像自己 `COPY` 的那份 `/app/src` 盖住。读数在
    `docs/progress/p8-round3.md`「格 46」一节。**改名的代价只有两处指针**（本文件与本模块的
    `.claude/rules/environment-07.md`），同批改齐，不留半处。

    另一条路（把 `tests/` 拷进层里）看着更「自包含」，但本仓的测试**不只测代码**，它同时是文档闸
    与结构闸：`test_api_docs.py` 读 `docs/api.md`、`test_progress_index.py` 读 `docs/progress/`、
    `test_rules_index_sizes.py` 与 `test_rules_shard_coverage.py` 读 `.claude/rules/`、
    `test_shell_quote_shapes.py` 读 `.github/workflows/*.yml` 与 `scripts/`、本文件读
    `Dockerfile` 与 `.dockerignore` 自己。要把这些送进层，得先从 `.dockerignore` 摘掉
    `docs/`、`.claude/`、`.github/` 三行——用一堵墙的可靠性换一档便利不值，而那面墙挡的是
    `COPY . .` 那天。快照那条路没有这个代价：镜像给的是**依赖集与交付那份 src**，
    测试面与文档来自一次性快照。

    射程要写准（也进了台账）：这一档证的是「`make test` 全套能在镜像的依赖集上、对镜像 `COPY`
    进去的那份 `src` 跑通」。它**不证**三件事——未提交的工作树改动（快照取自构建后的上下文，
    与 `src/` 同源但 `docs/` 等测试面取自运行期的树）、镜像的运行期行为（那是 `smoke-image`）、
    以及依赖栈在场时的那一档（那是 `run-image-ready`）。三条读数不许互相顶替（规矩 10）。

    所以这里钉的是「测试面没被打进层」与「`.dockerignore` 里那批前提条目逐枚仍在」
    （名单见 `DOCKERIGNORE_PREMISE`，条目数不复举），而快照那半（只读挂载、`--exclude=./src`、
    `.env` 兜底断言）由 `test_the_makefile_test_tier_copies_a_snapshot_not_the_secrets` 钉——
    两半分居两条是因为它们读的是不同文件。**少了后半，本条在墙被拆掉那天会变成唯一防线。**
    """
    # 按**首段**比而不是末段：`COPY .claude/rules ./rules` 的末段是 `rules`，按末段判会漏掉
    # 正该抓的那种写法（把规矩树改个名就进层了）。
    offenders = [
        s
        for s in _copy_sources(_dockerfile_text())
        if s.strip("./").split("/")[0] in TEST_SURFACE_NAMES
    ]
    assert not offenders, f"测试内容被打进层里（应改为运行期快照）: {offenders}"
    # 哨兵：上面那条在 `_copy_sources` 交回空列表时会静默恒真，这里钉它抓得住两种写法。
    assert _copy_sources("COPY tests ./tests") == ["tests"], "提取器失效，上一条是空断言"
    assert _copy_sources("COPY .claude/rules ./rules") == [".claude/rules"], "改名进层那格抓不到"
    entries = _ignore_entries()
    assert set(DOCKERIGNORE_PREMISE) <= entries, (
        f".dockerignore 少了 {sorted(set(DOCKERIGNORE_PREMISE) - entries)}——"
        "本条的前提是「测试要读的文档件不在构建上下文里」"
    )


# --- .dockerignore -----------------------------------------------------------


def test_the_dockerignore_exists_and_covers_the_local_only_paths() -> None:
    assert DOCKER_IGNORE.is_file(), "缺 .dockerignore（上面的 COPY 断言因此只挡显式写法）"
    entries = _ignore_entries()
    assert entries, ".dockerignore 里没有任何生效条目"
    missing = [p for p in ALWAYS_IGNORED if p.rstrip("/") not in entries]
    assert not missing, f".dockerignore 未覆盖: {missing}"


def _gitignore_dir_entries() -> list[str]:
    """`.gitignore` 里**目录形态且非通配**的条目，与它们此刻在不在盘上无关。

    分两件事是必须的：「名单里有没有目录形态的写法」是**文本判据**，在任何一棵树上都该成立；
    「这些目录此刻在不在盘上」是**宿主状态判据**。合成一格断言的代价已在容器测试档现量——
    `make test-image` 的快照刻意把 `resume/`、`data/`、`.venv` 全挡在排除名单外，于是那一通
    交回空列表，而空列表在这里同时是「正则写歪了」与「这是一棵刻意裁剪的树」的读数。
    """
    entries: list[str] = []
    for line in GITIGNORE.read_text(encoding="utf-8").splitlines():
        pattern = line.strip()
        if not pattern or pattern.startswith(("#", "!")) or not pattern.endswith("/"):
            continue
        if "*" in pattern or "?" in pattern:
            continue  # 通配族由上一条的显式名单负责，这里只逐枚点真存在的路径
        entries.append(pattern)
    return entries


def test_every_local_only_directory_on_disk_is_out_of_the_image() -> None:
    """`.gitignore` 里「目录形态且此刻在盘上」的每一枚，都必须同时被 `.dockerignore` 挡住。

    理由是同一条：我们把它挡在 git 外，是因为它是本机状态（凭据、求职材料、缓存、副本树）。
    这条闸的价值在**新增**的那一枚上——今天加一条 `.local_secrets/` 进 `.gitignore` 而忘了
    `.dockerignore`，症状是「别人 clone 出来没事，拿这份建镜像就泄露」，两种坏法没有一种会
    在构建日志里出现。

    **两档共用一份判据，但空盘的分岔不同**：文本判据（名单里有没有目录形态条目）在两档都必须
    成立，所以它放在第一发断言；宿主状态判据只在**完整工作树**上有意义，容器测试档那棵快照树
    里没有这些目录，于是走 skip 而不是走「空 == 通过」（按 2 号断言放行会让这格在容器档里
    永远绿，而那正是本文件最不想看到的形状）。
    """
    assert GITIGNORE.is_file()
    entries = _ignore_entries()
    on_disk = [p for p in _gitignore_dir_entries() if (PROJECT_ROOT / p).exists()]
    if not on_disk:
        assert os.environ.get(SNAPSHOT_MARKER) == "1", (
            "盘上没有任何 gitignore 的目录形态条目，正则或前提失效"
        )
        pytest.skip(
            f"{SNAPSHOT_MARKER}=1：容器测试档的快照刻意不含本机专属目录，本条前提在这一档不成立"
        )
    uncovered = [p for p in on_disk if p.rstrip("/") not in entries]
    assert not uncovered, f"本机专属目录会被带进镜像: {uncovered}"


# --- 公开件与 make 目标 ------------------------------------------------------


def test_public_facing_files_are_present_and_substantive() -> None:
    """`LICENSE` 与 `SECURITY.md` 在场且不是一行占位。

    一枚没有许可证的公开仓在招聘方眼里等于「作者没打算给人看」；而 `SECURITY.md` 这一格
    要的不是模板，是**报告渠道 + 已知取舍**——后者尤其，本仓历史里确实躺着一次凭据外泄，
    写一句「请按 responsible disclosure 联系我们」而不提它，就是把最该说明的事藏起来。
    """
    for name, markers in (
        ("LICENSE", ("MIT", "Permission is hereby granted")),
        (
            "SECURITY.md",
            ("报告", "已知取舍"),
        ),
    ):
        path = PROJECT_ROOT / name
        assert path.is_file(), f"缺公开件 {name}"
        text = path.read_text(encoding="utf-8")
        assert len(text) > 200, f"{name} 只有 {len(text)} 字符，像占位不像交付"
        for marker in markers:
            assert marker in text, f"{name} 未出现应有的口径「{marker}」"


def test_the_makefile_offers_the_image_targets_the_docs_name() -> None:
    """`make build-image` / `run-image` / `smoke-image` 必须真在 Makefile 里。

    README 与 CLAUDE.md 的常用命令表会点名这些目标；目标不在场时 `make` 回
    「No rule to make target」，而这句话目前没有任何闸读——与 `make up-local` 那次
    「`make -n` 全绿而真跑炸掉」是同一个缺口的另一侧。
    """
    text = MAKEFILE.read_text(encoding="utf-8")
    for target in ("build-image", "run-image", "run-image-ready", "smoke-image", "test-image"):
        # `## ` 不是装饰：help 目标按 `^[a-zA-Z_-]+:.*?## ` 抓行，漏写就等于这发目标
        # 在册名单上不存在（同一份 Makefile 里那条 awk 判据的射程）。
        assert re.search(rf"^{target}:.*## ", text, re.M), f"Makefile 的 {target} 不在场或未进 help"


def _makefile_recipe(text: str, target: str) -> str:
    """取出某个目标的配方正文（目标行之后所有以制表符开头的行，含续行）。

    写成「制表符开头」而不是「非空行」：Makefile 的配方**只能**以制表符起（`make` 否则报
    `missing separator`），而注释行与下一个目标都不该被算进配方——不然「目标里出现过某个词」
    会被它自己上面的注释满足。
    """
    lines = text.splitlines()
    start = next(
        (i for i, line in enumerate(lines) if re.match(rf"^{re.escape(target)}\s*(\?)?:", line)),
        None,
    )
    assert start is not None, f"Makefile 里没有 {target} 目标"
    body = []
    for line in lines[start + 1 :]:
        if not line.startswith(("\t", "    ")) and line.strip():
            break
        body.append(line)
    return "\n".join(body)


def test_the_makefile_test_tier_runs_the_same_command_as_make_test() -> None:
    """容器那一发引用的必须是 `make test` 的同一枚参数，且指向 `--target testbed`。

    验收的主语是「`make test` 在容器内跑一遍」。若容器那行写死 `pytest -q` 而 `test:` 日后加了
    参数，两条会静默分叉，于是「容器内通过」不再指代 `make test`——同一句读数开始撒两种谎，
    而没有任何一条命令会发现它。所以两侧都引用 `$(PYTEST_ARGS)`。

    另一半同样要紧：构建必须带 `--target testbed`。漏了它会拿**运行阶段**去跑测试，而运行阶段
    按交付口径不含 pytest（`--no-dev`），症状是 `command not found`——一句环境噪声，
    离「测试真挂了」只差一次误读。
    """
    text = MAKEFILE.read_text(encoding="utf-8")
    assert re.search(r"^PYTEST_ARGS \?= ", text, re.M), "缺 PYTEST_ARGS：两侧没有可共享的那一枚参数"
    assert "pytest $(PYTEST_ARGS)" in _makefile_recipe(text, "test"), "make test 不再引用共享参数"
    tier = _makefile_recipe(text, "test-image")
    assert "$(PYTEST_ARGS)" in tier, "make test-image 自带了一份命令参数，与 make test 脱钩"
    assert "--target testbed" in tier, "没指测试档阶段：会拿运行阶段跑测试而那里没有 pytest"
    # 制表符也算：Makefile 的续行本来就缩进在制表符后，按「空白 + -v + 空白」判才不被排版绑架。
    assert re.search(r"^\s*-v\s+\S*", tier, re.M), (
        "没挂工作树：测试档按上面的闸不携带仓库内容，不挂就没有测试面可拷"
    )
    assert "--rm" in tier, "测试容器不留 --rm：每跑一次就在本机攒一枚已退出的容器"


def test_the_makefile_test_tier_copies_a_snapshot_not_the_secrets() -> None:
    """快照那一发的四个词缺一不可：只读挂载、`--exclude=./src`、`.env` 兜底断言、补回入库模板。

    各自的坏法：

    - **挂成可写**（漏 `:ro`）：容器里的用例就能改宿主的工作树。测试应当读树不写树，
      而这条一旦松了，「容器里绿」与「工作树没被动产物污染」就再也分不开——挂载版留下的
      `.pytest_cache` 就是那次症状（本机量不出属主，Linux 宿主上是 root 属主目录）。
    - **挂到 `/app`**：镜像自带的 `src` 被盖住，那一档就退化成「跑的是工作树」，
      而它最该说的话是「交付那份 src 在镜像的依赖集里跑得动」。故判**挂载点不是 /app**。
    - **`--exclude=./src` 不见了**：与上一条同族——`tar` 会把工作树的 `src/` 覆盖进 `/app/src`，
      于是镜像里那枚 `COPY src ./src` 再次没有读者。这条**只有快照版能给**，
      挂载版做不到（挂载点就是 `/app`）。
    - **兜底断言被删**：排除名单是黑名单，漏一格就把 `.env` 或 `resume/` 带进容器。
      那句 `[ -e /app/.env ] && exit 1` 是名单漏了也还拦得住的唯一一环，
      与 `test_the_dockerignore_exists_and_covers_the_local_only_paths` 同一族思路
      （判据本身会漂，所以判据之外还要一道判定）。
    - **入库的公开件被黑名单误伤**：`--exclude=./.env.*` 连 `.env.example` 一起挡掉，于是容器档
      首通唯一那发红在「`.env.example` 未入库或缺失」——一句话在容器里是**假话**而它长得像缺陷。
      放行只能靠**点名补文件**（`cp /src/.env.example`），不能靠收窄名单：收窄会把未知形状的
      `.env.prod` 一类放进来，而那正是名单要挡的东西。
    """
    text = MAKEFILE.read_text(encoding="utf-8")
    tier = _makefile_recipe(text, "test-image")
    # 名单本体住在 `TEST_IMAGE_EXCLUDE ?=` 那一段（配方里只有 `$(TEST_IMAGE_EXCLUDE)` 一词），
    # 所以判据取「目标配方 + 那枚变量的赋值」两段并起来——只查配方会在名单被删时**静默恒真**，
    # 只查赋值则会在有人把名单内联进配方时红得没道理。
    excl = re.search(r"^TEST_IMAGE_EXCLUDE \?=((?:[^\n]*\n[ \t]+[^\n]*)*)", text, re.M)
    assert excl, "缺 TEST_IMAGE_EXCLUDE：名单被内联进配方了，本条的判据得跟着换形状"
    scope = tier + excl.group(1)
    assert re.search(r":/src:ro\b", tier), (
        "工作树不是只读挂在 /src：要么写得到宿主（漏 :ro），要么又挂回 /app（盖掉镜像的 src）"
    )
    assert "--exclude=./src" in scope, "快照会覆盖镜像自带的 /app/src，那一档就不证交付那份代码了"
    assert "/app/.env" in tier, "删了兜底断言：排除名单漏一格就没人拦得住 .env 进容器"
    for guard in ("resume", "./.venv", "./.claude/worktrees"):
        assert guard in scope, f"排除名单少了 {guard}：那是黑名单，漏一格没人补"
    # 快照**刻意不含**本机专属目录，于是那几枚以「盘上此刻有什么」为前提的闸需要一个显式身份，
    # 才能分清「前提在这一档不成立」（该 skip 并带话术）与「名单被正则读歪」（该红）。
    # 标记名与本文件对拍：任何一侧单独改名，容器那一通会从 skip 变成红——红得对，但没人知道为什么。
    assert f"export {SNAPSHOT_MARKER}=1" in tier, (
        "配方少了快照标记：以宿主状态为前提的闸会把「快照里没有这些目录」读成「正则或前提失效」"
    )
    # 黑名单宽，故入库的公开模板要**点名补回**——这一行是容器档首通那枚假红的处置，
    # 别再拿「收窄名单」换它：那会把未知形状的 `.env.prod` 一类放进来。
    assert re.search(r"cp /src/\.env\.example\b", tier), (
        "没补回 `.env.example`：`--exclude=./.env.*` 连它一起挡掉，钉「模板与生成器逐字节相同」"
        "那道闸会在容器档读到文件不存在，交回一句长得像缺陷的假话"
    )
