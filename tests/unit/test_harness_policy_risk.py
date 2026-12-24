"""098 工具风险分级与审批策略。"""

from __future__ import annotations

from types import SimpleNamespace

from core.agent_harness.policy import evaluate_policy
from core.agent_harness.tool_risks import TOOL_RISKS, WRITE_TOOLS, risk_of


def _profile(allow=None, approval=None):
    return SimpleNamespace(tool_allowlist=allow or [], approval_tools=approval or [])


def test_risk_map_covers_all_writes():
    expected_writes = {
        "platform_case_create", "platform_case_update", "platform_case_delete",
        "platform_execution_start", "platform_execution_stop", "platform_retry_failed",
        "platform_report_to_case", "platform_report_to_defect", "platform_share_report",
        "platform_settings_update_ai", "platform_profile_update", "knowledge_add",
    }
    assert WRITE_TOOLS == expected_writes
    assert {n for n, r in TOOL_RISKS.items() if r != "read"} == expected_writes
    assert risk_of("platform_case_delete") == "destructive"
    assert risk_of("platform_execution_stop") == "destructive"
    assert risk_of("platform_case_create") == "write"
    assert risk_of("platform_case_health") == "read"
    assert risk_of("browser_click") == "read"
    assert risk_of("unknown_tool") == "read"


def test_allowlist_outside_denies():
    profile = _profile(allow=["platform_case_health"], approval=[])
    assert evaluate_policy(profile, "platform_case_create") == "deny"
    assert evaluate_policy(profile, "platform_case_health") == "allow"
    assert evaluate_policy(profile, "platform_case_healthx") == "deny"


def test_write_requires_approval_even_not_listed_in_approval_tools():
    profile = _profile(allow=["platform_case_health", "platform_case_create"], approval=[])
    assert evaluate_policy(profile, "platform_case_health") == "allow"
    assert evaluate_policy(profile, "platform_case_create") == "approval"


def test_destructive_cannot_be_downgraded_by_approval_tools():
    profile = _profile(allow=["platform_case_delete"], approval=[])
    assert evaluate_policy(profile, "platform_case_delete") == "approval"
    # approval_tools 只能加严，不能把写工具降为 allow
    profile2 = _profile(allow=["platform_case_update"], approval=["platform_case_update"])
    assert evaluate_policy(profile2, "platform_case_update") == "approval"


def test_empty_allowlist_still_approves_writes():
    profile = _profile(allow=[], approval=[])
    assert evaluate_policy(profile, "platform_case_create") == "approval"
    assert evaluate_policy(profile, "platform_share_report") == "approval"
    assert evaluate_policy(profile, "platform_case_health") == "allow"


def test_legacy_approval_tools_still_require_approval():
    profile = _profile(allow=["platform_run_case", "platform_batch_status", "browser_click"],
                       approval=["platform_run_case", "browser_click"])
    assert evaluate_policy(profile, "platform_run_case") == "approval"
    assert evaluate_policy(profile, "browser_click") == "approval"
    assert evaluate_policy(profile, "platform_batch_status") == "allow"
