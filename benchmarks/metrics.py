"""Bounded latency histograms and optional Docker resource sampling."""

import asyncio
import json
import math
import re
from collections import Counter, defaultdict
from statistics import mean
from time import perf_counter


class Latency:
    def __init__(self):
        self.buckets = Counter()
        self.count = 0
        self.total_us = 0
        self.max_us = 0

    def add(self, seconds):
        value = round(seconds * 1_000_000)
        # Preserve roughly seven significant bits, with microsecond resolution near zero.
        shift = max(0, value.bit_length() - 7)
        upper = (((value >> shift) + 1) << shift) - 1
        self.buckets[upper] += 1
        self.count += 1
        self.total_us += value
        self.max_us = max(self.max_us, value)

    def summary(self):
        if not self.count:
            return None
        accumulated = 0
        percentiles = iter((50, 95, 99))
        percentile = next(percentiles, None)
        result = {
            "mean": round(self.total_us / self.count / 1000, 3),
            "max": round(self.max_us / 1000, 3),
        }
        for value, count in sorted(self.buckets.items()):
            accumulated += count
            while percentile is not None and accumulated >= math.ceil(
                self.count * percentile / 100
            ):
                result[f"p{percentile}"] = min(value, self.max_us) / 1000
                percentile = next(percentiles, None)
        return result


class Operation:
    def __init__(self):
        self.statuses = Counter()
        self.all = Latency()
        self.accepted = Latency()

    def summary(self, seconds):
        return {
            "requests": self.all.count,
            "accepted": self.accepted.count,
            "requests_per_second": round(self.all.count / seconds, 3),
            "accepted_per_second": round(self.accepted.count / seconds, 3),
            "http_2xx_per_second": round(
                sum(
                    count
                    for status, count in self.statuses.items()
                    if status.startswith("2")
                )
                / seconds,
                3,
            ),
            "outcomes": dict(self.statuses),
            "latency_ms": self.all.summary(),
            "accepted_latency_ms": self.accepted.summary(),
        }


class PhaseMetrics:
    def __init__(self, start, trend_seconds):
        self.total = Operation()
        self.operations = defaultdict(Operation)
        self.workflows = defaultdict(Operation)
        self.trend = defaultdict(Operation)
        self.trend_operations = defaultdict(lambda: defaultdict(Operation))
        self.trend_arrivals = defaultdict(Counter)
        self.start = start
        self.trend_seconds = trend_seconds
        self.finished_at = start
        self.dropped = Counter()
        self.started = 0
        self.peak_in_flight = 0

    @staticmethod
    def _record(stats, status, elapsed, accepted):
        stats.statuses[status] += 1
        stats.all.add(elapsed)
        if accepted:
            stats.accepted.add(elapsed)

    def record(self, op, status, started, accepted):
        finished = perf_counter()
        elapsed = finished - started
        self._record(self.total, status, elapsed, accepted)
        self._record(self.operations[op], status, elapsed, accepted)
        bucket = int((started - self.start) / self.trend_seconds)
        self._record(self.trend[bucket], status, elapsed, accepted)
        self._record(self.trend_operations[bucket][op], status, elapsed, accepted)

    def workflow(self, name, status, started, accepted):
        self.finished_at = perf_counter()
        self._record(self.workflows[name], status, self.finished_at - started, accepted)
        bucket = int((started - self.start) / self.trend_seconds)
        self.trend_arrivals[bucket]["ok" if accepted else "failed"] += 1

    def drop(self, cause, scheduled_at):
        self.dropped[cause] += 1
        bucket = int((scheduled_at - self.start) / self.trend_seconds)
        self.trend_arrivals[bucket]["dropped"] += 1

    def recovery_seconds(self, seconds, thresholds):
        """Find the start of the final uninterrupted series of healthy windows."""
        windows = math.floor(seconds / self.trend_seconds)
        healthy_since = None
        for bucket in range(windows):
            arrivals = self.trend_arrivals[bucket]
            offered = arrivals.total()
            operations = self.trend_operations[bucket]
            healthy = (
                bool(offered and operations)
                and (arrivals["failed"] + arrivals["dropped"]) / offered
                <= thresholds["max_error_ratio"]
            )
            for name, stats in operations.items():
                latency = stats.accepted.summary()
                limit = thresholds["operations"].get(name, thresholds["default"])
                if latency is None or any(
                    latency[key] > limit[key] for key in ("p95", "p99")
                ):
                    healthy = False
            if not healthy:
                healthy_since = None
            elif healthy_since is None:
                healthy_since = bucket * self.trend_seconds
        return healthy_since

    def summarize(self, duration, observed, rate, thresholds, resource_stats):
        report = self.total.summary(observed)
        failures = self.total.all.count - self.total.accepted.count
        unsuccessful = sum(
            stats.all.count - stats.accepted.count for stats in self.workflows.values()
        )
        offered = self.started + sum(self.dropped.values())
        offer_failure_ratio = (
            (unsuccessful + sum(self.dropped.values())) / offered if offered else 0
        )
        http_failure_ratio = (
            failures / self.total.all.count if self.total.all.count else 0
        )
        operations = {
            key: value.summary(observed) for key, value in self.operations.items()
        }
        failed_slos = []
        if rate:
            if not self.total.accepted.count:
                failed_slos.append("no_accepted_requests")
            if http_failure_ratio > thresholds["max_error_ratio"]:
                failed_slos.append("http_error_ratio")
            if offer_failure_ratio > thresholds["max_error_ratio"]:
                failed_slos.append("arrival_failure_ratio")
            for name, stats in operations.items():
                latency = stats["accepted_latency_ms"]
                limit = thresholds["operations"].get(name, thresholds["default"])
                if latency is None or any(
                    latency[key] > limit[key] for key in ("p95", "p99")
                ):
                    failed_slos.append(f"{name}_latency")
        return report | {
            "passed": not failed_slos,
            "failed_slos": failed_slos,
            "duration_seconds": duration,
            "elapsed_with_drain_seconds": round(observed, 3),
            "target_arrivals_per_second": rate,
            "offered_arrivals": offered,
            "started_arrivals": self.started,
            "dropped_arrivals": dict(self.dropped),
            "peak_workflows_in_flight": self.peak_in_flight,
            "http_error_ratio": round(http_failure_ratio, 6),
            "arrival_failure_ratio": round(offer_failure_ratio, 6),
            "operations": operations,
            "workflows": {
                key: value.summary(observed) for key, value in self.workflows.items()
            },
            "http_trend": [
                {"offset_seconds": offset * self.trend_seconds}
                | bucket.summary(
                    min(
                        self.trend_seconds,
                        max(observed - offset * self.trend_seconds, 0.001),
                    )
                )
                for offset, bucket in sorted(self.trend.items())
            ],
            "resources": resource_stats,
        }


