"""EventKit load generator, independent of the target backend implementation."""

import argparse
import asyncio
import hashlib
import json
import math
import os
import re
import sys
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from urllib.parse import urlsplit

import httpx

from benchmarks import dataset
from benchmarks.metrics import DockerMonitor, PhaseMetrics
from benchmarks.workloads import (
    APIClient,
    PUBLIC,
    SCENARIOS,
    WorkloadError,
    Workloads,
    seed,
)

CONFIG = Path(__file__).with_name("profiles.json")


@dataclass(frozen=True)
class Stage:
    name: str
    rate: float
    seconds: float


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2, allow_nan=False)
        file.write("\n")


def validate_url(value, *, remote):
    url = urlsplit(value)
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or url.username
        or url.password
        or url.path not in {"", "/"}
        or url.query
        or url.fragment
    ):
        raise ValueError(
            "Use an http(s) origin, without credentials, path, query or fragment"
        )
    if not remote and url.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError(
            "Use a loopback target or explicitly select --allow-remote for a test stand"
        )
    return value.rstrip("/")


def plans(args, config):
    profile = config["profiles"][args.profile]
    duration = args.duration
    warmup = profile["warmup_seconds"] if args.warmup is None else args.warmup
    stages = [
        Stage(
            stage["name"],
            stage["rate"],
            stage["seconds"] if duration is None else duration,
        )
        for stage in profile["stages"]
    ]
    if args.rates:
        template = stages
        rates = [float(value) for value in args.rates.split(",")]
        stages = [
            Stage(
                template[index].name
                if len(rates) == len(template)
                else f"step-{index + 1}",
                rate,
                template[min(index, len(template) - 1)].seconds,
            )
            for index, rate in enumerate(rates)
        ]
    if args.profile == "idle" and (len(stages) != 1 or stages[0].rate != 0 or warmup):
        raise ValueError(
            "The idle profile must have one zero-rate stage and no warm-up"
        )
    if not math.isfinite(warmup) or warmup < 0:
        raise ValueError("Warm-up must be finite and nonnegative")
    for stage in stages:
        if (
            not math.isfinite(stage.seconds)
            or stage.seconds <= 0
            or not math.isfinite(stage.rate)
            or stage.rate < 0
            or (stage.rate != 0 and stage.rate * stage.seconds < 1)
        ):
            raise ValueError(
                "Stages need a positive duration and either zero rate or at least one arrival"
            )
    return warmup, stages


async def execute(workloads, scenario, stage, config, limit, pending):
    start = perf_counter()
    metrics = PhaseMetrics(start, config["trend_seconds"])
    sequence = config["mixed"] if scenario == "mixed" else [scenario]
    lag_limit = config["max_schedule_lag_ms"] / 1000
    failure = None

    def finished(task):
        nonlocal failure
        if not task.cancelled() and (error := task.exception()) is not None:
            # Keep failures visible to drain(), including across spike stages.
            failure = error
        else:
            pending.discard(task)

    async def iteration(task, index, actor):
        started = perf_counter()
        try:
            await workloads.run(task, index, actor, metrics)
        except WorkloadError as exc:
            metrics.workflow(task, str(exc), started, False)
        except (KeyError, ValueError, TypeError, IndexError, AttributeError):
            metrics.workflow(task, "unexpected response shape", started, False)
        else:
            metrics.workflow(task, "ok", started, True)
        finally:
            if actor is not None:
                workloads.actors.put_nowait(actor)

    for index in range(math.floor(stage.seconds * stage.rate)):
        due = start + index / stage.rate
        delay = due - perf_counter()
        if delay > 0:
            await asyncio.sleep(delay)
        if failure is not None:
            raise failure
        if perf_counter() - due > lag_limit:
            metrics.drop("scheduler_lag", due)
            continue
        if len(pending) >= limit:
            metrics.drop("max_in_flight", due)
            continue
        name = sequence[index % len(sequence)]
        actor = None
        if name not in PUBLIC:
            try:
                actor = workloads.actors.get_nowait()
            except asyncio.QueueEmpty:
                metrics.drop("no_available_customer", due)
                continue
        task = asyncio.create_task(iteration(name, index, actor))
        pending.add(task)
        task.add_done_callback(finished)
        metrics.started += 1
        metrics.peak_in_flight = max(metrics.peak_in_flight, len(pending))
    await asyncio.sleep(max(0, start + stage.seconds - perf_counter()))
    if failure is not None:
        raise failure
    return metrics


