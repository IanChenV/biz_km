---
paths:
  - "src/kb/vectorstore/**"
  - "src/kb/services/storage/**"
  - "docker/milvus.yml"
  - "tests/test_storage_rustfs.py"
  - "tests/*_server.py"
  - "tests/test_storage_*.py"
  - "tests/test_vectorstore_*.py"
  - "tests/storage_fakes.py"
---

# RustFS 与 Milvus 服务端的实测口径

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。

### 对象存储（RustFS）与 Milvus 服务端的实测口径

RustFS 1.0.7（2026-12-08 本机真跑，`docker-compose.yml` 的 kb-rustfs 与 `docker/milvus.yml`
的 rustfs 都起过，healthcheck 在 `docker ps` 里显示 healthy）：

- 凭据 env 是 `RUSTFS_ACCESS_KEY` / `RUSTFS_SECRET_KEY`（也兼容 `MINIO_ROOT_USER/PASSWORD`）。
  **缺凭据只打 WARN**，服务会用内置账号 `rustfsadmin` 照常起、照常 healthy，所以编排里必须用
  `:?` 必填插值把缺口在 `compose config` 阶段炸出来；空串或多来源冲突才是硬错误（退出 1）。
  长度下限是启动时校验的：access key ≥ 3 字节、secret ≥ 8 字节，短了直接 FATAL 退出。
- 健康检查只能打 `GET :9000/health`（200 + JSON，带 version）；`/healthz`、`/readyz`、
  `/cluster/health` 和 `/` 全是 403。镜像基于 Alpine 3.24，自带 `curl` 与 `wget`，**没有 mc**，
  所以 MinIO 那套 `["CMD","mc","ready","local"]` 在这里是 127。
- 控制台 `:9001` 默认开启；`RUSTFS_CONSOLE_ENABLE=false` 是端口直接不监听（不是 404）。
  `RUSTFS_SERVER_DOMAINS` 不设就是纯 path-style。
- 仓库原有的 `minio` SDK 走 SigV4 与它完全互通（make/exists/put/stat/get/list/remove 全实测）。
  两条必须记住：**etag 是 MD5**，不能当 sha256 用，回读的完整性校验要自己算摘要；
  **remove 不存在的 key 不报错**（幂等），因此「删除成功」证明不了对象曾经存在。
  用户 metadata（`x-amz-meta-*`）与 0 字节对象都能往返；缺 key 抛 `S3Error`（`NoSuchKey`）；
  未开版本控制，`version_id` 恒为 `None`。
- **「无异常」不等于「删掉了」——清桶时第三种静默载体**（2026-12-22 现量，
  `docs/progress/p8-round3.md` 格 16 §5；本条 2026-12-22 自 `CLAUDE.md` 规矩 12 的同族附录搬入，
  搬时选本文件而非 `evaluation.md` 的理由：**本文件的 `paths:` 覆盖 `services/storage/`，而清桶这段
  代码正住那里**——`evaluation.md` 虽已有同一事实的副本，但它的 paths 只命中评测层，改 storage 的人读不到）：
  非递归 `list_objects(prefix=…)` 交回的是**前缀条目**而不是对象键，对那串前缀调 `remove_object`
  **静默通过**，于是「删了一个」与「什么都没删」在返回值上逐字同形。回读才分得开，**而回读也得用
  递归口径**，否则回读与删除犯同一个错。同族的共用件是 `sp.wipe`——它只清库不清桶。

Milvus 服务端（2.6.8 + pymilvus 3.0.4，对象存储换成 RustFS 后跑项目自己的 vectorstore 代码）：

- `schema.py` 的细粒度 jieba 参数 `{"tokenizer": {"type": "jieba"}}` 在 **2.5.10 上被拒**
  （`code=2000 Tokenizer creation failed ... tokenizer name should be string param`），2.6.8
  接受。这是建集合时炸、不是静默退化，但 `MILVUS_IMAGE` 别钉 2.5.x。
- ARRAY 字段只能用 `array_contains` / `array_contains_any`；写成 `"x" in principals` 会被判成
  常量表达式（`code=1100 'term' can only be used on non-const expression`）。`filters.py` 用的
  是前者，已在真服务端跑通（含租户隔离：不属于本租户的主体集合召回为空）。
- 检索结果的 hit 形状：主键挂在**字段名**下（`hit["chunk_id"]`），**没有 `id` 别名**；且
  `output_fields` 不含主键时它照样返回。P4 的 retrieval 就是按这个取的，别按 Lite 的旧印象改写。
