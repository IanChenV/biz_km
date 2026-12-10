"""给模型的文本只有一道限量闸，而且截了必须说出来。

`agent_tool_result_max_chars` 存在的理由是工具产出不可能不限量（一次 `kb_search` 交回几条
分块正文，一条报销台账可能有几十行），但「静默截断」比不限量更坏：模型看到一段被切掉尾巴的
文本，不会知道自己看的是残缺版，于是它会用「我没看到」的语气回答一个「你没给它看」的问题。
所以本模块返回的是 `(文本, 是否截断)` 两元组，码由调用方挂（`tool_output_truncated`）——
「截断」与「发码」分在两层，是因为同一个工具可能既有 model_text 又有 facts，只有工具自己
知道那次截断该记在哪一个账上。

三个数各有来历：

- **`CLAMP_NOTE` 计入限量**。补一句「已截断」而不减正文额度，等于配置的数与实际字节数
  不是同一件事，而运维是按那个数估上下文预算的。
- **`MIN_MODEL_TEXT_CHARS` 是一个下限而不是建议值**：小到装不下话术时，截断会退化成
  「每条工具结果都是同一句话」——看起来像上游空了，排查方向被带到网关，而成因是一行配置。
  因此这在**构造期**就拒（与 `Settings` 跨字段校验同一族：能在构造期拒的不放到运行期）。
- **砍尾不砍头**：工具产出的文本按「结论在前、明细在后」排（`expense.py` 的定序），
  砍头等于专门丢掉结论。

**一个要认的限度**：截断是**字符级**的，所以它可能把一个金额切成半截（`超出 288.5`）。
这不污染最终答案——答案里的数字来自 `facts`，那里按**整行**丢弃（定案 14，
`facts_truncated` / `facts_dropped`），本模块的文本只喂决策步。改这里之前先记住两侧读者
不同：模型少看几条明细只是这一轮规划变粗，用户看到一个半截金额才是真事故。
"""

from __future__ import annotations

__all__ = ["CLAMP_NOTE", "MIN_MODEL_TEXT_CHARS", "clamp_model_text", "require_model_text_budget"]

#: 截断尾巴话术。文案里点名「完整正文将在作答时提供」是有意的：它同时告诉模型「现在别急着自己
#: 复述明细」——定案 1 说决策阶段的 tool 消息是精简文本，最终装配才带全量。
CLAMP_NOTE = "（已截断，完整正文将在作答时提供）"

#: 限量的下限：必须显著大于话术，否则截出来的文本里正文额度为零。
MIN_MODEL_TEXT_CHARS = 96


def require_model_text_budget(value: object) -> int:
    """`agent_tool_result_max_chars` 的形状闸：正整数、不小于话术装得下的下限。

    收 `object` 而不是 `int`：这个值来自配置（P6 的 wiring 之前可能是运维写的任意串），
    在构造期给出「哪个键不合法」比运行期一个裸比较错误有用。`bool` 单挡——
    `isinstance(True, int)` 为真，放过它的下场是「限量 1 个字符」而配置看起来像个开关
    （`tool.py` 口径 2 同一处坑）。
    """
    if not isinstance(value, int) or isinstance(value, bool) or value < MIN_MODEL_TEXT_CHARS:
        msg = (
            f"agent_tool_result_max_chars 须是不小于 {MIN_MODEL_TEXT_CHARS} 的整数"
            f"（要容得下截断提示），收到 {type(value).__name__}"
        )
        raise ValueError(msg)
    return value


def clamp_model_text(text: str, max_chars: int) -> tuple[str, bool]:
    """限量截断，返回 `(文本, 是否截过)`。

    没截时**逐字返回原串**（不是「重新拼一遍恰好等于原串」），否则调用方的正对照
    （「不该有截断痕迹」）会在一个不该红的地方红。
    """
    budget = require_model_text_budget(max_chars)
    if len(text) <= budget:
        return text, False
    keep = max(budget - len(CLAMP_NOTE), 0)
    return f"{text[:keep]}{CLAMP_NOTE}", True
