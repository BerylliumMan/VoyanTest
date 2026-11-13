# Quickstart

```bash
# 单测
venv/bin/python -m pytest tests/unit -q
# 核心契约
venv/bin/python -m pytest tests/contract/test_failure_summary_api.py tests/contract/test_test_management_api.py \
  tests/contract/test_parallel_execution_api.py tests/contract/test_shard_api.py \
  tests/contract/test_self_heal_api.py tests/contract/test_record_assertions_api.py \
  tests/contract/test_visual_api.py tests/contract/test_multi_user_api.py -q
# 16 run 压测
venv/bin/python /tmp/load_api4x4.py
```

真机：
```bash
docker restart voyantest
# 2 用户同时录制
venv/bin/python /tmp/load_rec2.py 2
# 3 用户 UI 并发
venv/bin/python /tmp/load_ui.py
```
