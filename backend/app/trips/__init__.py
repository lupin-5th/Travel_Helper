"""行程（Trip）管理：把生成出来的「行程 / 预算 / 地图」变成可按城市管理的实体。

- store.py：trips 表（SQLite，与多轮对话 / 结构化数据共用同一个库）；
- service.py：列表 / 详情 / 编辑（自动重算预算、重建地图）/ 删除 / 从结构化数据同步索引。

设计：artifacts 表继续承载三种结构化数据（itinerary / budget / map），
trips 表只做管理索引（id / session_id / city / title / 时间），两者用 session_id 关联。
这样旧的 artifacts 数据可以懒迁移成 Trip，删除 Trip 时也能级联清理三种数据。
"""

from __future__ import annotations

from app.trips.store import TripStore, get_trip_store, normalize_city

__all__ = ["TripStore", "get_trip_store", "normalize_city"]
