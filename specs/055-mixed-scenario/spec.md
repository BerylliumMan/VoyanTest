# Feature Specification: 混合场景

**Feature Branch**: `055-mixed-scenario`  
**Status**: Draft

## 目标

一个批次内同时包含 API 用例与 UI 用例时，API 子集先按并发度并行执行，
UI 子集再按原有 UI 路径（串行或 ui_workers）执行，避免 API 用例被浏览器锁串行拖慢。

## 用户故事

- US1（P2）：混合批次里 API 用例并发执行，不再等待 UI 的浏览器锁。
- US2（P2）：UI 子集继续使用原有执行路径与失败分类，状态/通知口径不变。
- US3（P2）：停止批次时，尚未开始的 UI 用例标记为失败「批次已停止」。

## 功能需求

- FR-001 识别混合批次（同时存在 api 与非 api 用例）。
- FR-002 `api_concurrency>1`、API 子集 ≥2 条且无初始化用例/数据集时，先并发执行 API 子集。
- FR-003 API 子集完成后，剩余 UI 子集进入原 UI 分支（OTA/串行/ui_workers）。
- FR-004 批次计数由各用例落库累加，最终状态仍由 `_compute_batch_status` 收敛。
- FR-005 API 阶段结束若批次已请求停止，剩余 UI 用例标 failed。
- FR-006 纯 API、纯 UI 批次行为不变。

## 非目标

- 不做 UI 与 API 真正同时起跑（v1 顺序：API 并发 → UI）。
- 不改客户端分片与 ui_workers 语义。

## 成功标准

- SC-001 混合批次日志出现「API N 条已并发完成，继续 UI M 条」。
- SC-002 混合批次最终 passed/partial 正确，API 与 UI run 均有结果。
- SC-003 纯 API/纯 UI 回归测试不变。
