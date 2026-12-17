"""Histórico de ações: todos os tipos, retenção, filtros, exportação e segredos."""

from __future__ import annotations

import datetime as dt

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.interventions.log import InterventionLog, kind_of, redact
from dbcheckup.storage import get_database

FORM = {
    "name": "Loja",
    "engine": "postgresql",
    "host": "localhost",
    "port": 5432,
    "username": "u",
    "database": "shop",
}


def new_entry(**over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "connection_id": None,
        "connection_name": "Loja",
        "intervention_id": "pg.vacuum",
        "sql": "VACUUM t",
        "status": "ok",
        "result": "ok",
    }
    return {**base, **over}


def test_tipo_vem_do_identificador_de_cada_origem() -> None:
    """Cada origem já usa um identificador; o tipo sai dele."""
    assert kind_of("pg.vacuum") == "intervention"
    assert kind_of("finding:rule_x") == "finding"
    assert kind_of("editor:grid") == "grid_edit"
    assert kind_of("editor:sql") == "editor_write"
    assert kind_of("safe_mode:off") == "safe_mode"
    assert kind_of("setting:limit:inactivity_days") == "setting"


def test_registro_guarda_tipo_duracao_e_resultado() -> None:
    """Data, conexão, tipo, SQL exato, resultado e duração."""
    history = InterventionLog(get_database())
    entry = history.record(new_entry(duration_ms=1234))  # type: ignore[arg-type]
    assert entry["kind"] == "intervention"
    assert entry["duration_ms"] == 1234
    assert entry["sql"] == "VACUUM t"
    assert entry["connection_name"] == "Loja"
    assert entry["executed_at"].endswith("+00:00")


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        (
            "UPDATE users SET senha = 'abc123' WHERE id = 1",
            "UPDATE users SET senha = '***' WHERE id = 1",
        ),
        (
            "UPDATE u SET password_hash = 'x''y', name = 'Ana' WHERE id = 2",
            "UPDATE u SET password_hash = '***', name = 'Ana' WHERE id = 2",
        ),
        ("CREATE USER bob IDENTIFIED BY 'segredo'", "CREATE USER bob IDENTIFIED BY '***'"),
        ("ALTER ROLE bob PASSWORD 'segredo'", "ALTER ROLE bob PASSWORD '***'"),
        (
            "ALTER USER bob IDENTIFIED WITH caching_sha2_password BY 'x'",
            "ALTER USER bob IDENTIFIED WITH caching_sha2_password BY '***'",
        ),
        ("UPDATE t SET api_key = 123 WHERE id = 1", "UPDATE t SET api_key = '***' WHERE id = 1"),
        ("UPDATE t SET nome = 'Ana' WHERE id = 1", "UPDATE t SET nome = 'Ana' WHERE id = 1"),
    ],
)
def test_senhas_e_campos_sensiveis_nunca_entram(sql: str, expected: str) -> None:
    """O histórico nunca guarda senha nem valor de campo sensível."""
    assert redact(sql) == expected
    history = InterventionLog(get_database())
    entry = history.record(new_entry(sql=sql, result=sql))  # type: ignore[arg-type]
    assert entry["sql"] == expected
    assert entry["result"] == expected


def test_retencao_apaga_o_que_passou_dos_dias() -> None:
    """A retenção é ajustável e apaga as ações antigas."""
    history = InterventionLog(get_database())
    now = dt.datetime.now(dt.UTC)
    history.record(new_entry(sql="velho"), at=now - dt.timedelta(days=100))  # type: ignore[arg-type]
    history.record(new_entry(sql="novo"), at=now - dt.timedelta(days=2))  # type: ignore[arg-type]
    assert history.prune(90) == 1
    assert [e["sql"] for e in history.recent()] == ["novo"]


def test_lista_mostra_30_por_padrao_e_o_limite_e_ajustavel() -> None:
    """Padrão 30 ações; quantidade e retenção mudam em Configurações."""
    api = BridgeApi()
    history = InterventionLog(get_database())
    for n in range(45):
        history.record(new_entry(sql=f"VACUUM t{n}"))  # type: ignore[arg-type]
    first = api.call("actions.list")["result"]
    assert first["limit"] == 30
    assert len(first["entries"]) == 30
    assert first["total"] >= 45
    assert first["entries"][0]["sql"] == "VACUUM t44"
    second = api.call("actions.set_settings", {"limit": 10, "keep_days": 30})["result"]
    assert (second["limit"], second["keep_days"]) == (10, 30)
    assert len(second["entries"]) == 10
    bad = api.call("actions.set_settings", {"limit": 5})
    assert bad["ok"] is False
    assert bad["error"]["code"] == "invalid_params"


def test_filtros_por_conexao_e_tipo_e_exportar_md() -> None:
    """Filtro por conexão e por tipo, e exportar em .md."""
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    history = InterventionLog(get_database())
    history.record(new_entry(connection_id=cid, sql="VACUUM a"))  # type: ignore[arg-type]
    history.record(new_entry(connection_id=cid, intervention_id="finding:r", sql="ANALYZE b"))  # type: ignore[arg-type]
    history.record(new_entry(intervention_id="setting:x", sql="Limite x: 5"))  # type: ignore[arg-type]
    by_conn = api.call("actions.list", {"connection_id": cid})["result"]
    assert {e["sql"] for e in by_conn["entries"]} >= {"VACUUM a", "ANALYZE b"}
    assert all(e["connection_id"] == cid for e in by_conn["entries"])
    by_kind = api.call("actions.list", {"kind": "finding"})["result"]
    assert [e["sql"] for e in by_kind["entries"]] == ["ANALYZE b"]
    assert api.call("actions.list", {"kind": "nada"})["ok"] is False
    exported = api.call("actions.export", {"kind": "finding"})["result"]
    assert exported["filename"].startswith("historico-de-acoes-")
    assert exported["filename"].endswith(".md")
    assert "ANALYZE b" in exported["markdown"]
    assert "VACUUM a" not in exported["markdown"]
    assert "```sql" in exported["markdown"]


def test_modo_seguro_e_configuracao_entram_no_historico(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mudanças de modo seguro e de configuração são ações do histórico."""
    api = BridgeApi()
    cid = api.call("connections.create", {"connection": FORM, "password": "p"})["result"]["id"]
    api.call("connections.set_safe_mode", {"id": cid, "enabled": False, "confirmed": True})
    api.call("connections.set_safe_mode", {"id": cid, "enabled": True})
    api.call("editor.set_settings", {"max_rows": 1000})
    entries = api.call("actions.list")["result"]["entries"]
    by_kind = {e["intervention_id"]: e for e in entries}
    assert by_kind["safe_mode:off"]["kind"] == "safe_mode"
    assert by_kind["safe_mode:off"]["connection_id"] == cid
    assert "safe_mode:on" in by_kind
    assert by_kind["setting:editor"]["kind"] == "setting"
    assert api.call("actions.list", {"kind": "safe_mode"})["result"]["total"] == 2
