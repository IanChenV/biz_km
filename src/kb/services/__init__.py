"""业务编排层。磁盘上已有 `parsing`（P2：字节 → 结构化 IR）与 `acl`（P1：权限判定）两个子包；
`ingestion / chunking / indexing / retrieval / generation / identity` 按 P3-P8 的先后落地，
在它们存在之前不要凭目录名推测行为。

约定：ACL 判定只允许存在于 services/acl，其他层一律调用它，避免多处实现漂移。
本层的子包不在运行时 import `Settings`——配置由调用方翻译成值对象传进来，`Settings` 只出现在
类型检查期（见 `parsing/limits.py: ParseLimits.from_settings`）。
"""
