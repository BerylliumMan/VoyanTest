from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


@dataclass
class RunContext:
    """一次 harness 执行的上下文。"""

    run_id: str
    case_id: int
    case_name: str
    project_id: int
    user_id: int
    environment_id: Optional[int] = None
    base_url: str = ""
    browser: str = "chromium"
    headless: bool = True
    cookies: list[dict[str, Any]] = field(default_factory=list)
    variables: dict[str, Any] = field(default_factory=dict)
    max_steps: int = 50
    timeout_s: int = 300
    status: str = "PENDING"
    error: str | None = None
    artifacts_dir: str = ""
    cursor: int = 0
    steps_total: int = 0
    steps_done: int = 0
    created_at: str = field(default_factory=_now)
    started_at: str | None = None
    finished_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id, "case_id": self.case_id, "case_name": self.case_name,
            "project_id": self.project_id, "user_id": self.user_id,
            "environment_id": self.environment_id, "base_url": self.base_url,
            "browser": self.browser, "headless": self.headless, "cookies": self.cookies,
            "variables": self.variables, "max_steps": self.max_steps,
            "timeout_s": self.timeout_s, "status": self.status, "error": self.error,
            "artifacts_dir": self.artifacts_dir, "cursor": self.cursor,
            "steps_total": self.steps_total, "steps_done": self.steps_done,
            "created_at": self.created_at, "started_at": self.started_at,
            "finished_at": self.finished_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RunContext":
        allowed = cls.__dataclass_fields__.keys()
        return cls(**{k: v for k, v in data.items() if k in allowed})


def new_run_id() -> str:
    return uuid.uuid4().hex
