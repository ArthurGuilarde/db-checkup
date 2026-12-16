"""Ponte entre a interface (TypeScript) e o Python, pelo `js_api` do pywebview (ADR-005).

A interface chama sempre `window.pywebview.api.call(comando, params)` e recebe um envelope:

- sucesso: `{"ok": true, "result": ...}`
- erro:    `{"ok": false, "error": {"code": "...", "message": "...", "details": {...}}}`

Os comandos ficam registrados num único lugar: `dbcheckup.bridge.commands`.
"""

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.bridge.errors import BridgeError, ErrorCode
from dbcheckup.bridge.registry import CommandRegistry

__all__ = ["BridgeApi", "BridgeError", "CommandRegistry", "ErrorCode"]
