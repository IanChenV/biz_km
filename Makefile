.DEFAULT_GOAL := help
PY ?= .venv/bin/python
UV ?= uv

# 官方镜像名那套（部署侧）与本机 mirror 那套（Docker Hub 不可达，见 CLAUDE.md 环境约束节）
# 分开，不把 mirror 前缀写进 docker-compose.yml——那会让部署侧拉到第三方仓库的副本。
COMPOSE ?= docker compose
COMPOSE_FILES ?= -f docker-compose.yml
MIRROR_COMPOSE_FILES = -f docker-compose.yml -f docker/mirror.override.yml
# 覆盖 DOCKER_CONFIG 是为了绕开 credsStore: desktop（本机 docker-credential-desktop 不在 PATH，
# 报错长得像凭据问题而不是网络问题）。代价是连带藏掉 currentContext 与 CLI 插件：
# 所以 daemon 地址要显式给（见下面的 LOCAL_DOCKER_HOST），且那个 config.json 里必须有
# cliPluginsExtraDirs，否则 `docker compose` 直接 unknown command（两条都在 2026-12-08 反证过）。
# 两处都可被环境变量覆盖，别把它们当常量改死。
LOCAL_DOCKER_CONFIG ?= /tmp/dockcfg
# 用 DOCKER_HOST 环境变量而不是 `docker compose -H …`：`-H` 是 docker 的**全局**旗标，必须
# 出现在 compose 子命令**之前**。写成 `docker compose -H unix://…` 实测直接
# `unknown shorthand flag: 'H'`——而这个错 `make -n` 看不出来（它只打印不执行），
# 是 2026-12-08 真跑一次才炸出来的。环境变量两条路都解析到同一个 daemon，
# up-local / down-local / ps-local 因此能用同一个口径，不必各记各的旗标位置。
LOCAL_DOCKER_HOST ?= unix://$(HOME)/.docker/run/docker.sock
# 那份 config.json 的准备工作（含 cliPluginsExtraDirs，否则 compose 子命令直接 unknown command）。
# 提成变量而不是在两个目标里各抄一遍：up-local 与 up-local-stack 必须共用同一个 daemon 口径，
# 分头记旗标位置正是 2026-12-08 那次 `docker compose -H …` 炸出来的形状。
LOCAL_DOCKER_PREP = mkdir -p $(LOCAL_DOCKER_CONFIG) ; test -f $(LOCAL_DOCKER_CONFIG)/config.json || printf '{\n  "auths": {},\n  "cliPluginsExtraDirs": ["%s/.docker/cli-plugins", "/opt/homebrew/lib/docker/cli-plugins", "/usr/local/lib/docker/cli-plugins"]\n}\n' "$(HOME)" > $(LOCAL_DOCKER_CONFIG)/config.json
LOCAL_DOCKER_ENV = DOCKER_CONFIG=$(LOCAL_DOCKER_CONFIG) DOCKER_HOST=$(LOCAL_DOCKER_HOST)
# 隔离栈用的 mirror 镜像名。tag 在这里写死是有意的：这两个默认值只服务本机（Docker Hub 不可达），
# 部署侧的 `up` 与手敲的 milvus.yml 仍然靠 .env 里运维自己 pin 的 MILVUS_IMAGE / RUSTFS_IMAGE。
# 可覆盖（`make up-local-stack LOCAL_MILVUS_IMAGE=…`），换版本前先核 `docker/milvus.yml` 头部
# 那条「2.5.x 建集合直接被拒」的实测结论。
LOCAL_MILVUS_IMAGE ?= docker.m.daocloud.io/milvusdb/milvus:v2.6.8
LOCAL_RUSTFS_IMAGE ?= docker.m.daocloud.io/rustfs/rustfs:1.0.7
# 只起部分服务：make up-local SVC="mysql redis"。并行轨道各占一个 worktree 时，
# 宿主的端口与 container_name 是共享的（rustfs 的 9000/9001 只有一个位置），
# 「整套起不来」不等于「一件都不该起」。只作用于 up-local：部署侧的 up 保持原样，
# 不给它加分叉。空值等价于全起，所以不传就是原来的行为。
SVC ?=
# 隔离栈的前缀，两个来源等价：`make up-local-stack KB_STACK_PREFIX=kbstepl`（compose 自己要读的
# 名字）与 `make up-local-stack STACK_PREFIX=kbstepl`（只给 make 用，不指望它被导出到配方环境——
# 命令行变量会不会进子进程环境取决于 GNU make 的导出规则，这里不赌它）。
STACK_NAME = $(or $(KB_STACK_PREFIX),$(STACK_PREFIX))

