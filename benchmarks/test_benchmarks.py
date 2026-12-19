import asyncio
import json

import httpx
import pytest

from benchmarks import metrics
from benchmarks.run import CONFIG, Stage, drain, execute, load_json
from benchmarks.workloads import APIClient, Session, Workloads


def test_recovery_requires_healthy_windows_through_the_end(monkeypatch):
    start = 10
    phase = metrics.PhaseMetrics(start, 5)
    for offset, accepted in ((1, True), (6, False), (11, True), (16, True)):
        sent = start + offset
        monkeypatch.setattr(metrics, "perf_counter", lambda: sent + 0.01)
        phase.record("healthLive", "200" if accepted else "503", sent, accepted)
        phase.workflow("health", "ok" if accepted else "error", sent, accepted)
    thresholds = load_json(CONFIG)["thresholds"]
    assert phase.recovery_seconds(20, thresholds) == 10
    phase.drop("max_in_flight", start + 17)
    assert phase.recovery_seconds(20, thresholds) is None


@pytest.mark.asyncio
async def test_open_loop_records_expected_and_failed_http_outcomes():
    outcomes = iter((200, 429, 503, "timeout", 200, 200))

    def handle(request):
        assert request.url.path == "/health/live"
        outcome = next(outcomes)
        if outcome == "timeout":
            raise httpx.ReadTimeout("test timeout", request=request)
        return httpx.Response(outcome, json={"status": "ok"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        api = APIClient(client, "http://localhost", "http://localhost", "", 1, 60)
        pending = set()
        config = load_json(CONFIG)
        phase = await execute(
            Workloads(api, {}), "health", Stage("test", 20, 0.3), config, 32, pending
        )
        await drain(pending)
    stats = phase.summarize(0.3, 0.3, 20, config["thresholds"], {})
    assert stats["offered_arrivals"] == 6
    assert stats["accepted"] == 3
    assert stats["outcomes"] == {"200": 3, "429": 1, "503": 1, "timeout": 1}
    assert stats["accepted_latency_ms"]["p99"] >= stats["accepted_latency_ms"]["p50"]
    assert not stats["passed"]


@pytest.mark.asyncio
async def test_capacity_limited_arrivals_are_dropped_instead_of_queued():
    release = asyncio.Event()

    async def handle(request):
        await release.wait()
        return httpx.Response(200, json={"status": "ok"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        api = APIClient(client, "http://localhost", "http://localhost", "", 3, 60)
        pending = set()
        phase = await execute(
            Workloads(api, {}),
            "health",
            Stage("test", 20, 0.3),
            load_json(CONFIG),
            1,
            pending,
        )
        release.set()
        await drain(pending)
    assert phase.started == 1
    assert phase.peak_in_flight == 1
    assert phase.dropped["max_in_flight"] == 5


@pytest.mark.asyncio
async def test_failed_task_remains_available_to_drain_after_stage():
    release = asyncio.Event()

    class BrokenWorkload:
        async def run(self, *args):
            await release.wait()
            raise RuntimeError("benchmark task failed")

    pending = set()
    await execute(
        BrokenWorkload(),
        "health",
        Stage("test", 10, 0.1),
        load_json(CONFIG),
        1,
        pending,
    )
    release.set()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    with pytest.raises(RuntimeError, match="benchmark task failed"):
        await drain(pending)


@pytest.mark.asyncio
async def test_refresh_rotates_only_the_actors_own_cookie():
    counter = 0

    def handle(request):
        nonlocal counter
        path = request.url.path
        counter += 1
        if path.endswith("/csrf"):
            return httpx.Response(
                200,
                json={"csrf_token": f"csrf-{counter}"},
                headers={"Set-Cookie": f"csrf=csrf-{counter}; Path=/; HttpOnly"},
            )
        assert request.headers["x-csrf-token"] in request.headers["cookie"]
        if path.endswith("/refresh"):
            assert "refresh=refresh-2" in request.headers["cookie"]
        else:
            assert "refresh=" not in request.headers["cookie"]
        return httpx.Response(
            200,
            json={"access_token": f"jwt-{counter}", "expires_in": 900},
            headers={
                "Set-Cookie": f"refresh=refresh-{counter}; Path=/api/v1/auth; HttpOnly"
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        api = APIClient(
            client, "http://localhost", "http://localhost", "synthetic", 1, 60
        )
        first = Session("first@example.com")
        second = Session("second@example.com")
        await api.csrf(first)
        await api.login(first)
        await api.csrf(first)
        await api.csrf(second)
        await api.login(second)
        await api.refresh(first)
    assert first.token == "jwt-6"
    assert second.token == "jwt-5"
    assert first.cookies.get("refresh") == "refresh-6"
    assert second.cookies.get("refresh") == "refresh-5"


@pytest.mark.asyncio
async def test_resource_sampler_parses_docker_stats(monkeypatch):
    async def docker(*args):
        return json.dumps(
            {"Name": "api", "CPUPerc": "150.00%", "MemUsage": "32MiB / 512MiB"}
        )

    monkeypatch.setattr(metrics, "docker", docker)
    monitor = metrics.DockerMonitor({"backend": "api"}, 1)
    await monitor.sample()
    timestamp = monitor.samples["backend"][0][0]
    result = monitor.summarize(timestamp - 1, timestamp + 1, 1000)["backend"]
    assert result["samples"] == 1
    assert result["memory_bytes_peak"] == 32 * 1024**2
    assert result["memory_limit_bytes"] == 512 * 1024**2
    assert result["estimated_cpu_seconds_per_1000_accepted"] == 3


@pytest.mark.asyncio
async def test_transaction_carries_versions_and_fresh_idempotency_keys():
    customer = Session("customer@example.com", token="customer")
    seller = Session("seller@example.com", token="seller", expires=float("inf"))
    keys = set()
    calls = []

    def handle(request):
        body = json.loads(request.content)
        path = request.url.path
        calls.append(path)
        if path == "/api/v1/events":
            assert request.headers["authorization"] == "Bearer customer"
            return httpx.Response(201, json={"id": "benchmark-event", "version": 1})
        if path.endswith("/benchmark-event"):
            assert body == {"guests_count": 71}
            assert request.headers["if-match"] == '"1"'
            return httpx.Response(200, json={"id": "benchmark-event", "version": 2})
        if path.endswith("/recommendation-runs") or path.endswith("/inquiries"):
            keys.add(request.headers["idempotency-key"])
        if path.endswith("/recommendation-runs"):
            assert body["venue_id"] == "benchmark-venue"
            return httpx.Response(
                201,
                json={"id": "run", "status": "ok", "bundles": [{"id": "bundle"}]},
            )
        if path.endswith("/inquiries"):
            assert body["run_id"] == "run" and body["bundle_id"] == "bundle"
            return httpx.Response(
                201,
                json={
                    "items": [{"id": "item", "company_id": "supplier", "version": 2}]
                },
            )
        assert path == "/api/v1/seller/inquiries/item/decision"
        assert request.headers["authorization"] == "Bearer seller"
        assert request.headers["if-match"] == '"2"'
        return httpx.Response(200, json={"status": "accepted"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        api = APIClient(client, "http://localhost", "http://localhost", "", 1, 60)
        workloads = Workloads(
            api,
            {
                "city": "moscow",
                "starts_at": "2030-03-15T07:00:00Z",
                "venue": "benchmark-venue",
                "supplier": "supplier",
            },
        )
        workloads.seller = seller
        await workloads.transaction(customer, None)
    assert len(calls) == 5
    assert len(keys) == 2
