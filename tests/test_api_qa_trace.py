"""`GET /v1/qa/messages/{message_id}/trace` 的 HTTP 面：归属、榜的对外形状、归因正题。

**证明范围**：SQLite 文件库 + `TestClient`，`IDENTITY_SOURCE=trusted_headers`。真 MySQL 那一档
在 `tests/test_qa_trace_mysql.py`（本格零读数，规矩 13 / 24：替身级全绿对服务端一个字都不证）。

这一族与 `tests/test_api_qa_sessions.py` 同一取向——**安全内容全在谓词那一半**：榜本身只是
十二行 id 与名次，形状测试挡不住任何事，而「别人的 message_id 能不能读到」是这枚端点唯一
真正新增的攻击面（路线图 §8 安全族）。所以第一、二族是本文件的全部牙齿，其余是契约。

六族断言各自的存在理由：

1. **归属四支**（不存在 / 别人的 / **另一租户的合法主体** / `owner_id` 被级联抹平）一律 404
   同一句「消息不存在」——分开报「不存在」与「不是你的」就把这枚端点做成 `message_id` 的
   存在性预言机，而「跨租户」那一支同句是路线图 §8「跨租户同理」钉的那一格
   （**不许用 403 泄露存在性**）。另有一发**反向对照**：本租户的人改 `x-tenant-id` 指向
   另一租户 ⇒ 身份层 403，压根到不了谓词。两句话不许合并（「你是不是本租户的人」与
   「这一条是不是你的」是两件事），也不许让那一发看起来像是本端点做到了归属判定。
   **这一族否证了本文件首稿与 `api/qa_sessions.py` 模块头第三条的那句「跨租户那一支经 HTTP
   不可达」**：不成立——用另一租户自己的合法主体打过来就打到谓词了，那句只对「改头」这一形状成立。
2. **读端不判 `role`**：一条问题行只要真有榜行也 200。这一发钉的是「不判」这个**决定**——
   若将来有人加一句 `role == assistant` 的过滤，症状是问题行 404 而答案行 200，
   而那两者合起来就是「这是问题还是答案」的读数（`traces.py` 口径 6 的下半场）。
3. **「没有榜」与「读不到消息」分得开**：前者 200 + 空数组（agent 档、拒答、榜被清空三种
   事实在这枚端点上同形，而它们在 `qa_message` 上分得开），后者 404。把空折成 404 会让
   界面无法区分「这一条没有归因可看」与「这一条不存在」。
4. **归因正题经 HTTP 仍然成立**（路线图 §8 的第三族，也是追问 8 答案的本体）：榜从库里
   重建之后，「在 `dense` 而不在 `reranked` 前 5」必须仍判成重排丢失而不是召回失败。
   这一发同时是「落的那几列够不够用」的量具——少了 `stage` 或 `ordinal` 它就无从判起。
5. **对外键集里没有正文**（`traces.py` 口径 4 的端点侧）：本表只有 owner 谓词、没有 ACL 谓词，
   把标题或片段回显进来就是第二个泄露面。判据是键集而不是子串——正文将来会以键名出现。
6. **零新提交点按 AST 钉**，且文件在配额表外（`tests/test_app.py::_COMMIT_QUOTA` 的
   `.get(path, 0)` 语义）；`IDENTITY_SOURCE=disabled` 下端点不可达（401，不是 403/404）。

路径注解的两枚界值按**字面值**写死在本文件里，不引用被测模块的常量——引用它等于让
「常量写错」与「用例跟着一起错」互相印证；代价由 `test_the_frozen_literals_still_match_the_source`
偿还（同 `tests/test_api_qa_sessions.py` 的同一取舍）。
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.testclient import TestClient

import factories as f
import kb.db.models  # noqa: F401  # 登记全部模型，否则 create_all 漏表
import roster_support as rs
from kb.api import qa_trace as trace_module
from kb.core.config import Settings
from kb.core.db_sync import build_session_factory
from kb.db.base import Base
from kb.db.models import QaMessage, Tenant
from kb.db.models.enums import MessageRole
from kb.main import create_app
from kb.services.generation.outcome import AnswerCitation, AnswerOutcome
from kb.services.qanswer.traces import record_retrieval_trace
from kb.services.retrieval.trace import (
    Attribution,
    RetrievalTrace,
    TraceStage,
    attribute_chunk,
)
from test_api_docs import _leaf_api_routes

#: 与 `api/qa_trace.py` 逐字对拍的字面值（理由见模块 docstring 末段）。
_TRACE_PATH = "/v1/qa/messages/{message_id}/trace"
_MISSING_MESSAGE = "消息不存在"
#: 统一信封里那枚校验失败码（`core/errors.py` 现量，别按直觉写 `validation_error`——
#: 写错的那一发在 RED 期会红在码名而不是红在「越界坐标没被挡」这件事上）。
_VALIDATION_CODE = "validation_failed"
_BIGINT_SIGNED_MAX = 9223372036854775807

#: 对外榜的键集。**不含** `text` / `content` / `title` / `heading` / `score`（口径 4）。
#: `request_id` 在键集里是判定，不是装饰：它是「这一条答案 ↔ 日志里那一发请求」的唯一缝
#: （路线图示意 §3③），而榜本身不带它——一张榜解释的是名次，认不出它是哪次请求问的。
_STAGE_KEYS = {"stage", "truncated", "entries"}
_ENTRY_KEYS = {"ordinal", "chunk_id", "kept"}
_DATA_KEYS = {"message_id", "request_id", "stages"}

#: 一次问答的请求 id。**不是**随机值——端点把它原样交回，断言要比字面。
_TURN_REQUEST_ID = "REQ-p8r3t3-0001"

#: 一张四档榜。`7004` 只在 dense 与 fused 出场而**不在 reranked**——它就是归因正题那一块。
DENSE_IDS = (7001, 7002, 7003, 7004)
SPARSE_IDS = (7004, 7005)
FUSED_IDS = (7004, 7003, 7005, 7001)
RERANKED_IDS = (7003, 7001, 7005)
#: 进了提示词的两块（引用回查放行）。`7004` 刻意不在里面。
KEPT_IDS = (7003, 7001)


class _Api:
    """文件库 SQLite + 名册世界 + 关掉的异常上抛（与 `test_api_qa_sessions.py::_Api` 同形）。"""

    def __init__(self, tmp_path: Path, *, identity_source: str = "trusted_headers") -> None:
        self.engine: Engine = create_engine(f"sqlite:///{tmp_path / 'qa_trace.db'}")
        Base.metadata.create_all(self.engine)
        self.factory: sessionmaker[Session] = build_session_factory(self.engine)
        self.world = rs.seed_world(self.factory)
        self.app = create_app(
            Settings(_env_file=None, identity_source=identity_source),
            session_factory=self.factory,
        )
        self.client = TestClient(self.app, raise_server_exceptions=False)

    def close(self) -> None:
        self.engine.dispose()

    def headers(self, user_id: int, tenant_id: int | None = None) -> dict[str, str]:
        return {
            "x-tenant-id": str(tenant_id or self.world.tenant_id),
            "x-user-id": str(user_id),
        }

    # ------------------------------------------------------------------ 造前态

    def seed_thread(
        self, *, owner_id: int | None = None, request_id: str | None = None
    ) -> tuple[int, int]:
        """一问一答各一行，返回 `(问题行 id, 答案行 id)`。

        `request_id` 默认**不给**——那正是「迁移之前落的那些行」的形状，读端要能把它回成
        `null` 而不是一句假话（`test_a_row_that_predates_the_column_reads_back_null`）。
        """
        owner = owner_id if owner_id is not None else self.world.member_id
        with self.factory() as session:
            tenant = session.get(Tenant, self.world.tenant_id)
            assert tenant is not None
            qa = f.make_qa_session(session, tenant, owner)
            question = f.make_qa_message(
                session,
                tenant,
                qa,
                ordinal=0,
                role=MessageRole.USER.value,
                content="差旅报销标准是什么？",
                request_id=request_id,
            )
            answer = f.make_qa_message(
                session,
                tenant,
                qa,
                ordinal=1,
                role=MessageRole.ASSISTANT.value,
                content="按制度需提前提交并提供发票原件 [1]。",
                request_id=request_id,
            )
            session.commit()
            return int(question.id), int(answer.id)

    def seed_board(
        self,
        message_id: int,
        *,
        kept: tuple[int, ...] = KEPT_IDS,
        truncated_stages: tuple[TraceStage, ...] = (),
        reranked: tuple[int, ...] = RERANKED_IDS,
    ) -> int:
        """走**真写者**落一张四档榜（不裸 SQL：榜的形状本身是被测对象）。返回行数。"""
        boards: dict[TraceStage, tuple[tuple[int, ...], bool]] = {
            stage: (ids, stage in truncated_stages)
            for stage, ids in (
                (TraceStage.DENSE, DENSE_IDS),
                (TraceStage.SPARSE, SPARSE_IDS),
                (TraceStage.FUSED, FUSED_IDS),
                (TraceStage.RERANKED, reranked),
            )
        }
        outcome = AnswerOutcome(
            content="按制度需提前提交并提供发票原件 [1]。",
            citations=tuple(
                AnswerCitation(
                    number=number,
                    chunk_id=chunk_id,
                    document_id=11,
                    version_id=21,
                    ordinal=number,
                    title="差旅报销制度",
                    kind="paragraph",
                )
                for number, chunk_id in enumerate(kept, start=1)
            ),
            requested_model="qwen-plus",
            model="qwen-plus",
            trace=RetrievalTrace.build(boards),
        )
        with self.factory() as session:
            tenant = session.get(Tenant, self.world.tenant_id)
            assert tenant is not None
            rows = record_retrieval_trace(
                session,
                tenant_id=self.world.tenant_id,
                message_id=message_id,
                outcome=outcome,
            )
            session.commit()
            return rows

    def null_owner(self, session_id: int) -> None:
        """把会话归属抹平——`user` 行被删时外键 `SET NULL` 的下场（裸 SQL 只改那一列）。"""
        with self.factory() as session:
            session.execute(
                text("UPDATE qa_session SET owner_id = NULL WHERE id = :id"),
                {"id": session_id},
            )
            session.commit()

    def session_of(self, message_id: int) -> int:
        with self.factory() as session:
            found = session.scalar(select(QaMessage.session_id).where(QaMessage.id == message_id))
        assert found is not None
        return int(found)

    # --------------------------------------------------------------------- 打

    def get(self, message_id: object, *, user_id: int | None = None, tenant_id: int | None = None):
        return self.client.get(
            _TRACE_PATH.format(message_id=message_id),
            headers=self.headers(user_id or self.world.member_id, tenant_id),
        )


@pytest.fixture
def api(tmp_path: Path) -> Iterator[_Api]:
    harness = _Api(tmp_path)
    try:
        yield harness
    finally:
        harness.close()


# ------------------------------------------------------------- 一、归属与四支同句


def test_my_own_answer_returns_its_board(api: _Api) -> None:
    """正对照（其余三发 404 全靠它撑）：本人的答案行 ⇒ 200 且四档齐全。"""
    _question_id, answer_id = api.seed_thread()
    assert api.seed_board(answer_id) > 0

    response = api.get(answer_id)

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert set(body["data"]) == _DATA_KEYS
    assert body["data"]["message_id"] == answer_id
    assert [item["stage"] for item in body["data"]["stages"]] == [
        stage.value for stage in TraceStage
    ]


def test_another_users_message_is_the_same_404_as_a_missing_one(api: _Api) -> None:
    """别人的 ⇒ 与「不存在」逐字同句同码。这一发是本端点的全部安全内容。"""
    _question_id, answer_id = api.seed_thread(owner_id=api.world.admin_id)
    api.seed_board(answer_id)

    response = api.get(answer_id, user_id=api.world.member_id)

    assert response.status_code == 404
    assert response.json()["error"]["message"] == _MISSING_MESSAGE


def test_a_message_whose_owner_was_nulled_out_reads_as_missing(api: _Api) -> None:
    """归属格被级联抹平：那一行**还在库里**且 `tenant_id` 仍对，只有 owner 空了。

    少一道 `owner_id` 谓词它就 200。这一支最容易被漏，也最难从形状测试里看出来。
    """
    _question_id, answer_id = api.seed_thread()
    api.seed_board(answer_id)
    api.null_owner(api.session_of(answer_id))

    response = api.get(answer_id)

    assert response.status_code == 404
    assert response.json()["error"]["message"] == _MISSING_MESSAGE


def test_a_coordinate_that_never_existed_reads_identically(api: _Api) -> None:
    """不存在的 id 与前一发逐字同句——分开发话就是交付一台 `message_id` 预言机。"""
    _question_id, answer_id = api.seed_thread()
    api.seed_board(answer_id)

    missing = api.get(answer_id + 5000)

    assert missing.status_code == 404
    assert missing.json()["error"]["message"] == _MISSING_MESSAGE


def test_another_tenants_owner_reading_my_coordinate_gets_the_same_404(api: _Api) -> None:
    """另一租户的人（在他**自己**的租户里是合法身份）拿本租户的消息坐标 ⇒ 同一句 404。

    路线图 §8 那句「跨租户同理」钉的是这一发：跨租户与跨 owner 必须逐字同句同码，
    否则「403 = 这条 id 属于别的租户」就把本表变成一台跨租户存在性预言机。
    """
    _question_id, answer_id = api.seed_thread()
    api.seed_board(answer_id)

    response = api.client.get(
        _TRACE_PATH.format(message_id=answer_id),
        headers=api.headers(api.world.foreign_admin_id, api.world.other_tenant_id),
    )

    assert response.status_code == 404
    assert response.json()["error"]["message"] == _MISSING_MESSAGE


def test_a_foreign_tenant_header_is_stopped_by_the_identity_layer(api: _Api) -> None:
    """本租户的人改 `x-tenant-id` 指向另一租户 ⇒ **身份层 403**，到不了归属谓词。

    这一发与上一发**不合并**是刻意的：「你是不是本租户的人」与「这一条是不是你的」是两件事，
    把 403 折进 404 会让运维看不见自己被网关挡了（`rules/http-entry.md`「401 与 403 不合并」同族）。
    它也是 `api/qa_sessions.py` 模块头第三条那句「跨租户那一支经 HTTP 不可达」在本族的**修正读法**：
    不成立——上一发就是打到谓词的那一支，`reads.py` 那句话只对「改头」这个形状成立。
    """
    _question_id, answer_id = api.seed_thread()
    api.seed_board(answer_id)

    response = api.get(answer_id, tenant_id=api.world.other_tenant_id)

    assert response.status_code == 403


def test_the_owner_check_runs_before_any_board_read(api: _Api) -> None:
    """越权探测不得先把榜读一遍再拒：谓词排在榜查询之前（`traces.py` 口径 6）。

    判据是**没有榜行也照样 404**——若实现先读榜，那一支会先撞上「榜为空」而给出 200 + 空数组。
    """
    _question_id, answer_id = api.seed_thread(owner_id=api.world.admin_id)

    response = api.get(answer_id, user_id=api.world.member_id)

    assert response.status_code == 404
    assert response.json()["error"]["message"] == _MISSING_MESSAGE


# ------------------------------------------------------- 二、不判 role / 没有榜


def test_a_question_row_with_a_board_reads_back_identically(api: _Api) -> None:
    """读端**不判 `role`** 是可执行的判定，不是一句注释。

    正常链路不会给问题行落榜（`chat.py` 传的是 `answer_id`），所以这里用真写者手工造那一格。
    将来若有人加一句 `role == assistant` 的过滤，这一发当场红——而它的症状本来是
    「问题行 404、答案行 200」，那两者合起来就是「这是问题还是答案」的读数。
    """
    question_id, _answer_id = api.seed_thread()
    api.seed_board(question_id)

    response = api.get(question_id)

    assert response.status_code == 200
    assert [item["stage"] for item in response.json()["data"]["stages"]] == [
        stage.value for stage in TraceStage
    ]


def test_a_message_without_a_board_is_200_with_an_empty_list(api: _Api) -> None:
    """「这一条没有榜可出示」不是 404：它与「这一条不存在」是两件事（规矩 10）。

    三种事实在这里同形（agent 档不产榜、拒答的空榜、榜被整表清空），而它们**该**同形——
    分得开的那一格在 `qa_message` 上（`refusal_reason`），不在这里。
    """
    _question_id, answer_id = api.seed_thread()

    response = api.get(answer_id)

    assert response.status_code == 200
    assert response.json()["data"]["stages"] == []


# ------------------------------------------------- 三、对外形状（键集与档内名次）


def test_the_board_shape_is_stage_order_ranks_and_kept(api: _Api) -> None:
    """档序 = 到达序（不是 `stage` 的字母序），档内名次从 1 起连续，`kept` 跟着引用走。"""
    _question_id, answer_id = api.seed_thread()
    api.seed_board(answer_id, truncated_stages=(TraceStage.DENSE,))

    stages = api.get(answer_id).json()["data"]["stages"]

    assert [item["stage"] for item in stages] == ["dense", "sparse", "fused", "reranked"]
    for item in stages:
        assert set(item) == _STAGE_KEYS
        assert [entry["ordinal"] for entry in item["entries"]] == list(
            range(1, len(item["entries"]) + 1)
        )
        for entry in item["entries"]:
            assert set(entry) == _ENTRY_KEYS
    # `truncated` 是**档级**事实：同一档每一行同值，读回只交一格而不是逐行重复
    assert stages[0]["truncated"] is True
    assert all(item["truncated"] is False for item in stages[1:])
    # `kept` 是**块级**事实：`7003` 与 `7001` 在它们出场的每一档上都标真
    flags_by_chunk: dict[int, set[bool]] = {}
    for item in stages:
        for entry in item["entries"]:
            flags_by_chunk.setdefault(entry["chunk_id"], set()).add(entry["kept"])
    per_stage = {
        item["stage"]: {entry["chunk_id"]: entry["kept"] for entry in item["entries"]}
        for item in stages
    }
    assert {chunk for chunk, flag in per_stage["reranked"].items() if flag} == set(KEPT_IDS)
    # 一块的 `kept` 在它出场的各档上一致（同一块不可能一档进 prompt 一档不进）
    assert all(len(flags) == 1 for flags in flags_by_chunk.values()), flags_by_chunk


def test_the_response_carries_no_body_of_the_chunk(api: _Api) -> None:
    """对外键集里没有正文族（口径 4）。判据是键集而不是子串——正文将来会以**键名**出现。"""
    _question_id, answer_id = api.seed_thread()
    api.seed_board(answer_id)

    text = api.get(answer_id).text

    assert "差旅报销" not in text
    for banned in ("text", "content", "title", "heading", "snippet", "score"):
        assert f'"{banned}"' not in text


# ------------------------------------------- 三之补：请求 id（§3③「同一次问答链串得起来」）


def test_the_answers_request_id_is_handed_back(api: _Api) -> None:
    """正对照：那一轮带着请求 id 落库 ⇒ 端点把它原样交回。

    这一发是「10 分钟定位」那条链的接缝：日志与审计行只认 `request_id`，而榜只认
    `message_id`，两边手里没有对方的坐标。缺这一格，运维就得先在库里按时刻猜是哪一行。
    """
    _question_id, answer_id = api.seed_thread(request_id=_TURN_REQUEST_ID)
    api.seed_board(answer_id)

    data = api.get(answer_id).json()["data"]

    assert data["request_id"] == _TURN_REQUEST_ID


def test_a_row_that_predates_the_column_reads_back_null(api: _Api) -> None:
    """列之前落的历史行 ⇒ `null` 而不是空串，也不是少一格。

    三种坏法各有下场：交空串会让「没有 id」与「id 是空串」同形（规矩 10）；**不交这一格**
    会让界面拿到 `undefined` 而分不清「后端没这列」与「这行没 id」——那正是
    `rules/web-07.md` 那句「别把 `null` 画成 0」的同一格。键集由 `_DATA_KEYS` 那发钉住。
    """
    _question_id, answer_id = api.seed_thread()
    api.seed_board(answer_id)

    data = api.get(answer_id).json()["data"]

    assert data["request_id"] is None


def test_the_question_row_of_the_same_turn_carries_the_same_id(api: _Api) -> None:
    """同一轮的问题行也带 id，且它**没有榜**——两格各自独立。

    为什么两行都盖而不是只盖答案行：本端点不判 `role`（`traces.py` 口径 6），若只答案行有值，
    那枚 `null` 就同时说「这是问题行」与「这行没有 id」两件事，而分开报就是一台存在性预言机
    的另一种写法。盖两行之后 `null` 只剩一种成因。

    `stages` 为空是这一发的对照面：id 在场而榜不在场，两格互不暗示。
    """
    question_id, _answer_id = api.seed_thread(request_id=_TURN_REQUEST_ID)

    data = api.get(question_id).json()["data"]

    assert data["request_id"] == _TURN_REQUEST_ID
    assert data["stages"] == []


# ------------------------------------------------------- 四、归因正题（经 HTTP 重建）


def _rebuilt(stages: list[dict[str, Any]]) -> RetrievalTrace:
    """把响应里的榜还原成值对象——界面与判定共用同一份读数，不做第二套。"""
    boards: dict[TraceStage, tuple[tuple[int, ...], bool]] = {}
    for item in stages:
        boards[TraceStage(item["stage"])] = (
            tuple(entry["chunk_id"] for entry in item["entries"]),
            bool(item["truncated"]),
        )
    return RetrievalTrace.build(boards)


def test_the_http_read_still_attributes_a_missed_chunk_to_the_rerank(api: _Api) -> None:
    """**追问 8 答案的本体**（路线图 §8 第三族）：一眼看出「丢在重排而不是没召回」。

    `7004` 在 dense 第 4 名、融合后第 1 名，而**不在** reranked 前三 ⇒ 归因到重排。
    这一发走完整条 HTTP 通路（写者落库 → 端点读回 → 重建榜 → 判定），所以它同时证明
    「落的那几列够用」：少了 `stage` 或 `ordinal` 就无从判起，而库里那些行看起来仍然自洽。
    """
    _question_id, answer_id = api.seed_thread()
    api.seed_board(answer_id)

    stages = api.get(answer_id).json()["data"]["stages"]
    trace = _rebuilt(stages)

    assert attribute_chunk(trace, chunk_id=7004, kept_ids=KEPT_IDS) is (
        Attribution.PUSHED_OUT_BY_RERANK
    )
    # 对照格：同一份榜上真进了提示词的那块判成 `in_context`，否则上一行红在「榜压根是空的」
    assert attribute_chunk(trace, chunk_id=7003, kept_ids=KEPT_IDS) is Attribution.IN_CONTEXT
    # dense 榜上有它（这一格是「归因到重排」成立的前提，缺它就退化成「没召回」）
    assert 7004 in trace.ids(TraceStage.DENSE)
    assert 7004 not in trace.ids(TraceStage.RERANKED)
    # 引用回查摘掉而重排榜没截时判成引用闸而不是重排（四档名次之外的另一支）
    assert trace.stage(TraceStage.RERANKED) is not None
    assert trace.stage(TraceStage.RERANKED).truncated is False


def test_a_truncated_recall_board_refuses_to_claim_not_recalled(api: _Api) -> None:
    """榜宽换回来的那一格：**任一档截断时不猜「没召回」**。

    `7009` 压根不在榜上，而 dense 被标了截断 ⇒ 判 `outside_recorded_width` 而不是
    `not_recalled`。把它折进「没召回」就是拿一张好看的归因表换一个假结论（规矩 10）。
    """
    _question_id, answer_id = api.seed_thread()
    api.seed_board(answer_id, truncated_stages=(TraceStage.DENSE,))

    trace = _rebuilt(api.get(answer_id).json()["data"]["stages"])

    assert attribute_chunk(trace, chunk_id=7009, kept_ids=KEPT_IDS) is (
        Attribution.OUTSIDE_RECORDED_WIDTH
    )
    # 正对照：同一份榜上「两路召回都没它且没有任何截断标记」才判成没召回
    unmarked = _rebuilt(
        [item for item in api.get(answer_id).json()["data"]["stages"] if item["stage"] != "dense"]
    )
    assert attribute_chunk(unmarked, chunk_id=7009, kept_ids=KEPT_IDS) is Attribution.NOT_RECALLED


# ----------------------------------------------------- 五、路径参数与身份开关


def test_a_non_positive_message_id_is_422_not_a_business_miss(api: _Api) -> None:
    """`0` 与负数是客户端笔误 ⇒ 422（pydantic 挡），不许它走到归属谓词那一句 404。

    404 说的是「库里没有这一条」；把它发给一个从未可能是主键的坐标，就是把我方输入错误
    记成一条业务事实（同 `api/qa_sessions.py` 那一族）。
    """
    for coordinate in (0, -1):
        response = api.get(coordinate)
        assert response.status_code == 422, coordinate
        assert response.json()["error"]["code"] == _VALIDATION_CODE, coordinate


def test_an_out_of_range_message_id_is_refused_at_the_edge(api: _Api) -> None:
    """上界由 `Path(le=BIGINT_SIGNED_MAX)` 挡成 422，而不是让它进谓词。

    替身级不放行会更糟：`2**70` 在 SQLite 绑定参数期抛 `OverflowError`（⇒ 500）；
    真 MySQL 上它匹配空集 ⇒ 404。两种下场都不该发生（`api/fields.py` 同一判据）。
    """
    response = api.get(_BIGINT_SIGNED_MAX + 1)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == _VALIDATION_CODE


def test_a_non_numeric_path_value_is_422(api: _Api) -> None:
    response = api.client.get(
        _TRACE_PATH.format(message_id="abc"), headers=api.headers(api.world.member_id)
    )

    assert response.status_code == 422


def test_the_endpoint_is_unreachable_with_identity_disabled(tmp_path: Path) -> None:
    """`IDENTITY_SOURCE=disabled`（生产默认）下端点**不可达**：401 `unauthorized`。

    不是 403 也不是 404——403 会说成「这人无权」，404 会说成「这一条不存在」，
    而实际是「身份压根没建立」，那一格的处置人是运维而不是用户。
    """
    harness = _Api(tmp_path, identity_source="disabled")
    try:
        _question_id, answer_id = harness.seed_thread()
        harness.seed_board(answer_id)

        response = harness.get(answer_id)

        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthorized"
    finally:
        harness.close()


# --------------------------------------------------------- 六、形状闸与零提交点


def test_the_route_is_the_one_agreed_endpoint(api: _Api) -> None:
    """路由树上本模块只有一枚端点，路径与方法逐字对拍。

    加第二枚（写端、或按 session 批读）要连这一发起一起改——它是「只读端点」这句对外承诺
    在形状上的唯一量具（`tests/test_app.py` 那张按路径数端点的闸只数总数，指不出是谁）。

    **递归收叶子**：本版 FastAPI 的 `include_router` 不扁平化，只扫 `app.routes` 顶层会得 0
    （首跑就是这么红的），而「0 枚」与「1 枚」在断言里长得不像假绿，却会让这一发永远红在夹具上。
    递归那份量具直接借 `tests/test_api_docs.py::_leaf_api_routes`（跨测试文件 import 是既有做法）。
    """
    routes = [route for route in _leaf_api_routes(api.app) if route.path == _TRACE_PATH]

    assert len(routes) == 1
    assert set(routes[0].methods) == {"GET"}
    names = {route.endpoint.__name__ for route in routes}
    assert names == {trace_module.read_message_trace.__name__}


def test_the_trace_endpoint_opens_no_transaction_of_its_own() -> None:
    """零新提交点：本端点与被它调用的读端都不许出现事务动词。

    按 AST 数而不是数文本（`tests/test_app.py` 同一条取舍：docstring 里成段在讲提交点）。
    目标含 `services/qanswer/traces.py`——那句「只 flush」是服务层口径，端点侧写歪一次
    就把「读端顺手提交」请回来了。
    """
    root = Path(__file__).resolve().parents[1] / "src" / "kb"
    verbs = {"commit", "rollback", "begin", "begin_nested"}
    for relative in ("api/qa_trace.py", "services/qanswer/traces.py"):
        tree = ast.parse((root / relative).read_text(encoding="utf-8"))
        found = {
            node.func.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        } & verbs
        assert not found, f"{relative} 里出现了事务动词 {sorted(found)}"


def test_the_frozen_literals_still_match_the_source() -> None:
    """偿还上一节那笔计数债：本文件写死的字面值必须与源码逐字相等。

    不引用被测模块的常量是为了让「常量写错」能红；而**完全不比对**就会让「常量写对而用例写错」
    也红不出来，所以两侧各钉一次。
    """
    root = Path(__file__).resolve().parents[1] / "src" / "kb"
    source = (root / "api" / "qa_trace.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    literals = {
        node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and node.value
    }

    assert _TRACE_PATH in literals
    assert _MISSING_MESSAGE in {
        node.value
        for node in ast.walk(ast.parse((root / "services/qanswer/traces.py").read_text("utf-8")))
        if isinstance(node, ast.Constant)
    }
    # 界值走的是 `db/models/common.py` 的单一真值而不是端点里再抄一遍（规矩：一处一个真值源）
    assert not any(isinstance(value, int) and value == _BIGINT_SIGNED_MAX for value in literals)
    assert "BIGINT_SIGNED_MAX" in source


def test_a_board_write_by_the_real_writer_survives_a_new_session(api: _Api) -> None:
    """跨会话读回：写者那次 flush + commit 之后，**新 Session** 读得到全部行。

    这一发挡的是「榜只在同一事务里可见」那种形状（`chat.py` 的接线是同一事务，
    端点却是另一根 Session）——真库里那一格若写歪，症状是界面永远空榜。
    """
    _question_id, answer_id = api.seed_thread()
    rows = api.seed_board(answer_id)

    stages = api.get(answer_id).json()["data"]["stages"]

    assert sum(len(item["entries"]) for item in stages) == rows
