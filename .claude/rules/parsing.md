---
paths:
  - "src/kb/services/parsing/**"
  - "tests/test_parsing*.py"
  - "tests/pdf_samples.py"
  - "tests/xlsx_samples.py"
---

# 解析层的口径与静默坑

> 跨模块硬规矩与「改什么先读哪份」的索引表在全局 `CLAUDE.md`，本文件只放该模块的口径与实测出处。原始全文快照：`docs/archive/CLAUDE.md.2026-12-12.md`。

### RAG 链路与 IR 先行

```
导入 → services/parsing（结构化 IR）→ services/chunking
     → services/indexing（Embedding + Milvus upsert）
查询 → services/retrieval（dense + BM25 → RRF → rerank）→ services/generation（引用 + 拒答）
```

IR 先行：解析层输出结构化中间表示（标题层级、表格、代码块、页码），分块只看 IR，
不直接碰原始 PDF/DOCX。这样替换解析器不影响分块与检索。

### 解析层的口径与静默坑（P2 实测，改适配器前先读对应模块 docstring）

公开入口只有 `parse_document(raw, file_name=..., mime_type=..., limits=...)`，适配器不从
`services/parsing` 导出。四条契约是刻意的：页码**从 1 开始**，`None` 表示该格式没有页概念
（md / txt / docx / xlsx）；两条摘要不能合并（`ir_sha256` 含解析器标识，用来筛「需重解析」，
`content_sha256` 只含规范化正文，用来判「向量可复用」）；超限抛 `ParseTooLargeError`
**不截断**；零可检索内容抛 `EmptyParseError`，不返回「解析成功的空文档」。判空的口径是
`serialize.has_retrievable_text`（与 `content_sha256` 同源，只有占位节点算**有**内容——扫描件
不是解析失败），**不能按节点数或 `char_count` 判**：`|   |   |` 是一张合法的空白表，节点数 1、
`char_count` 也可能非零，而正文为 0；按它判会让 version 落成「解析成功但检索不到」，且
`content_sha256` 等于空串摘要（与任何另一份空正文同摘要）。上限来自 `Settings.parse_*`，
与 `ParseLimits` 默认值的一致性由 `tests/test_parsing_limits.py` 钉住。

探测层（`registry.py`）的 PDF 签名分两档：**偏移 0 直接定性**，出现在前 1024 字节的别处必须
以 `%%EOF` 收尾才算（`%%EOF` 在文件里**出现过**不算——讲 PDF 结构的说明文档就把它抄在代码块里）。
不这么分，一篇引用 `%PDF-` 的 md/txt 会与自己的扩展名冲突而被拒成 415。

会静默出错的形态（每条都是本机实测，不是旧印象）：

- **Markdown**：数「源里有几个单元格」必须按 markdown-it 看到的样子算——它先剥掉行首的
  `>`（`>` 后无空格也剥）与列表记号、再跑表格规则，不剥就会对一份**没丢字**的引用块表格发
  `table_cell_dropped`（丢字账目造假比不记更坏）。切行也不能用 `str.splitlines()`：它比
  markdown-it 多认 U+000B/000C/001C-001E/0085/2028/2029 六种换行，正文里混进一个就让
  `token.map` 的行号整体错位，实测结果是该报的丢字告警**一条都不发**（拿分隔行数了格子）。
  表头与分隔行列数不符时 markdown-it 整块退回段落，字不丢但形状丢了，这里发
  `table_not_recovered`；PDF 侧刻意**不发**同名告警（无框线表没有可靠触发条件），两边不一致
  是有意为之，别互相"对齐"。代码块有**两种** token：围栏是 `fence`，四空格缩进是
  `code_block`，只认前者的话整段缩进代码不进 IR 且**零告警**（实测过）。改适配器时把
  `parser.parse()` 出现过的 token 类型与 `_handle_*` 的分支对一遍，别只测自己记得的写法。
  「IR 里没有对应容器」的形态也要留痕：表格格子只能是字符串，装不下 `ImagePlaceholder`，
  所以格子里的图按 alt 并入正文并发一条带源行号与列号的 `unsupported_object`（无 alt 时
  格子仍是空，但告警照发）。反过来，产出了 `ImagePlaceholder` 的块**不能**再报
  `empty_block_skipped`——那是把有产出的块说成丢了，会让运维去查一段没丢的内容。
  列表项里的代码块 / 图片 / HTML 必须先 `_break_list_context` 落地父层再 emit，否则节点排在
  整个列表之前（实测：`- 项目一` 里的围栏块跑到了 ListBlock 前面），拆成两段列表换回阅读顺序
  是刻意的取舍。`_RULES_REVISION` 已抬到 r3。
