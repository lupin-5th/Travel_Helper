"""知识库切分：链接清洗、标题切节、片段长度与可重复性。"""

from __future__ import annotations

from app.knowledge.chunking import (
    DEFAULT_CHUNK_CHARS,
    clean_markdown,
    chunk_document,
    extract_title,
    split_sections,
)
from app.knowledge.schemas import Document


def _document(text: str, *, kind: str = "guide", title: str = "测试文档") -> Document:
    return Document(
        kind=kind,  # type: ignore[arg-type]
        city="济南",
        city_slug="jinan",
        title=title,
        relative_path=f"Travel_Guide/jinan/docs/{title}.md",
        text=text,
    )


def test_clean_markdown_strips_tracking_urls_and_keeps_text() -> None:
    raw = (
        "推荐把子肉[携程](https://m.ctrip.com/webapp/you/community/detail?"
        "articleId=1&flow_extra=eyJp%3D%3D&sid=2)。还有裸链接 https://example.com/a 也要去掉。"
    )
    cleaned, urls = clean_markdown(raw)
    assert "https://" not in cleaned
    assert "携程" in cleaned
    assert "把子肉" in cleaned
    assert urls == ("https://m.ctrip.com/webapp/you/community/detail?articleId=1&flow_extra=eyJp%3D%3D&sid=2",)


def test_clean_markdown_deduplicates_urls_and_keeps_image_alt() -> None:
    raw = "甲[携程](https://a.example/1) 乙[携程](https://a.example/1)\n\n![泉眼](https://img.example/1.png)\n\n丙"
    cleaned, urls = clean_markdown(raw)
    assert urls == ("https://a.example/1",)
    assert "泉眼" in cleaned
    assert "![" not in cleaned  # 图片语法被压成 alt 文本
    assert cleaned.count("携程") == 2


def test_extract_title_prefers_h1_then_fallback() -> None:
    assert extract_title("# 标题甲\n\n正文", "fallback") == "标题甲"
    assert extract_title("正文没有标题", "文件名") == "文件名"


def test_split_sections_builds_h2_h3_paths() -> None:
    text = """# 文档标题

引言一段。

## Day1｜泉水线

第一段。

### 方案 A

A 的内容。

### 方案 B

B 的内容。

## 美食

吃的内容。
"""
    sections = split_sections(text)
    titles = [title for title, _ in sections]
    assert titles == ["", "Day1｜泉水线", "Day1｜泉水线 / 方案 A", "Day1｜泉水线 / 方案 B", "美食"]
    assert "引言一段" in sections[0][1]
    assert "A 的内容" in sections[2][1]


def test_chunk_document_splits_long_section_with_overlap() -> None:
    paragraph = "趵突泉三股泉眼翻涌不息，碧水粼粼，亭台回廊依泉而建。" * 20
    document = _document(f"# 文档\n\n## 长小节\n\n{paragraph}\n")
    chunks = chunk_document(document, max_chars=200, overlap=30)
    assert len(chunks) >= 3
    assert all(chunk.char_len <= 200 for chunk in chunks)
    # 相邻片段有重叠（不是硬切断）
    assert chunks[0].text[-10:] in chunks[1].text or chunks[1].text[:10] in chunks[0].text


def test_chunk_document_is_deterministic() -> None:
    document = _document("# 标题\n\n## A\n\n内容一二三。\n\n## B\n\n内容四五六。\n")
    first = chunk_document(document)
    second = chunk_document(_document(document.text))
    assert [(c.section, c.text, c.index) for c in first] == [
        (c.section, c.text, c.index) for c in second
    ]


def test_chunk_citation_and_payload() -> None:
    document = _document("# 文档\n\n## Day1｜泉水线\n\n趵突泉门票 40 元。\n")
    chunks = chunk_document(document)
    chunk = next(item for item in chunks if item.section == "Day1｜泉水线")
    payload = chunk.payload()
    assert payload["kind"] == "guide"
    assert payload["city"] == "济南"
    assert payload["city_slug"] == "jinan"
    assert payload["section"] == "Day1｜泉水线"
    assert payload["doc"] == "测试文档"
    assert payload["embedding_model"] == "jina-clip-v2-text"
    assert "攻略·济南" in chunk.citation


def test_chunk_document_records_source_urls() -> None:
    document = _document("# 文档\n\n## A\n\n推荐[携程](https://example.com/a)和[马蜂窝](https://example.com/b)。\n")
    chunks = chunk_document(document)
    assert chunks[0].document.source_urls == ("https://example.com/a", "https://example.com/b")
    assert chunks[0].payload()["source_urls"] == ["https://example.com/a", "https://example.com/b"]


def test_default_chunk_size_applies_to_real_corpus_shape() -> None:
    body = "内容。" * 400
    chunks = chunk_document(_document(f"# T\n\n## A\n\n{body}\n"))
    assert len(chunks) > 1
    assert all(chunk.char_len <= DEFAULT_CHUNK_CHARS + 20 for chunk in chunks)
