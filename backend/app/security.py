"""密钥脱敏工具。

任何要写进日志或返回给前端的文本，都必须先过 :func:`redact_secrets`。
原则：密钥只在内存里流转，不进日志、不进异常信息、不进响应体。
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_SK_PATTERN = re.compile(r"sk-[A-Za-z0-9_\-]{6,}")
_BEARER_PATTERN = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-~+/]{8,}=*")
_KEY_VALUE_PATTERN = re.compile(
    r"(?i)\b(api[_-]?key|authorization|access[_-]?token|secret)\b(\s*[:=]\s*)[\"']?[^\s\"',;]{6,}"
)

_PLACEHOLDER = "***"


def redact_secrets(text: str, secrets: Iterable[str] = ()) -> str:
    """把已知密钥与常见密钥形态替换成 ``***``。

    ``secrets`` 传入本次请求实际使用的密钥明文（例如硅基流动 API Key），
    保证即使它被原样拼进了上游报错文本也不会外泄。
    """
    if not text:
        return ""

    cleaned = text
    for secret in secrets:
        if secret and len(secret) >= 4:
            cleaned = cleaned.replace(secret, _PLACEHOLDER)

    cleaned = _SK_PATTERN.sub("sk-***", cleaned)
    cleaned = _BEARER_PATTERN.sub("Bearer ***", cleaned)
    cleaned = _KEY_VALUE_PATTERN.sub(lambda match: f"{match.group(1)}{match.group(2)}{_PLACEHOLDER}", cleaned)
    return cleaned
