"""Objeto exposto ao pywebview como `js_api`. Só o método `call` fica visível na interface."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from dbcheckup.bridge.errors import BridgeError, ErrorCode
from dbcheckup.bridge.registry import CommandRegistry

log = logging.getLogger(__name__)


class BridgeApi:
    def __init__(self, registry: CommandRegistry | None = None) -> None:
        if registry is None:
            from dbcheckup.bridge.commands import registry as default_registry  # noqa: PLC0415

            registry = default_registry
        # atributo "privado": o pywebview não expõe nomes com _ à interface
        self._registry = registry

    def call(self, command: str, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Executa um comando e sempre devolve um envelope; nunca deixa exceção escapar."""
        if not isinstance(command, str) or (params is not None and not isinstance(params, Mapping)):
            error = BridgeError(ErrorCode.INVALID_PARAMS, "Chamada inválida à ponte.")
            return {"ok": False, "error": error.to_payload()}
        try:
            result = self._registry.invoke(command, params)
        except BridgeError as exc:
            log.info("comando %s falhou: %s (%s)", command, exc.message, exc.code)
            return {"ok": False, "error": exc.to_payload()}
        except Exception as exc:
            log.exception("erro inesperado no comando %s", command)
            error = BridgeError(
                ErrorCode.INTERNAL_ERROR,
                f"Erro inesperado ao executar {command}.",
                {"command": command, "type": type(exc).__name__, "detail": str(exc)},
            )
            return {"ok": False, "error": error.to_payload()}
        return {"ok": True, "result": result}