- **PDF**：无 ToUnicode 的 Identity-H 子集字体有两种静默失败。映射不到的 CID 被 pdfminer 吐成
  字面量 `(cid:N)`（文本非空、不报错），已按占位符出现次数聚合成一条 `glyph_not_mapped` 告警，
  占位符原样留在 IR 里；**错位映射判不出来**——实测 GB1 排序下 CID 4664/5445 抽成「综啐」，
  看着是正常汉字，这一档只能靠真实样本复核。判据必须是占位符而不是「字体是不是 CID 字体」：
  reportlab 的 `STSong-Light` 同样没有 `ToUnicode`，但保留 `UniGB-UCS2-H` 引用，抽出照常。
  加这条告警把 `_RULES_REVISION` 抬到 r2，代价是全部 PDF 的 `ir_sha256` 变化并被筛成需重解析，
  这是刻意的选择。无框线表格（只有对齐或只有横线）`find_tables()` 返回空，只能退化成正文——
  因此 PDF 侧刻意**不发** `table_not_recovered`
  告警（没有可靠触发条件，误报比不发更可害）；表格 bbox 内的行**也在** `extract_text_lines()`
  里，不剔除就是同一份文字既进 `Table` 又进 `Paragraph`，但剔除只能按**字符 + 非空单元格**判：
  按「整行 + bbox」判会把与表格同一水平带、端头伸出边界的正文行整行吞掉（超出格子的半截
  `Table` 不认、行又不算正文，且零告警）。字符归属必须与 `Table.extract` 的判据逐条一致
  （字符水平/垂直中点落在单元格框内，上游 `pdfplumber/table.py:426-432`），否则「被表格认领的字符」与
  「进了 Table 的字符」两个集合错开，一侧是重复一侧是丢失；空单元格不认领（它的字在
  `extract()` 里没有落点）。顺带两条容易连带的错：「这页有没有文字层」只能按库给的行判，
  按过滤后的正文行判会让整页只有表格的表单页既出 `Table` 又排进 OCR 队列；残片文本要交给
  `utils.extract_text` 重建，`extract_text_lines()` 的 `chars` **不含**词间补出来的空格
  （实测 `'name dept city'` 逐字符拼接得 `'namedeptcity'`）。前者不改变现有 IR（r2 的判定等价于
  未过滤的行），后者只对被表格切开的片段生效——改变 IR 的是剔除口径本身，`_RULES_REVISION` 已抬到 r3。
- **DOCX**：`w:outlineLvl` 只有 0-8 是大纲级别，**9 是「正文」哨兵**（python-docx 自带模板的
  `TOCHeading` 实测就是 9），不筛掉会让一段正文 `+1` 后被压成 6 级标题并附带两个假告警；
  表宽是**全表**属性，逐行各算各的会让 `Table` 拿到 ragged 行抛裸 `ValueError`，而
  `core/errors.py` 只把 `AppError` 映射成 4xx，用户文件的形状问题于是变成 500；
  `merged_ranges` 与表头一律按 **IR 行序**——整行为空的行被跳过后，沿用 XML 行序会把合并标到
  表外；声明的表头行若正是被跳过的那行就**不认表头**（宁可没有，也不把数据行顶成列名，
  表头会被分块层当列名重复进每个表格分块）。以上四条改变 IR，`_RULES_REVISION` 已抬到 r2。
- **XLSX**：不能用 `read_only=True`（该模式的 workbook 没有 `merged_cells`，且 `max_column`
  会被只设格式没赋值的格子撑大）；`merged_cells.ranges` 是 `set`，不排序展开会让 `ir_sha256`
  随进程哈希漂；`ws.max_row` 会因纯格式单元格虚高，所以行列上限只能按**扫描进度**判；公式按
  `data_type == 'f'` 认（写成文本的 `=1+1` 是 `'s'`），数组公式的 value 是对象必须取 `.text`
  （`str()` 带内存地址，会让同一文件两次解析摘要不同）；`dt.date` 读回带午夜、`dt.timedelta`
  读回是对象，两者都要显式渲染，否则一格有值的数据会变成空串；百分比格存的是 `0.5` 不是 `50%`。
- **文本类**：GBK 文件必须走 `gb18030` 回退并把最终编码名记进告警；禁止 `errors="ignore"`
  （静默吃汉字）；含 NUL 判二进制拒收。BOM 判定表必须**长签名优先**：UTF-32-LE 的
  `FF FE 00 00` 头两字节正是 UTF-16-LE 的签名，按 UTF-16 解会得到「每个字符前夹一个 NUL」
  的正文且**不报错**——实测解析成功、`fallback_encoding` 告警照发、`char_count` 照算非零，
  只有中文全变成占位符，这类错在元数据上完全看不出来。无签名的 UTF-16/UTF-32 仍按二进制
  拒收（没有别的确定性依据可判）。
- **内存**：XLSX 满上限单张表（20000 行 x 200 列）实测 43.5-46.6s、峰值 RSS 1.09-1.11GB，
  而 `parse_xlsx_max_rows/cols` 是**每 sheet** 口径，工作簿没有总格数闸门——P3 排 worker 并发
  预算必须按这个数算，或下调默认上限。
- **只能拿真文件复核的部分**：真实 Excel/WPS 的 sharedStrings 与自定义数字格式、真实企业 PDF 的
  CID 字体与自定义 Word 中文样式名，测试夹具全是同一批库自写自读（自证风险）。批注、图表、
  透视表不进 IR 也不逐格检测（满上限时逐格读属性是四百万次访问），属已知有损项。

Milvus 侧的已知陷阱：服务端 BM25 需要 jieba 中文分析器；`insert` 对重复主键不去重（用
`upsert`）；批量写入后不要手动 flush（产生大量小 segment）；segment 行数 < 1024 时走
暴力扫描；compatible-mode 的 sparse 输出在配置错误时可能返回 200 + 空向量。
