"""结构化数据（行程 / 预算 / 地图）与导出。

本包负责把「对话里生成的旅行计划」变成前端各页面可以直接渲染的结构化数据：

- `schemas`：与前端 `Itinerary` / `BudgetBreakdown` / `MapData` 对齐的 pydantic 模型；
- `store`：按 `sessionId` 持久化结构化数据（与多轮对话同一个 SQLite 文件）；
- `tools`：`save_itinerary` / `save_budget` 两个 Agent 工具；
- `extraction`：回答流结束后从对话中提取结构化数据的兜底方案（模型没调工具时用）；
- `budget`：由行程条目花费汇总预算（没有独立预算数据时的兜底）；
- `map_builder`：用高德地理编码 + 路线规划生成地图点位与 GeoJSON 路线；
- `editor`：行程编辑（删除 / 上下移；新增与修改需要前端编辑表单，暂未开放）；
- `pipeline`：把上面这些串成一轮对话结束后的「生成结构化数据」流程。

导出（PDF / 图片）在 `app.exporting` 包里。
"""

from __future__ import annotations

# 子模块按需导入，避免 agents/runner 在不使用结构化数据时引入 reportlab / Pillow。
__all__: list[str] = []
