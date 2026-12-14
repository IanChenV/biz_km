r"""`POST /v1/documents` 的**受理侧**：正常上传换了哪些字节、落了哪些行、回了什么账目。

本文件只管「收下来以后对不对」——成功形状、去重命中、mime 回显、`C:\fakepath\` 的落库形状。
拒收面（413 两道闸、422 形状、415、404/409、401、502 回滚）在
`test_api_documents_rejects.py`；夹具在 `documents_api_support.py`。分两族是因为它们的
**坏法不同**：受理侧错是「账目与实际不符」（静默），拒收侧错是「该挡的没挡住」（放大）。

`accept_upload` 的承诺（闸门全在写任何东西之前、去重短路、补偿不对称）由 `test_ingest_intake.py`
钉，这里不重复——重复一遍只会得到两套口径。本文件独有的风险是**接线与回显**：漏传
`declared_mime` 时服务层用例照旧全绿（它每次都显式传参），而「声明 pdf、内容是 markdown」
会被安静地收下；`data` 少一个字段在响应上看不出来，只有九条逐字的集合断言看得出。

**证明范围**（别读成服务端已验证）：SQLite 文件库 + 内存对象存储替身 +
`identity_source=trusted_headers`。真 MySQL 上的 1406/1264、真 RustFS 上的 SigV4 **不在**本文件
的射程内，未验清单见 `docs/progress/p6-round2.md`。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from documents_api_support import (
    EXPECTED_FIELDS,
    MD_BODY,
    MD_MIME,
    MD_NAME,
    OTHER_BODY,
    add_kb,
    build_world,
    upload,
)
from factories import make_document, make_kb, make_version
from kb.db.models.content import Document
from kb.db.models.enums import JobKind, JobStatus, VersionStatus
from kb.db.models.identity import Tenant
from kb.db.models.job import IngestJob
from storage_fakes import BUCKET

# --- 成功形状与落库 ---------------------------------------------------------------


def test_a_upload_returns_the_intake_ledger_and_lands_every_piece(tmp_path: Path) -> None:
    """一次正常上传：九个字段、`document` / `document_version` 各一行、**两条** job、对象落进桶。

    这是 P6 第二轮第一个**把作业排出去**的 HTTP 入口，所以断到 `ingest_job` 那几行为止：
    响应里的 `job_id` 必须真指向一条 pending 的 PARSE。否则端点只是把用户的字节换了个地方
    存起来，而「文档卡在 0 个作业」在响应上完全看不出来。

    job 是**两**条而不是一条：受理同事务还派发了一条 `ACL_RECOMPUTE`（首版主体集），
    回执只给内容链那一条（见 `docs/api.md` 受理面）。少这一条的代价不在受理侧——
    而是 EMBED 在烧第一颗 embedding 之前就要读 `document_acl`，空集 409，链子死在向量那一跳。
    键与 payload 的断言在 `tests/test_ingest_intake.py`，这里只数行数。
    """
    with build_world(tmp_path) as world:
        response = upload(world)

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["success"] is True
        data = body["data"]
        assert frozenset(data) == EXPECTED_FIELDS
        assert data["status"] == VersionStatus.PARSING.value
        assert data["version_no"] == 1
        assert data["deduped"] is False
        assert data["size_bytes"] == len(MD_BODY)
        assert data["file_sha256"] == hashlib.sha256(MD_BODY).hexdigest()
        assert data["mime_type"] == MD_MIME
        assert data["job_id"] is not None
        assert response.headers["x-request-id"]

        assert world.counts() == (1, 1, 2)
        assert list(world.storage.objects) == [
            (BUCKET, f"raw/{world.tenant_id}/{data['document_id']}/source")
        ]
        with world.factory() as session:
            job = session.get(IngestJob, int(data["job_id"]))
            assert job is not None
            assert (job.kind, job.status, job.tenant_id) == (
                JobKind.PARSE.value,
                JobStatus.PENDING.value,
                world.tenant_id,
            )


def test_the_response_echoes_the_probed_mime_not_the_claimed_one(tmp_path: Path) -> None:
    """`mime_type` 回的是**探测结论**：声明 octet-stream 的 markdown 落库是 `text/markdown`。

    存客户端原串等于再开一个「声明 pdf、内容像 txt」的存放处，而那个矛盾在探测层已经判过
    一次（`registry.py` 的 `FORMAT_MIMES` 注释）。这条与 `test_api_documents_rejects.py` 的
    两条 415 一起把「声明值只作证据」钉成两侧可观测：能给结论时以内容为准，与内容打架时拒收。
    """
    with build_world(tmp_path) as world:
        data = upload(world, mime="application/octet-stream").json()["data"]

        assert data["mime_type"] == MD_MIME
        with world.factory() as session:
            document = session.get(Document, int(data["document_id"]))
            assert document is not None
            assert document.mime_type == MD_MIME


def test_two_different_files_in_one_kb_are_two_documents(tmp_path: Path) -> None:
    """不同字节进同一个库 = 两篇新文档（各 1 版、各两条作业、各一个对象键）。

    受理层不做「同名就当成新版本」：版本推进是后台那条链的事，端点每次都是 `version_no=1`。
    这条顺带钉住 `store_raw` 的键按 document_id 走——若它按文件名走，第二次上传会把第一篇的
    原始对象盖掉，而两边响应都是 200。
    """
    with build_world(tmp_path) as world:
        first = upload(world).json()["data"]
        second = upload(world, body=OTHER_BODY).json()["data"]

        assert second["document_id"] != first["document_id"]
        assert second["version_no"] == 1
        assert world.counts() == (2, 2, 4)
        assert len(world.storage.objects) == 2
        assert len({first["file_sha256"], second["file_sha256"]}) == 2


def test_a_path_prefixed_file_name_lands_as_the_basename(tmp_path: Path) -> None:
    """`C:\\fakepath\\差旅制度.md` 落库是 basename，标题是去后缀的 stem。

    这一条要在 HTTP 层跑一次：`file.filename` 是**客户端给的串**，服务层用例给的名字已经干净。
    留原样回显会让后台的文档列表里出现一堆 `C:\\fakepath\\`。剥路径不是安全（对象键只由整数 id
    组成，文件名压根不进键），是展示正确性——所以这里断的是库里的列，而不是响应字段。
    """
    with build_world(tmp_path) as world:
        data = upload(world, name="C:\\fakepath\\差旅制度.md").json()["data"]

        with world.factory() as session:
            document = session.get(Document, int(data["document_id"]))
            assert document is not None
            assert document.file_name == MD_NAME
            assert document.title == "差旅制度"


# --- 去重 -------------------------------------------------------------------------


def test_the_same_bytes_twice_dedupes_without_any_new_job(tmp_path: Path) -> None:
    """第二次上传：200、`deduped=true`、坐标与 `job_id` 一起 null、对象只有一份、作业一条不加。

    成功码刻意新建与命中同形（都是 200）：调用方要分支的是「有没有新作业要等」，那个信息在
    `deduped` 与 `job_id` 里；把布尔事实编码进状态码，是让每个客户端都写一遍 200/201 分支。
    `put_object` 只发生一次是本用例的核心——多写一份对象在响应上完全看不出来，只有数桶才知道。

    作业数断的是**等式**（命中之后与首次受理之后逐表相同）而不是字面量：受理现在一次排两条
    （内容链 + 主体集），命中支必须两条一起静默。只数「还是 2 条」会把「重传补排了一条 ACL」
    放过去——那正是「没新内容却重刷一遍整篇文档的索引权限」的形状。
    """
    with build_world(tmp_path) as world:
        first = upload(world).json()["data"]
        after_first = world.counts()
        second = upload(world)

        assert second.status_code == 200, second.text
        data = second.json()["data"]
        assert data["deduped"] is True
        assert data["job_id"] is None
        assert (data["document_id"], data["version_id"]) == (None, None)
        assert world.storage.names().count("put_object") == 1
        assert world.counts() == after_first == (1, 1, 2)
        # 正对照：第一次上传确实回了坐标，否则上面那句 null 是在断一个从没被填满的字段
        assert first["document_id"] is not None


def test_a_duplicate_hit_carries_no_followable_id(tmp_path: Path) -> None:
    """命中响应里没有任何「拿去跟进」的库内 id——包括不藏在那四个字段名底下的那些。

    存在性预言机的形状不是「回不回 `document_id`」一句话，而是**整份回执**：只要有个整数从别的
    字段溜出去（换成 `version_no` 回真实版本号、把 id 塞进 `status` 当备注），调用方照样能拿
    重传探测库里的行数。所以这里断的是结构而不是子串——`file_sha256` 是十六进制串，里面**必然**
    能 grep 到十进制 id 的任意片段，按字符串断会把一条正确的实现判成红。
    九个键仍在场（键名不变，值变 null），客户端仍可按键名分支。
    """
    with build_world(tmp_path) as world:
        first = upload(world).json()["data"]

        data = upload(world).json()["data"]

        assert data["deduped"] is True
        assert {"document_id", "version_id", "version_no", "status", "job_id"} <= set(data)
        assert [data["document_id"], data["version_id"], data["version_no"]] == [None, None, None]
        assert data["status"] is None
        # 剩下两列是本请求自己的事实（调用方传的字节 + 我们探测出的格式），不是库里的秘密
        assert data["size_bytes"] == len(MD_BODY)
        assert data["mime_type"] == MD_MIME
        # 除 size_bytes 之外，整个 data 里不许有任何整数——那才是「可跟进的 id」的形状
        integers = [
            value
            for value in data.values()
            if isinstance(value, int) and not isinstance(value, bool)
        ]
        assert integers == [len(MD_BODY)]
        # 正对照：新建支真的给过 id，本条断的才是「撤掉了」而不是「从来没有」
        assert first["job_id"] is not None


def test_the_same_bytes_in_another_kb_are_not_a_duplicate(tmp_path: Path) -> None:
    """去重谓词带 `kb_id`：同字节进另一个知识库是**新文档**，不是命中。

    漏掉 kb 条件的下场是「B 库传了 A 库已有的文件，回执说已存在」，而 B 库里什么都没有——
    一次静默丢件，还顺带把别的库的文件存在性做成了可探测的。
    """
    with build_world(tmp_path) as world:
        other_kb_id = add_kb(world, "finance")

        first = upload(world).json()["data"]
        data = upload(world, kb_id=other_kb_id).json()["data"]

        assert data["deduped"] is False
        assert data["document_id"] != first["document_id"]
        assert world.counts() == (2, 2, 4)
        assert world.storage.names().count("put_object") == 2


def test_a_failed_version_still_counts_as_a_duplicate(tmp_path: Path) -> None:
    """FAILED 的那版仍然命中：重传同一份字节不再排作业，也不再落对象。

    命中判据**不看** `DocumentVersion.status`（`intake.py` 的口径：同样的字节重传一百次还是一百次
    失败，「让运维重跑」是后台 retry，不是这里再排一条 PARSE）。中性化之后响应也不再带那一列：
    判据读得到的东西，回执就藏不住——调用方看不出它卡在哪儿，进展要去后台读。这里断的两件事
    因此是「仍然命中」与「一列都不回」，缺一不可：只断前者会把「整支不查了」也放过去。
    """
    with build_world(tmp_path) as world:
        with world.factory() as session:
            tenant = session.get(Tenant, world.tenant_id)
            kb = make_kb(session, tenant, "settled")
            document = make_document(
                session,
                tenant,
                kb,
                file_sha256=hashlib.sha256(MD_BODY).hexdigest(),
                mime_type=MD_MIME,
                size_bytes=len(MD_BODY),
                file_name=MD_NAME,
            )
            make_version(session, tenant, document, status=VersionStatus.FAILED.value)
            kb_id = int(kb.id)
            session.commit()

        # 种子开在另一个库里，去重按 (tenant, kb) 判，所以这一发必须传到同一个库
        data = upload(world, kb_id=kb_id).json()["data"]

        assert data["deduped"] is True
        assert (data["document_id"], data["version_id"], data["status"]) == (None, None, None)
        assert world.storage.names() == [], "命中短路不该再落一份对象"
