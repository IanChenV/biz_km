"""Agentic 层：一个 Supervisor、若干工具、一个 Evaluator，串成一张可测的图。

固定管线答不了「标准是什么 + 我这个月有没有超标」这一句——前半句在知识库，后半句在业务
系统，检索层会把后者判成「知识库里没找到」，那是把「需要调内部系统」伪装成「内容缺失」。
本包把链路换成按意图选工具的形状，同时保住三条既有边界不动：

- **权限判定仍然只有一处**（`services/acl`）：工具不判权限，`kb_search` 走的是检索层已有的
  那道引用回查闸（MySQL 而不是索引自带的 principals）。
- **失败控制仍然只有一个入口**（`llm/call.py`）：决策步是 `llm/toolcall.py:decide_turn` 的一次
  `run_call`，本包不出现 `try/except + sleep`，也不出现 `ChatOpenAI`——那条边界由
  `tests/test_agent_layering.py` 按 AST 守（运行时完全正常、账目静默失效的形状只有 import 图
  看得出来）。
- **`Settings` 进不来**：节点只收已翻译好的标量与策略对象，翻译是 `llm/wiring.py` 的职责。
  因此 `services/__init__.py` **不** import 本包——`tests/test_retrieval_config.py` 那条子进程
  用例断的是「导入检索层不牵进配置实现」，把本包塞进去等于让它的整张 import 图替检索层背书。

图的拓扑是 `START → decide → (tools → evaluate → decide | complete) | complete → END`。
每个模块只承担一件事，而**判据不住在装配处**：

- `state.py` 通道与 reducer 口径；`outcome.py` 对外产物（`AgentOutcome` / `ToolTrace`）。
- `tool.py` + `gate.py` + `context.py`：工具协议、名字与身份的闸门、身份上下文。
- `tools/`：`kb_search` / `expense` / `order` 与演示数据（`tools/mock.py`，**不从包 re-export**）。
- `mcp.py`：MCP 工具描述 → 我们的 `ToolSpec` 的桥（默认全拒 + 白名单）。
- `nodes.py` 四个节点的执行；`reflow.py` 回灌给决策模型的话术与五道拒执闸
  （第五道是墙钟，判据在 `llm/tool_attempt.py`，本包只负责在派发前给它记一笔账）；
  `evaluate.py` 路由判据（纯函数 + 注入时钟，**不发模型调用**）。
- `graph.py` 只接线：拓扑、两个闸的换算常量、把 values 事件还原成状态。
- `ledger.py`：工具轨迹 → `audit_log` 行（只 flush，事务边界仍归调用方）。

入口是 `graph.py:build_runner`（装配一次）+ `AgentRunner.run`（跑多次）。**出口形状是「跑完
返回 `AgentOutcome`」**，逐块外吐的面留给 P6——与 `services/generation` 同一取舍。

这里刻意不做任何运行期 import，连 `__all__` 都没有（包内模块互相用相对 import，那与包级转述是
两件事）：LangGraph 与被 MCP 适配包拖进来的一串依赖，不该因为有人 `import kb.services.agent`
就加载。⑤ 之后仍然如此——取入口要写全模块路径（`from kb.services.agent.graph import
build_runner`），而不是靠包转发。定案 10 那条「谁接了假数据必须可 grep」依赖的正是这件事：
一旦本包开始转发名字，`tools/mock.py` 的入口就多了几条看不见的路（`agent/tools/__init__.py`
由 `test_the_tools_package_reexports_no_name` 按同样的理由钉成空）。
"""
