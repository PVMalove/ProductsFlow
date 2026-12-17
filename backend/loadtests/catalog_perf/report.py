"""Print comparable per-run statistics without mixing in profiler overhead."""

import json
import sys
from pathlib import Path
from statistics import median


def read_run(path: Path) -> dict[str, float]:
    process = json.loads(path.read_text())
    load = json.loads(path.with_name(path.stem + "-k6.json").read_text())
    if load["checks"] != 1 or load["errors"]:
        raise ValueError(f"Failed HTTP checks in {path}")
    sql = [
        line.split("|", 3)
        for line in path.with_name(path.stem + "-sql.txt").read_text().splitlines()
    ]
    count = load["requests"]
    statements = sum(int(row[0]) for row in sql)
    if not statements or not count:
        raise ValueError(f"Missing measurements in {path}")
    return {
        "requests": count,
        "rps": load["rps"],
        "p50_ms": load["duration_ms"]["p(50)"],
        "p95_ms": load["duration_ms"]["p(95)"],
        "p99_ms": load["duration_ms"]["p(99)"],
        "cpu_ms_per_request": process["cpu"] * 1000 / count,
        "rss_start_mib": process["rss_start"] / 1024,
        "rss_peak_mib": process["rss_peak"] / 1024,
        "rss_end_mib": process["rss_end"] / 1024,
        "gc_ms_per_1000": process["gc_ms"] * 1000 / count,
        "gc_worst_ms": process["gc_max_ms"],
        "gc_objects_per_request": process["gc_collected"] / count,
        "rx_bytes_per_request": process["rx"] / count,
        "tx_bytes_per_request": process["tx"] / count,
        "client_rx_bytes_per_request": load["client_rx"] / count,
        "tcp_retransmits": process["tcp_retransmits"],
        "sql_per_request": statements / count,
        "sql_mean_ms": sum(int(row[0]) * float(row[1]) for row in sql) / statements,
    }


def summarize(directory: Path) -> dict[str, float]:
    runs = [
        read_run(p)
        for p in sorted(directory.glob("normal*.json"))
        if not p.stem.endswith(("-warmup", "-k6"))
    ]
    if not runs:
        raise ValueError(f"No normal runs in {directory}")
    return {key: median(row[key] for row in runs) for key in runs[0]}


if __name__ == "__main__":
    before, after = (summarize(Path(name)) for name in sys.argv[1:])
    print(f"{'median':28} {'before':>12} {'after':>12} {'change':>10}")
    for key, old in before.items():
        new = after[key]
        change = f"{new / old - 1:+.1%}" if old else "n/a"
        print(f"{key:28} {old:12.3f} {new:12.3f} {change:>10}")
