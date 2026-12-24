#!/usr/bin/env bash
# 路线图任务 4 §9 第三条的人跑入口：真上游档的 agent 任务面基线。
#
# 为什么存在：那通命令第一次交回给人执行时被终端折了行，zsh 先报
# `Argument expected for the -m option`；第二次同样折行而 `--tiers` 整段掉出去，
# 于是探针按**默认全桩档**跑完并打出「四条自检全过」——一张绿表，零真调用。
# 本文件把那一通收成一条短命令，并在跑完之后**自己复核档位段有没有掉**。
#
# 退码三态（0 表配叫基线 / 1 跑成了但某问未成立 / 2 这一通没量到东西）。
# **「第五枚成因」这个词只数脚本侧**：探针那四枚（旗标 / 配置 / 缺凭据 / 上游整体失败）住在
# `rules/agent-10.md`「退 2 有四枚成因」那条，本文件在它之外另加的两格（key 未取到、落盘不可用）
# **共用退 2 而各说一句**——不是把那四枚扩成六枚，别拿本文件去「修正」那条在册口径。
#
# **2026-12-24 四刀（前两刀收那格在册未裁项，后两刀是同日审查补的，载体用例
# `tests/test_shell_exit_codes.py`）**：
#
# 一、两枚**合法出口**从「表没印出来」复核的射程里显式摘出去。穷举下来「探针退 0 而没印表」只有
#     `--help` 与 `--json` 两枚出口，而它们都是合法出口：argparse 在 `main` 第一句就打帮助并
#     SystemExit(0)，`--json` 的 return 排在 `render_tiers` 之前——**一张真烧了钱、自检全过的表
#     经本文件同样无 VERDICT**，此前会被念成「量具或环境的问题」。改前它还要先撞凭据门（读一眼
#     怎么用得先有 key），改后 help 在门之前透传。`--json` 的复核判据换成 JSON 体里在册的键
#     （键集由 `test_the_json_exit_carries_the_registered_keys_and_no_verdict_line` 现量并钉住）。
# 二、那一支的**翻码方向裁成 2 而不是 1**：「量具自己崩了」= 这一通没量到东西 = 2，
#     而 1 说的是「跑成了但某问未成立」——把两者折进一枚码，下一位就得重跑一遍才知道是哪一种。
#     探针原码仍在话术里点名（翻码不等于顶码，规矩 10）。「表印全了而档位段掉了」那第三支**不动**：
#     它是跑成了而表不配叫基线，仍是 1。
# 三、**落盘失败不再被借给「量具坏了」**：`PIPESTATUS[1]` 单独取，`tee` 写不进去时（OUT 指到不存在的
#     目录，格 31 §15 的 TMPDIR 现量同族）单独一句点名 OUT，判据本身不作数（那份件不可信）。
# 四、**旗标语法钉死在 python 侧**：探针的 parser 改为 `allow_abbrev=False`。本文件那两枚 `case` 按
#     **字面量**认合法出口，而 argparse 默认收前缀缩写——`--jso` 会真出一张烧钱的 JSON 表而这里认不出
#     它，于是念成量具坏了。等式「case 扫的串 = parser 接受的旗标」由
#     `test_the_parser_refuses_abbreviated_flags_so_the_shell_scan_covers_the_grammar` 钉。
#
# 凭据纪律（2026-12-24 改口，原句是「本文件**不读也不写 `.env`**，只判启动环境里那枚键」）：
# 默认档一字未动——仍只判**启动环境**里那枚键，且它不打印值。新增的是一条**显式授权**通路：
# 带 `PROBE_USE_DOTENV=1` 时本文件在 spawn **之前** source 仓内 `.env`。注键发生在子进程起来
# 之前，所以那枚键属于启动环境，探针世界件摘 import 期注入键那一刀（`kb/tools/launch_env.py`）
# 不会把它摘掉——这是本文件读文件、不是那条链读文件，摘键闸的语义一点没松。
# 改口的理由与射程边界记在 `docs/progress/p8-round3.md` 格 38。
set -uo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 2

# 调用式的注入缝：默认走 uv，用例递一枚假 uv 进来复核下面三支分派（零网络、零真探针）。
UV=${UV:-uv}

# 合法出口一：help 在**凭据门与落盘之前**透传离开。
# 它不是一通读数，所以既不 source `.env`、不判 key、也不写 OUT。
for _arg in "$@"; do
    case "$_arg" in
        -h | --help)
            "$UV" run python -m kb.tools.probe_agent_tasks "$@"
            exit $?
            ;;
    esac
done

# 合法出口二：`--json` 换判据，不换射程（下面两支各问一次，仍分开答）。
WANT_JSON=0
for _arg in "$@"; do
    case "$_arg" in
        --json) WANT_JSON=1 ;;
    esac
done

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

ANCHOR=$(git rev-parse --short HEAD 2>/dev/null || echo unknown)
git diff --quiet HEAD 2>/dev/null || ANCHOR="${ANCHOR}+dirty"
OUT=${OUT:-"${TMPDIR:-/tmp}/agent-tasks-upstream-${ANCHOR}-$(date +%Y%m%d-%H%M%S).txt"}

echo "树锚 ${ANCHOR}；输出落 ${OUT}（本文件只 tee，读数是否抄进台账由人判）" >&2