async def drain(pending):
    if pending:
        await asyncio.gather(*pending)
        pending.clear()


async def load_test(args, config, api):
    warmup, stages = plans(args, config)
    if args.profile == "spike":
        config = config | {"trend_seconds": config["spike_trend_seconds"]}
    manifest = load_json(args.manifest) if args.manifest else {}
    traffic = any(stage.rate for stage in stages)
    if traffic and args.scenario not in PUBLIC and not manifest:
        raise ValueError("This workload requires --manifest from the seed command")
    if manifest and manifest["schema_version"] != 1:
        raise ValueError("Unsupported dataset manifest schema version")
    if traffic and args.scenario == "recommend-heavy" and manifest["size"] != "large":
        raise ValueError("recommend-heavy requires a large dataset")
    workloads = Workloads(api, manifest)
    if traffic:
        await workloads.prepare(args.scenario)
    names = {
        key: value
        for key, value in {
            "backend": args.backend_container,
            "postgres": args.postgres_container,
        }.items()
        if value
    }
    if args.profile == "idle" and "backend" not in names:
        raise ValueError("Idle measurements require --backend-container")
    if args.postgres_waits and "postgres" not in names:
        raise ValueError("--postgres-waits requires --postgres-container")
    monitor = (
        DockerMonitor(names, config["resource_sample_seconds"], args.postgres_waits)
        if names
        else None
    )
    monitor_task = None
    runs = []
    pending = set()
    idle_rss = {}
    try:
        if monitor is not None:
            await monitor.sample()
            monitor_task = asyncio.create_task(monitor.poll())
        if warmup and traffic:
            await execute(
                workloads,
                args.scenario,
                Stage("warmup", stages[0].rate, warmup),
                config,
                args.max_in_flight,
                pending,
            )
            await drain(pending)
        for stage in stages:
            print(
                f"{stage.name}: {stage.rate:g} arrivals/s for {stage.seconds:g} s",
                flush=True,
            )
            metrics = await execute(
                workloads, args.scenario, stage, config, args.max_in_flight, pending
            )
            if args.profile != "spike":
                await drain(pending)
            runs.append((stage, metrics, perf_counter()))
            if monitor_task is not None and monitor_task.done():
                monitor_task.result()
        await drain(pending)
        if monitor is not None and args.profile == "idle":
            idle_rss = await monitor.idle_rss()
    finally:
        for task in pending:
            if not task.done():
                task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        if monitor_task is not None:
            monitor_task.cancel()
            with suppress(asyncio.CancelledError):
                await monitor_task
    results = []
    for stage, metrics, window_end in runs:
        resources = (
            monitor.summarize(
                metrics.start,
                window_end,
                metrics.total.accepted.count,
            )
            if monitor
            else {}
        )
        for label, rss in idle_rss.items():
            resources[label]["process_rss_sum_bytes"] = rss
        observed = max(window_end, metrics.finished_at) - metrics.start
        results.append(
            {"name": stage.name}
            | metrics.summarize(
                stage.seconds,
                observed,
                stage.rate,
                config["thresholds"],
                resources,
            )
        )
    passing = [
        stage
        for stage in results
        if stage["passed"] and stage["target_arrivals_per_second"]
    ]
    best = (
        max(
            passing, key=lambda stage: stage["target_arrivals_per_second"], default=None
        )
        if args.profile == "ramp"
        else None
    )
    report = {
        "schema_version": 1,
        "implementation": args.label,
        "created_at": datetime.now(UTC).isoformat(),
        "scenario": args.scenario,
        "profile": args.profile,
        "dataset": manifest.get("size"),
        "dataset_manifest_sha256": (
            hashlib.sha256(args.manifest.read_bytes()).hexdigest()
            if args.manifest
            else None
        ),
        "customer_sessions": len(manifest.get("customers", [])),
        "config": config,
        "postgres_waits_sampling": args.postgres_waits,
        "max_in_flight": args.max_in_flight,
        "warmup_seconds": warmup,
        "stable_stage": best["name"] if best else None,
        "max_stable_target_arrivals_per_second": best["target_arrivals_per_second"]
        if best
        else None,
        "stages": results,
    }
    if args.profile == "spike" and results[-1]["name"] == "recovery":
        stage, metrics, _ = runs[-1]
        report["recovery_seconds"] = metrics.recovery_seconds(
            stage.seconds, config["thresholds"]
        )
    save_json(args.output, report)
    for stage in results:
        latency = stage["accepted_latency_ms"]
        p95 = f"{latency['p95']:g} ms" if latency else "n/a"
        print(
            f"{stage['name']}: {stage['accepted_per_second']:g} accepted HTTP req/s, "
            f"p95 {p95}, {'pass' if stage['passed'] else ', '.join(stage['failed_slos'])}",
        )
    return (
        int(not passing)
        if args.profile == "ramp"
        else int(not all(s["passed"] for s in results))
    )


