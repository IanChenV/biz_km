"""对象存储子包：IR 字节的落点（后端 RustFS 1.0.7，客户端 `minio` SDK 打 SigV4）。

三个模块，各自只有一件事：

| 模块 | 职责 |
|---|---|
| `config.py` | `ObjectStoreConfig`：形状与下限（endpoint / 桶名 / 凭据长度），密钥不进 repr |
| `s3.py` | 字节的进出（put / fetch / ensure_bucket）与错误分类（不存在 vs 不可用） |
| `ir_store.py` | IR 专用：`store_ir` / `load_ir`，`DocumentVersion.ir_*` 四列的唯一生产者与消费者 |

**业务代码只应调 `ir_store`**。`s3` 层的 `put_bytes` / `fetch_bytes` 是它的内部依赖，导出是为了
测试与「将来存非 IR 对象时复用同一套错误分类」，不是为了给调用点一个绕开摘要校验的出口——
不带校验的字节读写会让「MySQL 说有、存储里的东西其实不对」这类错变成静默的。

约定：运行时不 import `Settings`（配置在组装根翻译成 `ObjectStoreConfig` 传进来）；
对象键不含原始文件名；读回的内容先验摘要再交给 `parsing.from_json_bytes`。
真服务端的行为（SigV4 互通、healthcheck、覆盖写语义）在 `tests/test_storage_rustfs.py`，
默认 skip——桩件跑绿不能替代它（见 CLAUDE.md「验证结论要分层」）。
"""

from __future__ import annotations

from .config import MIN_ACCESS_KEY_BYTES, MIN_SECRET_KEY_BYTES, ObjectStoreConfig
from .ir_store import (
    IR_BUCKET_MAX_LENGTH,
    IR_OBJECT_KEY_MAX_LENGTH,
    IrIntegrityError,
    IrLocation,
    load_ir,
    store_ir,
)
from .s3 import (
    IR_OBJECT_SUFFIX,
    ObjectNotFoundError,
    ObjectStorage,
    build_ir_object_key,
    ensure_bucket,
    fetch_bytes,
    open_client,
    put_bytes,
)

__all__ = [
    "IR_BUCKET_MAX_LENGTH",
    "IR_OBJECT_KEY_MAX_LENGTH",
    "IR_OBJECT_SUFFIX",
    "MIN_ACCESS_KEY_BYTES",
    "MIN_SECRET_KEY_BYTES",
    "IrIntegrityError",
    "IrLocation",
    "ObjectNotFoundError",
    "ObjectStorage",
    "ObjectStoreConfig",
    "build_ir_object_key",
    "ensure_bucket",
    "fetch_bytes",
    "load_ir",
    "open_client",
    "put_bytes",
    "store_ir",
]
