import json

import httpx

from bottleneck import Tracker


def test_tracker_records_retry_count_and_backoff(tmp_path):
    storage_path = tmp_path / "events.jsonl"
    tracker = Tracker(storage_path=str(storage_path), backoff_base=1.0)

    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"retry-after": "2"}, json={"error": "rate limited"})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "hello world"}}],
            },
        )

    transport = httpx.MockTransport(handler)
    sleeps = []

    with httpx.Client(transport=transport, base_url="https://example.test") as client:
        payload = {"model": "gpt-4o", "messages": [{"role": "user", "content": "hi there"}]}
        resp = tracker.request(
            client,
            "POST",
            "/v1/chat/completions",
            json=payload,
        )

    assert resp.status_code == 200
    assert calls["n"] == 2

    lines = storage_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    event = json.loads(lines[0])

    assert event["retry_count"] == 1
    assert event["retry_reasons"] == ["rate_limit"]
    assert event["backoff_s"] == 2.0
    assert event["status_code"] == 200
    assert event["model"] == "gpt-4o"
    assert event["prompt_chars"] == len("hi there")
    assert event["response_chars"] == len("hello world")
    assert event["latency_s"] >= event["backoff_s"]


def test_tracker_wrap_decorator_no_retries(tmp_path):
    storage_path = tmp_path / "events.jsonl"
    tracker = Tracker(storage_path=str(storage_path))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport, base_url="https://example.test")

    @tracker.track(model="claude-3")
    def call():
        return client.post("/v1/messages", json={"model": "claude-3", "messages": []})

    resp = call()
    assert resp.status_code == 200

    lines = storage_path.read_text(encoding="utf-8").strip().splitlines()
    event = json.loads(lines[0])
    assert event["retry_count"] == 0
    assert event["backoff_s"] == 0.0
    assert event["model"] == "claude-3"

    client.close()


def test_tracker_exhausts_retries_and_raises(tmp_path):
    storage_path = tmp_path / "events.jsonl"
    tracker = Tracker(storage_path=str(storage_path), max_retries=2, backoff_base=0.01)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    transport = httpx.MockTransport(handler)

    with httpx.Client(transport=transport, base_url="https://example.test") as client:
        resp = tracker.request(client, "POST", "/v1/chat/completions", json={"model": "m", "messages": []})

    assert resp.status_code == 500

    lines = storage_path.read_text(encoding="utf-8").strip().splitlines()
    event = json.loads(lines[0])
    assert event["retry_count"] == 3  # initial failure + 2 retries all failed
    assert event["retry_reasons"] == ["server_error", "server_error", "server_error"]
    assert event["error"] is None
    assert event["status_code"] == 500
