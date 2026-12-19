"""Permissões por recurso: catálogo de categorias e verificação dos privilégios."""

from dbcheckup.privileges.catalog import (
    ACTION_GROUPS,
    CATEGORIES,
    CATEGORY_IDS,
    FEATURES,
    Catalog,
    action_group,
    catalog_for,
)
from dbcheckup.privileges.probe import (
    NotReadOnlyError,
    PrivilegeReport,
    check_privileges,
    parse_grants,
)

__all__ = [
    "ACTION_GROUPS",
    "CATEGORIES",
    "CATEGORY_IDS",
    "FEATURES",
    "Catalog",
    "NotReadOnlyError",
    "PrivilegeReport",
    "action_group",
    "catalog_for",
    "check_privileges",
    "parse_grants",
]
