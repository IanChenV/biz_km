"""量一发机制：本进程里若存在「正卡在 gRPC 调用里的线程」，bash 子进程会不会被信号带走。

动机：全库 `make test` 两通里 `tests/test_shell_exit_codes.py` 发红，红位是
`returncode == -5`（SIGTRAP）且 `stdout`/`stderr` 皆空——外壳在印任何东西之前就死了，
而同件隔离跑（含加负载）绿。这一发只问一件事：**在场的那族 gRPC 线程是不是充分条件**。
判据用「N 次 spawn 里出现几次非预期退码」，不看上游、不看正文。
"""

from __future__ import annotations

import subprocess
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import grpc

SLEEP = 20
SPAWNS = 80


def _start_slow_server() -> tuple[grpc.Server, int]:
    """起一枚本机 gRPC 服务端：每个调用睡 20s，好让客户端那边一直「在飞」。"""
    server = grpc.server(ThreadPoolExecutor(max_workers=6))
    port = server.add_insecure_port("127.0.0.1:0")

    def call(_request: bytes, _context: grpc.ServicerContext) -> bytes:
        time.sleep(SLEEP)
        return b"ok"

    handlers = {
        "/probe.Nope/Call": grpc.unary_unary_rpc_method_handler(
            call,
            request_deserializer=lambda x: x,
            response_serializer=lambda x: x,
        )
    }
    server.add_generic_rpc_handlers(
        (grpc.method_handlers_generic_handler("probe.Nope", handlers),)
    )
    server.start()
    return server, port


def _hang_once(port: int) -> None:
    channel = grpc.insecure_channel(f"127.0.0.1:{port}")
    try:
        channel.unary_unary(
            "/probe.Nope/Call",
            request_serializer=lambda x: x,
            response_deserializer=lambda x: x,
        )(b"payload", timeout=SLEEP + 5)
    except Exception:  # noqa: BLE001 - 这里不在乎它怎么失败，只要它一直在调用里
        pass
    finally:
        channel.close()


def main() -> int:
    server, port = _start_slow_server()

    threads = [threading.Thread(target=_hang_once, args=(port,), daemon=True) for _ in range(6)]
    for t in threads:
        t.start()
    time.sleep(1.5)  # 让 poller 与在飞的调用都真的在场

    codes: Counter[int] = Counter()
    for _ in range(SPAWNS):
        proc = subprocess.run(["bash", "-c", "echo hi; exit 7"], capture_output=True)
        codes[proc.returncode] += 1

    server.stop(None)
    print(f"spawn {SPAWNS} 次，退码分布：{dict(codes)}")
    print("非 7 的次数：", sum(v for k, v in codes.items() if k != 7))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
