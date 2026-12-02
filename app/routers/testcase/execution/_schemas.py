"""Pydantic schemas for execution endpoints.

按执行模式分组:
- BatchRunRequest / BatchCaseIdsRequest: 批量运行参数
- DebugRunRequest: 单用例调试模式参数
"""
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

InitPolicy = Literal["once", "before_each"]


class NetworkRoute(BaseModel):
    """074：单条 Mock 路由。"""
    pattern: str = Field(min_length=1, max_length=500)
    status: int = Field(200, ge=100, le=599)
    body: Optional[str] = None
    content_type: Optional[str] = Field(None, max_length=100)
    delay_ms: int = Field(0, ge=0, le=10000)
    headers: Optional[List[str]] = None


class NetworkProfile(BaseModel):
    """074：批次级网络档位。"""
    offline: bool = False
    latency_ms: int = Field(0, ge=0, le=10000)
    routes: List[NetworkRoute] = Field(default_factory=list, max_length=20)


class DeviceProfile(BaseModel):
    """076：移动设备仿真档位（preset 可直接选内置设备）。"""
    preset: Optional[str] = None
    viewport_width: Optional[int] = Field(None, ge=200, le=4000)
    viewport_height: Optional[int] = Field(None, ge=200, le=4000)
    device_scale_factor: Optional[float] = Field(None, ge=0.5, le=4)
    is_mobile: Optional[bool] = None
    has_touch: Optional[bool] = None
    user_agent: Optional[str] = Field(None, max_length=1000)


class BatchRunRequest(BaseModel):
    case_ids: List[int]
    environment_id: Optional[int] = None
    # 2026-09-30 修复：前端批量会带 agent_name（选客户端执行），此前字段缺失被 Pydantic 静默忽略
    # → 批量「选客户端」实际跑在服务端。现在显式接收并路由到客户端派发。
    agent_name: Optional[str] = None
    init_case_ids: List[int] = []
    # 列表批跑默认 before_each；用例集入口应显式传 once
    init_policy: InitPolicy = "before_each"
    # 031（US9）：接口用例的数据驱动执行参数（覆盖用例内绑定；不落用例）
    dataset_mode: Optional[str] = None  # sequential | random | loop
    loop_count: Optional[int] = None    # 仅 loop 模式（1~100）
    fail_fast: Optional[bool] = None    # 迭代失败即停（默认沿用用例 fail_policy）
    # 031（US10）：批次内复用会话（共享 httpx client，cookie 可见；默认关闭）
    session_reuse: Optional[bool] = None
    # 033（US10）：用例间隔（毫秒，0 = 不等待）与首个失败即停止
    delay_ms: Optional[int] = None
    stop_on_error: Optional[bool] = None
    # 039：UI 用例参数化覆盖（不写回用例；dataset_fail_fast 只影响同一用例后续数据组）
    dataset_id: Optional[int] = None
    dataset_mode: Optional[str] = None  # sequential | random | loop
    loop_count: Optional[int] = None
    dataset_fail_fast: Optional[bool] = None
    # 042：批次来源（回归计划/套件/定时等自动展开；显式批跑留空）
    source: Optional[str] = None
    source_id: Optional[int] = None
    # 051：纯 API 批次并发度（1–32；缺省用服务端配置）
    concurrency: Optional[int] = None
    data_pool_id: Optional[int] = None
    # 051：服务端 UI worker 数（1–8；缺省用服务端配置）
    ui_workers: Optional[int] = None
    # 051 Phase 3：多客户端分片（指定 2–8 个在线客户端）
    shard_agents: Optional[List[str]] = None
    agent_names: Optional[List[str]] = None
    shard_count: Optional[int] = None
    # 074：批次级网络模拟（离线/延迟/Mock），仅 UI 用例生效
    network_profile: Optional[NetworkProfile] = None
    # 075：批次级登录态池
    storage_state_id: Optional[int] = None
    # 076：多浏览器矩阵（仅 UI；前端按浏览器分别提交独立批次）
    browser_matrix: Optional[List[str]] = None
    # 076：单批次浏览器（矩阵由前端对每个浏览器各提交一次）
    browser: Optional[str] = None
    # 076：移动设备仿真
    device_profile: Optional[DeviceProfile] = None
    # 075：按标签选择客户端节点（要求客户端 labels 为超集）
    agent_labels: List[str] = []
    # 075：批次级登录态池
    storage_state_id: Optional[int] = None
    # 076：移动设备仿真（客户端执行）
    device_profile: Optional[DeviceProfile] = None
    # 076：多浏览器矩阵（仅 UI；前端按浏览器分别提交独立批次）
    browser_matrix: Optional[List[str]] = None
    # 076：单批次浏览器（矩阵由前端对每个浏览器各提交一次）
    browser: Optional[str] = None
    # 076：移动设备仿真
    device_profile: Optional[DeviceProfile] = None


def validate_delay_ms(value: Optional[int], max_ms: int) -> int:
    """033（US10）：delay_ms 校验（None→0；负值/超上限抛 ValueError 由路由转 400）。"""
    if value is None:
        return 0
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError("delay_ms 必须是整数")
    if value < 0:
        raise ValueError("delay_ms 不能为负数")
    if value > int(max_ms):
        raise ValueError(f"delay_ms 不能超过 {int(max_ms)}")
    return value


class BatchCaseIdsRequest(BaseModel):
    case_ids: List[int]
    agent_name: Optional[str] = None
    init_case_ids: List[int] = []
    environment_id: Optional[int] = None
    backend: Optional[str] = None  # ota only (legacy values normalized)
    # 列表批跑默认 before_each；用例集入口应显式传 once
    init_policy: InitPolicy = "before_each"
    # 039：UI 用例参数化覆盖
    dataset_id: Optional[int] = None
    dataset_mode: Optional[str] = None
    loop_count: Optional[int] = None
    dataset_fail_fast: Optional[bool] = None
    # 042：批次来源
    source: Optional[str] = None
    source_id: Optional[int] = None
    # 051 Phase 3：多客户端分片（shard_agents 优先；agent_names 为同义兼容）
    shard_agents: Optional[List[str]] = None
    agent_names: Optional[List[str]] = None
    shard_count: Optional[int] = None
    # 074：批次级网络模拟（离线/延迟/Mock），仅 UI 用例生效
    network_profile: Optional[NetworkProfile] = None
    # 075：批次级登录态池
    storage_state_id: Optional[int] = None
    # 076：多浏览器矩阵（仅 UI；前端按浏览器分别提交独立批次）
    browser_matrix: Optional[List[str]] = None
    # 076：单批次浏览器（矩阵由前端对每个浏览器各提交一次）
    browser: Optional[str] = None
    # 076：移动设备仿真
    device_profile: Optional[DeviceProfile] = None
    # 075：按标签选择客户端节点（要求客户端 labels 为超集）
    agent_labels: List[str] = []
    # 075：批次级登录态池
    storage_state_id: Optional[int] = None
    # 076：移动设备仿真（客户端执行）
    device_profile: Optional[DeviceProfile] = None
    # 076：多浏览器矩阵（仅 UI；前端按浏览器分别提交独立批次）
    browser_matrix: Optional[List[str]] = None
    # 076：单批次浏览器（矩阵由前端对每个浏览器各提交一次）
    browser: Optional[str] = None
    # 076：移动设备仿真
    device_profile: Optional[DeviceProfile] = None


class DebugRunRequest(BaseModel):
    environment_id: Optional[int] = None
