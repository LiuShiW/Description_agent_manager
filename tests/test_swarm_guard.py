"""群聊防循环测试：正常返工不能被误杀，死循环必须在第 3 次重复时停。"""
import asyncio

from autogen_agentchat.messages import HandoffMessage, TextMessage

from src.swarm_team import LoopGuard


def _handoff(src, dst):
    return HandoffMessage(content="", source=src, target=dst)


def _run(guard, messages):
    return asyncio.run(guard(list(messages)))


def test_two_rounds_of_rework_survive():
    # 评审退回 → 开发改 → 再交评审，只重复 2 次，属于正常返工
    msgs = [
        _handoff("arch", "backend"),
        _handoff("backend", "reviewer"),
        _handoff("reviewer", "backend"),
        _handoff("backend", "reviewer"),
    ]
    assert _run(LoopGuard(), msgs) is None


def test_third_repeat_stops():
    msgs = [
        _handoff("backend", "reviewer"),
        _handoff("reviewer", "backend"),
        _handoff("backend", "reviewer"),
        _handoff("reviewer", "backend"),
        _handoff("backend", "reviewer"),
    ]
    stop = _run(LoopGuard(), msgs)
    assert stop is not None and "backend→reviewer" in stop.content


def test_total_handoff_budget():
    msgs = [_handoff("a", "b") for _ in range(17)]
    stop = _run(LoopGuard(), msgs)
    assert stop is not None and "总数" in stop.content


def test_repeated_text_stops():
    msgs = [TextMessage(content="我这边没有更多信息了", source="pm") for _ in range(3)]
    stop = _run(LoopGuard(), msgs)
    assert stop is not None and "重复输出" in stop.content