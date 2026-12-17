r"""行程导出模块（app/exporting/）的离线测试。

约定（与 backend/tests/conftest.py 一致）：

- 纯内存渲染，不访问网络、不读写 backend/.env；
- PDF 只校验「文件合法 + 有分页结构」，不断言能提取中文文本
  （STSong-Light 是 CID 字体、字体文件不嵌入，文字能否显示取决于阅读器）；
- PNG 用 Pillow 重新打开，校验文件签名 / 尺寸 / 格式；
- 覆盖：完整数据、空数据、缺字段、超长内容、未知类别、恶意乱结构，
  以及「渲染不修改调用方传入的 dict」。

运行：cd backend; ..\.venv\Scripts\python.exe -m pytest tests/test_export.py -q
"""

from __future__ import annotations

import copy
import io
import logging
import re
from typing import Any

import pytest
from PIL import Image

from app.exporting import build_itinerary_pdf, build_itinerary_png
from app.exporting import render as export_render

PDF_MAGIC = b"%PDF"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

#: 匹配 PDF 页对象（/Type /Page），用于判断分页结构。
_PAGE_OBJECT = re.compile(rb"/Type\s*/Page\b")

FULL_ITINERARY: dict[str, Any] = {
    "destination": "杭州",
    "startDate": "2026-12-20",
    "endDate": "2026-12-22",
    "updatedAt": "2026-12-08T21:00:00+08:00",
    "days": [
        {
            "day": 1,
            "title": "西湖环线",
            "date": "2026-12-20",
            "summary": "步行 + 游船",
            "spots": [
                {
                    "id": "spot_1_1",
                    "name": "西湖断桥",
                    "startTime": "09:30",
                    "endTime": "11:00",
                    "category": "sight",
                    "address": "杭州市西湖区北山街",
                    "cost": 100,
                    "notes": "建议早到",
                },
                {
                    "id": "spot_1_2",
                    "name": "楼外楼",
                    "startTime": "11:30",
                    "endTime": "13:00",
                    "category": "food",
                    "address": "杭州市西湖区孤山路30号",
                    "cost": 180,
                },
            ],
        },
        {
            "day": 2,
            "title": "灵隐寺",
            "date": "2026-12-21",
            "summary": "上午祈福，下午返程",
            "spots": [
                {
                    "id": "spot_2_1",
                    "name": "灵隐寺",
                    "startTime": "09:00",
                    "endTime": "11:30",
                    "category": "sight",
                    "address": "杭州市西湖区灵隐路法云弄1号",
                    "cost": 75,
                    "notes": "飞来峰门票另计",
                }
            ],
        },
    ],
}

FULL_BUDGET: dict[str, Any] = {
    "currency": "CNY",
    "items": [
        {"category": "tickets", "label": "景点门票", "amount": 320, "note": "西湖游船"},
        {"category": "hotel", "label": "酒店", "amount": 1600},
        {"category": "food", "amount": 900},
        {"category": "transport", "amount": 400.5},
    ],
    "total": 3220.5,
    "updatedAt": "2026-12-08T21:00:00+08:00",
}


def _pdf_page_count(data: bytes) -> int:
    """统计 PDF 里的页对象数量（/Type /Page，不含 /Pages）。"""
    return len(_PAGE_OBJECT.findall(data))


def _assert_valid_pdf(data: bytes) -> bytes:
    """断言返回的是合法、非空、带分页结构的 PDF 字节。"""
    assert isinstance(data, bytes)
    assert data.startswith(PDF_MAGIC), data[:16]
    assert len(data) > 800
    assert b"/Type /Pages" in data
    assert b"/Count" in data
    assert _pdf_page_count(data) >= 1
    assert data.rstrip().endswith(b"%%EOF")
    return data


def _assert_valid_png(data: bytes) -> Image.Image:
    """断言返回的是合法、非空、尺寸合理的 PNG 字节，并返回解码后的图片。"""
    assert isinstance(data, bytes)
    assert data.startswith(PNG_MAGIC), data[:16]
    assert len(data) > 3000
    image = Image.open(io.BytesIO(data))
    image.load()
    assert image.format == "PNG"
    assert 600 <= image.width <= 2000
    assert image.height > 300
    assert image.height <= export_render.PNG_MAX_HEIGHT
    return image


