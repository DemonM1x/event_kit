"""Python adapter for the portable EventKit recommendation-engine benchmark."""

import argparse
import hashlib
import json
import math
import sys
from dataclasses import asdict
from pathlib import Path
from statistics import mean
from time import perf_counter_ns, process_time_ns

from pydantic import TypeAdapter

from benchmarks.dataset import ROOT


def peak_rss_bytes():
    if sys.platform == "win32":
        from ctypes import Structure, byref, sizeof, windll
        from ctypes.wintypes import DWORD, HANDLE, WPARAM

        class Counters(Structure):
            _fields_ = [
                ("size", DWORD),
                ("page_faults", DWORD),
                ("peak_working_set", WPARAM),
                ("working_set", WPARAM),
                ("remainder", WPARAM * 6),
            ]

        counters = Counters()
        counters.size = sizeof(counters)
        handle = windll.kernel32.GetCurrentProcess
        handle.restype = HANDLE
        if windll.psapi.GetProcessMemoryInfo(
            HANDLE(handle()), byref(counters), counters.size
        ):
            return counters.peak_working_set
        return None

    import resource

    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return value if sys.platform == "darwin" else value * 1024


def benchmark(fixture, iterations, warmup):
    # Resolve the current repository backend without installing it as a distribution.
    sys.path.insert(0, str(ROOT / "backend"))
    from app.recommendation_engine.config import EngineConfig, RulesConfig
    from app.recommendation_engine.engine import format_algorithm_version, generate
    from app.recommendation_engine.requirements import rules_from_config
    from app.recommendation_engine.types import RecommendationInput

    raw = fixture.read_bytes()
    data = json.loads(raw)
    if data["schema_version"] != 1:
        raise ValueError("Unsupported engine fixture schema version")
    config = EngineConfig.model_validate_json(json.dumps(data["engine_config"]))
    inputs = TypeAdapter(RecommendationInput).validate_python(
        data
        | {
            "rules": rules_from_config(
                RulesConfig.model_validate_json(json.dumps(data["rules_config"]))
            ),
            "algorithm_version": format_algorithm_version(config),
        }
    )
    for _ in range(warmup):
        generate(inputs, config=config)

    latency = []
    cpu_start = process_time_ns()
    for _ in range(iterations):
        start = perf_counter_ns()
        result = generate(inputs, config=config)
        latency.append((perf_counter_ns() - start) / 1_000_000)
    cpu_seconds = (process_time_ns() - cpu_start) / 1_000_000_000
    latency.sort()
    if bool(result.bundles) != (data["case"] != "no-match"):
        raise ValueError("Unexpected recommendation result for this fixture")
    return {
        "schema_version": 1,
        "implementation": "python",
        "case": data["case"],
        "fixture_sha256": hashlib.sha256(raw).hexdigest(),
        "iterations": iterations,
        "warmup": warmup,
        "latency_ms": {
            "mean": mean(latency),
            "max": latency[-1],
            **{
                f"p{p}": latency[math.ceil(iterations * p / 100) - 1]
                for p in (50, 95, 99)
            },
        },
        "cpu_seconds": cpu_seconds,
        "peak_rss_bytes": peak_rss_bytes(),
        "result": asdict(result),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--iterations", type=int, default=20)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.iterations < 1 or args.warmup < 0:
        parser.error("iterations must be positive and warmup nonnegative")
    if args.output.exists():
        parser.error(f"output already exists: {args.output}")
    try:
        report = benchmark(args.fixture, args.iterations, args.warmup)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as file:
            json.dump(
                report, file, default=str, ensure_ascii=False, indent=2, allow_nan=False
            )
            file.write("\n")
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(2, f"Engine benchmark failed: {exc}\n")


if __name__ == "__main__":
    main()
