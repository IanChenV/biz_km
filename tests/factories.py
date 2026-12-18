"""测试用的最小可用行工厂。

只负责「造出一行合法数据」，不做断言；断言留在各测试文件里，
这样工厂可以被内容域与权限域共用，而不会出现两套口径。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from kb.db.models import (
    Chunk,
    Department,
    DepartmentClosure,
    Document,
    DocumentVersion,
    KnowledgeBase,
    Label,
    LabelAssignment,
    ModelProfileRecord,
    QaMessage,
    QaSession,
    Tenant,
    User,
)
from kb.db.models.enums import MessageRole


def make_tenant(session: Session, slug: str = "acme") -> Tenant:
    tenant = Tenant(name="Acme", slug=slug)
    session.add(tenant)
    session.flush()
    return tenant


def make_user(session: Session, tenant: Tenant, username: str, **kwargs: object) -> User:
    user = User(tenant_id=tenant.id, username=username, **kwargs)  # type: ignore[arg-type]
    session.add(user)
    session.flush()
    return user


def make_department(
    session: Session,
    tenant: Tenant,
    name: str,
    parent: Department | None = None,
) -> Department:
    """自建部门：名字 + 父子链，没有任何「外部 ID」列（`0006_im_layer_removed` 撤掉了）。

    第三个参数曾经叫 `external_id`，落 `department.external_dept_id`；那一列随三家 IM 整族作废，
    所以这里少了一个位置参数，46 处调用点各删掉一个实参——**同一租户内重名部门今天不报错**
    （`department` 只剩自增主键唯一），别把这读成「工厂漏传了键」。
    """
    dept = Department(
        tenant_id=tenant.id,
        name=name,
        parent_id=parent.id if parent else None,
        level=1 if parent is None else parent.level + 1,
    )
    session.add(dept)
    session.flush()
    return dept


def build_closure(session: Session, dept: Department, ancestors: list[Department]) -> None:
    """自反行 + 到每个祖先的行。闭包表由同步层维护，测试里手写保持同一形状。"""
    session.add(
        DepartmentClosure(
            tenant_id=dept.tenant_id, ancestor_id=dept.id, descendant_id=dept.id, depth=0
        )
    )
    for index, ancestor in enumerate(ancestors, start=1):
        session.add(
            DepartmentClosure(
                tenant_id=dept.tenant_id,
                ancestor_id=ancestor.id,
                descendant_id=dept.id,
                depth=index,
            )
        )


def make_label(
    session: Session, tenant: Tenant, slug: str = "finance", name: str = "财务专项"
) -> Label:
    label = Label(tenant_id=tenant.id, slug=slug, name=name)
    session.add(label)
    session.flush()
    return label


def assign_label(
    session: Session,
    tenant: Tenant,
    label: Label,
    *,
    user: User | None = None,
    department: Department | None = None,
) -> LabelAssignment:
    """二选一的归属；两个都传由 CHECK 拦住，测试里要造非法行就直接构造模型。"""
    assignment = LabelAssignment(
        tenant_id=tenant.id,
        label_id=label.id,
        user_id=user.id if user else None,
        department_id=department.id if department else None,
    )
    session.add(assignment)
    session.flush()
    return assignment


def make_profile(
    session: Session, profile_id: str = "balanced", **kwargs: object
) -> ModelProfileRecord:
    profile = ModelProfileRecord(  # type: ignore[call-arg]
        profile_id=profile_id,
        display_name="均衡",
        llm_model="qwen-plus",
        rerank_model="gte-rerank",
    )
    for key, value in kwargs.items():
        setattr(profile, key, value)
    session.add(profile)
    session.flush()
    return profile


def make_kb(session: Session, tenant: Tenant, slug: str = "hr", **kwargs: object) -> KnowledgeBase:
    kb = KnowledgeBase(tenant_id=tenant.id, name="人事制度", slug=slug, **kwargs)  # type: ignore[arg-type]
    session.add(kb)
    session.flush()
    return kb


def make_document(
    session: Session,
    tenant: Tenant,
    kb: KnowledgeBase,
    title: str = "报销制度",
    **kwargs: object,
) -> Document:
    document = Document(tenant_id=tenant.id, kb_id=kb.id, title=title, **kwargs)  # type: ignore[arg-type]
    session.add(document)
    session.flush()
    return document


def make_version(
    session: Session,
    tenant: Tenant,
    document: Document,
    version_no: int = 1,
    **kwargs: object,
) -> DocumentVersion:
    version = DocumentVersion(  # type: ignore[arg-type]
        tenant_id=tenant.id, document_id=document.id, version_no=version_no, **kwargs
    )
    session.add(version)
    session.flush()
    return version


#: 工厂默认的重切摘要。用 `f` * 64 而不是 `0` * 64，是为了与 `text_sha256` 的默认值**区分开**：
#: 两者相同会让「忘了传 digest、列落成空串」与「传了」在某些断言里长得一样。
FACTORY_CONFIG_DIGEST = "f" * 64


def make_chunk(
    session: Session,
    tenant: Tenant,
    version: DocumentVersion,
    ordinal: int = 0,
    text: str = "差旅报销需提供发票原件。",
    **kwargs: object,
) -> Chunk:
    chunk = Chunk(
        tenant_id=tenant.id,
        document_id=version.document_id,
        version_id=version.id,
        ordinal=ordinal,
        text=text,
        char_count=len(text),
        embedding_model="text-embedding-v3",
        text_sha256="0" * 64,
        # 两个新列给真值而不是让库里的默认兜住：`chunking_config_sha256` 的 `DEFAULT ''`
        # 是给迁移前的历史行准备的哨件，工厂造的行是「今天新写的」，让它带空串就等于
        # 用「未记录」的姿态混过所有断言
        chunking_config_sha256=FACTORY_CONFIG_DIGEST,
        node_indices=[ordinal],
        **kwargs,  # type: ignore[arg-type]
    )
    session.add(chunk)
    session.flush()
    return chunk


def make_qa_session(
    session: Session, tenant: Tenant, owner_id: int | None, **kwargs: object
) -> QaSession:
    """一行会话。第三个参数是**裸 id 而不是 `User` 对象**，这是承重的签名选择而不是省事：

    `qa_session.owner_id` 的外键是 `ondelete="SET NULL"`，而「归属行被抹平」恰是要造的前态
    （`services/qanswer/reads.py` 口径一：那一格与「会话不存在」在对外是同一句 404）。
    收 `User` 就逼调用点传一个真存在的人，那一格反而造不出来。传 `None` 同样合法。

    `channel` 不给 `ROBOT`：`SessionChannel.ROBOT` 随三家 IM 入口作废、今天零生产者，而它在
    枚举里的**位置**不许动（`db/models/enums.py` 那段口径——摘掉会把 `api` 的序号从 2 挪成 1，
    已入库的行读出来变成另一档）。所以「工厂默认落 web」是账面事实，不是漏做一个参数。
    `last_message_at` 留 `None`：写它的是 `records.py:touch_qa_session`，工厂替它写等于把
    「这条会话从没聊过」那一格变成造不出来的状态。
    """
    qa = QaSession(  # type: ignore[arg-type]
        tenant_id=tenant.id, owner_id=owner_id, **kwargs
    )
    session.add(qa)
    session.flush()
    return qa


def make_qa_message(
    session: Session,
    tenant: Tenant,
    qa: QaSession,
    ordinal: int = 0,
    role: str = MessageRole.USER.value,
    content: str = "差旅报销标准是什么？",
    **kwargs: object,
) -> QaMessage:
    """一行消息，默认形状是**用户问**（答案独有的列全留列默认）。

    这与 `api/qa_sessions.py` 那句「用户行也带全十四格，答案独有的那些取列默认」逐字同形——
    工厂默认与对外承诺一致，用例里就不需要为了「造一行用户消息」再抄一遍 null 清单。
    要造答案行就显式传 `role=MessageRole.ASSISTANT.value` 加那几个键。

    `role` 收 **value 串而不是枚举成员**：`test_db_ops.py` 里直构模型的那两处就是这么写的，
    不依赖 SQLAlchemy 对枚举成员的 `_valid_lookup` 兜第二种输入。`ordinal` 由调用点给，
    工厂**不自动递增**——`uq_qa_message_session_ordinal` 撞不撞正是要测的事。
    """
    message = QaMessage(  # type: ignore[arg-type]
        tenant_id=tenant.id,
        session_id=qa.id,
        ordinal=ordinal,
        role=role,
        content=content,
        **kwargs,
    )
    session.add(message)
    session.flush()
    return message
