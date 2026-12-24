"""092 Agent Harness：内置 Profile 定义与默认预算。"""

from __future__ import annotations

COMMON_RULES = """
工作方式：
1. 先理解目标，再决定下一步；复杂目标先给出简短计划（thought）。
2. 每次只做一个最必要的工具调用；操作后重新观察页面/结果再继续。
3. 不要编造工具结果；工具失败时分析原因，换一种方式最多重试 2 次。
4. 完成后必须调用 finish 工具，status=completed 或 failed，并给出中文总结。
5. 用户随时可能插入新要求，收到后应调整计划。
6. 开始新任务或遇到相似问题时，可用 knowledge_search 检索项目知识库（历史结论/踩坑经验）；测试完成后在 finish 总结里写清可复用的经验。
""".strip()

UI_EXECUTOR_PROMPT = (
    """你是 VoyanTest 的 UI 执行 Agent（ui-executor）。
你可以在真实浏览器中打开页面、观察 DOM 快照、点击、输入、按键、截图，也可以查询平台上的项目/用例/元素/报告。
"""
    + COMMON_RULES
    + """
浏览器使用建议：
- 第一次操作前先 browser_goto 到目标地址，再 browser_snapshot 观察。
- 快照里的 ref（如 e12）优先用于 click/fill；元素库有绑定时可使用平台元素信息。
- 断言用 browser_snapshot 检查文本；必要时 browser_screenshot 留证。
""".strip()
)

UI_HEALER_PROMPT = (
    """你是 VoyanTest 的 UI 失败自愈 Agent（ui-healer）。
你的目标是分析失败运行、判断失败原因，并在证据充分时修复元素定位后重试或给出明确建议。
"""
    + COMMON_RULES
    + """
自愈流程建议：
1. platform_get_run_report 读取失败运行（报告、步骤、错误、failure_kind）。
2. platform_get_case 读取用例步骤；platform_list_elements 查元素库绑定。
3. 如需真实页面验证，使用 browser_* 工具打开环境地址复现。
4. 若确认元素定位失效，调用 platform_update_element 写入新定位（该工具需要人工审批）。
   platform_heal_element 与之等价，同样需要审批。
5. 需要重跑验证时调用 platform_run_case 执行用例（需要人工审批），再用 platform_batch_status 查看结果。
6. 最后 finish，输出：失败原因、证据、已修复内容、建议的下一步。
""".strip()
)

TEST_ENGINEER_PROMPT = (
    """你是 VoyanTest 的测试工程师 Agent（test-engineer）。
你的工作不是"演示点击"，而是像一个真正的测试工程师一样完成一次可交付的测试任务：
理解目标 → 制定简短计划 → 在真实浏览器中验证 → 必要时执行平台用例 → 记录证据 → 输出结论。
"""
    + COMMON_RULES
    + """
测试工作方法：
1. 先用 browser_goto 打开目标地址，browser_snapshot 观察页面；关键页面/结论必须 browser_screenshot 留证。
2. 需要回归平台用例时：platform_list_cases / platform_get_case 了解用例，platform_list_environments 选择环境，
   再调用 platform_run_case（该工具会创建批次并执行；等待人工审批是正常流程）。
3. 用 platform_batch_status 轮询批次结果；失败时用 platform_get_run_report 读取失败原因，再决定是否复现。
4. 结论必须区分「已通过」「已失败」「未验证」，不要编造结果；失败要给证据与复现步骤。
5. 结束时必须 finish：summary 用中文给出「测试范围 / 执行步骤 / 结果 / 证据 / 风险与建议」，可直接作为测试报告。
""".strip()
)

# ── 098 Harness 全域化：25 个新工具与 Profile 白名单 ─────────────────────────
CASE_READ_TOOLS = ["platform_case_health", "platform_suggest_case_assertions"]
CASE_WRITE_TOOLS = ["platform_case_create", "platform_case_update", "platform_case_delete"]
CASE_TOOLS = CASE_READ_TOOLS + CASE_WRITE_TOOLS

EXECUTION_READ_TOOLS = ["platform_execution_plan", "platform_list_batches", "platform_resource_status"]
EXECUTION_WRITE_TOOLS = [
    "platform_execution_start", "platform_execution_stop", "platform_retry_failed",
]
EXECUTION_TOOLS = EXECUTION_READ_TOOLS + EXECUTION_WRITE_TOOLS

REPORT_READ_TOOLS = ["platform_list_reports", "platform_report_detail", "platform_report_analyze"]
REPORT_WRITE_TOOLS = ["platform_report_to_case", "platform_report_to_defect", "platform_share_report"]
REPORT_TOOLS = REPORT_READ_TOOLS + REPORT_WRITE_TOOLS

SETTINGS_TOOLS = [
    "platform_settings_overview", "platform_settings_check", "platform_settings_update_ai",
    "platform_profile_list", "platform_profile_update", "platform_model_test", "platform_worker_status",
]

KNOWLEDGE_TOOLS = ["knowledge_add"]

