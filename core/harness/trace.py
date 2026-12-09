from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class TraceRecorder:
    """步骤/工具/观察事件，落盘 JSONL，供 API 查询与前端回放。"""

    def __init__(self, run_id: str, path: str | Path):
        self.run_id = run_id
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.events: list[dict[str, Any]] = []

    def record(self, event_type: str, **payload: Any) -> dict[str, Any]:
        event = {
            "type": event_type,
            "run_id": self.run_id,
            "ts": datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds"),
            **payload,
        }
        self.events.append(event)
        try:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(event, ensure_ascii=False) + "\n")
        except OSError:
            pass
        return event

    def tail(self, limit: int = 200) -> list[dict[str, Any]]:
        return self.events[-limit:]

    def read_all(self, limit: int = 2000) -> list[dict[str, Any]]:
        if not self.path.exists():
            return self.events[-limit:]
        rows: list[dict[str, Any]] = []
        try:
            with self.path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        except OSError:
            return self.events[-limit:]
        return rows[-limit:]