.PHONY: help sync up up-local up-local-stack down down-local down-local-stack ps-local down-volumes lint fmt type test test-cov eval run run-web worker bootstrap probe-agent-real migrate revision env-example frontend-install frontend-build web-dev web-dev-bypass build-image run-image smoke-image clean

help: ## 显示可用命令
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-16s %s\n", $$1, $$2}'

sync: ## 安装/更新依赖（锁定 uv.lock）
	$(UV) sync --all-groups

up: ## 启动依赖：MySQL / Redis / RustFS（官方镜像名；本机请改用 up-local）
	$(COMPOSE) $(COMPOSE_FILES) up -d

down: ## 停止本地依赖
	$(COMPOSE) $(COMPOSE_FILES) down

up-local: ## 本机启动依赖（走 mirror，需 Docker 运行时已起）；SVC="mysql redis" 只起部分
	@$(LOCAL_DOCKER_PREP)
	$(LOCAL_DOCKER_ENV) $(COMPOSE) $(MIRROR_COMPOSE_FILES) up -d $(SVC)

# 一次性隔离栈：同一份定义换前缀与端口再跑一遍（真 MySQL 8.4 + 真 RustFS），再叠一发
# `docker/milvus.yml` 起真 Milvus standalone——两个 compose project，不是合并成一份。
# 合并那条路（一次 -f 两份文件）刻意没走：两份文件各有一个 `rustfs` 服务，merge 时
# `ports` 是**追加**而不是替换、`networks` 一处有一处没有，要跑通得往已证文件里塞 `!override`。
# 前缀必须显式给（KB_STACK_PREFIX= 或 STACK_PREFIX=）：不设时 docker-compose.yml 回落到
# `kb-*` 与 3306/9000，那就是主栈本身。COMPOSE_PROJECT_NAME 跟着前缀走是硬要求——
# 命名卷的前缀来自 project name 而不是 KB_STACK_PREFIX，只给后者会让两套 mysqld
# 共挂同一个 biz_km_mysql-data（2026-12-11 实测，比端口冲突严重：静默且推迟到 1045 才炸）。
# 凭据不在这里生成也不在这里读：compose 自己从调用方环境或 .env 插值，那对 `:?` 守卫
# 会在 config 阶段把空值炸出来（`SVC=` 挡不住整文件插值，所以 mysql 单独起也得给 S3_*）。
# 并跑第二套时除了 KB_*_PORT，还要给 KB_MILVUS_NETWORK 换个名字：默认 `kb` 是写死在网络名上的
# 共享资源，撞上别人建的同名网络时 compose 只 warn 不报错（两种撞法都在 2026-12-13 量过，
# 见 docker/milvus.yml 头部）。
up-local-stack: ## 起一次性隔离栈（真 MySQL + RustFS + Milvus standalone），前缀见注释
	@test -n "$(STACK_NAME)" || (echo "要给前缀：make up-local-stack KB_STACK_PREFIX=kbstepl KB_MYSQL_PORT=… KB_RUSTFS_PORT=…" && echo "不设时回落到主栈的 kb-* 与 3306/9000" >&2; exit 1)
	@$(LOCAL_DOCKER_PREP)
	$(LOCAL_DOCKER_ENV) KB_STACK_PREFIX=$(STACK_NAME) COMPOSE_PROJECT_NAME=$(STACK_NAME) $(COMPOSE) $(MIRROR_COMPOSE_FILES) up -d
	$(LOCAL_DOCKER_ENV) COMPOSE_PROJECT_NAME=$(STACK_NAME)-srv MILVUS_IMAGE=$(LOCAL_MILVUS_IMAGE) RUSTFS_IMAGE=$(LOCAL_RUSTFS_IMAGE) $(COMPOSE) -f docker/milvus.yml up -d
	@echo "隔离栈前缀 $(STACK_NAME) 已起；宿主端口取 KB_MYSQL_PORT / KB_RUSTFS_PORT / KB_MILVUS_PORT（默认 3306 / 9000 / 19530，并跑时要让开）"

