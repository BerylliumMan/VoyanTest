# 083 Plan

## 模块
- core/harness/context.py：RunContext + 序列化。
- core/harness/graph.py：HarnessNode/StepGraph/compile_case_steps/检查点读写。
- core/harness/tools.py：ToolSpec/ToolResult/ToolInvoker（Playwright page 级执行）+ 元素定位。
- core/harness/trace.py：TraceRecorder（JSONL + 内存）。
- core/harness/runner.py：HarnessRunner（状态机、策略、检查点、截图、resume）。
- core/harness/store.py：运行实例注册表（asyncio task、状态、trace）。
- app/routers/harness_router.py：REST + 权限 + 后台任务。
- app/config.py：harness_enabled/harness_max_steps/harness_timeout_s/harness_artifact_dir。
- tests/unit/test_harness_core.py、tests/contract/test_harness_api.py。

## 关键决策
D1 v1 使用 async_playwright 本地浏览器（与调试器一致），不依赖 MCP；后续工具层可加 api/db/plugin。
D2 元素解析顺序：locator_chain（唯一）→playwright_locator→selector→target_name 文本；链无唯一则失败并给候选信息。
D3 checkpoint 每步原子写 JSON；resume 重建浏览器并重放 goto 节点，再执行 cursor 之后节点。
D4 运行实例放进程内注册表（与调试器一致），重启后靠 checkpoint 文件 resume。
D5 任务完成后写 `data/harness/{run_id}/summary.json`，trace.jsonl 同目录。
