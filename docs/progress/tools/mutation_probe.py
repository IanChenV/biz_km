"""变异复验量具：改一处锚 → 跑点名文件 → `cp` 回拷还原 → 校验 git 干净。

    uv run python docs/progress/tools/mutation_probe.py M10

**为什么要有正对照与还原自检**（本册 §4 与格 22 §7 的三条教训长在这件里）：

1. **「跑完了并还原」不等于「跑过」**——M2 那一通交回 `退码 4` + `no tests ran`，
   而同一行照样打印「已还原 True」。所以本件**不看退出码看摘要行**，并把 passed+failed
   之和与点名文件的格数对上（对不上就是压根没跑到判据）。
2. **锚点必须唯一**：`count(old) != 1` 直接退 3，不跑测试。
   格 3 那次是 `count == 1` 自检拦住了 `handle_tool_errors=False` 在同文件出现两次的靶点。
3. **还原用 `cp` 回拷而不用 `git checkout --`**：后者会把该文件里**本批未提交的真改动**一起吃掉。
4. **变异要挑「能跑完的那一种坏法」**：M11 若把 `acquire(blocking=False)` 换成 `acquire()`，
   第二个人会**等锁**而不是拿 409，于是那一发永不返回——读者看到的是 timeout 而不是 red。

靶点写死在本文件的 `CASES` 里，因此**每次改动源码后必须复验锚还在**（退 3 即锚已移位，
不是「没有回归」）。新增靶点的正确做法是加一条 `CASES` 并**同时**把读数抄进对应轮次台账，
台账里那行要带「它否证哪一种写法」——只登记「红了几发」的读数没有下一位可用的信息。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]

# (源文件, 原锚, 变异后, 点名文件, 该组点名文件的未变异格数)
CASES: dict[str, tuple[str, str, str, list[str], int]] = {
    # B 段（格 22 §4）的四枚靶点在 B 提交当时锚在 `api/chat.py` / `wiring.py`，
    # 那四通只在本册 §4 逐通抄录、还原后即失效，故不回收进本件——**在册的缺口**见格 22 §10。
    "M10": (
        "src/kb/services/mcp/reads.py",
        "env_keys=() if env is None else tuple(sorted(env)),",
        "env_keys=() if env is None else tuple(sorted(env.values())),",
        ["tests/test_api_mcp.py", "tests/test_mcp_reads.py"],
        41,
    ),
    "M11": (
        "src/kb/services/mcp/ledger.py",
        "        slot = self._probe_locks.get(server)\n",
        "        slot = threading.Lock() if server in self._probe_locks else None\n",
        ["tests/test_api_mcp.py"],
        22,
    ),
    "M12": (
        "src/kb/services/agent/mcp.py",
        '    return row.startswith(mcp_tool_name(server, ""))\n',
        "    return row.startswith(server)\n",
        ["tests/test_agent_mcp.py", "tests/test_mcp_reads.py"],
        51,
    ),
}


def _sh(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=REPO, capture_output=True, text=True)


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in CASES:
        print(f"用法：mutation_probe.py {{{'|'.join(CASES)}}}")
        return 2
    key = sys.argv[1]
    rel, old, new, files, expected = CASES[key]
    target = REPO / rel
    backup = Path(f"/tmp/mutation_probe_{key}.bak")
    backup.write_bytes(target.read_bytes())
    text = target.read_text(encoding="utf-8")
    hits = text.count(old)
    if hits != 1:
        print(f"{key} 锚点自检失败：{rel} 里命中 {hits} 次，应为 1 次（未跑测试，源文件未动）")
        return 3
    try:
        target.write_text(text.replace(old, new), encoding="utf-8")
        print(f"{key} 已注入 {rel}")
        done = _sh("uv", "run", "pytest", "-q", *files)
        summary = [ln for ln in done.stdout.splitlines() if " passed" in ln or " failed" in ln]
        print(
            "退码", done.returncode, "| 摘要", summary[-1] if summary else "**无摘要行 = 没跑到**"
        )
        reds = [ln for ln in done.stdout.splitlines() if ln.startswith(("FAILED", "ERROR"))]
        for line in reds:
            print("  红：", line[:170])
        # 格数对账：passed + failed 必须等于点名文件的未变异格数，否则是**没跑到**而不是「全绿」。
        nums = (
            [int(n) for n in re.findall(r"(\d+) (?:passed|failed|error)", summary[-1])]
            if summary
            else []
        )
        got = sum(nums)
        verdict = (
            "对得上" if got == expected else f"**对不上（应为 {expected}）—— 可能压根没跑到判据**"
        )
        print(f"跑到的格数 {got} / 期望 {expected} ⇒ {verdict}")
    finally:
        target.write_bytes(backup.read_bytes())
        print("已还原", _sh("git", "diff", "--quiet", "--", rel).returncode == 0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
