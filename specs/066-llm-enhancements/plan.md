# 066 实施计划

## 结构
- `app/services/llm_json.py`：统一 JSON 调用（call_model + 解析 + 一次修复重试 + 超时）。
- `app/services/ui_impact.py`：`suggest_pages_llm`、preview/run 扩展。
- `app/services/failure_diagnosis.py`：`diagnose_run`，只读。
- `core/cdp_converter.py`：`convert_events_to_steps_meta(prefer_llm)`，`_validated_llm_steps`。
- `app/services/assertion_suggest.py`：快照 + 事件 → 断言候选。
- 路由：ui_page_router、report_router、recordings/__init__。
- 前端：ui_pages 变更选跑增加 LLM 建议；reports run AI 诊断；recordings 断言 Modal AI 建议。

## 配置
`llm_enhance_enabled=True`、`llm_enhance_timeout_s=60`、`impact_llm_min_confidence=0.6`、`impact_llm_max_pages=10`、`record_convert_llm_first=True`、`assertion_suggest_max=5`。

## 阶段
1. 通用 LLM JSON + 单测。
2. US1 + 前端。
3. US2 + 前端。
4. US3。
5. US4 + 前端。
6. 回归、真机、镜像、合并。
