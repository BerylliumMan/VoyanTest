# 064 快速开始

1. 进入「测试资产 → UI 页面」。
2. 选择项目 47，填写前端仓库地址/分支/凭据（或 SSH key），保存。
3. 点「扫描路由」，确认页面清单出现（React/Vue）。
4. 选择环境和页面，点「采集页面」，等待控件/截图。
5. 勾选页面 →「生成 UI 用例」→ 预览 → 勾选 →「导入」。
6. 到「测试用例」确认 `case_kind=ui`，到「执行报告」运行。

## 本地验证

```bash
pytest tests/unit/test_route_scanner.py -q
pytest tests/unit/test_ui_case_gen.py -q
pytest tests/contract/test_ui_pages_api.py -q
cd frontend && npx tsc --noEmit && npm run build
```

## 限制

- 仅静态路由；`:id` 标记 dynamic 不采集。
- 一次最多 30 页，总 3 分钟。
- 生成依赖生成 Agent 配置；LLM 不可用时 502。
