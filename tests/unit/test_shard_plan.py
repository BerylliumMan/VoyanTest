"""051 Phase 3：分片切块与参数校验（纯函数）。"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.routers.testcase.execution._client import (
    _normalize_shard_targets,
    _split_shards,
)


class _Body:
    def __init__(self, **kw):
        self.shard_agents = kw.get("shard_agents")
        self.agent_names = kw.get("agent_names")
        self.shard_count = kw.get("shard_count")
        self.init_case_ids = kw.get("init_case_ids") or []


def test_split_contiguous_balanced():
    items = list(range(7))
    chunks = _split_shards(items, ["a", "b", "c"])
    assert [len(c) for _, c in chunks] == [3, 2, 2]
    assert [c for _, c in chunks] == [[0, 1, 2], [3, 4], [5, 6]]
    assert [n for n, _ in chunks] == ["a", "b", "c"]


def test_split_drops_empty_shards():
    chunks = _split_shards([1], ["a", "b"])
    assert chunks == [("a", [1])]


def test_shard_params_validation():
    body = _Body(shard_agents=["a", "b"], shard_count=2)
    assert _normalize_shard_targets(body) == ["a", "b"]
    for bad in ({"shard_agents": ["a", "a"]}, {"shard_agents": ["a"]},
                {"shard_count": 2},
                {"shard_agents": ["a", "b"], "shard_count": 3}):
        with pytest.raises(HTTPException) as ei:
            _normalize_shard_targets(_Body(**bad))
        assert ei.value.status_code == 422
    with pytest.raises(HTTPException) as ei:
        _normalize_shard_targets(_Body(shard_agents=["a", "b"], init_case_ids=[1]))
    assert ei.value.status_code == 400
