# 078 严格唯一元素定位

## 问题
当前固化脚本对 locator 自动追加 `.first`，多匹配时静默操作第一个元素；录制/合成环节不校验唯一性，导致“点错元素但用例通过”或报“元素定位失败”却无诊断。

## 用户故事
- US1：执行 UI 步骤时，若 locator 匹配 0 个或多个元素，必须失败并给出中文诊断，不得静默操作第一个。
- US2：合成固化脚本时优先 role/name/testid/label 等语义 locator，不主动添加 `.first`。
- US3：已有带 `.first` 的旧脚本在开关开启后自动失效并重新合成。

## 功能需求
- FR-001 新配置 `strict_locator_enabled`，默认 True。
- FR-002 `core/script_templates._emit_locator_action` 在严格模式下不追加 `.first`/`.nth`。
- FR-003 `core/script_synthesize` 提示词与后处理在严格模式下禁止 `.first` 兜底（明确需要时除外）。
- FR-004 固化脚本缓存指纹加入合成版本，旧脚本自动失效重编译。
- FR-005 客户端执行固化脚本遇 Playwright strict mode violation 时，返回中文诊断（匹配数量/建议角色+名称）。
- FR-006 关闭开关时保持旧行为（`.first` 兜底）。

## 验收
- 单测覆盖严格/兼容两种模式、缓存指纹变化、strict 错误诊断。
- 现有 UI 用例（case 782）执行通过；构造多匹配 locator 时执行失败且报告含“定位不唯一”。
