# 066 LLM 增强第一批

## 目标
用公司自部署模型增强四个已有能力，全部保留确定性回退，模型异常不影响主流程。

## 用户故事
- US1 变更选跑兜底：路径匹配未命中的文件，由 LLM 结合页面清单给出候选页面/置信度/理由；默认不自动执行，用户确认后纳入。
- US2 失败诊断：对失败 run 生成结构化诊断（类别/根因/建议/置信度），只读，不自动改用例。
- US3 录制转换：录制事件优先由 LLM 合并为业务步骤，规则校验 selector/goto，失败回退规则路径。
- US4 断言建议：录制中根据当前页面快照和事件给出断言候选，用户选择后走既有断言接口。

## 功能需求
- FR-001 LLM 调用统一 JSON 解析、超时、重试、失败降级。
- FR-002 所有增强点有独立开关，默认开启；关闭后行为与 065 一致。
- FR-003 变更选跑预览返回 deterministic 与 llm 两组结果；run 支持 include_llm，低于阈值不纳入。
- FR-004 失败诊断返回 category/summary/root_cause/suggestions/confidence/needs_human，失败时回退 failure_kind。
- FR-005 录制转换必须包含 goto，selector 必须来自录制事件；不合格回退规则。
- FR-006 断言建议最多 5 条，必须包含 assertion_type/expected/selector?/reason/confidence。
- FR-007 不新增外部依赖；沿用 call_model/Agent 配置。
- FR-008 所有 LLM 输入截断，避免超长 prompt。

## 验收
- 单测覆盖 JSON 失败回退、置信度过滤、selector 校验、诊断回退。
- 真机：变更选跑命中共享文件候选、失败 run 诊断、录制转换 engine=llm、断言建议可写入。
- 全量单测与核心契约通过，镜像 066，合并 master。
