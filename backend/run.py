"""本地启动入口：``python run.py``。

监听地址与端口取自 ``backend/.env`` 的 ``APP_HOST`` / ``APP_PORT``。
"""

from __future__ import annotations

import uvicorn

from app.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=settings.app_host,
        port=settings.app_port,
        reload=True,
    )


if __name__ == "__main__":
    main()
