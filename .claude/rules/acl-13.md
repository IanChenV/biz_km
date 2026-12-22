---
paths:
  - "src/kb/core/crypto.py"
  - "src/kb/core/config.py"
  - "tests/test_db_identity.py"
  - "src/kb/db/models/identity.py"
  - "src/kb/services/acl/guards.py"
---
# acl · 第 13 片（自动分片，内容逐字搬自 `acl.md`）

> 母文件 `acl.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


### PII 只落摘要（`core/crypto.py`；2026-12-12 归口、2026-12-15 改口、2026-12-16 再改口）

`user` 表不存手机号与邮箱明文：等值匹配靠 `phone_digest` / `email_digest`（带 pepper 的
HMAC-SHA256），展示靠显式尾号列 `phone_last4`（`String(4)`）。存明文会同时撞「日志脱敏」与
「送出前脱敏」两条既有约束——一旦有人把用户对象整体写进日志就泄漏。归在这里而不是 `core/` 的理由：
这两列**设计上的读者是权限主体的匹配**（改了匹配口径等于改了 ACL 的输入）。
但 2026-12-15 现量它连这个读者也没有：`phone_digest` / `email_digest` 在 `src/` 里只有
`db/models/identity.py` 的列声明，外加 `services/acl/guards.py` docstring 里一句
「别整行加载以免顺带把摘要读进内存」的反面引用——**没有任何一条查询按这两列过滤**。
所以「唯一读者是权限主体的匹配」是意图，不是现状；现状是零读者、零写者。
**2026-12-16 步 C' 复跑这句仍成立**——名册是这四列的第一个**可能的**生产者而它没有接它们
（逐条命中与判据在「名册写端不派发」那节末条）。
- **pepper 空白即 `RuntimeError`，绝不退化成无密钥哈希**：退化会让不同部署产出**可比对**的摘要，
  等于把整张名册的结构交给任何能看到库的人。2026-12-12 核对的那条仍成立：`PII_HASH_PEPPER`
  不住在 `core/config.py` 的 `Settings` 里，因此它**不走 `make env-example` 的模板面**。
  但 2026-12-15 现量补一句更要紧的：`digest_pii` 的 pepper 是**显式入参**，`src/` 里没有任何一处
  读那个环境变量（全仓只有那条 `RuntimeError` 文本里出现过这个名字）——
  `core/crypto.py` 模块 docstring 那句「pepper 只从环境变量读取」因此与实现对不上，
  属 `src/` docstring 残留一族（见台账步 A'-3b 的登记）。**这一项今天没有形状**，
  ~~步 C' 落名册写端时要一并定~~（进 `Settings` 还是留给调用方）——
  **2026-12-16 步 C' 自己否证了这一句**：它落了名册写端而**没有一并定**，
  理由点名在「名册写端不派发」那节末条（名册不收 PII 列，所以 pepper 没有当下的消费者）。
  兑现方因此从「步 C'」改挂成「真要往 `user` 写那四列的那一格」，仍未排期。
  不判的代价原句仍然成立：真加消费者那天若不在 `Settings` 定，现场会自拼一处
  `os.environ`，绕开构造期的跨字段校验（规矩 23）。
- **今天零生产调用方**：`core.crypto` 在 `src/` 里零 import（判据 `grep -rn "core.crypto" src/`
  现量 0），只有 `tests/test_db_identity.py`
  用 `digest_phone` / `phone_last4` 填那三列。**这句的措辞 2026-12-16 要再改一次**：
  它原先写作「这是名册写端的前置件而不是已接线的通路」，而名册写端**已经落地并且绕过了它**——
  所以它不是「等被用的前置件」，是「一条通路没接上它」。结论那半句不变：
  写口径时别按「录入里已经在算摘要」，`POST /v1/users` 收的是 `username` / `password` /
  `display_name` / `role` / `primary_dept_id`，四列 PII 一律不碰
  （判据：`grep -rnE "phone_digest|phone_last4|email_digest|avatar_url" src/ --include='*.py'` 现量 9 处、
  零处是读写语句，逐条点名在「名册写端不派发」那节）。（同 `dispatch_acl_change` 那条老教训：
  有实现、有测试、没有入口。）
- **摘要前必须归一化**：`normalize_phone` 去掉非数字与 `86` / `0086` 前缀、`normalize_email` 去空白
  转小写。同一号码带不带前缀算成两种摘要，表现是名册里同一个人匹配不上自己——不报错，只是召不回。
  自建录入下这条**比同步时代更要紧**：手机号是管理员手输的，而 `+86` / `86` / 无前缀三种写法
  都会出现，不再有外部通讯录替我们归一化。
  `tests/test_db_identity.py::test_phone_normalization_is_format_insensitive` 按
  `+86 138-0000-1234` 与 `13800001234` 同摘要钉住；缺 pepper 那一支由同文件的
  `test_missing_pepper_fails_loudly` 钉（它断的是 `RuntimeError` 文本里的 `PII_HASH_PEPPER`，
  换成别的异常类型会红）。同文件还有一条「模型里不许出现明文 `phone` 属性」的 `hasattr` 断言，
  是给「顺手把明文列加回来」准备的，别当冗余删掉。
- `String(64)` 与 SHA-256 的 `hexdigest()` **等长，零余量**：换成 base64 或 sha512 会直接落不进列
  （MySQL strict 下报错，SQLite 静默截断），这两列又都带索引，改摘要算法是一次迁移级动作。
