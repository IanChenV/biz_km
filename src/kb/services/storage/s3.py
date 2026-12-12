"""对象存储网关：字节进出的唯一通道（RustFS / MinIO 兼容，客户端是 `minio` SDK 打 SigV4）。

四条会静默出错的约定，改这个文件前先读：

1. **对象键只由整数 id 组成**，不含原始文件名。两类键都是这个形状
   （`ir/{tenant}/{document}/{version}/ir.json` 由本模块产，
   `raw/{tenant}/{document}/source` 由 `raw_store` 产，段数不同是刻意的，见那边的文件头）。
   文件名进 key 会同时带来路径穿越面与日志泄漏面（文件名常含人名 / 项目名），而且同一文档
   换名重传会落两个对象，`DocumentVersion.ir_object_key` 与真相脱钩。
2. **错误分两类**：「这个 key 不存在」（`ObjectNotFoundError`，404）与「存储此刻不可用」
   （`UpstreamError`，502）。全 catch 成一种的话，上层就无法区分「索引说有、存储说没有」
   （要修数据）和「签名 / 权限 / 网络失败」（要重试）。一次凭据轮换若被报成整批 IR 丢失，
   排障方向就全错了。
3. **响应体要关**：`get_object` 返回的是带连接的 urllib3 响应，只读不关会漏连接，
   高并发下表现为「偶发连不上对象存储」。一律走 `with`。
4. **message 说「哪一步坏了」，坐标只进 detail**（`object_coords`）。`core/errors.py` 的分工是
   「message 面向用户，detail 仅进日志」，而 `error_envelope` 把 message 原样写进响应体——桶名与
   键（含 tenant_id / document_id / version_id）拼进 message 等于把内部目录结构发给调用方。
   worker 那一侧由 `workers/runner.py:_failure_text` 把 detail 折回 `last_error`，所以这条不是
   「用运维可见性换客户端干净」；两侧都有，见 `tests/test_storage_error_text.py` 与
   `tests/test_workers_failure_text.py`。

`ObjectStorage` 是运行时可检查的 Protocol，替身与真 SDK 都满足它——SDK 升级砍掉任一方法时
门禁就红，而不是等到第一次上传才抛 `AttributeError`。
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from io import BytesIO
from types import TracebackType
from typing import TYPE_CHECKING, Any, BinaryIO, Protocol, runtime_checkable

from minio import Minio
from minio.error import S3Error
from urllib3.exceptions import HTTPError as _Urllib3HTTPError

from kb.core.errors import AppError, UpstreamError

from .config import ObjectStoreConfig

__all__ = [
    "IR_OBJECT_SUFFIX",
    "ObjectNotFoundError",
    "ObjectResponse",
    "ObjectStorage",
    "build_ir_object_key",
    "close_client",
    "delete_bytes",
    "ensure_bucket",
    "fetch_bytes",
    "object_coords",
    "open_client",
    "put_bytes",
]

#: IR 对象的键后缀。固定 `ir.json`：它不是「一种文件」，只是给人看的可读后缀，
#: 没有别的格式会用同一个前缀
IR_OBJECT_SUFFIX = "/ir.json"
_IR_KEY_PREFIX = "ir"

#: 只有这一组 S3 错误码意味着「对象真的不在」。`BucketNotFound` 刻意**不在**这里：
#: 桶不存在是部署 / 配置事故，报成「对象丢失」会指向错误的修复方向
_MISSING_OBJECT_CODES = frozenset({"NoSuchKey"})

#: 「桶已经存在而且是你的」——建桶的 TOCTOU 竞态下这就是成功。`BucketAlreadyExists`
#: （名字属于别人）不在这里，那一类要让 `ensure_bucket` 报错而不是静默写进别人的桶
_ALREADY_OWNED_BUCKET_CODES = frozenset({"BucketAlreadyOwnedByYou"})


class ObjectNotFoundError(AppError):
    """索引声称对象存在而存储说没有。HTTP 404。"""

    http_status = 404
    code = "object_not_found"


@runtime_checkable
class ObjectResponse(Protocol):
    """`get_object` 返回的流。

    真身是 `urllib3.BaseHTTPResponse`（`get_object` 的声明返回类型；`HTTPResponse` 是它的子
    类，2.8.0 实测）。这里只声明网关真正用到的四个动作，于是 `fetch_bytes` 里的
    `response.read()` 是 `bytes` 而不是 `Any`——否则 mypy 对「读到的是不是字节」这一路完全不
    检查，而 `load_ir` 拿到 `None` 或 `str` 时炸点会跑到 sha256 那一步去。

    刻意要求 `__enter__` / `__exit__`：`fetch_bytes` 用 `with` 管这条流，替身少了这两个方法
    在桩件里跑得欢、到真 SDK 上才发现漏关连接，方向反了。

    `__exit__` 的三个形参写成 typeshed 给 `BaseHTTPResponse` 的那组具体类型，而不是
    `*_exc: object`（2026-12-08 实测：写 `object` 时 mypy 判 `BaseHTTPResponse` **不满足**本协议，
    因为方法参数按逆变检查——协议侧允许传 `object`，实现侧只收
    `type[BaseException] | None`，窄了就不算实现）。返回类型给 `bool | None`：协议侧宽，
    实现侧 `None` 是其子类型，逆变/协变两个方向都成立。三个形参同样标成仅位置（`/`）——
    typeshed 里 `__exit__` 就是仅位置的，协议侧若允许关键字，调用方就能写出实现接不住的形态。
    """

    def read(self) -> bytes: ...

    def close(self) -> None: ...

    def release_conn(self) -> None: ...

    def __enter__(self) -> ObjectResponse: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
        /,
    ) -> bool | None: ...


@runtime_checkable
class ObjectStorage(Protocol):
    """网关依赖的最小面。替身与 `minio.Minio` 都必须满足它。

    注意 `runtime_checkable` 的 `isinstance` **只比方法名、不比签名**，所以「替身满足协议」
    这件事光靠 isinstance 证不了：参数名对不上时运行时照样通过，只有 mypy 检查测试文件时才会
    报（本轮实测过一次，替身的 `put_object` 用 `**kwargs` 吞参数，mypy 判它不满足协议）。
    `test_storage_s3.py` 因此另有一条按 `inspect.signature` 逐参数名比对的门禁。

    形参类型必须写成**与 SDK 声明一致或更窄**（方法参数逆变）。2026-12-08 用 mypy 逐个参数试出
    三处「看着更宽松、其实让 `Minio` 不再算实现」的写法：
    `content_type: str | None`（SDK 是 `str`）、`metadata: dict[str, str] | None`（SDK 是
    `dict[str, str | list[str] | tuple[str]]`，dict 对值类型不变所以两者互不包含）、以及
    `data: IO[bytes]`（SDK 是 `typing.BinaryIO`，它在 typeshed 里是 `IO[bytes]` 的**子类**，
    重写了 `__enter__` 的返回类型，所以写父类型反而不满足）。
    `metadata` 因此直接从协议里去掉——网关从不写对象元数据（IR 指纹住在 MySQL 的
    `ir_sha256` / `ir_object_key` 列里，对象头上再放一份就是第二个真相源）。真要加时按上面
    SDK 的那个精确类型加，别写 `dict[str, str]`。
    """

    def bucket_exists(self, bucket_name: str) -> bool: ...

    def make_bucket(self, bucket_name: str) -> None: ...

    def put_object(
        self,
        bucket_name: str,
        object_name: str,
        data: BinaryIO,
        length: int,
        content_type: str = "application/octet-stream",
    ) -> Any: ...

    def get_object(self, bucket_name: str, object_name: str) -> ObjectResponse: ...

    def remove_object(self, bucket_name: str, object_name: str) -> None: ...


if TYPE_CHECKING:  # pragma: no cover - 纯静态哨兵，运行时不存在
    #: 「真 SDK 满足协议」的唯一静态哨兵。三条常见手段都证不到它：`isinstance` 只比方法名
    #: 不比签名（`test_storage_s3.py` 里那条就是），桩件不代表 `Minio`，参数名门禁也不看类型。
    #: 这一行让 mypy 去判 `Minio <: ObjectStorage`，SDK 升版把某个参数类型改窄时在此变红。
    #:
    #: 配套教训（2026-12-08 实测）：协议成员里写一个**未导入的名字**（当时是漏了 `BinaryIO`
    #: 却留着 `IO[bytes]`），mypy 会在本文件报 `Name "IO" is not defined`，而在**别的文件**里
    #: 做同一个赋值检查时却报 Success——未解析的注解让那一路参数塌成 `Any`，于是协议看起来
    #: 谁都能实现。所以哨兵必须放在被检查的包里（`make type` 跑 `packages=["kb"]`），
    #: 不能只靠临时脚本。
    _MINIO_SATISFIES_PROTOCOL: ObjectStorage = Minio("127.0.0.1:9000")


def build_ir_object_key(*, tenant_id: int, document_id: int, version_id: int) -> str:
    """三段整数 id → 对象键。同一组 id 永远得到同一个键（重跑覆盖而不是产生新对象）。"""
    for name, value in (
        ("tenant_id", tenant_id),
        ("document_id", document_id),
        ("version_id", version_id),
    ):
        # 只判 `value <= 0` 拦不住三种「过得了比较却仍是错」的形态，且各自坏在不同地方：
        # `True` 是 int 的子类，拼出 `/1/` 去和真版本 1 抢同一个对象；`1.5` 拼出 `/1.5/`
        # 这种库里不存在的 id；`1.0` 会让同一版本落出两个 key，「重跑覆盖同一对象」变成
        # 「重跑留一份孤儿」。类型在这里收窄，不留给 f-string 去格式化。
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            # id ≤ 0 说明上游传错了（自增主键从 1 起），拼进 key 会让两个不同实体共用一个对象
            raise ValueError(f"对象键的分段 id 必须是正整数，{name}={value!r}")
    return f"{_IR_KEY_PREFIX}/{tenant_id}/{document_id}/{version_id}{IR_OBJECT_SUFFIX}"


def open_client(config: ObjectStoreConfig) -> Minio:
    """按值对象建客户端。**它不发请求**——凭据形状已由 `ObjectStoreConfig.__post_init__`
    校验，但「端点不可达 / 凭据被轮换掉」要到第一次真调用才暴露。所以把它挂进装配里
    **不构成**「启动时验过对象存储可用」，那句主张只能在真打一发请求后说。
    """
    return Minio(
        endpoint=config.endpoint,
        access_key=config.access_key,
        secret_key=config.secret_key,
        secure=config.secure,
    )


def close_client(client: Minio) -> None:
    """尽力释放客户端底层的连接池。退出路径上的清理，不是协议的一部分。

    三条实测决定了这个函数的形状（minio 7.2.20 + urllib3 2.8.0，2026-12-12 本机量过）：
    `Minio` **没有** `close()`，所以不能写 `client.close()`；连接池挂在私有属性 `_http` 上，
    那个是 `urllib3.PoolManager`，有 `clear()`；而 `_http` 是 SDK 的内部实现，没有任何公开
    契约说它在下一版还叫这个名字。因此这里是「认得就清，认不出就什么都不做」——一次退出期的
    清理失败不该让常驻进程带上非零状态，而「属性被改名」正是它最确定的失败方式。

    两个不要：不要把它当资源泄漏的解药（真正的兜底是进程退出，池随连接一起没）；不要把它加进
    `ObjectStorage` 协议（加进去 `Minio` 立刻不再满足协议，`_MINIO_SATISFIES_PROTOCOL` 那行
    静态哨兵会红，而替身也没有义务实现一个测试用不上的方法）。
    """
    pool = getattr(client, "_http", None)
    clear = getattr(pool, "clear", None)
    if not callable(clear):
        return
    # 退出路径上的清理失败没有可行动作：日志留在调用方（worker 的关停账），这里不吞出第二种形态
    with suppress(Exception):
        clear()


def ensure_bucket(client: ObjectStorage, *, bucket: str) -> None:
    """幂等建桶：已存在就什么都不做。

    本机 RustFS 缺桶时会自己建（Milvus 侧实测见过），但那是 Milvus 的行为，不是我们的：
    IR 桶由部署侧或这里显式创建，免得「桶名写错」变成「静默写进了另一个桶」。
    """
    with _translate("建桶失败", object_coords(bucket)):
        if client.bucket_exists(bucket):
            return
        try:
            client.make_bucket(bucket)
        except S3Error as exc:
            # `bucket_exists` → `make_bucket` 之间别人可能刚建好（TOCTOU），两个进程同时冷启
            # 就是这个形态。「自己的桶已存在」是幂等成功；`BucketAlreadyExists` 是**别人的**桶，
            # 当成功就会让 IR 静默写进一个不归本项目管的桶，必须照原样报出去。
            if exc.code not in _ALREADY_OWNED_BUCKET_CODES:
                raise


#: 与 `Minio.put_object` 的默认值逐字一致。传 `None` 在 SDK 里不是「不设 content-type」，
#: 而是后面拼请求头时才炸，所以这一层不给 None 的入口
_DEFAULT_CONTENT_TYPE = "application/octet-stream"


def put_bytes(
    client: ObjectStorage,
    *,
    bucket: str,
    key: str,
    payload: bytes,
    content_type: str = _DEFAULT_CONTENT_TYPE,
) -> None:
    """写字节。`length` 必须与 payload 一致：长度写错时 SDK 会静默截断或卡住。

    RustFS 的 `put` 对已存在的 key 是覆盖语义，所以重跑同一 version 不会产生第二个对象。
    """
    with _translate("写入对象失败", object_coords(bucket, key)):
        client.put_object(bucket, key, BytesIO(payload), len(payload), content_type=content_type)


def fetch_bytes(client: ObjectStorage, *, bucket: str, key: str) -> bytes:
    """读字节。流一定关（`with`），否则漏连接。

    缺 key → `ObjectNotFoundError`；签名 / 权限 / 5xx / 传输失败 → `UpstreamError`。
    分类由 `_translate` 完成，这里不再 catch 一次（重复分类会让「哪一侧负责错误码」变成谜）。
    """
    with (
        _translate("读取对象失败", object_coords(bucket, key)),
        client.get_object(bucket, key) as response,
    ):
        return response.read()


def delete_bytes(client: ObjectStorage, *, bucket: str, key: str) -> None:
    """删对象。**不返回「删掉了没有」**——这两个字面值在这一层都撒不了谎：

    2026-12-08 在 RustFS 1.0.7 上实测，删一个不存在的 key 不报错（幂等 204）。于是返回
    `True` 只能说明「请求成功」，说明不了对象曾经存在；返回 `False` 则需要一个前置的存在性读，
    而那次读与删除之间照样有竞态。所以调用方要确认删干净只能**回读**，不是看这里的返回。
    把它设计成布尔的冲动通常来自「想让清理任务统计删了几个」——那个数应该是回读得到的差额，
    不是请求计数。
    """
    with _translate("删除对象失败", object_coords(bucket, key)):
        client.remove_object(bucket, key)


def object_coords(bucket: str, object_key: str | None = None) -> dict[str, str]:
    """日志侧的坐标表。字段名跟着**列名**走（`document.object_key` /
    `DocumentVersion.ir_object_key`）而不是跟着本模块的局部变量 `key` 走：拿日志排障的人查的是
    库里那一列，两套词会让 grep 落空。

    这些值**只**进 detail。理由与 `core/errors.py` 的分工同句：`message` 原样进响应体
    （`error_envelope`），而键的形状含 tenant_id / document_id——那是把内部目录结构发给调用方。
    worker 那一侧不会因此丢坐标：`workers/runner.py` 折 detail 进 `last_error`。
    """
    coords = {"bucket": bucket}
    if object_key is not None:
        coords["object_key"] = object_key
    return coords


def _classify(exc: S3Error, action: str, coords: Mapping[str, str]) -> AppError:
    code = exc.code or ""
    if code in _MISSING_OBJECT_CODES:
        return ObjectNotFoundError(f"对象不存在（{action}）", detail={**coords, "s3_code": code})
    # S3Error 的 message 可能带上服务端的原始描述，不进异常 message（会回给客户端），只进 detail
    return UpstreamError(f"对象存储失败（{action}）", detail={**coords, "s3_code": code})


@contextmanager
def _translate(action: str, coords: Mapping[str, str]) -> Iterator[None]:
    """把 SDK 的异常形态收敛成两类 `AppError`。已经是 `AppError` 的原样穿过——
    网关内部的分层错误（比如 `ObjectNotFoundError`）不能被这一层再翻译一遍。

    `action` 是「哪一步坏了」的中性短语（写入对象失败 / 读取对象失败 / …），它进 message，因为
    调用方需要知道是哪一类操作失败；`coords` 进 detail，因为那是我方内部的寻址方式。
    **两者不许互换**：把桶名或键拼进 action 就等于把它发给客户端。

    `urllib3` 的连接 / 协议 / 超时族**不是** `OSError` 的子类（2.8.0 实测基类是
    `Exception`），只 catch `OSError` 会让一次网络抖动变成未分类的 500。
    """
    try:
        yield
    except S3Error as exc:
        raise _classify(exc, action, coords) from exc
    except (OSError, _Urllib3HTTPError) as exc:
        raise UpstreamError(
            f"对象存储不可达（{action}）", detail={**coords, **_describe(exc)}
        ) from exc


def _describe(exc: BaseException) -> dict[str, Any]:
    """日志用的异常描述。只取类型与文本，不做 repr（可能带 URL 与凭据片段）。"""
    return {"error_type": type(exc).__name__, "message": str(exc)[:200]}