async def http_command(args):
    config = load_json(args.config)
    args.target = validate_url(args.target, remote=args.allow_remote)
    origin = validate_url(args.origin or args.target, remote=True)
    password = os.getenv("EVENTKIT_BENCH_PASSWORD", "")
    needs_password = args.command == "seed" or (
        args.scenario not in PUBLIC and args.profile != "idle"
    )
    if needs_password and not password:
        raise ValueError(
            "Set EVENTKIT_BENCH_PASSWORD to the synthetic account password"
        )
    limit = getattr(args, "max_in_flight", None)
    args.max_in_flight = config["max_in_flight"] if limit is None else limit
    if args.max_in_flight < 1:
        raise ValueError("--max-in-flight must be positive")
    if args.output.exists():
        raise FileExistsError(f"Output already exists: {args.output}")
    connections = args.max_in_flight * 2
    limits = httpx.Limits(
        max_connections=connections, max_keepalive_connections=connections
    )
    async with httpx.AsyncClient(
        limits=limits, timeout=None, trust_env=False
    ) as client:
        api = APIClient(
            client,
            args.target,
            origin,
            password,
            config["request_timeout_seconds"],
            config["csrf_refresh_seconds"],
        )
        await api.request("healthReady", "GET", "/health/ready")
        if args.command == "seed":
            if args.users < 1 or not re.fullmatch(r"[a-z0-9-]{1,24}", args.namespace):
                raise ValueError(
                    "Use a positive customer count and a lowercase namespace (1–24 characters)"
                )
            manifest = await seed(
                api, args.namespace, args.size, args.users, args.start_at
            )
            save_json(args.output, manifest)
            print(f"Seeded {args.size} catalog and {args.users} customer accounts")
            return 0
        return await load_test(args, config, api)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    seed_parser = commands.add_parser(
        "seed", help="Populate an empty benchmark database through the API"
    )
    run_parser = commands.add_parser("run", help="Measure the selected workload")
    fixture = commands.add_parser(
        "engine-fixture", help="Export portable input for an engine benchmark"
    )
    for command in (seed_parser, run_parser):
        command.add_argument("--target", required=True)
        command.add_argument("--origin")
        command.add_argument("--allow-remote", action="store_true")
        command.add_argument("--config", type=Path, default=CONFIG)
        command.add_argument("--output", type=Path, required=True)
    seed_parser.add_argument("--size", choices=dataset.SIZES, default="mvp")
    seed_parser.add_argument("--namespace", default="eventkit-bench")
    seed_parser.add_argument("--users", type=int, default=32)
    seed_parser.add_argument("--start-at")
    run_parser.add_argument("--label", required=True)
    run_parser.add_argument("--scenario", choices=SCENARIOS, default="health")
    run_parser.add_argument("--profile", default="smoke")
    run_parser.add_argument("--manifest", type=Path)
    run_parser.add_argument(
        "--rates", help="Comma-separated arrival rates, overriding the profile"
    )
    run_parser.add_argument(
        "--duration", type=float, help="Override the duration of every stage"
    )
    run_parser.add_argument("--warmup", type=float)
    run_parser.add_argument(
        "--max-in-flight",
        type=int,
        help="Maximum simultaneous workflows (default from --config)",
    )
    run_parser.add_argument("--backend-container")
    run_parser.add_argument("--postgres-container")
    run_parser.add_argument("--postgres-waits", action="store_true")
    fixture.add_argument(
        "--case", choices=("selected", "city", "heavy", "no-match"), required=True
    )
    fixture.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "engine-fixture":
            save_json(args.output, dataset.engine_fixture(args.case))
            return 0
        return asyncio.run(http_command(args))
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        WorkloadError,
        RuntimeError,
        TimeoutError,
    ) as exc:
        print(f"Benchmark failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
