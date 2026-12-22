"""自建登录的 HTTP 面：两枚端点、`session` 档接缝、以及那三条「同句」防线。

步 A'-3c 现量过一件事：**加第三档今天不红任何既有闸**——18 个测试文件全是传值，
没有一条按 `Literal` 成员集合说话，四条 `model_validator` 也没有一条读它。所以本文件是
B' 验收的**唯一**重心：写不到的形状就是没被守住的形状。这与「补一条既有闸会红」的格子
（步 AA/AB/AC）是两种处境，那些格子里新用例是加分项，这里它承重。

三条判据的形状值得先说，因为它们决定了下面大多数断言的写法：

1. **只断状态码挡不住「时间变成枚举器」。** 三支凭据拒登逐字同句由 `login.py` 守住，
   但同句的三支里任何一支**少跑一次 scrypt**（`user is None` 直接 return 是最好写的版本），
   响应时间就差 74ms——那比任何错误消息都好用来。所以 `test_every_denial_pays_exactly_one_scrypt`
   数的是 `verify_password` 的调用次数。
2. **只断「响应里有 cookie」挡不住属性写歪。** `TestClient` 不校验 cookie 的属性组合，
   所以必须逐条读 `set-cookie` 那一串子串
   （`HttpOnly` / `SameSite` / `Path` / `Max-Age` / `Secure`）。
   少一个 `HttpOnly` 不改变任何一条用例的结果，只改变 XSS 当天的损失。
3. **只断「登出返回 revoked=true」挡不住选型的反面。** 服务端会话这一族的全部承诺是
   **撤销立刻可见**，兑现证明是「登出后同一张票再打一次 ⇒ 401」。JWT 也能让登出返回 true。

`_Harness` 沿用 `tests/test_api_identity.py` 的两条纪律：跑在**文件** SQLite 上（内存库是
SingletonThreadPool，端点在工作线程里会拿到另一条连接上的空库），以及 `principals_for_user`
套一层计数探针——本文件里它是**负**判据：登录失败与认票失败都不该走到主体展开。

一条与计划有出入的实现位置，写在 `services/auth/login.py` 模块头第四条，本文件钉的是它的两面：
登录期**不撤销**现役会话（拒绝路径写完就随异常回滚），撤销落在写停权的那一刻（步 C' / 步 D'）。
所以 `test_a_stopped_account_keeps_its_live_session_row` 断的是「那行还在」，并在 docstring 里
点名兜住它的是读侧 403 而不是撤销——把这条断言反过来写会证一件没做的事。
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import json
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import Session

import factories as f
import kb.api.identity as identity
import kb.core.rate_limit as rate_limit_module
import kb.services.auth.login as login_module
from kb.api import auth as auth_module
from kb.api.auth import PASSWORD_MAX_CHARS
from kb.core.config import Settings
from kb.core.credentials import DUMMY_PASSWORD_HASH, hash_password
from kb.core.db_sync import build_session_factory
from kb.core.errors import RateLimitedError
from kb.core.rate_limit import SlidingWindowLimiter, rate_limit_policy_from_settings
from kb.db.models import AuditLog, Tenant, User, UserSession
from kb.db.models.audit import ACTION_MAX_LENGTH
from kb.db.models.auth import (
    REVOKE_DEPARTED,
    REVOKE_DISABLED,
    REVOKE_LOGOUT,
    REVOKE_REASON_MAX_LENGTH,
)
from kb.db.models.common import utc_now
from kb.db.models.identity import TENANT_SLUG_MAX_LENGTH, USERNAME_MAX_LENGTH
from kb.main import create_app
from kb.services.auth import (
    CSRF_HEADER_NAME,
    LOGIN_ACTION,
    LOGOUT_ACTION,
    SESSION_COOKIE_NAME,
    issue_session,
    token_digest,
)
from kb.services.auth import audit as audit_module
from kb.services.auth import sessions as sessions_module

_LOGIN = "/v1/auth/login"
_LOGOUT = "/v1/auth/logout"
_WHOAMI = "/v1/whoami"
_CSRF_HEADER = "x-csrf-token"

#: 真口令。**只在模块加载期散一次**：一次 scrypt 约 74ms，而本文件有二十几发要走到口令校验，
#: 每发现算会让这个文件成为 `make test` 里最慢的几个之一，而慢的用例文件会让人想跳过它。
#: 串形自描述（`core/credentials.py`），所以这一发与登录时算出来的那些串完全同价。
_PASSWORD = "correct-horse-battery"
_PASSWORD_HASH = hash_password(_PASSWORD)

#: 拒登话术的两句话，与本文件要钉的「两句之间差一个可枚举事实」直接相关，因此取字面值：
#: 引用 `login.py` 的私有常量会让「改那句话」与「改用例」互相印证。
_DENIED_MESSAGE = "用户名或口令不正确"
_STOPPED_MESSAGE = "账号已停用，请联系管理员"
_EXPIRED_MESSAGE = "会话凭据无效或已失效，请重新登录"


class _Harness:
    """一个 `identity_source` 可切的应用 + 种好的两个租户四个人。

    `users` 里的形状是这文件的全部前提：`alice` 有凭据且现役，`ghost` 有凭据但无部门，
    `novault` **没有凭据**（`password_hash IS NULL`，步 C' 之前的合法中间态），
    `ex_` 是 `status=left`。停权四档里 `disabled` / `left_at` / `deleted_at` 三档在需要时
    就地 UPDATE——预置四个人再加三个会让 setUp 比被测路径还难读。
    """

    def __init__(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        *,
        identity_source: str = "session",
        cookie_secure: bool = True,
        name: str = "auth",
        rate_window_seconds: float | None = None,
        rate_max_attempts: int | None = None,
        rate_max_principals: int | None = None,
    ) -> None:
        import kb.db.models  # noqa: F401  # 登记全部模型，否则外键表不存在
        from kb.db.base import Base

        self.engine = create_engine(f"sqlite:///{tmp_path / f'{name}.db'}")
        Base.metadata.create_all(self.engine)
        self.factory = build_session_factory(self.engine)
        monkeypatch.delenv("IDENTITY_SOURCE", raising=False)
        # 限流那三枚**默认不传**（`None` = 用 `Settings` 的缺省值），于是本文件既有几十发照旧
        # 跑在默认策略上。这一格是有意的：缺省策略若小到会让既有用例撞墙，那它就是错的缺省值，
        # 而不是「既有测试要各传各的参数」。三枚各是什么与为什么在 `core/config.py` 那三个字段上。
        rate_settings: dict[str, Any] = {}
        if rate_window_seconds is not None:
            rate_settings["login_rate_window_seconds"] = rate_window_seconds
        if rate_max_attempts is not None:
            rate_settings["login_rate_max_attempts"] = rate_max_attempts
        if rate_max_principals is not None:
            rate_settings["login_rate_max_principals"] = rate_max_principals
        self.settings = Settings(
            _env_file=None,
            identity_source=identity_source,
            auth_cookie_secure=cookie_secure,
            **rate_settings,
        )
        self.app = create_app(self.settings, session_factory=self.factory)
        self.client = TestClient(self.app, raise_server_exceptions=False)

        self.calls = 0
        real = identity.principals_for_user

        def _counting(session: Session, **kwargs: Any):  # type: ignore[no-untyped-def]
            self.calls += 1
            return real(session, **kwargs)

        monkeypatch.setattr(identity, "principals_for_user", _counting)

        with self.factory() as session:
            self.tenant = f.make_tenant(session, "acme")
            self.alice = f.make_user(session, self.tenant, "alice", password_hash=_PASSWORD_HASH)
            self.ghost = f.make_user(session, self.tenant, "ghost")
            self.novault = f.make_user(session, self.tenant, "novault")
            self.ex_user = f.make_user(
                session, self.tenant, "ex", status="left", password_hash=_PASSWORD_HASH
            )
            self.dept = f.make_department(session, self.tenant, "财务部")
            self.alice.primary_dept_id = self.dept.id
            self.other = f.make_user(session, self.tenant, "bob", password_hash=_PASSWORD_HASH)
            session.commit()

    # ------------------------------------------------------------------ 登录 / 登出

    def login(
        self,
        *,
        tenant: str = "acme",
        username: str = "alice",
        password: str = _PASSWORD,
    ) -> Any:  # type: ignore[no-untyped-def]
        return self.client.post(
            _LOGIN, json={"tenant": tenant, "username": username, "password": password}
        )

    def as_alice(self) -> tuple[str, str]:
        """登进来一次，返回 `(raw cookie 值, csrf 令牌)`。

        绝大多数用例的前置都是这一发。它走真通路而不是直接 `issue_session`：
        「端点签的票端点自己认得」这件事本身要过一遍，而绕过服务层签发的形状属接缝那几条。
        """
        response = self.login()
        assert response.status_code == 200, response.text
        raw = _cookie_value(response)
        assert raw is not None
        return raw, str(response.json()["data"]["csrf_token"])

    def whoami(self, raw_cookie: str | None) -> Any:  # type: ignore[no-untyped-def]
        headers = {} if raw_cookie is None else {"cookie": f"{SESSION_COOKIE_NAME}={raw_cookie}"}
        return self.client.get(_WHOAMI, headers=headers)

    def logout(
        self, raw_cookie: str | None, csrf: str | None = None, *, csrf_header: bool = True
    ) -> Any:  # type: ignore[no-untyped-def]
        headers: list[tuple[str, str]] = []
        if raw_cookie is not None:
            headers.append(("cookie", f"{SESSION_COOKIE_NAME}={raw_cookie}"))
        if csrf_header and csrf is not None:
            headers.append((_CSRF_HEADER, csrf))
        return self.client.post(_LOGOUT, headers=headers)

    def close(self) -> None:
        self.engine.dispose()


# ---------------------------------------------------------------------- 读数小工具


def _cookie_value(response: Any) -> str | None:  # type: ignore[no-untyped-def]
    """从 `set-cookie` 里取会话 cookie 的**原文值**；没有则 `None`。"""
    for header in response.headers.get_list("set-cookie"):
        if header.startswith(f"{SESSION_COOKIE_NAME}="):
            return header.split(";")[0].partition("=")[2]
    return None


def _set_cookie(response: Any) -> list[str]:  # type: ignore[no-untyped-def]
    return response.headers.get_list("set-cookie")


def _code(response: Any) -> str:  # type: ignore[no-untyped-def]
    return str(response.json()["error"]["code"])


def _message(response: Any) -> str:  # type: ignore[no-untyped-def]
    return str(response.json()["error"]["message"])


def _sessions(harness: _Harness) -> list[UserSession]:
    with harness.factory() as session:
        return list(session.scalars(select(UserSession)))


def _audit_rows(harness: _Harness) -> list[AuditLog]:
    with harness.factory() as session:
        return list(session.scalars(select(AuditLog)))


def _spy_verifier(
    monkeypatch: pytest.MonkeyPatch, *, ok: bool = False
) -> list[tuple[str, str | None]]:
    """把 `login.py` 里的 `verify_password` 换成记录器，返回 `(口令, 那枚被比的串)` 列表。

    每多一项就是多算了一次。**必须在被测模块的名字上换**（`login_module.verify_password`），
    换 `kb.core.credentials` 那份是空的——`from … import` 拷贝的是函数对象，不是槽位。

    记第二半而不是只记次数，是因为「次数对上了但比错了东西」也能让时间平摊失效：
    一支拒登若拿 `""` 或一个 `n=2` 的串去比，`len(seen) == 1` 照样绿。
    `DUMMY_PASSWORD_HASH` 是现行参数，所以拿它当等值目标就是安全的，不需要再验一次。

    `ok=False` 让所有比对都失败，于是这些用例可以只观察「算了什么」而不引入一次真 scrypt；
    要放行的一支自己传 `ok=True`（此时它不再验口令，所以配的用例必须另有判据，见下面两处）。
    """
    seen: list[tuple[str, str | None]] = []

    def _spy(password: str, stored: str | None) -> bool:
        seen.append((password, stored))
        return ok

    monkeypatch.setattr(login_module, "verify_password", _spy)
    return seen


def _spy_scrypt(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """换掉 `hashlib.scrypt` 本身，观察**真正进了 OpenSSL 的那一发**。

    比数 `verify_password` 更靠下一层，专门用于「库里那一行是历史参数」这一族：
    `services/auth/login.py` 里只有一次 `verify_password(password, user.password_hash)`
    而库里那一行是**我们自己种进去的**，所以替身看到的 `kwargs["n"]` 能直接证
    「按串里的参数算」这条口径穿过了整条 HTTP 通路，而不只是停在纯函数层。
    """
    calls: list[dict[str, Any]] = []

    def _fake(*args: Any, **kwargs: Any) -> bytes:
        calls.append(kwargs)
        # 返回全零：比对必然失败，于是这一族用例照样走拒登支，只观察参数
        return b"\x00" * int(kwargs["dklen"])

    monkeypatch.setattr(hashlib, "scrypt", _fake)
    return calls


def _old_shape(n: int = 1024) -> str:
    """一条**旧参数**的合法串形（`n` 不等于现行常量），手工拼以免付一次现行 scrypt。"""
    import base64

    salt = b"0123456789abcdef"
    digest = hashlib.scrypt(
        _PASSWORD.encode("utf-8"), salt=salt, n=n, r=1, p=1, dklen=16, maxmem=64 * 1024 * 1024
    )
    return "$".join(
        (
            "scrypt",
            str(n),
            "1",
            "1",
            base64.b64encode(salt).decode("ascii"),
            base64.b64encode(digest).decode("ascii"),
        )
    )


# -------------------------------------------------------------------- 线上的字面名


def test_the_wire_names_are_the_documented_literals() -> None:
    """Cookie 名与 CSRF 头名按**字面**钉一次。

    本文件其余处都在 import 那两枚常量，于是改名对我们全瞎——而它恰好是一族**不报错**的坏法：
    浏览器只认字面，两侧常量一起改仍自洽，症状是「登录成功但下一发就 401」，
    排查的人会去查会话表而不是查一个字符串（`services/auth/sessions.py` 模块头那句
    「唯一定义处」讲的正是这件事——它防的是发/认两侧，防不到「两侧与文档同时改掉」）。
    第三处是 `docs/api.md` 的身份章节，那里靠人核，这一发把锚点钉在代码侧。
    """
    assert SESSION_COOKIE_NAME == "kb_session"
    assert CSRF_HEADER_NAME == "x-csrf-token"
    assert _CSRF_HEADER == CSRF_HEADER_NAME


# -------------------------------------------------------------------------- 签发


def test_a_valid_login_returns_exactly_two_keys_and_sets_a_cookie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = _Harness(tmp_path, monkeypatch)
    try:
        response = harness.login()
        body = response.json()

        assert response.status_code == 200, response.text
        # 只有两格：不回 user_id / display_name / role。少一格就少一处「按响应字段名做差分」
        assert set(body["data"]) == {"expires_at", "csrf_token"}
        assert body["success"] is True
        # whoami 那族泄露闸按响应字段名 keyed，这里顺手确认它没被新端点顶开
        assert "password" not in json.dumps(body)
        assert _cookie_value(response) is not None
    finally:
        harness.close()


@pytest.mark.parametrize("cookie_secure", [True, False], ids=["secure", "insecure"])
def test_the_set_cookie_string_carries_every_attribute_we_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cookie_secure: bool
) -> None:
    """逐条读那一串头。

    `TestClient` 不校验 cookie 的属性组合（`api/auth.py` 模块头第一条），所以「响应里有 cookie」
    这条断言对属性全瞎：去掉 `HttpOnly` 或把 `SameSite` 写成 `none`，它照样绿。
    这里按子串逐条点名，且断的是**我们对外承诺的那几个**，不是「字符串非空」。
    """
    harness = _Harness(tmp_path, monkeypatch, cookie_secure=cookie_secure)
    try:
        response = harness.login()
        assert response.status_code == 200, response.text
        cookies = _set_cookie(response)
        assert len(cookies) == 1, cookies
        header = cookies[0]

        ttl = harness.settings.auth_session_ttl_seconds
        assert header.startswith(f"{SESSION_COOKIE_NAME}=")
        assert "HttpOnly" in header, "少了 HttpOnly：一个 XSS 就能读走会话票"
        # 整串转小写再比：starlette 1.10 渲染出来的是 `SameSite=lax`（属性名原样、值小写），
        # 按 `SameSite=Lax` 精确断会红在**我们的量具**上而不是实现上。浏览器侧的属性值不分大小写，
        # 所以这里钉的是「这一档在不在」，不是它拼成哪种驼峰。
        assert "samesite=lax" in header.lower(), "SameSite 不是 Lax：跨站 GET 会带上票"
        assert "Path=/" in header
        assert f"Max-Age={ttl}" in header, "不写 Max-Age 就成了会话 cookie，与库里 expires_at 分叉"
        assert ("Secure" in header) is cookie_secure, (
            f"Secure 应当跟随 auth_cookie_secure={cookie_secure}：{header}"
        )
        # 判定而不是遗漏：`__Host-` 前缀要求 https，本机 http 下浏览器直接拒绝写入
        assert not header.startswith("__Host-")
    finally:
        harness.close()


def test_the_login_response_does_not_include_the_token_in_the_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """票只从 `Set-Cookie` 出去一次；`data` 里没有它。

    与「库里只存摘要」是同一条纪律的两半。原文进过 JSON 体就会被界面上的任何一处
    `console.log` / 错误上报 / 埋点抄走，而 Cookie 那一头有 `HttpOnly` 挡着。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        response = harness.login()
        raw = _cookie_value(response)
        assert raw is not None

        # `response.text` 只有**响应体**，头不在里面——所以这一发证的正是「体里没有」，
        # 而不是「全文只出现一次」那种把 Set-Cookie 也算进来的弱判据
        assert raw not in response.text
        assert raw not in json.dumps(response.json())
    finally:
        harness.close()


