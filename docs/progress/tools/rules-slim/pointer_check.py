"""Rules 精简阶段四的指针落点闸：按名点出去的「文件 + 小节」必须真的存在。

为什么单独立一支：`CLAUDE.md` 规矩 25 把活文档里的指针收窄成**路径 / 小节名 / 测试函数名**三种，
而这一族外迁（格 8 搬到 `progress/rules-readings/`、格 9 搬到 `.claude/skills/`）全部靠
「文件 + 小节名」这一种形状成立。**指空在 `make test` 里一个字都不红**——它只在有人真去回读
时才暴露，而那往往是下一次事故现场。`heading_check.py` 只管 rules 自己的 `###` 标题不消失，
管不到「别的文件按名字指向某个小节」这一侧。

形状（三版收窄，每一版是被一个具体假阳性逼的）：
- v1 连接词放宽到 12 字 ⇒ **散文里的引语**被当成指针，642 处报 368 处指空。
- v2 连接词收成白名单 + 小节名禁省略号/句号 ⇒ 184 处报 19 处，但逐条读下来 14 处仍是引语
  （`acl.md` 管的是「他能看什么」、`那节从「三条通道」改口为四条`）。
- v3 = 现版：**只认「X.md」…「Y」…节** 这种明示指针。代价说清——不带「节」尾词的写法会漏
  （如「`x.md` 的『Y』那句」），所以本闸的结论只在「指空」这一侧有效，**不能**读成
  「注入路径里的引用全查过了」。宽口径（不分尾词）的命中数一并打出来当召回对照。
- 小节名的匹配对象不只是 `###`：rules 与台账里大量「小节」其实是一个 `- **引导句**` 或段内
  加粗，所以候选集取「整行去掉 `#`、`*`、反引号、空白」，判据是**子串**。
  代价是「某行恰好含那几个字」也算落点存在——这是有意的宽松侧，本闸只抓**指空**（写错文件名、
  改名后没同步、搬走时把标题带走），不抓「指到但指得不准」。

用法：python3 docs/progress/tools/rules-slim/pointer_check.py [--quiet|--all]
退出码：0 无指空；1 至少一处。默认只看注入路径（rules / skills / CLAUDE.md），
`--all` 连外迁台账与 progress 一起看（那里的假阳性历史最高，单独读）。
# 2026-12-22 起本件的解析点已不成立：`.claude/rules/` 做了**按 paths 粒度的分片**（正文搬进
# 同目录 `X-NN.md`，母文件只留索引桩），而本件按「一份 rules = 一个文件」读单文件，直接跑会报
# **满屏假丢失**。分片后的对拍请用 `.claude/tools/context_rules_gate.py`（母 ∪ 片并集，基线 HEAD）。
# 本件保留不改，是因为它钉的是格 8 那次的基线 858a9a1，属那一轮的证据本体；引用它要带上这条限定。
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[4]
CONNECTOR = r"[^「」。；]{0,8}"
# 只认**明示的小节指针**：`X「Y」…节`。首版把全仓所有「」都当指针，结果是散文引语被误判
# （`acl.md` 管的是「他能看什么」、`那节从「三条通道」改口为四条`——那是引语不是标题），
# 19 处里 14 处是这一族。收窄成「后面跟着『…节』」才作数，代价是漏掉不带尾词的写法——
# 本仓活文档里的指针全部带尾词（规矩 25 的三种形状之一），故可接受。
TAIL = r"[^「」。；]{0,10}节"
POINTER = re.compile(rf"`([\w./\-~]+\.md)`{CONNECTOR}「([^」…\n]+)」{TAIL}")
SKILL_POINTER = re.compile(rf"`\.claude/skills/([\w\-]+)`{CONNECTOR}「([^」…\n]+)」{TAIL}")
INJECTED = [
    ROOT / "CLAUDE.md",
    *sorted((ROOT / ".claude/rules").glob("*.md")),
    *sorted((ROOT / ".claude/skills").glob("*/SKILL.md")),
]
LEDGERS = sorted((ROOT / "docs/progress").glob("*.md")) + sorted(
    (ROOT / "docs/progress/rules-readings").glob("*.md")
)


def headings_of(path: pathlib.Path) -> list[str]:
    """目标文件里所有可能被按名点到的字符串（标题 + 加粗引导句 + 普通行），去噪后做子串池。

    池里**额外放一份整篇折行版**：本仓的 markdown 是硬折行的，指针与被指的小节都会跨行
    （`「拆栈：同一份插值环境、网络残留与 healthy 之后的\\n  逐依赖真探针」`），只按行比就把
    这种完全能读通的指针判成指空。
    """
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    out = [
        ln.replace("#", "").replace("*", "").replace("`", "").replace(" ", "")
        for ln in text.splitlines()
    ]
    flat = text.replace("\n", "").replace("#", "").replace("*", "")
    out.append(flat.replace("`", "").replace(" ", ""))
    return out


def hit(sect: str, pool: list[str]) -> bool:
    """子串判定，方向是「指针 ⊆ 目标行」。两处刻意放宽：

    - 剥 `#`：有人把标题连 `##` 一起抄（`docs/api.md` 的「## 端点」那一节）。
    - 剥尾部的 `（…）`：有人在小节名后补一个限定括注（「生成半边的跨层规矩（P4 第二轮）」
      「静态挂载与 SPA fallback（P8 第一轮）」），而目标标题里没有那对括注。
      **只剥尾部**——中间的括注是名字的一部分，剥了会把不同小节并成同一个。
    """
    key = "".join(sect.split()).replace("`", "").replace("*", "").replace("#", "")
    variants = {key}
    m = re.match(r"^(.*?)（[^（）]*）$", key)
    if m:
        variants.add(m.group(1))
    return any(v and any(v in line for line in pool) for v in variants)


def resolve(target: str) -> pathlib.Path | None:
    name = pathlib.Path(target).name
    for cand in (
        ROOT / target,
        ROOT / ".claude/rules" / name,
        ROOT / "docs/progress/rules-readings" / name,
        ROOT / "docs/progress" / name,
    ):
        if cand.exists():
            return cand
    return None


def check_file(path: pathlib.Path) -> tuple[int, list[str]]:
    bad: list[str] = []
    text = path.read_text(encoding="utf-8")
    scanned = 0
    for m in SKILL_POINTER.finditer(text):
        scanned += 1
        name, sect = m.group(1), m.group(2)
        skill = ROOT / ".claude/skills" / name / "SKILL.md"
        if not skill.exists():
            bad.append(f"skill 不存在 .claude/skills/{name}/SKILL.md（小节「{sect}」）")
        elif not hit(sect, headings_of(skill)):
            bad.append(f"skill 小节指空 「{sect}」→ .claude/skills/{name}/SKILL.md")
    for m in POINTER.finditer(text):
        target, sect = m.group(1), m.group(2)
        if target.startswith(".claude/skills/"):
            continue
        scanned += 1
        dst = resolve(target)
        if dst is None:
            bad.append(f"指针路径不存在 {target}（小节「{sect}」）")
        elif not hit(sect, headings_of(dst)):
            bad.append(f"小节指空 「{sect}」→ {dst.relative_to(ROOT)}")
    return scanned, bad


LOOSE = re.compile(r"`([\w./\-~]+\.md)`[^「」。；]{0,8}「([^」…\n]+)」")


def main() -> int:
    quiet = "--quiet" in sys.argv[1:]
    files = INJECTED + (LEDGERS if "--all" in sys.argv[1:] else [])
    total = bad_all = loose = 0
    for f in files:
        loose += len(LOOSE.findall(f.read_text(encoding="utf-8")))
    for f in files:
        scanned, bad = check_file(f)
        total += scanned
        bad_all += len(bad)
        if bad or not quiet:
            print(f"{f.relative_to(ROOT)}: 指针 {scanned} 处 / 指空 {len(bad)} 处")
            for b in bad:
                print("   ", b)
    scope = "注入路径" if "--all" not in sys.argv[1:] else "注入路径 + 外迁台账"
    print(
        f"合计（{scope}）：{len(files)} 份 / 明示指针 {total} 处 / 指空 {bad_all} 处 / "
        f"宽口径召回对照 {loose} 处"
    )
    return 1 if bad_all else 0


if __name__ == "__main__":
    raise SystemExit(main())
