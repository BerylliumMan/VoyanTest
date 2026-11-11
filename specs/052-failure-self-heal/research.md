# Research: 失败自愈闭环

- R1 复用 049 分类，不新增枚举；locator 是唯一可自动修复类别（有学习定位器可清）。
- R2 清理动作必须可逆且最小：只清 `learned_locator`/`healed_selector`，不改步骤描述与断言。
- R3 重试复用 `create_rerun_batch(kinds=['locator'])`，继承父批次 source/source_id/environment。
- R4 防链式：`parent_batch_id` 非空 / `auto_retry` 为真均不再自愈；单批次最多创建 1 个自愈批次。
- R5 失败步骤匹配：报告 step 的 `step_order` 优先；缺失时按 `description` 匹配；只清 failed 步骤。
- R6 手动触发与自动共用服务；手动接口校验项目权限，run 不存在或无权返回 404。
- R7 建议为规则模板（不调用 LLM），保证离线可用与稳定；后续可接 AI 建议。
- R8 自愈失败只记录 warning，不影响通知与批次状态。
