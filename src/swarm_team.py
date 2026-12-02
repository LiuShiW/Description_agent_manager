"""群聊协作团队：Swarm handoff 模式。

- TechLead（架构师兼任）调度：判断归属 → handoff
- 各角色按需响应，可互相 handoff
- 终止：@用户 / 已解决 / 防循环 / 最大轮次
"""
from collections import Counter

from autogen_agentchat.teams import Swarm
from autogen_agentchat.conditions import MaxMessageTermination, TextMentionTermination
from autogen_agentchat.base import TerminationCondition
from autogen_agentchat.messages import (StopMessage, HandoffMessage, TextMessage,
                                        ToolCallRequestEvent)


class LoopGuard(TerminationCondition):
    """防循环：滑动窗口内检测重复 handoff / 重复文本，另加工具调用总量上限。

    窗口很关键：评审「退回修改 → 再交评审」属于正常返工，会重复同一对 handoff。
    只统计最近 window 次交接，返工 1~2 次不触发；连续第 3 次才判为死循环。
    """

    def __init__(self, max_per_pair: int = 3, max_total: int = 16,
                 max_repeat: int = 3, max_tools_per_agent: int = 40,
                 window: int = 8, text_window: int = 6):
        self._max_per_pair = max_per_pair
        self._max_total = max_total
        self._max_repeat = max_repeat
        self._max_tools_per_agent = max_tools_per_agent
        self._window = window
        self._text_window = text_window
        self._terminated = False

    @property
    def terminated(self) -> bool:
        return self._terminated

    def _stop(self, content: str) -> StopMessage:
        self._terminated = True
        return StopMessage(content=content, source="LoopGuard")

    async def __call__(self, messages):
        handoffs = [m for m in messages if isinstance(m, HandoffMessage)]
        if len(handoffs) >= self._max_total:
            return self._stop(f"handoff 总数 {len(handoffs)} 超限（上限 {self._max_total}）")

        pairs = Counter(
            (getattr(m, "source", ""), getattr(m, "target", ""))
            for m in handoffs[-self._window:]
        )
        for (src, dst), cnt in pairs.items():
            if cnt >= self._max_per_pair:
                return self._stop(
                    f"{src}→{dst} 在最近 {self._window} 次交接内重复 {cnt} 次")

        # 工具调用按「实际调用数」计（一条请求事件可能包含多个工具调用）
        tool_calls: Counter = Counter()
        for m in messages:
            if isinstance(m, ToolCallRequestEvent):
                content = getattr(m, "content", None)
                n = len(content) if isinstance(content, (list, tuple)) else 1
                tool_calls[getattr(m, "source", "")] += n
        for src, cnt in tool_calls.items():
            if cnt >= self._max_tools_per_agent:
                return self._stop(
                    f"{src} 工具调用 {cnt} 次超限（上限 {self._max_tools_per_agent}）")

        recent_texts = [m for m in messages if isinstance(m, TextMessage)][-self._text_window:]
        texts = Counter(
            (getattr(m, "source", ""), (getattr(m, "content", "") or "")[:80])
            for m in recent_texts
        )
        for (src, _), cnt in texts.items():
            if cnt >= self._max_repeat:
                return self._stop(f"{src} 在最近 {self._text_window} 条消息内重复输出 {cnt} 次")

        return None

    async def reset(self) -> None:
        self._terminated = False


def build_swarm_team(agents):
    """构建群聊协作团队（TechLead 先发言调度，其余角色可互相 handoff）。"""
    termination = (
        TextMentionTermination("已解决")
        | TextMentionTermination("@用户")
        | TextMentionTermination("需要用户确认")
        | LoopGuard(max_per_pair=3, max_total=16, max_repeat=3,
                    max_tools_per_agent=40, window=8)
        | MaxMessageTermination(30)
    )
    return Swarm(
        [
            agents["arch"],      # TechLead：调度入口
            agents["backend"],
            agents["frontend"],
            agents["reviewer"],
            agents["qa"],
            agents["pm"],
        ],
        termination_condition=termination,
    )
