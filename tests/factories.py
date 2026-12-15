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
    Tenant,
    User,
)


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
