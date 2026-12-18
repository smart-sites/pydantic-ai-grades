"""Tests for the Grades.com API client. Every HTTP call is mocked: nothing reaches the network."""

from typing import Any, Dict, List, Optional
from unittest.mock import patch

import pytest
import requests
from pydantic_ai_grades import _client as base
from pydantic_ai_grades._client import GradesClient

KEY = "test-key"
BIZ = "11111111-1111-4111-8111-111111111111"
REV = "22222222-2222-4222-8222-222222222222"


class FakeResponse:
    def __init__(
        self,
        status: int = 200,
        data: Any = None,
        headers: Optional[Dict[str, str]] = None,
        raw: bool = False,
    ) -> None:
        self.status_code = status
        self._data = data
        self._raw = raw
        self.headers = headers or {}

    def json(self) -> Any:
        if self._raw:
            raise ValueError("not json")
        return self._data


@pytest.fixture()
def api():
    """Patches requests.request; set api.answer and read api.calls."""

    class Api:
        answer: Any = FakeResponse(200, {"data": []})
        calls: List[Dict[str, Any]] = []

    Api.calls = []

    def fake_request(method: str, url: str, **kwargs: Any) -> Any:
        Api.calls.append({"method": method, "url": url, **kwargs})
        if isinstance(Api.answer, Exception):
            raise Api.answer
        return Api.answer

    with patch.object(base.requests, "request", side_effect=fake_request):
        yield Api


@pytest.fixture()
def tool() -> GradesClient:
    return GradesClient(api_key=KEY)


# --- spec and setup -------------------------------------------------------


def test_key_from_env(monkeypatch: pytest.MonkeyPatch, api: Any) -> None:
    monkeypatch.setenv("GRADES_API_KEY", "env-key")
    GradesClient().list_businesses()
    assert api.calls[0]["headers"]["Authorization"] == "Bearer env-key"


def test_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GRADES_API_KEY", raising=False)
    with pytest.raises(ValueError, match="https://my.grades.com/connect"):
        GradesClient()
    with pytest.raises(ValueError):
        GradesClient(api_key="  ")


def test_key_never_in_repr() -> None:
    assert KEY not in repr(GradesClient(api_key=KEY))


@pytest.mark.parametrize("bad", ["has space", "kéy", "line\nbreak"])
def test_bad_key_is_refused_without_a_call(api: Any, bad: str) -> None:
    out = GradesClient(api_key=bad).list_businesses()
    assert out == {"error": base.KEY_MESSAGE}
    assert api.calls == []


# --- list_businesses --------------------------------------------------------


def test_list_businesses(tool: GradesClient, api: Any) -> None:
    api.answer = FakeResponse(
        200,
        {
            "data": [
                {
                    "uuid": BIZ,
                    "name": "Demo Dental",
                    "location_nickname": "Midtown",
                    "address": {"city": "New York"},
                    "website": "https://example.com",
                },
                {"uuid": REV, "name": "Second"},
            ]
        },
    )
    out = tool.list_businesses()
    assert out["count"] == 2
    assert out["businesses"][0] == {
        "id": BIZ,
        "name": "Demo Dental",
        "location": "Midtown",
        "city": "New York",
        "website": "https://example.com",
    }
    assert out["businesses"][1]["city"] is None
    call = api.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "https://app.grades.com/api/v1/companies"
    assert call["headers"]["Authorization"] == f"Bearer {KEY}"
    assert call["headers"]["User-Agent"].startswith("pydantic-ai-grades/")
    assert call["timeout"] == 60
    assert call["allow_redirects"] is False


# --- search_reviews ---------------------------------------------------------


def test_search_reviews(tool: GradesClient, api: Any) -> None:
    api.answer = FakeResponse(
        200,
        {
            "data": [
                {
                    "uuid": REV,
                    "source_name": "Google",
                    "rating": 5,
                    "author": "Ann",
                    "text": "Great",
                    "text_notice": None,
                    "published_at": "2026-12-01T10:00:00Z",
                    "external_url": "https://example.com/r",
                    "response_text": None,
                    "needs_reply": True,
                }
            ],
            "meta": {"next_cursor": "abc"},
        },
    )
    out = tool.search_reviews(
        company=BIZ,
        query="  friendly staff ",
        needs_reply=True,
        min_rating=4,
        max_rating=5.0,
        published_from="2026-11-01",
        published_to="2026-12-01",
        limit=10,
        cursor=" c1 ",
    )
    assert out["count"] == 1
    assert out["next_cursor"] == "abc"
    review = out["reviews"][0]
    assert review["id"] == REV
    assert review["site"] == "Google"
    assert review["reply"] is None
    assert review["needs_reply"] is True
    call = api.calls[0]
    assert call["url"].endswith(f"/companies/{BIZ}/reviews")
    assert call["params"] == {
        "s": "friendly staff",
        "min_rating": 4,
        "max_rating": 5,
        "published_from": "2026-11-01",
        "published_to": "2026-12-01",
        "limit": 10,
        "cursor": "c1",
        "needs_reply": "true",
    }


