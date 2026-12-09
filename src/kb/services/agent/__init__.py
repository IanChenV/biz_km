"""Agentic 层：一个 Supervisor、若干工具、一个 Evaluator，串成一张可测的图。

固定管线答不了「标准是什么 + 我这个月有没有超标」这一句——前半句在知识库，后半句在业务
系统，检索层会把后者判成「知识库里没找到」，那是把「需要调内部系统」伪装成「内容缺失」。
本包把链路换成按意图选工具的形状，同时保住三条既有边界不动：

- **权限判定仍然只有一处**（`services/acl`）：工具不判权限，`kb_search` 走的是检索层已有的
  那道引用回查闸（MySQL 而不是索引自带的 principals）。
- **失败控制仍然只有一个入口**（`llm/call.py`）：决策步将是 `llm/toolcall.py` 的一次 `run_call`
  （该模块与 `services/agent/` 的 AST 门禁在后续笔落地），本包不出现 `try/except + sleep`，
  也不出现 `ChatOpenAI`——门禁的形状照 `tests/test_llm_streaming.py` 那条。
- **`Settings` 进不来**：节点只收已翻译好的标量与策略对象，翻译是 `llm/wiring.py` 的职责。
  因此 `services/__init__.py` **不** import 本包——`tests/test_retrieval_config.py` 那条子进程
  用例断的是「导入检索层不牵进配置实现」，把本包塞进去等于让它的整张 import 图替检索层背书。

本笔只交付工具的协议与注册表（`tool`）、名字与身份的闸门（`gate`）和身份上下文
（`context`）；图、节点、评估、账目、MCP 桥在后续笔落地，届时才收进 `__all__`。这里刻意不做
任何运行期 import：LangGraph 与被 MCP 适配包拖进来的一串依赖，不该因为有人
`import kb.services.agent` 就加载。
"""
