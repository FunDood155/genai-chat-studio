import json
from unittest.mock import Mock

import httpx2
import pytest

from app import create_app
from services import gemini_service
from services.schemas import BODY_LIMIT, MODEL
from services.usage import usage_for


@pytest.fixture
def requests_to_gemini(monkeypatch):
    calls = []
    original_client = gemini_service.genai.Client
    answer = {
        "modelVersion": MODEL,
        "candidates": [{
            "content": {"parts": [{"text": "The answer is Python."}], "role": "model"},
            "finishReason": "STOP",
        }],
        "usageMetadata": {
            "promptTokenCount": 100, "candidatesTokenCount": 20, "totalTokenCount": 125,
            "thoughtsTokenCount": 5, "cachedContentTokenCount": 30,
        },
    }
    outcome = Mock(return_value=(200, answer, {}))

    def transport(request):
        calls.append(request)
        status, body, headers = outcome()
        return httpx2.Response(status, json=body, headers=headers)

    def stub_client(*args, **kwargs):
        options = kwargs["http_options"]
        options.httpx_client = httpx2.Client(transport=httpx2.MockTransport(transport))
        options.httpx_async_client = httpx2.AsyncClient(transport=httpx2.MockTransport(transport))
        return original_client(*args, **kwargs)

    monkeypatch.setattr(gemini_service.genai, "Client", stub_client)
    return calls, outcome, answer


@pytest.fixture
def client(requests_to_gemini):
    return create_app({"TESTING": True, "AI_ENABLED": True, "GEMINI_API_KEY": "fixture-key"}).test_client()


def test_page_health_headers_and_assets(client):
    for path in ["/", "/assets/studio.css", "/assets/studio.js"]:
        response = client.get(path)
        assert response.status_code == 200
        assert b"fixture-key" not in response.data
        assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "script-src 'self'" in client.get("/").headers["Content-Security-Policy"]
    health = client.get("/api/health")
    assert health.json == {"generation": "available", "status": "ok", "model": MODEL, "message": None}
    assert health.headers["Cache-Control"] == "no-store"


def test_standard_context_settings_and_usage(client, requests_to_gemini):
    response = client.post("/api/chat", json={
        "prompt": "What is it?", "instructions": "Answer in two bullets",
        "history": [{"user": "I like Python", "assistant": "Understood."}],
        "max_output_tokens": 2048, "thinking": "medium",
    }, headers={"Origin": "http://localhost", "Sec-Fetch-Site": "same-origin"})
    assert response.status_code == 200
    assert response.json["text"] == "The answer is Python."
    assert response.json["structured"] is None
    assert response.json["model"] == MODEL
    usage = response.json["usage"]
    assert usage["thinking"] == 5
    assert usage["estimated_usd"] == pytest.approx((70 * .30 + 30 * .03 + 25 * 2.50) / 1e6)
    assert response.headers["Cache-Control"] == "no-store"
    assert b"fixture-key" not in response.data

    calls = requests_to_gemini[0]
    request = calls[0]
    assert request.url.host == "generativelanguage.googleapis.com"
    assert request.url.path == f"/v1beta/models/{MODEL}:generateContent"
    assert request.headers["x-goog-api-key"] == "fixture-key"
    assert "fixture-key" not in str(request.url)
    request_body = json.loads(request.content)
    assert [turn["role"] for turn in request_body["contents"]] == ["user", "model", "user"]
    assert request_body["systemInstruction"]["parts"][0]["text"] == "Answer in two bullets"
    settings = request_body["generationConfig"]
    assert settings["maxOutputTokens"] == 2048
    assert settings["thinkingConfig"] == {"include_thoughts": False, "thinking_level": "MEDIUM"}
    assert "temperature" not in settings

    client.post("/api/chat", json={"prompt": "New chat question"})
    assert json.loads(calls[1].content)["contents"] == [
        {"role": "user", "parts": [{"text": "New chat question"}]},
    ]


