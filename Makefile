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
# 所以 -H 要显式给，且那个 config.json 里必须有 cliPluginsExtraDirs，否则 `docker compose`
# 直接 unknown command。两处都可被环境变量覆盖，别把它们当常量改死。
LOCAL_DOCKER_CONFIG ?= /tmp/dockcfg
LOCAL_DOCKER_SOCKET ?= $(HOME)/.docker/run/docker.sock

.PHONY: help sync up up-local down down-local ps-local down-volumes lint fmt type test test-cov run migrate revision env-example clean

help: ## 显示可用命令
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-16s %s\n", $$1, $$2}'

sync: ## 安装/更新依赖（锁定 uv.lock）
	$(UV) sync --all-groups

up: ## 启动依赖：MySQL / Redis / RustFS（官方镜像名；本机请改用 up-local）
	$(COMPOSE) $(COMPOSE_FILES) up -d

down: ## 停止本地依赖
	$(COMPOSE) $(COMPOSE_FILES) down

up-local: ## 本机启动依赖（走 mirror，需 Docker 运行时已起）
	@mkdir -p $(LOCAL_DOCKER_CONFIG)
	@test -f $(LOCAL_DOCKER_CONFIG)/config.json || printf '{\n  "auths": {},\n  "cliPluginsExtraDirs": ["%s/.docker/cli-plugins", "/opt/homebrew/lib/docker/cli-plugins", "/usr/local/lib/docker/cli-plugins"]\n}\n' "$(HOME)" > $(LOCAL_DOCKER_CONFIG)/config.json
	DOCKER_CONFIG=$(LOCAL_DOCKER_CONFIG) $(COMPOSE) -H unix://$(LOCAL_DOCKER_SOCKET) $(MIRROR_COMPOSE_FILES) up -d

down-local: ## 本机停止依赖（与 up-local 同一套 config/socket，否则停的是另一个上下文）
	DOCKER_CONFIG=$(LOCAL_DOCKER_CONFIG) $(COMPOSE) -H unix://$(LOCAL_DOCKER_SOCKET) $(MIRROR_COMPOSE_FILES) down

ps-local: ## 看本机依赖的容器与健康检查状态
	@DOCKER_CONFIG=$(LOCAL_DOCKER_CONFIG) docker -H unix://$(LOCAL_DOCKER_SOCKET) ps --format '{{.Names}}\t{{.Status}}\t{{.Image}}'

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

run: ## 启动 API（热重载）
	$(UV) run uvicorn kb.main:app --reload --host 0.0.0.0 --port 8000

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