def memory_bytes(value):
    match = re.fullmatch(r"([0-9.]+)\s*([KMGT]?i?B)", value.strip())
    if match is None:
        raise ValueError(f"Unrecognized Docker memory unit: {value}")
    number, unit = match.groups()
    multiplier = 1024 if "i" in unit else 1000
    power = " KMGT".index(unit[0]) if unit != "B" else 0
    return round(float(number) * multiplier**power)


async def docker(*args):
    process = await asyncio.create_subprocess_exec(
        "docker",
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), timeout=15)
    except (TimeoutError, asyncio.CancelledError):
        if process.returncode is None:
            process.kill()
            await process.wait()
        raise
    if process.returncode:
        raise RuntimeError(f"docker {args[0]} failed for the requested containers")
    return stdout.decode("utf-8")


class DockerMonitor:
    def __init__(self, names, interval, postgres_waits=False):
        self.names = names
        self.interval = interval
        self.postgres_waits = postgres_waits
        self.samples = defaultdict(list)
        self.waits = []

    async def sample(self):
        containers = await docker(
            "stats", "--no-stream", "--format", "{{json .}}", *self.names.values()
        )
        rows = {
            row["Name"]: row
            for line in containers.splitlines()
            if (row := json.loads(line))
        }
        now = perf_counter()
        for label, name in self.names.items():
            row = rows[name]
            usage, _, limit = row["MemUsage"].partition("/")
            self.samples[label].append(
                (
                    now,
                    float(row["CPUPerc"].rstrip("%")),
                    memory_bytes(usage),
                    memory_bytes(limit),
                )
            )
        if self.postgres_waits:
            await self.sample_postgres()

    async def sample_postgres(self):
        query = """
            SELECT json_build_object(
                'connections', count(*),
                'active', count(*) FILTER (WHERE state = 'active'),
                'lock_waits', count(*) FILTER (WHERE wait_event_type = 'Lock'),
                'io_waits', count(*) FILTER (WHERE wait_event_type = 'IO')
            ) FROM pg_stat_activity
            WHERE datname = current_database() AND backend_type = 'client backend'
              AND pid <> pg_backend_pid()
        """
        output = await docker(
            "exec",
            self.names["postgres"],
            "sh",
            "-ec",
            'psql -XAt -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$1"',
            "benchmark",
            query,
        )
        self.waits.append((perf_counter(), json.loads(output)))

    async def poll(self):
        while True:
            await self.sample()
            await asyncio.sleep(self.interval)

    async def idle_rss(self):
        result = {}
        for label, name in self.names.items():
            try:
                lines = (await docker("top", name, "-eo", "rss")).splitlines()
                result[label] = (
                    sum(int(line.strip()) for line in lines[1:] if line.strip()) * 1024
                )
            except (RuntimeError, ValueError, TimeoutError):
                result[label] = None
        return result

    def summarize(self, start, end, accepted):
        result = {}
        for label, name in self.names.items():
            samples = [row for row in self.samples[label] if start <= row[0] <= end]
            if not samples:
                result[label] = {"container": name, "samples": 0}
                continue
            _, cpu, memory, limits = zip(*samples)
            cpu_seconds = mean(cpu) / 100 * (end - start)
            result[label] = {
                "container": name,
                "samples": len(samples),
                "cpu_percent_mean": round(mean(cpu), 3),
                "cpu_percent_peak": max(cpu),
                "memory_bytes_mean": round(mean(memory)),
                "memory_bytes_peak": max(memory),
                "memory_limit_bytes": limits[-1],
                "estimated_cpu_seconds": round(cpu_seconds, 6),
                "estimated_cpu_seconds_per_1000_accepted": (
                    round(cpu_seconds * 1000 / accepted, 6) if accepted else None
                ),
                "series": [
                    {
                        "offset_seconds": round(at - start, 3),
                        "cpu_percent": percent,
                        "memory_bytes": working_memory,
                    }
                    for at, percent, working_memory, _ in samples
                ],
            }
        if self.postgres_waits:
            result["postgres"]["activity_series"] = [
                {"offset_seconds": round(at - start, 3)} | snapshot
                for at, snapshot in self.waits
                if start <= at <= end
            ]
        return result
