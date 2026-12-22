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

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = PROJECT_ROOT / "Dockerfile"
DOCKER_IGNORE = PROJECT_ROOT / ".dockerignore"
GITIGNORE = PROJECT_ROOT / ".gitignore"
MAKEFILE = PROJECT_ROOT / "Makefile"
HEALTH_MODULE = PROJECT_ROOT / "src" / "kb" / "api" / "health.py"

#: 无论本机此刻有没有这些路径，都必须出现在 `.dockerignore` 里：前一组是凭据形状
#: （`.env` 是唯一真凭据源，`*.pem` / `*.key` 是它的近亲），后一组是「本仓真实存在且体积
#: 或敏感性都不该进镜像」的目录。写死字面值的理由与 `test_compose_env.py` 钉默认端口同一句：
#: 这类断言没有任何运行时检查会替它报错。
ALWAYS_IGNORED = (".env", ".env.*", "*.pem", "*.key", "resume/", "data/", ".git/")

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
    """
    text = _dockerfile_text()
    match = re.search(r"^ARG\s+BASE_IMAGE\s*=\s*(\S+)\s*$", text, re.M)
    assert match, "基座镜像名必须是 `ARG BASE_IMAGE=<带 tag 的默认值>`：可覆盖，但默认要精确"
    default = match.group(1)
    assert ":" in default.rsplit("/", 1)[-1], f"基座默认值 {default} 未钉 tag"
    assert not default.endswith(":latest"), f"基座默认值 {default} 用了 latest"
    # `FROM` 处只允许两种形态：指回那枚 ARG，或同样自带精确 tag。写死一个未 pin 的名字即红。
    for verb, arg in _instructions(text):
        if verb != "FROM":
            continue
        if arg.startswith("$"):
            continue
        assert ":" in arg.rsplit("/", 1)[-1], f"FROM {arg} 绕过了 BASE_IMAGE 且未钉 tag"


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


# --- .dockerignore -----------------------------------------------------------


def test_the_dockerignore_exists_and_covers_the_local_only_paths() -> None:
    assert DOCKER_IGNORE.is_file(), "缺 .dockerignore（上面的 COPY 断言因此只挡显式写法）"
    entries = _ignore_entries()
    assert entries, ".dockerignore 里没有任何生效条目"
    missing = [p for p in ALWAYS_IGNORED if p.rstrip("/") not in entries]
    assert not missing, f".dockerignore 未覆盖: {missing}"


def test_every_local_only_directory_on_disk_is_out_of_the_image() -> None:
    """`.gitignore` 里「目录形态且此刻在盘上」的每一枚，都必须同时被 `.dockerignore` 挡住。

    理由是同一条：我们把它挡在 git 外，是因为它是本机状态（凭据、求职材料、缓存、副本树）。
    这条闸的价值在**新增**的那一枚上——今天加一条 `.local_secrets/` 进 `.gitignore` 而忘了
    `.dockerignore`，症状是「别人 clone 出来没事，拿这份建镜像就泄露」，两种坏法没有一种会
    在构建日志里出现。
    """
    assert GITIGNORE.is_file()
    entries = _ignore_entries()
    on_disk: list[str] = []
    for line in GITIGNORE.read_text(encoding="utf-8").splitlines():
        pattern = line.strip()
        if not pattern or pattern.startswith(("#", "!")) or not pattern.endswith("/"):
            continue
        if "*" in pattern or "?" in pattern:
            continue  # 通配族由上一条的显式名单负责，这里只逐枚点真存在的路径
        if (PROJECT_ROOT / pattern).exists():
            on_disk.append(pattern)
    assert on_disk, "盘上没有任何 gitignore 的目录形态条目，正则或前提失效"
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
    for target in ("build-image", "run-image", "smoke-image"):
        # `## ` 不是装饰：help 目标按 `^[a-zA-Z_-]+:.*?## ` 抓行，漏写就等于这发目标
        # 在册名单上不存在（同一份 Makefile 里那条 awk 判据的射程）。
        assert re.search(rf"^{target}:.*## ", text, re.M), f"Makefile 的 {target} 不在场或未进 help"
