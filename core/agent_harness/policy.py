"""098 Agent Harness 工具策略（风险分级版）。

规则：
- 工具不在 Profile 白名单 → deny
- Profile.approval_tools 命中 → approval
- 风险级别非 read（write/destructive）→ approval（不可被 Profile 降级）
- 其余 → allow
"""

from __future__ import annotations

from core.agent_harness.tool_risks import risk_of


def evaluate_policy(profile, tool_name: str) -> str:
    if isinstance(profile, dict):
        allowlist = list(profile.get("tool_allowlist") or [])
        approval = set(profile.get("approval_tools") or [])
    else:
        allowlist = list(getattr(profile, "tool_allowlist", None) or [])
        approval = set(getattr(profile, "approval_tools", None) or [])
    if allowlist and tool_name not in allowlist:
        return "deny"
    if tool_name in approval or risk_of(tool_name) != "read":
        return "approval"
    return "allow"


def is_allowed(profile, tool_name: str) -> bool:
    return evaluate_policy(profile, tool_name) != "deny"
