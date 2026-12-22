r"""SSE 问答端点的**表面首字**量具：真起 uvicorn + `curl -N`，量两个时刻（触网层 + CLI）。

它回答四问，第三问只是前两问的减法——**首字节不含上游**是这把尺子的全部要害：

1. 首个字节什么时候到（`first_byte_at`）——`_run_turn` 在写会话行与问题行**之后**才投
   `RelayHead`（`api/chat.py:352`），所以它**包含**「两行 INSERT + 线程调度 + 帧装配」，
   **不含任何上游往返**。「包含」不等于「主导」：2026-12-14 真跑（`--reuse-session`，续聊少写
   一行会话行）量到首字节与首问那两发**同量级、分不出高低**，所以这一列**不能按 INSERT 次数归因**，
   它更像「起线程 + 拿一次连接」的下界。要把这三项拆开得在 `api/chat.py` 里加计时点，本探针没做。
2. 首个**带正文**的 delta 什么时候到——它才是「检索（一次 embedding + 两路召回 + 一次重排）
   加生成首字」的成本。空串 delta 不算（`api/stream.py:delta_frame` 允许空块落地，判空在发射点）。
3. 两问的差值 = 检索 + 生成的时间。**首字节本身不是 TTFB 的业务含义**，把 1 当成「上游答得多慢」
   是本量具最容易写错的读法。
4. 那一发**发了几次工具**（按 `(tenant_id, x-request-id)` 数 `audit_log` 的行）——它不在帧表里，
   是回读库拿到的第四格。前两问问「等了多久」，这一问问「那段时间里 agent 有没有在动」：
   把两档的 TTFB 差直接读成「agent 更慢」会漏掉这一格，而 §9 要的正是分开。

为什么必须真起进程：`TestClient` 的传输层在 portal 跑完后一次性交整个响应体（在册
`rules/http-entry.md` 的「门禁对 SSE 的四条实测形状」第 1 条），逐行读回的「第一个 delta 在第几秒」
不是首字时刻。为什么观察点用 curl 而不是 httpx：httpx 是我们自己写的代码链路的一部分，
量到的可能是客户端缓冲；curl 与终端之间没有任何我方代码。

七条口径，编号被两个文件的注释引用，改要一起改：

1. **同源**。探针进程与它拉起的 uvicorn / worker 子进程共用一份环境（`env=os.environ` 原样透传），
   于是父进程 `Settings()` 与子进程 `Settings()` 解析出同一批真值。**不在测试里抄第二份地址**——
   抄一份就意味着「探针以为在量 A，实际量的是 B」。
2. **本探针读 `.env`，这是与 `probe_chat_model.py` 的有意偏离**。那把探针用
   `Settings(_env_file=None)` 是为了证「配置项缺位时的行为」；这把探针要的是「运维照 `.env`
   部署起来的那个服务有多慢」，把 `.env` 摘掉就量不到那个部署。
   因此父进程也走默认通路（`Settings()`）。
3. **一发不是容量结论**。`--repeat` 默认 3，报告给 min / median / max，且报告每行自带边界。
   单点观测只能说明「这一天这一发是这样」。
4. **拒答不是失败，也不许写成「端点不发 delta」**。空索引那一发拿不到正文 delta
   （`NO_RELEVANT_SOURCES` 在生成之前返回，`services/generation/answer.py:171`），
   量具判 `REFUSED` 并退 1——它说的是「第二问未量到」，需要 `--seed` 灌真语料才量得到。
   退 1 与退 2 不是一回事（同 `probe_embeddings` 的口径）。
5. **只报计数与时刻，不回显正文、不回显凭据**。问答正文是用户内容；`dashscope_api_key` 一类
   只报有无（长度）不报值。子进程的日志尾巴同理截断后回显。
6. **不进 `make test`**。这把探针没有离线用例覆盖触网那四段（`spawn_server` / `run_streamed` /
   `upload_seed` / `run_worker_drain`）——覆盖得住的部分全在 `probe_first_token_read.py`，
   那些才有 `tests/test_tools_probe_first_token.py`。要人手工跑，且要先有一套真依赖。
   2026-12-22 新增的**库侧**那一读（`count_tool_hops`）不在那句「四段」里：它是纯 SQL，
   SQLite 上能离线钉，所以它的谓词（tenant / request_id / action / target_type 四件）有断言。
7. **档位是请求里点名的，不是探针猜的**。`--mode` 的值域直接取 `api/chat.py` 的两枚常量
   （抄一份字面值就是第二真值源，`ChatMode` 改值那天只有探针不红），可重复以一次跑两档；
   不传时由判定层的 `tiers_of` 折成单档，兜底值仍是 `api/chat.py` 的 `CHAT_MODE_FIXED`——
   **缺省写 `None` 而不是 `[]`**：实测（Python 3.13.3）argparse 在 `default=[]` 时把 **default
   那个列表对象本身**交回（`parsed.mode is default` 为真），于是就地 append 会漏进同一个 parser
   的下一次 parse。`None` 另有一格好处：「没传旗标」与「传了但折成空」分得开，折叠只住一处。
   实测链只从 `meta.chain` 读（读不到就另立一档
   「未报链」），而工具跳数按响应头 `x-request-id` 回读 `audit_log`——**读不到回 None 不回 0**，
   「探针没连上库」与「这条链一跳没发」是两件事（规矩 10）。

退码三态（`exit_code_for`）：`0` = 至少一发量到两个时刻；
`1` = 跑通了但没量到（拒答 / 信封 / 断流）；
`2` = 前置不齐（没 curl、库读不通、坐标不在库里、服务没转绿、Settings 构造期被拒）。

用法（需真 MySQL + RustFS + Milvus + 百炼；见 `docs/progress/p6-round4.md` 的步 X 一节）：

```bash
uv run python -m kb.tools.probe_first_token --tenant-id 1 --user-id 1 --kb-id 1 \
    --seed /path/to/corpus.md --repeat 3

# 两档对照（§9：墙钟差要按 工具跳数 / 首字 TTFB / 生成段 分解，只报总秒数不接受）
uv run python -m kb.tools.probe_first_token --tenant-id 1 --user-id 1 --kb-id 1 \
    --mode fixed --mode agent --followup "那第二条呢？" --repeat 2
```

「有历史 vs 无历史」不再加旗标：带 `--followup` 跑一次，再把指代句当 `--question` 冷发一次。

零 `.commit()`：提交点配额表（`tests/test_app.py::_COMMIT_QUOTA`）按 AST 扫 `src/` 全体，
`tools/` 也在射程内。前置核对走窄 SELECT 只取 `id`，不加载实体——`KnowledgeBase.status` 与
`User.role` 是 `enum_column`，整实体加载会让一条脏值在行加载期就炸（`services/ingest/intake.py`
同一口径）。
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func
from sqlalchemy import select as sa_select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

# 档位字面值的唯一真值源是端点那两枚常量（口径 7）：探针自己抄一份 "fixed" / "agent"，
# `ChatMode` 改值那天就只剩探针不红，而报告已经按旧档名印了好几通。
from ..api.chat import CHAT_MODE_AGENT, CHAT_MODE_FIXED
from ..api.identity import TENANT_HEADER, USER_HEADER
from ..core.config import Settings
from ..core.db_sync import build_session_factory, build_sync_engine
from ..db.models import AuditLog, KnowledgeBase, Tenant, User

# 跳数那一读的 action / target_type 字面值同族：唯一真值源是写账的那份 ledger。
from ..services.agent.ledger import AUDIT_ACTION, AUDIT_TARGET_TYPE

# 下面这一段是**再导出**：本文件是探针的入口名（`python -m kb.tools.probe_first_token`），
# 判定层住在 `probe_first_token_read.py`。纯为再导出而 import 的名字（`Frame` / `classify` /
# `aggregate_of` / `first_delta_frame_of` / `OUTCOME_NOTE` / `tail_text` / `tiers_of` /
# `groups_of` / `plan_turns` 一族，**这份列举是形状举例不是清单**）在本文件里没有引用点，
# 它们出现在下面的 `__all__` 里——那是这个形状唯一的合法证明方式，删一项就少一个对外承诺。
from .probe_first_token_read import (
    CHAT_PATH,
    DEFAULT_PORT,
    DOCUMENTS_PATH,
    DRAIN_COUNTERS,
    DRAIN_MAX_ROUNDS,
    DRAIN_TIMEOUT_SECONDS,
    HOST,
    JOIN_TIMEOUT_SECONDS,
    OUTCOME_NOTE,
    PROBE_QUESTION,
    READ_CHUNK_BYTES,
    READY_PATH,
    REQUEST_TIMEOUT_SECONDS,
    SERVER_READY_TIMEOUT_SECONDS,
    Frame,
    Outcome,
    PlannedTurn,
    Sample,
    Surface,
    aggregate_of,
    answer_seconds_of,
    build_request_argv,
    build_stream_argv,
    chain_of,
    chat_body,
    classify,
    comparison_lines,
    content_type_of_headers,
    exit_code_for,
    first_delta_frame_of,
    group_label_of,
    groups_of,
    head_frame_of,
    parse_frames,
    plan_turns,
    report_lines,
    request_id_of_headers,
    status_code_of_headers,
    tail_text,
    tiers_of,
    to_sample,
    wait_until_ready,
)

# ------------------------------------------------------------------------- 触网层


@dataclass(frozen=True, slots=True)
class ServerHandle:
    """本探针拉起来的那发 uvicorn。`boot_start` 是 Popen **之前**的计时起点。"""

    process: subprocess.Popen[bytes]
    base_url: str
    boot_start: float
    log_path: str


def pick_port(requested: int) -> int:
    """`0` 即绑一个内核分配的空闲端口，随后立刻释放给 uvicorn 去占。

    这中间有竞态（别的进程可能抢走），但比写死一个端口好——写死的那个在并行 worktree 上
    一定撞（同 `rules/environment.md` 里宿主端口那条教训）。
    """
    if requested:
        return requested
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((HOST, 0))
        return int(sock.getsockname()[1])


def spawn_server(port: int, env: Mapping[str, str]) -> ServerHandle:
    """真起一发 uvicorn 子进程（`sys.executable -m uvicorn`，与 `make run` 同一入口）。

    日志**不**走 `stdout=PIPE` 的常驻读取：uvicorn 出错才有用，挂一根没人读的管道会让它在
    日志写满管道缓冲后阻塞在服务端。落到临时文件，失败时截尾巴。
    """
    with tempfile.NamedTemporaryFile(
        prefix="kb-probe-first-token-",
        suffix=".log",
        delete=False,
    ) as log_file:
        log_path = log_file.name
    argv = [
        sys.executable,
        "-m",
        "uvicorn",
        "kb.main:app",
        "--host",
        HOST,
        "--port",
        str(port),
        "--log-level",
        "warning",
    ]
    started = time.perf_counter()
    with Path(log_path).open("ab") as sink:
        process = subprocess.Popen(argv, env=dict(env), stdout=sink, stderr=subprocess.STDOUT)
    return ServerHandle(
        process=process,
        base_url=f"http://{HOST}:{port}",
        boot_start=started,
        log_path=log_path,
    )


def fetch_status(url: str, *, headers: Mapping[str, str] = {}, timeout: float = 5.0) -> int | None:
    """一发 GET，只要状态码（readyz 用）。连不上回 None，**不抛**——轮询期间连不上是常态。"""
    with tempfile.TemporaryDirectory() as workdir:
        dump = Path(workdir) / "headers"
        argv = build_request_argv(url, headers=headers, header_dump=str(dump), timeout=timeout)
        try:
            done = subprocess.run(
                argv, capture_output=True, text=True, check=False, timeout=timeout + 5
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if done.returncode != 0 or not dump.exists():
            return None
        return status_code_of_headers(dump.read_bytes())


def run_streamed(url: str, *, headers: Mapping[str, str], body: str, timeout: float) -> Surface:
    """问答那一发：起 curl，按到达顺序记 (时刻, 字节)。这是本文件唯一一处「计时」。

    curl 的 stderr 走管道但只在退出后读：`--silent --show-error` 的输出是有几句话的量级，
    不可能填满管道缓冲，所以不存在「它写满、我们没读」的死锁面。真出现那种形状，
    `--max-time` 会先把它掐掉。
    """
    with tempfile.TemporaryDirectory() as workdir:
        dump = Path(workdir) / "headers"
        argv = build_stream_argv(
            url,
            headers=headers,
            body=body,
            header_dump=str(dump),
            timeout=timeout,
        )
        started = time.perf_counter()
        process = subprocess.Popen(list(argv), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stdout_fd = process.stdout.fileno() if process.stdout is not None else None
        chunks: list[tuple[float, bytes]] = []
        timed_out = False
        if stdout_fd is None:  # pragma: no cover - 给了 PIPE 就不会走到这里
            return parse_frames((), status=None, content_type="", timed_out=True, curl_exit=-1)
        while True:
            remaining = started + timeout - time.perf_counter()
            if remaining <= 0:
                timed_out = True
                process.kill()
                break
            ready, _, _ = select.select([stdout_fd], [], [], remaining)
            if not ready:
                timed_out = True
                process.kill()
                break
            data = os.read(stdout_fd, READ_CHUNK_BYTES)
            if not data:
                break
            chunks.append((time.perf_counter() - started, data))
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=JOIN_TIMEOUT_SECONDS)
        if process.poll() is None:  # pragma: no cover - wait 超时留下的兜底
            process.kill()
            process.wait(timeout=JOIN_TIMEOUT_SECONDS)
        exit_code = int(process.returncode or 0)
        stderr_tail = _read_tail(process.stderr)
        raw_headers = dump.read_bytes() if dump.exists() else b""
        surface = parse_frames(
            tuple(chunks),
            status=status_code_of_headers(raw_headers),
            content_type=content_type_of_headers(raw_headers),
            timed_out=timed_out,
            curl_exit=exit_code,
        )
        if exit_code != 0 and stderr_tail:
            print(f"curl 尾巴：{stderr_tail}", file=sys.stderr)
        # 归属键挂在 Surface 上而不是另开一条返回值：`x-request-id` 与状态码、content-type
        # 同源于那份 header dump，拆开传就会有两处「读了头但忘了带出去」。
        return replace(surface, request_id=request_id_of_headers(raw_headers))


def upload_seed(
    url: str,
    *,
    headers: Mapping[str, str],
    kb_id: int,
    path: Path,
    timeout: float,
) -> tuple[int | None, str]:
    """把一份文件经**公开端点**灌进去（`POST /v1/documents`），不碰服务层私有函数。

    走 HTTP 而不是直接调 `accept_upload`：上传那三道闸（大小、MIME、摘要）也是这条链的一部分，
    绕开它等于让语料从侧门进库。multipart 那发**不带** `content-type` 头（curl 自己生成 boundary）。
    """
    mime = mimetypes.guess_type(path.name)[0] or ""
    suffix = f";type={mime}" if mime else ""
    with tempfile.TemporaryDirectory() as workdir:
        dump = Path(workdir) / "headers"
        body_path = Path(workdir) / "body"
        argv = build_request_argv(
            url,
            headers=headers,
            form=(f"kb_id={kb_id}", f"file=@{path}{suffix}"),
            header_dump=str(dump),
            output=str(body_path),
            timeout=timeout,
        )
        try:
            done = subprocess.run(
                argv, capture_output=True, text=True, check=False, timeout=timeout + 10
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return None, tail_text(str(exc))
        raw = dump.read_bytes() if dump.exists() else b""
        text = body_path.read_text(errors="replace") if body_path.exists() else ""
        if done.returncode != 0:
            return None, tail_text(done.stderr)
        return status_code_of_headers(raw), tail_text(text)


def run_worker_drain(env: Mapping[str, str]) -> tuple[str, ...]:
    """子进程跑一发一次性 worker 排空队列，只报 `worker_stopped` 的计数字段。

    用子进程而不是就地调 `worker.main()`：进程入口会装信号处理器并自建 engine，嵌在探针进程里
    等于让探针同时是两个进程（口径 1 那句「同源」就废了）。
    """
    argv = [
        sys.executable,
        "-m",
        "kb.processes.worker",
        "--worker-id",
        "probe-first-token",
        "--max-rounds",
        str(DRAIN_MAX_ROUNDS),
        "--heartbeat",
    ]
    try:
        done = subprocess.run(
            argv,
            env=dict(env),
            capture_output=True,
            text=True,
            check=False,
            timeout=DRAIN_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return (f"排空超时（{DRAIN_MAX_ROUNDS} 轮 / {DRAIN_TIMEOUT_SECONDS:g}s 内没跑完）",)
    summary = _last_worker_stopped(done.stdout)
    if summary is None:
        return (f"排空：worker 退 {done.returncode}，日志里没有 worker_stopped 行",)
    counts = " ".join(f"{key}={summary.get(key)}" for key in DRAIN_COUNTERS)
    return (f"排空：worker 退 {done.returncode} {counts}",)


def _last_worker_stopped(stdout: str) -> Mapping[str, Any] | None:
    found: Mapping[str, Any] | None = None
    for line in stdout.splitlines():
        try:
            decoded = json.loads(line)
        except ValueError:
            continue
        if isinstance(decoded, dict) and decoded.get("event") == "worker_stopped":
            found = decoded
    return found


def _read_tail(pipe: Any) -> str:
    if pipe is None:
        return ""
    with suppress(OSError, ValueError):
        return tail_text(pipe.read().decode("utf-8", errors="replace"))
    return ""


# ------------------------------------------------------------------------- 前置核对


@dataclass(frozen=True, slots=True)
class Coordinates:
    """三枚坐标。**只读不写**，一个 `.commit()` 都没有（提交点配额表扫全 `src/`）。"""

    tenant_id: int
    user_id: int
    kb_id: int


def check_coordinates(settings: Settings, coords: Coordinates) -> tuple[str, ...]:
    """坐标不在库里就报话（退 2 的凭据）。

    三处都是窄 SELECT 取 `id`，不加载实体：`KnowledgeBase.status` 与 `User.role` 都是
    `enum_column`，整实体加载会让一条脏值在**行加载期**就炸
    （`services/ingest/intake.py` 同一口径）。
    """
    engine = build_sync_engine(settings)
    try:
        with build_session_factory(engine)() as session:
            missing: list[str] = []
            if session.scalar(sa_select(Tenant.id).where(Tenant.id == coords.tenant_id)) is None:
                missing.append(f"tenant:{coords.tenant_id}")
            user = session.scalar(
                sa_select(User.id).where(
                    User.id == coords.user_id, User.tenant_id == coords.tenant_id
                )
            )
            if user is None:
                missing.append(f"user:{coords.user_id}")
            kb = session.scalar(
                sa_select(KnowledgeBase.id).where(
                    KnowledgeBase.id == coords.kb_id,
                    KnowledgeBase.tenant_id == coords.tenant_id,
                    KnowledgeBase.deleted_at.is_(None),
                )
            )
            if kb is None:
                missing.append(f"kb:{coords.kb_id}")
        return tuple(missing)
    finally:
        engine.dispose()


# ------------------------------------------------------------- 工具跳数那一读（口径 7）


def count_tool_hops(session: Session, *, tenant_id: int, request_id: str) -> int | None:
    """那一发在 `audit_log` 里的工具跳数。**读不到回 None，不回 0**。

    谓词四件，漏一件的坏法各不相同（规矩 14）：漏 `tenant_id` 会把别人的跳数算进这一发；漏
    `action` 会把同一个 `request_id` 下的非工具审计行（答案行那一族）也数成跳；`target_type`
    是另一半契约——`agent_tool_call` 只由 ledger 一处写，但「action 名没变」不等于「形状没变」，
    所以按 ledger 自己那两枚常量一起判。归属键缺席时**连库都不读**：没有 `request_id`
    就没有那一发的身份，数出来的是「库里所有工具账」而不是「这一发的」。

    窄 `count()`，不加载实体：`audit_log.detail` 是 JSON 列，为个数把整行拉回来是白付的往返。
    零 `.commit()`（口径 6）。
    """
    if not request_id:
        return None
    counted = session.scalar(
        sa_select(func.count())
        .select_from(AuditLog)
        .where(
            AuditLog.tenant_id == tenant_id,
            AuditLog.request_id == request_id,
            AuditLog.action == AUDIT_ACTION,
            AuditLog.target_type == AUDIT_TARGET_TYPE,
        )
    )
    return int(counted) if counted is not None else None


@dataclass(frozen=True, slots=True)
class HopReader:
    """回数工具账的那根管子。引擎与租户绑死，**每次读开一根短会话**。

    为什么每次读都新开：那几行 `audit_log` 是问答线程在响应流里写的，而拿一根从探针启动就开着的
    会话去数，读视图冻在它的第一句一致读上（规矩 15 那条：一致读视图冻在第一句**触表**读上）——
    于是两档对照里后跑的那些发全读到同一份旧账，报告却把跳数印成 0。
    """

    engine: Engine
    tenant_id: int

    def count(self, request_id: str) -> int | None:
        """一跳的读数。`count_hops` 是本探针第四格那一道注入缝。"""
        try:
            with build_session_factory(self.engine)() as session:
                return count_tool_hops(session, tenant_id=self.tenant_id, request_id=request_id)
        except SQLAlchemyError as exc:
            # 跳数读不到**不许让整通探针失败**（它只是第四格，其余三列照量），
            # 也**不许静默**（报告那一行会渲染成「未读到」）。只报类型名：原文里带 host 与 user。
            print(f"工具跳数没读到（其余列不受影响）-> {type(exc).__name__}", file=sys.stderr)
            return None

    def close(self) -> None:
        self.engine.dispose()


# ------------------------------------------------------------------------------ CLI


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kb.tools.probe_first_token",
        description="量 POST /v1/chat/stream 的首字节与首个带正文 delta（真起 uvicorn + curl -N）",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help="0 = 自挑端口并自起服务；给定值则打现成服务（不自起）",
    )
    parser.add_argument("--tenant-id", type=int, required=True)
    parser.add_argument("--user-id", type=int, required=True)
    parser.add_argument("--kb-id", type=int, required=True)
    parser.add_argument("--question", default=PROBE_QUESTION)
    parser.add_argument(
        "--followup",
        default=None,
        help="给定就跑两轮（第二轮续用同一会话）；不给只跑一轮。「有历史 vs 无历史」跑两次对照",
    )
    parser.add_argument(
        "--mode",
        action="append",
        # 缺省是 None 而**不是** []：`default=[]` 时 argparse 把 default 那个列表对象本身交回
        # （实测 `parsed.mode is default` 为真），就地 append 会漏进同一个 parser 的下一次 parse。
        # 「没传」的折叠只住 `tiers_of` 一处（口径 7）。
        default=None,
        choices=[CHAT_MODE_FIXED, CHAT_MODE_AGENT],
        help="可重复：一次跑两档对照。值域取自 api/chat.py，不设「both」这类探针侧伪档位",
    )
    parser.add_argument(
        "--seed",
        action="append",
        default=[],
        help="可重复：经 POST /v1/documents 灌进 --kb-id 的文件",
    )
    parser.add_argument(
        "--repeat",
        type=int,
        default=3,
        help="跑几遍；请求数 = repeat * 档数 *（带 --followup 则 2）（一发不是容量结论）",
    )
    parser.add_argument("--timeout", type=float, default=REQUEST_TIMEOUT_SECONDS)
    parser.add_argument(
        "--reuse-session",
        action="store_true",
        help="同档各发（跨 repeat）复用同一会话：续聊少一次会话行 INSERT，与首问不是同一形状。"
        "**代价**是把不同 repeat 的读数并进了同一段历史，两档差值就不再只由链解释",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = Settings()
    except ValidationError as exc:
        # 配置自相矛盾（`core/config.py` 的跨字段构造期闸）。只报字段名不报值——
        # ValidationError 的原文里带着两边的实际取值。
        names = ", ".join(str(item.get("loc")) for item in exc.errors())
        print(f"前置不齐：Settings 构造期被拒 -> {names}", file=sys.stderr)
        return 2
    preflight = _preflight(args, settings)
    if preflight is not None:
        print(f"前置不齐：{preflight}", file=sys.stderr)
        return 2
    coords = Coordinates(tenant_id=args.tenant_id, user_id=args.user_id, kb_id=args.kb_id)
    modes = tiers_of(args.mode, fallback=CHAT_MODE_FIXED)
    try:
        missing = check_coordinates(settings, coords)
    except SQLAlchemyError as exc:
        # 库连不上不是「坐标不在库里」，是前置不齐的另一支。原文里带 host 与 user
        # （`'kbadmin'@'10.0.0.3'` 那一族），只报类型名。裸 traceback 既不给人退 2
        # 也不说该动哪个变量（同 `probe_chat_model.py` 的退 2 口径）。
        print(f"前置不齐：数据库读不通 -> {type(exc).__name__}", file=sys.stderr)
        return 2
    if missing:
        print(
            f"前置不齐：坐标不在库里 -> {', '.join(missing)}（本探针刻意不建租户）",
            file=sys.stderr,
        )
        return 2

    child_env = {**os.environ, "IDENTITY_SOURCE": "trusted_headers"}
    spawned = args.port == DEFAULT_PORT
    port = pick_port(args.port)
    handle: ServerHandle | None = None
    boot_seconds: float | None = None
    # 引擎在这里建一次、`finally` 里 dispose；会话**不在这里建**（口径见 HopReader 的类文档）。
    hops = HopReader(engine=build_sync_engine(settings), tenant_id=coords.tenant_id)
    try:
        if spawned:
            handle = spawn_server(port, env=child_env)
            readyz = f"{handle.base_url}{READY_PATH}"
            deadline = time.perf_counter() + SERVER_READY_TIMEOUT_SECONDS
            if not wait_until_ready(lambda: fetch_status(readyz), deadline=deadline):
                _dump_log(handle.log_path)
                print(
                    f"前置不齐：{readyz} 在 {SERVER_READY_TIMEOUT_SECONDS:g}s 内没转绿",
                    file=sys.stderr,
                )
                return 2
            boot_seconds = time.perf_counter() - handle.boot_start
        base_url = handle.base_url if handle is not None else f"http://{HOST}:{port}"
        identity = {TENANT_HEADER: str(coords.tenant_id), USER_HEADER: str(coords.user_id)}
        plan = plan_turns(
            modes=modes,
            question=args.question,
            followup=args.followup,
            repeat=args.repeat,
        )
        # 这一行不进 `run N` 而是进前言：两档乘两轮乘 repeat 之后「跑了几发」不再显然，
        # 而把 12 发读成 3 发是最便宜的一种错。
        notes: list[str] = [f"档位：{' + '.join(modes)} · 计划 {len(plan)} 发"]
        if args.seed:
            notes.extend(
                _seed_all(
                    base_url,
                    identity=identity,
                    kb_id=coords.kb_id,
                    raw=args.seed,
                    timeout=args.timeout,
                )
            )
            notes.extend(run_worker_drain(child_env))
        samples = _measure(
            base_url,
            identity=identity,
            kb_id=coords.kb_id,
            plan=plan,
            timeout=args.timeout,
            reuse_session=args.reuse_session,
            count_hops=hops.count,
        )
        for line in report_lines(
            samples,
            base_url=base_url,
            spawned=spawned,
            boot_seconds=boot_seconds,
            drain_notes=tuple(notes),
        ):
            print(line)
        return exit_code_for(tuple(sample.outcome for sample in samples))
    finally:
        hops.close()
        if handle is not None:
            _shutdown(handle)


def _preflight(args: argparse.Namespace, settings: Settings) -> str | None:
    """三件不需要碰库就能判的前置。失败话要点名**该补什么**，别只说「不对」。

    `settings` 是 `main` 已经构造好的那一份，**不在这里再 `Settings()` 一次**：构造两次等于
    两个真值源，而 `--seed` 与读数用的是同一对凭据这件事就成了巧合。
    """
    if shutil.which("curl") is None:
        return "PATH 里没有 curl"
    if args.repeat < 1:
        return "--repeat 至少 1"
    if not settings.dashscope_api_key.strip():
        return "DASHSCOPE_API_KEY 为空（只报有无，不回显值）"
    return None


def _measure(
    base_url: str,
    *,
    identity: Mapping[str, str],
    kb_id: int,
    plan: Sequence[PlannedTurn],
    timeout: float,
    reuse_session: bool,
    count_hops: Callable[[str], int | None],
) -> tuple[Sample, ...]:
    """照 `plan_turns` 给出的次序跑。跑次序本身是判定层的决定，这里只兑现它。

    会话续用的键有两档形状：**默认按分组**（同组第一轮 → 第二轮，跨组一律新开——两档共用一个
    会话就等于让一条链抄另一条链的答案）；`--reuse-session` 时**按档位**（把该档所有发并成一个
    会话，那是 2026-12-14 量「续聊少一行会话行」时用的形状，代价是不同 repeat 的历史互相看见）。
    键写成带前缀的串而不是 `str | int` 的混合：两档形状一旦同时在场就会互相撞键，而撞了不报错。
    """
    headers = {**identity, "content-type": "application/json"}
    samples: list[Sample] = []
    sessions: dict[str, int] = {}
    for step in plan:
        chain_key = f"mode:{step.mode}" if reuse_session else f"group:{step.group}"
        body = chat_body(
            question=step.question,
            kb_id=kb_id,
            session_id=sessions.get(chain_key),
            mode=step.mode,
        )
        surface = run_streamed(
            f"{base_url}{CHAT_PATH}", headers=headers, body=body, timeout=timeout
        )
        samples.append(
            to_sample(surface, mode=step.mode, turn=step.turn, hops=count_hops(surface.request_id))
        )
        head = head_frame_of(surface)
        if head is None or not head.parses:
            continue
        raw = head.payload.get("session_id")
        if isinstance(raw, int):
            sessions[chain_key] = raw
    return tuple(samples)


def _seed_all(
    base_url: str,
    *,
    identity: Mapping[str, str],
    kb_id: int,
    raw: Sequence[str],
    timeout: float,
) -> tuple[str, ...]:
    notes: list[str] = []
    for item in raw:
        path = Path(item)
        if not path.is_file():
            notes.append(f"种子文件不在场：{path}")
            continue
        status, body = upload_seed(
            f"{base_url}{DOCUMENTS_PATH}",
            headers=identity,
            kb_id=kb_id,
            path=path,
            timeout=timeout,
        )
        notes.append(f"灌 {path.name}：HTTP {status} {tail_text(body)[:120]}")
    return tuple(notes)


def _dump_log(path: str) -> None:
    with suppress(OSError):
        tail = tail_text(Path(path).read_text(errors="replace"))
        if tail:
            print(f"服务日志尾巴：{tail}", file=sys.stderr)


def _shutdown(handle: ServerHandle) -> None:
    """先 terminate 后 kill：uvicorn 收到 SIGTERM 会走完 lifespan 的 dispose，那是干净退出。"""
    if handle.process.poll() is None:
        handle.process.terminate()
        with suppress(subprocess.TimeoutExpired):
            handle.process.wait(timeout=JOIN_TIMEOUT_SECONDS)
        if handle.process.poll() is None:
            handle.process.kill()
            handle.process.wait(timeout=JOIN_TIMEOUT_SECONDS)
    with suppress(OSError):
        Path(handle.log_path).unlink(missing_ok=True)


__all__ = [
    "CHAT_PATH",
    "DEFAULT_PORT",
    "DOCUMENTS_PATH",
    "OUTCOME_NOTE",
    "PROBE_QUESTION",
    "READY_PATH",
    "Coordinates",
    "Frame",
    "HopReader",
    "Outcome",
    "PlannedTurn",
    "Sample",
    "Surface",
    "aggregate_of",
    "answer_seconds_of",
    "build_parser",
    "build_request_argv",
    "build_stream_argv",
    "chain_of",
    "chat_body",
    "check_coordinates",
    "classify",
    "comparison_lines",
    "content_type_of_headers",
    "count_tool_hops",
    "exit_code_for",
    "first_delta_frame_of",
    "group_label_of",
    "groups_of",
    "head_frame_of",
    "main",
    "parse_frames",
    "plan_turns",
    "report_lines",
    "request_id_of_headers",
    "status_code_of_headers",
    "tail_text",
    "tiers_of",
    "to_sample",
    "wait_until_ready",
]


if __name__ == "__main__":
    raise SystemExit(main())
