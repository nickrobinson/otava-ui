#!/usr/bin/env python3
"""Generate realistic benchmark result CSVs for the local Otava instance.

Each series is a daily benchmark run with gaussian noise and a handful of
injected step changes (regressions and improvements) for Otava to detect.
"""
import csv
import hashlib
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data"
DAYS = 120
END = datetime(2026, 7, 21, 3, 0, 0, tzinfo=timezone.utc)

rng = random.Random(42)


def commit_hash(test: str, i: int) -> str:
    return hashlib.sha1(f"{test}-{i}".encode()).hexdigest()[:12]


def series(base: float, noise: float, steps: dict[int, float]) -> list[float]:
    """Step changes are multiplicative factors applied from the given index on."""
    level = base
    out = []
    for i in range(DAYS):
        if i in steps:
            level *= steps[i]
        out.append(max(0.0, rng.gauss(level, noise)))
    return out


def write_csv(name: str, metrics: dict[str, list[float]], decimals: dict[str, int]):
    path = OUT / f"{name}.csv"
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "commit", *metrics.keys()])
        for i in range(DAYS):
            t = END - timedelta(days=DAYS - 1 - i)
            row = [t.strftime("%Y-%m-%d %H:%M:%S +0000"), commit_hash(name, i)]
            for m, vals in metrics.items():
                row.append(f"{vals[i]:.{decimals.get(m, 2)}f}")
            w.writerow(row)
    print(f"wrote {path} ({DAYS} rows)")


# writes: batch insert benchmarks (time in ms, throughput in ops/s)
write_csv(
    "insert_batch_10",
    {
        "time_ms": series(61.0, 1.1, {18: 1.24, 55: 0.80, 96: 1.09}),
        "throughput": series(16400, 260, {18: 0.81, 55: 1.25, 96: 0.92}),
    },
    {"time_ms": 2, "throughput": 0},
)

write_csv(
    "insert_batch_100",
    {
        "time_ms": series(412.0, 6.5, {40: 0.62, 88: 1.15}),
        "throughput": series(24300, 380, {40: 1.61, 88: 0.87}),
    },
    {"time_ms": 1, "throughput": 0},
)

# reads: lookup / scan benchmarks
write_csv(
    "point_lookup",
    {
        "p50_us": series(84.0, 1.6, {70: 1.32}),
        "p99_us": series(340.0, 11.0, {70: 1.55, 102: 0.78}),
    },
    {"p50_us": 1, "p99_us": 1},
)

write_csv(
    "range_scan",
    {
        "time_ms": series(9.8, 0.22, {30: 0.86, 64: 0.91, 105: 1.18}),
        "rows_per_sec": series(1020000, 16000, {30: 1.16, 64: 1.10, 105: 0.85}),
    },
    {"time_ms": 2, "rows_per_sec": 0},
)

# a quiet one with a single improvement
write_csv(
    "startup",
    {
        "cold_start_ms": series(148.0, 3.2, {83: 0.71}),
    },
    {"cold_start_ms": 1},
)
