"""仓内 shell 件里「那句话被 shell 自己吃掉」两形状的闸（2026-12-24 P8 第三轮 格 39-d）。

为什么是一枚而不是两枚：两族在同一天各长一次，载体都是 `scripts/probe_agent_real.sh`，
而**第一发跑通不代表第二发不会长回来**（格 38 §7 立这枚候选时点名的就是这件事）。
分两枚钉的坏法很具体：改了反引号那一支的人没有理由去跑另一支，于是闸红一半、绿一半，
读者按「绿的那半」把整条口径当成已通过。

两形状与各自当年那发现场（**都不落盘，只作构造输入**）：

- **形状 A：双引号串里的反引号是命令替换**。现场是失败提示里那句 ``echo "…不读 `.env`…"``——
  它报了一句「`.env`: command not found」并把那句话里的文件名**吃掉**。它只在退 2 那两支可见，
  真上游那一支跑到底永远打印不到（⇒ 立了「外壳的失败提示必须单独跑一遍失败档」那条判据）。
- **形状 B：`$VAR` 紧跟非 ASCII**。现场是 `echo "表没印出来（退码 $CODE）：…"`——bash 3.2 在
  **UTF-8 locale** 下把全角括号**并进变量名**（方向与「非 UTF-8 才会炸」的直觉相反），
  `set -u` 当场终止，而终止点在末行 `exit "$CODE"` **之前**，于是脚本交出的是 shell 的 1
  而不是它自己的退码。口径正文在 `rules/evaluation-03.md` 末段「同族一条 shell 侧事实」。

**注释行按设计排除，且这是判据的一部分而不是漏洞**：本仓 shell 件的注释大量用反引号包文件名，
而形状 B 的两处已知命中全在 `ci.yml` 陈述该坑自己的注释里（正对照，不是待修项）。
把注释也算进去等于让闸恒红，恒红的闸下一轮就被人心里跳过——所以这里配一发**断注释不被 flag**
的用例，让「排除」这件事本身有牙齿。

**防退化那一发不是礼仪件**（`test_the_file_set_is_not_silently_empty`）：glob 写错或目录改名时，
「扫到零文件」在断言上表现为「零命中 = 通过」，于是闸恒真而 CI 全绿——本仓 格 37 已经为
登记表退化立过同族用例，这里沿用同一条判据形状。
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
#: 扫的文件集。刻意**不用** `**/*.sh` 之外再加 yml 的递归——本仓 shell 件只有这两处来源：
#: 人跑外壳（`scripts/`）与 runner 内联脚本（`.github/workflows/*.yml`）。
FILE_GLOBS = ("scripts/**/*.sh", ".github/workflows/*.yml")

#: 双引号串内含反引号（单行；跨行串在 shell 里是另一件事，不在本格射程）
BACKTICK_IN_DOUBLE_QUOTE = re.compile(r'"[^"\n]*`')
#: 不带花括号的变量插值紧跟任意非 ASCII（全角标点、汉字、破折号都算，故比列几枚标点宽）
BARE_VAR_BEFORE_NON_ASCII = re.compile(r"\$[A-Za-z_][A-Za-z0-9_]*[^\x00-\x7f]")


def scan_text(text: str) -> list[tuple[int, str, str]]:
    """判据本体：返回 `(行号, 形状名, 命中串)`。注释行跳过——见模块 docstring。"""
    hits: list[tuple[int, str, str]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        for name, pattern in (
            ("backtick-in-double-quote", BACKTICK_IN_DOUBLE_QUOTE),
            ("bare-var-before-non-ascii", BARE_VAR_BEFORE_NON_ASCII),
        ):
            for m in pattern.finditer(line):
                hits.append((lineno, name, m.group(0)))
    return hits


def scan_repo(files: list[Path]) -> list[str]:
    """判据本体：返回「文件 + 形状 + 命中」的可读列表（跨文件汇总，供断言与报错共用）。"""
    return [
        f"{f} 第 {lineno} 行 [{name}]：{snippet!r}"
        for f in files
        for lineno, name, snippet in scan_text(f.read_text(encoding="utf-8"))
    ]


def _files() -> list[Path]:
    out: list[Path] = []
    for glob in FILE_GLOBS:
        out.extend(sorted(REPO.glob(glob)))
    return out


def test_the_file_set_is_not_silently_empty() -> None:
    """防退化：glob 一旦扫不到任何文件，本闸就恒真。先把「扫到了」钉住。"""
    files = _files()
    assert files, f"两形状判据扫到零文件（FILE_GLOBS 已失效）：{FILE_GLOBS}"
    assert any(f.name.endswith(".sh") for f in files), "人跑外壳那族不在文件集里"
    assert any(f.suffix == ".yml" for f in files), "runner 内联脚本那族不在文件集里"


def test_no_shell_line_carries_either_shape() -> None:
    bad = scan_repo(_files())
    assert not bad, (
        "这些行会被 shell 自己改写或被终止，交回给人的那句话不再是那句话：\n" + "\n".join(bad)
    )


def test_both_shapes_have_teeth_on_the_two_real_findings() -> None:
    """反向对照：拿当年那两发现场（构造输入，不改真文件）断**它们必须被抓到**。

    没有这一发，「今天零命中」既可能是干净也可能是判据写歪——两者在断言上逐字同形。
    """
    caught_a = scan_text('    echo "另一档：不读 `.env` 的那个键要显式导出。" >&2')
    assert [n for _, n, _ in caught_a] == ["backtick-in-double-quote"], caught_a

    caught_b = scan_text('    echo "表没印出来（退码 $CODE）：上面是 traceback 吗？" >&2')
    assert [n for _, n, _ in caught_b] == ["bare-var-before-non-ascii"], caught_b


def test_the_fixed_forms_are_not_flagged() -> None:
    """修法的形状不能被自己的判据抓回去，否则下一位会改成第三种写法。"""
    fixed = "\n".join(
        [
            '    echo "另一档：PROBE_USE_DOTENV=1 由本文件在 spawn 前 source 仓根的 .env。" >&2',
            '    echo "表没印出来（退码 ${CODE}）：上面是 traceback 还是别的东西？" >&2',
        ]
    )
    assert scan_text(fixed) == []


def test_comment_lines_are_out_of_scope_by_design() -> None:
    """排除注释是**裁决**而不是漏网：陈述坑的注释必须不被 flag，否则闸恒红。

    本仓 shell 件的注释大量用反引号包文件名，而形状 B 的两处已知命中
    （`.github/workflows/ci.yml` 里那两句「这个坑长什么样」）正落在注释里。
    """
    comment = "\n".join(
        [
            '# 双引号串里的反引号是命令替换：echo "看 `.env`" 会被 shell 执行。',
            r"# bash 3.2 + UTF-8 下 `$code，` 报 unbound（`${code}` 才安全）。",
        ]
    )
    assert scan_text(comment) == []
