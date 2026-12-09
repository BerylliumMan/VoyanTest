from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Optional

from core.harness.context import RunContext
from core.harness.graph import StepGraph


@dataclass
class HarnessRunState:
    context: RunContext
    graph: StepGraph
    task: Optional[asyncio.Task] = None
    runner: Any = None
    error: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)


_RUNS: dict[str, HarnessRunState] = {}


def add_run(state: HarnessRunState) -> HarnessRunState:
    _RUNS[state.context.run_id] = state
    return state


def get_run(run_id: str) -> Optional[HarnessRunState]:
    return _RUNS.get(run_id)


def remove_run(run_id: str) -> None:
    _RUNS.pop(run_id, None)


def list_runs(project_id: int | None = None) -> list[HarnessRunState]:
    rows = list(_RUNS.values())
    if project_id is not None:
        rows = [r for r in rows if r.context.project_id == project_id]
    return sorted(rows, key=lambda r: r.context.created_at, reverse=True)


def update_status(state: HarnessRunState, status: str, error: str | None = None) -> None:
    state.context.status = status
    if error:
        state.error = error
