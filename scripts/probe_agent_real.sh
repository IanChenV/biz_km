#!/usr/bin/env bash
# 路线图任务 4 §9 第三条的人跑入口：真上游档的 agent 任务面基线。
#
# 为什么存在：那通命令第一次交回给人执行时被终端折了行，zsh 先报
# `Argument expected for the -m option`；第二次同样折行而 `--tiers` 整段掉出去，
# 于是探针按**默认全桩档**跑完并打出「四条自检全过」——一张绿表，零真调用。
# 本文件把那一通收成一条短命令，并在跑完之后**自己复核档位段有没有掉**。
#
# 退码三态原样透出（0 表配叫基线 / 1 跑成了但某问未成立 / 2 这一通没量到东西），
# 本文件加了第五枚成因：key 未取到，退 2。
#
# 凭据纪律（2026-12-24 改口，原句是「本文件**不读也不写 `.env`**，只判启动环境里那枚键」）：
# 默认档一字未动——仍只判**启动环境**里那枚键，且它不打印值。新增的是一条**显式授权**通路：
# 带 `PROBE_USE_DOTENV=1` 时本文件在 spawn **之前** source 仓内 `.env`。注键发生在子进程起来
# 之前，所以那枚键属于启动环境，探针世界件摘 import 期注入键那一刀（`kb/tools/launch_env.py`）
# 不会把它摘掉——这是本文件读文件、不是那条链读文件，摘键闸的语义一点没松。
# 改口的理由与射程边界记在 `docs/progress/p8-round3.md` 格 38。
set -uo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 2

# 只接受显式旗标；注键发生在 spawn 之前，故 key 属启动环境。
# `2>/dev/null` 不是掩盖失败：实测坏行会把值的一段打进 stderr（`BROKEN=one two three` →
# 「two: command not found」），而本文件的承诺是「不回显任何值」。失败由下面那道非空判据接住，
# 它比 shell 的报错说得更准（「键没落地」而不是「某行语法不对」）。
if [ "${PROBE_USE_DOTENV:-0}" = 1 ]; then
    if [ ! -f .env ]; then
        echo "PROBE_USE_DOTENV=1，但仓根没有 .env 这份文件（旗标只负责 source，不负责造文件）。" >&2
        exit 2
    fi
    set -a; . ./.env 2>/dev/null; set +a
    echo "凭据来源：仓内 .env（非终端 export）—— 本次为显式授权" >&2
fi

KEY=${DASHSCOPE_API_KEY:-}
if [ -z "$(printf %s "$KEY" | tr -d '[:space:]')" ]; then
    echo "DASHSCOPE_API_KEY 未导出，或它是空串/全空白（判据是去空白后的值，两种同样不能跑）。" >&2
    echo "取值请分两条命令贴，别写成一行的 \$( … )——取值段一折行就交回空串：" >&2
    echo "  read -rs DASHSCOPE_API_KEY; export DASHSCOPE_API_KEY" >&2
    echo "（那条从 stdin 读，口令不上命令行、不进 shell history。）" >&2
    echo "另一档：PROBE_USE_DOTENV=1 $0 —— 由本文件在 spawn 前 source 仓根的 .env（也不回显值）。" >&2
    exit 2
fi

UV=${UV:-uv}
ANCHOR=$(git rev-parse --short HEAD 2>/dev/null || echo unknown)
git diff --quiet HEAD 2>/dev/null || ANCHOR="${ANCHOR}+dirty"
OUT=${OUT:-"${TMPDIR:-/tmp}/agent-tasks-upstream-${ANCHOR}-$(date +%Y%m%d-%H%M%S).txt"}

echo "树锚 ${ANCHOR}；输出落 ${OUT}（本文件只 tee，读数是否抄进台账由人判）" >&2

# 2>&1 是有意的：python-dotenv 那句噪声会排在前面，与 VERDICT 一起留档才分得开谁说的。
"$UV" run python -m kb.tools.probe_agent_tasks \
    --tiers answer-key,upstream --compare-fixed "$@" 2>&1 | tee "$OUT"
CODE=${PIPESTATUS[0]}

# 档位段的机器复核。射程要说窄：**它只复核「档位段还在输出里」**，不复核「钱真的烧了」——
# key 有效但额度耗尽时表头照样印那三个字（那种失败由探针翻成退 2，走的是上一支）。
# 别把这一支读成「成本已核」，它与「上游确实被调用」是两件事（规矩 10）。
if [ "$CODE" -eq 2 ]; then
    echo "退 2：这一通没量到东西（成因在 stderr 那几句话里，四枚：旗标 / 配置 / 缺凭据 / 上游整体失败）。" >&2
elif ! grep -q "VERDICT" "$OUT"; then
    # 表根本没印出来：那是量具自己崩了（traceback 在上面），不是粘贴掉了档。
    # 这一支是 2026-12-23 现量到的**本文件自己的**一格顶码——混合档那通 RuntimeError
    # 被下一支念成「档位段又掉了」，把我们的 bug 说成用户粘错了。两格成因不许互顶（规矩 10）。
    echo "表没印出来（退码 ${CODE}）：上面是 traceback 还是别的东西？这是量具或环境的问题，不是档位掉了。" >&2
elif ! grep -q "按题计费" "$OUT"; then
    echo "表头里没有「按题计费」——档位段又掉了，这张表**不是**真上游读数，哪怕 VERDICT 说自检全过。" >&2
    echo "别把它的数抄进台账；重跑前先确认命令是一行。" >&2
    [ "$CODE" -eq 0 ] && CODE=1
fi

exit "$CODE"
