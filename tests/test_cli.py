from pathlib import Path

from bottleneck.cli import format_report, load_events

FIXTURE = Path(__file__).parent / "fixtures" / "sample_events.jsonl"


def test_format_report_against_fixture():
    events = load_events(FIXTURE)
    assert len(events) == 5

    report = format_report(events)

    assert "Total calls: 5" in report
    assert "p50 latency: 1.100s" in report
    assert "p95 latency: 7.360s" in report
    assert "Time lost to retry/backoff: 67.4%" in report
    assert "Top 5 slowest calls:" in report

    lines = report.splitlines()
    slow_lines = [l.strip() for l in lines if l.strip().startswith(tuple("0123456789"))]
    assert len(slow_lines) == 5
    # Slowest call first, with its retry reason surfaced.
    assert slow_lines[0].startswith("8.400s")
    assert "reason=timeout" in slow_lines[0]
    assert slow_lines[-1].startswith("0.500s")


def test_format_report_empty():
    assert format_report([]) == "No events recorded yet."


def test_load_events_missing_file(tmp_path):
    events = load_events(tmp_path / "does_not_exist.jsonl")
    assert events == []
