"""Base das intervenções (ADR-008): ações que alteram o servidor analisado.

Regras desta base, que toda intervenção segue:
- é **declarada** aqui, com título, descrição, efeito esperado (pt e en) e o **comando exato**;
- com o **modo seguro ligado** ela é bloqueada (`safe_mode_on`); a interface explica como desligar;
- com ele desligado, a interface mostra o comando e só roda depois de **confirmação explícita**
  (`confirmed=True`, senão `confirmation_required`);
- cada execução fica **registrada** no banco local (`intervention_log`): quando, conexão, comando,
  resultado.

Declarar uma intervenção nova:

    register(Intervention(
        id="postgresql.sessions.cancel",
        engine="postgresql",
        title={"pt": "...", "en": "..."},
        description={"pt": "...", "en": "..."},
        effect={"pt": "...", "en": "..."},
        sql="SELECT pg_cancel_backend({pid:int})",
        params=(Param("pid", "int"),),
    ))
"""

from __future__ import annotations

# Intervenções do MVP: registradas ao importar o pacote
from dbcheckup.interventions import access_grants as _access_grants  # noqa: F401
from dbcheckup.interventions import access_groups as _access_groups  # noqa: F401
from dbcheckup.interventions import access_many as _access_many  # noqa: F401
from dbcheckup.interventions import access_users as _access_users  # noqa: F401
from dbcheckup.interventions import builtin as _builtin  # noqa: F401
from dbcheckup.interventions import server_limits as _server_limits  # noqa: F401
from dbcheckup.interventions import user_limits as _user_limits  # noqa: F401
from dbcheckup.interventions.catalog import (
    Intervention,
    InterventionError,
    InterventionInfo,
    Param,
    all_interventions,
    get_intervention,
    mask_secrets,
    register,
    render_sql,
    render_statements,
    repeat_values,
    rest_of_value,
    secret_values,
    unregister,
)
from dbcheckup.interventions.log import InterventionLog, LogEntry, NewLogEntry

__all__ = [
    "Intervention",
    "InterventionError",
    "InterventionInfo",
    "InterventionLog",
    "LogEntry",
    "NewLogEntry",
    "Param",
    "all_interventions",
    "get_intervention",
    "mask_secrets",
    "register",
    "render_sql",
    "render_statements",
    "repeat_values",
    "rest_of_value",
    "secret_values",
    "unregister",
]
