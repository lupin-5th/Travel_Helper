"""行程导出渲染：结构化行程 → PDF / PNG。

本模块把前端格式（camelCase）的「行程 + 预算」渲染成可下载的二进制文件，
供后端 POST /api/export 直接作为响应体返回：

    from app.exporting import build_itinerary_pdf, build_itinerary_png

    pdf_bytes = build_itinerary_pdf(itinerary, budget)
    png_bytes = build_itinerary_png(itinerary, budget)

设计要点：

- 输入只读：所有归一化都生成新的数据结构，绝不修改调用方传入的 dict；
- 容错优先：字段缺失 / 为空 / 类型不对时跳过对应片段，缺到没有内容时渲染
  「暂无行程安排」，正常输入绝不抛异常；
- PDF 用 reportlab platypus（A4）：中文用 STSong-Light CID 字体，模块内只注册一次；
  注册失败时降级 Helvetica 并把无法编码的字符替换为 ?。长文本交给 Paragraph
  自动换行 / 跨页拆分；
- PNG 用 Pillow 手绘白色卡片：画布宽 1600px，高度按内容自适应并设上限，
  超出上限时截断内容并注明「内容过长已截断」；中文字体按平台候选路径查找，
  找不到时退回 ImageFont.load_default()（只告警，不抛异常）。

两种格式的内容保持一致：标题 → 概要（目的地 / 日期 / 生成时间）→ 按天景点 → 预算 → 页脚。
"""

from __future__ import annotations

