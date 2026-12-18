"""答案正文 markdown 渲染的结构闸（P8 第一轮）。

`frontend/src/shared/markdown.ts` 把一段不可信的模型输出变成能进 DOM 的 HTML。
这一族的坏形状全部**不红**：漏一环净化器，界面照旧渲染，只是那条答案里躺着一段能执行的脚本。
所以闸只能建在源文本的结构上，按「谁有权产 HTML、谁有权消费、配置里哪几枚键承重」逐个点名。

和 `tests/test_frontend_dev_seam.py` 同一个前提：`frontend/` 不在 `make lint` / `make type`
的射程内（那两套只跑 Python），`make test` 是它唯一的执行入口；本文件读源文件文本，
**不需要 node 在场，且不在场就是红不是跳**。

**本闸的天花板要说清**：它证的是「产地在位、配置没被写歪」，**不证**「净化器真挡得住某个载荷」。
后者只有浏览器能给读数（DOMPurify 要活的 DOM），2026-12-18 用一发 esbuild + 真 Chrome 的
探针量过一轮，逐条读数在 `docs/progress/p8-round1.md`。那条通路**不在 `make test` 里**，
所以「净化行为正确」在本仓至今**没有闸**，只有日期锚点的读数——与「帧形对拍首轮不引 vitest」
是同一格已登记的盲区。

五条承重：

1. **`v-html` 只有一个消费点**（多一处就多一处「这里的 HTML 是谁洗的」无从回答）；
2. **marked 与 dompurify 各只有一个 import 处**（散写 import 会长出第二套配置，而两套配置的差
   恰好是「哪个载荷能过」的答案）；
3. **绕过净化器的原生写法零在场**（`innerHTML` / `document.write` / `insertAdjacentHTML`
   把洗过的字符串换成没洗的，`v-html` 那一道点名就全部作废）；
4. **配置里那几枚承重的键没被顺手改**（`USE_PROFILES` 与白名单互斥、`img` / `input` 不在表里、
   `style` / `class` 不收、href 只收绝对 http(s)、非 URL 属性值要声明 URI-safe、
   图片降级必须是**方法表**且经 `use()` 装载）；
5. **两支渲染的边界还在**（流式期纯文本、落定后富文本；富文本容器不带 `pre-wrap`）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_FRONTEND_SRC = _REPO_ROOT / "frontend" / "src"

#: 唯一的 HTML 产地与唯一的消费点。两份点名，是因为「产地只有一处」这件事
#: 只有在消费侧也被钉住时才成立——否则有人可以在页面里直接 `new Marked()`。
_MARKDOWN_MODULE: Final[str] = "shared/markdown.ts"
_ANSWER_BLOCK: Final[str] = "features/chat/AnswerDoneBlock.vue"

_BLOCK_COMMENT: Final[re.Pattern[str]] = re.compile(r"/\*.*?\*/", re.DOTALL)
_LINE_COMMENT: Final[re.Pattern[str]] = re.compile(r"(?<!:)//[^\n]*")
_HTML_COMMENT: Final[re.Pattern[str]] = re.compile(r"<!--.*?-->", re.DOTALL)

#: 绕过净化器的 DOM 写入 API。`v-html` 之外只有这几条路能把字符串变成节点。
_RAW_SINKS: Final[tuple[str, ...]] = (
    "innerHTML",
    "outerHTML",
    "document.write",
    "document.writeln",
    "insertAdjacentHTML",
    "createContextualFragment",
)

#: marked / dompurify 的包名。判据按「从哪个模块 import」而不是「文本里出现过包名」，
#: 否则本文件与产地 docstring 里的讨论都会命中自己。
_LIBRARIES: Final[dict[str, re.Pattern[str]]] = {
    "marked": re.compile(r"""(?:^|\n)\s*(?:import|export)[^\n]*?from\s+['"]marked['"]"""),
    "dompurify": re.compile(r"""(?:^|\n)\s*(?:import|export)[^\n]*?from\s+['"]dompurify['"]"""),
}


def _rel(path: Path) -> str:
    return path.relative_to(_REPO_ROOT).as_posix()


