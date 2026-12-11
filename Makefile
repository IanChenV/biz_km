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
# 只起部分服务：make up-local SVC="mysql redis"。并行轨道各占一个 worktree 时，
# 宿主的端口与 container_name 是共享的（rustfs 的 9000/9001 只有一个位置），
# 「整套起不来」不等于「一件都不该起」。只作用于 up-local：部署侧的 up 保持原样，
# 不给它加分叉。空值等价于全起，所以不传就是原来的行为。
SVC ?=

.PHONY: help sync up up-local down down-local ps-local down-volumes lint fmt type test test-cov eval run worker migrate revision env-example clean

help: ## 显示可用命令
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-16s %s\n", $$1, $$2}'

sync: ## 安装/更新依赖（锁定 uv.lock）
	$(UV) sync --all-groups

up: ## 启动依赖：MySQL / Redis / RustFS（官方镜像名；本机请改用 up-local）
	$(COMPOSE) $(COMPOSE_FILES) up -d

down: ## 停止本地依赖
	$(COMPOSE) $(COMPOSE_FILES) down

up-local: ## 本机启动依赖（走 mirror，需 Docker 运行时已起）；SVC="mysql redis" 只起部分
	@mkdir -p $(LOCAL_DOCKER_CONFIG)
	@test -f $(LOCAL_DOCKER_CONFIG)/config.json || printf '{\n  "auths": {},\n  "cliPluginsExtraDirs": ["%s/.docker/cli-plugins", "/opt/homebrew/lib/docker/cli-plugins", "/usr/local/lib/docker/cli-plugins"]\n}\n' "$(HOME)" > $(LOCAL_DOCKER_CONFIG)/config.json
	DOCKER_CONFIG=$(LOCAL_DOCKER_CONFIG) DOCKER_HOST=$(LOCAL_DOCKER_HOST) $(COMPOSE) $(MIRROR_COMPOSE_FILES) up -d $(SVC)

down-local: ## 本机停止依赖（与 up-local 同一套 config/host，否则停的是另一个上下文）
	DOCKER_CONFIG=$(LOCAL_DOCKER_CONFIG) DOCKER_HOST=$(LOCAL_DOCKER_HOST) $(COMPOSE) $(MIRROR_COMPOSE_FILES) down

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

revision: ## 依据模型变更生成 Alembic 迁移
	$(UV) run alembic revision --autogenerate -m "$(m)"

migrate: ## 应用迁移到最新版本
	$(UV) run alembic upgrade head

env-example: ## 依据 Settings 生成 .env.example
	@$(UV) run python -m kb.tools.env_example > .env.example.new \
		&& mv .env.example.new .env.example \
		&& echo "written .env.example" \
		|| (rm -f .env.example.new; echo "FAILED: 未改动 .env.example" >&2; exit 1)

clean: ## 清理缓存产物
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov coverage.xml
	find src tests -type d -name __pycache__ -exec rm -rf {} +
