"""行程导出模块：把结构化行程 / 预算渲染成可下载的 PDF 或 PNG。

对外只暴露两个函数，后端路由（POST /api/export）按导出类型二选一：

    from app.exporting import build_itinerary_pdf, build_itinerary_png

    pdf_bytes = build_itinerary_pdf(itinerary, budget)   # b"%PDF" 开头
    png_bytes = build_itinerary_png(itinerary, budget)   # PNG 文件签名开头

输入是前端格式（camelCase、model_dump(by_alias=True, exclude_none=True)）的 dict：

- itinerary：destination / startDate / endDate / days[].spots[]；
- budget：currency / items[].category|label|amount|note / total，可为 None。

两个函数都返回非空文件字节；输入为空 / 缺字段时渲染「暂无行程安排」而不是抛异常。
字体与降级策略、版式细节见 render.py 模块文档。
"""

from __future__ import annotations

from app.exporting.render import build_itinerary_pdf, build_itinerary_png

__all__ = ["build_itinerary_pdf", "build_itinerary_png"]