def _frontend_files(suffixes: set[str]) -> list[Path]:
    if not _FRONTEND_SRC.is_dir():
        pytest.fail(f"前端源目录不在场：{_rel(_FRONTEND_SRC)}（本闸不 skip）")
    return sorted(p for p in _FRONTEND_SRC.rglob("*") if p.is_file() and p.suffix in suffixes)


def _code_text(path: Path) -> str:
    """剥掉注释后的源文本：块注释、行注释，`.vue` 另剥 HTML 注释。

    与 `tests/test_frontend_dev_seam.py` 同一条启发式，两条边界也一并继承：注释里成段写着
    被点名的名字（本仓的 `markdown.ts` 就在讨论 `innerHTML` 与 `USE_PROFILES`），
    按原文扫会红在注释上。`//` 只在**前一字符不是冒号**时才算注释，以免切掉 `'https://'`。

    **`.vue` 的 HTML 注释本不发剥除，这条在 2026-12-18 被本仓自己的写法否证**：
    原句是「模板注释里没有承重的字面量」，而 `features/qa/QaSessionPage.vue` 的头注要说明
    「为什么这一页不复用富文本管线」，那就只能点名那枚属性——判据 1 数的是**数量**，
    于是一句解释自己为什么没开洞的话，被数成了第二个洞（实测 `sites` 多出那一枚文件而当场红）。
    方向要说清：那是**过扫**（把散文读成使用点），不是漏扫，所以剥它不减损任何检出能力——
    Vue 3 编译模板时丢弃注释（`comments` 默认 false），`<!-- v-html="x" -->` 结构上不可能成为
    渲染点。反过来的代价也一并登记：**注释里写一段被禁的 API 名不再会被这一族抓到**，
    那是死代码而不是漏洞，若将来要钉「不许留注释掉的写入 API」得另起一发，别回退这里的剥除。
    剥除只作用于 `.vue`：`<!--` 在 `.ts` 里不是注释而是字符串的一部分，
    现量 `grep -rln '<!--' frontend/src/` 命中的全部是 `.vue`。
    """
    text = _BLOCK_COMMENT.sub(" ", path.read_text(encoding="utf-8"))
    if path.suffix == ".vue":
        text = _HTML_COMMENT.sub(" ", text)
    return _LINE_COMMENT.sub("", text)


def _source_of(relative: str) -> str:
    path = _FRONTEND_SRC / relative
    if not path.is_file():
        pytest.fail(f"{_rel(path)} 不在场——markdown 渲染的产地或消费点被移走了")
    return _code_text(path)


# ------------------------------------------- 1. 消费点：v-html 只有一处


def test_v_html_has_exactly_one_site() -> None:
    """全 `frontend/src` 只允许一处 `v-html`，且在答案正文那一格。

    每一处 `v-html` 都是一次「这段字符串已经洗过了」的**声明**，而这句话没有验证器。
    第二处出现时，写它的人只有两种可能：复用产地（那可以，但要先把它登记进来）或
    自己拼 HTML（那基本等于把 XSS 口子开到屏幕上）。本闸不打算维护一份「哪些字符串是干净的」
    清单，所以判据是**数量**：多一处就当场红，逼作者来这里说明理由。
    """
    sites = {
        _rel(p) for p in _frontend_files({".vue"}) if re.search(r"\bv-html\b", _code_text(p))
    }

    assert sites == {_rel(_FRONTEND_SRC / _ANSWER_BLOCK)}, (
        f"v-html 出现在 {sorted(sites)}，期望只有 {_ANSWER_BLOCK}"
    )