# 拆干净要有证据：compose 的 down 只管它自己 project 的资源，命名卷要显式删
# （`down -v` 会顺手删卷，但主栈与隔离栈共用一份定义时「顺手」的代价是别人的数据）。
# 网络随 down 走：探针实测过同名网络被第二个 project 静默复用，所以留下的网络不是无害残留。
down-local-stack: ## 拆一次性隔离栈（两个 project + <前缀>_* 卷），主栈容器与卷不碰
	@test -n "$(STACK_NAME)" || (echo "要给前缀：make down-local-stack KB_STACK_PREFIX=kbstepl" >&2; exit 1)
	@$(LOCAL_DOCKER_PREP)
	-KB_STACK_PREFIX=$(STACK_NAME) $(LOCAL_DOCKER_ENV) COMPOSE_PROJECT_NAME=$(STACK_NAME) $(COMPOSE) $(MIRROR_COMPOSE_FILES) down
	-$(LOCAL_DOCKER_ENV) COMPOSE_PROJECT_NAME=$(STACK_NAME)-srv MILVUS_IMAGE=$(LOCAL_MILVUS_IMAGE) RUSTFS_IMAGE=$(LOCAL_RUSTFS_IMAGE) $(COMPOSE) -f docker/milvus.yml down
	@vols=$$($(LOCAL_DOCKER_ENV) docker volume ls -q | grep -E "^$(STACK_NAME)(-srv)?_" || true); \
	 if [ -n "$$vols" ]; then \
	   echo $$vols | DOCKER_CONFIG=$(LOCAL_DOCKER_CONFIG) DOCKER_HOST=$(LOCAL_DOCKER_HOST) xargs docker volume rm; \
	 else echo "隔离栈 $(STACK_NAME) 无遗留卷"; fi
# 那两个 daemon 变量必须挂在 xargs **自己身上**（由它继承给 docker），不能写成
# `xargs $(LOCAL_DOCKER_ENV) docker …`：那种形状下 xargs 把第一个词 `DOCKER_CONFIG=…` 当成
# 程序名去 exec，报 `No such file or directory` 退 127。2026-12-13 真跑 down-local-stack 时
# 炸的就是这一处——前面两个 project 的 down 都已成功，只有删卷这一步失败，且卷静默留在库里。

down-local: ## 本机停止依赖（与 up-local 同一套 config/host，否则停的是另一个上下文）
	$(LOCAL_DOCKER_ENV) $(COMPOSE) $(MIRROR_COMPOSE_FILES) down

ps-local: ## 看本机依赖的容器与健康检查状态
	@DOCKER_CONFIG=$(LOCAL_DOCKER_CONFIG) DOCKER_HOST=$(LOCAL_DOCKER_HOST) docker ps --format '{{.Names}}\t{{.Status}}\t{{.Image}}'

down-volumes: ## 停止并清空本地依赖数据（不可恢复）
	$(COMPOSE) $(COMPOSE_FILES) down -v

lint: ## Ruff 静态检查
	$(UV) run ruff check src tests

fmt: ## Ruff 自动格式化 + 修复
	$(UV) run ruff format src tests
	$(UV) run ruff check --fix src tests

type: ## mypy 类型检查
	$(UV) run mypy src

test: ## 运行测试
	$(UV) run pytest -q

test-cov: ## 运行测试并输出覆盖率
	$(UV) run pytest --cov=src/kb --cov-report=term-missing -q

eval: ## 单跑 P5 金标闸（Lite + 替身向量，读数含义边界见该文件 docstring）
	$(UV) run pytest tests/test_eval_golden.py -q --no-cov

run: ## 启动 API（热重载）
	$(UV) run uvicorn kb.main:app --reload --host 0.0.0.0 --port 8000

# 常驻 worker 与 `run` 同族：前台跑、退出码给编排器（0 善终 / 1 连续故障到上限 / 2 装配失败），
# 所以这里不后台化、不加重启循环——那是 supervisor 的事，make 目标只管「怎么起」。
# ARGS 是给一次性维护与本机验收的口子（`make worker ARGS="--max-rounds 1"`），
# 不传就是原来的常驻行为。旗标名与 `python -m kb.processes.worker --help` 一致，别在这再包一层。
worker: ## 启动常驻 worker（传 ARGS="--max-rounds 1" 跑一次性批次）
	$(UV) run python -m kb.processes.worker $(ARGS)

