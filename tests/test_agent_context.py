"""`ActorContext`：身份的唯一入口，以及它挡住的三件事。

三道闸各有独立的失效形状，所以不能合成一道：

- **两个 user_id 必须相等**——不等时「以谁为准」取决于工具先读哪个字段，两种读法都不报错，
  而一次看起来成功的查询用错了主体集（口径 1）。
- **主体集不能为空**——`refs` 为空只有一种成因（有人手搓了一个 view），放过它的下场是
  「这个人什么文档都看不到且每一步都不报错」，那与「权限确实收窄到零」在响应上不可区分。
- **`request_id` 有宽度闸**（R16）——来源是上游 trace 头，即外部可控字节；不挡则 SQLite 全绿、
  真库 INSERT 撞 1406，而报错发生在审计行上，排查的人会先查权限而不是先查一个 HTTP 头。

宽度这一条**同时反射 `AuditLog.request_id.type.length` 与 `QaMessage.request_id.type.length`**
（后者自 0009 起在场）：`REQUEST_ID_MAX_CHARS` 是按数值复制
的（这一层不把 ORM 类型带进运行时 import 图），复制就会漂。先例写在 `context.py` 的注释里——
`draft.py` 那句「对齐 content.py:267」早就指错了，而行宽反射不会因为别人插几行注释就骗人。
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from typing import Any

import pytest

from kb.db.models import AuditLog, IngestJob, QaMessage
from kb.services.agent.context import REQUEST_ID_MAX_CHARS, ActorContext
from kb.services.retrieval.principals import PrincipalView


class _Session:
    """只占位：本层从不碰它，`repr` 那条要的是它出现在字段清单里但不出现内容。"""


def _view(**overrides: Any) -> PrincipalView:
    values: dict[str, Any] = {
        "user_id": 7,
        "refs": ("user:7", "dept:12"),
        "dept_ids": (12,),
        "label_ids": (),
    }
    values.update(overrides)
    return PrincipalView(**values)


def _actor(**overrides: Any) -> ActorContext:
    values: dict[str, Any] = {
        "tenant_id": 1,
        "actor_user_id": 7,
        "principal_view": _view(),
        "request_id": "req-ctx",
        "session": _Session(),
    }
    values.update(overrides)
    return ActorContext(**values)


# ---------------------------------------------------------------- 1. 身份只有一个来源


def test_the_two_user_ids_must_be_the_same_number() -> None:
    """构造期就拒，且**不回显两处各自的值**。

    那条报错会进日志，而里面是两个用户 id——「身份有两个来源且不一致」这句话已经足够定位，
    带上 id 只是把一次配置错误顺手变成一次数据披露。正对照是同两个值相等时构造成功。
    """
    with pytest.raises(ValueError, match="身份有两个来源") as excinfo:
        _actor(principal_view=_view(user_id=8))

    assert "7" not in str(excinfo.value)
    assert "8" not in str(excinfo.value)
    assert _actor(principal_view=_view(user_id=7)).actor_user_id == 7


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("tenant_id", 0),
        ("tenant_id", -3),
        ("tenant_id", True),
        ("tenant_id", None),
        ("actor_user_id", 0),
        ("actor_user_id", -1),
        ("actor_user_id", True),
        ("actor_user_id", "7"),
    ],
)
def test_ids_are_positive_integers_not_just_truthy(field: str, bad: object) -> None:
    """`tenant_id=0` 走到工具里得到的是「什么都没查到」，而装配点的 bug 要到答案里才看得出来。

    与 `principals_for_user` 同一口径：**在任何查询之前**拒，好让报错说「这个身份不合法」
    而不是「查不到」。`True` 与 `"7"` 各挡一种放宽：bool 是 int 子类（放过去等于一个租户
    叫 1），字符串数字过不了 FK 但过得了 `if not value`。
    """
    with pytest.raises(ValueError, match="须为正整数"):
        _actor(**{field: bad})  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "view",
    [
        _view(refs=()),
        _view(refs=[]),
        object(),
        _view(refs=None),
    ],
    ids=["空元组", "空列表", "手搓对象", "缺 refs"],
)
def test_the_principal_view_has_to_look_like_the_real_thing(view: object) -> None:
    """鸭子判而不是 `isinstance`：本层不想把检索层拖进运行时 import 图（定案 8）。

    四个取值分开看：`refs=()` 与 `refs=[]` 是「合法类型但空集合」——`_compose_refs` 恒含
    `user:{id}` 与公开主体，所以为空只可能是手搓，放过就是「零召回且每步都不报错」。
    `object()` 与 `refs=None` 是「压根不是那份产出」，要挡在构造期而不是等到某个工具读 `.refs`
    时抛 `AttributeError`——那时报错指向工具，而错在装配点。
    """
    with pytest.raises(ValueError):
        _actor(principal_view=view)  # type: ignore[arg-type]


# ---------------------------------------------------------------- 2. request_id 的宽度（R16）


def test_an_over_long_request_id_is_refused_without_echoing_it() -> None:
    """65 个字符装不进 `audit_log.request_id`，而报错里**不能出现那串内容**。

    `request_id` 来自上游 trace 头，是一个外部可控字节串——它可能是别人塞进来的正文、密钥片段
    或一段注入文本。回显它的下场是这些字节从 HTTP 头一路进日志。断的是「整条报错里没有那个
    marker」，而不是「报错短」——短可以靠截断做到，而截断同样在往外送内容。
    """
    marker = "Z" * (REQUEST_ID_MAX_CHARS + 1)

    with pytest.raises(ValueError, match=str(REQUEST_ID_MAX_CHARS)) as excinfo:
        _actor(request_id=marker)

    assert marker not in str(excinfo.value)
    assert "ZZZZ" not in str(excinfo.value)


def test_the_bound_itself_still_boots() -> None:
    """正对照：恰好 `REQUEST_ID_MAX_CHARS` 个字符过闸。

    没有这一条，「把 `>` 写成 `>=`」与「把常量写小一位」都是绿的——而后者会让一批合法的
    32 位 trace id 照常工作、64 位的被拒，那正是最难归因的一类线上故障。
    """
    assert _actor(request_id="a" * REQUEST_ID_MAX_CHARS).request_id == "a" * REQUEST_ID_MAX_CHARS


@pytest.mark.parametrize("blank", ["", "   ", None, 7])
def test_a_blank_request_id_breaks_the_audit_thread(blank: object) -> None:
    """空的 `request_id` 让「一次问答的若干工具行」再也串不起来——那是这张表唯一的关联键。

    `None` 与 `7` 单独钉：`audit_log.request_id` 是 `String(64) NULL`，所以「没传」在库里
    是**合法**的，构造期不挡就会有一批 NULL 行的审计静默躺在表里，直到有人按请求查轨迹才发现。
    空白那条要紧：一个 `"   "` 过得了 `if not request_id`。
    """
    with pytest.raises(ValueError, match="request_id 不能为空"):
        _actor(request_id=blank)  # type: ignore[arg-type]


def test_the_local_constant_matches_the_column_width() -> None:
    """反射列宽而不是留行号注释：常量与 `String(64)` 是两份真值，而注释不是判据。

    这一条红的含义是「有人改了 `audit_log` 的列宽而没改这一层」——两种方向都坏：列变宽则本层
    白拒合法请求，列变窄则本层放行、真库 INSERT 撞 1406。顺带钉 `target_id` 同宽（
    `reflow.trace_name` 的 64 就是照它写的，那一列**不需要**再加闸）。

    0009 起 `qa_message.request_id` 是**第三枚按数值复制的同一宽度**（`db/models/**` 不 import
    `kb.services`，所以复制三次而不是引一次），它因此一并进这条反射：那一列的 `NULL` 有真语义
    （迁移前的历史行，`services/qanswer/traces.py` 口径 7），而宽度对不上时坏法是先炸在
    问答落库那一跳上——不在本层，也不在归因读端。

    0010 加**第四枚**（`ingest_job.request_id`，`db/models/job.py:REQUEST_ID_MAX_LENGTH`）。这一枚
    的坏法方向与前两枚都不同：`enqueue` 只 `flush`，所以列宽比常量窄时 1406 是在**上传那次请求的
    事务里**浮出来的（`accept_upload` 已经写过 `document` / `document_version`），用户侧看到的是一
    次失败的上传而不是「作业表那一列不对」——离因最远的那扇门先响，因此它必须和常量同批钉。
    """
    assert AuditLog.__table__.c.request_id.type.length == REQUEST_ID_MAX_CHARS
    assert AuditLog.__table__.c.target_id.type.length == REQUEST_ID_MAX_CHARS
    assert QaMessage.__table__.c.request_id.type.length == REQUEST_ID_MAX_CHARS
    assert IngestJob.__table__.c.request_id.type.length == REQUEST_ID_MAX_CHARS


# ---------------------------------------------------------------- 3. 值对象的形状


def test_the_context_is_frozen_and_slots() -> None:
    """frozen 不是好看：这张对象被若干工具与图节点共享引用。

    任何一处就地改它都会让「同一轮问答里前后两次看到的身份不一样」成为可能，而那正好是
    权限 bug 的形状。`slots` 则是「拼错字段名要报错而不是静默长出一个新属性」——后者在
    `getattr(view, "user_id", None)` 这类判据旁边尤其危险：多出来的那个属性永远读不到值，
    于是读的人以为「这人没有部门」。
    """
    actor = _actor()

    with pytest.raises(FrozenInstanceError):
        actor.tenant_id = 2  # type: ignore[misc]
    assert not hasattr(actor, "__dict__")

    # 拼错字段名**不会**长出一个新属性——那正是 slots 买来的东西，也是这条断言的全部意义。
    # 报错形状这里实测是 TypeError 而不是 AttributeError：CPython 的 `slots=True` 重建类，而
    # frozen 生成的 `__setattr__` 闭包捕获的是重建前那个类，于是 `type(self) is cls` 为假，
    # 落到 `super(cls, self).__setattr__(...)` 上报「obj is not an instance or subtype of type」。
    # 两种都响，所以判据写成元组：把它收窄成只认 AttributeError 等于依赖一个实现细节。
    with pytest.raises((TypeError, AttributeError)):
        actor.tenant_if = 2  # type: ignore[attr-defined]
    assert not hasattr(actor, "tenant_if")


def test_repr_drops_the_view_and_the_session_entirely() -> None:
    """`repr=False` 是**整字段排除**，不是「换成一个安全的名字」——这一点要钉住判据本身。

    `principal_view` 带的是这个人的部门与标签 id 清单，`session` 的 repr 带连接串（含口令），
    两者都可能在一条日志或一段异常文本里被打印出来。断言分两半：泄漏面（三个 marker 都缺席）
    与可用面（三个业务字段的值在场）——只断前者会放过「有人把整个 `__repr__` 重写成一个空壳」，
    那时排查一次身份问题只能靠重新跑一遍。
    """

    class _Leaky:
        def __repr__(self) -> str:
            return "mysql+pymysql://kb_rw:secret@10.0.0.4:3306/km"

    actor = _actor(principal_view=_view(user_id=7, refs=("user:7", "dept:99")), session=_Leaky())
    rendered = repr(actor)

    for marker in ("secret", "10.0.0.4", "dept:99", "principal_view", "session"):
        assert marker not in rendered
    assert "tenant_id=1" in rendered
    assert "actor_user_id=7" in rendered
    assert "req-ctx" in rendered
