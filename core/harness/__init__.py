"""083 Harness 执行内核（旧 Harness 图执行）。

.. note:: 094 状态
   - ``runner.py``/``graph.py``/``context.py`` 仍被 ``core/runner/_orchestrator.py`` 的
     harness 图执行模式使用，不能直接删除；
   - ``approval.py`` 的文件存储同时被 ``core/agent_harness/approval.py`` 复用；
   - 新开发请使用 ``core/agent_harness``（092）与 ``/api/agent-harness``。
   旧 REST 入口 ``app/routers/harness_router.py`` 已标注弃用，见
   ``docs/重构评估与P0方案.md`` 第 6 节。
"""
from core.harness.context import RunContext
from core.harness.graph import HarnessNode, StepGraph, compile_case_steps
from core.harness.runner import HarnessRunner
from core.harness.tools import ToolInvoker, ToolResult, ToolSpec

__all__ = [
    "RunContext", "HarnessNode", "StepGraph", "compile_case_steps",
    "HarnessRunner", "ToolInvoker", "ToolResult", "ToolSpec",
]
