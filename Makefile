.DEFAULT_GOAL := help
PY ?= .venv/bin/python
UV ?= uv

.PHONY: help sync up down down-volumes lint fmt type test test-cov run migrate revision env-example clean

help: ## 显示可用命令
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-16s %s\n", $$1, $$2}'

sync: ## 安装/更新依赖（锁定 uv.lock）
	$(UV) sync --all-groups

up: ## 启动本地依赖：MySQL / Redis / RustFS
	docker compose up -d

down: ## 停止本地依赖
	docker compose down

down-volumes: ## 停止并清空本地依赖数据（不可恢复）
	docker compose down -v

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