def test_the_database_stores_the_digest_and_the_csrf_token_in_the_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """库里**没有「看到就能用」的东西**，但 CSRF 令牌例外——要点名这个例外。

    `token_digest` 是 SHA-256(raw) 的十六进制，备份外泄不等于会话外泄；
    而 `csrf_token` 是明文，因为它单独不构成身份（没有票它什么都打不开），
    且比对必须逐字相等（摘要做不到「服务端算不出客户端给的那个随机串」——它只需要等值）。
    把这一发写成「库里没有任何凭据」是假话，所以这里反过来断明文在。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        raw, csrf = harness.as_alice()
        rows = _sessions(harness)

        assert len(rows) == 1
        row = rows[0]
        assert row.token_digest == hashlib.sha256(raw.encode("utf-8")).hexdigest()
        assert len(row.token_digest) == 64
        assert raw not in (row.token_digest, row.csrf_token)
        assert row.revoked_at is None
        assert row.revoke_reason is None
        # CSRF 那一列**就是**明文，且响应里给的就是它
        assert row.csrf_token == csrf
        # expires_at 由 ttl 推出来，不比对秒（时钟只读一次）
        assert row.expires_at > utc_now()
    finally:
        harness.close()


def test_a_successful_login_writes_one_session_row_and_one_audit_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """成功那一发的**三样**产物：会话行、审计行、`Set-Cookie`。

    前两条同批提交（`get_session` teardown），所以不存在「票已落而没人知道它是谁签的」。
    审计行的 `target_id` 是会话行 id、`request_id` 与响应头同串——后者是 `audit_log` 建索引的
    唯一理由，串错了这张表就退回「靠时间戳模糊对齐」。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        response = harness.client.post(
            _LOGIN,
            headers={"x-request-id": "trace-auth-1"},
            json={"tenant": "acme", "username": "alice", "password": _PASSWORD},
        )
        assert response.status_code == 200, response.text
        sessions = _sessions(harness)
        rows = _audit_rows(harness)

        assert len(sessions) == 1
        assert len(rows) == 1
        audit = rows[0]
        assert audit.action == "auth_login"
        assert audit.target_type == "session"
        assert audit.target_id == str(sessions[0].id)
        assert audit.tenant_id == harness.tenant.id
        assert audit.actor_id == harness.alice.id
        # 关联键三处同串（日志 / 响应头 / 审计行）——`audit_log.request_id` 建索引的唯一理由
        assert audit.request_id == "trace-auth-1" == response.headers["x-request-id"]
        # 提交进来的原值一个字节都不落（`services/auth/audit.py` 模块头第二段）
        assert _PASSWORD not in json.dumps(audit.detail)
        assert "alice" not in json.dumps(audit.detail)
        assert audit.detail == {"expires_at": sessions[0].expires_at.isoformat()}
        assert _cookie_value(response) is not None
    finally:
        harness.close()


