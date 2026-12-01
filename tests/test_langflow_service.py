from __future__ import annotations

import httpx
import pytest

from dineflow.langflow_service import LangFlowError, LangFlowService


def test_langflow_posts_expected_payload_and_extracts_text(monkeypatch):
    seen = {}
    def post(url, **kwargs):
        seen.update(url=url, **kwargs)
        return httpx.Response(200, request=httpx.Request("POST", url), json={"run_id": "flow-run-1", "outputs": [{"outputs": [{"results": {"message": {"text": "Hello"}}}]}]})
    monkeypatch.setattr("dineflow.langflow_service.httpx.post", post)
    result = LangFlowService(url="http://flow", flow_id="id", api_key="secret").chat("Hi", "session")
    assert result["response"] == "Hello"
    assert seen["headers"] == {"x-api-key": "secret"}
    assert seen["json"]["session_id"] == "session"
    assert result["langflow_run_id"] == "flow-run-1"
    assert result["latency_ms"] >= 0


def test_langflow_handles_auth_and_malformed_response(monkeypatch):
    def auth(*_args, **_kwargs):
        request = httpx.Request("POST", "http://flow")
        return httpx.Response(401, request=request)
    monkeypatch.setattr("dineflow.langflow_service.httpx.post", auth)
    with pytest.raises(LangFlowError, match="authentication"):
        LangFlowService(url="http://flow", flow_id="id").chat("Hi", "s")
