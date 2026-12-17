"""Markdown 切分：清洗链接 → 按标题切小节 → 节内按字符打包。

针对本项目的语料特点做了两件事：

1. **链接清洗**：攻略里夹着携程的跟踪链接（单条 300+ 字符，全库约 39% 的字符都是 URL），
   直接 embedding 会把向量带脏、还会浪费 token；这里把
   ``[携程](https://...)`` 压成 ``携程``，URL 收进 ``source_urls`` 用于溯源。
2. **结构优先**：先按 Markdown 标题切小节（Day1 / Day2 / 美食 / 小贴士 天然就是检索单元），
   节内超过 ``max_chars`` 才递归切；游记没有小标题，就按段落合并。

全部是纯函数，不依赖 Qdrant / 模型，测试直接跑。
"""

from __future__ import annotations

import re

from app.knowledge.schemas import Chunk, Document

__all__ = [
    "DEFAULT_CHUNK_CHARS",
    "DEFAULT_OVERLAP_CHARS",
    "clean_markdown",
    "chunk_document",
    "extract_title",
    "split_sections",
]

DEFAULT_CHUNK_CHARS = 420
"""单个片段的目标长度上限（字符）。中文 1 字 ≈ 1 token，留足上下文预算。"""

DEFAULT_OVERLAP_CHARS = 60
"""相邻片段重叠字符数，避免把一句话从中间切断后两边都检索不到。"""

MIN_CHUNK_CHARS = 60
"""小于这个长度的片段会尝试并入相邻片段（避免产生无意义碎片）。"""

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_LINK_RE = re.compile(r"!?\[([^\]]*)\]\(\s*([^)\s]+)[^)]*\)")
_BARE_URL_RE = re.compile(r"https?://\S+")
_SENTENCE_RE = re.compile(r"(?<=[。！？!?；;\n])")


def clean_markdown(text: str) -> tuple[str, tuple[str, ...]]:
    """清洗 Markdown 正文。

    :return: ``(清洗后的文本, 正文里出现过的外链元组)``
    """
    urls: list[str] = []

    def _replace_link(match: re.Match[str]) -> str:
        label = (match.group(1) or "").strip()
        url = (match.group(2) or "").strip()
        is_image = match.group(0).startswith("!")
        # 图片只保留 alt 文本（图片 URL 对回答无意义，也不进溯源链接）。
        if not is_image and url.startswith(("http://", "https://")):
            urls.append(url)
        # 图片保留 alt 文本（``![alt](img)`` → ``alt``），普通链接保留链接文字。
        return label

    cleaned = _LINK_RE.sub(_replace_link, text)
    cleaned = _BARE_URL_RE.sub("", cleaned)
    # 连续空行压成两行，行尾空白去掉。
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    seen: dict[str, None] = {}
    for url in urls:
        seen.setdefault(url, None)
    return cleaned.strip(), tuple(seen)


def extract_title(text: str, fallback: str) -> str:
    """取文档标题：第一个一级标题，没有就用文件名。"""
    for line in text.splitlines():
        match = _HEADING_RE.match(line.strip())
        if match and len(match.group(1)) == 1:
            return match.group(2).strip() or fallback
    return fallback


def split_sections(text: str) -> list[tuple[str, str]]:
    """按 Markdown 标题切小节。

    :return: ``[(小节标题, 小节正文)]``；标题前的引言小节标题为空串。
        二级标题 + 三级标题会拼成 ``Day3｜登高 & 人文 / 方案 A 自然向``。
    """
    sections: list[tuple[str, str]] = []
    buffer: list[str] = []
    h2 = ""
    h3 = ""
    current = ""

    def _flush() -> None:
        body = "\n".join(buffer).strip()
        buffer.clear()
        if body:
            sections.append((current, body))

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        match = _HEADING_RE.match(line.strip())
        if not match:
            buffer.append(line)
            continue
        level = len(match.group(1))
        title = match.group(2).strip()
        _flush()
        if level == 1:
            # 一级标题是文档标题，本身不作为小节（正文若在它下面按空标题处理）
            h2 = h3 = ""
            current = ""
            continue
        if level == 2:
            h2, h3 = title, ""
            current = title
        else:
            h3 = title
            current = f"{h2} / {h3}" if h2 else h3

    _flush()
    return sections


