"""The agent loop: the planner (Claude or the offline rules) decides, the tools act, the timeline records."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol

from .timeline import Timeline
from .tools import run_tool

MAX_STEPS = 14


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class Decision:
    thought: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    final_text: str | None = None


@dataclass
class Step:
    kind: str  # "thought" | "tool" | "reply"
    text: str = ""
    name: str = ""
    input: dict | None = None
    output: dict | None = None
    ok: bool = True


@dataclass
class Run:
    request: str
    steps: list[Step]
    reply: str
    timeline: Timeline


class Planner(Protocol):
    name: str

    def begin(self, request: str, tl: Timeline) -> None: ...

    def decide(self, results: list[tuple[ToolCall, dict, bool]]) -> Decision: ...


def as_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def run_agent(request: str, tl: Timeline, planner: Planner, max_steps: int = MAX_STEPS) -> Run:
    steps: list[Step] = []
    planner.begin(request, tl)
    results: list[tuple[ToolCall, dict, bool]] = []
    reply = ""
    for _ in range(max_steps):
        d = planner.decide(results)
        if d.thought:
            steps.append(Step("thought", text=d.thought))
        if not d.calls:
            reply = d.final_text or "I couldn't finish that edit. Nothing else was changed."
            break
        results = []
        for call in d.calls:
            output, ok = run_tool(tl, call.name, call.input)
            steps.append(Step("tool", name=call.name, input=call.input, output=output, ok=ok))
            results.append((call, output, ok))
    else:
        reply = f"I stopped after {max_steps} steps. The edits so far are kept; undo reverses them one by one."
    steps.append(Step("reply", text=reply))
    return Run(request, steps, reply, tl)