# ---------------------------------------------------------------- 拒登：三支同句 + 每支一次 scrypt


def test_every_credential_denial_says_the_very_same_sentence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """五种「进不来」共用一句话：用户名不存在 / 口令错 / 有账号无凭据 / 租户不存在 / 租户停用。

    逐字对拍而不是 `in`，且**五种放在同一发里比**：parametrize 各跑各的，只能各自断言等于一个
    字面值，而字面值抄自实现时那条断言就退化成「代码等于代码」。这里先收齐五句再两两相等，
    于是「新加一支顺手写了句话」当场红。

    这一族守的是**存在性预言机**：能区分「没这个人」与「有这个人但口令错」，
    就等于交付一份可翻页的名册（同 `services/retrieval/principals.py:_unknown_user` 那条纪律，
    也与步 R 把去重命中改成不可枚举是同一族）。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        with harness.factory() as session:
            suspended = f.make_tenant(session, "off")
            session.execute(
                update(Tenant).where(Tenant.id == suspended.id).values(status="suspended")
            )
            session.commit()

        denials = [
            ("acme", "nobody", _PASSWORD),  # 用户名不存在
            ("acme", "alice", "wrong-password"),  # 口令错
            ("acme", "novault", _PASSWORD),  # 有账号无凭据（password_hash IS NULL）
            ("nosuchtenant", "alice", _PASSWORD),  # 租户不存在
            ("off", "alice", _PASSWORD),  # 租户停用
        ]
        responses = [harness.login(tenant=t, username=u, password=p) for t, u, p in denials]

        for label, response in zip(denials, responses, strict=True):
            assert response.status_code == 401, (label, response.text)
            assert _code(response) == "invalid_credentials", (label, response.text)
            assert _message(response) == _DENIED_MESSAGE, (label, response.text)
        assert len({response.text for response in responses}) == 1, "五支的响应体出现了差异"
        # 一个都没打到业务读端，也没落任何一张票
        assert harness.calls == 0
        assert _sessions(harness) == []
        assert _audit_rows(harness) == []
    finally:
        harness.close()


@pytest.mark.parametrize(
    ("username", "password", "expected_stored"),
    [
        pytest.param("nobody", _PASSWORD, DUMMY_PASSWORD_HASH, id="user_absent"),
        pytest.param("alice", "wrong-password", _PASSWORD_HASH, id="bad_password"),
        pytest.param("novault", _PASSWORD, DUMMY_PASSWORD_HASH, id="no_credential"),
        pytest.param("   ", _PASSWORD, DUMMY_PASSWORD_HASH, id="whitespace_username"),
        pytest.param("alice", " ", _PASSWORD_HASH, id="blank_password"),
    ],
)
def test_each_denial_pays_exactly_one_scrypt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    username: str,
    password: str,
    expected_stored: str,
) -> None:
    """**恰好一次**，五支都是，且比的是**该比的那一枚串**。这是「响应时间不是枚举器」的兑现形状。

    替身而不是真算：五支各跑真 scrypt 只证「慢」，证不了「每一支都跑」；换成记录器以后
    「`user is None` 直接 return」这个最好写的版本会红在 `len(seen) == 1` 上而不是红在计时上。
    `login.py` 里 `verify_password` 是模块级名字，所以缝在 `login_module` 上。

    第二半（`expected_stored`）把「dummy 用在哪几支」钉成清单：三支没有真哈希的走
    `DUMMY_PASSWORD_HASH`，两支手里有真哈希的走真哈希——**后两支不该补跑 dummy**，
    否则「恰好一次」变成「两次」，白烧一倍 CPU。

    后两支（全是空白的用户名 / 全是空白的口令）**故意不在 pydantic 层特判**：
    `min_length=1` 放行它们（长度不为零），strip 之后空用户名落进「查无此人」那支、
    空白口令与真哈希比一次，拒登照样付满。给空口令补一条 if 的下场是它比错口令**快**
    ——而快就是可枚举。（真正长度为零的那一支走 422，
    见 `test_the_shape_gate_runs_before_the_scrypt_gate`。）
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        seen = _spy_verifier(monkeypatch)

        response = harness.login(username=username, password=password)

        assert response.status_code == 401, response.text
        assert len(seen) == 1, f"这一支算了 {len(seen)} 次，时间差就是枚举器"
        assert seen[0] == (password, expected_stored)
    finally:
        harness.close()


def test_a_successful_login_pays_exactly_one_scrypt_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """成功那一支也是**一次**：不是「先 dummy 再真哈希」，也不是「再验一遍」。

    与上一发同族但方向相反——只断拒登侧会把「每次都算两遍」写成绿灯，而那是把登录端点的
    CPU 放大面**翻倍**（`core/credentials.py` 模块头第 4 条：约 13 QPS 吃满一核 → 约 6.5）。
    替身返回 True，所以这一发同时是「票确实签出来了」的另一半证明（不靠真口令）。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        seen = _spy_verifier(monkeypatch, ok=True)

        response = harness.login()

        assert response.status_code == 200, response.text
        assert len(seen) == 1
        assert len(_sessions(harness)) == 1
    finally:
        harness.close()


def test_the_verifier_uses_the_stored_parameters_not_the_current_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """把「串形自描述」这条口径穿过整条 HTTP 通路量一遍。

    纯函数层那一发（`tests/test_core_credentials.py`）证的是 `verify_password` 按串里的参数算；
    这一发证的是**登录端点没有中途换成现行常量**——`login.py` 只把库里那一列原样递下去，
    但「原样」这件事在没有读端通路的今天只能这样量一次。替身看到 `n=1024` 才说明中间没被顶包。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        legacy = _old_shape()
        with harness.factory() as session:
            session.execute(
                update(User).where(User.id == harness.alice.id).values(password_hash=legacy)
            )
            session.commit()

        calls = _spy_scrypt(monkeypatch)
        response = harness.login()

        assert response.status_code == 401, response.text  # 替身恒返回全零，所以照样拒
        assert len(calls) == 1
        assert calls[0]["n"] == 1024, "登录通路把历史串按现行参数重算了——轮换参数等于作废全库口令"
        assert calls[0]["dklen"] == 16
    finally:
        harness.close()


# --------------------------------------------------------- 停权那一支：换句、换码、排在口令之后


def test_a_stopped_account_hears_a_different_sentence_after_the_password_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """四档停权同句同码，且**必须**先过口令。

    两半各自挡一种坏法：
    - 四档合并成一句话（`left` / `disabled` / `left_at` 非空 / `deleted_at` 非空）：
      差异只进结构化日志，不进响应。给「停用的账号」留一个可区分的回话就是一个不需要口令的枚举器。
    - 判据排在口令**之后**：只有已经证明自己知道口令的人才听得到「账号已停用」。
      提前的代价第二条更要紧——它会允许「任何人凭一个用户名就能吊销那个人」。
      这里用 `ex_user` + 错口令量那一半：下场是 `_DENIED_MESSAGE` 而不是 `_STOPPED_MESSAGE`。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        with harness.factory() as session:
            disabled = f.make_user(session, harness.tenant, "off", password_hash=_PASSWORD_HASH)
            by_timestamp = f.make_user(
                session, harness.tenant, "left-at", password_hash=_PASSWORD_HASH
            )
            tombstone = f.make_user(session, harness.tenant, "gone", password_hash=_PASSWORD_HASH)
            session.execute(update(User).where(User.id == disabled.id).values(status="disabled"))
            session.execute(
                update(User)
                .where(User.id == by_timestamp.id)
                .values(left_at=utc_now() - timedelta(days=1))
            )
            session.execute(
                update(User).where(User.id == tombstone.id).values(deleted_at=utc_now())
            )
            session.commit()

        stopped = [
            harness.login(username="ex", password=_PASSWORD),
            harness.login(username="off", password=_PASSWORD),
            harness.login(username="left-at", password=_PASSWORD),
            harness.login(username="gone", password=_PASSWORD),
        ]
        # 正对照：**未删的活人**拿错口令时听到的还是凭据那一句
        wrong_password_on_a_stopped_account = harness.login(username="ex", password="nope")
        unknown_username = harness.login(username="nobody", password=_PASSWORD)

        for response in stopped:
            assert response.status_code == 401, response.text
            assert _code(response) == "account_stopped", response.text
            assert _message(response) == _STOPPED_MESSAGE, response.text
        assert len({response.text for response in stopped}) == 1, "四档之间出现了可区分的响应"

        assert wrong_password_on_a_stopped_account.status_code == 401
        assert _code(wrong_password_on_a_stopped_account) == "invalid_credentials"
        assert _message(wrong_password_on_a_stopped_account) == _DENIED_MESSAGE, (
            "停权判据排到了口令之前——枚举器从此不需要口令"
        )
        assert _message(unknown_username) != _message(stopped[0]), (
            "停权与凭据拒登合成了同一句话：管理员将无法回答「这人是没注册还是被停了」"
        )
        assert harness.calls == 0
        assert _sessions(harness) == []
    finally:
        harness.close()


def test_a_stopped_account_keeps_its_live_session_row_and_the_read_side_is_what_blocks_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """登记 B' **没有交付**批量撤销，并证它为什么今天还不是洞。

    用户裁定是「拒登 + 撤销现役会话」，后半句落在写停权的那一刻（步 C' / 步 D'），
    机制在 `services/auth/login.py` 模块头第四条：拒绝路径上的写在 `raise` 之前 flush 过会
    **随异常一起消失**（`core/db_sync.py` 的 `get_session` teardown 回滚），要持久只能翻案规矩 5
    或让端点对这一支 return 信封而不是 raise——后者今天不红任何闸，正因如此不能选它。

    所以这里断的**不是**「会话被撤了」，而是两件同时成立的事实：
    1. 库里留着「停权者的一张现役票」（`revoked_at IS NULL`）——这是已知代价，不是回归；
    2. 那张票**打不到任何东西**：`whoami` 走 `session` 档认票成功，随后被
       `principals_for_user` 以 403 挡下。兜住它的是读侧，不是撤销。
    把这条读成「离职即失权」是错的，读成「所以没兜住」也是错的。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        raw, _ = harness.as_alice()
        assert harness.whoami(raw).status_code == 200

        with harness.factory() as session:
            session.execute(update(User).where(User.id == harness.alice.id).values(status="left"))
            session.commit()

        denial = harness.login()
        row = _sessions(harness)[0]
        after = harness.whoami(raw)

        assert _code(denial) == "account_stopped"
        assert row.revoked_at is None, "登录期已经撤销了——那条写在拒绝路径上的写会随异常回滚"
        assert row.revoke_reason is None
        assert after.status_code == 403, "停权者的现役票还能读到东西：兜底那一半不成立了"
        assert _code(after) == "permission_denied"
        # 撤销这件事**不是**认票失败：认票成功、展开失败，所以话术是 403 那句而非 401 那句
        assert _message(after) != _EXPIRED_MESSAGE
    finally:
        harness.close()


