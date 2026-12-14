"""092 Agent Harness 工具策略。

P0 规则：
- 工具不在 Profile 白名单 → deny
- Profile.approval_tools 命中 → approval
- 其余 → allow
"""

from __future__ import annotations


def evaluate_policy(profile, tool_name: str) -> str:
    allowlist = list(getattr(profile, "tool_allowlist", None) or [])
    approval = set(getattr(profile, "approval_tools", None) or [])
    if allowlist and tool_name not in allowlist:
        return "deny"
    if tool_name in approval:
        return "approval"
    return "allow"


def is_allowed(profile, tool_name: str) -> bool:
    return evaluate_policy(profile, tool_name) != "deny"
