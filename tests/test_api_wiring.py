r"""`api/wiring.py:make_decision_client` 的装配缝：注入优先、`None` 的读法、思考位恒关、
缺凭据的形状、不新增缝。

**证明范围**：替身级，且不碰数据库。这一批钉的是**装配缝本身**，不是某个端点——所以它不走
`TestClient`，而是直接把 `app.state` 递到被测函数手上（理由在 `_request` 的 docstring 里）。
Agentic 端点的行为面与真依赖读数**此刻还不在本仓**：`tests/test_api_agent.py` 与
`tests/test_api_agent_mysql.py` 是**将在**的两份文件，它们要等 `mode` 字段落地才有被测对象；
在那之前不往上面那句话里补指针，因为一个指向不存在文件的指针读起来像已交付。

下面每一条的立项理由，都是「写歪了不报错」那一族。**编号数与用例数不相等是刻意的**：
第 1 格带两发（前提本身另配一发），数理由会漏掉那一发，数用例会把「一格两读」拆成两件事——
所以这里既不写「共几格」也不写「共几发」。

1. **一格两读**。`make_chat` 与 `make_decision_client` 读的是 `app.state.chat` **同一格**
   （`create_app` 因此没有为 Agentic 加注入位）。两读若拿到两个对象，「注入的替身被真客户端
   悄悄顶掉」在响应里没有任何一格会说话。它的前提是「那一格里躺着两个协议」，所以另配一发
   `test_one_object_covers_both_client_protocols` 把前提本身钉住（含 `ChatStub` **没有** `invoke`
   那一支——`make_decision_client` 的 docstring 把这条写成注入方的义务，这里给它一个红法）。
2. **`None` 读作「用真默认实现」，不是「这一格没接」**。与另外三个注入缝逐字同构的那条读法，
   在新消费者身上同样成立。
3. **`enable_thinking` 恒 False，且其余参数跟着档位走**。档位开了思考时，生成那一读照旧开、
   决策那一读必须关；写反的症状是「决策步整条路 400 → 每次问答 502」，排查的人会先翻图装配。
4. **缺凭据抛裸 `RuntimeError` 而不是 `AppError`**（规矩 21）。它必须是**裸**的，因为业务码会把
   「部署没配好」算进客户端能分支的失败率；这一格在端点档只能看到 500 信封，看不到异常本体。
5. **`create_app` 的参数名集合不扩**。复用那一格是一次裁定，得有机会被反驳。
"""

from __future__ import annotations

import inspect

import pytest
from fastapi import FastAPI
from starlette.requests import Request

from kb.api.wiring import make_chat, make_decision_client
from kb.core.config import Settings
from kb.core.errors import AppError
from kb.domain.model_profile import ModelProfile
from kb.llm.chat import BailianChatClient
from kb.main import create_app
from stubs import AgenticChatStub, ChatStub

#: 假凭据。非空即可——本文件不发任何上游请求，`BailianChatClient` 的构造不建连接。
_FAKE_KEY = "sk-not-a-real-key"


def wiring_settings(*, with_key: bool = True) -> Settings:
    """`_env_file=None` 是承重的：不显式关掉，测试进程会读到本机 `.env` 里那把真凭据。"""
    return Settings(_env_file=None, dashscope_api_key=_FAKE_KEY if with_key else "")


def profile(**overrides: object) -> ModelProfile:
    base: dict[str, object] = {
        "profile_id": "pro",
        "display_name": "高质档",
        "llm_model": "qwen3.8-flash",
        "rerank_model": "qwen3.7-text-rerank",
    }
    base.update(overrides)
    return ModelProfile(**base)  # type: ignore[arg-type]


def _request(app: FastAPI) -> Request:
    """一枚只为读 `app.state` 而存在的请求。

    `make_*` 这一族只碰 `request.app.state`，而 starlette 的 `Request.app` 就是 `scope["app"]`
    （现量 `starlette/requests.py` 的 `app` 属性），所以 scope 里真正承重的只有那一格。**应用对象
    由 `create_app` 造**，不是手拼一个假 state：那四处 `app.state.chat = chat` 的显式挂 None
    正是被测点的一部分，手拼会把「漏挂」测成「挂了对」。

    不走 `TestClient`：真发一发的话被测点被端点包了一层，而第 3 格要断的是异常本体
    （`RuntimeError` 而非 `AppError`）——过 HTTP 只剩一个 500 信封，那个信息已经丢了。
    """
    return Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "path": "/unused",
            "raw_path": b"/unused",
            "query_string": b"",
            "root_path": "",
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("testserver", 5555),
            "headers": [],
            "app": app,
        }
    )


