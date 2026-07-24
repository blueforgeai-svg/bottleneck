"""Instrumentation core: wraps OpenAI-compatible HTTP calls and records where
latency/cost actually goes (model wait vs. retries vs. backoff)."""

import functools
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import httpx

DEFAULT_STORAGE_PATH = ".bottleneck/events.jsonl"

# Rough size estimate for v1 -- 4 chars/token, no real tokenizer dependency.
_CHARS_PER_TOKEN = 4


def _estimate_tokens(char_count: int) -> int:
    return max(0, char_count // _CHARS_PER_TOKEN)


@dataclass
class CallEvent:
    timestamp: float
    model: Optional[str]
    latency_s: float
    retry_count: int
    retry_reasons: list = field(default_factory=list)
    backoff_s: float = 0.0
    wait_s: float = 0.0
    prompt_chars: int = 0
    response_chars: int = 0
    prompt_tokens_est: int = 0
    response_tokens_est: int = 0
    status_code: Optional[int] = None
    error: Optional[str] = None

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, line: str) -> "CallEvent":
        return cls(**json.loads(line))


def _classify_failure(resp: Optional[httpx.Response], exc: Optional[Exception]) -> Optional[str]:
    if exc is not None:
        if isinstance(exc, httpx.TimeoutException):
            return "timeout"
        return "error"
    if resp is None:
        return None
    if resp.status_code == 429:
        return "rate_limit"
    if 500 <= resp.status_code < 600:
        return "server_error"
    return None


def _prompt_chars(json_body: Optional[dict]) -> int:
    if not json_body:
        return 0
    messages = json_body.get("messages", [])
    total = 0
    for m in messages:
        content = m.get("content", "")
        if isinstance(content, str):
            total += len(content)
    return total


def _response_chars(resp: Optional[httpx.Response]) -> int:
    if resp is None:
        return 0
    try:
        data = resp.json()
    except Exception:
        return 0
    choices = data.get("choices", [])
    if not choices:
        return 0
    message = choices[0].get("message", {})
    content = message.get("content") or ""
    return len(content)


class Tracker:
    """Wraps OpenAI-compatible chat completion HTTP calls and records
    latency, retries, and backoff time to a local JSONL file.
    """

    def __init__(
        self,
        storage_path: str = DEFAULT_STORAGE_PATH,
        max_retries: int = 5,
        backoff_base: float = 0.5,
        backoff_max: float = 30.0,
    ):
        self.storage_path = Path(storage_path)
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max

    def _backoff_delay(self, attempt: int, resp: Optional[httpx.Response]) -> float:
        if resp is not None:
            retry_after = resp.headers.get("retry-after")
            if retry_after:
                try:
                    return float(retry_after)
                except ValueError:
                    pass
        return min(self.backoff_base * (2**attempt), self.backoff_max)

    def wrap(self, send: Callable[[], httpx.Response], *, model: Optional[str] = None,
             json_body: Optional[dict] = None, sleep: Callable[[float], None] = time.sleep) -> httpx.Response:
        """Call `send()` (a zero-arg function performing one httpx request),
        retrying on 429/5xx/timeout with backoff, and record a CallEvent.
        """
        start = time.monotonic()
        retry_count = 0
        retry_reasons = []
        backoff_s = 0.0
        resp = None
        error = None
        last_exc = None
        attempt = 0

        while True:
            try:
                resp = send()
                exc = None
            except httpx.TimeoutException as e:
                resp = None
                exc = e

            reason = _classify_failure(resp, exc)
            if reason is None:
                break

            retry_reasons.append(reason)
            retry_count += 1
            last_exc = exc

            if attempt >= self.max_retries:
                # Retries exhausted. A timeout has no response to hand back,
                # so re-raise it; a bad status code is returned as-is, same
                # as httpx's default (non-raising) behavior on 4xx/5xx.
                if exc is not None:
                    error = str(exc)
                break

            delay = self._backoff_delay(attempt, resp)
            backoff_s += delay
            sleep(delay)
            attempt += 1

        latency_s = time.monotonic() - start
        wait_s = max(0.0, latency_s - backoff_s)
        prompt_chars = _prompt_chars(json_body)
        response_chars = _response_chars(resp) if error is None else 0

        event = CallEvent(
            timestamp=time.time(),
            model=model or (json_body or {}).get("model"),
            latency_s=latency_s,
            retry_count=retry_count,
            retry_reasons=retry_reasons,
            backoff_s=backoff_s,
            wait_s=wait_s,
            prompt_chars=prompt_chars,
            response_chars=response_chars,
            prompt_tokens_est=_estimate_tokens(prompt_chars),
            response_tokens_est=_estimate_tokens(response_chars),
            status_code=resp.status_code if resp is not None else None,
            error=error,
        )
        self._write_event(event)

        if last_exc is not None and resp is None:
            raise last_exc
        return resp

    def request(self, client: httpx.Client, method: str, url: str, **kwargs) -> httpx.Response:
        """Convenience: track a single client.request(method, url, **kwargs) call."""
        return self.wrap(lambda: client.request(method, url, **kwargs), json_body=kwargs.get("json"))

    def track(self, model: Optional[str] = None):
        """Decorator: wraps a zero-arg function that performs one httpx call.

        Usage:
            @tracker.track(model="gpt-4o")
            def call():
                return client.post(url, json=payload)
        """

        def decorator(fn: Callable[[], httpx.Response]):
            @functools.wraps(fn)
            def wrapped(*args, **kwargs):
                return self.wrap(lambda: fn(*args, **kwargs), model=model)

            return wrapped

        return decorator

    def _write_event(self, event: CallEvent) -> None:
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.storage_path, "a", encoding="utf-8") as f:
            f.write(event.to_json() + "\n")