# --------------------------------------------------------------- 接缝：认的是行，不是请求


class _LogSpy:
    """结构化日志的记录器（形状照 `tests/test_app.py` 那几处 recorder）。

    「不作数」与「没发生」在响应上长得一样：`session` 档带身份头时头被忽略，
    如果连一条 warning 都没有，一个把「加档」读成「放开」的部署就永远不知道自己配错了。
    """

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def warning(self, event: str, **kwargs: Any) -> None:
        self.events.append((event, kwargs))

    def info(self, event: str, **kwargs: Any) -> None:
        self.events.append((event, kwargs))

    def names(self) -> list[str]:
        return [name for name, _ in self.events]


def test_the_session_cookie_yields_the_identity_written_in_the_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """带票的 `whoami` 回的是**库里那一行**的两个 id。

    这一发是整格 B' 的正面：`trusted_headers` 交出的两个 id 来自客户端，这里交出的来自
    我们签出去又读回来的行。下游（`principals_for_user`）看不出区别——所以断言只能落在这里。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        raw, _ = harness.as_alice()
        response = harness.whoami(raw)

        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["user_id"] == harness.alice.id
        assert data["tenant_id"] == harness.tenant.id
        # 部门确实展开了（票 → 主体集这条链是通的），且没有把部门名漏进响应
        assert data["dept_count"] == 1
        assert "财务部" not in response.text
        assert harness.calls == 1
    finally:
        harness.close()


def test_an_identity_header_does_not_pick_the_identity_under_the_session_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`session` 档带身份头 ⇒ **头不作数**，但留一条 warning；下场不是 401。

    计划里这一族原先写的是「带 `x-user-id` 就 401」，落地时改成了「忽略 + 留痕」，两条理由：
    `trusted_headers` 是**永久**网关契约（步 A'-3c 定案），一个既挂网关又开真登录的部署会
    每发都带这两个头——拒它等于让「加一档」变成整站不可用；而忽略它是**安全**的方向：
    客户端抢头挑不走身份（挑身份要靠的是票，而票在 httpOnly 的 Cookie 里）。
    红话因此落在「身份归了头里那个人」，而不是落在状态码上。
    """
    harness = _Harness(tmp_path, monkeypatch)
    spy = _LogSpy()
    monkeypatch.setattr(identity, "logger", spy)
    try:
        raw, _ = harness.as_alice()
        response = harness.client.get(
            _WHOAMI,
            headers={
                "cookie": f"{SESSION_COOKIE_NAME}={raw}",
                "x-tenant-id": str(harness.tenant.id),
                "x-user-id": str(harness.other.id),  # bob：同租户的另一个人
            },
        )

        assert response.status_code == 200, response.text
        assert response.json()["data"]["user_id"] == harness.alice.id, "头里那个人变成了身份来源"
        assert spy.names().count("identity_header_ignored") == 2, spy.names()
        ignored = [kwargs for name, kwargs in spy.events if name == "identity_header_ignored"]
        assert {str(row["header"]) for row in ignored} == {
            identity.TENANT_HEADER,
            identity.USER_HEADER,
        }
        # 不回显头值：它是身份声明，而这条 warning 出到的是集中日志。
        # 按**逐值等值**比，不按子串：`json.dumps` 把中文转成 `\\uXXXX` 转义，里面满是数字，
        # 拿一个小整数 id 做子串判据会永远命中（本用例的第一版就是这么写错的），
        # 而那恰好像「判据成立」——它红的时候不代表回显了，绿的时候也不代表没回显。
        assert {tuple(sorted(row)) for row in ignored} == {("detail", "header", "identity_source")}
        for row in ignored:
            for value in row.values():
                assert str(value) != str(harness.other.id)
                assert str(value) != raw
    finally:
        harness.close()


def test_the_session_source_refuses_a_header_only_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """只有头、没有票 ⇒ 401，且**压根不进查询层**。

    这是「加档 ≠ 放开」的正面：默认值不动，两档并存于配置里但**不并存于一次请求**
    （`resolve_actor` 的 `if / elif / else`，不是「先试 cookie 再退回头」）。
    放过去的话下场是 403 或 200——那正是「悄悄接受自报身份」的形状。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        response = harness.client.get(
            _WHOAMI,
            headers={"x-tenant-id": str(harness.tenant.id), "x-user-id": str(harness.alice.id)},
        )

        assert response.status_code == 401, response.text
        assert _code(response) == "session_expired"
        assert _message(response) == _EXPIRED_MESSAGE
        assert harness.calls == 0
    finally:
        harness.close()


def test_the_disabled_source_refuses_a_valid_cookie_and_the_login_endpoint_does_not_care(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """开关只管**运行期**，不管签发期——这一句必须有用例，否则它是猜测。

    `disabled` 的含义是「这个进程不接受任何身份」，而登录端点没有读它：它只负责把凭据换成一张票。
    于是 `disabled` 的部署能签票但谁也进不来，**没有数据面**，这是可接受的下场而不是漏洞；
    把它写成「登录端点也该 401」会让 `trusted_headers` 那类部署（不走票、只走头）
    的建号通路连带失效，而那是永久契约。
    两句话术也必须分开：开关那句指向部署，票那句指向登录页（`whoami` 的两条负例同族不同因）。
    """
    closed = _Harness(tmp_path, monkeypatch, identity_source="disabled", name="closed")
    try:
        with closed.factory() as session:
            issued = issue_session(
                session,
                tenant_id=closed.tenant.id,
                user_id=closed.alice.id,
                ttl_seconds=3600,
            )
            session.commit()
            raw = issued.raw_token

        login = closed.login()
        denied = closed.whoami(raw)

        assert login.status_code == 200, "登录端点读了身份开关——那会关掉不走票的部署的建号通路"
        assert denied.status_code == 401
        assert _code(denied) == "unauthorized"
        assert _message(denied) != _EXPIRED_MESSAGE, "两种 401 合了句：修的方向就此不可分"
        assert closed.calls == 0
        # 票签出来了，只是没人认它——`disabled` 说的是「不接受身份」，不是「不签发」：
        # 直种的那张 + 登录又签的那张，两行都在库里且都没被撤
        rows = _sessions(closed)
        assert len(rows) == 2, [row.token_digest for row in rows]
        assert all(row.revoked_at is None for row in rows)
        assert token_digest(raw) in {row.token_digest for row in rows}
    finally:
        closed.close()


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(
            [("cookie", "kb_session=aaaa"), ("cookie", "kb_session=bbbb")],
            None,
            id="two_cookie_headers",
        ),
        pytest.param(
            [("cookie", "kb_session=aaaa; kb_session=bbbb")], None, id="two_pairs_in_one_header"
        ),
    ],
)
def test_a_repeated_session_cookie_is_refused_rather_than_first_wins(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    first: list[tuple[str, str]],
    second: None,
) -> None:
    """票出现两次一律 422，**两种传输形状都测**。

    只测一条会漏：`request.cookies` 是**字典**且 starlette 只从**第一个** `Cookie:` 头构造它，
    所以「多个 `Cookie:` 头」与「一条头里两对」是两条不同的静默通路——而真实浏览器发的是
    后者、若干网关的重写会造出前者。判据住在 `api/identity.py:session_cookie_of`，
    本文件**不测它的实现**，测的是端点真的接住了它（登出那一发也走同一处，见下面那一发）。

    422 而不是「取第一条」：与身份头那条顶号判据同族。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        raw, _ = harness.as_alice()
        headers = [*first, ("x-csrf-token", "whatever")]

        seam = harness.client.get(_WHOAMI, headers=headers)
        logout = harness.client.post(_LOGOUT, headers=headers)

        assert seam.status_code == 422, seam.text
        assert _code(seam) == "validation_failed"
        assert seam.json()["error"]["message"] == "会话凭据出现多次，无法判定身份"
        # 同一处判据、两个入口：登出也不许「认第一条」
        assert logout.status_code == 422, logout.text
        assert logout.json()["error"]["message"] == seam.json()["error"]["message"]
        assert harness.calls == 0
        # 正对照：单条仍然认
        assert harness.whoami(raw).status_code == 200
    finally:
        harness.close()


def test_a_tampered_cookie_says_the_same_thing_as_a_revoked_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """改过的票、查无此行的票、已撤销的票、没带票——四者逐字同句同码。

    模块头第 5 条（`services/auth/sessions.py`）。分开报会交付一枚探针：
    「已撤销」与「不存在」的差别能回答「某个 digest 曾经是我们的某张票」，
    而那已经足够回答「这家公司有人上过班」。
    接缝也不对票值做形状校验——加正则会把「格式不对」与「库里没有」劈成两句，
    而那正是这里不要的差异。非 ASCII 的 Cookie 值这一档测不到（httpx 在发出前就按 ascii 编码头值），
    所以 `token_digest` 的 UTF-8 编码取向只能在纯函数层钉（`tests/test_core_credentials.py` 同族）。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        raw, csrf = harness.as_alice()
        assert harness.whoami(raw).status_code == 200

        tampered = harness.whoami(f"{raw[:-2]}zz")
        garbage = harness.whoami("%25-not-a-token")
        missing = harness.whoami(None)
        assert harness.logout(raw, csrf).status_code == 200
        revoked = harness.whoami(raw)

        for response in (tampered, garbage, missing, revoked):
            assert response.status_code == 401, response.text
            assert _code(response) == "session_expired", response.text
            assert _message(response) == _EXPIRED_MESSAGE, response.text
        # 逐字对拍含整个响应体：`request_id` 在**响应头**不在信封里，所以这一句是干净的
        assert len({response.text for response in (tampered, garbage, missing, revoked)}) == 1
    finally:
        harness.close()


def test_an_expired_row_is_refused_without_being_marked_revoked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """自然过期与撤销是**两条独立的下场**，不合并成一列也不互相顶替（规矩 10）。

    过期用夹具把 `expires_at` 改到过去，而不是给生产签名加一个时钟旋钮——那笔代价写在
    `sessions.py` 模块头末段：判过期用应用侧 `utc_now()`。
    过期票打登出应当是 `200 revoked=false`（意图已达成）且**不写** `revoke_reason`：
    「自己到点失效」与「有人撤了它」在合规回看里是两件事。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        raw, csrf = harness.as_alice()
        with harness.factory() as session:
            session.execute(update(UserSession).values(expires_at=utc_now() - timedelta(hours=1)))
            session.commit()

        seam = harness.whoami(raw)
        logout = harness.logout(raw, csrf)
        row = _sessions(harness)[0]

        assert seam.status_code == 401
        assert _code(seam) == "session_expired"
        assert logout.status_code == 200, logout.text
        assert logout.json()["data"]["revoked"] is False
        assert row.revoked_at is None, "过期被写成了撤销：那一列从此答不出「谁撤的」"
        assert row.revoke_reason is None
    finally:
        harness.close()


