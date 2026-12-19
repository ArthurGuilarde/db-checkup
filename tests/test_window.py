import sys
from pathlib import Path
from typing import Any

import pytest

from dbcheckup.bridge import BridgeApi
from dbcheckup.window import UiNotBuiltError, WindowConfig, index_file, open_window, web_dir


class FakeWebview:
    def __init__(self) -> None:
        self.windows: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.started: dict[str, Any] | None = None

    def create_window(self, *args: Any, **kwargs: Any) -> None:
        self.windows.append((args, kwargs))

    def start(self, **kwargs: Any) -> None:
        self.started = kwargs


@pytest.fixture
def built_ui(tmp_path: Path) -> Path:
    index = tmp_path / "index.html"
    index.write_text("<!doctype html><title>DB-Checkup</title>", encoding="utf-8")
    return index


def test_open_window_loads_local_file_without_server(built_ui: Path) -> None:
    fake = FakeWebview()
    open_window(index=built_ui, webview_module=fake)

    (args, kwargs) = fake.windows[0]
    assert args == ("DB-Checkup",)
    assert kwargs["url"] == built_ui.as_uri()
    assert kwargs["url"].startswith("file:")
    assert kwargs["background_color"] == WindowConfig().background_color
    assert fake.started is not None
    assert fake.started["http_server"] is False


def test_open_window_exposes_bridge(built_ui: Path) -> None:
    fake = FakeWebview()
    open_window(index=built_ui, webview_module=fake)
    _, kwargs = fake.windows[0]
    assert isinstance(kwargs["js_api"], BridgeApi)


def test_open_window_uses_config(built_ui: Path) -> None:
    fake = FakeWebview()
    open_window(WindowConfig(width=1000, height=700), index=built_ui, webview_module=fake)
    _, kwargs = fake.windows[0]
    assert (kwargs["width"], kwargs["height"]) == (1000, 700)


def test_index_file_found(built_ui: Path) -> None:
    assert index_file(built_ui.parent) == built_ui


def test_index_file_missing_explains_how_to_build(tmp_path: Path) -> None:
    with pytest.raises(UiNotBuiltError, match="npm run build"):
        index_file(tmp_path)


def test_web_dir_in_source_tree() -> None:
    assert web_dir() == Path(__file__).resolve().parents[1] / "src" / "dbcheckup" / "web"


def test_web_dir_inside_pyinstaller_bundle(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert web_dir() == tmp_path / "dbcheckup" / "web"


def test_debug_window_turns_on_interaction_meter(built_ui: Path) -> None:
    """Com --debug a página abre com ?debug=1, que liga o medidor de interações."""
    fake = FakeWebview()
    open_window(index=built_ui, webview_module=fake, debug=True)
    _, kwargs = fake.windows[0]
    assert kwargs["url"] == built_ui.as_uri() + "?debug=1"
    assert fake.started is not None
    assert fake.started["debug"] is True
