"""pytest 公共夹具：把 workspace 指到临时目录，避免测试污染真实项目。"""
import pytest

from src.tools import code_exec


@pytest.fixture
def ws(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setattr(code_exec, "current_workspace", lambda: root)
    return root