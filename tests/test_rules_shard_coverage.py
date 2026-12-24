"""主题 ↔ 片内 `paths:` 的覆盖闸（2026-12-24 P8 第三轮 格 37）。

为什么立这一发而不是补那一句改口：2026-12-24 格 36 §11 现量到一格错配——CI 的口径正文住在
`evaluation-03.md`，而 `.github/workflows/**` 当初被分片算法摊进了 `evaluation-07.md`，那片正文
对 CI **一个锚都没有**。于是「改 `ci.yml` 时注入的是索引 + 一份不讲 CI 的片」，而四道分片闸
（`.claude/tools/context_rules_gate.py` 的 A/B/C/D）逐条确认抓不住它：A 只比母桩 `paths:` 与基线，
B/C 判正文与标题守恒，D 判小节名指针落点——**没有一条判「这片声明的路径，这片正文认不认」**。
`context_rules_gate.py` 自己的 A 档 docstring 就写着「抓不住片自己的 paths（那是分片算法的产物）」。
那一格是靠**顺着改口摸到的**，所以另一半必须是闸。

三条不变式（按方向分，缺一方向就只剩一半牙齿）：

1. **空挂**（`test_no_piece_hangs_a_topic_path_it_never_anchors`）：一片声明了某主题的路径，
   正文必须至少出现一枚该主题的锚。抓的是 `evaluation-07.md` 那一格——声明了却讲不出这件事。
2. **漏挂**（`test_no_piece_anchors_a_topic_without_declaring_it`）：一片正文出现
   **两枚以上**该主题的锚，
   就必须声明该路径。抓的是反方向：口径住在这里而路径命中时它不回来。阈值取 2 而不是 1 的理由见
   `_TOPICS` 那条注释——顺带提及与承载口径是两件事，按 1 判会让登记表红在无关片上。
3. **路由**（`test_mother_routes_each_declared_topic_to_a_compliant_piece`）：母桩是索引桩（正文只有
   分片索引），所以它声明某主题路径时**不要求自己有锚**——但要求它点名至少一枚合规片。否则「命中母桩」
   只换来一张没有出口的地图。

第四发（`test_the_three_judgements_have_teeth`）是反向对照：三条判据各自喂一份**构造的**坏输入，
断它必须红。这条不是礼仪件——本仓「正向判据必须配反向对照」的口径在 `.claude/rules/agent-10.md`
「结构闸一族」那条，而它自己就是靠一发假绿学到的：正向跑绿不等于判据在坏输入上会红。

**刻意不做的一件事**：不把「每条 `paths:` 都得在正文有锚」泛化到全表。2026-12-24 现量过：
按 147 份册/片、823 条声明统计，零锚的是 **112 条（约 13%）**，头部是
`evaluation-07.md` 20 条里 19 条零锚——那是分片算法把母桩 paths 整份抄给每一片的产物，
不是谁的错。按它判硬闸等于把一次算法决定摊成 112 处待修，于是本闸只在**登记表点名的主题**上判，
登记表按「改这条路时真正要读的那份口径住哪」筛，人工裁决一次、闸守住它不散架。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

RULES_DIR = Path(__file__).resolve().parents[1] / ".claude" / "rules"
#: 片的文件名形状：`<册>-<两位>`（母桩不带后缀，走另一条判据）
PIECE_RE = re.compile(r"^[\w./\-~]+-\d{2}$")
FRONT_RE = re.compile(r"^---\n(.*?)\n---\n", re.S)

#: 漏挂阈值。**取 2 是实测出来的**：首版把 CI 锚表写成含裸 `runner`，于是
#: `workers-02/04/05/06/10.md` 与 `agent-10.md` 各命中 2 枚——那些命中全是
#: `runner.run_once` / `_task_runner` 这类**我方 job runner 对象**，与 GitHub runner 无关。
#: 一个词的射程能把闸红在八份无关片上，所以锚表只收「说这条通路」的字面量，且阈值取 2。
ANCHOR_THRESHOLD = 2


class _Topic:
    """一枚主题 = 一条路径前缀 + 一组锚。

    前缀而不是枚举 glob：片里有人写 `.github/workflows/**`（分片算法从母桩抄下来的那枚），
    有人写 `.github/workflows/ci.yml`（`environment-07.md` 里按交付面自己声明的那枚），
    两者是同一件事的两种写法。若按「登记表列出的 glob 字面值」逐字比，`ci.yml` 那枚会被读成
    「这片没声明 CI」——于是闸红在一件其实已经做了的事上，而红在无关形状上的闸下一轮就被人心跳过。
    """

    def __init__(self, name: str, prefix: str, anchors: tuple[str, ...]) -> None:
        self.name = name
        self.prefix = prefix
        self.anchors = anchors

    def declares(self, paths: tuple[str, ...]) -> bool:
        return any(p.startswith(self.prefix) for p in paths)

    def count(self, body: str) -> int:
        return sum(body.count(a) for a in self.anchors)


_TOPICS = (
    _Topic(
        name="CI 那一族",
        prefix=".github/workflows",
        anchors=("ci.yml", "workflow_dispatch", ".github/workflows", "Actions",
                 "gate-teeth", "run-integration-mysql"),
    ),
)


def _read(path: Path) -> tuple[tuple[str, ...], str]:
    text = path.read_text(encoding="utf-8")
    m = FRONT_RE.match(text)
    if not m:
        return (), text
    return tuple(re.findall(r'"([^"]+)"', m.group(1))), text[m.end():]


def _pieces() -> list[tuple[str, tuple[str, ...], str]]:
    out = []
    for p in sorted(RULES_DIR.glob("*.md")):
        if not PIECE_RE.match(p.stem):
            continue
        paths, body = _read(p)
        out.append((p.name, paths, body))
    return out


def _mothers() -> list[tuple[str, tuple[str, ...], str]]:
    out = []
    for p in sorted(RULES_DIR.glob("*.md")):
        if PIECE_RE.match(p.stem):
            continue
        paths, body = _read(p)
        out.append((p.name, paths, body))
    return out


def empty_hangs(topic: _Topic, pieces: list[tuple[str, tuple[str, ...], str]]) -> list[str]:
    """判据本体：声明了主题路径而正文零锚的片名。"""
    return [name for name, paths, body in pieces
            if topic.declares(paths) and topic.count(body) == 0]


def missed_decls(topic: _Topic, pieces: list[tuple[str, tuple[str, ...], str]]) -> list[str]:
    """判据本体：正文锚数达阈而未声明主题路径的片名。"""
    return [name for name, paths, body in pieces
            if not topic.declares(paths) and topic.count(body) >= ANCHOR_THRESHOLD]


def unrouted_mothers(topic: _Topic, mothers: list[tuple[str, tuple[str, ...], str]],
                     compliant: set[str]) -> list[str]:
    """判据本体：声明了主题路径、却没在索引里点名任何一枚合规片的母桩。"""
    return [name for name, paths, body in mothers
            if topic.declares(paths) and not any(c in body for c in compliant)]


def test_the_topic_registry_still_binds_to_something() -> None:
    """登记表不许退化成空判据：每枚主题今天都得有至少一枚「声明且带锚」的合规片。

    这一发挡的是最静默的一种坏法——锚串被改词、路径被改名，于是前三条判据同时恒真
    （没有片声明主题 ⇒ 空挂为零；没有片带锚 ⇒ 漏挂为零），而 CI 从没被谁守过。
    """
    pieces = _pieces()
    for topic in _TOPICS:
        ok = [n for n, p, b in pieces if topic.declares(p) and topic.count(b) > 0]
        assert ok, f"主题「{topic.name}」的登记表已零绑定：没有任何片既声明它的路径又带它的锚"


def test_no_piece_hangs_a_topic_path_it_never_anchors() -> None:
    for topic in _TOPICS:
        bad = empty_hangs(topic, _pieces())
        assert not bad, (
            f"这些片声明了「{topic.name}」的路径却正文零锚，命中它等于注入一份不讲这件事的片：{bad}"
        )


def test_no_piece_anchors_a_topic_without_declaring_it() -> None:
    for topic in _TOPICS:
        bad = missed_decls(topic, _pieces())
        assert not bad, (
            f"这些片正文承载「{topic.name}」的口径而没声明路径，改这条通路时它们不会回来：{bad}"
        )


def test_mother_routes_each_declared_topic_to_a_compliant_piece() -> None:
    pieces = _pieces()
    for topic in _TOPICS:
        compliant = {n for n, p, b in pieces if topic.declares(p) and topic.count(b) > 0}
        bad = unrouted_mothers(topic, _mothers(), compliant)
        assert not bad, f"这些母桩声明了「{topic.name}」而索引指不到任何合规片：{bad}"


def test_the_three_judgements_have_teeth() -> None:
    """反向对照：三条判据各喂一份构造的坏输入，断它必须红（不落盘、不改真文件）。"""
    topic = _TOPICS[0]
    a_path, b_path = ".github/workflows/**", ".github/workflows/ci.yml"
    anchor = topic.anchors[0]

    # 空挂：声明而零锚 红；声明而带锚 不红
    assert empty_hangs(topic, [("x-01.md", (a_path,), "与本主题无关的正文")]) == ["x-01.md"]
    assert empty_hangs(topic, [("x-01.md", (a_path,), f"这里说了 {anchor}")]) == []

    # 漏挂：带足锚而不声明 红；只有一枚顺带提及 不红（阈值那一格也得是判据的一部分）
    assert missed_decls(topic, [("x-02.md", ("src/other/**"), f"{anchor} 与 workflow_dispatch")]) \
        == ["x-02.md"]
    assert missed_decls(topic, [("x-02.md", ("src/other/**"), f"{anchor} 单独一枚")]) == []

    # 路由：母桩声明而索引指不到合规片 红；索引点名了 不红
    assert unrouted_mothers(topic, [("x.md", (b_path,), "索引里没有片名")], {"y-01.md"}) == ["x.md"]
    assert unrouted_mothers(topic, [("x.md", (b_path,), "见 `y-01.md` 那一片")], {"y-01.md"}) == []


@pytest.mark.parametrize("name", ["evaluation-03.md", "environment-07.md"])
def test_the_two_ci_carrying_pieces_stay_declared(name: str) -> None:
    """今天承载 CI 口径的两枚片按名钉住：把它们的路径声明改掉是一次**重新裁决**，不是顺手清理。

    上一条是通用判据，这一条是按名点名的锚——通用判据在「两片都被删掉声明」时会恒真
    （没有声明就没有空挂也没有路由对象），只有按名钉才分得开「口径搬走了」与「口径被删了」。
    """
    topic = _TOPICS[0]
    paths, body = _read(RULES_DIR / name)
    assert topic.declares(paths), f"{name} 不再声明 CI 路径，先回答「CI 的口径现在住哪份片」"
    assert topic.count(body) >= ANCHOR_THRESHOLD, f"{name} 的 CI 锚少于 {ANCHOR_THRESHOLD} 枚"