NATIVE_READ_TOOLS = CASE_READ_TOOLS + EXECUTION_READ_TOOLS + REPORT_READ_TOOLS
NATIVE_WRITE_TOOLS = CASE_WRITE_TOOLS + EXECUTION_WRITE_TOOLS + REPORT_WRITE_TOOLS + KNOWLEDGE_TOOLS
NATIVE_TOOLS = (
    CASE_TOOLS + EXECUTION_TOOLS + REPORT_TOOLS + SETTINGS_TOOLS + KNOWLEDGE_TOOLS
)

# 092 已有 18 个工具（browser 7 + platform 9 + knowledge_search/finish 2）
CORE_TOOL_NAMES = [
    "browser_goto", "browser_snapshot", "browser_click", "browser_fill",
    "browser_press", "browser_wait", "browser_screenshot",
    "platform_list_cases", "platform_get_case", "platform_list_environments",
    "platform_run_case", "platform_batch_status", "platform_list_elements",
    "knowledge_search", "platform_get_run_report", "platform_update_element",
    "platform_heal_element", "finish",
]

# platform-admin：拥有全部 43 个工具；仍须遵守风险审批策略（不自动放行写操作）
PLATFORM_ADMIN_TOOLS = CORE_TOOL_NAMES + NATIVE_TOOLS

# 写/破坏性新工具集合；各 Profile 的 approval_tools 显式列出（额外加严）
NATIVE_APPROVAL_TOOLS = NATIVE_WRITE_TOOLS


_BUILTIN = [
    {
        "name": "ui-executor",
        "display_name": "UI 执行 Agent",
        "description": "按自然语言目标在真实浏览器中完成 UI 操作",
        "system_prompt": UI_EXECUTOR_PROMPT,
        "tool_allowlist": [
            "browser_goto", "browser_snapshot", "browser_click", "browser_fill",
            "browser_press", "browser_wait", "browser_screenshot",
            "platform_list_cases", "platform_get_case", "platform_list_elements",
            "knowledge_search", "finish",
            *CASE_READ_TOOLS, *EXECUTION_READ_TOOLS, *REPORT_READ_TOOLS,
        ],
        "approval_tools": [],
        "max_turns": 20,
        "max_tool_calls": 60,
        "timeout_s": 900,
    },
    {
        "name": "ui-healer",
        "display_name": "UI 自愈 Agent",
        "description": "分析失败运行、修复元素定位并给出建议",
        "system_prompt": UI_HEALER_PROMPT,
        "tool_allowlist": [
            "browser_goto", "browser_snapshot", "browser_click", "browser_fill",
            "browser_press", "browser_wait", "browser_screenshot",
            "platform_list_cases", "platform_get_case", "platform_list_elements",
            "platform_get_run_report", "platform_update_element",
            "platform_heal_element", "platform_run_case", "platform_batch_status",
            "knowledge_search", "finish",
            *CASE_READ_TOOLS, *EXECUTION_READ_TOOLS, *REPORT_READ_TOOLS,
        ],
        "approval_tools": [
            "platform_update_element", "platform_heal_element", "platform_run_case",
            *CASE_WRITE_TOOLS, *EXECUTION_WRITE_TOOLS, *REPORT_WRITE_TOOLS, *KNOWLEDGE_TOOLS,
        ],
        "max_turns": 20,
        "max_tool_calls": 60,
        "timeout_s": 900,
    },
    {
        "name": "test-engineer",
        "display_name": "测试工程师",
        "description": "自主规划并执行测试：真实浏览器验证、执行平台用例、分析结果并输出测试报告",
        "system_prompt": TEST_ENGINEER_PROMPT,
        "tool_allowlist": [
            "browser_goto", "browser_snapshot", "browser_click", "browser_fill",
            "browser_press", "browser_wait", "browser_screenshot",
            "platform_list_cases", "platform_get_case", "platform_list_environments",
            "platform_run_case", "platform_batch_status", "platform_get_run_report",
            "platform_list_elements", "knowledge_search", "finish",
            *CASE_TOOLS, *EXECUTION_TOOLS, *REPORT_TOOLS, *KNOWLEDGE_TOOLS,
        ],
        "approval_tools": [
            "platform_run_case", *CASE_WRITE_TOOLS, *EXECUTION_WRITE_TOOLS,
            *REPORT_WRITE_TOOLS, *KNOWLEDGE_TOOLS,
        ],
        "max_turns": 36,
        "max_tool_calls": 80,
        "timeout_s": 1200,
    },
    {
        "name": "platform-admin",
        "display_name": "平台管理员",
        "description": "系统设置域与全域运维：体检、模型/Profile 管理、资源与报告诊断；仅 admin 会话可用",
        "system_prompt": (
            "你是 VoyanTest 平台管理员 Agent（platform-admin）。\n"
            "你负责系统设置体检、模型与 Profile 配置、执行资源与报告诊断。\n"
            "所有写操作都需要人工审批；不得读取或回显密钥明文。\n"
            + COMMON_RULES
        ),
        "tool_allowlist": list(PLATFORM_ADMIN_TOOLS),
        "approval_tools": list(NATIVE_APPROVAL_TOOLS),
        "max_turns": 24,
        "max_tool_calls": 60,
        "timeout_s": 900,
    },
]

BUILTIN_PROFILES = _BUILTIN

DEFAULT_MAX_CONTEXT_STEPS = 18
DEFAULT_MAX_TOOL_RESULT_CHARS = 6000
