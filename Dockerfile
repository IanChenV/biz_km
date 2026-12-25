# 同源单进程的后端镜像：FastAPI 挂在 8000，MySQL 是唯一真相源，Milvus / RustFS 是外部依赖。
#
# 下面这些刻意的事，改之前请先读它们各自挡的是哪一种坏法（编号只在本文件内指代，别抄到别处）：
#
# 1. **基座名走 ARG，不写死 mirror 前缀**（与 `Makefile:LOCAL_MILVUS_IMAGE`、
#    `docker/mirror.override.yml` 同一族规矩）。默认值是官方名，所以部署侧拉到的是上游；
#    本机 Docker Hub 不可达，由 `make build-image` 传 `--build-arg BASE_IMAGE=<mirror>/python:…`。
#    把前缀写进本文件会让所有人跟着拉第三方副本。
# 2. **不在镜像里建前端**。`frontend/dist` 不入库（`.gitignore`），而 npm registry 是
#    另一条网络通路；`KB_WEB_DIST` 的挂载本就是 opt-in（默认后端-only，见 `rules/web.md`）。
#    代价写在明处：这个镜像跑的是接口，不是那九个面。界面档另计。
# 3. **不跑 alembic**。入口是 `uvicorn`，迁移是显式动作（`make migrate`）——把 DDL 塞进
#    容器启动序里，等于让「起了一个副本」自动改库，多副本时是互相踩。
# 4. **交付的是最后一枚阶段（`runtime`），`testbed` 只是本机与排障用的第二枚**。它排在
#    `runtime` 之前、带 dev 依赖、且不 COPY 仓库内容——三条各有闸读，理由见那一节的注释。
#
# 依赖装法用 `uv sync --no-install-project` + `PYTHONPATH=/app/src`，与仓内唯一的运行口径
# （`Makefile:run` 的 `uv run uvicorn kb.main:app`）同一套解析后的 lock，不走第二套装包路径。

ARG BASE_IMAGE=python:3.13-slim

# ---------- 构建阶段：只产 venv，工具链不留进最终层 ----------
FROM ${BASE_IMAGE} AS builder

# UV_VERSION 与 PIP_INDEX_URL 都可覆盖：前者因为 uv.lock 的格式随 uv 大版本变（本机 0.12.5
# 生成），后者因为默认源已被 pyproject 的 [[tool.uv.index]] 钉成镜像域名——这里重复一次是给
# `pip install uv` 用的，那一步发生在读 pyproject 之前。
ARG UV_VERSION=0.12.5
ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
ENV PIP_INDEX_URL=${PIP_INDEX_URL} \
    PIP_NO_CACHE_DIR=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# 先只拷清单：依赖层能命中缓存，改一行业务代码不重装 145 个包。
COPY pyproject.toml uv.lock .python-version ./
RUN python -m pip install --no-cache-dir "uv==${UV_VERSION}" \
    && uv sync --frozen --no-dev --no-install-project

# 装完依赖再拷源码：本仓不装自己（`--no-install-project`），`kb` 由运行期的 PYTHONPATH 提供。
COPY src ./src
COPY migrations ./migrations
COPY alembic.ini ./alembic.ini

# ---------- 测试档：dev 依赖只进这一层，而它不是交付物 ----------
# 验收要的那句是「`make test` 在容器内跑一遍」，而运行阶段**结构上给不了**：`builder` 那发是
# `--no-dev`，pytest 压根不在层里。加一枚阶段而不是往运行层塞工具链，是为了让交付口径一字不动，
# 所以它必须排在 `runtime` **之前**——`docker build .` 默认建最后一枚阶段，而
# `tests/test_packaging.py` 里一族判据都按「最后一枚」取（USER / HEALTHCHECK），阶段一挪它们会
# **继续变绿而判错对象**。
#
# 刻意**不 COPY** tests / docs / .claude：本仓的测试不只测代码（`test_api_docs.py` 读
# `docs/api.md`，`test_rules_index_sizes.py` 读 `.claude/rules/`，交付面那一族闸读 `Dockerfile`
# 自己），把它们送进层得先拆 `.dockerignore` 里那两行——用一堵墙的可靠性换一档便利不值。
# 树由 `make test-image` 在运行期 `tar` 一份**快照**进来，且排除名单挡掉 `./src`——于是
# `/app/src` 留的就是本文件 `COPY` 进去的那一枚，这一档**同时**证「镜像的依赖集」与
# 「镜像自带的 src」。首版是挂载到 `/app`，两件事都是实测才知道的：挂载把 src 盖住（那一档
# 于是压根没跑交付那份代码），且把 I/O 全压在 virtiofs 上——同 47 发用例宿主 10.9s /
# 挂载 84.6s / 快照 32.1s，全库那一通按挂载版推是小时级。快照的口径与边界在
# `rules/environment-07.md`「容器内测试档」一节。
FROM builder AS testbed

# builder 没设 PATH（那是运行阶段的事），这里补上，否则 /opt/venv 里的 pytest 点不到名。
ENV PATH=/opt/venv/bin:/usr/local/bin:$PATH \
    PYTHONPATH=/app/src \
    PYTHONDONTWRITEBYTECODE=1

# 与 builder 同一套「不装自己」：`kb` 由 PYTHONPATH 提供，别为测试档开出第二套装包路径。
# 这一发在同一个 venv 上**增量补** dev 组，于是「测试档 = 生产依赖集 + dev 依赖集」，
# 而不是另起一套解析——否则容器里绿不代表镜像里那套解析够用。
RUN uv sync --frozen --no-install-project

# ---------- 运行阶段：非 root、只带 venv 与源码 ----------
FROM ${BASE_IMAGE} AS runtime

RUN groupadd --gid 10001 kb \
    && useradd --uid 10001 --gid kb --no-create-home \
       --shell /usr/sbin/nologin --comment "biz_km runtime" kb

ENV PATH=/opt/venv/bin:/usr/local/bin:$PATH \
    PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder --chown=kb:kb /app/src /app/src
COPY --from=builder --chown=kb:kb /app/migrations /app/migrations
COPY --from=builder --chown=kb:kb /app/alembic.ini /app/alembic.ini

# 与 `Makefile:run` / `run-web` 同一个端口口径；改这里要同时改它们，否则
# tests/test_packaging.py 的 EXPOSE 断言与部署侧的端口映射会各说各话。
EXPOSE 8000

USER kb:kb

# 探的是 /healthz（liveness）而**不是** /readyz：后者要连 MySQL 与 Milvus 才回绿，而依赖栈
# 不在本镜像里。用 readiness 当存活探针的后果是「进程活着但依赖未接」被编排器反复杀掉，
# 日志里一条应用错误都没有——这一格由 tests/test_packaging.py 钉住，改名即红。
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import sys,urllib.request; r=urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4); sys.exit(0 if r.status == 200 else 1)"]

# 不带 --reload：那是 `make run` 的开发档，进镜像会让每个 worker 都去盯文件系统。
CMD ["uvicorn", "kb.main:app", "--host", "0.0.0.0", "--port", "8000"]