# 2>&1 是有意的：python-dotenv 那句噪声会排在前面，与 VERDICT 一起留档才分得开谁说的。
"$UV" run python -m kb.tools.probe_agent_tasks \
    --tiers answer-key,upstream --compare-fixed "$@" 2>&1 | tee "$OUT"
# 两枚退码必须写在**同一句赋值**里取：`PIPESTATUS` 会被前一句赋值自己重置成单元素，
# 于是分开写第二枚就是 `${PIPESTATUS[1]: unbound variable}`——配 `set -u` 直接终止脚本，
# 交回的是 shell 的 1 而不是本文件的任何一档（与 格 38 §6 第 4 条那一发同族——那里是一枚变量
# 紧跟全角逗号被并进变量名，这里是数组下标越界，两种都会把终止点挪到 `exit` 之前：
# **终止点落在末行 exit 之前，脚本自己的退码根本没机会用上**）。这一发是本批改动的现量自抓。
# tee 的退码也绝不许省：只读 [0] 会让「落盘失败」被下一支念成「量具坏了」——两种坏法
# （查目录权限 / 查 traceback）共用一支就是规矩 10 说的那件事。
CODE=${PIPESTATUS[0]} TEE_CODE=${PIPESTATUS[1]}

# 档位段的机器复核。射程要说窄：**它只复核「档位段还在输出里」**，不复核「钱真的烧了」——
# key 有效但额度耗尽时表头照样印那三个字（那种失败由探针翻成退 2，走的是上一支）。
# 别把这一支读成「成本已核」，它与「上游确实被调用」是两件事（规矩 10）。
# 两枚判据各按出口取载体：表格出口是 stdout 里的中文锚串与 VERDICT 行，JSON 出口是体里那枚在册键。
if [ "$WANT_JSON" -eq 1 ]; then
    # 「跑成了而档位段掉了」那第三支同样换了载体，否则它对 `--json` 恒假（键名不在场 = 永不翻 1，
    # 那就是把一次桩读数放过去）。两枚 grep 之间是「表成形」与「表点了真上游档」两问，不许合一。
    # 四枚 grep 一律带 `-s`：OUT 没落成时 grep 自己那句「No such file」会排在上面这些归因**之前**，
    # 于是第三方的一句话被我方的判定借用（格 31 §10 记过同族：stderr 首行可能是第三方的）。
    grep -Esq '"upstream_measured"[[:space:]]*:' "$OUT"
    PRINTED=$?
    grep -Esq '"upstream_measured"[[:space:]]*:[[:space:]]*true' "$OUT"
    CLAIMED=$?
    MISSING_HINT='"upstream_measured": true'
else
    grep -sq "VERDICT" "$OUT"
    PRINTED=$?
    grep -sq "按题计费" "$OUT"
    CLAIMED=$?
    MISSING_HINT='表头里的「按题计费」'
fi

if [ "$CODE" -eq 2 ]; then
    echo "退 2：这一通没量到东西（成因在 stderr 那几句话里，四枚：旗标 / 配置 / 缺凭据 / 上游整体失败）。" >&2
elif [ "$TEE_CODE" -ne 0 ]; then
    # 2026-12-24 审查补的一格：`tee` 自己失败（OUT 指到不存在的目录——格 31 §15 的 TMPDIR
    # 现量就是同族）此前不判，于是正文读空 → 落下一支被念成「量具坏了」。位置排在 PRINTED 之前
    # 是有意的：**盘上那份件压根不可信**，此时「表在不在」与「档位段掉没掉」都判不准。
    echo "落盘失败：OUT 那个路径写不进去（tee 退 ${TEE_CODE}），见 ${OUT}。" >&2
    echo "  不按表判——正文可能已经丢了。这是环境的一格（目录存在且可写吗），不是量具崩了。" >&2
    CODE=2
elif [ "$PRINTED" -ne 0 ]; then
    # 表根本没印出来：那是量具自己崩了（traceback 在上面），不是粘贴掉了档。
    # 这一支是 2026-12-23 现量到的**本文件自己的**一格顶码——混合档那通 RuntimeError
    # 被下一支念成「档位段又掉了」，把我们的 bug 说成用户粘错了。两格成因不许互顶（规矩 10）。
    echo "表没印出来（探针原码 ${CODE}）：上面是 traceback 还是别的东西？这是量具或环境的问题，不是档位掉了。" >&2
    # 翻成 2 的裁决（2026-12-24）：1 说的是「跑成了但某问未成立」，而这一跑**压根没有读数**，
    # 与「量到但不达标」共码会让下一位重跑一遍才知道是哪一种。原码在上一行已点名，不改判据本身。
    echo "  这一支把退码翻成 2（原码 ${CODE} 已在上一行点名）：量具坏了 = 没跑成，不是跑成了而有问未成立。" >&2
    CODE=2
elif [ "$CLAIMED" -ne 0 ]; then
    echo "读数里没有${MISSING_HINT}——档位段又掉了，这张表**不是**真上游读数，哪怕自检说全过。" >&2
    echo "别把它的数抄进台账；重跑前先确认命令是一行。" >&2
    [ "$CODE" -eq 0 ] && CODE=1
fi

exit "$CODE"
