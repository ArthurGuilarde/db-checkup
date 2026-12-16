"""Erros padronizados da ponte: código estável (para a interface decidir) e mensagem legível."""

from __future__ import annotations

from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    UNKNOWN_COMMAND = "unknown_command"
    INVALID_PARAMS = "invalid_params"
    INTERNAL_ERROR = "internal_error"


class BridgeError(Exception):
    """Erro esperado, que a interface mostra ao usuário. Comandos levantam este erro (ou filhos)."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = message
        self.details = details or {}

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            payload["details"] = self.details
        return payload