def test_search_reviews_defaults(tool: GradesClient, api: Any) -> None:
    api.answer = FakeResponse(200, {"data": []})
    out = tool.search_reviews(company=BIZ.upper())
    assert out == {"reviews": [], "count": 0, "next_cursor": ""}
    assert api.calls[0]["params"] == {"limit": 25}
    assert BIZ in api.calls[0]["url"]


def test_search_query_is_capped(tool: GradesClient, api: Any) -> None:
    tool.search_reviews(company=BIZ, query="x" * 300)
    assert len(api.calls[0]["params"]["s"]) == 100


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"company": "nope"}, "Business ID must be an ID such as"),
        ({"company": "../admin"}, "Business ID must be an ID such as"),
        (
            {"company": BIZ, "min_rating": 0},
            "Lowest rating must be a whole number from 1 to 5.",
        ),
        (
            {"company": BIZ, "max_rating": 4.5},
            "Highest rating must be a whole number from 1 to 5.",
        ),
        (
            {"company": BIZ, "max_rating": "five"},
            "Highest rating must be a number from 1 to 5.",
        ),
        (
            {"company": BIZ, "limit": 101},
            "How many must be a whole number from 1 to 100.",
        ),
        (
            {"company": BIZ, "published_from": "12/01/2026"},
            "From date must be a date such as 2026-12-01.",
        ),
        (
            {"company": BIZ, "published_to": "yesterday"},
            "To date must be a date such as 2026-12-01.",
        ),
    ],
)
def test_search_reviews_validation(
    tool: GradesClient, api: Any, kwargs: Dict[str, Any], message: str
) -> None:
    out = tool.search_reviews(**kwargs)
    assert message in out["error"]
    assert api.calls == []


# --- review_summary ---------------------------------------------------------


def test_review_summary(tool: GradesClient, api: Any) -> None:
    data = {
        "total": 12,
        "average_rating": 4.6,
        "unanswered": 2,
        "by_rating": {"5": 9, "4": 3},
        "by_platform": [{"name": "Google", "count": 12}],
    }
    api.answer = FakeResponse(200, {"data": data})
    out = tool.review_summary(company=BIZ, from_date="2026-11-01", to_date="2026-11-30")
    assert out == data
    assert api.calls[0]["url"].endswith(f"/companies/{BIZ}/stats/period")
    assert api.calls[0]["params"] == {"from": "2026-11-01", "to": "2026-11-30"}


@pytest.mark.parametrize(
    ("first", "last", "message"),
    [
        ("", "2026-11-30", "Enter the first and the last day, such as 2026-12-01."),
        ("2026-11-01", "", "Enter the first and the last day, such as 2026-12-01."),
        ("2026-12-01", "2026-11-01", "The first day must be before the last day."),
        ("2026-13-01", "2026-12-01", "First day must be a date such as 2026-12-01."),
        ("2026-11-01", "soon", "Last day must be a date such as 2026-12-01."),
    ],
)
def test_review_summary_validation(
    tool: GradesClient, api: Any, first: str, last: str, message: str
) -> None:
    out = tool.review_summary(company=BIZ, from_date=first, to_date=last)
    assert out == {"error": message}
    assert api.calls == []


# --- draft_reply ------------------------------------------------------------


def test_draft_reply(tool: GradesClient, api: Any) -> None:
    api.answer = FakeResponse(
        200,
        {
            "data": {
                "draft": "Thank you, Ann!",
                "needs_review": 0,
                "remaining_this_month": 41,
            }
        },
    )
    out = tool.draft_reply(company=BIZ, review=REV, instructions=" Mention parking ")
    assert out == {
        "draft": "Thank you, Ann!",
        "needs_review": False,
        "remaining_this_month": 41,
    }
    call = api.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith(f"/companies/{BIZ}/reviews/{REV}/reply-draft")
    assert call["json"] == {"instructions": "Mention parking"}


def test_draft_reply_without_instructions(tool: GradesClient, api: Any) -> None:
    api.answer = FakeResponse(200, {"data": {"draft": "Thanks", "needs_review": True}})
    out = tool.draft_reply(company=BIZ, review=REV)
    assert out["needs_review"] is True
    assert api.calls[0]["json"] == {}


def test_draft_not_ready(tool: GradesClient, api: Any) -> None:
    api.answer = FakeResponse(200, {"data": {"draft": ""}})
    out = tool.draft_reply(company=BIZ, review=REV)
    assert out == {"error": "The draft is not ready yet. Please try again in a minute."}


def test_draft_reply_validation(tool: GradesClient, api: Any) -> None:
    assert (
        "Review ID must be an ID" in tool.draft_reply(company=BIZ, review="x")["error"]
    )
    out = tool.draft_reply(company=BIZ, review=REV, instructions="x" * 1001)
    assert out == {"error": "Instructions can have at most 1,000 characters."}
    assert api.calls == []


# --- send_review_request ----------------------------------------------------


