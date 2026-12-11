"""
使用文档：读取项目 docs/ 目录下的 Markdown 文件渲染展示（只读，不提供在线编辑）

目录约定：
docs/
  ├── 环境搭建指南/*.md
  ├── 版本说明/*.md
  └── FAQ/*.md
子目录名即文档分类名。
"""
import os

import os
import re
import unicodedata

import markdown as md_lib
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from app.database import PROJECT_ROOT
from app.templating import render

router = APIRouter(prefix="/docs")

DOCS_DIR = os.path.join(PROJECT_ROOT, "docs")

# python-markdown 扩展：extra(含表格/代码块) + toc(标题锚点)
MD_EXTENSIONS = ["extra", "toc"]


def _github_slug(value: str, separator: str) -> str:
    """
    按 GitHub 的规则由标题生成锚点：转小写 -> 去掉标点和符号（保留空格与 "-")
    -> 空格换成 "-"。与文档中手写目录的链接（如 #1-整体流程总览）保持一致。

    不能用 toc 默认的 slugify（会丢弃全部中文，锚点退化成 "1"、"2"）；
    也不能直接用 slugify_unicode（结尾连字符的处理与 GitHub 不同）。

    与 GitHub 对齐的三个细节：
    1. 表情符号及其跟随的变体选择符（不可见字符）都要去掉；
    2. 标题中间的空格一律换成 "-"，即使两侧是表情（"（EnvPilot）🤖" -> "envpilot-"）；
    3. 标题里原有的 "-" 保留（"torch-npu" 不会变成 "torchnpu"）。
    """
    value = unicodedata.normalize("NFKC", value).lower()
    kept = []
    for ch in value:
        # 变体选择符（如 🖐️ 结尾不可见的 U+FE0F，Unicode 类别为 Mn 而非 Cf）一并去掉
        code = ord(ch)
        if 0x180B <= code <= 0x180D or 0xFE00 <= code <= 0xFE0F or 0xE0100 <= code <= 0xE01EF:
            continue
        if ch in (" ", "-"):
            kept.append(ch)
        elif unicodedata.category(ch).startswith(("P", "S", "Cf")):
            continue  # 标点、符号（含表情与变体选择符）、格式字符
        else:
            kept.append(ch)
    return "".join(kept).replace(" ", separator)


MD_EXTENSION_CONFIGS = {
    "toc": {
        "slugify": _github_slug,
        # 文档首个 h1 是文章标题，不进入页内目录
        "toc_depth": "2-6",
    },
}


def _render_markdown(text: str):
    """渲染 Markdown，返回 (正文 HTML, 页内目录)。
    目录元素形如 {"id": 锚点, "name": 标题文本, "level": 层级, "children": [...]}
    """
    converter = md_lib.Markdown(extensions=MD_EXTENSIONS, extension_configs=MD_EXTENSION_CONFIGS)
    html = converter.convert(text)
    return html, converter.toc_tokens


def _scan_docs() -> dict:
    """扫描文档目录：{分类名: [文件名, ...]}（按名称排序）"""
    result = {}
    if not os.path.isdir(DOCS_DIR):
        return result
    for category in sorted(os.listdir(DOCS_DIR)):
        cat_dir = os.path.join(DOCS_DIR, category)
        if not os.path.isdir(cat_dir):
            continue
        files = [f for f in os.listdir(cat_dir) if f.endswith(".md")]
        if files:
            result[category] = sorted(files)
    return result


def _safe_path(category: str, filename: str):
    """防止路径穿越：拼接后必须仍位于 DOCS_DIR 内"""
    path = os.path.abspath(os.path.join(DOCS_DIR, category, filename))
    if not path.startswith(os.path.abspath(DOCS_DIR) + os.sep):
        return None
    return path


@router.get("")
def doc_list(request: Request):
    categories = _scan_docs()
    return render(request, "docs/list.html", {
        "active": "docs", "categories": categories,
    })


@router.get("/{category}/{filename}")
def doc_detail(category: str, filename: str, request: Request):
    if not filename.endswith(".md"):
        filename += ".md"
    path = _safe_path(category, filename)
    if path is None or not os.path.isfile(path):
        return RedirectResponse("/docs?err=文档不存在", status_code=303)
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    html, toc = _render_markdown(text)
    return render(request, "docs/detail.html", {
        "active": "docs", "category": category, "filename": filename,
        "doc_html": html, "toc": toc, "categories": _scan_docs(),
    })
