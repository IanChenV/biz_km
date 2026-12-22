"""身份接缝：把一次 HTTP 请求变成 `ActorContext` 的唯一一处。

这些用例挡的都是「看起来是一次正常登录」的形状，而不是「代码跑不通」的形状：

- **`identity_source=disabled` 必须真的挡，而且它得是默认值**。它的反面（网关没配头 / 有人直连
  端口）在开成 `trusted_headers` 之后**没有任何报错**——越权由 `principals_for_user` 正确地展开
  出来，响应完全正常。所以接缝的承重结构其实是那条默认值，而「传了 disabled 也是 401」只测到
  它的行为、测不到它：改 `config.py` 那一行不会让任何既有断言变红。
  `test_an_unconfigured_deploy_is_closed_by_default` 因此两件事一起钉：字面默认值，以及
  **不传该字段**的应用仍然拒身份头。
- **形状错不得进查询层**。`x-user-id: -1` 若被放行到 `principals_for_user`，它 403
  （「主体标识不合法，拒绝展开权限」）——把一个客户端写法问题说成权限问题，排查的人会去查授权
  而不是查网关。所以每条形状用例都断 `principals_for_user` 的**调用次数为 0**，不只是断状态码。
- **「跨租户」与「不存在」必须逐字同句**。这条断的是接缝**没有**加东西：一旦这里补一句
  `session.get(User, …)` 存在性检查，两种下场就有了可区分的响应，用户 id 就又能被枚举了。

`RequestMeta` 从步 B' 起**有生产消费者了**：`whoami` 仍是读操作不进 `audit_log`，但两枚 auth
端点写审计（`api/auth.py`），所以列宽钳制从此是承重路径而不是预备件。
下面钉的仍是它的列宽钳制与 `audit_columns()` 的键名——后者真撞 `AuditLog` 的列，
在真库上的坏法是 1406 而不是报错。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import factories as f
import kb.api.identity as identity
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.core.errors import ValidationError
from kb.main import create_app

#: 与 `db/models/audit.py` 的列宽同源，此处取字面值是为了让用例**不依赖**被测模块的常量
#: （引用它就等于让「常量写错」与「用例跟着改」互相印证）。漂移由
#: `test_the_meta_widths_match_the_columns_that_will_store_them` 反射钉住。
_IP_MAX_CHARS = 45
_USER_AGENT_MAX_CHARS = 255

#: 全角数字：`str.isdigit()` 与 `int()` 都认它们，只有「只认 ASCII 0-9」的正则挡得住。
#: 写成 `\N{}` 转义而不是字面字符，是为了让 ruff 的 RUF001（与 ASCII 易混字符）不响——
#: 而这两条用例断的恰恰就是「易混」这件事，删掉它等于把防线一起删了。
_FULLWIDTH_ZERO = "\N{FULLWIDTH DIGIT ZERO}"
_FULLWIDTH_ONE = "\N{FULLWIDTH DIGIT ONE}"
#: 另一族易混数字：阿拉伯-印度数字，`int()` 同样把它读成 1。
_ARABIC_INDIC_ONE = "\N{ARABIC-INDIC DIGIT ONE}"

#: 远超 BIGINT 的十进制串：放过去不是 422 而是驱动层的越界报错（一个 500）。
_ABOVE_BIGINT = "9223372036854775808"

_WHOAMI = "/v1/whoami"
#: `data` 的键集字面量。它是本端点**唯一**会因加字段而红的闸：
#: `tests/test_api_docs.py` 那族按字段名集合说话，认的是 `refs` / `*_ids` / `*_refs` / `*_names`
#: （复数 `_names`），所以 `role` 与 `display_name` 两枚都不落在它的射程里——
#: 后者的后缀是 `_name`，看着像、抓不到。2026-12-17 步 A-4 因此**主动改这一格**而不是等它红。
_WHOAMI_KEYS = {
    "tenant_id",
    "user_id",
    "request_id",
    "dept_count",
    "label_count",
    "ref_count",
    "role",
    "display_name",
}


class _Harness:
    """一个跑在**文件** SQLite 上的应用：能种真行，也能数查询层的调用次数。

    刻意不用内存库：`sqlite://` 是 SingletonThreadPool，端点跑在 starlette 线程池里，
    会拿到另一条连接上的**空库**（与 `workers/heartbeat.py` 记的那条同形）。文件库是
    QueuePool，测试线程种的数据对工作线程可见——「种一行再让端点读它」正是本文件的常态。

    `identity_source=None` 的含义是**压根不传这个字段**，让应用跟着 `Settings` 的默认值走。
    它与显式写 `"disabled"` 不是一回事：前者测的是「一个什么都没配的部署安不安全」，后者测的是
    「这个取值本身的行为」。默认值是 fail-closed 这件事只有前者能钉住（变异复验 M1）。
    """

    def __init__(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        *,
        identity_source: str | None = "trusted_headers",
        name: str = "identity",
    ) -> None:
        import kb.db.models  # noqa: F401  # 登记全部模型，否则外键表不存在
        from kb.db.base import Base

        # 一个用例里建两个应用时各有各的库文件：共用一份会让第二次种租户撞 slug 唯一索引，
        # 那个失败与被测的行为毫无关系
        self.engine = create_engine(f"sqlite:///{tmp_path / f'{name}.db'}")
        Base.metadata.create_all(self.engine)
        self.factory = build_session_factory(self.engine)
        # `_env_file=None` 挡的是 `.env`；进程环境仍然优先，所以「取默认值」这一路必须连带
        # 清掉那个变量——否则在导出过 IDENTITY_SOURCE 的机器上，"走默认" 会悄悄变成 "走 env"
        monkeypatch.delenv("IDENTITY_SOURCE", raising=False)
        if identity_source is None:
            self.settings = Settings(_env_file=None)
        else:
            self.settings = Settings(_env_file=None, identity_source=identity_source)
        self.app = create_app(self.settings, session_factory=self.factory)
        self.client = TestClient(self.app, raise_server_exceptions=False)

        # 计数探针：形状错的用例要断「压根没进查询层」，只断状态码挡不住「查完再判」的写法
        self.calls = 0
        real = identity.principals_for_user

        def _counting(session: Session, **kwargs: Any):  # type: ignore[no-untyped-def]
            self.calls += 1
            return real(session, **kwargs)

        monkeypatch.setattr(identity, "principals_for_user", _counting)

        with self.factory() as session:
            self.tenant_a = f.make_tenant(session, "acme")
            self.user_a = f.make_user(session, self.tenant_a, "alice")
            self.tenant_b = f.make_tenant(session, "other")
            self.user_b = f.make_user(session, self.tenant_b, "bob")
            # 一个主部门 + 一个直挂用户的标签：展开结果因此是**定数**（下面按字面值断），
            # 不是 `>= 1` 这种「怎么改都绿」的断言
            self.dept = f.make_department(session, self.tenant_a, "财务部-不应出现在响应里")
            self.user_a.primary_dept_id = self.dept.id
            self.label = f.make_label(
                session, self.tenant_a, slug="travel", name="差旅标签-不应出现在响应里"
            )
            session.flush()
            f.assign_label(session, self.tenant_a, self.label, user=self.user_a)
            session.commit()

    def as_tenant_a(self) -> dict[str, str]:
        return {
            "x-tenant-id": str(self.tenant_a.id),
            "x-user-id": str(self.user_a.id),
        }

    def get(self, headers: dict[str, str] | None = None) -> Any:  # type: ignore[no-untyped-def]
        merged = self.as_tenant_a()
        merged.update(headers or {})
        return self.client.get(_WHOAMI, headers=merged)

    def close(self) -> None:
        self.engine.dispose()


def _error_code(response: Any) -> str:  # type: ignore[no-untyped-def]
    return str(response.json()["error"]["code"])


def _raw_request(headers: dict[str, str], request_id: str) -> Any:  # type: ignore[no-untyped-def]
    """直接造一个 ASGI 请求，绕开 httpx。

    两条用例需要它，且都需要「绕开」这一层：**httpx 把头值按 ascii 编码**，非 ASCII 的
    `x-user-id` 在发出**之前**就抛 `UnicodeEncodeError`，压根到不了应用；而超长/含空白的
    `x-request-id` 也要能塞进去才测得到接缝。真实客户端能发出这些字节（uvicorn 的 h11 按
    latin-1 解码，交给 starlette 的是 mojibake——它同样不是十进制），所以只在 HTTP 客户端
    这一侧测，会**误判成「这种请求构造不出来，因此不需要防」**。
    """
    from starlette.requests import Request

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "method": "GET",
        "path": _WHOAMI,
        "raw_path": _WHOAMI.encode(),
        "query_string": b"",
        "scheme": "http",
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 5555),
        "root_path": "",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
    }
    request = Request(scope)
    request.state.request_id = request_id
    return request


# ---------------------------------------------------------------- 开关（清单 5）


def test_disabled_identity_source_rejects_even_a_complete_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = _Harness(tmp_path, monkeypatch, identity_source="disabled")
    try:
        response = harness.get()

        # 不是 200 也不是 403：403 会说成「这人无权」，而实际是「身份压根没建立」
        assert response.status_code == 401
        assert _error_code(response) == "unauthorized"
        # 开关关掉时**任何**头组合都不该打到查询层
        assert harness.calls == 0
    finally:
        harness.close()


def test_an_unconfigured_deploy_is_closed_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """钉住**默认值**本身，而不是「传 disabled 时的行为」。

    上一条形如 `Settings(identity_source="disabled")` 的用例挡不住「把默认改成
    `trusted_headers`」——那个改动恰好只影响没传这个字段的人，也就是真实部署。所以这里两件
    事分开钉：字面默认值（改一行 `config.py` 立刻红），以及**不传字段**的应用仍然拒身份头
    （把默认改坏时，一个带全头的请求会变成 403 或 200，而不是 401）。

    与 `tests/test_compose_env.py` 那条「按字面值钉死默认值」同一 doctrine：安全默认值必须由
    一次显式的编辑改动来打破，不能靠读代码的人注意到那行没传参。
    """
    monkeypatch.delenv("IDENTITY_SOURCE", raising=False)
    assert Settings(_env_file=None).identity_source == "disabled"

    harness = _Harness(tmp_path, monkeypatch, identity_source=None, name="default")
    try:
        response = harness.get()  # 头带全了

        assert response.status_code == 401
        assert _error_code(response) == "unauthorized"
        assert harness.calls == 0
    finally:
        harness.close()


def test_the_two_kinds_of_401_name_different_causes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同为 401，话术要分得开：「开关关着」要改部署，「网关没转发头」要改网关。

    两条都得**在各自的开关下**取：`disabled` 的判定排在读头之前（不看头才叫 fail-closed），
    所以「关着 + 没头」永远给的是开关那句。把两个都从同一个应用里取会取到同一句话——
    我第一版就是这么写的，它红得恰好说明这条断言测的是话术分叉而不是状态码。
    """
    quiet = _Harness(tmp_path, monkeypatch, identity_source="disabled", name="quiet")
    open_app = _Harness(tmp_path, monkeypatch, identity_source="trusted_headers", name="opened")
    try:
        disabled = quiet.client.get(_WHOAMI)
        # 开关关着：即使头带全了，说的仍是开关
        disabled_with_headers = quiet.get()
        missing = open_app.client.get(_WHOAMI)

        assert disabled.status_code == 401
        assert missing.status_code == 401
        assert (
            disabled.json()["error"]["message"] == disabled_with_headers.json()["error"]["message"]
        )
        assert disabled.json()["error"]["message"] != missing.json()["error"]["message"]
        # 关着的时候**从不**报「缺头」：那句话会把人支去查网关，而该查的是 `.env`
        assert "IDENTITY_SOURCE" in disabled.json()["error"]["message"]
    finally:
        quiet.close()
        open_app.close()