def test_the_html_comment_strip_keeps_real_sites_and_drops_prose(tmp_path: Path) -> None:
    """上一发变绿有两个可能原因，这一发负责把它们分开。

    判据 1 的期望集合是「恰好产地一处」，所以把剥除式写歪成跨块（连真属性一起吞）会让它当场红——
    那一发自己有对照。但判据 3 的期望是「**零**在场」，过剥会让它静默空转，
    而那正是本文件最恨的绿灯形状。所以两档各给一次最小现场：
    注释里的名字不许留（否则本步会被自己的散文红），模板里的真属性与真写入必须留（否则闸在空转）。
    """
    sample = tmp_path / "Sample.vue"
    sample.write_text(
        "<!-- 头注里讨论 v-html 与 innerHTML 这两个名字，它们是散文不是使用点。 -->\n"
        "<template>\n  <div v-html=\"richHtml\" />\n</template>\n"
        "<script setup lang=\"ts\">\nconst el = $refs; el.innerHTML = text;\n</script>\n",
        encoding="utf-8",
    )

    stripped = _code_text(sample)

    assert "它们是散文不是使用点" not in stripped, "HTML 注释没剥掉：判据 1 会红在解释自己的话上"
    assert 'v-html="richHtml"' in stripped, "真属性被连坐剥掉：判据 1 会退化成空集"
    assert "el.innerHTML = text" in stripped, "脚本里的真写入被剥掉：判据 3 会静默空转"


def test_the_v_html_site_binds_only_the_sanitizers_output() -> None:
    """`v-html` 只许绑 `richHtml`，且 `richHtml` 的值只来自 `renderAnswerHtml`。

    绑成别的表达式（`v-html="answer.text"`）在类型上完全合法——两边都是 `string`，
    而 vue-tsc 看不出「哪一个进过净化器」。这一发把「产地 → 消费点」这根管子钉成一条具名链路，
    改绑别的表达式当场红。
    """
    block = _source_of(_ANSWER_BLOCK)

    assert re.search(r'v-html="richHtml"', block), (
        "答案块的 v-html 不再绑 richHtml：那根「产地 → 消费点」的具名链路断了"
    )
    assert re.search(r"const richHtml = computed\(", block)
    assert re.search(r"renderAnswerHtml\(props\.answer\.text\)", block)
    assert re.search(r"^import \{ renderAnswerHtml \} from", block, re.MULTILINE), (
        "AnswerDoneBlock 不再从产地 import：富文本可能改成就地拼的了"
    )


# ------------------------------------- 2. 产地：两套依赖各只有一个 import 处


def test_each_sanitizer_library_has_exactly_one_import_site() -> None:
    """marked 与 dompurify 各只许被 `_MARKDOWN_MODULE` import。

    散写 import 的后果不是重复打包，是**第二套配置**：有人在别处 `new Marked()` 直接喂
    `v-html`，那它就没有净化环（判据 1 那一发只数 `v-html`，看不到「这一处过没过 DOMPurify」，
    因为过没过是运行时的事）。唯一 import 处 + 唯一 `v-html` 处，两发合起来才封住这条路。
    """
    for library, pattern in _LIBRARIES.items():
        sites = {_rel(p) for p in _frontend_files({".ts", ".vue"}) if pattern.search(_code_text(p))}
        assert sites == {_rel(_FRONTEND_SRC / _MARKDOWN_MODULE)}, (
            f"{library} 被 {sorted(sites)} import，期望只有 {_MARKDOWN_MODULE}"
        )


# --------------------------------- 3. 原生写入 API：不许绕过净化器


def test_no_raw_dom_sinks_anywhere_in_frontend_src() -> None:
    """`innerHTML` 一类的原生写入零在场（注释除外，见 `_code_text`）。

    判据 1 数的是 `v-html`，但把字符串变成节点还有四条路，而它们**不经过任何声明**：
    一行 `el.innerHTML = text` 就绕开了白名单、属性钩子与本文件全部五发用例。
    这一族在本仓今天确实零使用，所以判「零」而不是判「白名单」——
    白名单意味着将来可以加，而这里想要的是「想加就来改写这条规矩并说明理由」。
    """
    hits: dict[str, str] = {}
    for path in _frontend_files({".ts", ".vue"}):
        code = _code_text(path)
        for sink in _RAW_SINKS:
            if sink in code:
                hits[sink] = _rel(path)

    assert not hits, f"绕开净化器的原生写入 API 在场：{hits}"


# --------------------------------- 4. 配置的承重格：不许被顺手改歪


