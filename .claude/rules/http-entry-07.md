---
paths:
  - "tests/test_api_docs.py"
  - "tests/test_api_identity.py"
  - "src/kb/services/roster/users.py"
---
# http-entry · 第 07 片（自动分片，内容逐字搬自 `http-entry.md`）

> 母文件 `http-entry.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


- **`whoami` 不回主体串**（定案里唯一的新端点，也是接缝的第一个真消费者，销 R2 的一半）。
  主体集那一半只有计数：`dept_count / label_count / ref_count` 而不是 `refs` / `dept_ids`；
  吐拼好的串或部门名等于交付一个「拿一次请求枚举某人部门与标签集合」的接口——那与本轮刻意挡住的
  可枚举性同形。计数够回答「他为什么看不到这篇」的**前半句**，后半句要的是后台的授权链路。
  它同时也是唯一能在真 MySQL 上把「头 → 主体集」整条链跑一遍而**不留脏数据**的形状。
  **2026-12-17 步 A-4 把这一条的措辞从「只回计数」收窄**：那是当时端点确实的全部形状（六键），
  而它今天八键，多出的是调用者自己那两格展示事实 `role` / `display_name`。
  上面那句论证**一字未改**，变的是它的射程——两格不是集合也不是坐标，不来自主体展开，
  所以不重开差分枚举；把它写成「只回计数」反而会让下一位以为加字段=破坏防线。
  连带两件会静默：①本端点**从此读 MySQL**（`services/roster/users.py:read_actor_facts`，
  无锁回显读，取向与 `guards._require_role` 的判定读相反，三条差别写在 `users.py` 口径九——
  **别「顺手统一」成锁定读**，那是把全站最热的只读端点排在管理员 PUT 的行锁后面）；
  ②这一族有**三道闸、两种答案**，别当成一道（2026-12-17 步 A-4 当场量到，各用一发变异复验）：
  `tests/test_api_identity.py::_WHOAMI_KEYS` 是键集字面量、加字段必红；
  `tests/test_api_docs.py::test_the_documented_response_fields_are_the_real_ones` 是**双向**字段表对拍，
  代码多回一格而 `docs/api.md` 没写**也红**（当场拿一枚 `zzz_extra` 量到，所以本步同步文档不是自觉，
  是被闸推着走的）；只有 `test_whoami_records_only_the_counts` 那族按字段名的**负断言**抓不到它们
  （`role` 与 `display_name` 都不落在 `refs` / `*_ids` / `*_refs` / `*_names` 上——注意是 `_names`
  而非 `_name`，复数后缀是那条量具的形状，别把它当成宽匹配）。
  **连带一条名字债**：那枚闸叫 `..._records_only_the_counts`，从 A-4 起只描述闸不描述端点，
  没改名是因为 `docs/progress/p7-round2.md` 按这个名字引了一条 dated 读数——按函数名引证据的
  代价第一次落在**改名**这一侧，判据与措辞写在那发用例的 docstring 里。
