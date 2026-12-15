from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    # Database
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:15435/uitest"

    # Application
    app_host: str = "0.0.0.0"
    app_port: int = 8002

    # Playwright defaults
    browser_type: str = "chromium"
    headless: bool = True

    # 接口测试增强（031）：测试文件上限与脚本沙箱超时（宪法：Settings 为配置唯一来源）
    api_test_file_max_mb: int = 50
    api_test_file_dir: str = "data/api_test_files"  # 卷持久化目录（部署挂载 /app/data）
    api_script_timeout_ms: int = 2000
    # 051：纯 API 批次内并发度（1–32；UI 批次不受影响）
    batch_api_concurrency: int = 4
    # 051：服务端 UI 批次 worker 数（1–4；>1 时并行跑独立浏览器）
    ui_workers: int = 1
    # 编译先行（Phase A）：客户端链路在没有可用固化脚本时，先"编译一段脚本"直跑，
    # 失败自动回落 OTA。可用环境变量 COMPILE_FIRST_ENABLED=false 关闭。
    compile_first_enabled: bool = True
    # 宏动作单元（Phase B）：允许决策一次携带多个机械子动作（逐步入账、失败原地停止）。
    action_unit_enabled: bool = True
    action_unit_max: int = 6
    # 确定性自动成组：剩余连续机械步骤且目标在当前候选里时，自动组成 unit 执行（不依赖模型）
    action_unit_auto: bool = True
    # 宏动作单元失败后允许 DOM 探针回退（确定性定位，不消耗模型轮次）
    action_unit_probe: bool = True
    # 032 执行证据与可靠性增强：
    # - 运行收尾采集 console error（含未捕获异常）写入报告
    exec_console_evidence: bool = True
    exec_console_max_entries: int = 20
    # - 失败截图优先元素级（不支持时自动回退整页）
    exec_element_screenshot: bool = True
    # - 目标未找到时执行含隐藏元素诊断（区分「存在但不可见」/「不在 DOM」）
    exec_hidden_probe: bool = True
    # - browser_find 能力探测与使用（不可用时自动降级快照路径）
    exec_find_probe: bool = True
    # 033 接口测试成熟度增强：
    # - 发送前体检 Inspections（关闭=入口隐藏，/inspect 端点返回 disabled）
    api_inspections_enabled: bool = True
    # - OAuth2 令牌缓存提前过期缓冲（秒）
    api_oauth_token_buffer_s: int = 60
    # - 批量执行用例间间隔上限（毫秒）
    api_batch_delay_max_ms: int = 60000
    # - 允许 post_script cookie 读写函数（关闭=函数未注入）
    api_post_script_cookies: bool = True
    # 034 智能体对话工作台：
    # - 总开关（关闭=对话端点 403 + 前端菜单隐藏；既有链路零影响）
    chat_enabled: bool = True
    # - 上下文字符预算：超出触发历史摘要压缩（关键引用不参与压缩）
    chat_context_max_chars: int = 24000
    # - 摘要后保留最近 N 条消息原文
    chat_summary_keep_messages: int = 12
    # - 044 对话智能：上下文 token 预算（0 = 按模型窗口 70% 自动计算）
    chat_context_max_tokens: int = 0
    # - 044 LLM 调用最小间隔（毫秒；按 Agent/用户隔离，避免全局串行）
    chat_llm_min_interval_ms: int = 250
    # - 044 历史工具事件回注条数与总字符上限
    chat_tool_result_replay_max: int = 5
    chat_tool_replay_max_chars: int = 1200
    # - 044 连续重复调用提醒阈值
    chat_reminder_repeat_threshold: int = 3
    # - 044 增强机制开关（默认开启；关闭后行为与增强前一致）
    chat_compact_enabled: bool = True
    chat_plan_mode_enabled: bool = True
    chat_subagent_enabled: bool = True
    chat_memory_enabled: bool = True
    # - 045 探索元素固化：执行时优先使用固化定位（关闭=回到纯动态定位）
    ui_locator_fixation_enabled: bool = True
    # - 046 Java 接口自动提取与变更触发
    api_extract_enabled: bool = True
    # 定时同步间隔（分钟）
    api_extract_sync_interval_minutes: int = 30
    # 变更计划人工确认窗口（分钟）；超时自动执行
    api_sync_confirm_window_minutes: int = 60
    # 服务停机错过窗口的补跑宽限（分钟）；超过则标记跳过
    api_sync_misfire_grace_minutes: int = 10
    # 单项目同时待确认计划上限
    api_change_plan_max_pending: int = 5
    # 仓库拉取超时（秒）
    api_repo_clone_timeout_seconds: int = 300
    # 046 v2：单次扫描文件上限（大仓库保护；超限在同步记录中提示）
    api_extract_max_scan_files: int = 20000
    # 046 v2：每 N 次增量后做一次全量校准
    api_extract_full_sync_every: int = 10
    # 047：变更即补用例（受影响但无用例的接口自动补基础用例）
    api_auto_case_enabled: bool = True
    # 单次变更最多补几个接口
    api_auto_case_max_definitions: int = 5
    # 单接口最多生成几条用例
    api_auto_case_max_each: int = 3
    # 单项目每日自动生成上限
    api_auto_case_daily_limit: int = 50
    # - 附件内容提取预算（docx/pdf/xlsx/md → 文本进对话上下文 / 文档驱动探索；超限截断）
    chat_attachment_max_chars: int = 6000
    # - 单对话并行执行上限（生成类同对话串行，不受此限）
    chat_max_parallel_runs: int = 3
    # - 证据汇总 console 条目上限
    chat_evidence_console_max: int = 20
    # - 浏览器探索生成（browse_generate）：开关 / 步数上限 / 总体超时（秒）
    #   步数上限 22：描述驱动测试 + 验证码/登录重试等重流程需要更大预算（2026-10-14 实测）
    chat_browse_enabled: bool = True
    chat_browse_max_steps: int = 22
    chat_browse_timeout_s: int = 300
    # - 探索/登录时的图形验证码自动识别（模型读图分析；关闭=引擎拒绝 solve_captcha 动作）
    chat_browse_captcha_enabled: bool = True
    # - 探索视觉（每轮决策附当前页面截图；deepseek-v4.1-flash 等多模态模型可直接读图，
    #   判断布局/遮挡/验证码。关闭=纯文本快照；模型不支持图片时自动降级）
    chat_browse_vision: bool = True
    # - run_code 动作（browser_run_code_unsafe）：在 Playwright 服务端进程执行任意 JS。
    #   2026-10-16 起默认开启（用户决策：任意代码默认开）；关闭后执行链拦截（探索链永不使用）
    exec_run_code_enabled: bool = True
    # - B2 运行证据：网络问题请求摘要（默认开；激进的失败排查素材）
    exec_network_evidence: bool = True
    exec_network_max_entries: int = 10
    # - B2 运行证据：视频录制（默认关；开启后服务端/新版客户端执行时自动录屏，
    #   失败时章节标注，录像落入 run 证据目录并在报告可见）
    exec_video_evidence: bool = False
    # - B4 失败诊断：点击类动作失败时做遮挡/视口只读诊断（默认开；结果注入下一轮
    #   上下文与步骤日志，帮助模型绕开遮挡，不影响动作成败）
    exec_occlusion_probe: bool = True
    # - B5 网络模拟（route/unroute/network_state）：默认关（mock/断网会改变被测系统行为）
    exec_network_mock_enabled: bool = False
    # - B5 存储操作（cookie/localstorage/sessionstorage/storage_state）：默认关
    #   （直接读写 cookies/存储可能伪造登录态）
    exec_storage_actions_enabled: bool = False
    # - B5 探索链只读探针（js_probe：links/nav/storage_keys/frameworks 固定只读 JS）
    chat_browse_js_probe: bool = True
    # 036 页面 API 调用与沙箱诊断脚本：
    # - fetch 存证单文件上限（MB；超出截断并标注实际大小）
    exec_fetch_evidence_max_mb: int = 100
    # 035 智能体工具化与 MCP 外部接入：
    # - 对话原生工具调用循环（false=降级为既有决策 JSON 协议，用户无感）
    chat_tool_loop_enabled: bool = True
    # - 单轮工具循环轮次上限
    # - 工具循环轮次上限（044：用户决策设为 100，实际等同不限制；时长仍受 chat_tool_timeout_seconds 约束）
    chat_tool_max_rounds: int = 100
    # - 单轮工具循环时长上限（秒）
    # - 单轮工具循环总时长上限（秒）；044：用户决策 300s（配合 100 轮上限）
    chat_tool_timeout_seconds: int = 300
    # - 只读工具并行上限（mutate/execute 恒串行）
    chat_tool_parallel_max: int = 4
    # - 工具结果序列化字节上限（超出→分页切片 + 显式截断标注）
    chat_tool_result_max_bytes: int = 16384
    # - 外部接入活跃会话全局上限（MCP /mcp）
    chat_external_max_sessions: int = 4
    # 036 页面 API 调用与沙箱诊断脚本：
    # - 诊断脚本工具总开关（2026-10-16 起默认开启；关闭后工具不可见/调用被拒）
    chat_script_enabled: bool = True
    # - 执行链诊断脚本动作（run_script：用例执行中写 Python 查库/调接口/核对数据）
    exec_script_enabled: bool = True
    # 037 执行链视觉与验证码：
    # - 执行链每轮决策附当前页面截图（多模态读图；探索链同款压缩口径；模型不支持图片自动降级）
    exec_vision: bool = True
    # - 视觉帧压缩长边上限（px；控 token）
    exec_vision_max_width: int = 1152
    # - 执行链验证码动作（solve_captcha：模型读图识别并填写；关闭=动作被拒绝）
    exec_captcha_enabled: bool = True
    # - 验证码断点混合执行（含验证码用例：登录/验证码段实时→尾段固化回放；关闭=全实时 OTA）
    exec_captcha_breakpoint: bool = True
    # - 诊断脚本执行超时上限（毫秒；接口测试脚本的既有 2000ms 语义不变）
    chat_script_timeout_ms: int = 30000
    # 038 质量兜底与性能优化：
    # - 坐标点击后回读命中元素（探索链 + 执行链；关闭=基线）
    exec_click_feedback: bool = True
    # - 连续点偏提示阈值（次）
    exec_click_feedback_max_misses: int = 3
    # - 批次停止状态轮询间隔（毫秒；越小停止越快，DB 查询越频繁）
    exec_stop_poll_ms: int = 1000
    # - 生成用例批次并发上限（1=串行基线）
    gen_parallel_max: int = 3
    # 039 UI 用例参数化与数据集驱动：
    # - 单次执行展开的数据组上限（行数 × 循环次数；超过在执行前拒绝）
    ui_dataset_max_groups: int = 100
    # 040 接口测试 AI 能力：
    # - 总开关（关闭=所有 /api/api-test/ai/* 403，前端隐藏入口；手工流程零影响）
    api_ai_enabled: bool = True
    # - 分能力开关（默认开；可独立关闭）
    api_ai_analysis_enabled: bool = True
    api_ai_generation_enabled: bool = True
    api_ai_data_enabled: bool = True
    api_ai_contract_enabled: bool = True
    api_ai_strategy_enabled: bool = True
    # - 单次 AI 输入字符上限（证据/定义/覆盖率摘要；超出截断并标注）
    api_ai_max_input_chars: int = 12000
    # - 单次返回候选上限
    api_ai_max_suggestions: int = 10
    # - 单次 AI 调用超时（秒）
    api_ai_timeout_s: int = 60
    # 041 AI 质量智能：
    # - 总开关（关闭=所有 /api/quality/* 403，前端隐藏入口；报告/用例/执行零影响）
    quality_ai_enabled: bool = True
    # - 单次 AI 调用超时（秒）
    quality_ai_timeout_s: int = 60
    # - 用例评审低分确认阈值（0-100；仅提示，不阻断导入）
    quality_review_low_score: int = 60
    # - 单次批量评审上限
    quality_review_batch_max: int = 50
    # - 失败聚类默认窗口（天）
    quality_cluster_days: int = 14
    # - 单次聚类最多失败运行数
    quality_cluster_max_runs: int = 500
    # - Flaky 判定最小运行数
    quality_flaky_min_runs: int = 5
    # - 缺陷报告证据包上限（MB）
    quality_evidence_max_mb: int = 100
    # - 质量 AI 模型输入字符上限
    quality_ai_max_input_chars: int = 60000
    # 066 LLM 增强第一批：
    llm_enhance_enabled: bool = True
    llm_enhance_timeout_s: int = 60
    llm_enhance_max_input_chars: int = 16000
    impact_llm_min_confidence: float = 0.6
    impact_llm_max_pages: int = 10
    record_convert_llm_first: bool = True
    assertion_suggest_max: int = 5
    # 042 质量决策与治理：
    quality_impact_enabled: bool = True
    quality_flaky_enabled: bool = True
    quality_traceability_enabled: bool = True
    quality_impact_recent_days: int = 14
    quality_impact_stale_days: int = 30
    quality_impact_max_candidates: int = 300
    quality_flaky_confirm_runs: int = 3
    quality_flaky_recover_runs: int = 3
    quality_matrix_max_requirements: int = 500
    # 生成后处理的默认登录账号（留空则自动从需求正文里找「账号：xx / yy」）
    gen_autologin_username: str = ""
    gen_autologin_password: str = ""

    # Playwright MCP
    playwright_browser_type: str = "chromium"
    playwright_headless: bool = True
    playwright_step_timeout_ms: int = 120000
    playwright_max_consecutive_failures: int = 3

    # Agent
    agent_heartbeat_interval: int = 30

    # Auth
    cookie_secure: bool = False
    session_secret_key: str = ""
    session_expire_minutes: int = 720  # 12 hours; sliding refresh on each request
    max_login_attempts: int = 5
    lock_duration_minutes: int = 15
    default_admin_username: str = "admin"
    default_admin_password: str = ""  # 启动时创建管理员时硬编码在 main.py 中

    # CORS
    cors_allow_origins: str = "http://localhost:3000,http://localhost:5173,http://127.0.0.1:3000,http://127.0.0.1:5173"
    cors_allow_credentials: bool = True
    cors_allow_methods: str = "GET,POST,PUT,DELETE,PATCH,OPTIONS"
    cors_allow_headers: str = "Content-Type,Authorization,X-Requested-With,Accept"

    # 049 失败分类与自愈：分类只读、重试有上限、通知可降噪。
    failure_triage_enabled: bool = True
    failure_auto_retry_enabled: bool = True
    failure_auto_retry_kinds: list[str] = ["env"]
    failure_auto_retry_max_cases: int = 20
    failure_notify_real_only: bool = True

    # 052 失败自愈闭环：仅定位器失效且有学习定位器时清理并受控重跑一次。
    # 058：启动时检查 ORM 与数据库结构漂移
    # 059：并行/分片调度治理
    global_api_concurrency: int = 16
    project_api_concurrency: int = 8
    ui_workers_max: int = 4
    shard_duration_balance: bool = True
    schema_guard_enabled: bool = True
    schema_guard_strict: bool = False
    self_heal_enabled: bool = True
    self_heal_max_cases: int = 20
    visual_regression_enabled: bool = True
    visual_diff_threshold: float = 0.02
    visual_diff_image_enabled: bool = True
    # 061：多用户并发隔离
    recording_max_users: int = 8
    gen_max_active_per_user: int = 2
    gen_max_active_global: int = 8
    browser_idle_timeout_sec: int = 1800
    step_screenshots_enabled: bool = True
    # 078：严格唯一元素定位。开启后不再用 .first 掩盖多匹配，strict 错误直接失败
    strict_locator_enabled: bool = True
    # 079：OTA/执行前对 CSS 选择器做唯一性预检；多匹配/不可见直接失败并反馈模型
    strict_element_action: bool = True
    # 079 P1：多匹配时由 AI 选择目标元素（关闭则用可见性/文本启发式）
    element_ai_disambiguate: bool = True
    # 081：执行主路径优先消费元素库候选链（关闭回退旧行为）
    locator_mainpath_enabled: bool = True
    # 081：元素定位失败时 LLM 生成候选并写回元素库
    locator_auto_heal_enabled: bool = True
    # 083 Harness 执行内核
    harness_enabled: bool = True
    harness_max_steps: int = 50
    harness_timeout_s: int = 300
    harness_artifact_dir: str = "data/harness"
    # 090+：UI 批次默认走 Harness 执行内核（生产仍可用环境变量关闭）
    harness_ui_enabled: bool = True
    harness_ui_max_retries: int = 1
    harness_approval_enabled: bool = False
    harness_approval_timeout_s: int = 600
    harness_approval_actions: str = "upload,delete,submit"
    # 062：并发治理
    db_pool_size: int = 20
    db_max_overflow: int = 20
    db_pool_timeout: int = 10
    max_active_batches: int = 16
    max_active_ui_batches: int = 6
    recording_start_timeout: int = 90
    worker_heartbeat_sec: int = 10
    recovery_grace_sec: int = 60  # 093：无 owner 的批次恢复宽限（防误杀刚创建的批次）
    worker_lease_sec: int = 40
    queue_enabled: bool = False
    # 067：独立 executor 进程。API 进程设 queue_enabled=True + queue_consumer_enabled=False，
    # 只入队；worker 进程设 queue_consumer_enabled=True 消费队列。
    queue_consumer_enabled: bool = True
    queue_job_max_attempts: int = 3
    queue_reclaim_interval_sec: int = 20
    queue_poll_interval_sec: float = 1.0
    metrics_enabled: bool = True

    # 074：批次级网络模拟（离线/延迟/Mock）。关闭时不应用任何网络档位。
    network_emulation_enabled: bool = True
    # 074：客户端自升级信息（服务端只读下发；默认关闭）。
    agent_update_enabled: bool = False
    agent_update_base_url: str = ""
    agent_update_version: str = ""
    agent_update_sha256: str = ""
    agent_update_notes: str = ""

    # CSRF 保护 — 当前依赖 SameSite=Lax Cookie 的浏览器自动保护机制。
    # 未实现 CSRF token 中间件。如需额外保护，请实现 Origin/Referer 校验。
    csrf_enabled: bool = False
    csrf_exclude_paths: str = "/api/auth/login,/api/auth/login-form,/api/auth/logout"

    # Logging
    log_level: str = "INFO"
    log_format: str = "json"  # "text" 或 "json"

    # 使用系统环境变量配置。不依赖 .env 文件。
    model_config = {"env_prefix": ""}


@lru_cache()
def get_settings() -> Settings:
    return Settings()