def test_the_allowlist_does_not_mix_with_use_profiles() -> None:
    """产地不许出现 `USE_PROFILES`。

    DOMPurify 里 `USE_PROFILES` **覆盖**而不是叠加 `ALLOWED_TAGS` / `ALLOWED_ATTR`。
    于是「顺手加个 profile 更保险」这句话在这份配置里是反的：加了它，下面那两张显式表整体作废，
    而界面**照旧正常渲染**——因为作废的方向是放宽。这一发是本文件唯一一条
    「防好意」的用例：改它的人大概率不觉得自己引入了漏洞。
    """
    module = _source_of(_MARKDOWN_MODULE)

    assert "USE_PROFILES" not in module, (
        "产地出现了 USE_PROFILES：它会覆盖显式白名单，让那两张表静默作废"
    )


def test_the_html_allowlist_keeps_img_and_input_out() -> None:
    """`img` 与 `input` 必须**不在**白名单里，且图片语法有文字降级。

    这一发的方向与寻常相反：它防的是「有人把被丢的东西修回来」。
    放 `img` 进来就同时放进了 `<img onerror>`（XSS 最经典的载体）与「浏览器带着管理员会话
    去请求答案里写的任意主机」；放 `input` 进来会让 GFM 任务列表变成表单控件，
    而这一格不该出现可交互表单元素。降级那一半（`image` 覆写）是**代价的可见性**：
    只删标签不补文字，图片就会静默消失，那是规矩 10 不许的静默。
    """
    module = _source_of(_MARKDOWN_MODULE)
    tags = _string_literals(module, "ALLOWED_TAGS")

    # 正对照在前：抽取式若写歪成空集，下面两条「不在表里」会**恒真**，这一发就成了空转的绿。
    assert {"p", "table", "a", "code"} <= tags, (
        f"从 ALLOWED_TAGS 抽出 {sorted(tags)}，连在用结构都不含——抽取式本身坏了，本发不可信"
    )
    assert "img" not in tags, "ALLOWED_TAGS 里出现了 img：外链图片与 onerror 一起放行了"
    assert "input" not in tags, "ALLOWED_TAGS 里出现了 input：任务列表会变成表单控件"
    assert "[图片未渲染：" in module, "图片的文字降级没了：被丢的内容会变成静默"


def test_the_image_override_is_a_method_table_loaded_via_use() -> None:
    """图片降级必须长成「`RendererObject` 对象字面量 + `use({ renderer: … })`」这一种形状。

    **这一族有两种写错法，且两种都不红**（各配一次真浏览器读数，2026-12-18）：

    1. `new Marked({ renderer: X })` —— 构造不吃这个键，Parser 里那句
       `this.options.renderer = this.options.renderer || new _Renderer()` 会把默认渲染器装回去；
    2. `parser.use({ renderer: new SomeRendererSubclass() })` —— 看着对，实际**一次都不生效**：
       marked 的 `use` 靠 `for (const prop in pack.renderer)` 遍历要覆写的键名，
       而 **class 方法不可枚举**，于是循环体空跑，
       `defaults.renderer` 反倒被换成一份**默认** `_Renderer`。

    两种错法的读数一模一样：marked 出默认 `<img>`，DOMPurify 按白名单把它抹掉
    （`KEEP_CONTENT` 只留 alt 文字），于是图片从「一行占位文字」退化成「整行消失」——
    正是规矩 10 要挡的静默，而 `make frontend-build` 与 `make test` 两侧全绿。
    所以判据只能建在**写法**上：类型名 `RendererObject` 在场、`image(` 是对象字面量的键、
    装载动作是 `use`、且构造调用里不出现 `renderer` 键。
    """
    module = _source_of(_MARKDOWN_MODULE)

    assert re.search(r"const IMAGE_FALLBACK: RendererObject = \{", module), (
        "图片降级不再是 RendererObject 对象字面量：改回 class 实例会让 use() 静默空跑"
    )
    assert re.search(r"^  image\(token: Tokens\.Image\): string \{", module, re.MULTILINE), (
        "image 不再是对象字面量里的方法键"
    )
    assert re.search(r"parser\.use\(\{ renderer: IMAGE_FALLBACK \}\)", module), (
        "渲染器覆盖不再经 use() 装载：构造那一路不吃 renderer 键"
    )
    assert "extends Renderer" not in module, (
        "产地又长出 Renderer 子类：class 方法不可枚举，use() 认不到它（见本发 docstring 第 2 条）"
    )
    ctor = re.search(r"new Marked\(\{[^}]*\}\)", module)
    if ctor is None:
        pytest.fail("找不到 Marked 的构造调用：装载点被改写，本发判据失效")
    assert "renderer" not in ctor.group(0), "renderer 被写进了构造函数参数：那一档不吃这个键"


