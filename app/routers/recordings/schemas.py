"""Pydantic models shared by the recording sub-routers.

These are defined in a dedicated module so that the start/stop/status/list/
convert sub-routers can all reuse the same request/response shapes without
causing circular imports.
"""
from pydantic import BaseModel


class StartRecordingRequest(BaseModel):
    url: str
    page_title: str = ""
    agent_name: str | None = None


class RecordingStatusResponse(BaseModel):
    session_id: str
    status: str  # recording / stopped / completed
    url: str
    page_title: str = ""
    elapsed_seconds: float = 0.0
    events_count: int = 0
    error_message: str = ""


class RecordedEventResponse(BaseModel):
    event_type: str
    timestamp: float
    selector: str | None = None
    value: str | None = None
    url: str = ""
    page_title: str = ""
    screenshot: str | None = None
    tag: str | None = None
    placeholder: str | None = None
    role: str | None = None
    text: str | None = None
    name: str | None = None
    # 079：录制时生成的、已通过唯一性校验的语义 locator
    pw_locator: str | None = None
    pw_candidates: list[str] | None = None


class RecordingListResponse(BaseModel):
    sessions: list[RecordingStatusResponse]


class ConvertRequest(BaseModel):
    session_id: str | None = None
    # 为 True 时必须用当前录制事件重新跑转换（忽略任何历史/缓存结果）
    force: bool = True


class ConvertStepItem(BaseModel):
    step_description: str
    expected_result: str = ""
    # UI StructuredStep fields (optional for backward compat)
    action: str | None = None
    target_name: str | None = None
    target_role: str | None = None
    value: str | None = None
    selector: str | None = None
    # 079：语义 locator（录制时校验唯一）
    playwright_locator: str | None = None
    structured_step: dict | None = None


class AssertionSuggestRequest(BaseModel):
    max_items: int = 5


class AssertionSuggestion(BaseModel):
    assertion_type: str = "text"
    expected: str
    selector: str | None = None
    reason: str = ""
    confidence: float = 0.0


class AssertionSuggestResponse(BaseModel):
    suggestions: list[AssertionSuggestion]
    engine: str = "llm"
    warnings: list[str] = []


class ConvertResponse(BaseModel):
    session_id: str
    page_title: str = ""
    steps: list[ConvertStepItem]
    events_count: int = 0
    conversion_engine: str = "rules"
    warnings: list[str] = []


class SaveAsCaseRequest(BaseModel):
    project_id: int
    module_id: int | None = None
    name: str
    steps: list[ConvertStepItem]
    case_kind: str = "ui"
    # 080：保存后把步骤里的语义定位器同步进元素库（默认开启）
    sync_elements: bool = True


class SaveAsCaseResponse(BaseModel):
    case_id: int
    name: str
    elements_added: int = 0
    elements_skipped: int = 0
    steps_count: int


class AssertionCreateRequest(BaseModel):
    assertion_type: str = "text"  # text | visible
    expected: str
    selector: str | None = None
    description: str | None = None


class AssertionCreateResponse(BaseModel):
    recorded: bool
    events_count: int
    assertion_type: str
    expected: str
    selector: str | None = None