def test_send_review_request(tool: GradesClient, api: Any) -> None:
    api.answer = FakeResponse(
        201,
        {
            "data": {"id": "rr_1", "status": "scheduled", "held_message": None},
            "meta": {"existing": False},
        },
    )
    out = tool.send_review_request(
        company=BIZ,
        email=" ann@example.com ",
        name=" Ann ",
        external_ref="JOB-42",
        delay_minutes=60,
    )
    assert out == {
        "request_id": "rr_1",
        "status": "scheduled",
        "existing": False,
        "note": None,
    }
    call = api.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith(f"/companies/{BIZ}/review-requests")
    assert call["json"] == {
        "contact": {"email": "ann@example.com", "name": "Ann"},
        "channels": ["email"],
        "external_ref": "JOB-42",
        "delay_minutes": 60,
    }


def test_send_review_request_minimal_and_existing(tool: GradesClient, api: Any) -> None:
    api.answer = FakeResponse(
        200, {"data": {"id": "rr_1", "status": "sent"}, "meta": {"existing": True}}
    )
    out = tool.send_review_request(
        company=BIZ, email="ann@example.com", delay_minutes=0
    )
    assert out["existing"] is True
    assert api.calls[0]["json"] == {
        "contact": {"email": "ann@example.com"},
        "channels": ["email"],
    }


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"email": "not-an-email"}, "Enter the customer's email address."),
        ({"email": "a@b@c.com"}, "Enter the customer's email address."),
        ({"email": "ann @example.com"}, "Enter the customer's email address."),
        ({"email": "a@" + "x" * 260}, "Enter the customer's email address."),
        (
            {"email": "ann@example.com", "external_ref": "r" * 101},
            "Reference can have at most 100 characters.",
        ),
        (
            {"email": "ann@example.com", "delay_minutes": 43201},
            "Wait (minutes) must be a whole number from 0 to 43200.",
        ),
        (
            {"email": "ann@example.com", "delay_minutes": -1},
            "Wait (minutes) must be a whole number from 0 to 43200.",
        ),
    ],
)
def test_send_review_request_validation(
    tool: GradesClient, api: Any, kwargs: Dict[str, Any], message: str
) -> None:
    out = tool.send_review_request(company=BIZ, **kwargs)
    assert out == {"error": message}
    assert api.calls == []


# --- HTTP errors --------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "data", "expected"),
    [
        (
            401,
            {"title": "Unauthenticated."},
            "Unauthenticated. (Grades.com, error 401)",
        ),
        (
            403,
            {"title": "Forbidden", "detail": "This key needs the reviews:write scope."},
            "This key needs the reviews:write scope. (Grades.com, error 403)",
        ),
        (
            404,
            {"detail": "Business not found."},
            "Business not found. (Grades.com, error 404)",
        ),
        (500, None, "The request did not work. (Grades.com, error 500)"),
        (502, {}, "The request did not work. (Grades.com, error 502)"),
        (503, {"detail": "d" * 600}, "d" * 500 + " (Grades.com, error 503)"),
    ],
)
def test_http_errors(
    tool: GradesClient, api: Any, status: int, data: Any, expected: str
) -> None:
    api.answer = FakeResponse(status, data, raw=data is None)
    assert tool.search_reviews(company=BIZ) == {"error": expected}


def test_429_with_retry_after(tool: GradesClient, api: Any) -> None:
    api.answer = FakeResponse(429, None, {"Retry-After": "30"}, raw=True)
    assert tool.list_businesses() == {
        "error": "Too many requests. Try again in 30 seconds. (Grades.com, error 429)"
    }


def test_429_with_detail_and_date_retry_after(tool: GradesClient, api: Any) -> None:
    api.answer = FakeResponse(
        429,
        {"detail": "Monthly AI draft limit reached."},
        {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"},
    )
    assert tool.draft_reply(company=BIZ, review=REV) == {
        "error": "Monthly AI draft limit reached. (Grades.com, error 429)"
    }


def test_redirect_is_not_followed(tool: GradesClient, api: Any) -> None:
    api.answer = FakeResponse(
        302, None, {"Location": "https://elsewhere.example"}, raw=True
    )
    assert tool.list_businesses() == {
        "error": "The request did not work. (Grades.com, error 302)"
    }


def test_unreadable_success(tool: GradesClient, api: Any) -> None:
    api.answer = FakeResponse(200, ["not", "a", "dict"])
    assert tool.list_businesses() == {
        "error": "Grades.com sent an answer this tool could not read. Please try again."
    }
    api.answer = FakeResponse(200, None, raw=True)
    assert "could not read" in tool.list_businesses()["error"]


def test_timeout(tool: GradesClient, api: Any) -> None:
    api.answer = requests.Timeout("slow")
    assert tool.review_summary(
        company=BIZ, from_date="2026-11-01", to_date="2026-11-30"
    ) == {"error": "Grades.com took too long to answer. Please try again."}


def test_connection_error(tool: GradesClient, api: Any) -> None:
    api.answer = requests.ConnectionError("down")
    assert tool.send_review_request(company=BIZ, email="ann@example.com") == {
        "error": "Could not reach Grades.com. Please try again."
    }


def test_error_never_contains_key(api: Any) -> None:
    secret = "gk_live_secretvalue"
    api.answer = FakeResponse(401, {"title": "Unauthenticated."})
    out = GradesClient(api_key=secret).list_businesses()
    assert secret not in out["error"]
