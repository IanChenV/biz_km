"""对账 CLI（清单 16）：三态退出码、检查次序、只读 / 零产出 / 零泄漏。

判定住在 `evaluation/reconcile.py`（`test_eval_reconcile.py` 逐格钉），本文件只钉**接线形状**：
读的顺序对不对、异常有没有被说成一致、报告会不会带出不该带出的东西。因此 Arrange 用真
SQLite + 真物化，索引那一侧只放一个认得对账谓词的替身——两侧里必须有一侧是真代码，否则
「CLI 读错列 / 传错租户」这类错只由我自己的假设置担保。
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Select, create_engine, delete, event, insert, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

import factories as f
import kb.tools.reconcile_index as mod
from kb.core.config import Settings
from kb.core.errors import ConflictError
from kb.db.models import Chunk, Document, Tenant
from kb.db.models.enums import AclLevel
from kb.services.acl import materialize_document_acl

#: `materialize_document_acl` 要求 naive UTC（一轮重算共享一个时间戳）
_CLOCK = datetime(2026, 12, 11, 3, 4, 5, tzinfo=UTC).replace(tzinfo=None)

#: 泄漏哨件。它们在配置里都是**合法值**，只有「出现在输出里」才是事故。
PASSWORD = "pw-sentinel-never-printed"
TOKEN = "tok-sentinel-never-printed"
HOST = "db.internal.example"
MILVUS_URI = "http://milvus.internal.example:19530"
#: `make_chunk` 的默认正文，用来反证「报告里没有正文」
BODY = "差旅报销需提供发票原件。"

_DOCUMENT_FILTER = re.compile(r"^tenant_id == (\d+) and document_id == (\d+)$")
_COUNT_FILTER = re.compile(r"^tenant_id == (\d+)$")


class _Index:
    """只认对账会发出的两条谓词的索引替身。

    未识别的谓词直接炸（与 `stubs._match_filter` 同一口径）：把拼错的 filter 兜成「没有匹配
    行」，对账就永远一致——替身最不该做的正是配合被试者撒谎。
    """

    def __init__(
        self,
        rows: tuple[dict[str, Any], ...] = (),
        *,
        count: int | None = None,
        fail_document_read: Exception | None = None,
        fail_count: Exception | None = None,
    ) -> None:
        self.rows = rows
        self.count = count
        self._fail_document_read = fail_document_read
        self._fail_count = fail_count
        self.predicates: list[str] = []

    def query(self, **kwargs: Any) -> list[dict[str, Any]]:
        expression = str(kwargs["filter"])
        self.predicates.append(expression)
        count_match = _COUNT_FILTER.match(expression)
        if count_match is not None:
            if self._fail_count is not None:
                raise self._fail_count
            return [] if self.count is None else [{"count(*)": self.count}]
        document = _DOCUMENT_FILTER.match(expression)
        if document is None:
            raise AssertionError(f"未预期的索引谓词：{expression!r}")
        if self._fail_document_read is not None:
            raise self._fail_document_read
        tenant, doc = int(document.group(1)), int(document.group(2))
        fields = list(kwargs.get("output_fields") or ())
        return [
            {key: row[key] for key in fields if key in row}
            for row in self.rows
            if row["tenant_id"] == tenant and row["document_id"] == doc
        ]


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        mysql_host=HOST,
        mysql_password=PASSWORD,
        milvus_uri=MILVUS_URI,
        milvus_token=TOKEN,
        milvus_collection="kb_chunks",
        milvus_lite_path=str(tmp_path / "unused.db"),
    )


def _seed(
    session: Session, *, slug: str, chunk_count: int = 2, materialize: bool = True
) -> SimpleNamespace:
    """一篇 `department` 档文档 + N 个已放行分块 +（可选）物化好的主体集。

    主体集走生产写入器 `materialize_document_acl`，不手塞 `DocumentAcl` 行：手塞会让「CLI 读的
    是物化产出的那批串」变成断言之外的假设。
    """
    tenant = f.make_tenant(session, slug)
    kb = f.make_kb(session, tenant, slug="hr")
    dept = f.make_department(session, tenant, 100, "平台部")
    author = f.make_user(session, tenant, "author")
    document = f.make_document(
        session,
        tenant,
        kb,
        "差旅报销制度",
        acl_level=AclLevel.DEPARTMENT.value,
        created_by=author.id,
        owner_dept_id=dept.id,
    )
    version = f.make_version(session, tenant, document)
    chunks = tuple(
        f.make_chunk(session, tenant, version, ordinal=ordinal) for ordinal in range(chunk_count)
    )
    done = (
        materialize_document_acl(session, tenant_id=tenant.id, document_id=document.id, now=_CLOCK)
        if materialize
        else None
    )
    session.flush()
    return SimpleNamespace(
        tenant_id=tenant.id,
        document_id=document.id,
        principals=() if done is None else done.principals,
        #: 未物化时索引行也只能带「没记过版本」那个真值 0，否则读路径先炸在读形状上
        acl_version=0 if done is None or done.acl_version is None else done.acl_version,
        chunk_ids=tuple(chunk.id for chunk in chunks),
    )


def _row(seed: SimpleNamespace, chunk_id: int, **overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "chunk_id": chunk_id,
        "tenant_id": seed.tenant_id,
        "document_id": seed.document_id,
        "acl_version": seed.acl_version,
        "principals": list(seed.principals),
        "is_active": True,
    }
    row.update(overrides)
    return row


def _matching_rows(seed: SimpleNamespace) -> tuple[dict[str, Any], ...]:
    return tuple(_row(seed, chunk_id) for chunk_id in seed.chunk_ids)


def _wire(
    monkeypatch: pytest.MonkeyPatch, session: Session, index: _Index, settings: Settings
) -> None:
    """把 CLI 的两个外部依赖换成注入的接缝，其余（枚举、读数、渲染、退出码）全走真代码。"""

    @contextmanager
    def _connections(_settings: Settings, **_: Any) -> Any:
        yield session, index

    monkeypatch.setattr(mod, "build_context", lambda **_: settings)
    monkeypatch.setattr(mod, "open_connections", _connections)


def _text(capsys: pytest.CaptureFixture[str]) -> str:
    captured = capsys.readouterr()
    return captured.out + captured.err


# --------------------------------------------------------------------------
# 次序：旗标 → 配置 → 连接（M8 的锚）
# --------------------------------------------------------------------------


def test_a_missing_tenant_flag_stops_before_config_and_connections(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """缺旗标时不去构造 Settings、更不去连库——否则打错一个字母的人会被支去查数据库。"""
    reached: list[str] = []

    def _never(*_: Any, **__: Any) -> Any:
        reached.append("called")
        raise AssertionError("旗标未过就不该走到这里")

    monkeypatch.setattr(mod, "build_context", _never)
    monkeypatch.setattr(mod, "open_connections", _never)

    for argv in ([], ["--tenant-id", "0"], ["--tenant-id", "-3"]):
        assert mod.main(argv) == mod.EXIT_UNAVAILABLE
    # `type=int` 下非数字由 argparse 自己拒掉，同样是「没走到配置」
    with pytest.raises(SystemExit) as bumped:
        mod.main(["--tenant-id", "abc"])
    assert bumped.value.code == 2
    assert reached == []
    assert "--tenant-id" in _text(capsys)


def test_a_bad_id_list_names_the_flag_and_the_item_without_echoing_the_rest(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """打错的那一项要点名，整串不该回显（里面可能有几十个 id，贴进工单没人看得完）。"""

    def _broken(**_: Any) -> Settings:
        raise ConflictError("配置这一步不该被读到")

    monkeypatch.setattr(mod, "build_context", _broken)
    monkeypatch.setattr(mod, "open_connections", _broken)

    assert mod.main(["--tenant-id", "1", "--document-ids", "7,甲,9"]) == mod.EXIT_UNAVAILABLE
    text = _text(capsys)
    assert "旗标无效" in text
    assert "--document-ids" in text
    assert "'甲'" in text
    assert "7,甲,9" not in text
    # 负对照：同一旗标的合法值不会停在旗标这一关，它往后走到了被我拦死的配置步
    assert mod.main(["--tenant-id", "1", "--document-ids", "7,9"]) == mod.EXIT_UNAVAILABLE
    text = _text(capsys)
    assert "旗标无效" not in text
    assert "配置无效" in text


def test_a_zero_id_is_refused_rather_than_dropping_the_document_it_cannot_mean(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`0` 与「不是整数」是两种错，都得拒，但拒的理由不同。

    `int("0")` 过得去，所以它一路走到扫描里就是 `document_id=0`：真相源读不到任何行（没有
    哪个主键是 0），索引侧同样空——两侧皆空判成 `INCONCLUSIVE` 已经算好下场，更坏的是有人把
    「查不到」读成「这篇干净」。因此 `_parse_ids` 拒绝非正整数，而不是把它折掉继续扫。
    负对照用同一串的合法前缀：`7` 单独出现时不报错，挡的是「判据写反成只认负数」。
    """

    def _broken(**_: Any) -> Settings:
        raise ConflictError("配置这一步不该被读到")

    monkeypatch.setattr(mod, "build_context", _broken)
    monkeypatch.setattr(mod, "open_connections", _broken)

    assert mod.main(["--tenant-id", "1", "--document-ids", "7,0"]) == mod.EXIT_UNAVAILABLE
    text = _text(capsys)
    assert "非正整数" in text
    assert "'0'" in text
    # 整串不回显（同上一条同一纪律），也不得把别的项一起说成坏的
    assert "7,0" not in text
    assert "'7'" not in text


