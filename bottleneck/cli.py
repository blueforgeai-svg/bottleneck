"""`bottleneck report` -- reads events.jsonl and prints where the time went."""

import argparse
import sys
from pathlib import Path

from .tracker import DEFAULT_STORAGE_PATH, CallEvent


def _percentile(sorted_values, pct: float) -> float:
    if not sorted_values:
        return 0.0
    k = (len(sorted_values) - 1) * pct
    f = int(k)
    c = min(f + 1, len(sorted_values) - 1)
    if f == c:
        return sorted_values[f]
    return sorted_values[f] + (sorted_values[c] - sorted_values[f]) * (k - f)


def load_events(path: Path):
    events = []
    if not path.exists():
        return events
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                events.append(CallEvent.from_json(line))
    return events


def format_report(events) -> str:
    if not events:
        return "No events recorded yet."

    latencies = sorted(e.latency_s for e in events)
    p50 = _percentile(latencies, 0.50)
    p95 = _percentile(latencies, 0.95)

    total_latency = sum(e.latency_s for e in events)
    total_backoff = sum(e.backoff_s for e in events)
    pct_lost = (total_backoff / total_latency * 100) if total_latency > 0 else 0.0

    slowest = sorted(events, key=lambda e: e.latency_s, reverse=True)[:5]

    lines = []
    lines.append(f"Total calls: {len(events)}")
    lines.append(f"p50 latency: {p50:.3f}s")
    lines.append(f"p95 latency: {p95:.3f}s")
    lines.append(f"Time lost to retry/backoff: {pct_lost:.1f}%")
    lines.append("")
    lines.append("Top 5 slowest calls:")
    for e in slowest:
        reason = e.retry_reasons[-1] if e.retry_reasons else "none"
        model = e.model or "unknown"
        lines.append(
            f"  {e.latency_s:.3f}s  model={model}  retries={e.retry_count}  reason={reason}"
        )
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="bottleneck", description="LLM call bottleneck diagnostics")
    subparsers = parser.add_subparsers(dest="command", required=True)

    report_parser = subparsers.add_parser("report", help="Summarize recorded events")
    report_parser.add_argument(
        "--path",
        default=DEFAULT_STORAGE_PATH,
        help=f"Path to events JSONL file (default: {DEFAULT_STORAGE_PATH})",
    )

    args = parser.parse_args(argv)

    if args.command == "report":
        events = load_events(Path(args.path))
        print(format_report(events))
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