# 与 `worker` 同族的两点：前台跑、退出码是给运维读的三态（0 引导完成 / 1 判据拒 / 2 跑不起来）；
# 不同族的一点是**它是一次性命令而不是常驻进程**，所以这里不做后台化也不给重试口子。
# ARGS 传的是旗标（`make bootstrap ARGS="--tenant-slug acme --username alice"`），
# 旗标名与 `python -m kb.processes.bootstrap --help` 一致，别在这再包一层。
# **口令不进这里**： argv 里出现 `--password` 会被 argparse 直接拒（未注册该旗标），
# 引导在 tty 上 `getpass` 读两次。因此这一发**不能从管道与非交互 CI 里跑**（退 2 且库里零字节）。
bootstrap: ## 冷启动引导：建第一个租户 + 根部门 + 第一个 super_admin（口令走 tty）
	$(UV) run python -m kb.processes.bootstrap $(ARGS)

# 探针族里唯一一枚**要打网络**的。退码三态由 `probe_agent_tasks.main` 自己定
# （0 = 表配叫基线 / 1 = 跑通但某问未成立 / 2 = 没跑成），这里只原样透出去，不吞码也不加
# `|| true`——那会把「这一跑没读数」洗成一次成功。
# 为什么要把它做成 target：2026-12-23 用户两次把长命令粘贴进终端都折了行，第二次折下来
# 探针按**默认全桩档**跑成一整张绿表（台账格 31 §12）。处方越长越容易被粘贴切碎，
# 所以把旗标组合钉在这里，人只敲一枚短名字。
# **key 不进这里**：只读已导出的进程环境（`kb/tools/launch_env.py` 的启动快照语义），
# 本目标既不读也不写 `.env`；空或未导出就当场退 2——那比一次看着像基线的桩跑有用。
probe-agent-real: ## 真上游档的 agent 任务面基线（需先 export DASHSCOPE_API_KEY）
	@bash scripts/probe_agent_real.sh $(ARGS)

revision: ## 依据模型变更生成 Alembic 迁移
	$(UV) run alembic revision --autogenerate -m "$(m)"

migrate: ## 应用迁移到最新版本
	$(UV) run alembic upgrade head

env-example: ## 依据 Settings 生成 .env.example
	@$(UV) run python -m kb.tools.env_example > .env.example.new \
		&& mv .env.example.new .env.example \
		&& echo "written .env.example" \
		|| (rm -f .env.example.new; echo "FAILED: 未改动 .env.example" >&2; exit 1)

# 前端一族（P8 第一轮）。为什么必须存在：`frontend/` 的源文件不在 `make lint` / `make type` /
# `make test` 三套 Python 工具配置的射程内（那是刻意的，见 docs/progress/p8-round1.md
# 「同源静态挂载与第一份前端产物的读数」第 5 槽），所以没有目标就等于
# 「前端类型正确」这句话只在有人记得手敲 npm run build 时才成立。
FRONTEND_DIR ?= frontend
NPM ?= npm
# `run-web` 不并进 `run` 的理由是那条装配期抛错：`KB_WEB_DIST` 设了而目录不在场即
# RuntimeError（`src/kb/api/static.py` 的 `mount_web`，判据与理由在其 docstring），
# 并进去会让「只想跑后端」的那一发红在一个与它无关的目录上。所以另起一发，且它先建产物。
WEB_DIST ?= $(FRONTEND_DIR)/dist
# 两个本地默认值走 `?=`（与 LOCAL_MILVUS_IMAGE 同一族）：命令行与环境变量都能盖掉，
# 不做成硬编码——`IDENTITY_SOURCE` 是三档旋钮，`AUTH_COOKIE_SECURE` 在无 TLS 的本机必须是 false，
# 两者写死在配方里都会盖掉运维 `.env` 里的选择。生产侧仍由 `.env` 决定。
IDENTITY_SOURCE ?= session
AUTH_COOKIE_SECURE ?= false

frontend-install: ## 装前端依赖（走 package-lock.json，对照 sync 之于 uv.lock）
	cd $(FRONTEND_DIR) && $(NPM) ci

frontend-build: ## 构建前端产物（内含 vue-tsc 类型门，红即不出 dist）
	cd $(FRONTEND_DIR) && $(NPM) run build

web-dev: ## 起 Vite 开发服务器（5173 经 proxy 打到 8000；不构成同源验收）
	cd $(FRONTEND_DIR) && $(NPM) run dev

