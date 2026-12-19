"""Compare reports from two EventKit backend or engine implementations."""

import argparse
import json
from pathlib import Path


def display(value):
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def table(left, right, rows):
    print(f"| Metric | {left['implementation']} | {right['implementation']} |")
    print("|---|---:|---:|")
    for metric, before, after in rows:
        print(f"| {metric} | {display(before)} | {display(after)} |")


def engine(left, right):
    for key in ("schema_version", "fixture_sha256", "case", "iterations", "warmup"):
        if left[key] != right[key]:
            raise ValueError(f"Different engine inputs or run settings ({key})")
    if left["result"] != right["result"]:
        raise ValueError(
            "The engine implementations produced different recommendation results"
        )
    table(
        left,
        right,
        [
            *(
                (
                    f"Engine {p} latency (ms)",
                    left["latency_ms"][p],
                    right["latency_ms"][p],
                )
                for p in ("p50", "p95", "p99")
            ),
            ("CPU seconds", left["cpu_seconds"], right["cpu_seconds"]),
            ("Peak RSS (bytes)", left["peak_rss_bytes"], right["peak_rss_bytes"]),
        ],
    )


def http(left, right):
    keys = (
        "schema_version",
        "scenario",
        "profile",
        "dataset",
        "max_in_flight",
        "warmup_seconds",
        "customer_sessions",
        "dataset_manifest_sha256",
        "postgres_waits_sampling",
        "config",
    )
    for key in keys:
        if left[key] != right[key]:
            raise ValueError(f"Different HTTP workloads or run settings ({key})")
    stages = ("name", "target_arrivals_per_second", "duration_seconds")

    def signature(report):
        return [[step[key] for key in stages] for step in report["stages"]]

    if signature(left) != signature(right):
        raise ValueError("Different HTTP stage names, rates or durations")
    stable = "max_stable_target_arrivals_per_second"
    summary = [("Maximum stable workflow arrivals/s", left[stable], right[stable])]
    if "recovery_seconds" in left or "recovery_seconds" in right:
        summary.append(
            (
                "Recovery after spike (s)",
                left.get("recovery_seconds"),
                right.get("recovery_seconds"),
            )
        )
    table(left, right, summary)
    for before, after in zip(left["stages"], right["stages"], strict=True):
        print(
            f"\n{before['name']} ({before['target_arrivals_per_second']:g} workflow arrivals/s)\n"
        )
        rows = [
            (
                "Accepted HTTP requests/s",
                before["accepted_per_second"],
                after["accepted_per_second"],
            ),
            ("HTTP error ratio", before["http_error_ratio"], after["http_error_ratio"]),
            (
                "Arrival failure ratio",
                before["arrival_failure_ratio"],
                after["arrival_failure_ratio"],
            ),
        ]
        for operation in sorted(
            before["operations"].keys() | after["operations"].keys()
        ):
            first = (
                before["operations"].get(operation, {}).get("accepted_latency_ms") or {}
            )
            second = (
                after["operations"].get(operation, {}).get("accepted_latency_ms") or {}
            )
            rows.extend(
                (f"{operation} {p} latency (ms)", first.get(p), second.get(p))
                for p in ("p50", "p95", "p99")
            )
        for resource in sorted(before["resources"].keys() | after["resources"].keys()):
            first = before["resources"].get(resource, {})
            second = after["resources"].get(resource, {})
            rows.extend(
                (f"{resource} {metric}", first.get(metric), second.get(metric))
                for metric in (
                    "cpu_percent_mean",
                    "cpu_percent_peak",
                    "memory_bytes_mean",
                    "memory_bytes_peak",
                    "estimated_cpu_seconds_per_1000_accepted",
                )
            )
        table(left, right, rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    try:
        left, right = (
            json.loads(path.read_text(encoding="utf-8"))
            for path in (args.baseline, args.candidate)
        )
        if ("fixture_sha256" in left) != ("fixture_sha256" in right):
            raise ValueError("Compare two HTTP reports or two engine reports")
        (engine if "fixture_sha256" in left else http)(left, right)
    except (OSError, KeyError, ValueError) as exc:
        parser.exit(2, f"Comparison failed: {exc}\n")


if __name__ == "__main__":
    main()
