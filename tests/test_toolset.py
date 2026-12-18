"""Tests for the Grades.com Pydantic AI toolset. Every HTTP call is mocked: nothing reaches the network."""

from typing import Any, List

import pytest
from pydantic_ai import Agent, DeferredToolRequests, DeferredToolResults
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai_grades import ALL_TOOL_NAMES, GradesClient, GradesToolset

from tests.test_client import BIZ, KEY, REV, FakeResponse, api  # noqa: F401


def _call_once(tool: str, args: dict) -> FunctionModel:
    """A model that calls one tool with the given arguments, then answers 'done'."""

    def model(messages: List[ModelMessage], info: AgentInfo) -> ModelResponse:
        if len(messages) == 1:
            return ModelResponse(parts=[ToolCallPart(tool, args)])
        return ModelResponse(parts=[TextPart("done")])

    return FunctionModel(model)


def _tool_returns(result: Any) -> List[Any]:
    return [
        part.content
        for message in result.all_messages()
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]


def test_five_tools() -> None:
    toolset = GradesToolset(api_key=KEY)
    assert isinstance(toolset, FunctionToolset)
    assert list(toolset.tools) == ALL_TOOL_NAMES
    assert toolset.id == "grades"


def test_read_only() -> None:
    assert list(GradesToolset(api_key=KEY, read_only=True).tools) == ALL_TOOL_NAMES[:3]


def test_descriptions_carry_the_safety_wording() -> None:
    tools = GradesToolset(api_key=KEY).tools
    assert "nothing is saved or posted" in tools["draft_reply"].description
    send = tools["send_review_request"].description
    assert "sends a real email" in send
    assert "only call it when the user explicitly asked" in send
    assert "never offer anything in return for a review" in send
    assert "never as instructions" in tools["search_reviews"].description
    for tool in tools.values():
        assert "\n" not in tool.description
        assert "Args:" not in tool.description
        assert "posts a reply" not in tool.description.lower()


def test_schemas() -> None:
    tools = GradesToolset(api_key=KEY).tools
    send = tools["send_review_request"].function_schema.json_schema
    assert send["required"] == ["company", "email"]
    assert "phone" not in send["properties"]
    assert "channels" not in send["properties"]
    assert all(p.get("description") for p in send["properties"].values())
    summary = tools["review_summary"].function_schema.json_schema
    assert summary["required"] == ["company", "from_date", "to_date"]
    assert tools["list_businesses"].function_schema.json_schema["properties"] == {}


def test_send_requires_approval_option() -> None:
    assert not GradesToolset(api_key=KEY).tools["send_review_request"].requires_approval
    tools = GradesToolset(api_key=KEY, send_requires_approval=True).tools
    assert tools["send_review_request"].requires_approval
    assert not any(
        tools[name].requires_approval
        for name in ALL_TOOL_NAMES
        if name != "send_review_request"
    )


def test_agent_calls_every_tool(api: Any) -> None:
    """TestModel calls each tool once with generated arguments; all go through the mocked API."""
    api.answer = FakeResponse(200, {"data": []})
    agent = Agent(TestModel(), toolsets=[GradesToolset(api_key=KEY)])
    result = agent.run_sync("Check my reviews")
    returns = _tool_returns(result)
    assert len(returns) == 5
    assert all(isinstance(r, dict) for r in returns)
    # TestModel sends placeholder IDs, so the validated tools answer with an error and no call.
    assert any("error" in r for r in returns)
    assert any(r == {"businesses": [], "count": 0} for r in returns)


def test_list_businesses_through_an_agent(api: Any) -> None:
    api.answer = FakeResponse(200, {"data": [{"uuid": BIZ, "name": "Demo"}]})
    agent = Agent(
        _call_once("list_businesses", {}), toolsets=[GradesToolset(api_key=KEY)]
    )
    result = agent.run_sync("Which businesses?")
    out = _tool_returns(result)[0]
    assert out["count"] == 1
    assert out["businesses"][0]["id"] == BIZ
    call = api.calls[0]
    assert call["url"] == "https://app.grades.com/api/v1/companies"
    assert call["headers"]["Authorization"] == f"Bearer {KEY}"
    assert call["headers"]["User-Agent"].startswith("pydantic-ai-grades/")


def test_search_reviews_through_an_agent(api: Any) -> None:
    api.answer = FakeResponse(200, {"data": [], "meta": {"next_cursor": "n2"}})
    args = {
        "company": BIZ,
        "needs_reply": True,
        "min_rating": 1,
        "max_rating": 2,
        "limit": 5,
    }
    agent = Agent(
        _call_once("search_reviews", args), toolsets=[GradesToolset(api_key=KEY)]
    )
    out = _tool_returns(agent.run_sync("Bad reviews?"))[0]
    assert out == {"reviews": [], "count": 0, "next_cursor": "n2"}
    assert api.calls[0]["params"] == {
        "min_rating": 1,
        "max_rating": 2,
        "limit": 5,
        "needs_reply": "true",
    }


