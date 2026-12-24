"""098 报告域服务门面：导出报告读取、分析、写动作与批次分享能力。

具体实现：
- 读取/分析/动作：`app.services.harness_insights`
- HTML/PDF/分享上下文：`app.services.harness_report`
"""

from __future__ import annotations

from app.services.harness_insights import (
    ANALYSIS_KIND,
    DIGEST_KIND,
    analyse_batch,
    get_page_digest,
    preview_report_to_case,
    preview_report_to_defect,
    report_detail,
    report_list,
    report_share_preview,
    report_to_case,
    report_to_defect,
    share_report,
)
from app.services.harness_report import (
    build_batch_context,
    generate_pdf,
    get_or_create_share_token,
    render_report_html,
)

__all__ = [
    "ANALYSIS_KIND",
    "DIGEST_KIND",
    "analyse_batch",
    "build_batch_context",
    "generate_pdf",
    "get_or_create_share_token",
    "get_page_digest",
    "preview_report_to_case",
    "preview_report_to_defect",
    "render_report_html",
    "report_detail",
    "report_list",
    "report_share_preview",
    "report_to_case",
    "report_to_defect",
    "share_report",
]
