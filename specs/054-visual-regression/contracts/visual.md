# 视觉回归 API

## POST /api/visual/cases/{case_id}/baseline
```json
{"run_id": 123}
```
→ 200 `{"baseline_id":1,"case_id":123,"image_path":"...","width":1440,"height":900}`

## GET /api/visual/cases/{case_id}/baseline
→ 200 基线信息 / 404 未建立

## GET /api/visual/runs/{run_id}
→ 200 `{"run_id":123,"visual_diff":{"ratio":0.012,"threshold":0.02,"passed":true,"baseline_id":1}}` / 404 无结果