def test_the_attribute_allowlist_drops_style_and_class() -> None:
    """`style` 与 `class` 必须不在属性白名单里；`align` 必须在。

    两枚都是 CSS 注入通道：`style` 直接执行声明，`class` 则把答案里的字符串变成
    「选中界面哪个既有规则」——后者能把一个隐藏的管理面板样式套到正文上。
    反过来钉 `align` 在场是因为**删它不会报错**：实测 marked 15 对 `|:---|` 发的是
    `align="left"` 而不是 `style="text-align:..."`，收了 `style` 而漏 `align` 才是最常见的写歪法
    （症状是「对齐的表格静默变成左对齐」，与「后端没回对齐」逐字同形）。
    """
    module = _source_of(_MARKDOWN_MODULE)
    attrs = _string_literals(module, "ALLOWED_ATTR")

    assert "style" not in attrs, "ALLOWED_ATTR 里出现了 style：CSS 注入通道打开"
    assert "class" not in attrs, "ALLOWED_ATTR 里出现了 class：答案可以套界面上的任意规则"
    assert "href" in attrs and "align" in attrs, (
        f"属性表缺承重格，现为 {sorted(attrs)}"
    )


def test_href_is_restricted_to_absolute_http() -> None:
    """href 的判据必须是「绝对 http(s)」这一枚正则，且真的传给了净化器。

    真浏览器侧两档都量过（2026-12-18，载荷 `data_href` / `md_js_link` / `relative_href`）：
    三发的 `href` 全部被摘掉，只剩 `<a>文字</a>`。相对链接在 SPA 里另有一种坏法：
    答案写 `/v1/documents` 会被浏览器按前端路由解析，一次点击就是一次意外导航。
    **这一枚正则的代价（它同时判死非 URL 的属性值）在
    `test_non_uri_attribute_values_are_declared_uri_safe` 那一发，两发放一起才是这条配置的全文。**
    """
    module = _source_of(_MARKDOWN_MODULE)

    assert re.search(r"ALLOWED_URI\s*:\s*Final|const ALLOWED_URI = /\^https\?:", module), (
        "产地不再有「绝对 http(s)」那枚 href 判据"
    )
    assert re.search(r"ALLOWED_URI_REGEXP:\s*ALLOWED_URI", module), (
        "href 判据没传给净化器：定义了一枚不生效的正则，是本闸最难从界面上看出来的一种写法"
    )


def test_non_uri_attribute_values_are_declared_uri_safe() -> None:
    """`align` / `colspan` / `rowspan` / `start` 必须同时出现在 `ADD_URI_SAFE_ATTR` 里。

    只把它们列进 `ALLOWED_ATTR` **不够**，而这条在源码层面完全看不出来。DOMPurify 的
    `_isValidAttribute` 次序是「名字在白名单 → 属 URI-safe 表则直接放行 → 否则**拿
    `ALLOWED_URI_REGEXP` 去匹配属性的值**」——那枚正则的名字骗人，它管的是**所有**属性值，
    不只是 href。于是收紧成 `^https?://` 会把每一个值不是 URL 的属性一起判死。
    实测（2026-12-18，真 Chrome，DOMPurify 3.5.1，逐轴 bisect）：同一份 `<th align="left">`，
    不带 `ALLOWED_URI_REGEXP` 时活、带上就死；补上 `ADD_URI_SAFE_ATTR` 后活，
    而**同一份配置下** `href="/rel"` 与 `href="javascript:…"` 仍被摘干净。

    症状值得写清，因为它会被读成别人的错：表格对齐整族丢失，而「后端没回对齐」与
    「我们把对齐判死了」在界面上逐字同形。这一发钉的就是这两者之间的唯一区别。
    """
    module = _source_of(_MARKDOWN_MODULE)
    safe = _string_literals(module, "NON_URI_ATTR")

    assert {"align", "colspan", "rowspan", "start"} == safe, (
        f"ADD_URI_SAFE_ATTR 的名单是 {sorted(safe)}，期望四枚表格属性都在（少一枚那一族就静默丢值）"
    )
    assert re.search(r"ADD_URI_SAFE_ATTR:\s*\[\.\.\.NON_URI_ATTR\]", module), (
        "名单定义了却没传给净化器——本仓最难从界面上看出来的一种写法"
    )
    assert re.search(r"ALLOWED_URI_REGEXP:\s*ALLOWED_URI", module), (
        "href 判据撤了：那就不需要 ADD_URI_SAFE_ATTR，但相对链接与 mailto 会一起放回来"
    )


