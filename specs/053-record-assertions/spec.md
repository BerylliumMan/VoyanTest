# Feature Specification: 录制即断言

**Feature Branch**: `053-record-assertions`  
**Created**: 2026-11-11  
**Status**: Draft

## 目标

录制过程中直接添加断言（文本包含 / 元素可见），断言作为录制事件参与转换，
生成的用例包含可执行的断言步骤，避免"录制完再手工补断言"。

## 用户故事

- US1（P1）：录制中点击「添加断言」，填写期望值与可选选择器，断言进入事件流。
- US2（P1）：转换录制时，断言事件生成 `assert_text` / `assert_visible` 步骤，不再丢失。
- US3（P2）：保存为用例后，断言步骤可直接执行并在报告中体现。

## 功能需求

- FR-001 录制页在录制中显示「添加断言」入口。
- FR-002 新增 `POST /api/recordings/{session_id}/assertions`，请求 `assertion_type`(text|visible)、`expected`、`selector?`、`description?`。
- FR-003 断言写入 CDP 会话事件缓冲，`event_type="assertion"`，`tag=assertion_type`，`value=expected`。
- FR-004 仅会话所有者、且录制状态为 recording 时可追加；否则 404/409。
- FR-005 转换提示词必须把断言事件转为断言步骤，不得静默丢弃。
- FR-006 text → `assert_text`，visible → `assert_visible`；`value` 为期望值，`expected_result` 为「断言通过」。
- FR-007 空期望值、超过 200 字、非法类型返回 400。
- FR-008 历史录制回放/再次转换时断言事件仍参与转换。

## 非目标

- 不做截图对比/视觉断言（054）。
- 不做复杂断言表达式或脚本断言（接口测试已有脚本能力）。

## 成功标准

- SC-001 录制中追加 1 条断言，转换结果含 1 条断言步骤。
- SC-002 断言步骤保存为用例后可执行，报告包含步骤结果。
- SC-003 非录制状态/非本人会话不能追加断言。