# -------------------------------------------------------------------------- 登出：选型兑现的那一族


def test_logging_out_recalls_the_ticket_immediately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**服务端会话这一格的全部承诺就在这一发里。**

    判据不是「`revoked` 回 `true`」——JWT 也能让登出返回 true，然后那张令牌在自己的 TTL 内
    照样有效，要等黑名单才撤得回，而黑名单就是本表。真正只有服务端会话能给出的是：
    **登出后拿同一张票再打一发业务端点 ⇒ 401**。少这一句，「不用 JWT」这个选型就只是散文。

    顺带三件：库里 `revoked_at` / `revoke_reason` 写成了什么（`logout` 那枚字面值冻结在
    `db/models/auth.py`，将来要能回答「这批人是自己走的还是被查出来的」）、清除 cookie 的属性
    与签发那一发逐字对齐（属性不齐 ⇒ 浏览器留着原 cookie，症状是「登出了但下一发仍 200」而库里
    已经撤了，排查的人会去查撤销而不是查一个 `path=`）、审计两行且登出那行的 `target_id` 指向
    同一张票。`harness.calls` 只有一发（两发 whoami 里只有撤销前那次展开了主体）⇒
    撤销后那发在认票阶段就挡下，而登出**没走接缝**，未登录也退得了。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        raw, csrf = harness.as_alice()
        before = harness.whoami(raw)
        logout = harness.logout(raw, csrf)
        after = harness.whoami(raw)

        assert before.status_code == 200, before.text
        assert logout.status_code == 200, logout.text
        assert logout.json()["data"]["revoked"] is True
        assert after.status_code == 401, after.text
        assert _code(after) == "session_expired"
        # 主体只展开了**一次**（登出前那发 whoami）：撤销后那发在认票就被挡下、压根没到
        # `principals_for_user`；而登出那一发零次 ⇒ 它没挂 `ActorDep`，未登录也退得了。
        # 写成 `== 2` 会红在「撤销后那发仍展开了主体」上，而那正是这一发要证的**反面**。
        assert harness.calls == 1, "撤销后那一发仍然展开了主体，或登出那一发走了身份接缝"

        rows = _sessions(harness)
        assert len(rows) == 1
        assert rows[0].revoked_at is not None
        assert rows[0].revoke_reason == REVOKE_LOGOUT
        assert rows[0].revoke_reason == "logout", "字面值改了而两枚常量一起跟着改"

        cleared = _set_cookie(logout)
        assert len(cleared) == 1, cleared
        assert cleared[0].startswith(f"{SESSION_COOKIE_NAME}=")
        assert "Max-Age=0" in cleared[0] or "max-age=0" in cleared[0].lower(), cleared[0]
        assert "Path=/" in cleared[0]
        assert "HttpOnly" in cleared[0]
        assert "samesite=lax" in cleared[0].lower(), cleared[0]

        actions = [(row.action, row.target_id) for row in _audit_rows(harness)]
        assert actions == [
            ("auth_login", str(rows[0].id)),
            ("auth_logout", str(rows[0].id)),
        ], actions
    finally:
        harness.close()


def test_a_second_logout_reports_false_and_writes_no_second_audit_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """重放：第二次 `revoked=false`，审计仍两行。

    本发曾被写成「规矩 12 在两个引擎上答案不同」的那一格，**那个归因已撤**（P7 第二轮步 C'）：
    撤一张已撤的票时那条 UPDATE 的谓词带 `revoked_at IS NULL`，于是它**匹配 0 行**——
    匹配数与改变数在这里是同一个 0，落在两种口径**相同**的那一批上，测不出任何差别。
    而「MySQL 报改变数、SQLite 报匹配数」这整句在本仓通路上也不成立：MySQL dialect 在连接期把
    `CLIENT.FOUND_ROWS` 硬 OR 进 `client_flag`，经它报的是**匹配数**。真正的对照是
    「同一台库、两根客户端管子」，读数在 `tests/test_roster_mysql.py` 的归属那一发。
    本发留在原位是因为它证的三件事与 `rowcount` 无关：重放回 `false`、审计不多出一行、
    第一次留下的撤销原因不被覆盖。服务层那个布尔仍来自写前点读 + 写后回读（规矩 12 的处置不变）。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        raw, csrf = harness.as_alice()
        assert harness.logout(raw, csrf).json()["data"]["revoked"] is True

        replay = harness.logout(raw, csrf)

        assert replay.status_code == 200, replay.text
        assert replay.json()["data"]["revoked"] is False
        assert [row.action for row in _audit_rows(harness)] == ["auth_login", "auth_logout"]
        # 重放不覆盖第一次留下的撤销时间与原因（`revoke_session` 的谓词带 `revoked_at IS NULL`）
        rows = _sessions(harness)
        assert len(rows) == 1
        assert rows[0].revoke_reason == REVOKE_LOGOUT
    finally:
        harness.close()


def test_logging_out_without_a_ticket_is_a_plain_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """没带票 ⇒ `200 revoked=false`，**且不下发清除 cookie、不写审计**。

    幂等那一档的下场是「意图已达成」。做成 401 会让界面上的「退出」按钮在会话自然过期或
    清过 cookie 之后报错，于是用户停在登录页上按着一个会红的按钮。
    不下发 `Set-Cookie` 是因为没有东西可清——而 `delete_cookie` 在没票的响应上会**新增**一条头，
    浏览器会照它写一枚空值的同名 cookie，于是下一发登录成功后那一枚空值又被发上来
    （`session_cookie_of` 读到空串 ⇒ 查无此摘要 ⇒ 401）。症状是「登录成功但谁都进不去」。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        response = harness.logout(None)

        assert response.status_code == 200, response.text
        assert response.json() == {"success": True, "data": {"revoked": False}}
        assert _set_cookie(response) == [], _set_cookie(response)
        assert _audit_rows(harness) == []
        assert harness.calls == 0
    finally:
        harness.close()


def test_a_ticket_we_never_issued_logs_out_without_judging_csrf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """陌生票 ⇒ `200 revoked=false`，**且不判 CSRF**，但仍然清 cookie。

    「不判 CSRF」不是漏了：那一发没有任何可损害的状态（库里没有这张票，撤销它一个字节都不改），
    而 CSRF 判据的存在理由**只有**「挡住第三方改我们的状态」。对着一张查无此行的票要求令牌，
    换来的是一句 401 和一个会误导排查的方向。
    清 cookie 是另一回事：那张票在浏览器里已经是垃圾，留着只会让下一次登录之前的每一发都带上它。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        response = harness.logout("not-a-token-we-signed", csrf_header=False)

        assert response.status_code == 200, response.text
        assert response.json()["data"]["revoked"] is False
        assert _set_cookie(response) != []
        assert _audit_rows(harness) == []
    finally:
        harness.close()


@pytest.mark.parametrize(
    ("csrf", "csrf_header"),
    [
        pytest.param(None, False, id="header_absent"),
        pytest.param("", True, id="header_empty"),
        pytest.param("   ", True, id="header_blank"),
        pytest.param("a-token-that-is-not-ours", True, id="header_wrong_value"),
    ],
)
def test_a_bad_csrf_leaves_the_ticket_active(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    csrf: str | None,
    csrf_header: bool,
) -> None:
    """CSRF 不对 ⇒ 401 `csrf_check_failed`，**且那张票还在服役**。

    次序是承重的：CSRF 判据必须排在撤销**之前**，意图是「任何第三方站点不该能用一发被诱导的
    POST 把别人的会话登出」——CSRF 的经典危害不是读数据而是改状态，而登出就是改状态。
    反过来这一发的红话也不能是「401 但票撤了」，所以后半句断的是 `whoami` 仍 200。

    **这一发挡不住单点变异，是量出来的**（2026-12-16 步 B'）：只把 `_require_csrf` 挪到
    `revoke_session` 之后，本文件全绿——那一支照样 `raise`，而 `get_session` 在异常路径回滚，
    撤销从未落库。让它变红要两处一起坏（挪次序 + 把 `except` 分支的 `rollback()` 换成
    `commit()`），此时该族四档与 `test_two_csrf_headers_are_refused_rather_than_first_wins`
    一起红。所以这里的 `revoked_at is None` 断的是**下场**而不是**次序**，
    而次序的守卫在 `src/kb/api/auth.py` 模块头第四条那句禁令里——别把本发读成「次序有用例钉着」。

    四档同句同码：缺失与错值对客户端是同一个动作（回界面重取一次令牌），
    它因此**单开一枚码**而不是并进 `unauthorized`/`session_expired`——那两句说的是「没有凭据」，
    这句说的是「凭据的一半不对」（`core/errors.py` 那条「401 里也要按修复动作分码」）。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        raw, good = harness.as_alice()

        denied = harness.logout(raw, csrf, csrf_header=csrf_header)
        alive = harness.whoami(raw)

        assert denied.status_code == 401, denied.text
        assert _code(denied) == "csrf_check_failed", denied.text
        assert _message(denied) != _EXPIRED_MESSAGE, "两种 401 合了句：修的方向就此不可分"
        assert _message(denied) != _DENIED_MESSAGE
        assert alive.status_code == 200, alive.text
        assert _sessions(harness)[0].revoked_at is None, "CSRF 判据排在了撤销之后"
        assert _audit_rows(harness) == [] or [row.action for row in _audit_rows(harness)] == [
            "auth_login"
        ]

        # 正对照：换回真令牌就撤得掉（挡的是令牌，不是这一发请求本身）
        assert good != csrf
        assert harness.logout(raw, good).json()["data"]["revoked"] is True
    finally:
        harness.close()