def _split_long_paragraph(paragraph: str, max_chars: int) -> list[str]:
    """把超长段落按句末标点切开，仍超长就硬切。"""
    pieces: list[str] = []
    for sentence in _SENTENCE_RE.split(paragraph):
        sentence = sentence.strip()
        if not sentence:
            continue
        while len(sentence) > max_chars:
            pieces.append(sentence[:max_chars])
            sentence = sentence[max_chars:]
        if sentence:
            pieces.append(sentence)
    return pieces or [paragraph[:max_chars]]


def _overlap_tail(text: str, overlap: int) -> str:
    """取上文的末尾 ``overlap`` 字符，尽量从「，。；」后开始，保证语义完整。"""
    if overlap <= 0 or len(text) <= overlap:
        return "" if overlap <= 0 else text
    tail = text[-overlap:]
    for index, char in enumerate(tail):
        if char in "。！？；，、!?;,":
            return tail[index + 1 :].strip()
    return tail.strip()


def _pack_units(units: list[str], max_chars: int, overlap: int) -> list[str]:
    """把段落/句子单元打包成不超过 ``max_chars`` 的片段。"""
    chunks: list[str] = []
    current = ""
    for unit in units:
        unit = unit.strip()
        if not unit:
            continue
        if not current:
            current = unit
            continue
        if len(current) + 1 + len(unit) <= max_chars:
            current = f"{current}\n{unit}"
            continue
        chunks.append(current)
        tail = _overlap_tail(current, overlap)
        merged = f"{tail}\n{unit}".strip() if tail else unit
        # 加上重叠后可能超长：重叠部分让位，保证不越界。
        current = merged if len(merged) <= max_chars else unit
    if current:
        chunks.append(current)
    return chunks


def _merge_tiny_chunks(chunks: list[str], min_chars: int, max_chars: int) -> list[str]:
    """把小碎片合并到相邻片段（只在不超过 ``max_chars`` 时合并，避免合并后越界）。"""
    if not chunks:
        return []
    merged: list[str] = [chunks[0]]
    for chunk in chunks[1:]:
        candidate = f"{merged[-1]}\n{chunk}"
        if len(merged[-1]) < min_chars and len(candidate) <= max_chars:
            merged[-1] = candidate
        else:
            merged.append(chunk)
    if len(merged) > 1 and len(merged[-1]) < min_chars:
        candidate = f"{merged[-2]}\n{merged[-1]}"
        if len(candidate) <= max_chars:
            merged[-2] = candidate
            merged.pop()
    return merged


def _chunk_section_text(
    body: str,
    *,
    max_chars: int,
    overlap: int,
) -> list[str]:
    """小节正文 → 片段列表。"""
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", body) if part.strip()]
    units: list[str] = []
    for paragraph in paragraphs:
        if len(paragraph) <= max_chars:
            units.append(paragraph)
        else:
            units.extend(_split_long_paragraph(paragraph, max_chars))
    return _merge_tiny_chunks(_pack_units(units, max_chars, overlap), MIN_CHUNK_CHARS, max_chars)


def chunk_document(
    document: Document,
    *,
    max_chars: int = DEFAULT_CHUNK_CHARS,
    overlap: int = DEFAULT_OVERLAP_CHARS,
) -> list[Chunk]:
    """把一篇文档切成片段（顺序稳定，同输入永远得到同样的片段列表）。"""
    cleaned, urls = clean_markdown(document.text)
    if urls and not document.source_urls:
        document = Document(
            kind=document.kind,
            city=document.city,
            city_slug=document.city_slug,
            title=document.title,
            relative_path=document.relative_path,
            text=document.text,
            source_urls=urls,
        )

    chunks: list[Chunk] = []
    for section, body in split_sections(cleaned):
        for text in _chunk_section_text(body, max_chars=max_chars, overlap=overlap):
            chunks.append(
                Chunk(
                    document=document,
                    index=len(chunks),
                    section=section,
                    text=text.strip(),
                )
            )
    return chunks