# 旁路开关走**进程环境变量**而不是 `frontend/.env`：一是 `.env*` 在本仓对代理禁写（模板只由
# `make env-example` 生成，那是后端那一套），二是一份入库的 `.env` 会让「旁路开着」变成默认状态，
# 而这个开关的全部安全性来自「默认关且只在 DEV 生效」。Vite 的 loadEnv 让进程环境里的 `VITE_*`
# 优先级高于 `.env` 文件，所以这一行在有没有 `frontend/.env` 的机器上都是同一个形状。
web-dev-bypass: ## 起 Vite 并旁路登录（替身数据，不是服务端读数；仅 DEV 生效）
	cd $(FRONTEND_DIR) && VITE_DEV_BYPASS_LOGIN=1 $(NPM) run dev

run-web: frontend-build ## 同源单进程起界面（后端 8000 直挂 dist，非反代）
	KB_WEB_DIST=$(WEB_DIST) IDENTITY_SOURCE=$(IDENTITY_SOURCE) AUTH_COOKIE_SECURE=$(AUTH_COOKIE_SECURE) \
		$(UV) run uvicorn kb.main:app --host 0.0.0.0 --port 8000

# 镜像一族。三条口径各自挡一种坏法，改之前先读它们：
# (1) **基座名默认官方、mirror 前缀只在这里注入**——与上面 `LOCAL_MILVUS_IMAGE` 同一族理由：
#     写进 `Dockerfile` 会让部署侧拉到第三方仓库的副本。所以 `Dockerfile` 里那个
#     `ARG BASE_IMAGE=python:3.13-slim` 是**部署档**，本机走下面那条 `--build-arg`。
# (2) **冒烟断言的是 `/healthz` 绿，且刻意把 `/readyz` 的红当预期**。依赖栈（MySQL / RustFS /
#     Milvus）不在本镜像里，「进程活着但依赖未接」是正确状态；把它当失败会逼人在镜像里塞凭据
#     去凑绿，那才是事故。探针与这条分工由 `tests/test_packaging.py` 钉住（HEALTHCHECK 打到
#     readiness 即红）。
# (3) **不进 `make test`，也不接进 `tests/server_gate.py`**：那套三态门控的四种前置全是
#     「解析后的 Settings 值」，而一枚镜像引用不是任何一项配置——塞进去会让 `-rs` 摘要里的
#     skip 话术说谎。因此这一发是**运行时证据**，与 `docs/demo/` 那批截图同档：是台账不是门禁。
IMAGE_NAME ?= biz-km
IMAGE_TAG ?= local
LOCAL_BASE_IMAGE ?= docker.m.daocloud.io/library/python:3.13-slim
# 冒烟用 18000 而不是 8000：本机 `make run` 常占着 8000，撞了会报「port is already allocated」
# 那种当场炸的错（比静默好），但一次冒烟没必要先跟人抢端口。
IMAGE_PORT ?= 18000
# 容器内建阶段要出网（pip 装 uv、uv 按 lock 拉 wheel）。默认空：直连可达的机器不需要它。
# 本机 PyPI 镜像直连可达（见 pyproject 的 [[tool.uv.index]] 注释），所以通常也不用传；
# 真要传就给 `--build-arg HTTPS_PROXY=http://host.docker.internal:<端口>`，127.0.0.1 在容器里
# 指容器自己，那是本仓 Makefile 里 `-H` 旗标位置同一族坑的另一种写法。
DOCKER_BUILD_ARGS ?=

build-image: ## 建后端镜像（多阶段、非 root；本机默认叠 mirror 基座）
	@$(LOCAL_DOCKER_PREP)
	$(LOCAL_DOCKER_ENV) docker build $(DOCKER_BUILD_ARGS) \
		--build-arg BASE_IMAGE=$(LOCAL_BASE_IMAGE) \
		-t $(IMAGE_NAME):$(IMAGE_TAG) .

run-image: ## 起镜像（宿主端口 IMAGE_PORT 默认 18000；前台跑，退出码给编排器）
	@$(LOCAL_DOCKER_PREP)
	$(LOCAL_DOCKER_ENV) docker run --rm -p $(IMAGE_PORT):8000 $(IMAGE_NAME):$(IMAGE_TAG)