def test_two_csrf_headers_are_refused_rather_than_first_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CSRF 头出现两次 ⇒ 422，不是「取第一条」。

    与 `identity.py:_identity_value` 数身份头次数是**同一件事**：starlette 的 `Headers.get`
    取第一个匹配，所以客户端抢先塞一条就能挑走我们比对的那一格。这里挑走的不是身份而是
    「这一发登出算不算本人点的」——挑中的那一条可以是第三方站点自己知道的值。
    判据按次数不按「第一条是否可解析」：第二条是垃圾也照样拒。

    末句那句 `revoked_at is None` 与 `test_a_bad_csrf_leaves_the_ticket_active` 同族，
    因此**同样只在两点变异下才红**（422 那一支也走 `raise`，异常路径的回滚先兜了一层）。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        raw, csrf = harness.as_alice()

        response = harness.client.post(
            _LOGOUT,
            headers=[
                ("cookie", f"{SESSION_COOKIE_NAME}={raw}"),
                (_CSRF_HEADER, csrf),
                (_CSRF_HEADER, "not-ours"),
            ],
        )

        assert response.status_code == 422, response.text
        assert _code(response) == "validation_failed"
        assert response.json()["error"]["message"] == "请求头 x-csrf-token 出现多次，无法判定来源"
        assert _sessions(harness)[0].revoked_at is None
    finally:
        harness.close()


def test_revoking_one_ticket_leaves_another_device_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """撤销只撤**手上这一张**。

    这是「不做批量撤销」那条取舍的另一面：批量那一族属步 C'（写停权那一刻，一发会提交的 200），
    今天唯一的撤销入口是 `revoke_session`，所以两张票之间必须互不影响。
    第二张票由 `issue_session` 直接种（模拟另一台设备），撤掉的是登录那一发签的。
    反过来写（`UPDATE ... WHERE user_id=?`）在今天**也是绿的**——所以这一发是它的守卫，
    而不是「顺手多测一发」。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        raw, csrf = harness.as_alice()
        with harness.factory() as session:
            other_device = issue_session(
                session,
                tenant_id=harness.tenant.id,
                user_id=harness.alice.id,
                ttl_seconds=harness.settings.auth_session_ttl_seconds,
            )
            session.commit()

        assert harness.logout(raw, csrf).json()["data"]["revoked"] is True
        still_alive = harness.whoami(other_device.raw_token)

        assert still_alive.status_code == 200, still_alive.text
        assert still_alive.json()["data"]["user_id"] == harness.alice.id
        rows = _sessions(harness)
        assert len(rows) == 2
        assert [row.revoked_at is None for row in rows].count(True) == 1
    finally:
        harness.close()


# ---------------------------------------------------------------------- 形状闸与语法树


def test_the_shape_gate_runs_before_the_scrypt_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """超长与空串 ⇒ 422，且**一次 scrypt 都没跑**（替身的记录是空的）。

    这一发兑现的是另一条用例 docstring 里点名的那半句：`min_length=1` 放行的那些
    （空白用户名、空口令之外的写法）仍要付满一次 scrypt，而**真正长度为零**的那一支走 422。
    两句不矛盾：422 与「账号在不在」无关，所以它不携带可枚举的信息；而 `max_length` 那一格
    把「多长的串会被送去比」限住——让 422 早于那 74ms 发生，是这一族唯一真正省的开销。

    判据落在替身被调用了几次上，不是「返回了 422」：把三个上界删掉的实现**照样回 422**
    （后面 `authenticate` 里查不到人就同句 401，不是 422）——所以状态码这一半与调用次数这一半
    必须同时断，少一半的守卫挡不住「把 pydantic 约束删了、退化成每次都算一遍」。

    上界用字面值而不是 import 常量：import 的话把 `PASSWORD_MAX_CHARS` 改成 5120 会让这一发
    跟着改（它自己造 5121 字符的串），断言永远绿。所以这里钉字面，并在同一发里反射一次
    「常量还等于那个字面」——改常量的人被迫回到这一发做判定。
    """
    seen = _spy_verifier(monkeypatch)

    rejected: list[tuple[str, dict[str, str]]] = [
        ("tenant 65 字符", {"tenant": "a" * 65, "username": "alice", "password": _PASSWORD}),
        ("username 65 字符", {"tenant": "acme", "username": "u" * 65, "password": _PASSWORD}),
        ("password 513 字符", {"tenant": "acme", "username": "alice", "password": "p" * 513}),
        ("tenant 空串", {"tenant": "", "username": "alice", "password": _PASSWORD}),
        ("username 空串", {"tenant": "acme", "username": "", "password": _PASSWORD}),
        ("password 空串", {"tenant": "acme", "username": "alice", "password": ""}),
    ]
    harness = _Harness(tmp_path, monkeypatch)
    try:
        for label, body in rejected:
            response = harness.client.post(_LOGIN, json=body)

            assert response.status_code == 422, f"{label}: {response.text}"
            assert _code(response) == "validation_failed", f"{label}: {response.text}"
            # 不回显被拒的串：`tenant` 是一个公司名坐标，`password` 更不必说。
            # 空串跳过——`"" in text` 恒真，那条断言对空值没有含义（本文件第一版踩过）
            for field in ("password", "username", "tenant"):
                if body[field]:
                    assert body[field] not in response.text, f"{label} 回显了 {field}"
        assert seen == [], "pydantic 拒掉的那一发还是跑了 scrypt"

        # 正对照：满长（512）不被拒，且照样付一次 scrypt —— 上界是排他的，不是「长就拒」
        seen.clear()
        longest = harness.client.post(
            _LOGIN, json={"tenant": "acme", "username": "alice", "password": "p" * 512}
        )
        assert longest.status_code == 401, longest.text
        assert len(seen) == 1
        assert seen[0][0] == "p" * 512

        # 反射：三枚上界仍是那个字面（改了就得回到这一发重判）
        assert PASSWORD_MAX_CHARS == 512
        assert TENANT_SLUG_MAX_LENGTH == 64
        assert USERNAME_MAX_LENGTH == 64
    finally:
        harness.close()


def test_username_and_tenant_are_matched_case_insensitively(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`Alice` / `ALICE` / `Acme` 都能登入 `alice` / `acme`，且两端空白被归一。

    这条不是「用户友好」，是**两个 collation 同形**：MySQL 的 `utf8mb4_0900_ai_ci` 把
    `'a'='A'` 判成真（`rules/migrations.md` 那条事实），SQLite 默认区分。SQLite 上写等值、
    真库上靠 collation 的实现会在两引擎上给**不同的登录判据**——而唯一键
    `uq_user_tenant_username` 在真库上本来就不分大小写，所以库里同时存在 `alice` 与 `Alice`
    是不可能的，登录侧却可能只认其中一个。
    处置是登录查询两侧 `func.lower()`（`services/auth/login.py:_read_user`），
    判据写成**不区分大小写**，两引擎同形优先于「少写一次函数」。真库读数在
    `tests/test_auth_mysql.py`；索引退化那笔代价（`LOWER(username)` 用不上唯一键第二段）
    是已知且接受的，理由在 `login.py` 的 docstring 里。
    """
    harness = _Harness(tmp_path, monkeypatch)
    try:
        for tenant, username in (("Acme", "ALICE"), ("acme", "  Alice  "), ("ACME", "alice")):
            response = harness.login(tenant=tenant, username=username)
            assert response.status_code == 200, f"{tenant}/{username}: {response.text}"
            assert _cookie_value(response) is not None

        # 大小写不同的**另一个人**不存在：`BOB` 登的是 bob，登不进 alice
        assert harness.login(username="BOB").status_code == 200
        assert harness.login(username="nobody").status_code == 401
    finally:
        harness.close()


def test_the_auth_layer_neither_commits_nor_locks() -> None:
    """四个模块的语法树里没有 `commit` / `rollback` / `with_for_update`，且**判据不是空的**。

    提交点那半有结构性验收：`tests/test_app.py::_COMMIT_QUOTA` 按 AST 数全仓 `.py`，
    新文件的配额是 0 ⇒ 不写就不红（B'「零新提交点」靠的是它，不是本发）。
    **行锁那一半今天没有全仓配额表**——那张表只数 `.commit()`。现量判据：
    `grep -rn "with_for_update" tests/` 命中 28 处 / 12 个文件（含本发），它们全是各模块
    **自写**的 AST 闸，有正有负（`test_api_documents_delete.py` 那族断的是**必须有**），
    没有一条按目录计数——连 `api/deps.py` 那一处锁本身也没有闸按数量钉着。
    所以本发是 auth 这一族的**第一个**守卫，不是某条配额的副本。
    两发的分工：那条守数量，这条守写法与理由
    （`services/ingest/progress.py` 口径一：`get_session` 在响应**之后**才提交，
    端点若持住行锁，锁的持有期等于整个响应期）。

    正对照必须点名，否则「把整段代码删光」也满足三个 `not in`。
    """
    # 正对照**按模块点名**，不共用一个集合：`api/auth.py` 把读写都交给服务层，
    # 它语法树里今天就没有 `execute`——拿同一个集合套四个模块，第一版红在了正对照上而不是实现上
    expected: dict[str, tuple[Any, ...]] = {
        "api/auth.py": (auth_module, {"getlist", "set_cookie", "delete_cookie"}),
        "services/auth/sessions.py": (sessions_module, {"execute", "flush", "add"}),
        "services/auth/login.py": (login_module, {"execute"}),
        "services/auth/audit.py": (audit_module, {"add", "flush"}),
    }
    for relative, (module, must_see) in expected.items():
        calls = {
            node.func.attr
            for node in ast.walk(ast.parse(inspect.getsource(module)))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        }
        assert "with_for_update" not in calls, relative
        assert "commit" not in calls, relative
        assert "rollback" not in calls, relative
        assert must_see <= calls, f"{relative}: 正对照失效，判据已经空转（现量 {sorted(calls)}）"
    # `login.py` 的正对照只有 `execute`：它自己不 flush——落票与落审计分别发生在
    # `issue_session` 与 `record_auth_event` 里。把「只 flush」写成四个模块共用一条断言，
    # 量的就不是纪律而是语句位置了。