def test_external_links_are_hardened_once_at_module_scope() -> None:
    """属性钩子只装一次，且同时写 `target` 与 `rel="noopener noreferrer"`。

    DOMPurify **没有**逐次调用的 `hooks` 参数，钩子只能挂实例——所以「在 sanitize 的选项里
    传 hooks」这种写法会静默失效（选项被忽略，不报错），外链就裸着开新标签，
    新页面拿到 `window.opener.location` 就能把管理后台导航走（tabnabbing）。
    数量判据是 1：装两遍不会崩，但「谁加了这一遍」会变成考古问题。
    """
    module = _source_of(_MARKDOWN_MODULE)

    assert module.count("addHook(") == 1, "属性钩子的装点不是恰好一处"
    assert "afterSanitizeAttributes" in module
    assert re.search(r'setAttribute\(\s*[\'"]rel[\'"]\s*,\s*[\'"]noopener noreferrer[\'"]', module)
    assert re.search(r'setAttribute\(\s*[\'"]target[\'"]\s*,\s*[\'"]_blank[\'"]', module)


def _string_literals(text: str, constant: str) -> set[str]:
    """从 `const <name> ... = [ 'a', 'b', ... ]` 里抽出字面量集合。

    解析式而不是子串：直接问「`'img'` 在不在文件里」会命中产地 docstring 里那句
    「**`img` 与 `input` 不在表里**」，于是这一发永远是绿的假话（注释剥除只护住
    `//` 与 `/* */` 两族，而这张表本身就长在注释里）。
    """
    body = re.search(rf"const {constant}[^=]*=\s*\[(.*?)\];", text, re.DOTALL)
    if body is None:
        pytest.fail(f"产地里找不到常量 {constant}：白名单被改名或删掉了")
    return {item.group(1) for item in re.finditer(r"'([^']*)'", body.group(1))}


# --------------------------------- 5. 两支渲染的边界（流式 vs 落定）


def _statement(text: str, marker: str) -> str:
    """取从 `marker` 起、到下一条 `\n);` 为止的那一条语句。

    **为什么不能直接在整份文件上找判定式**：M3 那发变异就是这么混过去的——把 `richHtml`
    里的 `props.streaming === true` 改成 `!== false` 后，全文件搜 `=== true` **仍然命中**
    `isEmptyStreaming` 那一条，于是这一发拿到一次空转的绿。
    「某判定住在哪条语句里」必须按语句切，不按文件名切。
    """
    start = text.find(marker)
    if start < 0:
        pytest.fail(f"找不到语句 {marker!r}：判定被改名或删掉了")
    end = text.find("\n);", start)
    if end < 0:
        pytest.fail(f"{marker!r} 之后没有语句结束符：写法变了，本发的切法要跟着改")
    return text[start:end]


