"""Rules 精简格 8 的小节名对拍：外迁不得让被按名引用的小节标题消失。

为什么要这一道：`CLAUDE.md` 与别的 rules 册是按**小节名**互相指点的（规矩 25 只允许
路径 / 小节名 / 测试函数名三种指针），所以「把正文搬走但把标题留在 rules 里」是这一族
唯一合法的形状。标题一旦消失，指针就指空，而那在 `make test` 里一个字都不红。

PROTECTED 来自一次入站引用扫描（谁被谁按名点名），不是随手列的名单。

用法：python3 docs/progress/tools/rules-slim/heading_check.py [acl.md ...]
# 2026-12-22 起本件的解析点已不成立：`.claude/rules/` 做了**按 paths 粒度的分片**（正文搬进
# 同目录 `X-NN.md`，母文件只留索引桩），而本件按「一份 rules = 一个文件」读单文件，直接跑会报
# **满屏假丢失**。分片后的对拍请用 `.claude/tools/context_rules_gate.py`（母 ∪ 片并集，基线 HEAD）。
# 本件保留不改，是因为它钉的是格 8 那次的基线 858a9a1，属那一轮的证据本体；引用它要带上这条限定。
"""
import pathlib
import subprocess
import sys

BASE_COMMIT = "858a9a1"  # Rules 精简格 7 收尾，即格 8 的移前树
ROOT = pathlib.Path(__file__).resolve().parents[4]
RULES = ROOT / ".claude/rules"

PROTECTED = {
    "http-entry.md": [
        "作业进度读端",
        "授权写端",
        "散文不写端点总数",
        "文档读端一族与软删",
        "第一个带请求体的写端点",
        "第一个查询侧端点",
        "问答历史读端一族",
        "问答流式端点",
        "静态挂载与 SPA fallback",
    ],
    "migrations.md": [
        "0006 之后的库形状",
        "0007 之后的库形状",
        "ENUM 的取值序不在等价比对的射程内",
        "迁移与模型的一致性怎么证",
    ],
    "model-access.md": [
        "串链真栈上的档位读数",
        "模型失败控制只有一个入口",
        "读侧两个消费点已落地",
    ],
    "workers.md": ["PARSE 只写内容列", "一跳一份", "结算有四条通道"],
    "generation.md": ["会话历史回灌"],
    "ingest.md": ["仍未落的", "激活只写两列"],
    "indexing.md": ["逐跳谓词竞态的真库读数"],
    "auth-roster.md": ["自建登录与服务端会话", "名册写端一族"],
}


def heads_of_git(name: str) -> list[str]:
    out = subprocess.run(
        ["git", "show", f"{BASE_COMMIT}:.claude/rules/{name}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [ln.lstrip("#").strip() for ln in out.splitlines() if ln.startswith("### ")]


def heads_of_disk(name: str) -> list[str]:
    path = RULES / name
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    return [ln.lstrip("#").strip() for ln in text.splitlines() if ln.startswith("### ")]


def main() -> int:
    names = sys.argv[1:] or sorted(p.name for p in RULES.glob("*.md"))
    bad = 0
    for name in names:
        old = heads_of_git(name)
        new = heads_of_disk(name)
        dropped = [h for h in old if h not in new]
        added = [h for h in new if h not in old]
        missing_prot = [h for h in PROTECTED.get(name, []) if not any(h in n for n in new)]
        bad += len(dropped) + len(missing_prot)
        print(
            f"{name}: 原 {len(old)} 节 / 现 {len(new)} 节 / 消失 {len(dropped)} / "
            f"新增 {len(added)} / 受保护仍缺 {len(missing_prot)}"
        )
        for h in dropped[:10]:
            print("   消失:", h[:90])
        for h in added[:10]:
            print("   新增:", h[:90])
        for h in missing_prot:
            print("   受保护缺失:", h[:90])
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