def test_the_revoke_reason_and_action_literals_are_the_ones_the_column_will_answer_for() -> None:
    """两族字面值按长度与内容钉一次：`logout` / `auth_login` / `auth_logout`。

    它们的共同点是**将来要回答一个问题**：`revoke_reason` 那一列要答
    「这批人是自己走的还是被查出来的」，`audit_log.action` 那一列要答「这次登录是谁做的」。
    三枚都进了库，所以改名不是重构而是数据迁移
    ——而两枚常量今天各只有一处写者、一处读者，改名的红话来自「用例里的字面值」而不是任何闸。
    列宽同时钉一次：`REVOKE_REASON_MAX_LENGTH` 与 `audit_log.action` 的 64 是这两族的真上界。
    """
    assert REVOKE_LOGOUT == "logout"
    assert len(REVOKE_LOGOUT) <= REVOKE_REASON_MAX_LENGTH
    assert REVOKE_DEPARTED == "departed" and REVOKE_DISABLED == "disabled"
    assert len(REVOKE_DEPARTED) <= REVOKE_REASON_MAX_LENGTH
    assert len(REVOKE_DISABLED) <= REVOKE_REASON_MAX_LENGTH

    assert LOGIN_ACTION == "auth_login"
    assert LOGOUT_ACTION == "auth_logout"
    assert len(LOGIN_ACTION) <= ACTION_MAX_LENGTH
    assert len(LOGOUT_ACTION) <= ACTION_MAX_LENGTH


# 限流：429 排在 scrypt 之前（2026-12-22 任务 5）
#
# 本节的**共同**前置是把额度调小（`_Harness(rate_max_attempts=…)`），而**不是**把窗调到零。
# 后者能让每一发都被拦，于是「机制在场」与「机制配坏了」在本节全部用例上同形——
# 那是 `rules/auth-roster.md` 那句「配成 0 不许读成关掉限流」的另一面。
# 窗那一维只在 `test_the_window_expires_on_the_wall_clock…` 一发里动，且它等的是**真**秒。
#
# 话术取字面值而不 import 模块私有常量，理由与本文件开头那三句相同：引用实现里的常量，
# 会让「改那句话」与「改用例」互相印证。
_RATE_LIMITED_MESSAGE = "登录尝试过于频繁，请稍后重试"


def test_the_login_endpoint_cuts_at_the_cap_and_the_cut_pays_no_scrypt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """429 的**全部价值**在它排在 `authenticate` 之前，所以判据是替身的记录而不是状态码。

    预期红位置：本文件这一族第一发跑起来时，第四发**不会**是 429（今天是 401），
    红在 `assert cut.status_code == 429`。把 `assert len(seen) == 3` 反过来写（断 4）
    才是「拒在 scrypt 之后」的形状，所以那一行今天也会随 429 一起红——两条红话指的是同一件事
    的两半：**拦住了**与**拦住之前没花钱**。

    顺带钉信封形状：`error` 只有 `code` 与 `message` 两格，而 `retry_after` 不进体（见
    `api/auth.py` 模块头第六条的理由），于是这一发同时是「别顺手把秒数塞进对外字段」的守卫——
    `tests/test_api_docs.py` 那族按响应字段名 keyed 的闸只拍成功响应，拍不到这一格。

    **本发的键集断言初稿是写歪的，且它红在翻向之后**（2026-12-22，规矩 24 那条同族）：初稿写
    `set(body) == {"success", "error"}`，RED 通里它永远到不了（前一行就红），接线后才红出来——
    而 `core/errors.py:error_envelope` 交的是三格，失败体也带 `data`（恒 `None`）。
    改的是这一行而不是实现；`body["data"] is None` 补在原位，因为「少一格」与「多一格」
    对按 `error.code` 分支的客户端不是同一件事。
    """
    harness = _Harness(tmp_path, monkeypatch, rate_max_attempts=3)
    try:
        seen = _spy_verifier(monkeypatch)

        for _ in range(3):
            response = harness.login(username="alice", password="wrong-password")
            assert response.status_code == 401, response.text
        assert len(seen) == 3

        cut = harness.login(username="alice", password="wrong-password")

        assert cut.status_code == 429, cut.text
        assert _code(cut) == "rate_limited", cut.text
        assert _message(cut) == _RATE_LIMITED_MESSAGE, cut.text
        assert len(seen) == 3, "被拦的那一发仍然跑了 scrypt：限流没有省下它该省的东西"

        body = cut.json()
        assert set(body) == {"success", "data", "error"}, "失败体的格数由 error_envelope 定，不特判"
        assert body["data"] is None
        assert set(body["error"]) == {"code", "message"}
        assert "retry_after_seconds" not in str(body)
        assert body["success"] is False
        # 拦下来既不发票也不留库里的行——它发生在服务层之前
        assert _sessions(harness) == []
        assert _audit_rows(harness) == []
    finally:
        harness.close()


