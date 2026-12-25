---
paths:
  - "docker-compose.yml"
  - "docker/**"
  - "Makefile"
  - ".env.example"
  - "pyproject.toml"
  - "uv.lock"
  - "src/kb/tools/env_example.py"
  - "tests/test_env_example.py"
  - "tests/test_compose_env.py"
  - ".python-version"
---
# 环境约束与本机 Docker 编排的由来


> **本文件已于 2026-12-22 做分片**：正文逐字搬进同目录 `environment-NN.md`，
> 分片理由与验证见 `docs/progress/context-optimization-2026-12-22.md`。**没有一句规矩被删除**，
> 只做「哪一片在什么路径命中时才进上下文」的切分。别处按小节名引用本模块时，按下表回到对应片。
> 重跑分片用 `.claude/tools/context_rules_split.py`，校验用 `.claude/tools/context_rules_check.py`。

## 分片索引

> 每行是「片名（字节，命中路径）→ 该片内的小节名」。小节名**逐字留在本文件**，
> 所以按小节名引用本模块的指针仍指得到这里；正文在箭头指到的那片，没有一句被删。
> 路径只列前 3 枚（那是该片最贴的几枚），全量以片内 `paths:` 为准。

- `environment-01.md`（5978 字节，命中 `tests/test_env_example.py`, `src/kb/tools/env_example.py`）
  → 环境约束与本机 Docker 编排的由来 / 环境约束 / Python 固定 3.13（`.python-version`）。3.14 下 langchain-milvus 等包 / 「本机跑不动 Standalone」是旧结论，
  2026-12-08 已推翻 / 名字标记 + 字段型两者都命中
- `environment-02.md`（5753 字节，命中 `tests/test_compose_env.py`）
  → 长得像凭据或网络问题而不是它自己
- `environment-03.md`（3673 字节，命中 `docker-compose.yml`, `docker/**`, `Makefile`，另 7 枚见片内）
  → 一次性隔离栈是 `make up-local-stack` / `make down-local-stack` / 但 down 读的也是同一份插值环境 / 步 O 又跑了一次同一套（2026-12-13，`KB_STACK_PREFIX=kbstepo`），三条复用性读数
- `environment-04.md`（6179 字节，命中 `docker-compose.yml`, `docker/**`, `Makefile`，另 7 枚见片内）
  → 故意没拆 / 主栈在册库清单与逐库版本判据
- `environment-05.md`（5583 字节，命中 `src/kb/core/config.py`, `tests/mysql_race_support.py`, `tests/test_api_agent_mysql.py`）
  → 按库名点出来 / `kb_p6r4` 与 `kb_p6r5` 已不在 / 由此得出一条口径 / 2026-12-14 步 X：前置不齐时「只补缺那一员」是允许的，代价写在拆栈那一侧。 / 用 `mysqladmin ping`：实测 8.4.13 下它不带凭据也 / 覆盖率只跑 `make test-cov`（`--cov=src/kb`），**不要**改成 `--cov=kb.ser
- `environment-06.md`（1552 字节，命中 `docker-compose.yml`, `docker/**`, `Makefile`，另 7 枚见片内）
  → ，还有一种更坏的是
- `environment-07.md`（12857 字节，命中 `Dockerfile`, `.dockerignore`, `Makefile`，另 4 枚见片内；**2026-12-24 格 40 在「`if: >-` 的续行」一节追加常载体闸一段，非搬移**）
  → 交付面只有两档，混档会让「跑过」这句话撒谎 / HEALTHCHECK 只许打 liveness，readiness 归编排侧 /
  容器内测试档证的是「套件 × 镜像依赖集 × 镜像自带那份 src」 /
  基座名走 ARG，不写死 mirror 前缀 / `.dockerignore` 是第二道墙，且 `COPY .` 要单独拦 /
  `if: >-` 的续行必须与首行同缩进（CI 那一族唯一的静默坑）

- 别处按名指过来、而不在任何片首行的块内引导句：「2026-12-08 端到端真跑通的容器与迁移读数」→ `environment-02.md`、「down-local-stack 删卷退 127 那次事故与幂等复跑读数」→ `environment-03.md`、「主栈在册库清单补入前的 grep 现量」→ `environment-04.md`、「格 9 指代修复的移前形态」（族内未寻得）。
