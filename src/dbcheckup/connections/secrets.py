"""Senhas das conexões no cofre do sistema operacional, via keyring (ADR-006).

Windows: Gerenciador de Credenciais; Linux: Secret Service. A senha nunca vai para o SQLite,
para log ou para exportação. Sem cofre disponível, nada é gravado: o app pede a senha a cada
conexão.
"""

from __future__ import annotations

import logging

import keyring
import keyring.backends.fail
import keyring.errors
from keyring.backend import KeyringBackend

log = logging.getLogger(__name__)

SERVICE = "DB-Checkup"


def _key(connection_id: int) -> str:
    return f"connection-{connection_id}"


class SecretStore:
    def __init__(self, backend: KeyringBackend | None = None) -> None:
        self._backend = backend

    @property
    def backend(self) -> KeyringBackend:
        return self._backend or keyring.get_keyring()

    @property
    def backend_name(self) -> str:
        backend = self.backend
        return f"{type(backend).__module__}.{type(backend).__name__}"

    def available(self) -> bool:
        backend = self.backend
        if isinstance(backend, keyring.backends.fail.Keyring):
            return False
        try:
            return float(backend.priority) > 0
        except Exception:
            return False

    def set(self, connection_id: int, password: str) -> bool:
        """Guarda a senha. False quando não há cofre ou ele recusou (nada é gravado)."""
        if not self.available():
            return False
        try:
            self.backend.set_password(SERVICE, _key(connection_id), password)
        except keyring.errors.KeyringError as exc:
            log.warning("cofre recusou guardar a senha da conexão %s: %s", connection_id, exc)
            return False
        return True

    def get(self, connection_id: int) -> str | None:
        if not self.available():
            return None
        try:
            return self.backend.get_password(SERVICE, _key(connection_id))
        except keyring.errors.KeyringError as exc:
            log.warning("cofre recusou ler a senha da conexão %s: %s", connection_id, exc)
            return None

    def has(self, connection_id: int) -> bool:
        return self.get(connection_id) is not None

    def delete(self, connection_id: int) -> None:
        if not self.available():
            return
        try:
            self.backend.delete_password(SERVICE, _key(connection_id))
        except keyring.errors.PasswordDeleteError:
            pass  # não havia senha guardada
        except keyring.errors.KeyringError as exc:
            log.warning("cofre recusou apagar a senha da conexão %s: %s", connection_id, exc)
