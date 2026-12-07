"""业务编排层。子包按能力划分：ingestion / parsing / chunking / indexing /
retrieval / generation / acl / identity，在对应阶段落地。

约定：ACL 判定只允许存在于 services/acl，其他层一律调用它，避免多处实现漂移。
"""
