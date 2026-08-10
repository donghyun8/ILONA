#!/usr/bin/env python3
"""voice_latency JSONL의 단계별 count/p50/p95를 출력한다."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path


DEFAULT_LOG = Path(
    "/home/orin/ilona-drowsy/logs/voice_latency_rest_run.jsonl"
)


def percentile(values: list[float], ratio: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * ratio
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_LOG
    if not path.is_file():
        print(f"지연 로그가 없습니다: {path}", file=sys.stderr)
        return 1

    records: list[dict] = []
    for line_number, raw_line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if not raw_line.strip():
            continue
        try:
            record = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            print(f"{path}:{line_number} JSON 오류: {exc}", file=sys.stderr)
            continue
        if isinstance(record, dict):
            records.append(record)

    samples: dict[str, list[float]] = {}
    conversation_turns: list[tuple[str, int | None]] = []
    for record in records:
        latency = record.get("latency")
        if isinstance(latency, dict):
            stages = latency.get("stages_ms")
            session_id = record.get("session_id")
            turn_index = record.get("turn_index")
            if isinstance(session_id, str):
                conversation_turns.append(
                    (
                        session_id,
                        int(turn_index) if isinstance(turn_index, int) else None,
                    )
                )
        else:
            stages = record.get("stages_ms")
        if not isinstance(stages, dict):
            continue
        for name, value in stages.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                samples.setdefault(name, []).append(float(value))

    print(f"log: {path}")
    print(f"completed turns: {len(records)}")
    if conversation_turns:
        print(f"conversation sessions: {len({item[0] for item in conversation_turns})}")
        turn_labels = ", ".join(
            f"{session[:8]}#{turn if turn is not None else '?'}"
            for session, turn in conversation_turns
        )
        print(f"conversation turns: {turn_labels}")
    print()
    print(f"{'stage':42} {'n':>4} {'mean':>10} {'p50':>10} {'p95':>10}")
    print("-" * 82)
    for name, values in samples.items():
        mean = sum(values) / len(values)
        print(
            f"{name:42} {len(values):4d} "
            f"{mean:10.1f} {percentile(values, 0.5):10.1f} "
            f"{percentile(values, 0.95):10.1f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