class _WarningSpy:
    """替掉整个 `identity.logger`：要测的是**真**判据，不是「装配点叫没叫」。

    把 `warn_trusted_identity` 换掉的话，「disabled 也叫」这种写坏的判据照样绿——替身会替它
    把话说完。所以装配与判据分两条测，各自都有正反对照。换整个 logger 而不是它的 `warning`
    方法：structlog 的绑定 logger 是代理对象，往实例上挂方法是按库的实现细节赌一把。
    """

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []

    def warning(self, event: str, **kwargs: object) -> None:
        self.events.append((event, kwargs))


@pytest.mark.parametrize("opened", ["trusted_headers", "session"])
def test_the_switch_warns_only_when_opened(monkeypatch: pytest.MonkeyPatch, opened: str) -> None:
    """两档各留一句、且各指向各的部署前提；`disabled` 一句都不留。

    逐档测而不是只测 `trusted_headers`：步 B' 之后「开了某一档」不再只有一种意思。
    两档的话术**不许收敛成一句通用话**——`trusted_headers` 要人去看网关是否覆盖头，
    `session` 要人去看 TLS 与公网暴露面（以及进程内那枚滑动窗兜不住的那一段）。
    参数化里不放 `disabled` 是有意的：它单独测「一句都不叫」，混进这一族会把
    「没有 warning」读成「这一档的参数化没跑」。
    """
    spy = _WarningSpy()
    monkeypatch.setattr(identity, "logger", spy)

    identity.warn_identity_source(Settings(_env_file=None, identity_source="disabled"))
    assert spy.events == [], "默认配置也叫的话，这句话半年后没人再读"

    spy.events.clear()
    identity.warn_identity_source(Settings(_env_file=None, identity_source=opened))
    assert len(spy.events) == 1
    event, kwargs = spy.events[0]
    assert event == f"identity_source_{opened}"
    if opened == "trusted_headers":
        # 话术要指向该修的那个东西：网络边界。只写「identity_source=trusted_headers」的日志
        # 事后看不出这是一次授权还是一次误配
        assert "网络边界" in str(kwargs)
    else:
        # 这一档最贵的两个静默形状：明文 HTTP 下 Secure 不生效、登录是 scrypt 的 CPU 放大面。
        # 断字样而不是断结构——这句话的受众是读部署日志的人，不是读代码的人。
        assert "https" in str(kwargs)
        assert "公网" in str(kwargs)
        # 追加（2026-12-22 P8 第三轮 任务 5）：那枚端点**有**机制了，所以这句话术不许再停在
        # 「不得直接暴露公网」而不说我们这边挡了什么——停在原地就是把「未验项」重写成假话。
        # 断「提到窗」与「提到每副本」两样，是因为漏掉后者会把「已限流」读成「全局已封顶」，
        # 而那正是这一格最想让人别误读的方向。
        assert "限流" in str(kwargs) or "滑动窗" in str(kwargs), str(kwargs)
        assert "每副本" in str(kwargs) or "副本" in str(kwargs), str(kwargs)
        # 带出去的是**部署事实**（Secure 位、TTL、cookie 名），不是任何凭据值。
        # 键集合钉死是这里唯一有意义的写法：`detail` 写得多长无所谓，多一枚凭据字段才是事故。
        assert set(kwargs) == {
            "identity_source",
            "cookie_name",
            "cookie_secure",
            "ttl_seconds",
            "detail",
        }


