r"""对象存储依赖：唯一拿到 `ObjectStorage` 的 HTTP 通路。

`POST /v1/documents` 是第一个写对象的端点，于是「客户端从哪来」这个问题第一次有了生产答案。
形状照抄 `/readyz` 里索引探针那条（`api/health.py:probe_index`）：**请求期现开现关**。

三个不要，各有一个具体的坏法：

1. **不在装配期开**。`create_app()` 期间调 `open_client` 意味着 `make test` 的每一次装配都要
   按 `Settings` 里的端点与凭据建一个客户端——而测试用的 `Settings(_env_file=None)` 凭据是空的，
   `ObjectStoreConfig.__post_init__` 会当场抛裸 `ValueError`，于是「装配一个应用」变成一件需要
   配好对象存储才能做的事。同理不能在模块级建：那是进程级可变状态，与 `core/db_sync.py`
   给 engine 定的规矩同一族。
2. **不挂 `app.state` 常驻**。Session 不挂（`core/db_sync.py` 第 3 条），客户端也不挂：一旦挂上，
   「换凭据要重启」就从运维事实变成代码事实，而 `close_client` 那条退出期清理就没有调用点。
   长持一个客户端（连接池复用）属于「后台看板 / 批量重建」那一轮，那时才有真正的摊销收益；
   现在每次上传的 PUT 本身要传几十 MiB，池建立的开销相对它可以忽略。
3. **`None` 读作「用真默认实现」，不是「关掉这一项」**。与 `index_probe` 一字不差：若 `None`
   读成跳过，一个忘记接线的部署会把「对象存储坏了」一路报成上传成功。

`close_client` 只认 `Minio`（它读的是 SDK 私有属性 `_http`），所以注入缝这条路上**不调**它——
替身没有池可清，而给替身补一个 `close` 会把它拖出 `ObjectStorage` 协议（`s3.py` 头注释那条
静态哨兵会红）。关掉的是我们自己 `open_client` 出来的那个。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request

from ..services.storage.config import ObjectStoreConfig
from ..services.storage.s3 import ObjectStorage, close_client, open_client


def get_object_storage(request: Request) -> Iterator[ObjectStorage]:
    """每请求一个客户端，正常返回与抛异常都关。

    异常路径也关是本依赖的一半存在理由：502 的那次上传正是「客户端坏了」的形态，
    漏一次就在请求量上漏一条连接泄漏。
    """
    injected: ObjectStorage | None = request.app.state.object_storage
    if injected is not None:
        yield injected
        return

    settings = request.app.state.settings
    client = open_client(ObjectStoreConfig.from_settings(settings))
    try:
        yield client
    finally:
        close_client(client)


ObjectStorageDep = Annotated[ObjectStorage, Depends(get_object_storage)]
