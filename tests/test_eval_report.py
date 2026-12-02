"""评测报告口径的单元测试：只算数，不跑模型。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))

from report import render_markdown, summarize_rows  # noqa: E402


@pytest.fixture()
def rows():
    return [
        {"task": "be-cli-todo", "ok": True, "duration_ms": 1000, "tokens": 900},
        {"task": "be-cli-todo", "ok": False, "duration_ms": 3000, "tokens": 1100,
         "missing": ["**/*.py"], "failure": "review_rejected"},
        {"task": "fe-static-form", "ok": True, "duration_ms": 2000, "tokens": 700},
    ]


def test_summarize_rows(rows):
    s = summarize_rows(rows)
    assert s["runs"] == 3 and s["ok"] == 2
    assert s["rate"] == pytest.approx(2 / 3)
    assert s["total_tokens"] == 2700
    assert s["p50_ms"] == 2000
    by = {t["task"]: t for t in s["tasks"]}
    assert by["be-cli-todo"]["ok"] == 1 and by["be-cli-todo"]["rate"] == 0.5
    assert by["be-cli-todo"]["missing"] == ["**/*.py"]
    assert by["be-cli-todo"]["avg_ms"] == 2000
    assert by["fe-static-form"]["missing"] == []


def test_render_markdown_contains_key_numbers(rows):
    md = render_markdown(summarize_rows(rows), "评测")
    assert "评测" in md and "收敛率 67%" in md
    assert "be-cli-todo" in md and "50%" in md
    assert "未通过明细" in md


def test_empty_rows_do_not_crash():
    s = summarize_rows([])
    assert s["runs"] == 0 and s["rate"] is None and s["tasks"] == []
    assert "0 次运行" in render_markdown(s)