def test_budget_discards_oldest_complete_exchanges(client, requests_to_gemini):
    newest = {"user": "latest", "assistant": "answer"}
    history = [{"user": "u" * 3900, "assistant": "a" * 1500}] * 9 + [newest]
    payload = {"prompt": "p" * 4000, "instructions": "i" * 2000, "history": history}
    response = client.post("/api/chat", json=payload)
    assert response.status_code == 200
    assert response.json["history_omitted"] == 6
    body = json.loads(requests_to_gemini[0][0].content)
    assert len(body["contents"]) == 9
    assert body["contents"][-3]["parts"][0]["text"] == newest["user"]
    assert body["contents"][-1]["parts"][0]["text"] == payload["prompt"]
    assert body["systemInstruction"]["parts"][0]["text"] == payload["instructions"]


@pytest.mark.parametrize("payload", [
    [], {}, {"prompt": ""}, {"prompt": " "}, {"prompt": 1}, {"prompt": "p" * 4001},
    {"prompt": "\ud800"}, {"prompt": "p", "instructions": "i" * 2001},
    {"prompt": "p", "instructions": ["x"]}, {"prompt": "p", "mode": "csv"},
    {"prompt": "p", "model": "other-model"}, {"prompt": "p", "thinking": "high"},
    {"prompt": "p", "max_output_tokens": 2049}, {"prompt": "p", "max_output_tokens": "512"},
    {"prompt": "p", "history": [{"role": "system", "content": "a"}]},
    {"prompt": "p", "history": [{"user": "p", "assistant": "a"}] * 11},
    {"prompt": "p", "history": [{"user": "p", "assistant": "a" * 24001}]},
])
def test_malformed_requests_do_not_generate(client, requests_to_gemini, payload):
    result = client.post("/api/chat", json=payload)
    assert result.status_code == 400
    assert result.json["error"]["code"] == "invalid_request"
    assert requests_to_gemini[0] == []


@pytest.mark.parametrize(("kwargs", "status", "code"), [
    ({"json": {"prompt": "hi"}, "headers": {"Origin": "https://elsewhere.example"}}, 403, "origin"),
    ({"json": {"prompt": "hi"}, "headers": {"Sec-Fetch-Site": "same-site"}}, 403, "origin"),
    ({"data": "x", "content_type": "text/plain"}, 415, "content_type"),
    ({"data": "{" , "content_type": "application/json"}, 400, "invalid_json"),
    ({"data": "x" * (BODY_LIMIT + 1), "content_type": "application/json"}, 413, "body_limit"),
])
def test_http_rejections(client, requests_to_gemini, kwargs, status, code):
    response = client.post("/api/chat", **kwargs)
    assert (response.status_code, response.json["error"]["code"]) == (status, code)
    assert "Access-Control-Allow-Origin" not in response.headers
    assert requests_to_gemini[0] == []


