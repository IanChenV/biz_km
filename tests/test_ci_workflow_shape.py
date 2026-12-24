"""`.github/workflows/ci.yml` 的第一发本地闸读（2026-12-24 P8 第三轮 格 39-b）。

动笔前现量：判据

    grep -rn --exclude-dir=worktrees -E '(open|read_text|Path)\\([^)]*(workflow|ci\\.yml)' tests/

退 1（零命中）——**没有任何用例把 workflow 的 run 体或结构交给 Python 解析过**。在册那句
「`ci.yml` 本体零闸读」说的正是这件事。本件补的是结构那一半（另一半是取数纪律，仍无载体闸）。

**为什么按「哪种坏法今天没有任何东西会红」挑断言，而不是断「job 集合 == 四道门禁」**：
后者坏在 runner 上会红成一条明确的 make/Actions 错误，属于「会自己报案」的形状；前者五种
坏法全都不会报案，其中三种是**改坏只会让流水线更绿**：

1. `on.pull_request` 一旦带上 `types:`（尤其 `types: [labeled]`），未打标签的 PR 就整条不跑——
   四道门全绿变成「零 run」，而 CI 状态页上看不出缺了东西。这是 `ci.yml` 注释里**明写的裁决**，
   改坏它的人只会看到更绿，因此永远没有反馈。
2. 真库档的标签名打错一个字符 → 该 job 在 PR 上恒 `skipped`，而 **skipped 不是红**。
3. `continue-on-error` 挪到 `make lint` / `make type` / `make test` / `make frontend-build`
   任一步上 → 门禁静默降级成读数，全绿照旧。这一格最贵：它是「门」与「装饰」的差别。
4. `gate-teeth` 摘掉 `needs: [backend]` → 红树上照样注入漂移，长出与本轮无关的假红。
5. workflow 引用的 `make <目标>` 拼错 → 报错在 runner 上（remote-only），但本机断言更直白，
   且它挡的是「目标被改名而没人回头改 ci.yml」这一格。

**两枚 YAML 解析坑（本件的取法全靠它们）**：顶层 `on:` 经 PyYAML 解出的键是**布尔 `True`**
（YAML 1.1 把 `on` 当布尔字面量），故取入口走 `_triggers()`；而 `pull_request:` 与
`workflow_dispatch:` 这种「只有键没有值」的写法解出的是 `None` 而不是 `{}`，判「没有 types」
必须先 `or {}`。
配一发防退化用例（`test_the_trigger_map_resolves_and_is_not_silently_empty`）钉住「取法仍对得上
今天解析出的形状」：入口映射一旦解成空 dict、`jobs` 一旦解空，本件其余各发就是在空容器上断
（`advisory_step_issues` 对零步的 jobs 恒真）——那是本仓「登记表退化成空判据」那一族的同形。

反向对照六发（测试名以 `_fires_on` / `_fire_on` 收尾）拿构造输入喂判据本体，不落盘也不改真文件：
「今天零命中」既可能是干净也可能是判据写歪，两者在断言上逐字同形。其中
`test_the_precheck_detector_fires_on_the_exit_code_only_shape` 喂的是**改动前那一步的逐字正文**，
它同时是 39-a 那条坑的入库证据（curl 拿到 403 退 0，故坏状态码走不到任何分支）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = PROJECT_ROOT / ".github" / "workflows" / "ci.yml"
MAKEFILE = PROJECT_ROOT / "Makefile"

#: 真库档在 PR 上的唯一入口标签。打错一个字符不会红，只会恒 skipped。
INTEGRATION_LABEL = "run-integration-mysql"
#: 四个入口都在册（`push` 那一支是 2026-12-23 放开的第四种入口）。
REQUIRED_TRIGGERS = frozenset({"push", "pull_request", "workflow_dispatch", "schedule"})
#: 四道门禁的 make 目标：任何一枚带上 `continue-on-error` 都是把门降级成读数。
GATE_TARGETS = ("lint", "type", "test", "frontend-build")
#: 镜像预检认好的两个状态码：`-r 0-2047` 命中部分范围回 206，全量回 200。
OK_STATUS_CODES = ("200", "206")
#: 预检那一步的名字标记（按 name 点名，不按步序号——插一步就把锚挪位）。
PRECHECK_MARKER = "镜像可达性预检"
#: 39-a 要求逐字保住的那一句：它说的是「连不上」这一种坏法，不许与「状态码坏」并成一句。
UNREACHABLE_WARNING = (
    "::warning::镜像在 runner 上不可达——uv sync 会走默认源或直接失败，看下一发的读数"
)

#: 改动前（2026-12-24 之前）那一步的逐字正文，**只作构造输入**：判的是 curl 退码，
#: 而 curl 对 403 退 0，于是 `||` 那一支只在连不上 / DNS 失败 / 超时时触发。
OLD_PRECHECK_RUN = """url=$(grep -o 'https://mirrors\\.aliyun\\.com/pypi/[^"]*' uv.lock | head -1)
echo "探针 URL: ${url:0:80}…"
curl -sS -o /dev/null -r 0-2047 --max-time 20 \\
  -w 'range GET http=%{http_code} bytes=%{size_download} time=%{time_total}s\\n' "$url" \\
  || echo "::warning::镜像在 runner 上不可达——uv sync 会走默认源或直接失败，看下一发的读数"