def test_a_broken_config_never_opens_a_connection(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """M8 的锚：把连接检查挪到配置检查之前，这里就会先触网而变红。

    **`opened == []` 单独挡不住次序写坏**（变异复验实测，不是推想）：把配置那一步的
    `return` 摘掉让它继续往下走，`open_connections(settings)` 里的 `settings` 还没绑定，
    Python 在**求值实参**时就抛 `UnboundLocalError`，压根没进被拦死的连接函数——于是那一串
    断言全绿而报告已经把「配置坏了」说成了「连接坏了」。真正承重的是最后那条负断言：
    运维照报告去查网络，而该改的是 `.env`。
    """
    opened: list[str] = []

    def _connections(*_: Any, **__: Any) -> Any:
        opened.append("open")
        raise AssertionError("配置都没成，不该开连接")

    def _broken(**_: Any) -> Settings:
        raise ConflictError("mysql_host 未配置")

    monkeypatch.setattr(mod, "build_context", _broken)
    monkeypatch.setattr(mod, "open_connections", _connections)

    assert mod.main(["--tenant-id", "1"]) == mod.EXIT_UNAVAILABLE
    assert opened == []
    text = _text(capsys)
    assert "配置无效" in text
    assert "mysql_host 未配置" in text  # 本仓自己写的话，运维照它去改配置
    # 停得下来才算过了这一关：只说「配置无效」而顺带补一句「连接不可用」，指向的是两个故障
    assert "连接不可用" not in text


def test_an_unreachable_connection_exits_two_and_shows_only_the_type(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """上游原文不进输出：pymysql 的拒绝串里躺着账号名，而这份报告是要被贴进工单的。"""

    def _connections(*_: Any, **__: Any) -> Any:
        raise RuntimeError("Access denied for user 'kbadmin'@'10.0.0.3' (using password: YES)")

    monkeypatch.setattr(mod, "build_context", lambda **_: _settings(tmp_path))
    monkeypatch.setattr(mod, "open_connections", _connections)

    assert mod.main(["--tenant-id", "1"]) == mod.EXIT_UNAVAILABLE
    text = _text(capsys)
    assert "连接不可用：RuntimeError" in text
    assert "kbadmin" not in text
    assert "using password" not in text


# --------------------------------------------------------------------------
# 三态退出码
# --------------------------------------------------------------------------


def test_matching_sides_exit_zero(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    seed = _seed(db_session, slug="green")
    index = _Index(_matching_rows(seed), count=len(seed.chunk_ids))
    _wire(monkeypatch, db_session, index, _settings(tmp_path))

    assert mod.main(["--tenant-id", str(seed.tenant_id)]) == mod.EXIT_GREEN
    out = capsys.readouterr().out
    assert "本次全部为绿" in out
    assert "ok 1 / drift 0 / inconclusive 0" in out
    assert f"document {seed.document_id} [ok]" in out
    assert "交叉计数：索引总行数 2 与逐文档读到的 2 相等" in out


def test_a_stale_index_row_exits_one_and_tallies_the_kind(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """撤销滞留：索引那一行还带着撤销前的主体集。逐类计数要出现，否则运维看不出该补排什么。"""
    seed = _seed(db_session, slug="drift")
    stale_version = 123_456
    rows = (
        _row(seed, seed.chunk_ids[0]),
        _row(seed, seed.chunk_ids[1], acl_version=stale_version, principals=["user:9"]),
    )
    _wire(monkeypatch, db_session, _Index(rows, count=len(rows)), _settings(tmp_path))

    assert mod.main(["--tenant-id", str(seed.tenant_id)]) == mod.EXIT_NOT_GREEN
    out = capsys.readouterr().out
    assert "本次存在非绿读数" in out
    assert "ok 0 / drift 1 / inconclusive 0" in out
    assert f"document {seed.document_id} （stale_acl 1）" in out
    assert f"版本 索引={stale_version}" in out
    assert "索引多 1 条主体（撤销未落）" in out


def test_a_tenant_with_no_documents_is_not_green(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """空枚举证明不了索引干净。`all()` 在空序列上恒真，这一步不挡就会退 0。"""
    _seed(db_session, slug="seeded")  # 别的租户有文档，本租户一条没有
    tenant = f.make_tenant(db_session, slug="empty")
    _wire(monkeypatch, db_session, _Index(), _settings(tmp_path))

    assert mod.main(["--tenant-id", str(tenant.id)]) == mod.EXIT_NOT_GREEN
    out = capsys.readouterr().out
    assert "这不等于索引是干净的" in out
    assert "本次全部为绿" not in out


def test_an_explicit_id_list_does_not_enumerate_the_tenant(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`--document-ids` 是把扫描收窄到指定篇；全量枚举那条路此刻不该走。"""
    seed = _seed(db_session, slug="scoped")

    def _boom(*_: Any) -> Any:
        raise AssertionError("指定了文档就不该再枚举全租户")

    monkeypatch.setattr(mod, "list_document_ids", _boom)
    index = _Index(_matching_rows(seed), count=len(seed.chunk_ids))

    outcome = mod.run_scan(
        db_session,
        index,  # type: ignore[arg-type]
        settings=_settings(tmp_path),
        tenant_id=seed.tenant_id,
        document_ids=(seed.document_id,),
    )
    assert [scan.document_id for scan in outcome.scans] == [seed.document_id]
    # 只有辅助计数那条是裸租户谓词，逐篇读必须条条带 document_id
    document_reads = [p for p in index.predicates if "document_id" in p]
    assert len(document_reads) == 1
    assert len(index.predicates) == 2  # 另一条是 `count_chunks` 的 tenant 级计数


def test_a_stray_comma_in_the_id_list_skips_one_item_without_loosing_the_scope(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """手打 `13,,7` 时那两个空项该被跳过，**而不是**把整串判成空清单。

    两种写错的样子都不报错，且方向相反：把空项折成 `return ()` 会让 CLI 退化成全租户扫描
    （人明明只想看两篇，却对着整库做了一次批量读，而在大库上那还会撞分页哨件）；把空项喂给
    `int()` 则整条旗标被拒，运维会以为是自己的手误而不是清单形状。所以锚点是**两个**：
    逐篇谓词恰好两条（不是零条、也不是全量），以及 `list_document_ids` 一次都没被读到。
    """
    seed = _seed(db_session, slug="stray")
    stranger = _seed(db_session, slug="stray2")  # 另一个租户的一篇，用来占住第二个 id

    def _boom(*_: Any) -> Any:
        raise AssertionError("指定了文档就不该再枚举全租户")

    monkeypatch.setattr(mod, "list_document_ids", _boom)
    index = _Index(_matching_rows(seed), count=len(seed.chunk_ids))
    _wire(monkeypatch, db_session, index, _settings(tmp_path))

    assert (
        mod.main(
            [
                "--tenant-id",
                str(seed.tenant_id),
                "--document-ids",
                f"{seed.document_id},,{stranger.document_id},",
            ]
        )
        == mod.EXIT_NOT_GREEN
    )
    text = _text(capsys)
    assert "连接不可用" not in text  # 空项没走到「把 AssertionError 说成故障」那条路上

    def _doc_of(expression: str) -> int | None:
        match = _DOCUMENT_FILTER.match(expression)
        return None if match is None else int(match.group(2))

    # 三条谓词恰好是「两个真 id 各一次 + 一条租户级计数」——空项既没变成第三条，也没让清单塌成零条
    assert [_doc_of(p) for p in index.predicates] == [seed.document_id, stranger.document_id, None]
    assert f"document {seed.document_id} [ok]" in text
    # 负对照：另一租户那篇在此刻是「两侧皆空」的存疑，不是「干净」。跨租户的 id 打进旗标时
    # 读不到任何行，报告因此说不出「一致」——这条顺带钉住租户谓词在对账 CLI 上真的在位
    assert f"document {stranger.document_id} [inconclusive]" in text


# --------------------------------------------------------------------------
# 只读、零产出、零泄漏
# --------------------------------------------------------------------------


def _reject_writes(_conn: Any, clause: Any, *_rest: Any) -> None:
    """非 SELECT 语句出现即失败。独立成函数，好让下一条用例能反证它不是空转。"""
    if not isinstance(clause, Select):
        raise AssertionError(f"对账出现了写语句：{type(clause).__name__}")


def test_the_read_guard_itself_catches_a_write() -> None:
    """守卫的正对照：三种写语句都必须被它拦下，否则「只读」那条断言只是没炸而已。"""
    for statement in (
        update(Chunk).values(is_active=False),
        insert(Document).values(tenant_id=1, kb_id=1, title="x"),
        delete(Tenant),
    ):
        with pytest.raises(AssertionError, match="写语句"):
            _reject_writes(None, statement)
    _reject_writes(None, select(Chunk.id))  # 不炸即通过


def test_the_cli_only_reads(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """跑完一整轮（含索引侧报错那一篇），引擎上不得出现任何非 SELECT 语句。

    监听器在播种**之后**才挂：工厂自己的 INSERT 属 Arrange，把它们算进被试者就只是在测夹具。
    """
    seed = _seed(db_session, slug="readonly")
    index = _Index(_matching_rows(seed), fail_document_read=ConflictError("一次读失败"))
    engine: Engine = db_session.get_bind()
    seen: list[str] = []

    def _spy(conn: Any, clause: Any, *_rest: Any) -> None:
        seen.append(type(clause).__name__)
        _reject_writes(conn, clause, *_rest)

    event.listen(engine, "before_execute", _spy)
    try:
        _wire(monkeypatch, db_session, index, _settings(tmp_path))
        assert mod.main(["--tenant-id", str(seed.tenant_id)]) == mod.EXIT_NOT_GREEN
    finally:
        event.remove(engine, "before_execute", _spy)

    assert set(seen) == {"Select"}, seen


def test_nothing_lands_in_the_working_directory(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """零产出：报告只走 stdout。cwd 换进 tmp_path 再跑，目录若长出东西就是它写了文件。"""
    seed = _seed(db_session, slug="noio")
    _wire(monkeypatch, db_session, _Index(_matching_rows(seed), count=2), _settings(tmp_path))
    workspace = tmp_path / "cwd"
    workspace.mkdir()
    monkeypatch.chdir(workspace)

    assert mod.main(["--tenant-id", str(seed.tenant_id)]) == mod.EXIT_GREEN
    assert list(workspace.iterdir()) == []
    assert capsys.readouterr().out  # 报告确实出了，只是没落成文件


def test_the_report_names_the_endpoints_but_leaks_no_credentials_or_content(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """报告要说清「连的哪套」（否则读数无法归因），但不能带出凭据、主体串与正文。"""
    seed = _seed(db_session, slug="leak")
    rows = (
        _row(seed, seed.chunk_ids[0]),
        _row(seed, seed.chunk_ids[1], principals=["user:secret-42"]),
    )
    _wire(monkeypatch, db_session, _Index(rows, count=len(rows)), _settings(tmp_path))

    assert mod.main(["--tenant-id", str(seed.tenant_id)]) == mod.EXIT_NOT_GREEN
    text = _text(capsys)
    assert HOST in text  # 正对照：输出非空，且确实说了连的是哪套
    assert f"Milvus {MILVUS_URI}" in text
    for never in (PASSWORD, TOKEN, BODY, "user:secret-42", *seed.principals):
        assert never not in text


# --------------------------------------------------------------------------
# 读不全：折成存疑，不折成一致
# --------------------------------------------------------------------------


def test_a_broken_index_read_becomes_a_note_not_a_clean_sheet(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """索引侧读失败 → `complete=False`。这里若报 OK，就是定案 5 说的最坏的自我表扬。"""
    seed = _seed(db_session, slug="indexdown")
    index = _Index(
        _matching_rows(seed),
        fail_document_read=ConflictError(
            "索引里 kb_chunks 的 document=1 一次读回 16384 行，可能还有未读到的行",
            detail={"page_limit": 16384},
        ),
    )
    _wire(monkeypatch, db_session, index, _settings(tmp_path))

    assert mod.main(["--tenant-id", str(seed.tenant_id)]) == mod.EXIT_NOT_GREEN
    out = capsys.readouterr().out
    assert "索引一侧没读全" in out
    assert "ok 0 / drift 0 / inconclusive 1" in out
    assert "page_limit" not in out  # `detail` 按设计只进日志，不进报告


def test_an_unmaterialized_document_loses_the_acl_axis_but_keeps_the_other_two(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """没物化过 → 主体集读不到（生产 409），但分块清单仍要有读数——两条读路分开 catch 的意义。"""
    seed = _seed(db_session, slug="nomaterialize", materialize=False)
    _wire(
        monkeypatch,
        db_session,
        _Index(_matching_rows(seed), count=len(seed.chunk_ids)),
        _settings(tmp_path),
    )

    assert mod.main(["--tenant-id", str(seed.tenant_id)]) == mod.EXIT_NOT_GREEN
    out = capsys.readouterr().out
    assert "主体集读不到" in out
    assert "应排一次 ACL_RECOMPUTE" in out
    assert f"真相源 {len(seed.chunk_ids)} 行" in out


def test_a_broken_truth_side_keeps_the_acl_axis_and_stops_calling_rows_ghosts(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """与上一条**对称**的一条：坏的是分块清单那一路，主体集照样算读到了。

    两条读路分开 catch 的意义只有成对才看得出来——合并成一个 try 时这里连 `acl` 也会变成
    `None`，报告少掉一整面本可以证的证据，而「哪一侧坏了」正是运维唯一需要的那句话。
    另一半要钉的是 `complete=False` 走内核的存疑分支而不是漂移分支：索引里的行此刻**没有依据**
    被说成幽灵，所以输出里不许出现 `ghost_row`（那会把一次读故障报成一次数据丢失）。
    """
    seed = _seed(db_session, slug="chunkdown")

    def _broken(*_args: Any, **_kwargs: Any) -> Any:
        raise ConflictError("分块行落在代码枚举之外", detail={"ordinal": 0})

    monkeypatch.setattr(mod, "read_document_chunk_truth", _broken)
    _wire(
        monkeypatch,
        db_session,
        _Index(_matching_rows(seed), count=len(seed.chunk_ids)),
        _settings(tmp_path),
    )

    assert mod.main(["--tenant-id", str(seed.tenant_id)]) == mod.EXIT_NOT_GREEN
    out = capsys.readouterr().out
    assert "分块清单读不到" in out
    assert "分块行落在代码枚举之外" in out  # 本仓自己写的话照旧透传
    assert "ordinal" not in out  # `detail` 只进日志
    assert "主体集读不到" not in out
    assert "ghost_row" not in out
    assert "inconclusive 1" in out


def test_a_row_the_reader_does_not_understand_is_reported_not_swallowed(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """索引少回一列：读路径按「缺列」抛，对账把它折成存疑，而不是当成「那行没有 is_active」。"""
    seed = _seed(db_session, slug="missingcolumn")
    rows = tuple(
        {key: value for key, value in row.items() if key != "is_active"}
        for row in _matching_rows(seed)
    )
    _wire(monkeypatch, db_session, _Index(rows, count=len(rows)), _settings(tmp_path))

    assert mod.main(["--tenant-id", str(seed.tenant_id)]) == mod.EXIT_NOT_GREEN
    out = capsys.readouterr().out
    assert "缺少读回字段 is_active" in out
    assert "inconclusive 1" in out


# --------------------------------------------------------------------------
# 辅助计数：说话但不裁决
# --------------------------------------------------------------------------


def test_the_cross_count_gap_never_changes_the_verdict(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """差额说明「枚举面外还有行」（硬删文档的孤儿行），但它不是判据——逐篇明细看不见它们。"""
    seed = _seed(db_session, slug="gap")
    settings = _settings(tmp_path)

    _wire(monkeypatch, db_session, _Index(_matching_rows(seed), count=5), settings)
    assert mod.main(["--tenant-id", str(seed.tenant_id)]) == mod.EXIT_GREEN
    out = capsys.readouterr().out
    assert "多 3 行" in out
    assert "**不作判据**" in out

    # 反向：总数小于明细说的是上游没按预期应答，同样只能记「未实测」
    _wire(monkeypatch, db_session, _Index(_matching_rows(seed), count=0), settings)
    assert mod.main(["--tenant-id", str(seed.tenant_id)]) == mod.EXIT_GREEN
    assert "未实测" in capsys.readouterr().out


def test_an_unavailable_count_says_it_did_not_measure(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    seed = _seed(db_session, slug="countdown")
    index = _Index(
        _matching_rows(seed),
        count=len(seed.chunk_ids),
        fail_count=ConflictError("本仓措辞：count 回包不是行列表"),
    )
    _wire(monkeypatch, db_session, index, _settings(tmp_path))

    assert mod.main(["--tenant-id", str(seed.tenant_id)]) == mod.EXIT_GREEN
    captured = capsys.readouterr()
    assert "辅助计数不可用：ConflictError：本仓措辞：count 回包不是行列表" in captured.err
    assert "`count(*)` 没返回可用值" in captured.out


def test_drifts_beyond_the_cap_say_how_many_were_hidden(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """截断要明写：一份静默截尾的报告看起来就是「这一篇只有这几条问题」。"""
    seed = _seed(db_session, slug="longtail", chunk_count=mod.MAX_LISTED_DRIFTS + 3)
    rows = tuple(
        _row(seed, chunk_id, acl_version=777, principals=["user:1"]) for chunk_id in seed.chunk_ids
    )
    _wire(monkeypatch, db_session, _Index(rows, count=len(rows)), _settings(tmp_path))

    assert mod.main(["--tenant-id", str(seed.tenant_id)]) == mod.EXIT_NOT_GREEN
    out = capsys.readouterr().out
    assert "另有 3 条同类漂移未列出" in out
    assert out.count("- stale_acl chunk") == mod.MAX_LISTED_DRIFTS


# --------------------------------------------------------------------------
# 配置与连接自身的口径
# --------------------------------------------------------------------------


def test_build_context_never_reads_the_dot_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """对账回答的是「我现在连的这套什么状态」，`.env` 里躺着的是运行时那套地址。"""
    captured: dict[str, Any] = {}

    class _Spy:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

    monkeypatch.setattr(mod, "Settings", _Spy)
    mod.build_context(milvus_collection="kb_other")

    assert captured["_env_file"] is None
    assert captured["milvus_collection"] == "kb_other"
    # 负对照：默认口径真会去读 `.env`，漏传这个参数不会报错，只会静默换掉一套地址
    assert Settings.model_config.get("env_file") == ".env"


def test_open_connections_closes_only_what_it_opened(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """注入的会话若被顺手关掉，用例就得在「扫描刚跑完」那一刻重开一条才能接着断言。"""
    settings = _settings(tmp_path)
    index = _Index()

    made: list[str] = []
    marks: list[str] = []
    own_engine = create_engine("sqlite://")
    event.listen(own_engine, "checkin", lambda *_: marks.append("checkin"))
    event.listen(own_engine.pool, "close", lambda *_: marks.append("pool_close"))

    def _fake_create_engine(dsn: str) -> Engine:
        made.append(dsn)
        return own_engine

    monkeypatch.setattr(mod, "create_engine", _fake_create_engine)
    with mod.open_connections(settings, client=index) as (session, client):  # type: ignore[arg-type]
        assert client is index
        session.execute(select(1))

    assert made == [settings.mysql_sync_dsn]
    assert made[0].startswith("mysql+pymysql://")  # 同步驱动，与 services/indexing 同一边界
    assert marks == ["checkin", "pool_close"]

    #: 注入的会话所在引擎上，`checkin` 一次都不该出现
    injected: list[str] = []
    handler = _note(injected)
    event.listen(db_session.get_bind(), "checkin", handler)
    try:
        with mod.open_connections(
            settings,
            session=db_session,
            client=index,  # type: ignore[arg-type]
        ) as (session, _):
            assert session is db_session
            session.execute(select(1))
    finally:
        event.remove(db_session.get_bind(), "checkin", handler)
    assert injected == []


def _note(sink: list[str]) -> Any:
    def _handler(*_: Any) -> None:
        sink.append("checkin")

    return _handler