# ---------------------------------------------------------------------- #
# 1. 文件基本结构（PDF / PNG 各 1 个测试）                                  #
# ---------------------------------------------------------------------- #
def test_pdf_has_pdf_magic_and_page_structure() -> None:
    data = build_itinerary_pdf(FULL_ITINERARY, FULL_BUDGET)
    _assert_valid_pdf(data)
    # 概要 + 两天景点 + 预算至少要占满一页，且页树里只有一个 /Pages 根节点
    assert _pdf_page_count(data) >= 1
    assert data.count(b"/Type /Pages") == 1


def test_png_has_png_magic_and_expected_size() -> None:
    data = build_itinerary_png(FULL_ITINERARY, FULL_BUDGET)
    assert data.startswith(PNG_MAGIC)
    assert len(data) > 3000
    assert export_render.PNG_WIDTH in range(600, 2001)


# ---------------------------------------------------------------------- #
# 2. Pillow 能重新打开 PNG                                                  #
# ---------------------------------------------------------------------- #
def test_png_opens_with_pillow_and_has_reasonable_size() -> None:
    data = build_itinerary_png(FULL_ITINERARY, FULL_BUDGET)
    image = Image.open(io.BytesIO(data))
    image.load()

    assert image.format == "PNG"
    assert image.mode == "RGB"
    assert 600 <= image.width <= 2000
    assert image.height > 300
    assert image.height <= export_render.PNG_MAX_HEIGHT

    # 左上角是深色标题色带，说明图片确实被绘制过（不是空白画布）
    assert image.getpixel((0, 0)) == export_render._PNG_HEADER_BG


# ---------------------------------------------------------------------- #
# 3. 完整行程 + 预算：两种格式都能渲染                                      #
# ---------------------------------------------------------------------- #
def test_full_itinerary_with_budget_renders_both_formats() -> None:
    _assert_valid_pdf(build_itinerary_pdf(FULL_ITINERARY, FULL_BUDGET))
    _assert_valid_png(build_itinerary_png(FULL_ITINERARY, FULL_BUDGET))


def test_budget_section_makes_output_bigger() -> None:
    pdf_with_budget = build_itinerary_pdf(FULL_ITINERARY, FULL_BUDGET)
    pdf_without_budget = build_itinerary_pdf(FULL_ITINERARY, None)
    png_with_budget = _assert_valid_png(build_itinerary_png(FULL_ITINERARY, FULL_BUDGET))
    png_without_budget = _assert_valid_png(build_itinerary_png(FULL_ITINERARY, None))

    # 预算段多了表格 / 文本，文件与画布都应更大
    assert len(pdf_with_budget) > len(pdf_without_budget)
    assert png_with_budget.height > png_without_budget.height


# ---------------------------------------------------------------------- #
# 4. budget=None 也能渲染                                                   #
# ---------------------------------------------------------------------- #
def test_budget_none_renders_both_formats() -> None:
    _assert_valid_pdf(build_itinerary_pdf(FULL_ITINERARY))
    _assert_valid_pdf(build_itinerary_pdf(FULL_ITINERARY, None))
    _assert_valid_png(build_itinerary_png(FULL_ITINERARY))
    _assert_valid_png(build_itinerary_png(FULL_ITINERARY, None))


# ---------------------------------------------------------------------- #
# 5. 空行程 / 空景点不崩，返回合法文件                                      #
# ---------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "itinerary",
    [
        {},
        {"destination": "杭州", "days": []},
        {"days": [{"day": 1, "title": "自由活动", "date": "2026-12-20", "spots": []}]},
        {"destination": "杭州", "startDate": "2026-12-20", "endDate": "", "days": []},
    ],
)
def test_empty_itinerary_returns_valid_files(itinerary: dict[str, Any]) -> None:
    _assert_valid_pdf(build_itinerary_pdf(itinerary))
    image = _assert_valid_png(build_itinerary_png(itinerary))
    # 内容很少时画布至少保持最小高度，方便前端按统一比例展示
    assert image.height >= 600


