import json
import re
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from app.api.v1.routers.planned import ROUTES
from app.main import IMPLEMENTED_ENDPOINTS
from app.scripts.export_contract_fixtures import artifacts, json_schema
from app.scripts.export_openapi import ROOT, SNAPSHOT, snapshot


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def validate(schema, target, payload):
    validator = Draft202012Validator(
        {"components": schema["components"], **target},
        format_checker=FormatChecker(),
    )
    validator.validate(payload)


def test_routes_match_architecture_and_examples_validate():
    schema = load(SNAPSHOT)
    assert SNAPSHOT.read_text(encoding="utf-8") == snapshot()
    spec = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    endpoints = re.findall(
        r"^\| (GET|POST|PUT|PATCH|DELETE) (/[^ |]+) \| (\w+) \| ([PACS])\b", spec, re.M
    )
    expected = {
        (method.lower(), "/api/v1" + path): (name, role) for method, path, name, role in endpoints
    }
    assert len(expected) == 55
    actual = {
        (method, path): (operation["operationId"], operation["x-eventkit-roles"])
        for path, methods in schema["paths"].items()
        if path.startswith("/api/v1/")
        for method, operation in methods.items()
    }
    assert actual == expected
    assert set(schema["paths"]) - {path for _, path in expected} == {
        "/health/live",
        "/health/ready",
    }

    for path in artifacts():
        assert path.read_text(encoding="utf-8") == artifacts_cache[path]

    for methods in schema["paths"].values():
        for operation in methods.values():
            directory = ROOT / "contracts/examples" / operation["operationId"]
            meta = load(directory / "metadata.json")
            success = operation["responses"][str(meta["response"]["status"])]
            failure = operation["responses"][str(meta["error"]["status"])]
            target = json_schema(success)
            if target:
                validate(schema, target, load(directory / "response.json"))
            else:
                assert meta["response"]["status"] == 204
                assert not (directory / "response.json").exists()
            if "requestBody" in operation:
                validate(
                    schema, json_schema(operation["requestBody"]), load(directory / "request.json")
                )
            else:
                assert not (directory / "request.json").exists()
            validate(schema, json_schema(failure), load(directory / "error.json"))
            for parameter in operation.get("parameters", []):
                group = {"path": "path", "query": "query", "header": "headers"}[parameter["in"]]
                example = meta["request"][group].get(parameter["name"])
                if example is None:
                    assert not parameter["required"]
                else:
                    validate(schema, parameter["schema"], example)
            for name in success.get("headers", {}):
                assert name in meta["response"]["headers"]


artifacts_cache = artifacts()


def test_auth_headers_and_stubs_are_explicit():
    schema = load(SNAPSHOT)
    schemes = schema["components"]["securitySchemes"]
    assert schemes["HTTPBearer"]["scheme"] == "bearer"
    assert schemes["CsrfHeader"]["name"] == "X-CSRF-Token"
    assert schemes["RefreshCookie"]["in"] == "cookie"
    for route in ROUTES:
        operation = schema["paths"]["/api/v1" + route.path][route.method.lower()]
        assert operation["x-eventkit-status"] == (
            "implemented" if route.operation_id in IMPLEMENTED_ENDPOINTS else "planned"
        )
        assert operation["responses"]["503"]["description"] == "SERVICE_UNAVAILABLE"
        if route.role != "P":
            assert operation["security"] == [{"HTTPBearer": []}]
            assert "WWW-Authenticate" in operation["responses"]["401"]["headers"]
        if route.if_match:
            assert operation["responses"]["428"]["description"] == "PRECONDITION_REQUIRED"
        if route.csrf:
            assert all(
                {"CsrfHeader", "CsrfCookie"} <= item.keys() for item in operation["security"]
            )


async def test_every_planned_route_remains_unavailable(web):
    for route in ROUTES:
        if route.operation_id in IMPLEMENTED_ENDPOINTS:
            continue
        directory = ROOT / "contracts/examples" / route.operation_id
        body = load(directory / "request.json") if route.body else None
        meta = load(directory / "metadata.json")["request"]
        path = "/api/v1" + route.path.format(**meta["path"])
        kwargs = {"json": body} if route.body else {}
        response = await web.client.request(
            route.method, path, params=meta["query"], headers=meta["headers"], **kwargs
        )
        status, code = (
            (401, "UNAUTHENTICATED") if route.role == "S" else (503, "SERVICE_UNAVAILABLE")
        )
        assert response.status_code == status, (route.operation_id, response.json())
        assert response.json()["error"]["code"] == code
