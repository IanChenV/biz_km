r"""`POST /v1/documents` 的**拒收面**：该挡的挡住，且挡的时候说清是谁的错。

受理侧（成功形状、去重、格式判定）在 `test_api_documents.py`，夹具在
`documents_api_support.py`。本文件的判据是三条，全都只在 HTTP 层才证得到：

1. **客户端能造成的形状一律不到 500**。重复的 `file` 部分、没有 `filename` 的部分、谎报的
   `Content-Length`、`kb_id=0`、超出 BIGINT 的 `kb_id`。500 是「我方 bug」的形状（规矩 21），
   而它们的共同点是**都在库外**，客户端随时能发出来。
2. **两道大小闸互相顶替不了**。同码同文案来源（`deps.py` 调 `require_within_upload_cap`），
   所以只有预检那一道的拒在响应里可分辨（「请求声明的大小」是它独有的）；有界读在 HTTP 面上
   没有指纹——`test_the_endpoint_wires_both_gates_on_one_cap` 因此直接看调用，不看响应。
3. **提交点仍然唯一**。`accept_upload` 只 flush 不 commit，所以每条负断言都是「另开一个 Session
   数行」：在同一条事务里读自己未提交的写入等于什么都没断。502 那条尤其要紧——文档行在写对象
   之前已经 flush，回滚不干净就留下设计里点名不可恢复的形状。

**证明范围**（别读成服务端已验证）：SQLite 文件库 + 内存对象存储替身 +
`identity_source=trusted_headers`。真 MySQL 上「越界 `kb_id` 到底是服务端报错还是无匹配」未验
（SQLite 侧已实测是驱动层 `OverflowError`，见
`test_an_out_of_range_kb_id_is_rejected_before_the_driver`）；网关有没有配自己的字节界属部署
事实。逐条见 `docs/progress/p6-round2.md`。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from documents_api_support import (
    BETWEEN_THE_GATES,
    MD_BODY,
    MD_MIME,
    MD_NAME,
    OTHER_BODY,
    OVER_THE_PRECHECK,
    UPLOAD_CAP,
    PutBrokenStorage,
    auth,
    build_world,
    upload,
)
from kb.api import documents

# --- 身份接缝先于受理 ---------------------------------------------------------------


def test_the_endpoint_is_closed_when_the_identity_seam_is_off(tmp_path: Path) -> None:
    """`IDENTITY_SOURCE=disabled`（默认值）下带全套头也 401，且**一个字节都没被受理**。

    写端点的 401 比读端点更要紧：断的是「没落任何东西」，不只是「拿不到 200」。身份接缝本身
    （缺头、非数字、跨租用户）由 `test_api_identity.py` 钉，这里不重复。
    """
    with build_world(tmp_path, settings_kwargs={"identity_source": "disabled"}) as world:
        response = upload(world)

        assert response.status_code == 401, response.text
        assert response.json()["error"]["code"] == "unauthorized"
        assert world.storage.names() == []
        assert world.counts() == (0, 0, 0)


# --- 知识库侧的失败：404 与 409 ----------------------------------------------------


def test_a_missing_kb_and_another_tenants_kb_are_word_for_word_identical(
    tmp_path: Path,
) -> None:
    """「查无此库」与「别的租户的库」**逐字同句**，否则 kb id 可被枚举。

    带同用例内的正对照（本租真存在的库 → 200）：否则「同句」可能同句在两条压根没跑进受理的
    形状上（比如端点因为别的原因提前 404）。
    """
    with build_world(tmp_path) as world:
        missing = upload(world, kb_id=999_999)
        cross = upload(world, kb_id=world.other_kb_id)

        assert (missing.status_code, cross.status_code) == (404, 404)
        assert missing.json()["error"] == cross.json()["error"]
        assert missing.json()["error"]["code"] == "not_found"
        assert upload(world).status_code == 200, "正对照：本租的库确实收"


def test_an_archived_kb_is_409_not_404(tmp_path: Path) -> None:
    """已归档是「在，但此刻不收」（409 `state_conflict`），与「查无此库」是两个动作。

    合成一个码会让人去翻不存在的数据：`state_conflict` 的处置是管理员改档，
    `not_found` 的处置是调用方改 id。
    """
    with build_world(tmp_path, kb_status="archived") as world:
        response = upload(world)

        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "state_conflict"
        assert world.counts() == (0, 0, 0)


def test_an_unrecognized_kb_status_is_409_and_not_a_500(tmp_path: Path) -> None:
    """库里 `knowledge_base.status` 落在枚举成员外时，端点必须 409 而不是 500。

    这条走的是 CLAUDE.md 第 11 条那道炸点：`enum_column` 在**行加载期**抛裸 `LookupError`，
    而 `core/errors.py` 只映射 `AppError` ⇒ 用户侧一个查不到原因的 500。受理层因此对 status 走
    `cast(..., String())` 窄读；只有从 HTTP 进来才证得到「端点没有顺手 `session.get(KnowledgeBase)`
    把窄读换掉」——那种改法在服务层用例里看不见（它压根不经过端点）。
    """
    with build_world(tmp_path) as world:
        with world.factory() as session:
            session.execute(text("UPDATE knowledge_base SET status = :v"), {"v": "bogus"})
            session.commit()

        response = upload(world)

        assert response.status_code == 409, response.text
        error = response.json()["error"]
        assert error["code"] == "state_conflict"
        assert "bogus" in error["message"], "拒收要说出是哪一行的哪个值顶住了"
        assert world.counts() == (0, 0, 0)


# --- 两道上限闸 -------------------------------------------------------------------


def test_the_declared_length_precheck_rejects_before_anything_lands(tmp_path: Path) -> None:
    """第一道闸：声明值越线 ⇒ 413，文案说的是**声明的大小**，且零对象零行。

    断文案而不是只断 413：两道闸同一个码，只有文案能说明是哪一道挡的。删掉预检，这条会转成
    另一道闸的文案从而变红——这就是「两道闸互相顶替不了」的可观测形式。
    """
    with build_world(tmp_path) as world:
        response = upload(world, body=b"x" * OVER_THE_PRECHECK)

        assert response.status_code == 413, response.text
        error = response.json()["error"]
        assert error["code"] == "payload_too_large"
        assert "请求声明的大小" in error["message"]
        assert world.storage.names() == [], "预检之后不该有对象写入"
        assert world.counts() == (0, 0, 0)


def test_the_bounded_read_rejects_a_understated_declaration(tmp_path: Path) -> None:
    """第二道闸：真读的字节越线 ⇒ 413，文案说的是**文件大小**。

    体取 200KiB：在 `cap` 与 `cap + 1MiB` 之间，所以预检放过（它只挡声明值明显过界的），
    断在半路的是 `read_capped_body`。

    本条钉的是「实读字节越线 ⇒ 413 且零行」，**不**钉「哪一道闸挡的」——后者是上一条的职责。
    变异复验（2026-12-12）：删掉预检 → 上一条红、本条绿（互为正反面，符合设计）；把有界读换成
    整读 → **两条都绿**，因为有界读的文案与码取自受理层，整读同样会在库里被拒。那种接线丢失
    由 `test_the_endpoint_wires_both_gates_on_one_cap` 守，别把两件事记在同一条用例头上。
    """
    with build_world(tmp_path) as world:
        response = upload(world, body=b"x" * BETWEEN_THE_GATES)

        assert response.status_code == 413, response.text
        error = response.json()["error"]
        assert error["code"] == "payload_too_large"
        assert "文件超过上传上限" in error["message"]
        assert world.counts() == (0, 0, 0)


def test_a_lying_content_length_still_hits_the_memory_cap(tmp_path: Path) -> None:
    """谎报 `Content-Length: 10` 递 200KiB 体：仍然 413，不是 500、不是放过。

    声明值不参与任何预算（不预分配、不当预期长度），权威判据只有我方实读的字节数。手写
    boundary 与部件是为了能同时控制「头里的声明」和「真发出去的字节」——httpx 会按 content
    自动填 Content-Length，`files=` 那条路覆盖不掉（实测：不显式给头时声明是诚实的 5076）。

    这条只断**结果正确**。「预检挡不住体先落盘」是框架行为，实测与出处写在
    `api/deps.py` 的表下面，不在此重复；替身级也测不到网关有没有配自己的界。
    """
    with build_world(tmp_path) as world:
        boundary = "kblie"
        framing = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="kb_id"\r\n\r\n'
            f"{world.kb_id}\r\n"
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{MD_NAME}"\r\n'
            f"Content-Type: {MD_MIME}\r\n\r\n"
        ).encode()
        body = framing + b"x" * BETWEEN_THE_GATES + f"\r\n--{boundary}--\r\n".encode()

        response = world.client.post(
            "/v1/documents",
            headers={
                **auth(world.tenant_id, world.user_id),
                "content-type": f"multipart/form-data; boundary={boundary}",
                "content-length": "10",
            },
            content=body,
        )

        assert response.status_code == 413, response.text
        error = response.json()["error"]
        assert error["code"] == "payload_too_large"
        assert "文件超过上传上限" in error["message"], "谎报的头没让声明值重新成为判据"
        assert world.counts() == (0, 0, 0)


def test_a_file_exactly_at_the_cap_is_accepted(tmp_path: Path) -> None:
    """**恰好等于上限**的文件必须收：这是框架余量存在的唯一理由。

    没有 `MULTIPART_FRAMING_ALLOWANCE_BYTES`，预检会因为边界行与 `Content-Disposition` 也算进
    `Content-Length` 而把一份合法到不能再合法的文件 413 掉——最容易误伤、也最难归因的一种拒。
    """
    with build_world(tmp_path) as world:
        response = upload(world, body=b"a" * UPLOAD_CAP)

        assert response.status_code == 200, response.text
        assert response.json()["data"]["size_bytes"] == UPLOAD_CAP


def test_the_endpoint_wires_both_gates_on_one_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """接线：两道闸各跑一次、次序便宜在前、拿到的是同一个 cap。

    这条不是上面几条的冗余，是**唯一能看见有界读的那一条**。变异复验（2026-12-12）把端点里的
    `read_capped_body(file.file, max_bytes=cap)` 换成 `file.file.read()`，本文件所有 413 用例
    **全绿**：有界读的文案与错误码本就取自受理层（`deps.py` 那句 `require_within_upload_cap`），
    所以换成整读之后响应逐字不变，变的只是「整份进内存」这件事——它在 HTTP 面上不可观测。
    字节上界本身由 `test_api_deps.py::test_the_cap_stops_reading_at_the_line` 守（替身级机制
    断言），那条与本条合起来才是「机制 + 接线」两层。

    断 cap 同源同理：`_upload_cap` 读一次递给两道闸与 `accept_upload`，写成两个来源就会漂移成
    「上传上限」与「解析上限」两种说法（两个配置项，`documents.py` 头注释那条），而漂移在响应上
    同样看不出来。
    """
    seen: list[tuple[str, int]] = []
    real_precheck = documents.reject_oversized_request
    real_read = documents.read_capped_body

    def spy_precheck(headers: Any, *, max_bytes: int) -> int | None:
        seen.append(("precheck", max_bytes))
        return real_precheck(headers, max_bytes=max_bytes)

    def spy_read(source: Any, *, max_bytes: int) -> bytes:
        seen.append(("read", max_bytes))
        return real_read(source, max_bytes=max_bytes)

    monkeypatch.setattr(documents, "reject_oversized_request", spy_precheck)
    monkeypatch.setattr(documents, "read_capped_body", spy_read)

    with build_world(tmp_path) as world:
        assert upload(world).status_code == 200, "替身包真函数后仍须真跑通"
        assert [gate for gate, _ in seen] == ["precheck", "read"]
        assert {cap for _, cap in seen} == {UPLOAD_CAP}


# --- 格式与正文（探测给不出结论时拒） ------------------------------------------------


def test_unrecognizable_bytes_are_415(tmp_path: Path) -> None:
    """三条证据（扩展名、magic、声明的 mime）都给不出格式 ⇒ 415，且不留行。"""
    with build_world(tmp_path) as world:
        response = upload(world, body=b"\x00\x01\x02binary\x00junk", name="blob.bin", mime=None)

        assert response.status_code == 415, response.text
        assert response.json()["error"]["code"] == "unsupported_format"
        assert world.counts() == (0, 0, 0)


def test_a_declared_mime_that_fights_the_content_is_415(tmp_path: Path) -> None:
    """声明 `application/pdf` 而内容是 markdown ⇒ 415。

    这条在 HTTP 层才成立：它证的是「端点确实把 `UploadFile.content_type` 递下去了」。漏传
    `declared_mime` 时探测只看扩展名与 magic，会安静地收下这个谎报；而服务层用例每次都显式
    传参，证不到接线。文案要带「声明的 mime」——只说「不支持这种格式」会让人去换扩展名，
    而这里该改的是客户端给的 Content-Type。
    """
    with build_world(tmp_path) as world:
        response = upload(world, mime="application/pdf")

        assert response.status_code == 415, response.text
        error = response.json()["error"]
        assert error["code"] == "unsupported_format"
        assert "声明的 mime" in error["message"]
        assert world.counts() == (0, 0, 0)


def test_a_zero_byte_upload_is_422_not_413(tmp_path: Path) -> None:
    """空文件是 422 `empty_parse_result`（没有正文），不是 413（太大）——处置相反。

    也不许是 409：走到 `raw_store` 意味着两侧坐标已经建起来，而这里两侧还没建。零字节体是
    真实下场（拖一个空文件进来），不是理论形状。
    """
    with build_world(tmp_path) as world:
        response = upload(world, body=b"")

        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "empty_parse_result"
        assert world.storage.names() == []
        assert world.counts() == (0, 0, 0)


# --- 请求形状（客户端能犯的错一律不到 500） ----------------------------------------


@pytest.mark.parametrize(
    "kb_id",
    [
        pytest.param(None, id="absent"),
        pytest.param("abc", id="non-numeric"),
        pytest.param("0", id="zero"),
        pytest.param("-3", id="negative"),
        pytest.param("", id="empty-string"),
    ],
)
def test_a_bad_kb_id_is_422_before_any_query_lands(tmp_path: Path, kb_id: str | None) -> None:
    """`kb_id` 的形状判据在 pydantic 那一层，不在受理层。

    漏掉 `Form(gt=0)` 的话，`kb_id=0` 会一路走到 `require_positive_id` 抛裸 `ValueError`
    ⇒ 生产侧 500「服务内部错误」，把一次客户端笔误记成我方故障（与 `api/identity.py` 把形状闸
    排在查询之前同一课）。空串更要紧：FastAPI 对**有默认值**的 Form 字段把空串读成「未提供」，
    于是 `kb_id=""` 会静默拿默认值（实测 200 / `kb_id=0`）——这里没有默认值，所以它是 422。
    """
    with build_world(tmp_path) as world:
        data = {} if kb_id is None else {"kb_id": kb_id}
        response = world.client.post(
            "/v1/documents",
            headers=auth(world.tenant_id, world.user_id),
            files={"file": (MD_NAME, MD_BODY, MD_MIME)},
            data=data,
        )

        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "validation_failed"
        assert "problems" in response.json()["meta"]
        assert world.counts() == (0, 0, 0)


def test_an_out_of_range_kb_id_is_rejected_before_the_driver(tmp_path: Path) -> None:
    """`kb_id` 超出 BIGINT：下场是 422，既不是 404 也不是 500。

    本条的期望值是被**实测**改写的。先前的判断是「越界 id 只进 WHERE 等值比较、从不进写入，
    所以无匹配即 404，不必复制上界」——听起来自洽，但它是错的：值到不了 WHERE。2026-12-12
    本机替身跑，SQLite 在绑定参数那一步就抛 `OverflowError: Python int too large to convert
    to SQLite INTEGER`（从 `cursor.execute` 抛出），而 `core/errors.py` 只映射 `AppError`
    ⇒ 用户侧一个查不到原因的 500。所以 `Form(le=BIGINT_SIGNED_MAX)` 必须挡在 pydantic。

    这不牺牲任何合法输入：雪花 id 之类的大整数落在 2^63 以内，与列宽同界。真 MySQL 那半边
    未验（本机没有可达实例，按 pymysql 的拼串形态推测是服务端越界报错或无匹配），
    未验项写在 `docs/progress/p6-round2.md`——但无论哪一种都不该是 500，替身级先钉住这一点。
    """
    with build_world(tmp_path) as world:
        response = upload(world, kb_id=2**70)

        assert response.status_code == 422, response.text
        body = response.json()
        assert body["error"]["code"] == "validation_failed"
        assert "problems" in body["meta"]
        assert world.counts() == (0, 0, 0)


def test_two_file_parts_are_refused_by_the_route_form_limits(tmp_path: Path) -> None:
    """两个 `file` 部分 ⇒ 400，且**仍在统一信封里**。

    不设 `max_files` 时 starlette 的默认是 1000 个文件、1000 个字段——本端点只吃一个文档，
    其余都是白占临时文件的面积。这道形状闸与两道大小闸不重叠：大小闸管的是单个文件多大，
    管不到「一千个小文件各建一个临时文件」。落 400 而不是 422 是 starlette 的下场
    （`MultiPartException` → `HTTPException` → 我们的 `http_error`），写进 `docs/api.md`
    的失败表而不是抹平成 422。
    """
    with build_world(tmp_path) as world:
        response = world.client.post(
            "/v1/documents",
            headers=auth(world.tenant_id, world.user_id),
            files=[
                ("file", (MD_NAME, MD_BODY, MD_MIME)),
                ("file", ("考勤规则.md", OTHER_BODY, MD_MIME)),
            ],
            data={"kb_id": str(world.kb_id)},
        )

        assert response.status_code == 400, response.text
        assert response.json()["success"] is False
        assert response.json()["error"]["code"] == "http_error"
        assert world.counts() == (0, 0, 0)


def test_extra_or_oversized_text_fields_are_refused_by_the_shape_gate(tmp_path: Path) -> None:
    """字段侧的两条形状闸：**个数**超 2、单个**字节**超 4KiB，各落一发 400 且仍在信封里。

    变异复验（2026-12-12）把 `MAX_FORM_FIELDS` 从 2 调到 1000，本文件**全绿**——那时这两个常数
    只是注释里的决心，没有任何用例钉着。补这一条把它们接上电：形状闸与大小闸不重叠（上面那条
    管「一千个小文件各建一个临时文件」，两道大小闸管不到它）。

    两条断言刻意同形：都 400 `http_error`。区别在**为什么**——一个是字段太多，一个是字段太大，
    而在响应上它们本来就无法分辨，所以不必假装能。文件部件不受 4KiB 约束（`formparsers.py`
    只在 `part.file is None` 时比它），那条由 `test_a_file_exactly_at_the_cap_is_accepted` 顺带
    钉住：一份 64KiB 的**文件**走到的是大小闸而不是形状闸。
    """
    with build_world(tmp_path) as world:
        too_many = {"kb_id": str(world.kb_id)}
        too_many.update({f"junk_{n}": "x" for n in range(4)})
        over_count = world.client.post(
            "/v1/documents",
            headers=auth(world.tenant_id, world.user_id),
            files={"file": (MD_NAME, MD_BODY, MD_MIME)},
            data=too_many,
        )
        over_size = world.client.post(
            "/v1/documents",
            headers=auth(world.tenant_id, world.user_id),
            files={"file": (MD_NAME, MD_BODY, MD_MIME)},
            data={
                "kb_id": str(world.kb_id),
                "note": "y" * (documents.MAX_FORM_FIELD_BYTES + 1),
            },
        )

        for response in (over_count, over_size):
            assert response.status_code == 400, response.text
            assert response.json()["error"]["code"] == "http_error"
        assert world.counts() == (0, 0, 0)


def test_a_part_without_a_filename_is_422_not_a_none_handed_downstream(tmp_path: Path) -> None:
    """没有 `filename=` 的部件不会被当成文件，下场是 422。

    starlette 按「有 filename」判定文件部分；没有它，那一段进的是**字符串字段**，于是
    pydantic 在校验期就拒（`Expected UploadFile, received: str`）。这条钉的是「`file_name=None`
    进不到 `accept_upload`」——`_require_display_name` 对非字符串抛裸 `ValueError`（→ 500），
    而这明明是客户端能造成的形状。
    """
    with build_world(tmp_path) as world:
        response = world.client.post(
            "/v1/documents",
            headers=auth(world.tenant_id, world.user_id),
            files={"file": (None, MD_BODY)},
            data={"kb_id": str(world.kb_id)},
        )

        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "validation_failed"
        assert world.counts() == (0, 0, 0)


def test_a_non_multipart_body_is_422(tmp_path: Path) -> None:
    """JSON 体打这个端点：422，不是「读到一个空 body 然后在 413/422 之间随机落」。"""
    with build_world(tmp_path) as world:
        response = world.client.post(
            "/v1/documents",
            headers=auth(world.tenant_id, world.user_id),
            json={"kb_id": world.kb_id},
        )

        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "validation_failed"


# --- 提交点：失败的一侧不许留半行 ---------------------------------------------------


def test_a_storage_failure_rolls_the_whole_request_back(tmp_path: Path) -> None:
    """存储写不进去（桶不存在那一族）⇒ 502 `upstream_error`，且三张表都干净。

    这是「普通请求的提交点是 `get_session`」在本轮的兑现时刻：`accept_upload` 在写对象之前
    已经 flush 了 `document` 行（对象键里要用 document_id），异常逃出端点后由 `get_session`
    回滚。留下「有文档行、没对象」正是设计点名不可恢复的那一侧（PARSE 回读 409，文档永远停在
    FAILED），所以这条不是「顺便没写脏数据」，它就是本用例存在的理由。
    """
    with build_world(tmp_path, storage=PutBrokenStorage()) as world:
        response = upload(world)

        assert response.status_code == 502, response.text
        assert response.json()["error"]["code"] == "upstream_error"
        assert world.counts() == (0, 0, 0)
