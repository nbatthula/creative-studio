"""HTTP adapter tests using httpx.MockTransport. No network calls."""

from __future__ import annotations

import json

import httpx
import pytest

from studio.deps import NotionTaskSink, OpenAICompatibleImageGenerator


def test_openrouter_generator_posts_to_images_path():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["Authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"data": [{"b64_json": "QUJD"}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    gen = OpenAICompatibleImageGenerator(
        "k",
        "meta/muse-image-2",
        base_url="https://openrouter.ai/api/v1",
        path="/images",
        client=client,
    )

    assert gen.generate("a red bottle") == "QUJD"
    assert seen["url"] == "https://openrouter.ai/api/v1/images"
    assert seen["auth"] == "Bearer k"
    assert seen["body"]["model"] == "meta/muse-image-2"
    assert seen["body"]["prompt"] == "a red bottle"


def test_notion_sink_creates_one_page_per_task_with_due_date():
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"url": "https://notion.so/page"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    sink = NotionTaskSink("tok", "db123", client=client)
    location = sink.create_tasks(
        "cmp-1",
        [{"title": "Post launch", "owner": "pm", "days_from_start": 0, "due": "2027-03-01"}],
    )

    assert location == "https://notion.so/page"
    assert len(bodies) == 1
    body = bodies[0]
    assert body["parent"] == {"database_id": "db123"}
    assert body["properties"]["Name"]["title"][0]["text"]["content"] == "Post launch"
    assert body["properties"]["Due"] == {"date": {"start": "2027-03-01"}}
    assert body["properties"]["Campaign"]["rich_text"][0]["text"]["content"] == "cmp-1"


def test_gateway_retries_rate_limit_then_succeeds(monkeypatch):
    monkeypatch.setattr("studio.deps.time.sleep", lambda s: None)
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, text="slow down")
        return httpx.Response(200, json={"data": [{"b64_json": "QUJD"}]})

    gen = OpenAICompatibleImageGenerator("k", "m", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert gen.generate("x") == "QUJD"
    assert calls["n"] == 2


def test_client_error_is_not_retried(monkeypatch):
    monkeypatch.setattr("studio.deps.time.sleep", lambda s: None)
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(400, text="bad request")

    gen = OpenAICompatibleImageGenerator("k", "m", client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(RuntimeError):
        gen.generate("x")
    assert calls["n"] == 1


def test_network_error_retries_then_raises(monkeypatch):
    monkeypatch.setattr("studio.deps.time.sleep", lambda s: None)
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        raise httpx.ConnectError("down", request=request)

    gen = OpenAICompatibleImageGenerator("k", "m", client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(httpx.ConnectError):
        gen.generate("x")
    assert calls["n"] == 4
