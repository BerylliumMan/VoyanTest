# 079 任务

- [x] T001 唯一性探测 JS 与 `count_selector`
- [x] T002 配置开关 `strict_element_action`
- [x] T003 ToolRegistry 预检接入
- [x] T004 单测 6 条
- [x] T005 全量回归（2295 passed）
- [x] T006 镜像 079 部署（health 200）
- [x] T007 提交合并推送

## P1 录制端语义 locator（同一 079 补完）

- [x] T008 codegen IIFE 注入录制页，仅在候选唯一时写入 `pw_locator`（重复元素记 None + candidates）
- [x] T009 `RecordedEvent`/API/规则转换/LLM attach/`replay_resolve` 全链路透传 `playwright_locator`
- [x] T010 严格模式模板 fallback 不再补 `.first/.last`；`coerce_structured_step` 与 save-as-case 保留 locator；schema 去重
- [x] T011 单测：record semantic + strict fallback + coerce
- [x] T012 容器内实测 compiled 脚本：唯一元素 PASS；重复按钮 strict mode violation（2 elements）
- [x] T013 真实批次：click-only 用例 batch 812 passed；含 fill 的 801 批次 813 仍因 OTA 执行路径失败（已知限制，见答复）
- [x] T014 全量单测/契约、镜像 079、提交合并 push
- [x] T015 多匹配时 AI/启发式消歧（ToolRegistry `disambiguate_selector`，临时打标）
- [x] T016 录制端对重复元素记录显式 `.nth(k)` 语义 locator（选中实际点击元素）
