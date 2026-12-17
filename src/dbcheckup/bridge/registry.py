"""Registro de comandos que a interface pode chamar."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, TypeVar

from dbcheckup.bridge.errors import BridgeError, ErrorCode
from dbcheckup.diagnostics import progress

Handler = Callable[..., Any]
H = TypeVar("H", bound=Handler)


@dataclass(frozen=True)
class Command:
    name: str
    handler: Handler
    signature: inspect.Signature


class CommandRegistry:
    def __init__(self) -> None:
        self._commands: dict[str, Command] = {}

    def command(self, name: str) -> Callable[[H], H]:
        """Decorador: registra `handler` com o nome `name` (ex.: "app.info")."""

        def decorator(handler: H) -> H:
            if name in self._commands:
                raise ValueError(f"comando já registrado: {name}")
            self._commands[name] = Command(name, handler, inspect.signature(handler))
            return handler

        return decorator

    def names(self) -> list[str]:
        return sorted(self._commands)

    def invoke(self, name: str, params: Mapping[str, Any] | None = None) -> Any:
        command = self._commands.get(name)
        if command is None:
            raise BridgeError(
                ErrorCode.UNKNOWN_COMMAND, f"Comando desconhecido: {name}", {"command": name}
            )
        params = dict(params or {})
        # progresso de diagnóstico: a interface manda `run_id` em qualquer comando
        # (os comandos progress.* têm `run_id` como parâmetro próprio e o recebem normalmente)
        run_id = None if "run_id" in command.signature.parameters else params.pop("run_id", None)
        try:
            command.signature.bind(**params)
        except TypeError as exc:
            raise BridgeError(
                ErrorCode.INVALID_PARAMS,
                f"Parâmetros inválidos para {name}: {exc}",
                {"command": name},
            ) from exc
        if isinstance(run_id, str) and run_id:
            with progress.track(run_id):
                return command.handler(**params)
        return command.handler(**params)