def test_the_assembly_point_calls_it_once_per_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    called: list[str] = []

    def _record(settings: Settings) -> None:
        called.append(settings.identity_source)

    monkeypatch.setattr(identity, "warn_identity_source", _record)

    harness = _Harness(tmp_path, monkeypatch, identity_source="trusted_headers")
    try:
        # 装配那一刻就叫，不必等第一个请求；且一个应用一条，不是每请求一条
        assert called == ["trusted_headers"]
        harness.get()
        assert called == ["trusted_headers"]
    finally:
        harness.close()


# ------------------------------------------------------- 形状闸（清单 6，计数=0 是重点）


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"x-user-id": ""}, 401),  # 空值等同没给：网关未映射时常量串
        ({"x-user-id": "   "}, 401),  # 只有空白，同样是「没给」而不是「给错」
        ({"x-user-id": "abc"}, 422),
        ({"x-user-id": "-1"}, 422),  # 前导负号在这里就拒，不留给查询层的 403
        ({"x-user-id": "+1"}, 422),
        ({"x-user-id": "0"}, 422),
        ({"x-user-id": "00"}, 422),
        ({"x-user-id": "1e3"}, 422),
        ({"x-user-id": "1 2"}, 422),  # 内部空白：两端可以折，中间不行
        ({"x-user-id": "1" * 65}, 422),
        ({"x-user-id": _ABOVE_BIGINT}, 422),
        ({"x-tenant-id": ""}, 401),
        ({"x-tenant-id": "abc"}, 422),
        ({"x-tenant-id": "-3"}, 422),
    ],
)
def test_a_malformed_identity_header_fails_before_the_query_layer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    headers: dict[str, str],
    expected: int,
) -> None:
    harness = _Harness(tmp_path, monkeypatch)
    try:
        response = harness.get(headers)

        assert response.status_code == expected
        assert harness.calls == 0, "形状错竟然进了查询层——它会以 403 的面目出现"
    finally:
        harness.close()