def test_the_injected_chat_seam_is_handed_to_both_consumers() -> None:
    """一格两读：生成与决策两个消费者拿到的是**同一个对象**，且就是注入的那一枚。"""
    injected = AgenticChatStub(["不需要决策，这一枚只用来占住缝"])
    app = create_app(settings=wiring_settings(), chat=injected)
    try:
        request = _request(app)
        resolved = profile()

        assert make_decision_client(request, resolved) is injected
        assert make_chat(request, resolved) is injected
    finally:
        app.state.db_engine.dispose()


def test_one_object_covers_both_client_protocols() -> None:
    """合体替身与生产客户端都同时有 `stream` 与 `invoke`；`ChatStub` **只有前者**。

    负那半句不是装饰：`make_decision_client` 复用 `app.state.chat` 的全部前提就是「那一格里
    躺着两个协议」，而 `ChatStub` 结构上不满足——那正是「别为此加宽 `ChatStub`」这条义务
    在测试里的形状。协议本身没有 `runtime_checkable`，所以只能按方法名探。
    """
    for target in (BailianChatClient, AgenticChatStub):
        for name in ("stream", "invoke"):
            assert callable(getattr(target, name, None)), f"{target.__name__}.{name} 不存在"

    assert callable(getattr(ChatStub, "stream", None))
    assert not hasattr(ChatStub, "invoke")


def test_the_decision_spec_never_inherits_the_profiles_thinking_flag() -> None:
    """档位开思考时：决策客户端恒关，生成客户端照开，其余参数两边一致。

    正对照（`make_chat` 开）**不能省**：只断决策侧为 False，会把「两边都恒 False」这个坏实现放过，
    而那一次的代价是全站生成没有思考——一个响应体里看不出来的改动。
    """
    opened = profile(enable_thinking=True)
    app = create_app(settings=wiring_settings())
    try:
        request = _request(app)

        decision = make_decision_client(request, opened)
        assert isinstance(decision, BailianChatClient)
        assert decision.spec.enable_thinking is False

        generation = make_chat(request, opened)
        assert isinstance(generation, BailianChatClient)
        assert generation.spec.enable_thinking is True

        # 除了思考位，两边吃同一份档位。温度与输出上限被决策侧偷偷改掉，症状是
        # 「工具选择忽好忽坏」，没有人会去查装配点。
        assert decision.spec.temperature == generation.spec.temperature
        assert decision.spec.max_output_tokens == generation.spec.max_output_tokens
        assert decision.spec.max_output_tokens == opened.max_output_tokens
    finally:
        app.state.db_engine.dispose()


def test_missing_credentials_raise_bare_runtime_error() -> None:
    """没配凭据 ⇒ 裸 `RuntimeError`，不是 `AppError` 的子类，也不带业务码。

    两枚客户端（生成与决策）必须是**同一个形状**：若只有决策侧翻译成了业务码，「部署没配好」
    就在看板上按通路分成两档，而正确处置两边都是「去配 .env 然后重启」。
    """
    app = create_app(settings=wiring_settings(with_key=False))
    try:
        request = _request(app)
        resolved = profile()

        for factory in (make_decision_client, make_chat):
            with pytest.raises(RuntimeError) as caught:
                factory(request, resolved)
            assert not isinstance(caught.value, AppError)
    finally:
        app.state.db_engine.dispose()


def test_the_assembly_function_takes_no_new_seam_for_the_agent_path() -> None:
    """Agentic 通路不新增注入位：`create_app` 的参数名集合逐字不变。

    钉名字集合而不是钉枚数：枚数要回答「settings 算不算一格」，而活文档里那套数法（「第八格」指
    `web_dist`）与签名里的参数个数不是同一件事，写一个数就会长出一句需要重算的散文。加一名是
    **一次裁定**，红在这里正是目的——`make_decision_client` 复用 `chat` 那一格的理由
    （同一个客户端类天然满足两个协议）必须有机会被反驳，而不是被一个顺手加的参数绕过去。
    """
    assert set(inspect.signature(create_app).parameters) == {
        "settings",
        "session_factory",
        "index_probe",
        "object_storage",
        "index_client",
        "embedder",
        "reranker",
        "chat",
        "web_dist",
    }


def test_the_decision_seam_reads_none_as_the_real_implementation() -> None:
    """`app.state.chat is None` 读作「用真默认实现」，不是「这一格没接」。

    与 `api/storage.py` 逐字同构的那条读法，在决策侧同样成立。坏的形状不是报错而是**装配出一个
    永远拿不到客户端的应用**：若 `None` 被读成「关掉」，Agentic 端点会在图里撞
    `AttributeError`（None 没有 `invoke`），那句话离真正的成因（没配凭据）隔了两层。
    """
    app = create_app(settings=wiring_settings())
    try:
        assert app.state.chat is None
        assert isinstance(make_decision_client(_request(app), profile()), BailianChatClient)
    finally:
        app.state.db_engine.dispose()