"""


def _workflow() -> dict[Any, Any]:
    assert WORKFLOW.is_file(), f"workflow 不在盘上：{WORKFLOW}"
    loaded = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict), "workflow 顶层不是映射，解析结果无法按结构断"
    return loaded


def _jobs(wf: dict[Any, Any]) -> dict[Any, Any]:
    jobs = wf.get("jobs")
    assert isinstance(jobs, dict) and jobs, "workflow 没有 jobs，本件的断言全部会空过"
    return jobs


def _triggers(wf: dict[Any, Any]) -> dict[Any, Any]:
    """取顶层入口映射。`on:` 在 YAML 1.1 里是布尔字面量，故先 `True` 再 `"on"`。"""
    raw = wf.get(True, wf.get("on"))
    return raw if isinstance(raw, dict) else {}


def _steps(jobs: dict[Any, Any]) -> list[tuple[Any, dict[str, Any]]]:
    out: list[tuple[Any, dict[str, Any]]] = []
    for job, spec in jobs.items():
        for step in (spec or {}).get("steps") or []:
            if isinstance(step, dict):
                out.append((job, step))
    return out


def _step_label(job: str, step: dict[str, Any]) -> str:
    name = str(step.get("name") or "").strip()
    if name:
        return f"{job}/{name}"
    run = str(step.get("run") or "").strip().splitlines()
    return f"{job}/{run[0] if run else '<无名无 run 的步>'}"


def trigger_issues(on: dict[str, Any]) -> list[str]:
    """判据本体：`on.pull_request` 只许是「无 types 的裸入口」。"""
    bad: list[str] = []
    if "pull_request" not in on:
        bad.append("on 里没有 pull_request 入口——四道门不再对 PR 跑")
    else:
        types = (on["pull_request"] or {}).get("types")
        if types:
            bad.append(
                f"on.pull_request 带上了 types={types}：这是 ci.yml 注释里明写否掉的形状"
                "（加 labeled 会让整份工作流在打标签那刻重跑，而未命中事件的 PR 直接零 run）"
            )
    return bad


def label_issues(if_text: str) -> list[str]:
    """判据本体：真库档的标签分支只许点名 `run-integration-mysql`。"""
    found = set(LABEL_CALL.findall(if_text))
    bad: list[str] = []
    if not found:
        bad.append("if 里没有 contains(github.event.pull_request.labels…) 这一支：PR 入口被摘掉")
    elif found != {INTEGRATION_LABEL}:
        extra = sorted(found - {INTEGRATION_LABEL})
        missing = sorted({INTEGRATION_LABEL} - found)
        bad.append(f"标签名不是唯一的 {INTEGRATION_LABEL}：多出 {extra}，缺 {missing}")
    return bad


#: `contains(github.event.pull_request.labels.*.name, '<标签>')`。只认这一支而不扫全部单引号串，
#: 是为了不把 `github.event_name == 'push'` 那四枚事件名误当成标签。
LABEL_CALL = re.compile(
    r"contains\(\s*github\.event\.pull_request\.labels\.\*\.name\s*,\s*'([^']+)'\s*\)"
)


def make_call_for(target: str) -> re.Pattern[str]:
    """认 `make <target>`，且末尾**不许再接名字字符或连字符**。

    用 `(?![\\w-])` 而不是 `\\b`：`\\b` 在 `test` 与 `-cov` 之间就是词边界，于是
    `make test-cov` 会被读成 `make test`——把一道「没有闸的数字」误报成「被静默的门禁」。
    """
    return re.compile(rf"(?<![A-Za-z0-9_-])make\s+{re.escape(target)}(?![\w-])")


def advisory_step_issues(jobs: dict[Any, Any]) -> list[str]:
    """判据本体：`continue-on-error` 只许落在镜像预检那一步，绝不许落在四道门禁上。"""
    bad: list[str] = []
    for job, step in _steps(jobs):
        if not step.get("continue-on-error"):
            continue
        label = _step_label(job, step)
        run = str(step.get("run") or "")
        silenced = [t for t in GATE_TARGETS if make_call_for(t).search(run)]
        if silenced:
            bad.append(
                f"{label} 带 continue-on-error 而它跑的是门禁目标 {silenced}——门被降级成读数"
            )
        elif PRECHECK_MARKER not in label:
            bad.append(f"{label} 带 continue-on-error 却不是镜像预检那一步——静默档位只给它")
    return bad


def teeth_needs_issues(jobs: dict[Any, Any]) -> list[str]:
    """判据本体：`gate-teeth` 必须等 backend。"""
    spec = jobs.get("gate-teeth")
    if spec is None:
        return ["jobs 里没有 gate-teeth 那一档"]
    needs = spec.get("needs")
    needed = list(needs) if isinstance(needs, (list, tuple)) else ([needs] if needs else [])
    if "backend" not in needed:
        return [f"gate-teeth 的 needs 不含 backend（实际 {needed or '无'}）：红树上量不出新东西"]
    return []


def make_target_issues(run_bodies: list[str], targets: set[str]) -> list[str]:
    """判据本体：workflow 里每一发 `make <目标>` 都得真在 Makefile 里。"""
    used = {m for body in run_bodies for m in MAKE_CALL.findall(body)}
    bad: list[str] = []
    if not used:
        bad.append("没从任何 run 正文里解析到 make 调用——判据失配或 run 形状变了")
    missing = sorted(t for t in used if t not in targets)
    if missing:
        bad.append(f"workflow 调了 Makefile 里不存在的目标：{missing}")
    return bad


MAKE_CALL = re.compile(r"(?<![A-Za-z0-9_-])make\s+([A-Za-z][A-Za-z0-9_-]*)")
MAKE_TARGET = re.compile(r"(?m)^([A-Za-z0-9_.\-]+):")


def precheck_issues(run: str) -> list[str]:
    """判据本体（39-a）：预检必须**先判退码、再判状态码**，两族坏法各说一句。

    五项缺一即红，理由各不相同：
    - 没先取退码 ⇒ 坏状态码与连不上只能共用一支；
    - 用 `--fail`/`-f` ⇒ 403 被折进退码 22，又并成一支（这正是本条要避免的省事改法）；
    - 没有状态码白名单 ⇒ 判的还是退码；
    - 「状态码坏」那句话缺席或与「不可达」同句 ⇒ 两种坏法互相顶话（规矩 10）；
    - 「连不上」那句被改写 ⇒ 在册措辞丢了，两句话的分工没人复核。
    """
    bad: list[str] = []
    if UNREACHABLE_WARNING not in run:
        bad.append("「连不上」那一句 ::warning:: 不在场或被改写：它点名的是一种独立的坏法")
    if re.search(r"(?<!\S)-f(?!\S)", run) or re.search(r"--fail\b", run):
        bad.append("curl 用了 --fail/-f：坏状态码会被折进退码，两种坏法又并成一支")
    if not re.search(r"\|\|\s*rc=\$\?", run):
        bad.append("没有 `|| rc=$?` 这一环：退码没被先取下来，判据无从分叉")
    seen = {c for c in OK_STATUS_CODES if re.search(rf"\b{c}\b", run)}
    if seen != set(OK_STATUS_CODES):
        bad.append(f"状态码白名单不完整，只见到 {sorted(seen)}（应含 {list(OK_STATUS_CODES)}）")
    warnings = re.findall(r"::warning::[^\"\n]*", run)
    status_said = [w for w in warnings if "状态码" in w]
    if not status_said:
        bad.append("没有为「答复了但状态码坏」单说一句 ::warning::")
    if any(("状态码" in w and "不可达" in w) for w in warnings):
        bad.append("「状态码坏」与「连不上」并成了一句：两种坏法不许互相顶话")
    if len(set(warnings)) < 2:
        bad.append(f"预检只交出 {len(set(warnings))} 句 ::warning::，两族坏法分不开")
    return bad


def folded_line_issues(if_text: str) -> list[str]:
    """判据本体：`if: >-` 的续行必须与首行同缩进，解出来得是单行。

    同族口径在 `rules/environment-07.md`「`if: >-` 的续行必须与首行同缩进」：折叠标量只折
    「与首行齐平」的换行，比首行更缩进的行按字面量保留 `\\n`——yml 不炸、lint 不炸、肉眼看
    也像对的，而 Actions 的求值器能不能吃换行本仓没有量具能证。
    """
    if "\n" in if_text:
        return [f"if 的值里含 {if_text.count(chr(10))} 枚换行：`>-` 的续行没有与首行同缩进"]
    if "||" not in if_text:
        return ["if 里没有 ||：真库档的四个入口条件被改写，先回答它现在按什么判"]
    return []


# --- 对真文件断 ---------------------------------------------------------------


def test_the_trigger_map_resolves_and_is_not_silently_empty() -> None:
    """防退化：入口映射必须真解出东西。空 dict 会让下面四条恒真，而 CI 从没被谁守过。"""
    wf = _workflow()
    assert True in wf or "on" in wf, "顶层既没有 `on` 也没有布尔 True 键——`on:` 那一格被改掉了"
    on = _triggers(wf)
    assert on, "入口映射解成空：`on:` 的取法（布尔 True 键）与实际形状脱节了"
    missing = sorted(REQUIRED_TRIGGERS - set(on))
    assert not missing, f"少了入口 {missing}；现量 {sorted(str(k) for k in on)}"
    assert "integration-mysql" in _jobs(wf), "真库档那一档不在 jobs 里"


def test_pull_request_trigger_carries_no_types() -> None:
    assert not trigger_issues(_triggers(_workflow()))


def test_the_pr_entry_condition_is_spelled_exactly() -> None:
    """标签名按字面钉死：打错一个字符不会红，只会让真库档在 PR 上恒 skipped。"""
    spec = _jobs(_workflow())["integration-mysql"]
    assert not label_issues(str(spec.get("if") or ""))


def test_the_integration_if_is_a_single_folded_line() -> None:
    spec = _jobs(_workflow())["integration-mysql"]
    assert not folded_line_issues(str(spec.get("if") or ""))


def test_continue_on_error_appears_only_on_the_mirror_precheck() -> None:
    jobs = _jobs(_workflow())
    assert not advisory_step_issues(jobs)
    precheck = _precheck_step(jobs)
    assert precheck.get("continue-on-error") is True, (
        "预检那一步不再带 continue-on-error：镜像抖一下就会红掉整条流水线，而它的定位是读数不是门"
    )


def test_gate_teeth_still_waits_for_backend() -> None:
    assert not teeth_needs_issues(_jobs(_workflow()))


def test_every_make_target_the_workflow_calls_exists() -> None:
    bodies = [str(step.get("run") or "") for _, step in _steps(_jobs(_workflow()))]
    targets = set(MAKE_TARGET.findall(MAKEFILE.read_text(encoding="utf-8")))
    assert targets, "没从 Makefile 解析出任何目标，判据失配"
    assert not make_target_issues(bodies, targets)


def test_the_mirror_precheck_judges_status_code_and_not_only_exit_code() -> None:
    """39-a：坏状态码必须被**说出**，而不是只被打印。"""
    run = _precheck_run(_jobs(_workflow()))
    assert not precheck_issues(run)


def _precheck_step(jobs: dict[Any, Any]) -> dict[str, Any]:
    hits = [step for _, step in _steps(jobs) if PRECHECK_MARKER in str(step.get("name") or "")]
    assert len(hits) == 1, f"按名字点到的镜像预检步应有 1 枚，实际 {len(hits)}"
    return hits[0]


def _precheck_run(jobs: dict[Any, Any]) -> str:
    return str(_precheck_step(jobs).get("run") or "")


# --- 反向对照：判据自己必须有牙齿 ---------------------------------------------


def test_the_pr_entry_detector_fires_on_a_labeled_types_list() -> None:
    """喂三种坏法：加 types、整枚入口被摘掉、以及「裸入口」的正当形态不得报。"""
    assert trigger_issues({"pull_request": {"types": ["labeled"]}})
    assert trigger_issues({})
    assert not trigger_issues({"pull_request": None}), "None 是 `pull_request:` 的解析结果，正当"
    assert not trigger_issues({"pull_request": {"branches": ["main"]}})


def test_the_label_detector_fires_on_a_typo_and_on_a_missing_branch() -> None:
    good = (
        "${{ github.event_name == 'schedule' || contains("
        "github.event.pull_request.labels.*.name, 'run-integration-mysql') }}"
    )
    assert not label_issues(good)
    typo = good.replace(INTEGRATION_LABEL, "run-integration-mysq")
    assert label_issues(typo), "少写一个字符必须报——否则 skipped 没人看得见"
    assert label_issues(good.replace(f"'{INTEGRATION_LABEL}'", "'mysql-integration-run'"))
    assert label_issues("${{ github.event_name == 'schedule' }}")


def test_the_advisory_detector_fires_on_a_silenced_gate() -> None:
    """把 continue-on-error 挪到 `make lint` 上必须报；挪到预检上不许报。"""
    silenced = {
        "backend": {
            "steps": [
                {"name": "跑 lint", "continue-on-error": True, "run": "make lint\nmake test-cov\n"}
            ]
        }
    }
    bad = advisory_step_issues(silenced)
    assert bad, "门禁步带上 continue-on-error 却没被抓到，本条闸就是空判据"
    # 报错要点名被降级的那道门，且 `make test-cov` 不许被算成 `make test`（后缀不同是两个目标）
    assert bad == [
        "backend/跑 lint 带 continue-on-error 而它跑的是门禁目标 ['lint']——门被降级成读数"
    ]
    allowed = {
        "backend": {
            "steps": [
                {
                    "name": "镜像可达性预检（读数，不判成败）",
                    "continue-on-error": True,
                    "run": "curl -sS",
                }
            ]
        }
    }
    assert not advisory_step_issues(allowed)
    assert make_call_for("test").search("make test\n")
    assert not make_call_for("test").search("make test-cov\n")


def test_the_teeth_and_make_detectors_fire_on_their_bad_shapes() -> None:
    assert teeth_needs_issues({"gate-teeth": {"steps": []}})
    assert teeth_needs_issues({"gate-teeth": {"needs": "frontend", "steps": []}})
    assert not teeth_needs_issues({"gate-teeth": {"needs": ["backend"], "steps": []}})
    assert not teeth_needs_issues({"gate-teeth": {"needs": "backend", "steps": []}})

    real = {"sync", "lint", "type", "test", "frontend-install", "frontend-build", "migrate"}
    assert not make_target_issues(["run: make sync\nmake test\n"], real)
    assert make_target_issues(["make lintx\n"], real)
    assert make_target_issues(["echo 这里没有 make 调用\n"], real), "解析不到 make 调用要报，别空过"


def test_the_precheck_detector_fires_on_the_exit_code_only_shape() -> None:
    """39-a 的入库证据：改动前那一步（逐字抄在 `OLD_PRECHECK_RUN`）必须被判据判红。

    这一发在改 ci.yml **之前**就该绿——它钉的是「判据抓得住那格坑」，不是「坑还在」。
    """
    bad = precheck_issues(OLD_PRECHECK_RUN)
    assert bad, "判据抓不到只判退码的那种形状，于是 39-a 改完也是恒真"
    assert any("rc=$?" in line for line in bad), bad
    assert any("状态码" in line for line in bad), bad


def test_the_folded_line_detector_fires_on_a_hanging_continuation() -> None:
    aligned = "${{ a == 'x' || b == 'y' }}"
    assert not folded_line_issues(aligned)
    assert folded_line_issues("${{ a == 'x' ||\n      b == 'y' }}")
    assert folded_line_issues("${{ github.event_name == 'schedule' }}")
