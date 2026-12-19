"""两个**真子进程**常驻 worker 并跑：领取不相交、SIGTERM 打断、崩在半路留下的租约（默认 skip）。

跑法（只有 MySQL 必须真，理由见下）。**库名那一格是占位**：本文件不建表也不迁移，要指一枚
**已在 head** 的 scratch 库——取数用的 `kb_p6r4` 自 2026-12-19 起已不在主栈，在册清单与口径见
`.claude/rules/environment.md`「主栈在册库清单」一节：

    RUN_INTEGRATION=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3306 MYSQL_USER=kb \\
      MYSQL_PASSWORD=xxx MYSQL_DATABASE=<已在 head 的 scratch 库> \\
      uv run pytest tests/test_worker_processes_mysql.py -q --no-cov

**这一份补的是哪一格。** `tests/test_workers_claim_mysql.py:28-31` 自陈过一条边界：那里的并发
是两条真连接，证的是行锁与 `SKIP LOCKED` 的语义，**不是**「两个常驻 worker 进程并跑」——
后者的交叠还包含领取之外的三样（信号处理器、心跳线程、`run_once` 的两处提交）。全仓此前
**从未起过第二个 worker 进程**。本文件走的是生产入口 `python -m kb.processes.worker`，
与运维手敲的那条命令同一个装配根，所以「装配根真跑通」这句话第一次不是从替身级借来的。

**为什么必须是子进程而不是线程**：`processes/worker.py:440-443` 明写信号处理器只在主线程装
（非主线程时 `signal.signal` 抛 `ValueError`），所以同进程内并跑两个 worker 只能走
`run_worker(..., should_stop=...)` 那条缝，拿不到「SIGTERM 打断」这个形状。进程内的那一半
（两个心跳持有者互不踩）在 `test_worker_lease_mysql.py`，两边各证一半、不互相顶替。

**领取不分租户，所以量具的前置是「全队列干净」**：`claim_next_jobs` 的谓词只筛 `status` 与
`run_after`，**不带租户**（一个 worker 池服务全部租户，这是设计），排序是 `run_after ASC, id ASC`
且 `NULL run_after` 排在任何值之前。于是库里**任何**历史遗留的 pending 行——id 必然比本文件新造的
小——会被我的子进程先吃掉，「每进程领满 R 条」就跑成假红。`_seed_pool` 因此先数一遍外来可领行并
**当场断言为 0**（不是 skip：这是量具前置没满足，红话要指向「该清哪张表」）。顺带这也是这条事实的
运维含义：坏行滞留在队列里会让后来租户的作业排到它后面，见 `docs/progress/p6-round4.md` 步 T。

**前置按 kind 收窄到只剩 MySQL**（这是本轮的设计取舍，不是偷懒）：`main(argv)` 走
`open_connections`（`processes/worker.py:355-403`）会同时开 MySQL 引擎、索引客户端、对象存储
客户端，装配期躲不掉，但三样里只有 MySQL 需要真值——

- 索引侧：`MILVUS_URI=""` 即嵌入式 Lite（`vectorstore/client.py:158-175`，Lite 模式配 token 会
  `ValidationError`）。**每个子进程给自己的 `MILVUS_LITE_PATH`**：Lite 是单进程嵌入式库，
  三个进程共用一个文件测的是它的文件锁而不是队列，那会把读数脏掉。
- 存储侧：`services/storage/config.py` 只在构造期校验 endpoint 形状 / 桶名 / 凭据**字节长度**，
  而 `open_connections` 的注记 `:376-377` 明写「存储那个 `open_client` **不发请求**」——装配
  不等于连通，所以长度合规的假凭据足够，且本文件的作业一次都不碰桶。
- 上游侧：`build_handlers` 无条件调 `settings.require_dashscope_key()`（`worker.py:298-301`），
  而它只在**空白**时抛（`core/config.py:311-314`）⇒ 非空假值即可。灌的是 ACL_RECOMPUTE，
  那条通路不走上游模型（`build_handlers` 的注记：ACL 侧连 `breaker` / `retry` 都不传）。

**这一份不证什么**：不证 PARSE / CHUNK / EMBED 体内的并发（那是
`tests/test_ingest_hop_race_mysql.py` 双连接的活）；不证「真进程里心跳线程把 `locked_at` 推前」
——心跳间隔 = `CLAIM_TIMEOUT_SECONDS // 3` = **300 秒墙上时钟**（`workers/heartbeat.py:82`），
而 `main(argv)` 只透传 `--heartbeat` 开关、没有任何间隔/时钟缝（`worker.py:582`），要看见第二拍
就得真睡五分钟。**本轮不为读数加运维旋钮**（给测试开生产旗标是拿产品面换读数），那一格指名属
下一轮，前提是先给 `main(argv)` 一个间隔缝。

**读数从哪来**：`processes/worker.py:588-600` 在退出前发一条 `worker_stopped` 结构化日志，字段
就是 `LoopSummary` 的全部计数，且 `core/logging.py` 的渲染器是 JSON、stream 是 stdout。
所以断言直接解析那一行，**不改 `src/kb/` 一个字节**。日志里可能有 pymysql 的原文（含主机与账号），
本文件的失败话术因此只取 `last_failure` 的**类型名前缀**，绝不整行回显。

**并发上传的同摘要去重竞态、逐跳谓词竞态不在这里**——见 `docs/progress/p6-round4.md` 的分工。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

import factories as f
from kb.core.config import Settings
from kb.db.models import IngestJob, KnowledgeBase, Tenant
from kb.db.models.enums import JobKind, JobStatus
from kb.db.models.job import CLAIM_TIMEOUT_SECONDS
from kb.services.acl import AclTrigger
from kb.workers import claim_next_jobs, enqueue, reclaim_stale
from kb.workers.dispatch import TRIGGER_PAYLOAD_KEY

pytestmark = pytest.mark.integration

if os.environ.get("RUN_INTEGRATION") != "1":
    pytest.skip(
        "集成测试需显式开启：RUN_INTEGRATION=1（且 MYSQL_* 指得到一个真 MySQL 8.4）",
        allow_module_level=True,
    )

#: 仓库根：子进程必须从这里起，`Settings` 的 `env_file=".env"` 与 `kb` 包的解析路径才与本机
#: 手敲 `make worker` 完全一致（环境变量优先于文件，见该文件前提 12）。
_REPO_ROOT = Path(__file__).resolve().parents[1]

#: 第一格的形状：**N 个进程 x 每进程 R 轮**，池子深度刻意留余量。
#: `RUN_ONCE_BATCH = 1`（一轮最多领一条），所以「N 个进程各跑满 R 轮」需要 `N*R` 条作业；
#: 余量 `_SLACK` 的作用是保证「没领满」只可能是**空手轮次**，而不是队列见底。
#:
#: **「每个进程必然领满 R 条」这句今天被真库实测否证了**（2026-12-14，一次性 scratch 库
#: `kb_p6r4`，探针 `/tmp/p6r4_probe{11,12,13}.py`）：并跑时出现空手轮是**正常读数**。机制在
#: 那条领取语句的**锁范围**上——`performance_schema.data_locks` 直接看得见：优化器走
#: `(status, run_after)` 的 range 计划时，A 只锁它领走的 3 行；一旦换成聚簇索引全扫 + filesort
#: （几十行的池子正好落在这个成本区间），A 锁住的是**全表 11 条记录**（10 行 + supremum），
#: 于是 B 的 `SKIP LOCKED` 合法地一条都没得领。空手不丢作业（下一轮重领），代价是白睡一次
#: `WORKER_IDLE_POLL_SECONDS` 并烧掉一次 `--max-rounds` 预算。**所以本文件只钉归属史，空手数
#: 照实记进台账**；把它当缺陷去动 `claim_next_jobs` 是独立一轮的裁决（读它的人别顺手改）。
_PROCESSES = 3
_ROUNDS = 6
_SLACK = 6
_POOL = _PROCESSES * _ROUNDS + _SLACK

#: 子进程启动（解释器 + pymilvus 导入）与退出码回收的余量。取宽是为了让「慢机器」
#: 不把门禁跑成假红；这一格的真耗时在毫秒级。
_STARTUP_TIMEOUT_SECONDS = 90.0
_EXIT_TIMEOUT_SECONDS = 60.0

#: 轮询库现状的间隔。第二格靠它抓「正在跑 handler 的那一刻」，50 毫秒足够。
_POLL_SECONDS = 0.05


def _wipe_children(eng: Engine, tenant_id: int) -> None:
    """按租户清**作业与文档**，留住租户与知识库（模块夹具要复用它们）。

    次序是子表在前——`ingest_job.document_id` 是 `SET NULL`，先删 document 会把作业变成
    「没有 document 的孤行」，而 `enqueue._require_target` 校验的正是那个坐标。
    """
    with eng.begin() as conn:
        conn.execute(text("delete from ingest_job where tenant_id = :t"), {"t": tenant_id})
        conn.execute(
            text(
                "delete from document_acl where document_id in "
                "(select id from document where tenant_id = :t)"
            ),
            {"t": tenant_id},
        )
        conn.execute(text("delete from document where tenant_id = :t"), {"t": tenant_id})


def _wipe_all(eng: Engine, tenant_id: int) -> None:
    _wipe_children(eng, tenant_id)
    with eng.begin() as conn:
        conn.execute(text("delete from knowledge_base where tenant_id = :t"), {"t": tenant_id})
        conn.execute(text("delete from tenant where id = :t"), {"t": tenant_id})


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    settings = Settings()
    if not settings.mysql_password:
        pytest.skip("mysql_password 未配置，跳过真进程并发复核")
    eng = create_engine(settings.mysql_sync_dsn, poolclass=NullPool, future=True)
    with eng.connect() as probe:
        version = probe.execute(text("select @@version")).scalar()
    if not isinstance(version, str) or not version.startswith("8."):
        pytest.skip(f"DSN 指向的不是 MySQL 8.x（{version!r}），本文件只审 8.4 的形状")
        return
    try:
        yield eng
    finally:
        eng.dispose()


@pytest.fixture(scope="module")
def anchor(engine: Engine) -> Iterator[tuple[int, int]]:
    """一份租户 + 知识库，模块内复用。ID 是自增出来的，所以清场按**读回来的 id**而非硬编码。

    租户哨件按进程号取后缀：同一个真库上可能同时跑着别的 worktree 的同名文件，撞了 slug 会让
    两边互相删对方的数据（`docs/progress/p6-round3.md` 步 S 第 6 条那条口径的由来）。
    """
    with Session(engine) as session:
        tenant = f.make_tenant(session, slug=f"p6r4-proc-{os.getpid()}")
        kb = f.make_kb(session, tenant, slug="p6r4-proc-kb")
        session.commit()
        ids = (tenant.id, kb.id)
    try:
        yield ids
    finally:
        _wipe_all(engine, ids[0])


@pytest.fixture(autouse=True)
def clean(anchor: tuple[int, int], engine: Engine) -> Iterator[None]:
    """每例前后各清一次作业与文档：多条用例按行数断言，顺序不能影响结果。"""
    _wipe_children(engine, anchor[0])
    yield
    _wipe_children(engine, anchor[0])


# ---------------------------------------------------------------------------
# 子进程的形状
# ---------------------------------------------------------------------------


def _worker_env(tmp_path: Path, worker_id: str, **overrides: str) -> dict[str, str]:
    """子进程环境：从**当前进程环境**派生，只覆盖必须收窄的三样。

    真值不抄第二份——MySQL 那些项原样透传，测试自己的 `Settings()` 与子进程解析的是同一份环境。
    每进程一枚私有 Lite 文件（模块 docstring 的理由），假凭据只让装配过得了。
    """
    env = dict(os.environ)
    env.update(
        {
            "MILVUS_URI": "",
            "MILVUS_LITE_PATH": str(tmp_path / f"{worker_id}.db"),
            "S3_ENDPOINT": "127.0.0.1:9000",
            "S3_ACCESS_KEY": "proc-test-access",
            "S3_SECRET_KEY": "proc-test-secret-8",
            "S3_BUCKET": "kb-proc-test",
            "S3_SECURE": "false",
            "DASHSCOPE_API_KEY": "proc-test-dashscope-key",
            "LOG_LEVEL": "INFO",
        }
    )
    env.update(overrides)
    return env


def _spawn(
    tmp_path: Path,
    worker_id: str,
    argv: list[str],
    **env_overrides: str,
) -> tuple[subprocess.Popen[str], Path]:
    """起一个真 worker 进程。stdout/stderr 落文件而不是管道：管道写满会把子进程堵在
    `write` 上，那副形状与「卡在某条作业里」在外部看不出来。"""
    log = tmp_path / f"{worker_id}.log"
    with log.open("w", encoding="utf-8") as handle:
        proc = subprocess.Popen(
            [sys.executable, "-m", "kb.processes.worker", "--worker-id", worker_id, *argv],
            cwd=str(_REPO_ROOT),
            env=_worker_env(tmp_path, worker_id, **env_overrides),
            stdout=handle,
            stderr=subprocess.STDOUT,
            text=True,
        )
    # 父侧句柄立刻关：子进程持有的是复制过去的 fd，留着只会漏描述符
    return proc, log


def _finish(proc: subprocess.Popen[str], log: Path, timeout: float) -> tuple[int, str]:
    """等到退出，超时则 `kill` 再断言——**不留孤儿进程**，否则下一例是在跟上一例抢队列。"""
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=timeout)
        log_text = log.read_text(encoding="utf-8")
        raise AssertionError(
            f"worker 未在 {timeout}s 内退出；已回收，日志尾段 {log_text[-200:]!r}"
        ) from None
    return code, log.read_text(encoding="utf-8")


def _summary(text: str) -> dict[str, Any]:
    """取最后一条 `worker_stopped` 的 JSON。找不到时只回显**行的键名**，不回显内容。"""
    for line in reversed(text.splitlines()):
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and payload.get("event") == "worker_stopped":
            return payload
    keys = [sorted(json.loads(line).keys()) for line in text.splitlines() if line.startswith("{")]
    msg = f"没解析到 worker_stopped 那行；日志里的 JSON 行键集是 {keys!r}"
    raise AssertionError(msg[:600])


def _wait_for(predicate: Callable[[], bool], what: str, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(_POLL_SECONDS)
    raise AssertionError(f"等待超时：{what}")


# ---------------------------------------------------------------------------
# 库现状的读法
# ---------------------------------------------------------------------------


def _foreign_claimable(eng: Engine, tenant_id: int) -> int:
    """别的租户留在队列里、我的子进程会先吃掉的行数。

    只数「可领」的档（pending / running），终态行不算——谓词不会领它们，混进来只会把红话说错。
    """
    with Session(eng) as session:
        return int(
            session.scalar(
                select(func.count())
                .select_from(IngestJob)
                .where(
                    IngestJob.tenant_id != tenant_id,
                    IngestJob.status.in_([JobStatus.PENDING.value, JobStatus.RUNNING.value]),
                )
            )
            or 0
        )


def _seed_pool(anchor: tuple[int, int], eng: Engine, count: int, *, max_attempts: int) -> list[int]:
    """造 `count` 篇文档 + 每篇一条 ACL_RECOMPUTE 作业，并**提交**。

    提交是硬的：不提交的话子进程根本看不见这些行（`test_workers_claim_mysql.py:149-155` 同口径）。
    每篇文档一条作业、`document_id` 各不相同，于是作业之间不共享 `materialize_document_acl`
    那把 document 行锁——第一格要量的是**领取**互斥，不是 handler 内部串行。

    开造前先断全队列没有外来可领行：领取谓词不分租户，外来行的 id 一定更小因而一定先被领走，
    「每进程领满 R 条」会从产品结论退化成「谁的行先进过队」。模块 docstring 有完整理由。
    """
    tenant_id, kb_id = anchor
    foreign = _foreign_claimable(eng, tenant_id)
    assert foreign == 0, (
        f"队列里有 {foreign} 行属于别的租户且仍可领取，本文件的计数断言不成立。"
        "这是量具前置未满足（不是产品缺陷）：清点 ingest_job 里 pending/running 的外来行后重跑。"
    )
    ids: list[int] = []
    with Session(eng) as session:
        tenant = session.get(Tenant, tenant_id)
        kb = session.get(KnowledgeBase, kb_id)
        assert tenant is not None and kb is not None
        for index in range(count):
            doc = f.make_document(session, tenant, kb, title=f"并发族 {index}")
            ids.append(
                enqueue(
                    session,
                    tenant_id=tenant_id,
                    kind=JobKind.ACL_RECOMPUTE,
                    document_id=doc.id,
                    payload={TRIGGER_PAYLOAD_KEY: AclTrigger.GRANT_ADDED.value},
                    max_attempts=max_attempts,
                ).id
            )
        session.commit()
    return ids


def _rows(eng: Engine, ids: list[int]) -> list[tuple[int, str, int, str | None]]:
    """(id, status, attempts, locked_by)。新建连接读，绕开 identity map 与旧快照。"""
    with Session(eng) as session:
        found = session.execute(
            select(IngestJob.id, IngestJob.status, IngestJob.attempts, IngestJob.locked_by).where(
                IngestJob.id.in_(ids)
            )
        ).all()
    return [(row[0], str(row[1]), int(row[2]), row[3]) for row in found]


def _row(eng: Engine, job_id: int) -> tuple[str, int, str | None, datetime | None]:
    with Session(eng) as session:
        found = session.execute(
            select(
                IngestJob.status, IngestJob.attempts, IngestJob.locked_by, IngestJob.locked_at
            ).where(IngestJob.id == job_id)
        ).one()
    return (str(found[0]), int(found[1]), found[2], found[3])


# ---------------------------------------------------------------------------
# 1. 两个以上真进程共队：领取互不相交
# ---------------------------------------------------------------------------


def test_n_worker_processes_partition_the_queue(
    anchor: tuple[int, int], engine: Engine, tmp_path: Path
) -> None:
    """`_PROCESSES` 个真 worker 同时吃一个队列：**没有一条 job 被领过两次**。

    这是本文件存在的全部理由——替身级结构上给不出这个结论（SQLite 静默丢掉 `FOR UPDATE
    SKIP LOCKED`，`test_workers_claim.py:987-1002` 钉着），双连接那一格又只证到「两条连接」。

    断的是**归属史**，不是成败：

    - `sum(attempts) == sum(claimed)`：进程日志里报的领取数与库里记的领取次数逐一对得上；
    - `attempts >= 1 的行数 == sum(claimed)`：于是每条被领过的行**只被领过一次**（顶替的
      形状——两次 `attempts +1` 或一次领取没落库——都会让这两个数分叉）；
    - `locked_by` 的取值集恰好是那 N 个进程，且互不相同的行数 == 总领取数 ⇒ 两个进程没抢到同一行。

    成败分布**只记录不断言**：handler 若因缺前置判死，那是 `rejected`，是读数不是失败；
    为了凑 `succeeded == N` 去把 CHUNK / EMBED 的产物手搓一遍，会把这一格变成在证夹具。

    **领取数同样只记录不断言**，而且这不是保守，是被实测否证过一次：本文件首版写着
    `total == N*R`（「池子有余量所以一轮都不该空手」），真跑出来是 16/18。追查落到锁范围上
    ——见 `_POOL` 那段的三条探针读数。所以这里改成断一条**闭合等式**：未被领取的行数
    == 余量 + 空手轮次。它把日志侧与库侧扣在一起，任一侧说谎就不成立，而它不猜「该不该空手」。
    """
    ids = _seed_pool(anchor, engine, _POOL, max_attempts=1)
    assert len(ids) == _POOL

    started: list[tuple[str, subprocess.Popen[str], Path]] = []
    for index in range(_PROCESSES):
        worker_id = f"proc-{index}"
        proc, log = _spawn(tmp_path, worker_id, ["--max-rounds", str(_ROUNDS), "--heartbeat"])
        started.append((worker_id, proc, log))
    worker_ids = {wid for wid, _, _ in started}

    summaries: dict[str, dict[str, Any]] = {}
    exit_codes: dict[str, int] = {}
    for worker_id, proc, log in started:
        code, text = _finish(proc, log, _EXIT_TIMEOUT_SECONDS)
        exit_codes[worker_id] = code
        summaries[worker_id] = _summary(text)

    claimed = {wid: int(payload["claimed"]) for wid, payload in summaries.items()}
    total = sum(claimed.values())
    rows = _rows(engine, ids)
    touched = [row for row in rows if row[2] > 0]

    # —— 归属史三条
    assert total == sum(row[2] for row in rows), "进程报的领取数与库里的 attempts 不等"
    assert total == len(touched), "有 job 被领了不止一次（或某次领取没落库）"
    assert {row[3] for row in touched} == worker_ids, (
        "locked_by 出现了第三个值，或有进程一行都没抢到"
    )
    assert all(row[2] == 1 for row in touched), "max_attempts=1 的行被重复领取"

    # —— 轮次预算是确定的（`--max-rounds` 由进程自己数），领取数不是（见 `_POOL` 处那段实测）
    assert all(int(p["rounds"]) == _ROUNDS for p in summaries.values())
    assert total <= _PROCESSES * _ROUNDS
    assert len({row[0] for row in touched}) == total

    # 空手轮次 = 跑掉的轮 - 领到的条。**只记录不判红**：它是并跑的正常读数，不是缺陷。
    empty_rounds = sum(int(p["rounds"]) - int(p["claimed"]) for p in summaries.values())

    # 成败分布写进台账，不进断言（见 docstring）
    distribution = {
        "empty_rounds": empty_rounds,
        "claimed_total": total,
        "pool": _POOL,
        "per_worker": {
            wid: {
                "claimed": claimed[wid],
                "succeeded": int(p["succeeded"]),
                "failed": int(p["failed"]),
                "aborted": int(p["aborted"]),
                "reclaimed": int(p["reclaimed"]),
                "stop_reason": str(p["stop_reason"]),
                "exit": exit_codes[wid],
            }
            for wid, p in summaries.items()
        },
    }
    print(json.dumps(distribution, ensure_ascii=False, sort_keys=True))

    # 没领走的行仍是 pending 且没人碰过，且**逐条对得上空手数**：
    # 未被领取 = 池子 - 领取 = (N*R + 余量) - (N*R - 空手) = 余量 + 空手。
    # 这条等式把「日志报的领取数」与「库里的现状」扣在一起，任一侧说谎它就不闭合。
    untouched = len([row for row in rows if row[1] == JobStatus.PENDING.value and row[2] == 0])
    assert untouched == _SLACK + empty_rounds, (
        f"未领取行数 {untouched} 与余量 + 空手轮次 {_SLACK + empty_rounds} 不吻合"
    )


# ---------------------------------------------------------------------------
# 2a. SIGTERM 打断：善终、退码 0、stop_reason 说清是谁让它停的
# ---------------------------------------------------------------------------


def test_sigterm_stops_a_resident_worker_cleanly(
    anchor: tuple[int, int], engine: Engine, tmp_path: Path
) -> None:
    """常驻 worker（没有 `--max-rounds`）被 SIGTERM 打断：**退码 0 且 `stop_reason == stopped`**。

    只有真子进程碰得到这一格（`handled_signals` 只能在主线程装）。它是那条 docstring 主张
    （`exit_code_for` 只读 `stop_reason`，`STOPPED` 与 `ROUNDS_EXHAUSTED` 都算善终）第一次
    有真进程读数。

    **退码在这里没有分辨力**：`exit_code_for`（`worker.py:477-486`）按设计不读 `aborted`
    （docstring `:482`「`LeaseLostError` 是常规竞争结果」），所以易主的账只能从 `worker_stopped`
    那行的 `aborted` / `reclaimed` 两格里读——这也是本文件为什么解析日志而不是只看退码。

    停的时机挑在**空手轮询那一刻**（先把种子跑空再发信号）：那才是运维敲 `systemctl stop` 时
    的常见形状，也让 `StopChannel.sleep` 被 Event 提前唤醒这条路径确定地被走到。
    """
    ids = _seed_pool(anchor, engine, 4, max_attempts=3)
    proc, log = _spawn(tmp_path, "proc-term", ["--heartbeat"])
    try:
        _wait_for(
            lambda: all(row[1] != JobStatus.PENDING.value for row in _rows(engine, ids)),
            "worker 把四颗种子跑完",
            timeout=_STARTUP_TIMEOUT_SECONDS,
        )
        proc.terminate()
        code, text = _finish(proc, log, _EXIT_TIMEOUT_SECONDS)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=_EXIT_TIMEOUT_SECONDS)

    payload = _summary(text)
    assert code == 0, f"SIGTERM 不该是非零退码（收到 {code}）"
    assert payload["stop_reason"] == "stopped"
    assert int(payload["claimed"]) == 4
    assert int(payload["succeeded"]) + int(payload["failed"]) == 4
    # 易主与故障两格应当干净：这一格里没有第二个持有者，也没有连不上库
    assert int(payload["aborted"]) == 0
    assert int(payload["reclaimed"]) == 0
    assert payload["last_failure"] == ""
    # `--max-rounds` 没给 ⇒ 是信号让它停的，不是跑满
    assert int(payload["rounds"]) >= 4
    print(
        json.dumps(
            {
                "exit": code,
                "stop_reason": payload["stop_reason"],
                "rounds": int(payload["rounds"]),
                "claimed": int(payload["claimed"]),
                "succeeded": int(payload["succeeded"]),
                "failed": int(payload["failed"]),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )


# ---------------------------------------------------------------------------
# 2b. 崩在半路的租约：真进程留下的 running 行，回收算易主不算失败
# ---------------------------------------------------------------------------


def test_a_row_left_running_by_a_dead_process_is_reclaimed_not_failed(
    anchor: tuple[int, int], engine: Engine, tmp_path: Path
) -> None:
    """进程死在 handler 里 ⇒ 那行留在 `running`，下一班**按易主收回**而不是按失败重计 attempts。

    怎么让它**确定地**停在 handler 里（不是靠采样撞运气）：`materialize_document_acl` 对 document
    主行取 `FOR UPDATE` 且本层不提交（`hop_acl.py` 的第四条硬约束），所以测试自己先占住那把行锁，
    子进程就会在领取**之后**、写库之前阻塞。此刻 `status == running` 且 `locked_by` 是那个 PID
    对应的标识——它已经是**库里的事实**，不需要我伪造。

    `SIGKILL` 之后：连接被内核关掉，MySQL 回滚那个未完成的事务，而**已提交的领取留在原地**——
    这就是「进程被 OOM 杀掉」在队列里的形状。然后推时钟过 `CLAIM_TIMEOUT_SECONDS`，用注入时钟
    走 `reclaim_stale`（租期不必真等 900 秒，`run_once` / `reclaim_stale` 全收显式 `now=`）。

    断的两件事是一件事的两面：**回收不 `attempts +1`**（`settle.py:286-287`「计数在领取时记过，
    再记一次会让被 OOM 杀掉比正常抛异常双倍消耗预算」），于是它还在队里、还能被下一班领走；
    走 `fail` 那条路则会 +1 并在 `attempts >= max_attempts` 时判死。种子用 `max_attempts=3`
    就是为了这两个分支在这里还分得开。
    """
    tenant_id, _ = anchor
    ids = _seed_pool(anchor, engine, 1, max_attempts=3)
    job_id = ids[0]
    with Session(engine) as session:
        document_id = session.scalar(select(IngestJob.document_id).where(IngestJob.id == job_id))
        assert document_id is not None

    proc, log = _spawn(tmp_path, "proc-dead", ["--heartbeat"])
    holder = engine.connect()
    try:
        # 占住 document 主行：领取不受影响（谓词看的是 ingest_job），handler 会撞在这把锁上
        holder.begin()  # 显式开事务：autocommit 下锁会在语句结束就放
        holder.execute(text("select id from document where id = :d for update"), {"d": document_id})
        _wait_for(
            lambda: _row(engine, job_id)[0] == JobStatus.RUNNING.value,
            "worker 领到 job 并停在 handler 里",
            timeout=_STARTUP_TIMEOUT_SECONDS,
        )
        proc.kill()
        code = proc.wait(timeout=_EXIT_TIMEOUT_SECONDS)
        assert code != 0, "SIGKILL 之后不该是善终退码（那样这一格证的就不是崩溃）"
        _log_text = log.read_text(encoding="utf-8")
        # 被 -9 的进程没有机会打 worker_stopped：那一行**不该存在**，这也是读数
        assert "worker_stopped" not in _log_text
    finally:
        holder.rollback()
        holder.close()
        if proc.poll() is None:
            proc.kill()

    # —— 库里真的留下一行 running，持有者是那个死掉的进程
    status, attempts, locked_by, locked_at = _row(engine, job_id)
    assert status == JobStatus.RUNNING.value
    assert attempts == 1
    assert locked_by == "proc-dead"
    assert locked_at is not None
    dead_row = [status, attempts, locked_by]

    # —— 推过期：租约还没到，此刻回收应当一枚都不动
    with Session(engine) as session:
        too_early = reclaim_stale(
            session, now=locked_at + timedelta(seconds=CLAIM_TIMEOUT_SECONDS - 1)
        )
        session.commit()
    assert too_early.total == 0

    # —— 过期之后：requeued 而不是 exhausted，且 attempts 不涨
    with Session(engine) as session:
        result = reclaim_stale(
            session, now=locked_at + timedelta(seconds=CLAIM_TIMEOUT_SECONDS + 1)
        )
        session.commit()
    assert result.requeued == (job_id,)
    assert result.exhausted == ()

    status, attempts, locked_by, _ = _row(engine, job_id)
    assert status == JobStatus.PENDING.value
    assert attempts == 1, "回收不该再给 attempts +1"
    assert locked_by is None

    # —— 下一班真能把它领走。`run_after` 要现读：回收走的是与 `fail` 同一套退避
    # （`settle.py:288`），于是这行虽然回了 pending 却仍在退避窗里——按「回收即领得到」写会假红。
    with Session(engine) as session:
        run_after = session.scalar(select(IngestJob.run_after).where(IngestJob.id == job_id))
        assert run_after is not None and run_after > locked_at
        claimed = claim_next_jobs(
            session, worker_id="proc-successor", now=run_after + timedelta(seconds=1)
        )
        session.commit()
    assert [job.job_id for job in claimed] == [job_id]
    assert claimed[0].tenant_id == tenant_id
    print(
        json.dumps(
            {
                "SIGKILL_exit": code,
                "worker_stopped_logged": "worker_stopped" in _log_text,
                "row_when_dead": dead_row,
                "reclaim_at_minus_1s": too_early.total,
                "requeued": list(result.requeued),
                "exhausted": list(result.exhausted),
                "attempts_after_reclaim": attempts,
                "backoff_seconds": round((run_after - locked_at).total_seconds(), 3),
                "successor_claimed": [job.worker_id for job in claimed],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )


# ---------------------------------------------------------------------------
# 3. 库连不上时退 0 —— main docstring 那条运维陷阱的第一次读数
# ---------------------------------------------------------------------------


def test_unreachable_mysql_exits_green_with_a_named_failure(
    tmp_path: Path,
) -> None:
    """DSN 指向一个没人听的端口：`--max-rounds 1` 的 worker **退 0**，而账上写着 1 次故障。

    `main` 的 docstring（`worker.py:505-508`）明写：MySQL 是惰性的——库不可达时**装配成功**，
    失败发生在循环里，于是 `--max-rounds` 到点会退 0 而不是 2。那句话到今天都是纸面主张，
    而它是运维最容易读反的一条：`退 0` 不等于「库是通的」。这一格把它钉成读数。

    （连续故障烧掉预算是另一条路：`WORKER_MAX_CONSECUTIVE_FAILURES = 5` 会给
    `FAILURES_EXHAUSTED` → 非零退码。所以这里必须只跑 1 轮——**这一格证的正是
    「退 0 与库坏了同时成立」那个窗口**，不是「坏库总是非零」。）

    `last_failure` 里含 pymysql 原文（主机、账号、`using password`），断言只取**类型名前缀**，
    失败话术也不回显整行——日志可以细，测试输出不该成为凭据的第二落点。
    """
    proc, log = _spawn(
        tmp_path,
        "proc-dead-db",
        ["--max-rounds", "1"],
        MYSQL_HOST="127.0.0.1",
        MYSQL_PORT="13999",
    )
    code, text = _finish(proc, log, _EXIT_TIMEOUT_SECONDS)

    payload = _summary(text)
    assert code == 0, f"惰性连接下退码应当是 0（收到 {code}）"
    assert payload["stop_reason"] == "rounds_exhausted"
    assert int(payload["claimed"]) == 0
    assert int(payload["rounds"]) == 1
    assert int(payload["failures"]) == 1
    failure = str(payload["last_failure"])
    assert failure.startswith("OperationalError"), failure.split(":", 1)[0]
    print(
        json.dumps(
            {
                "exit": code,
                "stop_reason": payload["stop_reason"],
                "rounds": int(payload["rounds"]),
                "failures": int(payload["failures"]),
                "claimed": int(payload["claimed"]),
                "failure_type": failure.split(":", 1)[0],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
