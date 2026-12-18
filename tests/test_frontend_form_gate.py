"""`<a-form>` 的提交通路闸（P8 第一轮）。

Ant Design Vue 的 `Form` 把 `emit('finish', values)` 整段包在 `if (props.model)` 里，
`validateFields` 在没有 `model` 时直接 reject（`ant-design-vue` 4.2.2 的 `Form` 实现）。
于是**少绑一枚 `:model` 的表单，点提交与按回车都是零请求零报错**——不红、不响、不跳，
只是什么都不发生。

这是本仓最恨的那一族（规矩 10）：登录页坏成这个样子时，用户读到的是「按钮坏了」，
而真因是一枚可选 prop。`vue-tsc` 抓不到它——`model` 在声明里本就是可选的，且自动引入的
`components.d.ts` 自带 `@ts-nocheck`（见 `rules/web.md`「为什么界面比后端更需要判据」）。
所以只能有一道按源码结构说话的闸。

`make test` 是 `frontend/` 唯一的执行入口（`make lint` / `make type` 只跑 Python），
本文件读源文本、**不需要 node 在场，且 `frontend/src` 不在场时是红不是跳**。

**本闸的天花板**：它证的是「凡发 `finish` 的表单都带了 model」，不证「点了真能登进去」。
后者是一次真浏览器 A/B（同一份页面，唯一差异是 `:model`），
逐条读数在 `docs/progress/p8-round1.md`「登录按钮不发请求」那一节。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_FRONTEND_SRC = _REPO_ROOT / "frontend" / "src"

#: 已交付的登录页。点名它是因为「全仓所有 finish 表单都带 model」在**零枚** finish 表单时
#: 会静默变成恒真——那一档空转由点名用例挡住，而不是由普遍那发的循环挡住。
_LOGIN_PAGE: Final[str] = "features/auth/LoginPage.vue"

#: `<a-form …>` 的开标签。属性可以换行写，所以吃到右尖括号为止（DOTALL）；
#: `(?![\w-])` 是为了**不**匹配 `<a-form-item`——短前缀会把每一行字段都当成一张表单。
_FORM_OPEN_TAG: Final[re.Pattern[str]] = re.compile(r"<a-form(?![\w-])[^>]*?>", re.DOTALL)

_HTML_COMMENT: Final[re.Pattern[str]] = re.compile(r"<!--.*?-->", re.DOTALL)

#: `@finish` 与 `:model` 都要求「冒号/@ 前缀 + 等号 + 非空绑定值」。
#: 裸 `model="form"` 不算：那是把字符串字面量 `"form"` 交给一个对象 prop，
#: 过的是 antd 的真值判定而不是表单的数据源，正好是「看着像修好了」的另一种坏法。
_FINISH_BOUND: Final[re.Pattern[str]] = re.compile(r"[:@]finish\s*=\s*[\"'][^\"']+[\"']")
_MODEL_BOUND: Final[re.Pattern[str]] = re.compile(r":[a-zA-Z]*model\s*=\s*[\"'][^\"']+[\"']")


def _rel(path: Path) -> str:
    return path.relative_to(_REPO_ROOT).as_posix()


def _vue_files() -> list[Path]:
    if not _FRONTEND_SRC.is_dir():
        pytest.fail(f"前端源目录不在场：{_rel(_FRONTEND_SRC)}（本闸不 skip）")
    files = sorted(p for p in _FRONTEND_SRC.rglob("*.vue") if p.is_file())
    if not files:
        pytest.fail(f"{_rel(_FRONTEND_SRC)} 里没有任何 .vue 文件——本闸的空转防护失效")
    return files


def _template_of(path: Path) -> str:
    """模板段且剥掉 HTML 注释。

    剥注释是必需的而不是整洁癖：本仓的 `.vue` 注释成段讨论被点名的属性名
    （`LoginPage.vue` 就在解释 `:model` 为什么不是装饰），按原文扫会红在注释上——
    那是 `rules/web.md` 记过的「判据抓到自己」形状。
    """
    text = path.read_text(encoding="utf-8")
    match = re.search(r"<template>(.*)</template>", text, re.DOTALL)
    if match is None:
        pytest.fail(f"{_rel(path)} 没有 <template> 段——本闸只看模板，读不到它就得知道")
    return _HTML_COMMENT.sub(" ", match.group(1))


def _form_tags(relative: str) -> list[str]:
    path = _FRONTEND_SRC / relative
    if not path.is_file():
        pytest.fail(f"{_rel(path)} 不在场——表单通路的点名对象被移走了")
    return _FORM_OPEN_TAG.findall(_template_of(path))


def test_every_form_that_emits_finish_binds_a_model() -> None:
    """凡绑了 `@finish` 的 `<a-form>`，同一个开标签里必须绑非空 `:model`。"""
    offenders: list[str] = []
    examined = 0
    for path in _vue_files():
        for tag in _FORM_OPEN_TAG.findall(_template_of(path)):
            if not _FINISH_BOUND.search(tag):
                continue
            examined += 1
            if not _MODEL_BOUND.search(tag):
                offenders.append(_rel(path))
    if examined == 0:
        pytest.fail(
            "全仓没有任何 `<a-form>` 绑 `@finish`：本闸空转。"
            "若表单改走手工提交通路（`@ok` + 自校验），请连同本闸与点名用例一起改口"
        )
    assert not offenders, "这些表单绑了 @finish 却没绑 :model，点提交会零请求零报错：" + "、".join(
        offenders
    )


def test_the_login_page_submits_through_the_finish_and_model_pair() -> None:
    """点名登录页：它仍是「`@finish` + `:model`」这一对，且解析器真读到了那张表单。

    两件事压在这一发上。防空转——普遍那发在「没人绑 finish」时会退化成恒真，
    而登录通路的形状不该靠一条普遍规则的边界情形来保证。钉扫描器本身——开标签计数为 1，
    若有人改掉 `<a-form` 的写法或正则漏掉跨行属性，这里先红，
    而不是让普遍那发安静地扫到零枚。
    """
    tags = _form_tags(_LOGIN_PAGE)
    assert len(tags) == 1, f"登录页读到 {len(tags)} 枚 a-form 开标签，预期 1 枚：闸的解析形状变了"
    tag = tags[0]
    assert _FINISH_BOUND.search(tag), "登录页不再经 @finish 提交：本闸的点名对象失效"
    assert _MODEL_BOUND.search(tag), "登录页的表单没绑 :model：点提交与按回车都不会发出请求"


def test_the_tag_pattern_does_not_match_form_items() -> None:
    """`<a-form-item>` 不是表单。

    短前缀匹配会把每一行字段读成一张表单：那样字段级永远没有 `@finish`，
    普遍那发只是变松不变错——**但它同时抬高 examined 的读数**，
    让人以为全仓有好几张表单。判据自己的读数要干净。
    """
    found = _FORM_OPEN_TAG.findall('<a-form-item label="库名"><a-input /></a-form-item>')
    assert found == [], f"开标签正则误把 a-form-item 当成表单：{found}"
