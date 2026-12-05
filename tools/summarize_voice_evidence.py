"""Recompute archived timing-only CSV; no network or hardware dependencies."""
import csv
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path


def summarize(path):
    groups = defaultdict(list)
    phone = defaultdict(list)
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        value = float(row["e2e_ms"])
        if not math.isfinite(value) or value < 0:
            raise ValueError("Invalid E2E duration")
        groups[row["cohort"]].append(value)
        if row["cohort"] in ("conversation_20260731", "conversation_20260803"):
            value = row["phone_received_to_play_start_ms"]
            if value:
                phone[row["cohort"].removeprefix("conversation_")].append(float(value))
    result = {}
    for cohort, values in groups.items():
        result[cohort] = dict(n=len(values), mean_ms=statistics.mean(values),
                              median_ms=statistics.median(values),
                              minimum_ms=min(values), maximum_ms=max(values))
    result["phone_playback_segment"] = {
        date: dict(n=len(values), mean_ms=statistics.mean(values))
        for date, values in phone.items()
    }
    baseline = result["baseline_conversation"]["mean_ms"]
    final = result["conversation_20260805"]["mean_ms"]
    result["conversation_reduction_percent"] = 100 * (1 - final / baseline)
    result["baseline_to_final_ratio"] = baseline / final
    return result, len(rows)


def check(actual, expected, location="summary"):
    if isinstance(expected, dict):
        if actual.keys() != expected.keys():
            raise ValueError(f"Different keys at {location}")
        for key in expected:
            check(actual[key], expected[key], f"{location}.{key}")
    elif not math.isclose(actual, expected, rel_tol=1e-10, abs_tol=1e-8):
        raise ValueError(f"Summary mismatch at {location}: {actual} != {expected}")


if __name__ == "__main__":
    base = Path(__file__).resolve().parents[1] / "docs/evidence/voice-latency"
    actual, count = summarize(base / "metrics.csv")
    expected = json.loads((base / "summary.json").read_text(encoding="utf-8"))
    check(actual, expected)
    print(json.dumps(dict(records=count, verified=True, **actual), indent=2))
