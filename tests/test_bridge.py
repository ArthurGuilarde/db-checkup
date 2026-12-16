"""Testes da ponte sem abrir janela: chamam BridgeApi.call como a interface chamaria."""

from typing import Any

import pytest

import dbcheckup
from dbcheckup.bridge import BridgeApi, BridgeError, CommandRegistry, ErrorCode


@pytest.fixture
def registry() -> CommandRegistry:
    reg = CommandRegistry()

    @reg.command("math.add")
    def add(a: int, b: int) -> int:
        return a + b

    @reg.command("fail.expected")
    def expected() -> None:
        raise BridgeError("connection_refused", "O servidor recusou a conexão.", {"port": 5432})

    @reg.command("fail.crash")
    def crash() -> None:
        raise RuntimeError("boom")

    return reg


@pytest.fixture
def api(registry: CommandRegistry) -> BridgeApi:
    return BridgeApi(registry)


def test_success_envelope(api: BridgeApi) -> None:
    assert api.call("math.add", {"a": 2, "b": 3}) == {"ok": True, "result": 5}


def test_unknown_command(api: BridgeApi) -> None:
    response = api.call("nao.existe")
    assert response["ok"] is False
    assert response["error"]["code"] == ErrorCode.UNKNOWN_COMMAND
    assert "nao.existe" in response["error"]["message"]


@pytest.mark.parametrize("params", [{"a": 1}, {"a": 1, "b": 2, "c": 3}])
def test_invalid_params(api: BridgeApi, params: dict[str, Any]) -> None:
    response = api.call("math.add", params)
    assert response["ok"] is False
    assert response["error"]["code"] == ErrorCode.INVALID_PARAMS


@pytest.mark.parametrize(("command", "params"), [(123, None), ("math.add", [1, 2])])
def test_malformed_call(api: BridgeApi, command: Any, params: Any) -> None:
    response = api.call(command, params)
    assert response["error"]["code"] == ErrorCode.INVALID_PARAMS


def test_expected_error_keeps_code_and_details(api: BridgeApi) -> None:
    response = api.call("fail.expected")
    assert response == {
        "ok": False,
        "error": {
            "code": "connection_refused",
            "message": "O servidor recusou a conexão.",
            "details": {"port": 5432},
        },
    }


def test_unexpected_exception_becomes_readable_error(
    api: BridgeApi, caplog: pytest.LogCaptureFixture
) -> None:
    response = api.call("fail.crash")
    assert response["ok"] is False
    error = response["error"]
    assert error["code"] == ErrorCode.INTERNAL_ERROR
    assert "fail.crash" in error["message"]
    assert error["details"]["type"] == "RuntimeError"
    assert "boom" in caplog.text


def test_duplicate_registration_is_rejected(registry: CommandRegistry) -> None:
    with pytest.raises(ValueError, match="já registrado"):
        registry.command("math.add")(lambda: None)


def test_only_call_is_public() -> None:
    public = [name for name in dir(BridgeApi()) if not name.startswith("_")]
    assert public == ["call"]


def test_default_commands() -> None:
    api = BridgeApi()
    info = api.call("app.info")
    assert info["ok"] is True
    assert info["result"]["name"] == "DB-Checkup"
    assert info["result"]["version"] == dbcheckup.__version__
    assert api.call("app.ping", {"message": "oi"}) == {"ok": True, "result": {"message": "oi"}}
