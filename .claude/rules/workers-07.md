---
paths:
  - "src/kb/core/errors.py"
  - "tests/test_workers_parse.py"
  - "src/kb/workers/hop_parse.py"
---
# workers · 第 07 片（自动分片，内容逐字搬自 `workers.md`）

> 母文件 `workers.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


### PARSE 只写内容列，不推状态（`workers/hop_parse.py:build_parse_handler`）

导入链路上第一个会读对象存储、也把结果写回 MySQL 的 handler。六条口径，前四条是「接错了也不会红」
的形状，后两条是这层与结算/心跳分工的落点：

1. **不新增 `PARSED` 档位，也不推状态。** `VersionStatus` 只有六档，`TRANSITIONS[PARSE]` 的出口集
   只有 PARSING（自环）——「这一版解析完了」的唯一证据是 `ir_object_key` 非空。状态列与内容列不许
   有两个真值源：多一档会让 CHUNK 的入口集多一种读法，并把「解析完但 IR 对象丢了」变成状态上看不
   出来的事。已认的有损代价：后台读 `PARSING` 分不出「还没解析」与「解析完等着分块」，与 CHUNK 出口
   共用 `INDEXING` 是同一族（分辨要加列）——**两侧现在都落了**，CHUNK 那一侧的账见下一节第 2 条。
   写这条 handler 时最容易顺手做的事（"解析完了就推一档"）
   正是被裁决掉的那个，`SET` 子句里出现 `status` 由用例直接判红。
2. **顺序是硬的：判档 → 取坐标 → 读字节。** 反过来排的代价不是风格而是钱与延迟：每次误排先烧一趟
   50 MiB 下载。`tests/test_workers_parse.py::test_a_version_beyond_this_hop_is_refused_without_reading_bytes`
   断的是 `storage.names() == []`（一次存储调用都不发）。
3. **两处窄读 + `cast(..., String())`**（version 与 document），绝不加载实体。`document_version.status` /
   `document.status` 都是 `enum_column`，整实体读让枚举外的脏值在**行加载期**就出事（规矩 11，
   2026-12-14 起那一支分方言：SQLite 抛裸 `LookupError` 而 `core/errors.py` 只映射 `AppError` ⇒ 500，
   真 MySQL 静默折成空串 ⇒ 零报错且它不等于任何一档）。脏值走 409 且 `reason="unrecognized_status"`，
   不许落到 `VersionStatus(...)` 的 `ValueError`（那是我方 bug 的形状）也不许落到 `require_entry`
   （那条会把脏值当成一个档来报「不能在此开始」）。document 只取位置四列 + `mime_type`；位置列**空串
   与纯空白算缺**（只判 `is None` 挡不住 `object_key=""`，走到桶侧报「对象不存在」，指不回坐标从没落住）。
4. **一条 UPDATE 写完七列，然后回读判定**（规矩 12）：`parser / parser_version / ir_bucket /
   ir_object_key / ir_sha256 / ir_size_bytes / content_sha256`。拆成两条就把「七列同批落住」变成两个
   原子单位，中间失败留下的「有 key 没摘要」那行会被 `load_ir` 报成「IR 数据坏了」，而真正的成因
   （写了一半）查不出来。谓词带 `tenant_id`（规矩 14）+ 状态入口集，状态那一半用 `type_coerce` 而不是
   `cast`——要的是「别套 Enum 结果处理器」，不是「让数据库做一次类型转换」，定案出处
   `indexing/chunks.py:_require_readable_enums`。回读的两条否决分列且**不合并**：`status_advanced`
   （开始时该写、落下时不该）与 `ir_not_ours`（指纹没被我们占住，含「UPDATE 零匹配」与「匹配上又被
   别处改写」两种成因）——顶替成一个码就看不出该查排队侧还是查并发推进的那一头。落到 SQL 的 SET 是
   **八列**：`TimestampMixin` 的 `onupdate` 顺带带 `updated_at`，测试把它单列出来（否则「顺手多写一列」
   这个变异与它分不清）。
5. **不取 `FOR UPDATE`，这是决定不是遗漏。** 规矩 15 的默认动作是锁，这一跳刻意不锁：解析横跨对象
   存储的一读一写（几百毫秒到秒级），持行锁会让同一版本的别的 job 全部排队等一次网络往返。正确性由
   三件东西顶：租约（非持有者结算时 `succeed` 抛 `LeaseLostError` ⇒ 整事务回滚）、UPDATE 的 status
   谓词、写完回读。永久失败判据只从上游错误带过来——`parsing` 六条（`is_permanent`）走 `abandon`
   落 `rejected`，而 `RawIntegrityError`（桶里那坨字节与库里摘要不符）**不带**标记：它分不清「对象
   被误删」与「桶抖了一下」，判反的代价是永久判死一篇本来能读的文档（该拆的那一类已记在下节未收口）。
6. **留痕走注入的 `on_drift`，两族不互相顶替、也不 early-return**：重解析痕带
   `vectors_reusable`（判据是 `content_sha256` 而不是 `ir_sha256`——只换解析器而正文没变时旧向量仍然
   对，口径出处 `storage/ir_store.py` 文件头），告警痕带 `warning_codes`（`code.value` 元组）。
   两族可以同时成立。回显的是解析器标识与一个布尔，不是两条 64 位十六进制指纹——`on_drift` 的去向
   通常是日志，那串对读日志的人没有信息量。本模块不 `import logging`。

**并发那一维在 SQLite 上只有两个可用的杠杆，都用了，都不能读成「并发已验」。** 「写时带 status
谓词挡覆盖」断的是**语句形状**（WHERE 里出现状态列 + ` IN (` + `tenant_id`，绑定参数里出现入口集
那几档）；两条回读否决用 `moved_under_the_write` 在 **同一连接、同一事务**里把行改成别的样子——
窗口位置是真的（UPDATE 与回读之间），来源不是。库级写锁让「第二条连接在 handler 跑期间提交」结构上
跑不起来（实测等满 busy timeout 报 `database is locked`，同上面心跳那一段）。真 MySQL 上「谓词实际
挡住哪几档」「别的事务能否落进这个窗口」都还没拿到读数。
- 这块的逐格读数与沿革抄录在 `docs/progress/rules-readings/workers.md`「PARSE 的 11 发变异逐发红话（2026-12-12 本机，clean `__pycache__`）」一节（2026-12-20 外迁）。