def test_a_missing_identity_header_is_unauthorized_not_invalid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = _Harness(tmp_path, monkeypatch)
    try:
        no_user = harness.client.get(_WHOAMI, headers={"x-tenant-id": str(harness.tenant_a.id)})
        no_tenant = harness.client.get(_WHOAMI, headers={"x-user-id": str(harness.user_a.id)})

        # 「还没建立身份」是 401（去取凭据），与「建立了但无权」的 403 分成两码
        assert no_user.status_code == 401
        assert no_tenant.status_code == 401
        assert harness.calls == 0
    finally:
        harness.close()


def test_a_padded_identity_header_is_normalized_not_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 与 ACL 主体标识同一条口径（定案 2）：`007` 与 `7` 是同一个用户。判据只挡「不是十进制」
    # 与「不是正数」，不挡前导零——拒它的代价是让网关的一个格式化差异变成整站 401。
    harness = _Harness(tmp_path, monkeypatch)
    try:
        response = harness.get({"x-user-id": f"00{harness.user_a.id}"})

        assert response.status_code == 200
        assert response.json()["data"]["user_id"] == harness.user_a.id
    finally:
        harness.close()


@pytest.mark.parametrize("value", [_FULLWIDTH_ZERO, _FULLWIDTH_ONE * 3, _ARABIC_INDIC_ONE * 2])
def test_a_non_ascii_digit_header_is_rejected_at_the_seam(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    """全角与阿拉伯-印度数字：`str.isdigit()` 与 `int()` **都认**它们。

    这是 `_ASCII_DIGITS` 而不是 `isdigit()` 的唯一理由，也是本文件里唯一一条必须绕开 httpx
    测的形状（见 `_raw_request`）。放过它的下场不是报错：`int()` 把一个全角「1」读成 1，
    于是它与 ASCII 的 `x-user-id: 1` 是同一个人——同一个人有两种身份写法，而两处归一不同形，
    接缝就白设了（`services/acl/principals.py` 定案 2 说的是同一件事，只是那里的输入在库里）。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        with harness.factory() as session, pytest.raises(ValidationError):
            identity.resolve_actor(
                _raw_request(
                    {"x-tenant-id": str(harness.tenant_a.id), "x-user-id": value}, "trace-shape"
                ),
                session=session,
                settings=harness.settings,
            )
        assert harness.calls == 0
    finally:
        harness.close()


def test_a_repeated_identity_header_is_refused_rather_than_first_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一个身份头出现两次 ⇒ 拒，而不是「取第一条」。

    改前的实测形状（2026-12-12，fastapi 0.165.2 + starlette 1.10.0，`TestClient` 真发两条头）：
    **先到者赢**——`x-user-id: carol` 后面跟一条 `x-user-id: alice`，`/v1/whoami` 回的是 carol；
    而第二条**连合法性都不检查**（把它换成 `zz` 照样 200）。根因是接缝用的
    `Headers.get` 只返回第一个匹配，`getlist` 才看得见全部。

    这不是凭空假设的攻击链：`warn_trusted_identity` 那句话把「入口网关负责覆盖这两个头」写成了
    部署前提，而**追加**（append）在若干网关里是与覆盖等价、甚至更常见的默认——届时客户端那一条
    排在前面，身份就归了客户端。第一轮只有 `whoami` 消费这个接缝，顶号最多是让某人看错自己的计数；
    步 E 起 `POST /v1/documents` 把它写进 `document.created_by` 与 `owner_dept_id`，顶号于是是
    **归属伪造**，且事后从账目上看不出是谁传的。

    判据是**出现次数**而不是「第一条能不能解析」，所以三条负例（两个合法值 / 一合法一垃圾 /
    租户头重复）都落 422，正对照证明单条仍然 200——否则「一律拒重复头」会被写成「一律拒」。
    分档沿用既有那条线：缺 → 401（还没建立身份），在场但不合法（含歧义）→ 422。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        with harness.factory() as session:
            carol = f.make_user(session, harness.tenant_a, "carol")
            session.commit()
            carol_id = int(carol.id)
        alice_id = int(harness.user_a.id)
        tenant = str(harness.tenant_a.id)

        two_valid = harness.client.get(
            _WHOAMI,
            headers=[
                ("x-tenant-id", tenant),
                ("x-user-id", str(carol_id)),
                ("x-user-id", str(alice_id)),
            ],
        )
        second_is_garbage = harness.client.get(
            _WHOAMI,
            headers=[
                ("x-tenant-id", tenant),
                ("x-user-id", str(alice_id)),
                ("x-user-id", "zz"),
            ],
        )
        repeated_tenant = harness.client.get(
            _WHOAMI,
            headers=[
                ("x-tenant-id", tenant),
                ("x-tenant-id", str(harness.tenant_b.id)),
                ("x-user-id", str(alice_id)),
            ],
        )
        # 计数要在正对照**之前**取：`single` 那发 200 本来就该进查询层，混进来会让下面那句
        # 永远红（第一版就是这么写的，红在测试自己而不是实现）
        calls_after_negatives = harness.calls
        single = harness.get()

        # 逐字对拍而不是 `in`：这句话里既不该有次数（数字）也不该有头值——回显任一条就等于告诉
        # 攻击者我们读到了哪一条，而 `error.message` 是原样出到客户端的（`detail` 才只进日志）。
        assert two_valid.status_code == 422, two_valid.text
        assert second_is_garbage.status_code == 422, second_is_garbage.text
        assert repeated_tenant.status_code == 422, repeated_tenant.text
        assert _error_code(two_valid) == "validation_failed"
        assert _error_code(second_is_garbage) == "validation_failed"
        assert _error_code(repeated_tenant) == "validation_failed"
        assert two_valid.json()["error"]["message"] == "身份头 x-user-id 出现多次，无法判定身份"
        assert second_is_garbage.json()["error"]["message"] == two_valid.json()["error"]["message"]
        assert repeated_tenant.json()["error"]["message"] == (
            "身份头 x-tenant-id 出现多次，无法判定身份"
        )
        assert calls_after_negatives == 0, "歧义头该在接缝里就拒掉，不该先进查询层再判"
        assert single.status_code == 200, "正对照：单条头的正常路径没被这条闸伤到"
        assert harness.calls == 1, "正对照也得真的走到主体展开，否则上面那个 0 是空话"
    finally:
        harness.close()


# --------------------------------------------- 租户边界与不可枚举（清单 7，本轮最重要的安全断言）


def test_another_tenants_user_denies_with_the_unknown_user_wording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = _Harness(tmp_path, monkeypatch)
    try:
        cross_tenant = harness.get({"x-user-id": str(harness.user_b.id)})
        nonexistent = harness.get({"x-user-id": "999999"})

        assert cross_tenant.status_code == 403
        assert nonexistent.status_code == 403
        # 逐字相同：差别只要存在，一次请求就能枚举「这个 user id 在不在别的租户里」
        assert cross_tenant.json()["error"]["message"] == nonexistent.json()["error"]["message"]
        # 接缝**没有**自己再查一遍用户：两种下场都只走查询层那一次展开
        assert harness.calls == 2
    finally:
        harness.close()


# --------------------------------------------------------- ActorContext 的等值（清单 8、9）


def test_the_seam_yields_an_actor_whose_two_identities_agree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = _Harness(tmp_path, monkeypatch)
    try:
        with harness.factory() as session:
            actor = identity.resolve_actor(
                _raw_request(harness.as_tenant_a(), "trace-77"),
                session=session,
                settings=harness.settings,
            )

        # `ActorContext` 构造期挡的是「两处不等」；这里断的是接缝**从来没让它有机会**
        assert actor.actor_user_id == actor.principal_view.user_id == harness.user_a.id
        assert actor.tenant_id == harness.tenant_a.id
        assert actor.session is session
        # 清单 9 的前半：接缝用的是中间件那个 id，不是自己再造一个 uuid
        assert actor.request_id == "trace-77"
    finally:
        harness.close()


def test_the_request_id_echoes_the_middleware_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = _Harness(tmp_path, monkeypatch)
    try:
        response = harness.get({"x-request-id": "trace-42"})

        assert response.status_code == 200
        assert response.json()["data"]["request_id"] == "trace-42"
        # 响应头回的是**真正使用**的那个，与账上同一个串
        assert response.headers["x-request-id"] == "trace-42"
    finally:
        harness.close()


# ---------------------------------------------------------- whoami 的对外形状（清单 10）


def test_whoami_returns_principal_counts_and_two_self_cells(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """主体集那一半只有计数；两格自述走的是另一条通路（`read_actor_facts`）。

    用例原先叫 `..._returns_counts_only`，2026-12-17 步 A-4 加了 `role` / `display_name`
    之后那句「only」就成了假话——名字与断言一起收窄到「主体集」这一层，
    挡的形状没变：`ref_count` 而不是 `refs`。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        response = harness.get()

        assert response.status_code == 200
        data = response.json()["data"]
        assert set(data) == _WHOAMI_KEYS
        assert data["tenant_id"] == harness.tenant_a.id
        assert data["user_id"] == harness.user_a.id
        assert data["dept_count"] == 1
        assert data["label_count"] == 1
        # refs = 全员占位 + 本人 + 每个部门 + 每个标签。断这个**加式关系**而不是单点：
        # 只写 4 的话，「漏了全员占位又多算一个部门」这种内部错误照样绿
        assert data["ref_count"] == 2 + data["dept_count"] + data["label_count"]
        # 夹具建的号没传 role / display_name，所以这两格读的是模型的库默认值：
        # `member` 与 NULL。断字面值而不是 `in {...}`——「默认档漂了」在本仓是要看得见的事
        # （`role` 决定管理端入口画不画，`tests/test_roster_users.py` 另有那条默认档锚）
        assert data["role"] == "member"
        assert data["display_name"] is None
    finally:
        harness.close()


def test_whoami_echoes_the_callers_own_role_and_display_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """这两格来自**调用者自己那一行**，不是从主体集里推出来的。

    种第二个人（`kb_admin` + 一个显示名）再以他的身份发问：`role` 跟着换档、
    `display_name` 回他自己填的那串，而主体计数仍是「没有部门、没有标签」那一集。
    后半句是这发用例真正的分量所在——如果实现是「从 `principal_view` 里凑这两格」，
    前半句会绿在这一行恰好也叫 admin 上，而后半句当场红。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        with harness.factory() as session:
            admin = f.make_user(
                session,
                harness.tenant_a,
                "boss",
                role="kb_admin",
                display_name="知识库管理员-甲",
            )
            admin_id = int(admin.id)
            session.commit()

        response = harness.get({"x-user-id": str(admin_id)})

        assert response.status_code == 200
        data = response.json()["data"]
        assert data["user_id"] == admin_id
        assert data["role"] == "kb_admin"
        assert data["display_name"] == "知识库管理员-甲"
        # 主体集与这两格互不相干：他没有部门也没有标签，计数因此是 0
        assert data["dept_count"] == 0
        assert data["label_count"] == 0
        # 借这一发同批钉住：显示名回的是**库里那一格**，不是部门名或标签名冒充
        assert "财务部-不应出现在响应里" not in response.text
    finally:
        harness.close()


def test_whoami_keeps_both_keys_when_the_user_row_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """查不到那一行 ⇒ 两格 `null`、键仍在场、状态码仍是 200，**不新造可达码**。

    HTTP 面今天够不着这一档：接缝先把「查无此人 / 跨租户 / 已软删」判成 403，
    剩下的唯一成因是「读完主体集之后、读这两格之前被并发停权或软删」。所以锚打在
    服务层函数那一道缝上（替掉 `read_actor_facts` 的返回值），而不是假装构造得出一个现场。
    键省略与键为 `null` 是两种形状：前者会让界面多一条「键在不在」的分支，
    而 `docs/api.md` 的字段表按后者写。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr("kb.api.whoami.read_actor_facts", lambda *_a, **_kw: None)

        response = harness.get()

        assert response.status_code == 200
        data = response.json()["data"]
        assert set(data) == _WHOAMI_KEYS
        assert data["role"] is None
        assert data["display_name"] is None
    finally:
        harness.close()


def test_whoami_does_not_leak_principal_strings_or_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """步 A-4 之后这发用例的射程要按「主体串」读，不是按「响应里没有别的字段」读。

    它挡的是 `user:7` / `dept:900` / `label:3` 一类可差分枚举的坐标，与部门名、标签名。
    新加的 `role` / `display_name` **不在**这条射程里：前者是四档之一的自有属性，
    后者是本租户内的显示名（名册读端 `GET /v1/users` 对在册身份本来就开着）。
    夹具没给 user_a 填显示名，所以这一发里 `display_name` 是 `null`——哨兵那两串是
    **部门名与标签名**，结构上不会与显示名撞车；撞车那一族由上一发用例反着钉一次。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        response = harness.get()
        body = response.text

        assert "user:" not in body
        assert "dept:" not in body
        assert "label:" not in body
        assert "财务部-不应出现在响应里" not in body
        assert "差旅标签-不应出现在响应里" not in body
    finally:
        harness.close()


# ------------------------------------------------------------ RequestMeta 的列宽钳制


def test_the_meta_widths_match_the_columns_that_will_store_them() -> None:
    from kb.db.models.audit import AuditLog

    columns = AuditLog.__table__.c
    assert columns.ip.type.length == _IP_MAX_CHARS
    assert columns.user_agent.type.length == _USER_AGENT_MAX_CHARS


def test_request_meta_clamps_to_the_storing_column_widths() -> None:
    # 与 `ledger.py` 记的 R16 同一族：不挡则 SQLite 全绿、真库 INSERT 撞 1406
    meta = identity.request_meta(_raw_request({}, "r"))

    assert len(meta.ip) <= _IP_MAX_CHARS
    assert len(meta.user_agent) <= _USER_AGENT_MAX_CHARS

    long_scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "method": "GET",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "scheme": "http",
        "server": ("testserver", 80),
        "client": None,
        "root_path": "",
        "headers": [(b"user-agent", b"u" * (_USER_AGENT_MAX_CHARS + 50))],
    }
    from starlette.requests import Request

    clamped = identity.request_meta(Request(long_scope))
    assert len(clamped.user_agent) <= _USER_AGENT_MAX_CHARS


def test_an_over_long_client_host_is_clamped_too() -> None:
    """两条列都钳，不是一条。

    `scope["client"]` 在 Unix socket / 某些代理协议下装的不是 IP，而 docstring 承诺的是「按列宽
    钳制」——只测 user_agent 那一侧，`ip` 的钳制就是一辈子没跑过的分支（真库上它是 1406）。
    """
    from starlette.requests import Request

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "method": "GET",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "scheme": "http",
        "server": ("testserver", 80),
        "client": ("/var/run/" + "x" * 80, 0),
        "root_path": "",
        "headers": [],
    }

    meta = identity.request_meta(Request(scope))

    assert meta.ip is not None
    assert len(meta.ip) == _IP_MAX_CHARS


def test_the_audit_column_names_are_the_models_own() -> None:
    """`audit_columns()` 的键必须是 `audit_log` 的真列名。

    这个方法是「写审计那一轮」唯一的名称来源，键名写错不会报错——`**` 展开进 `AuditLog(...)`
    才炸，而那时已经离这里很远。所以按模型反射对拍，而不是抄一份字面集合。
    """
    from kb.db.models.audit import AuditLog

    columns = set(AuditLog.__table__.c.keys())

    assert identity.RequestMeta(ip=None, user_agent="ua").audit_columns() == {
        "ip": None,
        "user_agent": "ua",
    }
    assert set(identity.RequestMeta(ip="1.2.3.4", user_agent="").audit_columns()) <= columns