def test_the_rich_branch_is_gated_on_the_round_being_settled() -> None:
    """`richHtml` 在 `streaming === true` 时必须是 null。

    流式期逐帧重解析整段正文，两件事一起坏：复杂度 O(帧数 x 全文长度)，
    以及**半截 markdown 的结构会反复变形**（未闭合的 `|---|` 先是一行字，闭合后突然成表格）。
    写成 `streaming !== false` 一类的反向判定，在 `streaming` 为 undefined 的历史回合上
    恰好也成立，所以真正承重的是「只有真值才走纯文本」这一支——由这一发点名。

    **本发的第一版是空转的**：它按整份文件搜 `props.streaming === true`，而 `isEmptyStreaming`
    那条里也有同样的式子，于是 M3 变异（把它改成 `!== false`）拿到一次绿的假读数。
    改成按**语句**切（`_statement`）之后才杀掉——本文件唯一一条「变异复验逼出来的修法」。
    """
    block = _source_of(_ANSWER_BLOCK)
    rich = _statement(block, "const richHtml = computed(")

    assert "props.streaming === true" in rich, (
        "落定判定不再是「streaming 为真则退回纯文本」"
    )
    assert "props.answer.text === ''" in rich, "空正文不再走纯文本支：空串会被渲染成一个空 div"
    assert re.search(r'<div v-if="richHtml !== null"', block), "富文本支不再以 richHtml 为准入"


def test_the_rich_container_does_not_carry_pre_wrap() -> None:
    """`.answer__markdown` 那条规则里不许有 `white-space: pre-wrap`。

    markdown 源里块与块之间本来就有换行，而 `breaks: true` 已经把行内换行转成 `<br>`。
    两者都留着，每个段落之间就多出一整行空白——症状被读成「样式没生效」，
    于是下一位会去加 `!important`，而不是去掉那个已经生效的 `pre-wrap`。
    对照组：`.answer__text`（纯文本那一支）**必须仍然带** `pre-wrap`，
    否则流式期的换行会一起丢——那是另一个缺陷，不是这一发的修法。
    """
    style = _style_block(_source_of(_ANSWER_BLOCK))

    rich = re.search(r"\n\.answer__markdown \{([^}]*)\}", style)
    if rich is None:
        pytest.fail("富文本容器的样式规则不在场：v-html 注进来的结构会拿默认样式")
    assert "white-space" not in rich.group(1), (
        ".answer__markdown 带上了 white-space：与 breaks: true 叠起来就是每段之间多一行空白"
    )

    plain = re.search(r"\n\.answer__text \{([^}]*)\}", style)
    assert plain is not None and "pre-wrap" in plain.group(1), (
        ".answer__text 丢了 white-space: pre-wrap：流式期的换行会一起丢"
    )


def _style_block(text: str) -> str:
    """取 `.vue` 的 `<style>` 段。

    带注释剥除的那份文本里，CSS 注释也被去掉了（`/* */` 同一族），
    所以这里能安全地按 `{` `}` 找规则块。只找第一条同名规则——同名第二处出现由 ruff 之外的
    样式检查管，本闸不重复。
    """
    match = re.search(r"<style[^>]*>(.*?)</style>", text, re.DOTALL)
    if match is None:
        pytest.fail("答案块里没有 <style> 段")
    return "\n" + match.group(1)


def test_the_stream_error_hint_is_conditional_on_there_being_text() -> None:
    """`stream_error` 的下半句必须按「这一轮吐过字没有」分两支。

    本文件里唯一一条**修假话**而不是防漏洞的用例。原来这里是一句无条件的
    「这一轮已经吐出的正文保留在上面」——而 `stream_error` 完全可以赶在任何 `delta` 之前到，
    那时上面是空的。台账第 12 条规矩（留痕不许静默）在这里的反面形态是
    「提示不许替不存在的事实背书」：一句说「正文还在」的话会让用户去滚找一段并不存在的文字，
    而这一格真正要传达的是「一个字都没出」。
    """
    block = _source_of(_ANSWER_BLOCK)

    assert re.search(r":description=\"streamErrorHint\"", block), (
        "stream_error 的回执不再是条件句：那半句「正文保留在上面」会退回无条件"
    )
    assert re.search(r"props\.answer\.text === ''", block)
    assert block.count("这一轮已经吐出的正文保留在上面。") == 1, (
        "「正文保留在上面」出现了不止一次：无条件的那一份没删干净"
    )
