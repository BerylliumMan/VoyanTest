"""098 Agent Harness 工具风险分级。

- read：只读，不产生业务写入（Browser 操作虽改变页面，但属于执行动作，按 read 处理）
- write：产生数据写入，必须审批
- destructive：删除/停止类，必须审批且不可被 Profile 降级为 allow
"""

from __future__ import annotations

TOOL_RISKS: dict[str, str] = {
    "platform_case_create": "write",
    "platform_case_update": "write",
    "platform_case_delete": "destructive",
    "platform_execution_start": "write",
    "platform_execution_stop": "destructive",
    "platform_retry_failed": "write",
    "platform_report_to_case": "write",
    "platform_report_to_defect": "write",
    "platform_share_report": "write",
    "platform_settings_update_ai": "write",
    "platform_profile_update": "write",
    "knowledge_add": "write",
}

WRITE_TOOLS = frozenset(name for name, risk in TOOL_RISKS.items() if risk != "read")


def risk_of(name: str) -> str:
    """未声明的工具默认按 read 处理（仍需在 Profile 白名单内）。"""
    return TOOL_RISKS.get(name, "read")