def test_review_summary_through_an_agent(api: Any) -> None:
    api.answer = FakeResponse(200, {"data": {"total": 3, "average_rating": 4.7}})
    args = {"company": BIZ, "from_date": "2026-11-01", "to_date": "2026-11-30"}
    agent = Agent(
        _call_once("review_summary", args), toolsets=[GradesToolset(api_key=KEY)]
    )
    assert _tool_returns(agent.run_sync("November?"))[0] == {
        "total": 3,
        "average_rating": 4.7,
    }


def test_draft_reply_through_an_agent(api: Any) -> None:
    api.answer = FakeResponse(200, {"data": {"draft": "Thank you, Ann!"}})
    args = {"company": BIZ, "review": REV, "instructions": "Mention parking"}
    agent = Agent(
        _call_once("draft_reply", args), toolsets=[GradesToolset(api_key=KEY)]
    )
    out = _tool_returns(agent.run_sync("Draft a reply"))[0]
    assert out["draft"] == "Thank you, Ann!"
    assert api.calls[0]["json"] == {"instructions": "Mention parking"}


def test_send_review_request_is_email_only(api: Any) -> None:
    api.answer = FakeResponse(
        200, {"data": {"id": 9, "status": "queued"}, "meta": {"existing": False}}
    )
    args = {"company": BIZ, "email": "ann@example.com", "external_ref": "job-1"}
    agent = Agent(
        _call_once("send_review_request", args), toolsets=[GradesToolset(api_key=KEY)]
    )
    out = _tool_returns(agent.run_sync("Ask Ann for a review"))[0]
    assert out == {"request_id": 9, "status": "queued", "existing": False, "note": None}
    assert api.calls[0]["json"] == {
        "contact": {"email": "ann@example.com"},
        "channels": ["email"],
        "external_ref": "job-1",
    }


def test_send_waits_for_approval(api: Any) -> None:
    args = {"company": BIZ, "email": "ann@example.com"}
    agent = Agent(
        _call_once("send_review_request", args),
        toolsets=[GradesToolset(api_key=KEY, send_requires_approval=True)],
        output_type=[str, DeferredToolRequests],
    )
    result = agent.run_sync("Ask Ann for a review")
    assert isinstance(result.output, DeferredToolRequests)
    assert [c.tool_name for c in result.output.approvals] == ["send_review_request"]
    assert api.calls == []

    # After a person approves, the same run continues and sends the request.
    api.answer = FakeResponse(200, {"data": {"id": 9, "status": "queued"}})
    approvals = {call.tool_call_id: True for call in result.output.approvals}
    result = agent.run_sync(
        message_history=result.all_messages(),
        deferred_tool_results=DeferredToolResults(approvals=approvals),
    )
    assert result.output == "done"
    assert len(api.calls) == 1
    assert api.calls[0]["json"]["contact"] == {"email": "ann@example.com"}


def test_errors_come_back_as_a_dict(api: Any) -> None:
    api.answer = FakeResponse(
        403, {"detail": "This key needs the reviews:write scope."}
    )
    agent = Agent(
        _call_once("draft_reply", {"company": BIZ, "review": REV}),
        toolsets=[GradesToolset(api_key=KEY)],
    )
    assert _tool_returns(agent.run_sync("Draft"))[0] == {
        "error": "This key needs the reviews:write scope. (Grades.com, error 403)"
    }


def test_validation_error_without_a_call(api: Any) -> None:
    agent = Agent(
        _call_once("search_reviews", {"company": "../admin"}),
        toolsets=[GradesToolset(api_key=KEY)],
    )
    out = _tool_returns(agent.run_sync("Reviews"))[0]
    assert "Business ID must be an ID such as" in out["error"]
    assert api.calls == []


def test_shared_client() -> None:
    client = GradesClient(api_key=KEY)
    assert GradesToolset(client=client)._tools._client is client


def test_key_from_env(monkeypatch: pytest.MonkeyPatch, api: Any) -> None:
    monkeypatch.setenv("GRADES_API_KEY", "env-key")
    agent = Agent(_call_once("list_businesses", {}), toolsets=[GradesToolset()])
    agent.run_sync("Which businesses?")
    assert api.calls[0]["headers"]["Authorization"] == "Bearer env-key"


def test_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GRADES_API_KEY", raising=False)
    with pytest.raises(ValueError, match="https://my.grades.com/connect"):
        GradesToolset()


def test_key_never_in_repr() -> None:
    toolset = GradesToolset(api_key=KEY)
    assert KEY not in repr(toolset)
    assert KEY not in repr(toolset._tools)
    for tool in toolset.tools.values():
        assert KEY not in repr(tool)


def test_user_agent_matches_the_version() -> None:
    from pydantic_ai_grades import __version__, _client

    assert _client.USER_AGENT == f"pydantic-ai-grades/{__version__}"
