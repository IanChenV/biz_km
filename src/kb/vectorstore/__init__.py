"""Milvus 访问层。集合 schema、索引与检索封装在此，上层不直接依赖 pymilvus。

约定：Milvus 是可重建的派生索引，不是真相源；任何写入都要先在 MySQL 落库。
"""
