"""行程管理相关的领域异常。"""

from __future__ import annotations

__all__ = ["TripError", "TripNotFoundError", "TripValidationError"]


class TripError(Exception):
    """行程管理错误基类；str(exc) 可直接展示给用户。"""


class TripNotFoundError(TripError):
    """行程不存在（可能已被删除）。"""


class TripValidationError(TripError):
    """提交的行程数据不合法（例如没有任何一天）。"""
