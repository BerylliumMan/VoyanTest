# Data Model: 057

## projects
- `visual_diff_threshold FLOAT NULL`：0.0001–1；NULL=全局默认。

## test_runs.visual_diff（JSON，既有）
新增键：
- `diff_image_path`: string|null — 相对仓库根路径，如 `reports/agent_x/screenshots/visual_diff.png`
- `threshold_source`: "project"|"global"
- `reason`: "size_mismatch"|null

## visual_baselines（既有，054）
不变；列表查询 join test_cases 返回 case_name。

## DDL（app/main.py 幂等）
```sql
ALTER TABLE projects ADD COLUMN IF NOT EXISTS visual_diff_threshold DOUBLE PRECISION;
```