import io
import logging
import math
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Final
from xml.sax.saxutils import escape as _xml_escape

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.platypus import (
    LongTable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# 展示文案与类别映射                                                          #
# --------------------------------------------------------------------------- #
TITLE_TEXT: Final[str] = "行迹 AI · 旅行行程单"
FOOTER_TEXT: Final[str] = "本文件由行迹 AI 后端根据结构化行程生成"
EMPTY_ITINERARY_TEXT: Final[str] = "暂无行程安排"
EMPTY_SPOTS_TEXT: Final[str] = "暂无景点安排"
DATE_TBD_TEXT: Final[str] = "日期待定"
DESTINATION_TBD_TEXT: Final[str] = "目的地待定"
UNNAMED_SPOT_TEXT: Final[str] = "未命名景点"
TRUNCATED_TEXT: Final[str] = "内容过长已截断"
TIME_PLACEHOLDER: Final[str] = "—"

#: 行程景点类别 → 中文展示名（未知类别原样展示）。
SPOT_CATEGORY_LABELS: Final[dict[str, str]] = {
    "sight": "景点",
    "food": "餐饮",
    "transport": "交通",
    "hotel": "住宿",
    "activity": "体验",
}

#: 预算类别 → 中文展示名（未知类别原样展示）。
BUDGET_CATEGORY_LABELS: Final[dict[str, str]] = {
    "tickets": "门票",
    "hotel": "酒店",
    "food": "餐饮",
    "transport": "交通",
}

# 单元格 / 块级文本的长度上限：避免恶意超长字段把表格撑破（备注另行按段落渲染）。
_MAX_PDF_NAME_CHARS: Final[int] = 120
_MAX_PDF_ADDRESS_CHARS: Final[int] = 200
_MAX_PDF_NOTE_CHARS: Final[int] = 4000
_MAX_PDF_BUDGET_LABEL_CHARS: Final[int] = 40
_MAX_PDF_BUDGET_NOTE_CHARS: Final[int] = 80
_MAX_PNG_NOTE_CHARS: Final[int] = 800
_MAX_PNG_BUDGET_LABEL_CHARS: Final[int] = 80


# --------------------------------------------------------------------------- #
# 通用文本 / 数字辅助                                                          #
# --------------------------------------------------------------------------- #
def _sanitize_text(text: str) -> str:
    """去掉不可见控制字符，把制表符换成空格（保留换行，交给各渲染器处理）。"""
    characters: list[str] = []
    for character in text.replace("\r\n", "\n").replace("\r", "\n"):
        if character == "\n":
            characters.append(character)
        elif character == "\t":
            characters.append("    ")
        elif character.isprintable():
            characters.append(character)
    return "".join(characters)


def _as_text(value: Any) -> str:
    """把任意值安全转成展示文本：None / 空 → 空串，不抛异常。"""
    if value is None:
        return ""
    if isinstance(value, str):
        text = value
    else:
        try:
            text = str(value)
        except Exception:  # pragma: no cover - 极端对象的 __str__ 抛错
            return ""
    return _sanitize_text(text).strip()


def _single_line(text: str) -> str:
    """把多行文本压成一行（用于标题 / 名称 / 表头等单行字段）。"""
    parts = [part.strip() for part in text.replace("\r", "\n").split("\n")]
    return " ".join(part for part in parts if part)


def _first_text(*values: Any) -> str:
    """返回第一个非空文本（用于兼容字段别名）。"""
    for value in values:
        text = _as_text(value)
        if text:
            return text
    return ""


def _clip(text: str, limit: int, suffix: str = "…") -> str:
    """按字符数截断文本并追加省略标记。"""
    if limit <= 0 or len(text) <= limit:
        return text
    keep = max(0, limit - len(suffix))
    return text[:keep] + suffix


def _to_number(value: Any) -> float | None:
    """尽量把金额转成有限数字；无法解析返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        cleaned = value.strip().replace(",", "").replace("，", "")
        if cleaned.endswith("元"):
            cleaned = cleaned[:-1].strip()
        try:
            number = float(cleaned)
        except ValueError:
            return None
    else:
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def _format_number(number: float) -> str:
    """数字 → 紧凑文本：整数省略小数点，小数最多保留两位。"""
    if float(number).is_integer():
        return str(int(number))
    return f"{number:.2f}".rstrip("0").rstrip(".")


def _format_money(value: Any, currency: str = "CNY") -> str:
    """金额 → 展示文本；CNY 用 ¥ 前缀，其他币种保留代码，无法解析时原样展示。"""
    number = _to_number(value)
    if number is None:
        return _as_text(value) if isinstance(value, str) else ""
    code = _single_line(_as_text(currency)).upper() or "CNY"
    text = _format_number(number)
    if code in {"CNY", "RMB"}:
        return f"¥{text}"
    return f"{text} {code}"


def _generated_at() -> str:
    """生成本次导出的时间文本（YYYY-MM-DD HH:MM）。"""
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _date_range_text(start: Any, end: Any) -> str:
    """日期范围文案：startDate → endDate，任一端缺失显示「日期待定」。"""
    start_text = _single_line(_as_text(start))
    end_text = _single_line(_as_text(end))
    if start_text and end_text:
        return f"{start_text} → {end_text}"
    if start_text:
        return f"{start_text} → {DATE_TBD_TEXT}"
    if end_text:
        return f"{DATE_TBD_TEXT} → {end_text}"
    return DATE_TBD_TEXT


def _spot_category_label(value: Any) -> str:
    """景点类别 → 中文；未知类别原样返回。"""
    category = _single_line(_as_text(value))
    if not category:
        return ""
    return SPOT_CATEGORY_LABELS.get(category.lower(), category)


def _budget_category_label(value: Any) -> str:
    """预算类别 → 中文；未知类别原样返回。"""
    category = _single_line(_as_text(value))
    if not category:
        return ""
    return BUDGET_CATEGORY_LABELS.get(category.lower(), category)


def _time_range_text(start: Any, end: Any, fallback: Any = "") -> str:
    """景点时间段：09:30-11:00（只有一端时只显示一端）。"""
    start_text = _single_line(_as_text(start))
    end_text = _single_line(_as_text(end))
    if start_text and end_text:
        return f"{start_text}-{end_text}"
    if start_text:
        return start_text
    if end_text:
        return end_text
    return _single_line(_as_text(fallback))


# --------------------------------------------------------------------------- #
# 数据归一化：把前端 dict 转成只读的内部结构（不修改入参）                      #
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class _ExportSpot:
    """归一化后的单个景点。"""

    name: str
    time_range: str
    category: str
    address: str
    cost: str
    notes: str


@dataclass(frozen=True)
class _ExportDay:
    """归一化后的一天行程。"""

    number: int
    title: str
    date: str
    summary: str
    spots: tuple[_ExportSpot, ...]

    @property
    def label(self) -> str:
        """标题行：Day N · 标题（日期），缺失部分自动省略。"""
        label = f"Day {self.number}"
        if self.title:
            label += f" · {self.title}"
        if self.date:
            label += f"（{self.date}）"
        return label


@dataclass(frozen=True)
class _ExportBudgetItem:
    """归一化后的单条预算。"""

    label: str
    amount: str
    note: str


@dataclass(frozen=True)
class _ExportBudget:
    """归一化后的预算汇总。"""

    items: tuple[_ExportBudgetItem, ...]
    total: str
    currency: str


@dataclass(frozen=True)
class _ExportDocument:
    """一份可渲染的行程文档（两种格式共用）。"""

    destination: str
    date_range: str
    generated_at: str
    days: tuple[_ExportDay, ...]
    budget: _ExportBudget | None


def _normalize_spot(raw: dict[str, Any]) -> _ExportSpot:
    """归一化单个景点（容忍字段缺失 / 别名）。"""
    cost = ""
    for key in ("cost", "price"):
        if key in raw and raw[key] is not None:
            cost = _format_money(raw[key])
            break
    return _ExportSpot(
        name=_single_line(_first_text(raw.get("name"), raw.get("title"))) or UNNAMED_SPOT_TEXT,
        time_range=_time_range_text(
            raw.get("startTime"), raw.get("endTime"), raw.get("time")
        ),
        category=_spot_category_label(_first_text(raw.get("category"), raw.get("type"))),
        address=_single_line(_first_text(raw.get("address"), raw.get("location"))),
        cost=cost,
        notes=_as_text(_first_text(raw.get("notes"), raw.get("note"), raw.get("description"))),
    )


def _normalize_day(raw: dict[str, Any], index: int) -> _ExportDay:
    """归一化一天行程（序号缺失时按数组顺序补 1..N）。"""
    number = index + 1
    raw_number = raw.get("day")
    if raw_number is not None:
        parsed = _to_number(raw_number)
        if parsed is not None and parsed > 0 and float(parsed).is_integer():
            number = int(parsed)
    raw_spots = raw.get("spots")
    if not isinstance(raw_spots, list):
        raw_spots = raw.get("items") if isinstance(raw.get("items"), list) else []
    spots = tuple(_normalize_spot(item) for item in raw_spots if isinstance(item, dict))
    return _ExportDay(
        number=number,
        title=_single_line(_first_text(raw.get("title"), raw.get("theme"))),
        date=_single_line(_as_text(raw.get("date"))),
        summary=_as_text(_first_text(raw.get("summary"), raw.get("description"))),
        spots=spots,
    )


def _first_present(mapping: dict[str, Any], *keys: str) -> Any:
    """返回第一个存在且非 None 的字段值（用于兼容别名）。"""
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _normalize_budget(budget: Any) -> _ExportBudget | None:
    """归一化预算；没有任何可展示明细与合计时返回 None（不渲染预算段）。"""
    if not isinstance(budget, dict):
        return None
    currency = _single_line(_as_text(budget.get("currency"))) or "CNY"
    raw_items = budget.get("items")
    if not isinstance(raw_items, list):
        raw_items = budget.get("breakdown") if isinstance(budget.get("breakdown"), list) else []
    items: list[_ExportBudgetItem] = []
    amounts: list[float] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        amount_value = _to_number(_first_present(raw, "amount", "value", "cost"))
        if amount_value is None:
            continue  # 金额无法解析的条目直接丢弃（与前端解析规则一致）
        category = _first_text(raw.get("category"), raw.get("type"))
        label = (
            _single_line(_first_text(raw.get("label"), raw.get("name")))
            or _budget_category_label(category)
            or "其他"
        )
        note = _single_line(_first_text(raw.get("note"), raw.get("description")))
        items.append(
            _ExportBudgetItem(
                label=_clip(label, _MAX_PDF_BUDGET_LABEL_CHARS),
                amount=_format_money(amount_value, currency),
                note=_clip(note, _MAX_PDF_BUDGET_NOTE_CHARS),
            )
        )
        amounts.append(amount_value)
    total_value = _to_number(budget.get("total"))
    if total_value is None and amounts:
        total_value = sum(amounts)
    if total_value is None:
        return None
    return _ExportBudget(
        items=tuple(items),
        total=_format_money(total_value, currency),
        currency=currency,
    )


def _empty_document() -> _ExportDocument:
    """完全没有内容时的兜底文档（保证渲染不崩）。"""
    return _ExportDocument(
        destination=DESTINATION_TBD_TEXT,
        date_range=DATE_TBD_TEXT,
        generated_at=_generated_at(),
        days=(),
        budget=None,
    )


def _normalize_document(itinerary: Any, budget: Any) -> _ExportDocument:
    """把前端行程 / 预算 dict 归一化成内部渲染文档（入参只读）。"""
    raw = itinerary if isinstance(itinerary, dict) else {}
    days: list[_ExportDay] = []
    raw_days = raw.get("days")
    if isinstance(raw_days, list):
        for index, raw_day in enumerate(raw_days):
            if isinstance(raw_day, dict):
                days.append(_normalize_day(raw_day, index))
    return _ExportDocument(
        destination=_single_line(_first_text(raw.get("destination"), raw.get("city")))
        or DESTINATION_TBD_TEXT,
        date_range=_date_range_text(
            _first_present(raw, "startDate", "start_date"),
            _first_present(raw, "endDate", "end_date"),
        ),
        generated_at=_generated_at(),
        days=tuple(days),
        budget=_normalize_budget(budget),
    )


# --------------------------------------------------------------------------- #
# PDF：字体注册与文本转义                                                      #
# --------------------------------------------------------------------------- #
PDF_PAGE_SIZE: Final = A4
PDF_MARGIN_X: Final = 18 * mm
PDF_MARGIN_TOP: Final = 16 * mm
PDF_MARGIN_BOTTOM: Final = 20 * mm
PDF_CONTENT_WIDTH: Final = A4[0] - 2 * PDF_MARGIN_X
PDF_TIME_COLUMN_WIDTH: Final = 32 * mm

_PDF_CID_FONT: Final[str] = "STSong-Light"
_PDF_FALLBACK_FONT: Final[str] = "Helvetica"

_pdf_font_name: str = _PDF_FALLBACK_FONT
_pdf_font_registered: bool = False


def _latin_only(text: str) -> str:
    """把 cp1252 无法编码的字符替换成 ?（Helvetica 降级时使用）。"""
    characters: list[str] = []
    for character in text:
        try:
            character.encode("cp1252")
        except UnicodeEncodeError:
            characters.append("?")
        else:
            characters.append(character)
    return "".join(characters)


def _register_pdf_font() -> str:
    """注册中文字体并返回最终字体名；模块生命周期内只注册一次。"""
    global _pdf_font_name, _pdf_font_registered
    if _pdf_font_registered:
        return _pdf_font_name
    try:
        pdfmetrics.registerFont(UnicodeCIDFont(_PDF_CID_FONT))
        try:
            pdfmetrics.registerFontFamily(
                _PDF_CID_FONT,
                normal=_PDF_CID_FONT,
                bold=_PDF_CID_FONT,
                italic=_PDF_CID_FONT,
                boldItalic=_PDF_CID_FONT,
            )
        except Exception:  # pragma: no cover - 字体族注册失败不影响正文渲染
            logger.warning("PDF 字体族 %s 注册失败，加粗 / 斜体标记不可用", _PDF_CID_FONT, exc_info=True)
        _pdf_font_name = _PDF_CID_FONT
        logger.debug("PDF 中文字体注册成功：%s", _PDF_CID_FONT)
    except Exception:
        logger.warning(
            "PDF 中文字体 %s 注册失败，降级为 %s，无法编码的字符会替换为 ?",
            _PDF_CID_FONT,
            _PDF_FALLBACK_FONT,
            exc_info=True,
        )
        _pdf_font_name = _PDF_FALLBACK_FONT
    _pdf_font_registered = True
    return _pdf_font_name


def _pdf_paragraph_text(text: Any) -> str:
    """Paragraph 安全文本：XML 转义、换行转 <br/>、降级字体时替换字符。"""
    normalized = _sanitize_text(_as_text(text))
    escaped = _xml_escape(normalized).replace("\n", "<br/>")
    if _pdf_font_name == _PDF_FALLBACK_FONT:
        escaped = _latin_only(escaped)
    return escaped


def _pdf_plain_text(text: Any) -> str:
    """canvas 绘制安全文本（不转义 XML，换行压成空格）。"""
    normalized = _single_line(_sanitize_text(_as_text(text)))
    if _pdf_font_name == _PDF_FALLBACK_FONT:
        normalized = _latin_only(normalized)
    return normalized


_register_pdf_font()


# --------------------------------------------------------------------------- #
# PDF：样式与文档组装                                                          #
# --------------------------------------------------------------------------- #
def _pdf_styles() -> dict[str, ParagraphStyle]:
    """构建 PDF 段落样式（字体统一取当前可用字体）。"""
    font = _pdf_font_name
    return {
        "title": ParagraphStyle(
            "ExportTitle",
            fontName=font,
            fontSize=21,
            leading=29,
            textColor=colors.HexColor("#0F766E"),
            spaceAfter=2,
        ),
        "meta": ParagraphStyle(
            "ExportMeta",
            fontName=font,
            fontSize=9.5,
            leading=15,
            textColor=colors.HexColor("#6B7280"),
        ),
        "section": ParagraphStyle(
            "ExportSection",
            fontName=font,
            fontSize=13.5,
            leading=19,
            textColor=colors.HexColor("#0F766E"),
            spaceBefore=12,
            spaceAfter=6,
        ),
        "day": ParagraphStyle(
            "ExportDay",
            fontName=font,
            fontSize=12,
            leading=18,
            textColor=colors.HexColor("#1D4ED8"),
            spaceBefore=10,
            spaceAfter=5,
        ),
        "body": ParagraphStyle(
            "ExportBody",
            fontName=font,
            fontSize=10.5,
            leading=16,
            wordWrap="CJK",
            textColor=colors.HexColor("#374151"),
        ),
        "muted": ParagraphStyle(
            "ExportMuted",
            fontName=font,
            fontSize=9.5,
            leading=15,
            wordWrap="CJK",
            textColor=colors.HexColor("#6B7280"),
        ),
        "note": ParagraphStyle(
            "ExportNote",
            fontName=font,
            fontSize=9.5,
            leading=15,
            wordWrap="CJK",
            textColor=colors.HexColor("#4B5563"),
            leftIndent=4 * mm,
            spaceBefore=2,
            spaceAfter=2,
        ),
        "cell": ParagraphStyle(
            "ExportCell",
            fontName=font,
            fontSize=10,
            leading=15.5,
            wordWrap="CJK",
            textColor=colors.HexColor("#374151"),
        ),
        "cell_muted": ParagraphStyle(
            "ExportCellMuted",
            fontName=font,
            fontSize=9.5,
            leading=15.5,
            wordWrap="CJK",
            textColor=colors.HexColor("#6B7280"),
        ),
        "label": ParagraphStyle(
            "ExportLabel",
            fontName=font,
            fontSize=10,
            leading=15.5,
            textColor=colors.HexColor("#6B7280"),
        ),
        "value": ParagraphStyle(
            "ExportValue",
            fontName=font,
            fontSize=10,
            leading=15.5,
            wordWrap="CJK",
            textColor=colors.HexColor("#111827"),
        ),
        "table_header": ParagraphStyle(
            "ExportTableHeader",
            fontName=font,
            fontSize=9.5,
            leading=14,
            textColor=colors.HexColor("#0F766E"),
        ),
        "table_header_right": ParagraphStyle(
            "ExportTableHeaderRight",
            fontName=font,
            fontSize=9.5,
            leading=14,
            alignment=TA_RIGHT,
            textColor=colors.HexColor("#0F766E"),
        ),
        "amount": ParagraphStyle(
            "ExportAmount",
            fontName=font,
            fontSize=10,
            leading=15.5,
            alignment=TA_RIGHT,
            textColor=colors.HexColor("#111827"),
        ),
        "total": ParagraphStyle(
            "ExportTotal",
            fontName=font,
            fontSize=10.5,
            leading=16,
            textColor=colors.HexColor("#0F766E"),
        ),
        "total_amount": ParagraphStyle(
            "ExportTotalAmount",
            fontName=font,
            fontSize=11,
            leading=16,
            alignment=TA_RIGHT,
            textColor=colors.HexColor("#0F766E"),
        ),
        "placeholder": ParagraphStyle(
            "ExportPlaceholder",
            fontName=font,
            fontSize=10.5,
            leading=16,
            textColor=colors.HexColor("#9CA3AF"),
        ),
    }


def _pdf_summary_table(document: _ExportDocument, styles: dict[str, ParagraphStyle]) -> Table:
    """概要表格：目的地 / 日期 / 生成时间。"""
    rows = [
        [
            Paragraph(_pdf_paragraph_text("目的地"), styles["label"]),
            Paragraph(_pdf_paragraph_text(document.destination), styles["value"]),
        ],
        [
            Paragraph(_pdf_paragraph_text("日期"), styles["label"]),
            Paragraph(_pdf_paragraph_text(document.date_range), styles["value"]),
        ],
        [
            Paragraph(_pdf_paragraph_text("生成时间"), styles["label"]),
            Paragraph(_pdf_paragraph_text(document.generated_at), styles["value"]),
        ],
    ]
    table = Table(rows, colWidths=[24 * mm, PDF_CONTENT_WIDTH - 24 * mm], hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("LINEBELOW", (0, 0), (-1, -1), 0.35, colors.HexColor("#E5E7EB")),
            ]
        )
    )
    return table


def _pdf_spot_table(spot: _ExportSpot, styles: dict[str, ParagraphStyle]) -> Table:
    """单个景点：左列时间段，右列名称 / 类别 / 花费 / 地址（自动换行）。"""
    detail_lines = [_pdf_paragraph_text(_clip(spot.name, _MAX_PDF_NAME_CHARS))]
    meta = " · ".join(part for part in (spot.category, spot.cost) if part)
    if meta:
        detail_lines.append(_pdf_paragraph_text(meta))
    if spot.address:
        detail_lines.append(
            _pdf_paragraph_text("地址：" + _clip(spot.address, _MAX_PDF_ADDRESS_CHARS))
        )
    rows = [
        [
            Paragraph(_pdf_paragraph_text(spot.time_range or TIME_PLACEHOLDER), styles["cell_muted"]),
            Paragraph("<br/>".join(detail_lines), styles["cell"]),
        ]
    ]
    table = Table(
        rows,
        colWidths=[PDF_TIME_COLUMN_WIDTH, PDF_CONTENT_WIDTH - PDF_TIME_COLUMN_WIDTH],
        hAlign="LEFT",
    )
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("BACKGROUND", (0, 0), (0, 0), colors.HexColor("#F0FDFA")),
                ("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor("#E5E7EB")),
                ("LINEAFTER", (0, 0), (0, 0), 0.4, colors.HexColor("#E5E7EB")),
            ]
        )
    )
    return table


def _pdf_budget_table(budget: _ExportBudget, styles: dict[str, ParagraphStyle]) -> LongTable:
    """预算表格：类别 / 金额 / 备注 + 合计行。"""
    rows: list[list[Any]] = [
        [
            Paragraph(_pdf_paragraph_text("类别"), styles["table_header"]),
            Paragraph(_pdf_paragraph_text("金额"), styles["table_header_right"]),
            Paragraph(_pdf_paragraph_text("备注"), styles["table_header"]),
        ]
    ]
    for item in budget.items:
        rows.append(
            [
                Paragraph(_pdf_paragraph_text(item.label), styles["cell"]),
                Paragraph(_pdf_paragraph_text(item.amount), styles["amount"]),
                Paragraph(_pdf_paragraph_text(item.note or " "), styles["cell_muted"]),
            ]
        )
    rows.append(
        [
            Paragraph(_pdf_paragraph_text("合计"), styles["total"]),
            Paragraph(_pdf_paragraph_text(budget.total), styles["total_amount"]),
            Paragraph(" ", styles["cell_muted"]),
        ]
    )
    amount_width = 34 * mm
    label_width = 52 * mm
    note_width = PDF_CONTENT_WIDTH - label_width - amount_width
    table = LongTable(
        rows,
        colWidths=[label_width, amount_width, note_width],
        repeatRows=1,
        hAlign="LEFT",
    )
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F0FDFA")),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#F0FDFA")),
                ("LINEBELOW", (0, 0), (-1, -2), 0.35, colors.HexColor("#E5E7EB")),
                ("LINEBELOW", (0, -1), (-1, -1), 0.7, colors.HexColor("#0F766E")),
            ]
        )
    )
    return table


def _build_pdf_story(document: _ExportDocument) -> list[Any]:
    """构建 PDF 的 flowable 列表。"""
    styles = _pdf_styles()
    story: list[Any] = [
        Paragraph(_pdf_paragraph_text(TITLE_TEXT), styles["title"]),
        Paragraph(
            _pdf_paragraph_text("旅行行程单 · 由行迹 AI 生成"),
            styles["meta"],
        ),
        Spacer(1, 3 * mm),
        Paragraph(_pdf_paragraph_text("行程概览"), styles["section"]),
        _pdf_summary_table(document, styles),
        Paragraph(_pdf_paragraph_text("每日行程"), styles["section"]),
    ]
    if document.days:
        for day in document.days:
            story.append(Paragraph(_pdf_paragraph_text(day.label), styles["day"]))
            if day.summary:
                story.append(Paragraph(_pdf_paragraph_text(f"概述：{day.summary}"), styles["muted"]))
            if not day.spots:
                story.append(Paragraph(_pdf_paragraph_text(EMPTY_SPOTS_TEXT), styles["placeholder"]))
                story.append(Spacer(1, 2 * mm))
                continue
            for spot in day.spots:
                story.append(_pdf_spot_table(spot, styles))
                if spot.notes:
                    story.append(
                        Paragraph(
                            _pdf_paragraph_text(
                                "备注："
                                + _clip(spot.notes, _MAX_PDF_NOTE_CHARS, "……（备注过长，已截断）")
                            ),
                            styles["note"],
                        )
                    )
                story.append(Spacer(1, 2 * mm))
    else:
        story.append(Paragraph(_pdf_paragraph_text(EMPTY_ITINERARY_TEXT), styles["placeholder"]))
    if document.budget is not None:
        story.append(Paragraph(_pdf_paragraph_text("费用预算"), styles["section"]))
        story.append(_pdf_budget_table(document.budget, styles))
    return story


def _draw_pdf_footer(canvas: Any, doc: Any, footer_text: str) -> None:
    """每页页脚：生成说明 + 当前时间 + 页码。"""
    canvas.saveState()
    baseline = 12 * mm
    canvas.setStrokeColor(colors.HexColor("#E5E7EB"))
    canvas.setLineWidth(0.5)
    canvas.line(PDF_MARGIN_X, baseline + 4 * mm, A4[0] - PDF_MARGIN_X, baseline + 4 * mm)
    canvas.setFillColor(colors.HexColor("#6B7280"))
    canvas.setFont(_pdf_font_name, 7.5)
    canvas.drawString(PDF_MARGIN_X, baseline, _pdf_plain_text(footer_text))
    canvas.drawRightString(
        A4[0] - PDF_MARGIN_X,
        baseline,
        _pdf_plain_text(f"第 {doc.page} 页"),
    )
    canvas.restoreState()


def _write_pdf(buffer: io.BytesIO, document: _ExportDocument) -> None:
    """把文档写入 PDF 缓冲区。"""
    footer_text = f"{FOOTER_TEXT}　·　{document.generated_at}"

    def draw_footer(canvas: Any, doc: Any) -> None:
        _draw_pdf_footer(canvas, doc, footer_text)

    template = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=PDF_MARGIN_X,
        rightMargin=PDF_MARGIN_X,
        topMargin=PDF_MARGIN_TOP,
        bottomMargin=PDF_MARGIN_BOTTOM,
        title=TITLE_TEXT,
        author="行迹 AI",
        subject="旅行行程单",
        creator="行迹 AI 后端",
    )
    template.build(
        _build_pdf_story(document),
        onFirstPage=draw_footer,
        onLaterPages=draw_footer,
    )


def _write_minimal_pdf(buffer: io.BytesIO, document: _ExportDocument) -> None:
    """最简后备 PDF：只用 Helvetica + ASCII，保证极端情况下也能返回合法文件。"""
    from reportlab.pdfgen import canvas as pdf_canvas

    canvas = pdf_canvas.Canvas(buffer, pagesize=A4)
    canvas.setFont("Helvetica", 16)
    canvas.drawString(PDF_MARGIN_X, A4[1] - PDF_MARGIN_TOP, "Travel Itinerary")
    canvas.setFont("Helvetica", 10)
    canvas.drawString(
        PDF_MARGIN_X,
        A4[1] - PDF_MARGIN_TOP - 22,
        f"Generated at {document.generated_at}",
    )
    canvas.drawString(
        PDF_MARGIN_X,
        A4[1] - PDF_MARGIN_TOP - 38,
        "Generated by Xingji AI backend",
    )
    canvas.showPage()
    canvas.save()


# --------------------------------------------------------------------------- #
# PNG：字体查找与排版块                                                        #
# --------------------------------------------------------------------------- #
PNG_WIDTH: Final[int] = 1600
PNG_MIN_HEIGHT: Final[int] = 900
PNG_MAX_HEIGHT: Final[int] = 9000
PNG_PADDING: Final[int] = 64
PNG_HEADER_HEIGHT: Final[int] = 232
PNG_HEADER_ACCENT_HEIGHT: Final[int] = 8
PNG_FOOTER_HEIGHT: Final[int] = 96
PNG_CONTENT_TOP_PAD: Final[int] = 28
PNG_CONTENT_BOTTOM_PAD: Final[int] = 28

_PNG_SPOT_INDENT: Final[int] = 34
_PNG_CONTENT_WIDTH: Final[int] = PNG_WIDTH - 2 * PNG_PADDING

_PNG_WHITE: Final[tuple[int, int, int]] = (255, 255, 255)
_PNG_HEADER_BG: Final[tuple[int, int, int]] = (13, 92, 99)
_PNG_HEADER_ACCENT: Final[tuple[int, int, int]] = (45, 212, 191)
_PNG_HEADER_SUBTITLE: Final[tuple[int, int, int]] = (204, 251, 241)
_PNG_HEADER_META: Final[tuple[int, int, int]] = (153, 246, 228)
_PNG_TEXT: Final[tuple[int, int, int]] = (17, 24, 39)
_PNG_TEXT_SOFT: Final[tuple[int, int, int]] = (55, 65, 81)
_PNG_MUTED: Final[tuple[int, int, int]] = (107, 114, 128)
_PNG_LINE: Final[tuple[int, int, int]] = (229, 231, 235)
_PNG_DAY_BG: Final[tuple[int, int, int]] = (240, 253, 250)
_PNG_DAY_TEXT: Final[tuple[int, int, int]] = (13, 92, 99)
_PNG_ACCENT: Final[tuple[int, int, int]] = (15, 118, 110)
_PNG_TOTAL_BG: Final[tuple[int, int, int]] = (240, 253, 250)

#: 中文字体候选路径（Windows / Linux / macOS 常见发行版）。
_PNG_FONT_CANDIDATES: Final[tuple[str, ...]] = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
)

#: 粗体候选路径（找不到时退回常规字体）。
_PNG_BOLD_FONT_CANDIDATES: Final[tuple[str, ...]] = (
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/System/Library/Fonts/PingFang.ttc",
)


@lru_cache(maxsize=1)
def _png_font_path() -> Path | None:
    """按候选路径查找可用的中文字体；找不到时只告警一次并返回 None。"""
    for candidate in _PNG_FONT_CANDIDATES:
        path = Path(candidate)
        try:
            if path.is_file():
                logger.debug("图片导出使用中文字体：%s", path)
                return path
        except OSError:  # pragma: no cover - 权限等极端情况
            continue
    example = _PNG_FONT_CANDIDATES[0] if _PNG_FONT_CANDIDATES else "-"
    logger.warning(
        "未找到可用的中文字体（已尝试 %d 个路径，例如 %s），图片中的中文可能显示为方框",
        len(_PNG_FONT_CANDIDATES),
        example,
    )
    return None


@lru_cache(maxsize=1)
def _png_bold_font_path() -> Path | None:
    """按候选路径查找粗体字体；找不到返回 None（退回常规字体）。"""
    for candidate in _PNG_BOLD_FONT_CANDIDATES:
        path = Path(candidate)
        try:
            if path.is_file():
                return path
        except OSError:  # pragma: no cover
            continue
    return None


@lru_cache(maxsize=32)
def _png_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """加载指定字号的图片字体；找不到中文字体时退回 Pillow 默认字体（不抛异常）。"""
    path = _png_bold_font_path() if bold else None
    if path is None:
        path = _png_font_path()
    if path is not None:
        try:
            return ImageFont.truetype(str(path), size)
        except Exception:  # pragma: no cover - 字体文件损坏 / 不支持的格式
            logger.warning("加载图片字体失败（%s），改用 Pillow 默认字体", path, exc_info=True)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # pragma: no cover - Pillow < 10.1 不支持 size 参数
        return ImageFont.load_default()


@lru_cache(maxsize=1)
def _measure_draw() -> ImageDraw.ImageDraw:
    """离屏测量用的 ImageDraw（只用于量文字宽度）。"""
    return ImageDraw.Draw(Image.new("RGB", (1, 1)))


@lru_cache(maxsize=8192)
def _char_width(character: str, size: int, bold: bool) -> float:
    """单个字符的像素宽度（缓存，避免长文本反复测量）。"""
    font = _png_font(size, bold)
    try:
        return float(_measure_draw().textlength(character, font=font))
    except Exception:  # pragma: no cover - 极个别字体不支持 textlength
        return float(size)


def _text_width_px(text: str, size: int, bold: bool = False) -> float:
    """文本像素宽度（按字符宽度累加；用于折行与右对齐）。"""
    return sum(_char_width(character, size, bold) for character in text)


def _wrap_png_text(text: str, size: int, bold: bool, max_width: int) -> list[str]:
    """按像素宽度折行（中文逐字符折行，保留原文换行）。"""
    if max_width <= 0:
        return [text]
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if paragraph == "":
            lines.append("")
            continue
        current: list[str] = []
        current_width = 0.0
        for character in paragraph:
            width = _char_width(character, size, bold)
            if current and current_width + width > max_width:
                lines.append("".join(current))
                current = [character]
                current_width = width
            else:
                current.append(character)
                current_width += width
        if current:
            lines.append("".join(current))
    return lines or [""]


def _fit_png_text(text: str, size: int, bold: bool, max_width: int) -> str:
    """把单行文本裁剪到指定像素宽度内（超出加省略号）。"""
    if max_width <= 0 or _text_width_px(text, size, bold) <= max_width:
        return text
    suffix = "…"
    suffix_width = _text_width_px(suffix, size, bold)
    kept: list[str] = []
    width = 0.0
    for character in text:
        character_width = _char_width(character, size, bold)
        if width + character_width > max_width - suffix_width:
            break
        kept.append(character)
        width += character_width
    return "".join(kept) + suffix


@dataclass
class _PngGap:
    """纯间距块。"""

    height: int


@dataclass
class _PngText:
    """多行文本块（可选背景色 / 缩进）。"""

    height: int
    lines: tuple[str, ...]
    size: int
    bold: bool
    color: tuple[int, int, int]
    line_height: int
    indent: int = 0
    background: tuple[int, int, int] | None = None
    top_pad: int = 0


@dataclass
class _PngDayBand:
    """某一天的标题色带。"""

    height: int
    label: str


@dataclass
class _PngSpotHead:
    """景点标题行：名称 + 右侧花费。"""

    height: int
    name: str
    cost: str


@dataclass
class _PngDivider:
    """细分隔线。"""

    height: int


@dataclass
class _PngBudgetRow:
    """预算表格的一行。"""

    height: int
    label: str
    amount: str
    header: bool = False
    total: bool = False


@dataclass
class _PngTruncatedNote:
    """内容被截断时的居中提示。"""

    height: int
    text: str


_PngBlock = (
    _PngGap
    | _PngText
    | _PngDayBand
    | _PngSpotHead
    | _PngDivider
    | _PngBudgetRow
    | _PngTruncatedNote
)


class _PngRenderer:
    """把归一化后的行程排版成 PNG 布局并绘制。"""

    def __init__(self, document: _ExportDocument) -> None:
        self._document = document
        self._blocks: list[_PngBlock] = []

    # ---- 布局：追加各类块（在此阶段完成折行与高度计算） ----
    def add_gap(self, height: int) -> None:
        if height > 0:
            self._blocks.append(_PngGap(height=height))

    def add_text(
        self,
        text: str,
        size: int,
        *,
        bold: bool = False,
        color: tuple[int, int, int] = _PNG_TEXT,
        indent: int = 0,
        line_gap: int = 8,
        background: tuple[int, int, int] | None = None,
        max_width: int | None = None,
    ) -> None:
        if not text:
            return
        width = max_width if max_width is not None else _PNG_CONTENT_WIDTH - indent
        lines = _wrap_png_text(text, size, bold, width)
        line_height = size + line_gap
        self._blocks.append(
            _PngText(
                height=line_height * len(lines) + 6,
                lines=tuple(lines),
                size=size,
                bold=bold,
                color=color,
                line_height=line_height,
                indent=indent,
                background=background,
                top_pad=3,
            )
        )

    def add_divider(self) -> None:
        self._blocks.append(_PngDivider(height=5))

    def add_day_band(self, label: str) -> None:
        fitted = _fit_png_text(_single_line(label), 32, True, _PNG_CONTENT_WIDTH - 72)
        self._blocks.append(_PngDayBand(height=88, label=fitted))

    def add_spot_head(self, name: str, cost: str) -> None:
        cost_width = _text_width_px(cost, 28, True) if cost else 0.0
        name_width = _PNG_CONTENT_WIDTH - _PNG_SPOT_INDENT - cost_width - 40
        fitted_name = _fit_png_text(name, 32, True, max(120.0, name_width))
        self._blocks.append(_PngSpotHead(height=50, name=fitted_name, cost=cost))

    def add_budget_row(
        self,
        label: str,
        amount: str,
        *,
        header: bool = False,
        total: bool = False,
    ) -> None:
        size = 24 if header else 28
        bold = header or total
        amount_width = _text_width_px(amount, size, bold) if amount else 0.0
        available = _PNG_CONTENT_WIDTH - 32 - amount_width - 48
        fitted = _fit_png_text(_single_line(label), size, bold, max(120.0, available))
        fitted = _clip(fitted, _MAX_PNG_BUDGET_LABEL_CHARS)
        self._blocks.append(
            _PngBudgetRow(
                height=62 if total else 54,
                label=fitted,
                amount=amount,
                header=header,
                total=total,
            )
        )

    def build(self) -> None:
        """按「概要 → 每日行程 → 预算」顺序生成所有布局块。"""
        document = self._document
        self.add_text("行程概览", 30, bold=True, color=_PNG_DAY_TEXT)
        self.add_gap(6)
        self.add_text(f"目的地：{document.destination}", 27, color=_PNG_TEXT_SOFT)
        self.add_text(f"日期：{document.date_range}", 27, color=_PNG_TEXT_SOFT)
        self.add_text(f"生成时间：{document.generated_at}", 26, color=_PNG_MUTED)
        self.add_gap(18)
        self.add_divider()
        self.add_gap(18)
        self.add_text("每日行程", 30, bold=True, color=_PNG_DAY_TEXT)
        self.add_gap(8)
        if document.days:
            for day in document.days:
                self.add_day_band(day.label)
                self.add_gap(12)
                if day.summary:
                    self.add_text(
                        f"概述：{day.summary}",
                        26,
                        color=_PNG_MUTED,
                        indent=_PNG_SPOT_INDENT,
                        line_gap=6,
                    )
                if not day.spots:
                    self.add_text(
                        EMPTY_SPOTS_TEXT,
                        26,
                        color=_PNG_MUTED,
                        indent=_PNG_SPOT_INDENT,
                        line_gap=6,
                    )
                    self.add_gap(18)
                    continue
                for spot in day.spots:
                    self.add_spot_head(spot.name, spot.cost)
                    meta = "　·　".join(part for part in (spot.time_range, spot.category) if part)
                    if meta:
                        self.add_text(
                            meta,
                            25,
                            color=_PNG_MUTED,
                            indent=_PNG_SPOT_INDENT,
                            line_gap=6,
                        )
                    if spot.address:
                        self.add_text(
                            f"地址：{spot.address}",
                            25,
                            color=_PNG_TEXT_SOFT,
                            indent=_PNG_SPOT_INDENT,
                            line_gap=6,
                        )
                    if spot.notes:
                        self.add_text(
                            "备注：" + _clip(spot.notes, _MAX_PNG_NOTE_CHARS),
                            25,
                            color=_PNG_MUTED,
                            indent=_PNG_SPOT_INDENT,
                            line_gap=6,
                        )
                    self.add_gap(20)
        else:
            self.add_text(EMPTY_ITINERARY_TEXT, 28, color=_PNG_MUTED)
            self.add_gap(18)
        if document.budget is not None:
            self.add_gap(6)
            self.add_divider()
            self.add_gap(14)
            self.add_text("费用预算", 30, bold=True, color=_PNG_DAY_TEXT)
            self.add_gap(6)
            self.add_budget_row("类别", "金额", header=True)
            for item in document.budget.items:
                label = item.label
                if item.note:
                    label += f"　·　{item.note}"
                self.add_budget_row(label, item.amount)
            self.add_budget_row("合计", document.budget.total, total=True)
        self.add_gap(8)

    def _layout(self) -> tuple[list[_PngBlock], int]:
        """计算最终画布高度；内容超过上限时截断并附加「内容过长已截断」提示。"""
        content_height = sum(block.height for block in self._blocks)
        natural_height = (
            PNG_HEADER_HEIGHT
            + PNG_CONTENT_TOP_PAD
            + content_height
            + PNG_CONTENT_BOTTOM_PAD
            + PNG_FOOTER_HEIGHT
        )
        if natural_height <= PNG_MAX_HEIGHT:
            return list(self._blocks), max(PNG_MIN_HEIGHT, natural_height)
        notice = _PngTruncatedNote(height=76, text=TRUNCATED_TEXT)
        available = (
            PNG_MAX_HEIGHT
            - PNG_HEADER_HEIGHT
            - PNG_CONTENT_TOP_PAD
            - PNG_CONTENT_BOTTOM_PAD
            - PNG_FOOTER_HEIGHT
            - notice.height
            - 24
        )
        kept: list[_PngBlock] = []
        used = 0
        for block in self._blocks:
            if used + block.height > available:
                break
            kept.append(block)
            used += block.height
        dropped = len(self._blocks) - len(kept)
        if dropped:
            logger.debug("图片内容过长，已截断 %d 个内容块", dropped)
        kept.append(_PngGap(height=24))
        kept.append(notice)
        return kept, PNG_MAX_HEIGHT

    # ---- 绘制 ----
    def render(self) -> Image.Image:
        """渲染并返回最终图片。"""
        blocks, height = self._layout()
        image = Image.new("RGB", (PNG_WIDTH, height), _PNG_WHITE)
        draw = ImageDraw.Draw(image)
        self._draw_header(draw)
        y = PNG_HEADER_HEIGHT + PNG_CONTENT_TOP_PAD
        for block in blocks:
            self._draw_block(draw, block, y)
            y += block.height
        self._draw_footer(draw, height)
        return image

    def _draw_header(self, draw: ImageDraw.ImageDraw) -> None:
        document = self._document
        header_body = PNG_HEADER_HEIGHT - PNG_HEADER_ACCENT_HEIGHT
        draw.rectangle([0, 0, PNG_WIDTH, header_body], fill=_PNG_HEADER_BG)
        draw.rectangle(
            [0, header_body, PNG_WIDTH, PNG_HEADER_HEIGHT],
            fill=_PNG_HEADER_ACCENT,
        )
        draw.text((PNG_PADDING, 48), TITLE_TEXT, font=_png_font(52, True), fill=_PNG_WHITE)
        subtitle = _fit_png_text(
            f"{document.destination}　|　{document.date_range}",
            30,
            False,
            _PNG_CONTENT_WIDTH,
        )
        draw.text(
            (PNG_PADDING, 130),
            subtitle,
            font=_png_font(30),
            fill=_PNG_HEADER_SUBTITLE,
        )
        meta = _fit_png_text(
            f"生成时间：{document.generated_at}",
            24,
            False,
            _PNG_CONTENT_WIDTH,
        )
        draw.text((PNG_PADDING, 176), meta, font=_png_font(24), fill=_PNG_HEADER_META)

    def _draw_block(self, draw: ImageDraw.ImageDraw, block: _PngBlock, y: int) -> None:
        if isinstance(block, _PngGap):
            return
        if isinstance(block, _PngText):
            self._draw_text(draw, block, y)
        elif isinstance(block, _PngDayBand):
            self._draw_day_band(draw, block, y)
        elif isinstance(block, _PngSpotHead):
            self._draw_spot_head(draw, block, y)
        elif isinstance(block, _PngDivider):
            draw.line(
                [PNG_PADDING, y + 2, PNG_WIDTH - PNG_PADDING, y + 2],
                fill=_PNG_LINE,
                width=2,
            )
        elif isinstance(block, _PngBudgetRow):
            self._draw_budget_row(draw, block, y)
        elif isinstance(block, _PngTruncatedNote):
            text_width = _text_width_px(block.text, 26, False)
            draw.text(
                ((PNG_WIDTH - text_width) / 2, y + 10),
                block.text,
                font=_png_font(26),
                fill=_PNG_MUTED,
            )

    def _draw_text(self, draw: ImageDraw.ImageDraw, block: _PngText, y: int) -> None:
        if block.background is not None:
            draw.rectangle(
                [PNG_PADDING, y, PNG_WIDTH - PNG_PADDING, y + block.height],
                fill=block.background,
            )
        font = _png_font(block.size, block.bold)
        line_y = y + block.top_pad
        left = PNG_PADDING + block.indent
        for line in block.lines:
            draw.text((left, line_y), line, font=font, fill=block.color)
            line_y += block.line_height

    def _draw_day_band(self, draw: ImageDraw.ImageDraw, block: _PngDayBand, y: int) -> None:
        draw.rounded_rectangle(
            [PNG_PADDING, y, PNG_WIDTH - PNG_PADDING, y + block.height],
            radius=16,
            fill=_PNG_DAY_BG,
        )
        draw.rectangle(
            [PNG_PADDING + 18, y + 24, PNG_PADDING + 26, y + block.height - 24],
            fill=_PNG_DAY_TEXT,
        )
        draw.text(
            (PNG_PADDING + 40, y + 22),
            block.label,
            font=_png_font(32, True),
            fill=_PNG_DAY_TEXT,
        )

    def _draw_spot_head(self, draw: ImageDraw.ImageDraw, block: _PngSpotHead, y: int) -> None:
        draw.text(
            (PNG_PADDING + _PNG_SPOT_INDENT, y + 4),
            block.name,
            font=_png_font(32, True),
            fill=_PNG_TEXT,
        )
        if block.cost:
            cost_width = _text_width_px(block.cost, 28, True)
            draw.text(
                (PNG_WIDTH - PNG_PADDING - cost_width, y + 8),
                block.cost,
                font=_png_font(28, True),
                fill=_PNG_ACCENT,
            )

    def _draw_budget_row(self, draw: ImageDraw.ImageDraw, block: _PngBudgetRow, y: int) -> None:
        left = PNG_PADDING
        right = PNG_WIDTH - PNG_PADDING
        highlighted = block.header or block.total
        if highlighted:
            draw.rectangle([left, y, right, y + block.height], fill=_PNG_TOTAL_BG)
        size = 24 if block.header else 28
        bold = highlighted
        color = _PNG_DAY_TEXT if highlighted else _PNG_TEXT_SOFT
        font = _png_font(size, bold)
        text_y = y + (block.height - 36) // 2
        draw.text((left + 16, text_y), block.label, font=font, fill=color)
        if block.amount:
            amount_width = _text_width_px(block.amount, size, bold)
            draw.text(
                (right - 16 - amount_width, text_y),
                block.amount,
                font=font,
                fill=color,
            )
        if highlighted:
            draw.line(
                [left, y + block.height - 1, right, y + block.height - 1],
                fill=_PNG_LINE,
                width=2,
            )

    def _draw_footer(self, draw: ImageDraw.ImageDraw, height: int) -> None:
        top = height - PNG_FOOTER_HEIGHT
        draw.line([PNG_PADDING, top, PNG_WIDTH - PNG_PADDING, top], fill=_PNG_LINE, width=2)
        footer_font = _png_font(22)
        draw.text((PNG_PADDING, top + 26), FOOTER_TEXT, font=footer_font, fill=_PNG_MUTED)
        right_text = self._document.generated_at
        right_width = _text_width_px(right_text, 22, False)
        draw.text(
            (PNG_WIDTH - PNG_PADDING - right_width, top + 26),
            right_text,
            font=footer_font,
            fill=_PNG_MUTED,
        )


def _render_png(document: _ExportDocument) -> Image.Image:
    """编译并绘制 PNG 画布。"""
    renderer = _PngRenderer(document)
    renderer.build()
    return renderer.render()


def _render_fallback_png(document: _ExportDocument) -> Image.Image:
    """最简后备图片：只画标题与说明，保证极端情况下也能返回合法 PNG。"""
    height = max(PNG_MIN_HEIGHT, 600)
    image = Image.new("RGB", (PNG_WIDTH, height), _PNG_WHITE)
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, PNG_WIDTH, 140], fill=_PNG_HEADER_BG)
    draw.text((PNG_PADDING, 48), TITLE_TEXT, font=_png_font(44, True), fill=_PNG_WHITE)
    draw.text((PNG_PADDING, 190), EMPTY_ITINERARY_TEXT, font=_png_font(30), fill=_PNG_MUTED)
    draw.text((PNG_PADDING, height - 70), FOOTER_TEXT, font=_png_font(22), fill=_PNG_MUTED)
    return image


# --------------------------------------------------------------------------- #
# 公开接口                                                                     #
# --------------------------------------------------------------------------- #
def build_itinerary_pdf(itinerary: dict[str, Any], budget: dict[str, Any] | None = None) -> bytes:
    """把结构化行程（+ 可选预算）渲染成 PDF 文件字节。

    Args:
        itinerary: 前端格式（camelCase）的行程 dict；允许字段缺失、为空或为 None。
        budget: 前端格式的预算 dict；None 时不渲染预算段。

    Returns:
        非空 PDF 字节（以 b"%PDF" 开头）。

    Raises:
        RuntimeError: 排版与后备渲染都失败时抛出（正常输入不会触发）。
    """
    try:
        document = _normalize_document(itinerary, budget)
    except Exception:  # pragma: no cover - 归一化本身已做类型防御，双保险
        logger.warning("行程数据归一化失败，改用空行程渲染", exc_info=True)
        document = _empty_document()
    buffer = io.BytesIO()
    try:
        _write_pdf(buffer, document)
    except Exception:
        logger.warning("行程 PDF 排版失败，降级为最简 PDF", exc_info=True)
        buffer = io.BytesIO()
        _write_minimal_pdf(buffer, document)
    data = buffer.getvalue()
    if not data:
        raise RuntimeError("行程 PDF 生成失败：未得到任何字节")
    logger.debug("行程 PDF 生成完成：%d 字节", len(data))
    return data


def build_itinerary_png(itinerary: dict[str, Any], budget: dict[str, Any] | None = None) -> bytes:
    """把结构化行程（+ 可选预算）渲染成 PNG 图片字节。

    Args:
        itinerary: 前端格式（camelCase）的行程 dict；允许字段缺失、为空或为 None。
        budget: 前端格式的预算 dict；None 时不渲染预算段。

    Returns:
        非空 PNG 字节（以 PNG 文件签名开头），画布宽度固定 PNG_WIDTH，
        高度自适应且不超过 PNG_MAX_HEIGHT。

    Raises:
        RuntimeError: 渲染与后备渲染都失败时抛出（正常输入不会触发）。
    """
    try:
        document = _normalize_document(itinerary, budget)
    except Exception:  # pragma: no cover - 双保险
        logger.warning("行程数据归一化失败，改用空行程渲染", exc_info=True)
        document = _empty_document()
    try:
        image = _render_png(document)
    except Exception:
        logger.warning("行程图片排版失败，降级为最简图片", exc_info=True)
        image = _render_fallback_png(document)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    data = buffer.getvalue()
    if not data:
        raise RuntimeError("行程图片生成失败：未得到任何字节")
    logger.debug("行程 PNG 生成完成：%d 字节，画布 %dx%d", len(data), image.width, image.height)
    return data
