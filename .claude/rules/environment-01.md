---
paths:
  - "tests/test_env_example.py"
  - "src/kb/tools/env_example.py"
---
# environment · 第 01 片（自动分片，内容逐字搬自 `environment.md`）

> 母文件 `environment.md` 只留分片索引。本片命中路径见上方 `paths:`；小节名在本片内原样在场。


# 环境约束与本机 Docker 编排的由来

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。
## 环境约束
- Python 固定 3.13（`.python-version`）。3.14 下 langchain-milvus 等包不支持。
- `milvus_uri` 留空即用嵌入式 Milvus Lite（3.2.2，纯 Python 重写，与 2.x 的 C++ segcore
  不是同一代，行为差异不能按 2.x 的旧印象推断）。**「本机跑不动 Standalone」是旧结论，
  2026-12-08 已推翻**：`docker/milvus.yml`（对象存储换成 RustFS 后）在本机 Docker VM
  实测能起，空集合 + 4 行的常驻内存约 600MiB（standalone 556MiB + rustfs 25.6MiB +
  etcd 20.6MiB），项目自己的 `ensure_collection` / `upsert_chunks` / `search` 全通。
  所以服务端行为在本机就能验，不必等 Linux 机器——但那个内存数**不是容量结论**，
  真实数据量下的显存/内存预算仍要单独测。
  **Lite 不支持 RBAC/认证、schema 变更、单集合并发写**；
  partition key 语法上支持，但 `describe_collection` 不回显该标记，本机 Lite 无法证实布局。
  因此权限与分区相关改动必须在**真服务端**（本机 `docker/milvus.yml` 或 Linux）上验证，
  不能只在 Lite 上通过就算完成。Lite 另有三个会静默的坑：ARRAY 字段不能建标量索引（ACL 谓词只能是
  扫描期过滤）；BM25 的 IDF 只在 segment 内统计，排序与服务端不同；3.x 的 `.db` 是
  目录，与 2.x 文件不兼容。中文 BM25 依赖 `jieba`（milvus-lite 的 `chinese` extra，已进
  dev 依赖；服务端自带），缺包时建集合直接报错，不会静默退化成 standard 分词；Lite 的
  BM25 分值取负返回且按 best-first 排序，检索层不要再按 distance 降序重排。
- `.env` 不入库，`.env.example` 由 `make env-example` 生成，禁止手工维护模板。生成器的「凭据一律留空」
  判定是**名字标记 + 字段型两者都命中**（`tools/env_example.py: is_secret`）：只按名字判会把
  `CHUNK_MAX_TOKENS` / `LLM_FIRST_TOKEN_TIMEOUT_SECONDS` 这类**以 token 命名的数值预算**也清空，
  `cp .env.example .env` 后 Settings 构造直接拒（int 收空串）——模板看着齐、实际起不来。反过来，
  类型限定让 `SecretStr | None` 这类可空凭据仍留空（按联合分支逐个收窄），而必填字段渲染成空行
  而不是 `PydanticUndefined`（pydantic v2 的哨件不是 `...`，回显哨件会被 str 静默收下）。
  `is_secret` 的 `annotation` **没有默认值**：给了默认值就允许 `is_secret(name)` 这种写法，
  而它对每条真凭据恒返回 False，模板会安静地把 `.env` 里的真值带出去。marker 集合里
  `access_key` 是本轮补的——`S3_ACCESS_KEY` 此前留空**纯属默认值恰好是空串**，只靠 `api_key`
  子串匹配不到它；补 marker 与补类型判定是两件独立的事。
  递归只沿联合分支与 `Annotated` 首参走，**不沿容器元素**：`list[str]` / `dict` 装的是配置项，
  算成凭据就又把本轮那个 bug 犯了一遍；`Literal` 也不递归（它的 `get_args` 是取值不是类型）。
  `tests/test_env_example.py::test_the_template_actually_boots_the_app` 钉「照模板能冷构造」，
  `test_the_committed_template_matches_the_generator` 钉「入库那份 == 生成器现在的输出」，
  并且它在模板缺失时**失败而非 skip**（模板已入库，「不见了」正是这条要抓的事故）。
  渲染默认值时先解 `default_factory` 再决定留空还是取值：`Field(default_factory=...)` 的
  `field.default` 也是那个哨件而 `is_required()` 是 False，只挡必填就会漏掉它（实测渲染出
  `CORS_ORIGINS=PydanticUndefined`）；但**不能一留空了之**——留空只对标量安全，集合型在
  DotEnv 源里是 `SettingsError: error parsing value`（实测），所以工厂要提前调一次、渲染真值。
  调工厂走 `field.get_default(call_default_factory=True, validated_data={})`，**不要**自己
  `field.default_factory()`：pydantic 允许 `Callable[[], Any]` 与 `Callable[[dict], Any]` 两种
  签名（`fields.py`），后者按已校验的兄弟字段算默认值，零参调用它是 TypeError（mypy 也直接报
  call-arg）。代价是这类字段的模板行**写死了冷启动值**，而 env 文件优先级高于工厂——实测
  `DATA_AWARE_HOST` 加载后是模板里的 `h-fallback` 而不是跟着 `SEED_HOST` 重算。这个取舍绕不开
  （留空对 `str` 是 `""`、对 `int` 直接拒，更糟），今天 `Settings` 里没有一参工厂字段；
  要加的人得先决定是豁免该行，还是接受派生失效。
  非标量默认值走 `json.dumps(..., sort_keys=True)` 而不是 f-string：`f"{['a','b']}"` 得
  `['a', 'b']`，单引号不是 JSON，而 pydantic-settings 对复杂类型正是 `json.loads`。
  「initargs 与真实 `.env` 两条路径**不等价**」这条也已被用例覆盖，别再当已知缺口：
  `Settings(**values)` 把值当普通 initarg 交给 pydantic，而 env 文件那条对复杂类型走
  `json.loads`、对空串走「Optional 收成 None」——用 initargs 测集合型渲染会**假失败**
  （实测 `list_type` 报错），反过来只测 initargs 就会漏掉 DotEnv 那条真路径。因此
  `test_the_template_loads_through_a_real_env_file` 真写临时文件并 `_env_file=` 加载，
  `test_collection_defaults_render_as_json_not_python_repr` 也走同一条路回喂。
