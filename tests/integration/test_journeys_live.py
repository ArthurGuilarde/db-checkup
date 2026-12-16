"""Jornadas de uso 1 a 7 pela ponte, contra o PostgreSQL 17 e o MySQL 8 de teste.

É a parte automática do roteiro de ponta a ponta (docs/testing/ROTEIRO-E2E-WINDOWS.md); a janela e o
executável no Windows ficam com o roteiro manual.
"""

from __future__ import annotations

import base64

from dbcheckup.bridge.api import BridgeApi
from testenv.settings import SampleDatabase


def _form(db: SampleDatabase) -> dict[str, object]:
    return {
        "name": "Jornada",
        "engine": db.engine,
        "host": db.host,
        "port": db.port,
        "username": db.user,
        "database": db.database,
    }


def test_journeys_one_to_seven(any_db: SampleDatabase) -> None:
    api = BridgeApi()
    # 1. primeiro uso: idioma escolhido e guardado
    assert api.call("settings.set_language", {"language": "en"})["ok"] is True
    assert api.call("settings.get")["result"]["language"] == "en"
    assert api.call("settings.set_language", {"language": "pt"})["ok"] is True

    # 2. nova conexão: testa, salva, liga; o app diz a versão e as regras em uso
    tested = api.call(
        "connections.test", {"connection": _form(any_db), "password": any_db.password}
    )
    assert tested["ok"] is True, tested
    created = api.call(
        "connections.create", {"connection": _form(any_db), "password": any_db.password}
    )
    cid = int(created["result"]["id"])
    opened = api.call("connections.open", {"id": cid})
    assert opened["ok"] is True, opened
    assert opened["result"]["rules"]["status"] in ("exact", "nearest")
    assert opened["result"]["rules"]["rule_count"] > 0

    # 3. check-up: achados com nome técnico e explicação, sem erro de regra
    diag = api.call("diagnostics.run", {"id": cid})
    assert diag["ok"] is True, diag
    assert diag["result"]["errors"] == []
    assert diag["result"]["rules_run"] > 0
    for finding in diag["result"]["findings"]:
        assert finding["explanation"]
        assert finding["technical_term"]

    # 4. modo seguro ligado por padrão: a intervenção é recusada até o usuário desligar e confirmar
    safe = api.call("connections.get", {"id": cid})["result"]
    assert safe["safe_mode"] is True
    wanted = (
        f"{any_db.engine}.logs.enable_connections"
        if any_db.engine == "postgresql"
        else "mysql.logs.enable_general_log"
    )
    blocked = api.call("interventions.run", {"id": cid, "intervention": wanted, "confirmed": True})
    assert blocked["ok"] is False
    assert blocked["error"]["code"] == "safe_mode_on"
    off_without_confirm = api.call("connections.set_safe_mode", {"id": cid, "enabled": False})
    assert off_without_confirm["ok"] is False
    assert api.call("connections.get", {"id": cid})["result"]["safe_mode"] is True

    # 5. comparativa: a mesma ação nos dois bancos
    compare = api.call("rules.compare")
    assert compare["ok"] is True
    both = [
        a
        for a in compare["result"]["actions"]
        if all(entry is not None for entry in a["sides"].values())
    ]
    assert both, "nenhuma ação existe nos dois bancos"

    # 6. logs de acesso: o app sabe dizer se o log está ligado
    log = api.call("logs.access", {"id": cid})
    assert log["ok"] is True
    assert isinstance(log["result"]["access_log"]["enabled"], bool)

    # 7. atualizar as regras: um arquivo que não é pacote de regras é recusado com aviso
    status = api.call("rules.status")["result"]
    assert status["active"]["version"]
    stale = api.call("rules.import", {"content_base64": base64.b64encode(b"{}").decode()})
    assert stale["ok"] is False
    assert stale["error"]["code"] == "invalid_rules_package"

    api.call("connections.close", {"id": cid})
