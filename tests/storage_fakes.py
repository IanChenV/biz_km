"""对象存储测试用的替身客户端（`test_storage_s3.py` 与 `test_storage_ir_store.py` 共用）。

放在独立模块里而不是让一个测试文件 import 另一个，是因为 `tests/` 不是包（`pythonpath` 只
声明了 `src`）。替身只记录调用形状并模拟「有 / 没有这个 key」两条分支，**不模拟 S3 协议**——
SigV4 能否与 RustFS 互通是 `test_storage_rustfs.py` 与真容器的事，桩件跑绿不能替代它。
"""

from __future__ import annotations

from typing import Any

from minio.error import S3Error

#: 测试用桶名；真容器的桶由 .env 决定
BUCKET = "kb-documents"


class _Response:
    def __init__(self, payload: bytes, *, track: list[str]) -> None:
        self._payload = payload
        self.track = track

    def read(self) -> bytes:
        self.track.append("read")
        return self._payload

    def close(self) -> None:
        self.track.append("close")

    def release_conn(self) -> None:
        self.track.append("release")

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


class _StubStorage:
    """内存桶：只验调用形状与「存在与否」两条分支。

    `put_object` 的参数名与默认值**必须**与 `ObjectStorage` 协议逐一对齐——协议的实现名若与
    协议不一致，mypy 就判 `_StubStorage` 不满足 `ObjectStorage`（2026-12-08 实测到整批
    arg-type 报错），而 `runtime_checkable` 的 `isinstance` 只看方法名、不看签名，所以协议
    漂移在运行时**不会**报警。`test_storage_s3.py` 里有一条按 `inspect.signature` 逐参数名
    比对的门禁补这一层。
    """

    def __init__(self, *, fetch_error: Exception | None = None) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        #: put 时收到的 content_type / metadata，用来验网关确实把它们透传下去了
        self.options: dict[tuple[str, str], dict[str, Any]] = {}
        self.buckets: set[str] = set()
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.track: list[str] = []
        self._fetch_error = fetch_error

    def bucket_exists(self, bucket_name: str) -> bool:
        self.calls.append(("bucket_exists", {"bucket_name": bucket_name}))
        return bucket_name in self.buckets

    def make_bucket(self, bucket_name: str) -> None:
        self.calls.append(("make_bucket", {"bucket_name": bucket_name}))
        self.buckets.add(bucket_name)

    def put_object(
        self,
        bucket_name: str,
        object_name: str,
        data: Any,
        length: int,
        content_type: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "put_object",
                {"bucket_name": bucket_name, "object_name": object_name, "length": length},
            )
        )
        self.objects[(bucket_name, object_name)] = data.read(length)
        # 参数名与协议一致才留得下这份记录：留痕之后才能验「网关真的把 content_type 传下去了」
        self.options[(bucket_name, object_name)] = {
            "content_type": content_type,
            "metadata": metadata,
        }
        return {"etag": "0" * 32}

    def get_object(self, bucket_name: str, object_name: str, **_kwargs: Any) -> _Response:
        self.calls.append(("get_object", {"bucket_name": bucket_name, "object_name": object_name}))
        if self._fetch_error is not None:
            raise self._fetch_error
        if (bucket_name, object_name) not in self.objects:
            raise _s3_error("NoSuchKey")
        return _Response(self.objects[(bucket_name, object_name)], track=self.track)

    def remove_object(self, bucket_name: str, object_name: str) -> None:
        self.calls.append(
            ("remove_object", {"bucket_name": bucket_name, "object_name": object_name})
        )
        self.objects.pop((bucket_name, object_name), None)

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


def _s3_error(code: str) -> Exception:
    """只带 code 的 S3Error：网关按 `code` 分类，不看响应体。"""
    return S3Error(None, code, "stubbed", "/bucket/key", "req-1", "host-1")  # type: ignore[arg-type]
