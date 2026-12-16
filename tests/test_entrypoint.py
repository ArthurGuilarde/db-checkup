import json
import subprocess
import sys
from typing import Any

import pytest

import dbcheckup
from dbcheckup.__main__ import main
from dbcheckup.sampling import sampler_manager
from dbcheckup.window import UiNotBuiltError


def test_package_exposes_name_and_version() -> None:
    assert dbcheckup.APP_NAME == "DB-Checkup"
    assert dbcheckup.__version__


def test_main_opens_window() -> None:
    calls: list[dict[str, Any]] = []
    assert main([], opener=lambda **kw: calls.append(kw)) == 0
    assert calls == [{"debug": False}]


def test_main_passes_debug_flag() -> None:
    calls: list[dict[str, Any]] = []
    main(["--debug"], opener=lambda **kw: calls.append(kw))
    assert calls == [{"debug": True}]


def test_main_explains_missing_ui(capsys: pytest.CaptureFixture[str]) -> None:
    def opener(**_: Any) -> None:
        raise UiNotBuiltError("Interface não encontrada")

    assert main([], opener=opener) == 2
    assert "Interface não encontrada" in capsys.readouterr().err


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert dbcheckup.__version__ in capsys.readouterr().out


def test_runs_as_module() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "dbcheckup", "--version"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "DB-Checkup" in result.stdout


def test_self_check_reports_ok(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "index.html").write_text("<!doctype html>", encoding="utf-8")
    monkeypatch.setattr("dbcheckup.window.web_dir", lambda: tmp_path)
    assert main(["--self-check"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["app"] == "DB-Checkup"
    assert report["frozen"] is False
    assert "error" not in report
    assert report["rules"]["rules"] >= 2


def test_self_check_fails_without_ui(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("dbcheckup.window.web_dir", lambda: tmp_path)
    assert main(["--self-check"]) == 1
    assert "UiNotBuiltError" in json.loads(capsys.readouterr().out)["error"]


def test_closing_the_window_stops_sampling(monkeypatch: pytest.MonkeyPatch) -> None:
    stopped: list[bool] = []
    monkeypatch.setattr(sampler_manager(), "stop_all", lambda: stopped.append(True))
    assert main([], opener=lambda **kw: None) == 0
    assert stopped == [True]