# 一次性冒烟。四格断言 + 一格读数，各自挡一种坏法：
# (a) **先按名清一遍再跑**——「上一通的容器没拆干净」会伪装成本通的红
#     （`container name is already in use` 长得完全不像应用故障）。
# (b) **等 `/healthz` 绿，再等 Docker 自己的 HEALTHCHECK 转 healthy**。前者只证「进程活着」，
#     后者才证「镜像里那条探针命令本身跑得通」——探针写错（少了 urllib、端口写歪）时
#     容器照样 running，而 `depends_on: service_healthy` 会永远等不到。两格不是同一件事。
# (c) **运行期复核非 root 与镜像内无本地专属件**：`tests/test_packaging.py` 那两条是静态读
#     Dockerfile 文本，本通给的是**跑起来之后**的读数——两者不能互相顶替（规矩 10）。
# (d) `/readyz` 只印不判：依赖栈不在镜像里，非 200 是正确状态。
# 十次 ×3s 对应 uvicorn 冷启动 + `create_app` 的装配；healthy 那格十二次 ×5s 对应
# `HEALTHCHECK --interval=30s --start-period=15s` 的最坏首次判定时刻。
smoke-image: ## 冒烟：起容器→/healthz 绿→HEALTHCHECK 转 healthy→运行期复核→拆容器
	@$(LOCAL_DOCKER_PREP); \
	name=$(IMAGE_NAME)-$(IMAGE_TAG)-smoke; \
	$(LOCAL_DOCKER_ENV) docker rm -f $$name >/dev/null 2>&1 || true; \
	$(LOCAL_DOCKER_ENV) docker run -d --name $$name -p $(IMAGE_PORT):8000 \
		$(IMAGE_NAME):$(IMAGE_TAG) >/dev/null || { echo "容器起不来" >&2; exit 1; }; \
	ok=0; i=0; \
	while [ $$i -lt 10 ]; do \
	  i=$$((i + 1)); \
	  code=$$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:$(IMAGE_PORT)/healthz 2>/dev/null); \
	  [ -n "$$code" ] || code=000; \
	  echo "  第 $${i} 次 /healthz -> $${code}"; \
	  if [ "$${code}" = "200" ]; then ok=1; break; fi; \
	  sleep 3; \
	done; \
	[ $$ok -eq 1 ] || { $(LOCAL_DOCKER_ENV) docker logs --tail 20 $$name 2>&1 | sed 's/^/  日志| /'; \
	  $(LOCAL_DOCKER_ENV) docker rm -f $$name >/dev/null 2>&1; echo "冒烟失败：/healthz 未回 200" >&2; exit 1; }; \
	h=0; i=0; \
	while [ $$i -lt 12 ]; do \
	  i=$$((i + 1)); \
	  st=$$($(LOCAL_DOCKER_ENV) docker inspect --format '{{.State.Health.Status}}' $$name 2>/dev/null); \
	  if [ "$${st}" = "healthy" ]; then h=1; break; fi; \
	  sleep 5; \
	done; \
	echo "  HEALTHCHECK 档位：$${st}（第 $${i} 次采样）"; \
	uid=$$($(LOCAL_DOCKER_ENV) docker exec $$name id -u 2>/dev/null); \
	echo "  容器内 uid=$${uid}（0 即 root，本通即失败）"; \
	stray=$$($(LOCAL_DOCKER_ENV) docker exec $$name sh -c 'ls -d /app/resume /app/.env /app/data /app/.git /app/docs 2>/dev/null | wc -l' 2>/dev/null); \
	echo "  镜像内本地专属件命中数=$${stray}（应为 0）"; \
	ready=$$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:$(IMAGE_PORT)/readyz 2>/dev/null); \
	echo "  /readyz -> $${ready}（读数，不判成败）"; \
	$(LOCAL_DOCKER_ENV) docker rm -f $$name >/dev/null 2>&1 || true; \
	[ $$h -eq 1 ] || { echo "冒烟失败：HEALTHCHECK 未在 60s 内转 healthy" >&2; exit 1; }; \
	[ "$${uid}" != "0" ] || { echo "冒烟失败：容器以 root 运行" >&2; exit 1; }; \
	[ "$${stray}" = "0" ] || { echo "冒烟失败：镜像里躺着本地专属件" >&2; exit 1; }; \
	echo "冒烟通过：/healthz 绿、HEALTHCHECK 转 healthy、非 root、镜像内无本地专属件"

clean: ## 清理缓存产物
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov coverage.xml
	find src tests -type d -name __pycache__ -exec rm -rf {} +
