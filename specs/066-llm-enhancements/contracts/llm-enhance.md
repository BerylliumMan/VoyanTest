# 066 契约

## 变更选跑
POST /api/ui-pages/impact/preview
{project_id, changed_files[], use_llm?:bool=true}
→ {pages, cases, case_ids, unmatched, llm:{used,pages:[{page_id,route,name,confidence,reason}],case_ids,warnings}}

POST /api/ui-pages/impact/run
{project_id, changed_files[], environment_id?, include_llm?:bool=false, llm_min_confidence?:float}
→ {batch_id, case_ids, pages, unmatched, llm_used}

## 失败诊断
GET /api/reports/runs/{run_id}/diagnosis
→ {run_id, failure_kind, category, summary, root_cause, suggestions[], confidence, needs_human, source:"llm"|"rules"}
错误：404 无权/不存在；502 仅当 LLM 不可用且无回退（实际始终回退）。

## 录制转换
POST /api/recordings/{session_id}/convert
→ 原有字段 + conversion_engine:"llm"|"rules"、warnings[]

## 断言建议
POST /api/recordings/{session_id}/assertions/suggest
{max?:int=5}
→ {suggestions:[{assertion_type:"text"|"visible", expected, selector?, reason, confidence}], engine, warnings}
错误：404 会话；409 非录制中；503 浏览器不可用/LLM 不可用。
