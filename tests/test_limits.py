"""Limites ajustáveis: valores global e por conexão, ordem de resolução e ponte."""

from __future__ import annotations

import pytest

from dbcheckup.bridge.api import BridgeApi
from dbcheckup.limits import (
    INACTIVITY_DAYS,
    LimitError,
    LimitsStore,
    app_params,
    check_value,
    merge_params,
    rule_param_defs,
)
from dbcheckup.settings import SettingsStore
from dbcheckup.storage import get_database

PARAMS = app_params()
BY_ID = {p["id"]: p for p in PARAMS}


@pytest.fixture
def store() -> LimitsStore:
    return LimitsStore(get_database(), SettingsStore())


@pytest.fixture
def api() -> BridgeApi:
    return BridgeApi()


def new_connection(api: BridgeApi, name: str = "a") -> int:
    res = api.call(
        "connections.create",
        {
            "connection": {
                "name": name,
                "engine": "postgresql",
                "host": "127.0.0.1",
                "port": 5432,
                "username": "u",
                "database": "d",
            },
            "password": "p",
        },
    )
    return int(res["result"]["id"])


def test_default_inactivity_is_two_months(store: LimitsStore) -> None:
    effective = store.effective(PARAMS)
    assert effective[INACTIVITY_DAYS] == {"value": 60.0, "source": "default"}


def test_resolution_order_connection_global_default(store: LimitsStore, api: BridgeApi) -> None:
    conn = new_connection(api)
    other = new_connection(api, "b")
    param = BY_ID[INACTIVITY_DAYS]
    store.set_global(param, 90)
    store.set_connection(conn, param, 120)
    assert store.effective(PARAMS, conn)[INACTIVITY_DAYS] == {
        "value": 120.0,
        "source": "connection",
    }
    assert store.effective(PARAMS, other)[INACTIVITY_DAYS] == {"value": 90.0, "source": "global"}
    store.clear_connection(conn, INACTIVITY_DAYS)
    assert store.effective(PARAMS, conn)[INACTIVITY_DAYS]["source"] == "global"
    store.clear_global(INACTIVITY_DAYS)
    assert store.effective(PARAMS, conn)[INACTIVITY_DAYS]["source"] == "default"


def test_value_outside_range_or_not_a_number_is_refused(store: LimitsStore) -> None:
    param = BY_ID[INACTIVITY_DAYS]
    for bad in (0, 1, 99999, "30", None, True, float("nan")):
        with pytest.raises(LimitError):
            check_value(param, bad)
        with pytest.raises(LimitError):
            store.set_global(param, bad)
    assert store.global_values() == {}


def test_deleting_a_connection_removes_its_limits(store: LimitsStore, api: BridgeApi) -> None:
    conn = new_connection(api)
    store.set_connection(conn, BY_ID[INACTIVITY_DAYS], 100)
    api.call("connections.delete", {"id": conn})
    assert store.connection_values(conn) == {}


def test_rule_params_join_the_list_and_the_app_catalog_wins() -> None:
    rule = {
        "params": [
            {"id": "x_limit", "label": {"pt": "X", "en": "X"}, "default": 5, "unit": "s"},
            {"id": INACTIVITY_DAYS, "label": {"pt": "Y", "en": "Y"}, "default": 1},
        ]
    }
    merged = merge_params(app_params(), rule_param_defs([rule, rule]))
    ids = [p["id"] for p in merged]
    assert ids.count("x_limit") == 1
    assert ids.count(INACTIVITY_DAYS) == 1
    assert BY_ID[INACTIVITY_DAYS]["default"] == 60


def test_bridge_commands(api: BridgeApi) -> None:
    res = api.call("limits.list")["result"]
    item = next(i for i in res["limits"] if i["id"] == INACTIVITY_DAYS)
    assert (item["value"], item["source"], item["default"]) == (60.0, "default", 60.0)

    res = api.call("limits.set", {"id": INACTIVITY_DAYS, "value": 45})["result"]
    item = next(i for i in res["limits"] if i["id"] == INACTIVITY_DAYS)
    assert (item["value"], item["source"], item["global_value"]) == (45.0, "global", 45.0)

    conn = new_connection(api)
    res = api.call("limits.set", {"id": INACTIVITY_DAYS, "value": 100, "connection_id": conn})
    item = next(i for i in res["result"]["limits"] if i["id"] == INACTIVITY_DAYS)
    assert (item["value"], item["source"], item["override_value"]) == (100.0, "connection", 100.0)

    res = api.call("limits.set", {"id": INACTIVITY_DAYS, "value": None, "connection_id": conn})
    item = next(i for i in res["result"]["limits"] if i["id"] == INACTIVITY_DAYS)
    assert item["source"] == "global"
    assert item["override_value"] is None

    assert (
        api.call("limits.set", {"id": INACTIVITY_DAYS, "value": 1})["error"]["code"]
        == "invalid_params"
    )
    assert (
        api.call("limits.set", {"id": "nao_existe", "value": 1})["error"]["code"]
        == "invalid_params"
    )
    assert (
        api.call("limits.list", {"connection_id": 999})["error"]["code"] == "connection_not_found"
    )