def test_the_cut_attempt_is_logged_without_the_submitted_username(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """被拦的一发**必须留痕**，而留痕里不许出现提交进来的用户名。

    预期红位置：**先红在量具的缝上**——`api/auth.py` 今天压根没有 `logger`，
    所以 `monkeypatch.setattr` 当场 `AttributeError`（2026-12-22 RED 通实测）。这不是判据写歪：
    「模块里还没有可留痕的地方」就是「没有留痕」的结构形式，接线之后它会挪到
    `spy.names().count(...) == 1` 那一行。
    这一发挡的是两种相反的坏法：把 429 做成完全静默的（用户被锁一分钟而日志里查无此事，
    运维只能从「登录量掉了」反推——`CLAUDE.md` 规矩 10「降级不静默」的同族），
    以及为了让日志「有用」而把 `username` 写进去（那是**攻击者的用户名遍历表**，
    集中日志通常是全公司可读的；`services/auth/login.py` 的 `auth_login_denied` 正是为此
    只写 `user_id` 而不写提交串，本发照的是同一条纪律）。

    按**逐键集合**比而不是子串：`json.dumps` 会把中文转义、小整数 id 到处命中，
    子串判据在这类日志上既证不了泄漏也证不了没泄漏（本文件第一条判据踩过的那个坑）。
    """
    harness = _Harness(tmp_path, monkeypatch, rate_max_attempts=1)
    spy = _LogSpy()
    monkeypatch.setattr(auth_module, "logger", spy)
    try:
        assert harness.login(username="alice", password="wrong-password").status_code == 401
        cut = harness.login(username="alice", password="wrong-password")
        assert cut.status_code == 429, cut.text

        events = [row for row in spy.events if row[0] == "auth_login_rate_limited"]
        assert len(events) == 1, spy.names()
        fields = events[0][1]
        expected_fields = {"tenant", "retry_after_seconds", "attempts_in_window"}
        assert expected_fields <= set(fields), sorted(fields)
        assert fields["tenant"] == "acme"
        assert fields["retry_after_seconds"] > 0
        for value in fields.values():
            assert str(value) != "alice", "把提交进来的用户名写进了集中日志"
        # 正对照：额度内的第一发**不**产生这条日志，否则它读起来像「每次登录都留痕」
        assert spy.names().count("auth_login_rate_limited") == 1
    finally:
        harness.close()


def test_the_principal_key_folds_case_whitespace_and_accents_into_one_bucket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """三种写法必须落进**同一枚桶**，否则限流形同虚设。

    预期红位置：键若按提交串原样取，第三发的用户名是 `alice` 而前两发是
    `  alice  ` / `ÁLICE`，于是三枚各自成桶、第三发回 401 而不是 429——
    红在这一行的 `assert cut.status_code == 429`。

    为什么必须折叠，两条库侧事实（`rules/auth-roster.md`「用户名大小写折叠」那节）：
    `utf8mb4_0900_ai_ci` 既折叠大小写也折叠**重音**（ai = accent insensitive），
    所以真库上 `ÁLICE` 与 `alice` 命中的是同一行、`services/auth/login.py` 查到的是同一个人；
    而它是 **NO PAD**，尾部空格参与比较——`login.py` 里那句 `strip()` 因此是承重的，
    本发的 `  alice  ` 走的是同一条归一化而不是「顺手 strip」。
    进程内字典的键是**字节精确**的，不显式折一刀的结果就是「换种写法绕过限流」，
    且它在 SQLite 与 MySQL 上都全绿——只有这一发能看见。
    """
    harness = _Harness(tmp_path, monkeypatch, rate_max_attempts=2)
    try:
        _spy_verifier(monkeypatch)

        assert harness.login(username="  alice  ").status_code == 401
        assert harness.login(username="ÁLICE").status_code == 401
        cut = harness.login(username="alice")

        assert cut.status_code == 429, cut.text
        assert _code(cut) == "rate_limited"
        # 正对照：另一种写法没有另开一桶，所以它**不能**重新拿到额度
        assert harness.login(username="Alice").status_code == 429
    finally:
        harness.close()


def test_the_bucket_is_scoped_to_one_principal_and_one_tenant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """打满 `alice` 不许顺带拦住 `bob`，也不许拦住**另一个租户**里的 `alice`。

    预期红位置：今天没有 429，所以第一处红在 `assert cut.status_code == 429`；
    而这一发真正的分量在后两行——把键写成只用 `username`（漏掉租户）时，前两行照样绿，
    第三行会红在 `== 401` 上变成 `== 429`。**跨租户互相锁定**比限流缺失更糟：
    任何拿到一个用户名的人可以按一分钟的节奏把另一家公司的同名员工挡在门外，
    而本仓的租户边界是一枚整数 id，不是可选维度（规矩 14「幂等键一律带 tenant」同族）。
    """
    harness = _Harness(tmp_path, monkeypatch, rate_max_attempts=2)
    try:
        _spy_verifier(monkeypatch)
        with harness.factory() as session:
            other = f.make_tenant(session, "other")
            f.make_user(session, other, "alice", password_hash=_PASSWORD_HASH)
            session.commit()

        assert harness.login(username="alice").status_code == 401
        assert harness.login(username="alice").status_code == 401
        assert harness.login(username="alice").status_code == 429

        assert harness.login(username="bob").status_code == 401, "同租户里另一个人被一起拦下"
        assert harness.login(tenant="other", username="alice").status_code == 401, (
            "跨租户的同名用户被一起拦下：限流成了一枚不需要口令的跨租户拒绝服务"
        )
    finally:
        harness.close()


def test_the_limit_covers_only_the_login_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """被拦住的是**登录**，不是这个人已经握有的那一票。

    预期红位置：今天红在 `== 429` 那一行（现量 401，还没机制）。这一发挡的是
    「把限流做成全站中间件」那种顺手扩法——它会让一个被拦的用户同时读不到任何东西，
    症状从「登录慢一点」变成「界面整片 429」，而 `docs/api.md` 里 `rate_limited`
    那句承诺只指向登录。
    三样都要验：带票的 `whoami` 仍 200、`logout` 仍 200（撤票是**自救**动作，
    它被拦住等于被锁的人退不出去）、以及登录端点自己确实还在拦（否则这一发也满足
    「另外两面没被拦住」，判据就成了空转）。

    替身传 `ok=True`：这一发要的是「已经登进来的一张票」，而 `as_alice()` 断的是 200。
    于是三行 `== 200` 数的是**额度**而不是凭据——额度用尽后仍回 200 的那一发才是 429 的对照。
    """
    harness = _Harness(tmp_path, monkeypatch, rate_max_attempts=3)
    try:
        _spy_verifier(monkeypatch, ok=True)
        raw, csrf = harness.as_alice()  # 占掉 1 格
        assert harness.login().status_code == 200
        assert harness.login().status_code == 200
        assert harness.login().status_code == 429

        assert harness.whoami(raw).status_code == 200, "限流拦到了已登录的业务读端"
        assert harness.logout(raw, csrf).status_code == 200, "被拦的人连登出都做不到"
        assert harness.login().status_code == 429, "登录端点自己不再拦了：本发只剩反面无正面"
    finally:
        harness.close()


def test_a_shape_rejection_consumes_no_budget_and_pays_no_scrypt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """422 那一支**不占额度**：形状不对的请求不该能把真人锁在门外。

    预期红位置：若闸门排在 pydantic 之前（例如做成 HTTP 中间件），超限之后这一发的
    超长用户名会回 429 而不是 422，红在 `assert over.status_code == 422`；
    反过来若 422 也扣额度，最后一行会红在 429 上。**两个方向共用一发**，
    因为它们钉的是同一处次序：形状 → 限流 → scrypt → 凭据。

    现实形状：一个脚本化客户端把「猜错格式」也算进尝试次数，就能用一发空 body 把
    某个真人按一分钟按在地上——而它连口令都没填。省额度还有第二层理由：
    `test_the_shape_gate_runs_before_the_scrypt_gate` 已经钉过 422 不付 scrypt，
    这里补的是它的**记账**那一半，那一发只看 `seen == []` 看不见桶。
    """
    harness = _Harness(tmp_path, monkeypatch, rate_max_attempts=2)
    try:
        seen = _spy_verifier(monkeypatch)

        over = harness.client.post(
            _LOGIN, json={"tenant": "acme", "username": "u" * 65, "password": _PASSWORD}
        )
        assert over.status_code == 422, over.text
        assert _code(over) == "validation_failed"
        assert seen == [], "pydantic 拒掉的那一发还是跑了 scrypt"

        assert harness.login(username="alice").status_code == 401
        assert harness.login(username="alice").status_code == 401
        assert harness.login(username="alice").status_code == 429, "被 422 拒掉的请求扣了额度"
    finally:
        harness.close()


def test_the_window_expires_on_the_wall_clock_and_the_principal_gets_budget_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """窗到点之后额度**回来**，而不是变成一个越捶越长的锁。

    预期红位置：今天是 `== 429` 那一行先红（还没机制），落地后若把「被拒的一发也记账」，
    红话会挪到最后那行——这就是为什么这一行必须断 401 而不是断「非 429」：
    `sleep` 之后回 200 也满足后者，而它意味着我们把额度还给了一个正在捶的调用方之外的人。

    本文件唯一睡**真**时间的一发（窗 0.3s，睡 0.45s）。机制层的注入时钟已经在那一侧
    把「滑动而非固定」「被拒不延长窗」钉死了（`tests/test_core_rate_limit.py`），
    这里要证的恰好是**装配**那一步没把 `time.monotonic` 换成别的东西——
    替身层全绿而进程里那枚钟接错，是这族改动最省事的一种坏法。
    """
    harness = _Harness(tmp_path, monkeypatch, rate_window_seconds=0.3, rate_max_attempts=1)
    try:
        _spy_verifier(monkeypatch)

        assert harness.login(username="alice").status_code == 401
        assert harness.login(username="alice").status_code == 429

        time.sleep(0.45)
        after = harness.login(username="alice")
        assert after.status_code == 401, after.text
    finally:
        harness.close()


def test_a_second_process_starts_with_an_empty_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """状态是**进程内**的：换一个应用就是换一张桶表。

    预期红位置：前两行今天红（`== 429` 现量 401，还没机制），**最后一行在实现前后都绿**——
    后一半是**射程**用例而不是坏行为用例（写法同 `rules/web.md` 那族「射程而不是缺陷清单」）。
    别把「它现在也红」读成「它红在射程上」：RED 通里这两种红在摘要上逐字同形（规矩 24 那条同族），
    分得开它们的只有接线之后那一通。它钉的是「别把桶挂到
    `session_factory` 或 engine 上」：那会把一张进程内表伪装成跨进程状态，
    于是测试世界里的两个应用互相污染，而真多副本部署上它仍然各判各的。

    顺带把这条限制写在这里而不是只写在文档里：多副本部署上，n 枚副本就是 n 倍的额度，
    重启清空所有窗。兜那一族的是部署面（`docs/api.md` 与 `README.md` 那句「不得直接暴露公网」
    从「未验项」改成了「有一枚按 principal 的窗，但它不是边界」——见任务 5 的收口）。
    """
    first = _Harness(tmp_path, monkeypatch, rate_max_attempts=1, name="first")
    try:
        _spy_verifier(monkeypatch)
        assert first.login(username="alice").status_code == 401
        assert first.login(username="alice").status_code == 429
    finally:
        first.close()

    second = _Harness(tmp_path, monkeypatch, rate_max_attempts=1, name="second")
    try:
        _spy_verifier(monkeypatch)
        assert second.login(username="alice").status_code == 401, "桶表跨应用共用了"
    finally:
        second.close()


def test_the_limiter_is_mounted_as_process_state_from_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """把手挂在 `app.state` 上、阈值来自 `Settings`、且**不给注入位**。

    三件一起钉的理由与熔断器那一格同形（`main.py` 里 `app.state.breaker` 旁边那段）：
    测试世界要的就是「本进程这一张」，给它一枚注入缝等于换掉被验对象；而阈值那一路
    已经由三枚 `LOGIN_RATE_*` 通着，所以「接线正确」在替身级唯一可证的形式就是这一发。

    预期红位置：把手没挂 → 红在 `isinstance`；策略没读 `Settings` → 红在 `attempts == 7`；
    给 `create_app` 加了参数 → 红在最后那一行（那同时会红在
    `tests/test_api_wiring.py` 的参数名集合闸上，这里重复一次是因为**本模块**的读者
    不会先去看那份测试）。缺省的三枚数字在这里钉一次，因为它们是对外承诺的那一句
    （`docs/api.md` 身份章节写的就是这三个数）。
    """
    harness = _Harness(tmp_path, monkeypatch, rate_max_attempts=7, rate_window_seconds=11.0)
    try:
        mounted = harness.app.state.login_rate_limits
        assert isinstance(mounted, SlidingWindowLimiter)
        assert mounted.policy.max_attempts == 7
        assert mounted.policy.window_seconds == pytest.approx(11.0)
        # 冻结 dataclass 的等值即「三枚字段逐字相等」，所以这一行不是 `is`
        # （`rate_limit_policy_from_settings` 每次现造一枚，`is` 会永远假）
        assert mounted.policy == rate_limit_policy_from_settings(harness.settings)

        defaults = Settings(_env_file=None)
        assert defaults.login_rate_window_seconds == 60.0
        assert defaults.login_rate_max_attempts == 10
        assert defaults.login_rate_max_principals == 2048

        assert "login_rate_limits" not in inspect.signature(create_app).parameters
    finally:
        harness.close()


def test_the_limiter_lives_outside_the_upstream_failure_control_module() -> None:
    """机制住在 `core/`，**不认识** `llm/`，也不认识 `FailureKind.RATE_LIMITED`。

    这是任务 5 立项那句「别顶用」的结构化形式。`FailureKind.RATE_LIMITED` 与
    `RateLimitedError.code` 的 value **恰好是同一枚串** `"rate_limited"`（现量
    `kb/llm/policy.py` 与 `kb/core/errors.py`），而它们说的是相反的两件事：
    前者是**上游**限我们的流（退避、换档、熔断都归它），后者是**我们**限调用方的流。
    让这一族认识那一族的下场不是报错，是「把入站限流接到了出站失败治理上」——
    两半各自的分派表都会因此变得不可读（`CLAUDE.md` 规矩 6：失败控制只有一个入口）。

    预期红位置：今天 `core/rate_limit.py` 还不存在，红在 `inspect.getsource` 那一句的
    `AttributeError`/`TypeError` 之前——所以本发在 RED 档是**收集期就红**的那种，
    与前面那些「跑到断言才红」的发不同，别把它的红读成判据写歪了。
    正对照（`threading` 必须在场）挡住「把整段代码删光也满足 not in」那一族空转。
    """
    tree = ast.parse(inspect.getsource(rate_limit_module))
    modules = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    modules |= {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }

    assert not [name for name in modules if "llm" in name], sorted(modules)
    assert "threading" in modules or any("threading" in name for name in modules), sorted(modules)

    # 名字同串而语义相反：这一行钉的是「两枚值相等」这件事**已经发生**，
    # 所以谁把它们并成一族时必须先看见这一行。
    assert RateLimitedError.code == "rate_limited"
    assert RateLimitedError.http_status == 429
    assert RateLimitedError.is_permanent is False
