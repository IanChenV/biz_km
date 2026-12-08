"""token 估算：`Chunk.token_count` 与切块预算的唯一口径（ESTIMATOR_V1）。

为什么是估算而不是真分词：本机没有 Qwen 词表（`tiktoken_ext` 只注册了 `openai_public`），
`dashscope` 侧唯一的计数入口是 `client.tokenization.count`，它是**逐条远程 HTTP 调用**
（`prompt=` 不接受列表）。用它在满上限的文档上给每块计数，等于每次入库打上万请求。
因此切块预算必须走本地确定性估算，并且**只允许有这一个函数**——将来接真分词器时改这里，
`text_sha256` 不受影响（token 不参与行身份），历史行只是「估算口径 v1」，可筛可补算。

三条系数（纯整数运算，不用浮点，避免 `round` 的平台差异）：

- 连续 ASCII 字母数字段：每 4 个字符 1 token（真实英文约 3.5-4 字符/token，取 4 偏保守）；
- 空白：0（换行是排版，不是内容）；
- 其余每个码位（CJK、中日韩标点、全角形式、emoji、半角符号）：1 token。

已知偏差要写清楚：中文真实约 0.6-0.9 token/字，本估算对中文**高估约 1.2-1.6 倍**。
方向是刻意选的——块只会切小不会撑爆，代价是召回密度略降，P5 评测需带
「估算 token 与 embedding 接口返回 token」的对照样本来决定是否下调系数（那会改 `text_sha256`
覆盖的切分点，属于需全库重切的变更）。

这里**不是**计费口径：生成层要精确预算时必须自带安全边际或走远程 count（见 `llm/`）。
"""

from __future__ import annotations

import re
import string

__all__ = ["ASCII_RUN_CHARS", "ESTIMATOR_VERSION", "estimate_token_count"]

#: 估算口径版本号。改系数或分类规则必须 +1，`ChunkConfig.digest()` 把它算进重切闸
ESTIMATOR_VERSION = 1

#: 连续 ASCII 字母数字段每几个字符折一个 token。
#: 导出给 `split.py`：它要按「多少字符装得下 N 个 token」切没有空白的长串（URL、base64、
#: 超长标识符），而那个换算只能用这里的系数，不能在别处再写一个 4。
ASCII_RUN_CHARS = 4
_ASCII_ALNUM_RUN = re.compile(r"[0-9A-Za-z]+")
#: 用集合而不是正则逐字符匹配：单遍扫描里 `in` 比 `pattern.match` 便宜一个量级
_ASCII_ALNUM_CHARS = frozenset(string.ascii_letters + string.digits)


def estimate_token_count(text: str) -> int:
    """估算一段文本的 token 数。纯函数：无 IO、无状态、同输入恒同输出。

    单调性是贪心装箱的终止性前提——追加字符只会让结果不变或变大：新字符要么延长某个
    ASCII 段（`ceil` 单调），要么是一个非空白码位（+1），要么是空白（0 且把段切开，
    而 `ceil(a/4) + ceil(b/4) >= ceil((a+b)/4)`）。
    """
    if not isinstance(text, str):
        raise TypeError(f"估算 token 需要字符串（收到 {type(text).__name__}）")

    runs = sum(
        (len(run) + ASCII_RUN_CHARS - 1) // ASCII_RUN_CHARS
        for run in (match.group() for match in _ASCII_ALNUM_RUN.finditer(text))
    )
    singles = sum(1 for char in text if not char.isspace() and char not in _ASCII_ALNUM_CHARS)
    return runs + singles