def test_structured_output_and_mode_switch(client, requests_to_gemini):
    calls, _, answer = requests_to_gemini
    payload = {"answer": "<img src=x>", "summary": "Short", "key_points": ["Point"]}
    answer["candidates"][0]["content"]["parts"][0]["text"] = json.dumps(payload)
    response = client.post("/api/chat", json={"prompt": "Return fields.", "mode": "json"})
    assert response.json["structured"] == payload
    config = json.loads(calls[0].content)["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    assert set(config["responseJsonSchema"]["required"]) == set(payload)
    assert config["responseJsonSchema"]["additionalProperties"] is False

    client.post("/api/chat", json={
        "prompt": "Explain that as text.", "mode": "text",
        "history": [{"user": "Return fields.", "assistant": response.json["text"]}],
    })
    request = json.loads(calls[1].content)
    assert "responseMimeType" not in request["generationConfig"]
    assert json.loads(request["contents"][1]["parts"][0]["text"]) == payload


@pytest.mark.parametrize("text", ["{", '{"answer":"x"}', '{"answer":"x","summary":"s","key_points":[1]}',
    '{"answer":"x","summary":"s","key_points":[],"extra":true}'])
def test_invalid_structured_output(client, requests_to_gemini, text):
    calls, _, answer = requests_to_gemini
    answer["candidates"][0]["content"]["parts"][0]["text"] = text
    response = client.post("/api/chat", json={"prompt": "JSON please", "mode": "json"})
    assert response.status_code == 502
    assert response.json["error"]["code"] == "invalid_json"
    assert response.json["error"]["usage"]["total"] == 125
    assert len(calls) == 1


@pytest.mark.parametrize(("finish", "expected"), [
    ("MAX_TOKENS", "truncated"), ("SAFETY", "blocked"), ("OTHER", "empty"),
])
def test_incomplete_candidate(client, requests_to_gemini, finish, expected):
    calls, _, answer = requests_to_gemini
    answer["candidates"][0]["finishReason"] = finish
    response = client.post("/api/chat", json={"prompt": "hello"})
    assert response.json["error"]["code"] == expected
    assert response.json["error"]["attempted"]
    assert len(calls) == 1


def test_blocked_prompt_and_missing_metadata(client, requests_to_gemini):
    _, _, answer = requests_to_gemini
    answer.pop("usageMetadata")
    answer["candidates"] = []
    answer["promptFeedback"] = {"blockReason": "SAFETY"}
    response = client.post("/api/chat", json={"prompt": "hello"})
    assert response.json["error"]["code"] == "blocked"
    assert all(value is None for value in response.json["error"]["usage"].values())


def test_hidden_thoughts_are_excluded(client, requests_to_gemini):
    _, _, answer = requests_to_gemini
    answer["candidates"][0]["content"]["parts"].insert(0, {"text": "Hidden", "thought": True})
    response = client.post("/api/chat", json={"prompt": "hello"})
    assert response.json["text"] == "The answer is Python."
    assert b"Hidden" not in response.data


@pytest.mark.parametrize(("status", "provider_status", "code", "http_status"), [
    (429, "RESOURCE_EXHAUSTED", "provider_quota", 429),
    (403, "PERMISSION_DENIED", "provider_auth", 503),
    (400, "INVALID_ARGUMENT", "provider_auth", 503),
    (404, "NOT_FOUND", "model_unavailable", 503),
    (500, "INTERNAL", "provider_error", 502),
    (504, "DEADLINE_EXCEEDED", "provider_timeout", 504),
])
def test_provider_http_errors_are_sanitized_and_never_retried(
    client, requests_to_gemini, status, provider_status, code, http_status,
):
    calls, outcome, _ = requests_to_gemini
    outcome.return_value = (status, {"error": {
        "code": status, "status": provider_status, "message": "private provider detail",
        "details": [{"reason": "API_KEY_INVALID"}] if status == 400 else [],
    }}, {"Retry-After": "15"})
    response = client.post("/api/chat", json={"prompt": "privacy-sensitive prompt"})
    assert response.status_code == http_status
    assert response.json["error"]["code"] == code
    assert response.headers["Retry-After"] == "15"
    assert b"private provider detail" not in response.data
    assert b"privacy-sensitive prompt" not in response.data
    assert len(calls) == 1


@pytest.mark.parametrize(("failure", "code"), [
    (httpx2.ReadTimeout("private detail"), "provider_timeout"),
    (httpx2.ConnectError("private detail"), "provider_network"),
])
def test_transport_failures(client, requests_to_gemini, failure, code):
    calls, outcome, _ = requests_to_gemini
    outcome.side_effect = failure
    response = client.post("/api/chat", json={"prompt": "hello"})
    assert response.json["error"]["code"] == code
    assert b"private detail" not in response.data
    assert len(calls) == 1


@pytest.mark.parametrize(("enabled", "key", "code"), [
    (False, "fixture-key", "disabled"), (True, "", "missing_key"),
])
def test_generation_off(enabled, key, code, requests_to_gemini):
    client = create_app({"AI_ENABLED": enabled, "GEMINI_API_KEY": key}).test_client()
    assert client.get("/api/health").json["generation"] == "disabled"
    assert client.post("/api/chat", json={"prompt": "hello"}).json["error"]["code"] == code
    assert requests_to_gemini[0] == []


def test_usage_unknowns_do_not_turn_into_reported_zeros():
    from google.genai.types import GenerateContentResponseUsageMetadata

    assert usage_for(MODEL, None)["estimated_usd"] is None
    metadata = GenerateContentResponseUsageMetadata(
        prompt_token_count=100, candidates_token_count=20, total_token_count=120,
    )
    usage = usage_for(MODEL, metadata)
    assert usage["estimated_usd"] == pytest.approx(.00008)
    assert usage["estimate_basis"] == "uncached_upper_estimate"
    assert usage["thinking"] is None and usage["cached"] is None
    assert usage_for("different-model", metadata)["estimated_usd"] is None
    metadata.total_token_count = 121
    assert usage_for(MODEL, metadata)["estimated_usd"] is None
