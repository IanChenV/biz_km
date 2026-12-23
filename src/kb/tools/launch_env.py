r"""把「进 python 那一刻的环境」与「import 链半路灌进来的环境」分开。

一句话：`Settings(_env_file=None)` **不构成**「读不到 `.env`」——它只关掉 pydantic-settings
自己去解析 dotenv 那一步，关不掉**别的包已经在 import 期把值塞进 `os.environ`** 这件事。

现量（2026-12-23 格 31，`pymilvus` 3.0.4，`uv.lock` 钉 `>=3.0,<4.0`）：
`pymilvus/settings.py` 模块顶部就是 `from dotenv import load_dotenv` + 一句裸 `load_dotenv()`，
于是任何一条走到 pymilvus 的 import 链都会把宿主 `.env` 的每一枚键变成 `os.environ` 的成员。
判据（不落枚数，按命令现取）：

```bash
env -u DASHSCOPE_API_KEY uv run python -c "
import importlib, os
print('DASHSCOPE_API_KEY' in os.environ)          # False：启动环境里没有
importlib.import_module('kb.services.agent.nodes')
print('DASHSCOPE_API_KEY' in os.environ)          # True：一条 import 链就把它请进来了
"
```

两格后果各不相同，都必须挡：

- **凭据门**：`probe_agent_tasks --tiers upstream` 的「没 key 退 2」在有 `.env` 的机器上
  **从来没响过**——门读的是 `settings.dashscope_api_key`，而那个值早已被人灌进环境。
  它响不响取决于**跑它的那台机器有没有 `.env`**，这是一句会随机器变的承诺，正是替身级
  基线最不该有的形状。
- **可复现性**：`open_world()` 的 docstring 立的就是「不压 dotenv，替身级基线会变成带我的
  账号跑了一遍，抄进台账后别人复现不出来」。那道保护今天只挡了一半（文件解析），
  另一半（进程环境）没挡住。

本模块的做法是**收窄量程而不是假装干净**：构造 `Settings` 的那一刻把环境收回快照那一份，
出作用域逐键装回。射程边界要如实记——

1. 它保护的是**经本模块构造的那一次 Settings**，不是整个进程：pymilvus 自己那枚
   `Config.MILVUS_URI` 仍读的是被灌过的环境（本探针不连真 Milvus，所以这一格今天无消费者）。
2. 快照点是 `import kb.tools` 的那一刻。经 `python -m kb.tools.*` 起进程时它必然早于
   包内任何 import；**在 pytest 里不成立**（别的用例可能先 import 了 pymilvus），
   所以「门在真 CLI 上响」这件事只有子进程用例钉得住（`tests/test_agent_compare_arms.py`
   的 `test_the_cli_refuses_the_upstream_tier_without_an_exported_key`）。
3. 只摘**两边都有的一侧**：快照里没有而现在有的键才摘；快照里就在的键连值一起保留
   （`load_dotenv` 默认不覆盖已在场的变量，那些值本来就是用户 `export` 的，动它是错的）。
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager

from kb.tools import LAUNCH_ENV as LAUNCH_ENV

__all__ = ["LAUNCH_ENV", "import_injected_keys", "launch_env_only"]


def import_injected_keys() -> tuple[str, ...]:
    """当前环境里「快照没有而现在有」的**键名**（排序后交回）。

    刻意只给名字不给值：这些键的一半是凭据，而这句话的用途是印在报表头上解释
    「本次构造摘掉了什么」，不是把值送进 stdout 或台账。
    """
    return tuple(sorted(key for key in os.environ if key not in LAUNCH_ENV))


@contextmanager
def launch_env_only() -> Iterator[tuple[str, ...]]:
    """在作用域内把 `os.environ` 收回启动那一刻那一份，交回被摘掉的键名。

    用于构造 `Settings`：pydantic-settings 读 `os.environ`，所以「干净」只能在这一刻成立。
    退出时把摘掉的键**原值装回**——这是给构造期一把干净的尺子，不是清理宿主环境，
    半途而废（异常时不装回）会把后续同一进程里的读数改成另一种坏法，故 `finally` 必装。
    """
    injected = [key for key in os.environ if key not in LAUNCH_ENV]
    saved = {key: os.environ[key] for key in injected}
    for key in injected:
        del os.environ[key]
    try:
        yield tuple(injected)
    finally:
        os.environ.update(saved)
