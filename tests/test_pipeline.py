"""流水线纯逻辑测试：结论判定、项目类型、事件消费与中断。"""
import asyncio
import threading
from pathlib import Path

import pytest
from autogen_agentchat.messages import TextMessage

from src import pipeline as pl

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("text,expected", [
    ("评审结论：通过", True),
    ("LGTM，可以合并", True),
    ("需要修改：接口缺少错误处理", False),
    ("不通过，请重做", False),
    ("Changes requested: fix null check", False),
    ("", None),
    # 真实回归（2026-12-02 评测跑出来的缺陷）：正文回述上轮问题 + 出现
    # test_glued_columns_would_fail 这类标识符，结论行却是「通过」，曾被误判为不通过
    ("# 终审意见\n\n| 用例 | test_glued_columns_would_fail |\n\n"
     "- 上轮 M1 不通过，现已修复\n\n**终审结论：通过（准予进入 QA 测试）**", True),
    ("## 三、评审结论\n- 终审结论：通过。代码冻结有效，无漂移。", True),
    ("评审结论：需要修改\n\nM1 契约偏离，需回退修正。", False),
    ("结论：Changes requested，请先补错误处理", False),
])
def test_review_verdict(text, expected):
    assert pl._verdict(text) is expected


@pytest.mark.parametrize("text,expected", [
    ("0 个失败，全部通过", True),
    ("共 12 个用例，全部通过", True),
    ("发现 3 个缺陷，未通过", False),
    ("测试失败：登录接口 500", False),
    # 回归：正文有 failed 字样的用例名，结论行是「全部通过」
    ("用例 test_login_failed_should_raise 已修复。\n\nQA 结论：全部通过，0 个阻塞", True),
    ("", None),
])
def test_qa_verdict(text, expected):
    assert pl._qa_verdict(text) is expected


@pytest.mark.parametrize("name,expected", [
    ("reviewer_seq85_20261202.txt", False),   # 首轮：评审结论：需要修改（不通过）
    ("reviewer_seq121_20261202.txt", True),   # 复审：上一轮问题已修复，结论通过
    # 终审：正文里既有「上轮不通过」的回述，也有 test_glued_columns_would_fail
    # 这样的标识符；旧实现按全文子串匹配到 "fail" 判成不通过，导致整轮 review_rejected
    ("reviewer_seq139_20261202.txt", True),
])
def test_verdict_on_real_reviewer_text(name, expected):
    """用 2026-12-02 评测real run 里真实产出的评审文本做回归。"""
    assert pl._verdict((FIXTURES / name).read_text(encoding="utf-8")) is expected


def test_detect_project_type_prefers_declaration():
    arch = '```json\n{"project_type": "backend"}\n```'
    assert pl._detect_project_type(arch, "", "") == ("backend", "declared")
    assert pl._detect_project_type("项目类型：前后端", "", "") == ("fullstack", "declared")


def test_detect_project_type_heuristic():
    assert pl._detect_project_type("", "", "只要命令行工具") == ("backend", "heuristic")
    assert pl._detect_project_type("", "单文件HTML 即可", "") == ("frontend", "heuristic")
    assert pl._detect_project_type("", "", "做一个后台管理") == ("fullstack", "heuristic")


class _FakeStream:
    def __init__(self, items):
        self._items = list(items)
        self.closed = False

    async def __aiter__(self):
        for item in self._items:
            yield item

    async def aclose(self):
        self.closed = True


def test_consume_emits_text_events():
    stream = _FakeStream([TextMessage(content="hi", source="pm")])
    events = []
    asyncio.run(pl._consume(stream, lambda *a: events.append(a)))
    assert events == [("text", "pm", "hi")]


def test_consume_closes_stream_when_stopped():
    stop = threading.Event()
    stop.set()
    stream = _FakeStream([TextMessage(content="hi", source="pm")])
    events = []
    asyncio.run(pl._consume(stream, lambda *a: events.append(a), stop))
    assert stream.closed is True
    assert events == []