def test_none_itinerary_is_tolerated() -> None:
    # 契约上 itinerary 必须是 dict，但接口层可能把 None 透传进来，导出不应崩
    _assert_valid_pdf(build_itinerary_pdf(None))  # type: ignore[arg-type]
    _assert_valid_png(build_itinerary_png(None))  # type: ignore[arg-type]


# ---------------------------------------------------------------------- #
# 6. 缺字段：没日期 / 没标题 / 没备注 / 没 address / 没 cost                 #
# ---------------------------------------------------------------------- #
def test_missing_fields_are_skipped() -> None:
    itinerary = {
        "days": [
            {
                # 没有 title / date / summary
                "spots": [
                    # 只有名称
                    {"name": "只有名称的景点"},
                    # 没有名称（渲染为「未命名景点」），没有类别 / 地址 / 花费 / 备注
                    {"id": "spot_no_name"},
                    # 只有时间与花费
                    {"startTime": "14:00", "cost": 0},
                    # 只有结束时间
                    {"name": "只有结束时间", "endTime": "18:00", "category": "hotel"},
                ]
            }
        ]
    }
    _assert_valid_pdf(build_itinerary_pdf(itinerary, {"items": [{"category": "food", "amount": 0}]}))
    _assert_valid_png(build_itinerary_png(itinerary, {"items": [{"category": "food", "amount": 0}]}))


def test_spot_with_null_values_is_skipped_piecewise() -> None:
    itinerary = {
        "destination": None,
        "startDate": None,
        "endDate": None,
        "days": [
            None,
            {"day": 1, "spots": [None, {"name": None, "address": None, "notes": None, "cost": None}]},
        ],
    }
    _assert_valid_pdf(build_itinerary_pdf(itinerary))
    _assert_valid_png(build_itinerary_png(itinerary))


# ---------------------------------------------------------------------- #
# 7. 超长备注 / 超多景点：不崩且 PNG 高度受限                              #
# ---------------------------------------------------------------------- #
def test_long_notes_and_many_spots_stay_within_png_limit() -> None:
    long_note = "建议早到，避开人流高峰，西湖清晨的雾气非常值得一看。" * 60  # 约 1700 字
    spots = [
        {
            "id": f"spot_{index}",
            "name": f"西湖景点 {index}",
            "startTime": "09:00",
            "endTime": "10:00",
            "category": "sight",
            "address": "杭州市西湖区北山街",
            "cost": index * 10,
            "notes": long_note,
        }
        for index in range(40)
    ]
    itinerary = {
        "destination": "杭州",
        "startDate": "2026-12-20",
        "endDate": "2026-12-22",
        "days": [{"day": 1, "title": "西湖环线", "date": "2026-12-20", "spots": spots}],
    }

    pdf = _assert_valid_pdf(build_itinerary_pdf(itinerary, FULL_BUDGET))
    assert _pdf_page_count(pdf) >= 2, "超长内容应跨多页"

    image = _assert_valid_png(build_itinerary_png(itinerary, FULL_BUDGET))
    assert image.width == export_render.PNG_WIDTH
    assert image.height <= export_render.PNG_MAX_HEIGHT
    # 内容明显超出画布上限时，高度应被夹到上限而不是继续增长
    assert image.height == export_render.PNG_MAX_HEIGHT


def test_single_extremely_long_note_does_not_break_rendering() -> None:
    itinerary = {
        "destination": "杭州",
        "days": [
            {
                "day": 1,
                "title": "超长备注",
                "spots": [
                    {
                        "name": "西湖",
                        "startTime": "09:00",
                        "endTime": "17:00",
                        "category": "sight",
                        "address": "杭州市西湖区",
                        "cost": 0,
                        "notes": "很长的备注。" * 2000,
                    }
                ],
            }
        ],
    }
    _assert_valid_pdf(build_itinerary_pdf(itinerary))
    _assert_valid_png(build_itinerary_png(itinerary))


