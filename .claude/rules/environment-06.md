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
# environment · 第 06 片（自动分片，内容逐字搬自 `environment.md`）

> 母文件 `environment.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- 上面那条是**炸**，还有一种更坏的是**不炸但报错的数**（2026-12-13 复现，量具
  `uv run pytest tests/test_workers_chunk.py --cov=<…> --cov-report=term-missing`）：传**叶子模块名**
  `--cov=kb.workers.hop_chunk` 得到 `82 stmts / 46 miss / 44%`，缺失区间正好是函数体
  （`100-132, 157-190, …`）而 48 条用例全绿——看着像「我的用例没进到 handler」，实际是量具的账；
  同一份代码换 `--cov=kb.workers`（**包名**）或 `--cov=src/kb`（**路径**）都是 `82 / 0 / 100%`。
  所以判据是「按包或按路径，别按叶子模块名」，不是「按模块名一定报错」。**机制未定案**：三种写法
  都指向同一个 `__file__`，为什么只有叶子名把函数体算成未执行我没查（候选是 coverage 对
  module 源的文件匹配与 tracer 的键不一致），只把可观察写下来——按规矩 24，缺证据的就不写成结论。
  实用兜底：单独量一个文件时先跑 `--cov=src/kb` 再 grep 那一行，跨全仓 import 链路会炸就退到包名。
