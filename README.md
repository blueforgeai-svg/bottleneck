# bottleneck

Instruments OpenAI-compatible LLM API calls (OpenAI, NVIDIA NIM, Anthropic, OpenRouter) so you
can see where latency/cost actually goes -- model wait, retries, rate-limit backoff, or oversized
prompts -- instead of guessing "the model is slow."

Local-first: events are appended as JSON lines to `.bottleneck/events.jsonl`. No server, no
accounts.

## Install

```bash
pip install -e .
```

## Wrap a call

```python
import httpx
from bottleneck import Tracker

tracker = Tracker()  # writes to .bottleneck/events.jsonl by default
client = httpx.Client(base_url="https://api.openai.com")

payload = {"model": "gpt-4o", "messages": [{"role": "user", "content": "hi"}]}
resp = tracker.request(
    client,
    "POST",
    "/v1/chat/completions",
    headers={"Authorization": "Bearer ..."},
    json=payload,
)
```

`tracker.request` retries on `429`, `5xx`, and timeouts with exponential backoff (or the
`Retry-After` header if present), then records one event per call: latency, retry count/reason,
time spent in backoff vs. actual response wait, and prompt/response size (chars/4 as a token
estimate -- good enough for v1).

For calls you build yourself (e.g. via an SDK's underlying httpx client), use the decorator form:

```python
@tracker.track(model="claude-3-opus")
def call():
    return client.post("/v1/messages", json=payload)

resp = call()
```

## See the report

```bash
bottleneck report
```

```
Total calls: 5
p50 latency: 1.100s
p95 latency: 7.360s
Time lost to retry/backoff: 67.4%

Top 5 slowest calls:
  8.400s  model=gpt-4o  retries=3  reason=timeout
  3.200s  model=gpt-4o  retries=2  reason=rate_limit
  1.100s  model=claude-3-opus  retries=0  reason=none
  0.900s  model=claude-3-opus  retries=0  reason=none
  0.500s  model=gpt-4o  retries=0  reason=none
```

Use `bottleneck report --path <file>` to point at a different JSONL file.

## What's recorded per call

| Field | Meaning |
|---|---|
| `latency_s` | total wall-clock time for the call, including retries |
| `retry_count` / `retry_reasons` | number of retries and why (`rate_limit`, `server_error`, `timeout`) |
| `backoff_s` | time spent sleeping between retries |
| `wait_s` | time spent actually waiting on a response (`latency_s - backoff_s`) |
| `prompt_chars` / `response_chars` | raw character counts |
| `prompt_tokens_est` / `response_tokens_est` | `chars / 4`, a rough estimate, not a real tokenizer |

## Not in v1

No hosted dashboard, no monkeypatching/auto-instrumentation, no cost pricing tables, no
multi-language SDKs. See `.claude/agents/bottleneck-builder.md` for full product scope.