# ---------------------------------------------------------------------- #
# 8. 未知类别：原样展示，不崩                                              #
# ---------------------------------------------------------------------- #
def test_unknown_categories_render_without_error() -> None:
    itinerary = {
        "destination": "杭州",
        "days": [
            {
                "day": 1,
                "title": "夜游",
                "spots": [
                    {"name": "武林夜市", "category": "nightlife", "cost": 50, "notes": "小吃"},
                    {"name": "未知类型", "category": "自定义类别", "cost": 0},
                ],
            }
        ],
    }
    budget = {
        "currency": "CNY",
        "items": [
            {"category": "shopping", "amount": 200, "label": "购物"},
            {"category": "mystery", "amount": 50},
        ],
        "total": 250,
    }
    _assert_valid_pdf(build_itinerary_pdf(itinerary, budget))
    _assert_valid_png(build_itinerary_png(itinerary, budget))


def test_category_label_mappings_match_contract() -> None:
    assert export_render.SPOT_CATEGORY_LABELS == {
        "sight": "景点",
        "food": "餐饮",
        "transport": "交通",
        "hotel": "住宿",
        "activity": "体验",
    }
    assert export_render.BUDGET_CATEGORY_LABELS == {
        "tickets": "门票",
        "hotel": "酒店",
        "food": "餐饮",
        "transport": "交通",
    }
    # 未知类别原样返回，大小写不敏感的已知类别映射为中文
    assert export_render._spot_category_label("sight") == "景点"
    assert export_render._spot_category_label("SIGHT") == "景点"
    assert export_render._spot_category_label("nightlife") == "nightlife"
    assert export_render._budget_category_label("tickets") == "门票"
    assert export_render._budget_category_label("shopping") == "shopping"


# ---------------------------------------------------------------------- #
# 9. 渲染不修改调用方传入的 dict                                           #
# ---------------------------------------------------------------------- #
def test_render_does_not_mutate_input_itinerary_and_budget() -> None:
    itinerary = copy.deepcopy(FULL_ITINERARY)
    budget = copy.deepcopy(FULL_BUDGET)
    itinerary_snapshot = copy.deepcopy(itinerary)
    budget_snapshot = copy.deepcopy(budget)

    _assert_valid_pdf(build_itinerary_pdf(itinerary, budget))
    _assert_valid_png(build_itinerary_png(itinerary, budget))

    assert itinerary == itinerary_snapshot
    assert budget == budget_snapshot


def test_render_does_not_mutate_partial_input() -> None:
    itinerary: dict[str, Any] = {"days": [{"spots": [{"name": "西湖", "cost": 100}]}]}
    budget: dict[str, Any] = {"items": [{"category": "food", "amount": 100}]}
    itinerary_snapshot = copy.deepcopy(itinerary)
    budget_snapshot = copy.deepcopy(budget)

    _assert_valid_pdf(build_itinerary_pdf(itinerary, budget))
    _assert_valid_png(build_itinerary_png(itinerary, budget))

    assert itinerary == itinerary_snapshot
    assert budget == budget_snapshot


# ---------------------------------------------------------------------- #
# 10. 异常结构 / 异常预算：容错不崩                                        #
# ---------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "itinerary",
    [
        {"days": None},
        {"days": "不是列表"},
        {"days": [None, 1, "x", 3.14]},
        {"days": [{"spots": "不是列表"}]},
        {"days": [{"spots": [None, 42, {"name": None}]}]},
        {"days": [{"day": "abc", "spots": []}]},
        {"destination": 123, "startDate": 456, "days": []},
    ],
)
def test_malformed_itinerary_is_tolerated(itinerary: dict[str, Any]) -> None:
    _assert_valid_pdf(build_itinerary_pdf(itinerary))
    _assert_valid_png(build_itinerary_png(itinerary))