- **撤销可见性窗口（直接关系权限）**：把某行的 `is_active` 改 `False` 后，用客户端默认一致性
  紧接着 `search`，**会读回整行旧快照**（连 `acl_version` 与 principals 都是撤销前的）。
  实测 `query` 在 Bounded 下要**连读若干次**才追上新值、窗口约 0.2s；`Strong` 首读即新值。
  **「连读 21 次」这个具体次数已被真服务端复跑否证，不要再抄它**：canonical 读数在
  `rules/evaluation.md`「本轮已实测的服务端读数」那节——每发 Bounded 读在本机约 1.3ms，
  所以跨窗口能读到多少次**只取决于 RPC 节奏**（撤销方向 37-168 次、写入方向 123-347 次），
  站得住的是「秒级窗口约 0.2s」与「至少一次陈旧读」，次数本身不是契约。
  `Session` 只在**同一会话自己写过**时保证，跨进程撤销不算，所以检索侧要显式 `Strong`。
  第二层 `is_visible()` 挡不住这个——它读的是那一行自带的 principals。
- Lite 三档一致性都是「写完立刻读到新值」，**这个窗口在 Lite 上复现不出来**，只能靠
  `docker/milvus.yml`。所以「本机 Lite 测试全绿」不等于撤销语义正确。

### IR 落库与回读（`services/storage`）

`DocumentVersion.ir_bucket / ir_object_key / ir_sha256 / ir_size_bytes` 四列的唯一生产者与消费者。
对象键只由整数 id 组成（`ir/{tenant}/{document}/{version}/ir.json`），不含原始文件名——文件名进
key 同时带来路径穿越面与日志泄漏面，且换名重传会落两个对象让「重跑覆盖同一对象」变成「留孤儿」。
错误分类与 `s3.py` 刻意不同：`load_ir` 把「对象不存在」也报成 `IrIntegrityError`（409）而不是 404，
因为走到这里意味着 MySQL 已记录位置，「存储说没有」是**两侧不一致**，409 才指向该修的那一侧；
传输失败仍透传 `UpstreamError`（502）。
**翻译时不许重建文案把坐标带回来**：`raw_store` / `ir_store` 在网关之上又各自拼了一次话术，
「只改 `s3.py`」会漏掉这一族（实测原样如此）。桶名、对象键、两条摘要一律走
`s3.object_coords` 进 detail——完整判据与「另一侧靠谁续上账」写在 `rules/http-entry.md` 的
「`message` 里不许出现我方内部标识」那条，本文件不重抄。
校验顺序固定「长度 → 摘要 → `from_json_bytes`」——读回半个
IR 交给分块会先静默产出一批缺块草案，再在最难归因的地方炸。完整性摘要用 `ir_sha256`，
**不是** `content_sha256`（后者两份不同解析器产出的同正文会互通过），也**不是** RustFS 的 etag
（实测是 MD5）。RustFS 的真跑通冒烟在 `tests/test_storage_rustfs.py`，默认 skip 且受环境变量门控，
不进 `make test` 的默认路径。**它 skip 得没有声音**：`RUN_INTEGRATION=1` 之外还要 `Settings` 读得到
`s3_access_key / s3_secret_key`，缺一律 module-level skip（不是 fail），所以「集成已跑」必须看 pytest
摘要里的 `9 passed` 而不是「没红」。2026-12-08 的 9 条全绿是临时起一个测试专用 RustFS 容器
（`127.0.0.1:19000`，凭据只在进程 env 里给）跑出来的——`.env` 里那两条是空的，容器自己的凭据我也读不到
（`.env*` 对代理禁读）。走的是 `Settings` → `from_settings` 这条生产路径，环境变量压过 `.env`
（pydantic-settings 的 os env 源优先级高于 env 文件），所以被验证的是客户端与语义，不是某个固定桶。

**重放覆盖在真桶上的读数（2026-12-14 步 U，`tests/test_storage_rustfs.py::test_ir_replay_overwrites_and_a_stale_location_fails_loud`）**
：同 `ir/{tenant}/{document}/{version}/ir.json` 写第二坨**等长而不同摘要**的 IR，实测
键不变、列举只剩一个对象、`version_id is None`；带旧坐标的 `load_ir` 报 `IrIntegrityError`
（409 `ir_integrity_error`）且文案点名**摘要**而不是长度——「先校验后交付」在真服务端成立，
不是桩件的性质。这条替 `docs/progress/p6-round2.md`「本轮仍未验证的」那一格里「`store_ir` 覆盖写同一 key
的重放形状仍零读数」那条拿到读数，也是 PARSE 租约易主后
「赢家覆盖同一对象」的存储侧半截（库侧那半在 `tests/test_ingest_hop_race_mysql.py` 第 3 格）。
**等长是前提而不是巧合**：两版正文做了等长替换，否则长度闸门会替摘要闸门说话，那条断言就没信息量——
改样本时要一起改（用例里有红话兜着）。

2026-12-13 的 L2 让共享门控 `tests/server_gate.py:module_gate` 多了一个**可选**的 `s3_access_key`
前置：整链用例要在导入期把「凭据没配」说成「凭据没配」，而不是等 `ObjectStoreConfig.from_settings`
在装配根抛 `ValueError`。口径不变——**门控判的是配了没有，不是连得上没有**，所以 RustFS 容器停了
而四个 `s3_*` 都齐备时用例是真红（红话来自连接层），不是 skip。`test_storage_rustfs.py` 仍沿用
它自己那两道静默 skip，本轮没有改它的形状。
