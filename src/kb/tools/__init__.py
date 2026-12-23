"""开发期脚本，不参与运行时链路。

`LAUNCH_ENV` 是**本包被 import 那一刻**的进程环境快照，取值动作必须留在这里：本包的
`__init__` 早于包内任何模块体执行，而快照一旦晚于某条 import 链就没有意义了（理由与
那条上游坐标在 `launch_env.py` 的模块头）。这里只留「为什么在这一刻取」。
"""

from __future__ import annotations

import os
from types import MappingProxyType
from typing import Final

#: 只读快照（`MappingProxyType`）：本文件在场的是「当时环境长什么样」，不是可改的副本。
LAUNCH_ENV: Final = MappingProxyType(dict(os.environ))