@pytest.mark.parametrize(
    "budget",
    [
        {},
        {"items": None},
        {"items": "不是列表"},
        {"items": [None, 42, {"amount": "abc"}]},
        {"items": [], "total": 100},
        {"items": [{"amount": 100}], "total": "abc"},
        {"items": [{"category": "food", "amount": "128.5", "note": "字符串金额"}]},
    ],
)
def test_malformed_budget_is_tolerated(budget: dict[str, Any]) -> None:
    _assert_valid_pdf(build_itinerary_pdf(FULL_ITINERARY, budget))
    _assert_valid_png(build_itinerary_png(FULL_ITINERARY, budget))


def test_non_dict_budget_is_ignored() -> None:
    _assert_valid_pdf(build_itinerary_pdf(FULL_ITINERARY, 42))  # type: ignore[arg-type]
    _assert_valid_png(build_itinerary_png(FULL_ITINERARY, "预算"))  # type: ignore[arg-type]


# ---------------------------------------------------------------------- #
# 11. 特殊字符 / 空白字段                                                   #
# ---------------------------------------------------------------------- #
def test_special_characters_and_whitespace_are_safe() -> None:
    itinerary = {
        "destination": "杭州 & 苏州 < 3 天 >",
        "startDate": "2026-12-20",
        "endDate": "2026-12-22",
        "days": [
            {
                "day": 1,
                "title": "含\"引号\"与'单引号'",
                "date": "2026-12-20",
                "summary": "第一行\n第二行\t制表符",
                "spots": [
                    {
                        "name": "名称 < 括号 & 符号",
                        "startTime": "09:00",
                        "endTime": "10:00",
                        "category": "activity",
                        "address": "地址\n第二行",
                        "cost": 0,
                        "notes": "备注：<标签> & 特殊字符 ~!@#",
                    }
                ],
            }
        ],
    }
    _assert_valid_pdf(build_itinerary_pdf(itinerary))
    _assert_valid_png(build_itinerary_png(itinerary))


def test_empty_string_fields_are_skipped() -> None:
    itinerary = {
        "destination": "",
        "startDate": "",
        "endDate": "",
        "days": [
            {
                "day": 1,
                "title": "",
                "date": "",
                "summary": "",
                "spots": [{"name": "   ", "address": "", "notes": "", "category": ""}],
            }
        ],
    }
    _assert_valid_pdf(build_itinerary_pdf(itinerary, {"currency": "", "items": [], "total": 0}))
    _assert_valid_png(build_itinerary_png(itinerary, {"currency": "", "items": [], "total": 0}))

# ---------------------------------------------------------------------- #
# 12. 字体降级：找不到中文字体 / CID 字体注册失败也不崩                      #
# ---------------------------------------------------------------------- #
def test_png_falls_back_when_no_cjk_font(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """候选字体全部不存在时应退回 Pillow 默认字体（只告警、不抛异常）。"""
    monkeypatch.setattr(export_render, "_PNG_FONT_CANDIDATES", ())
    monkeypatch.setattr(export_render, "_PNG_BOLD_FONT_CANDIDATES", ())
    export_render._png_font_path.cache_clear()
    export_render._png_bold_font_path.cache_clear()
    export_render._png_font.cache_clear()
    export_render._char_width.cache_clear()
    try:
        with caplog.at_level(logging.WARNING, logger=export_render.__name__):
            image = _assert_valid_png(build_itinerary_png(FULL_ITINERARY))
        assert image.width == export_render.PNG_WIDTH
    finally:
        # 清掉用默认字体算出来的缓存，避免污染其他用例的排版
        export_render._png_font_path.cache_clear()
        export_render._png_bold_font_path.cache_clear()
        export_render._png_font.cache_clear()
        export_render._char_width.cache_clear()
    assert "未找到可用的中文字体" in caplog.text


def test_pdf_falls_back_to_latin_font(monkeypatch: pytest.MonkeyPatch) -> None:
    """CID 中文字体不可用时降级 Helvetica，仍返回合法 PDF（字符被替换）。"""
    monkeypatch.setattr(export_render, "_pdf_font_name", export_render._PDF_FALLBACK_FONT)
    _assert_valid_pdf(build_itinerary_pdf(FULL_ITINERARY, FULL_BUDGET))
