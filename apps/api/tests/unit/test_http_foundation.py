from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from support_assistant.container import Container
from support_assistant.domain.errors import NotFound, RateLimited
from support_assistant.entrypoints.http.app import create_app


def test_liveness(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_responses_carry_request_id_and_security_headers(client: TestClient) -> None:
    response = client.get("/healthz")
    assert len(response.headers["x-request-id"]) >= 8
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"


def test_valid_incoming_request_id_is_echoed(client: TestClient) -> None:
    response = client.get("/healthz", headers={"X-Request-ID": "abc12345-trace"})
    assert response.headers["x-request-id"] == "abc12345-trace"


def test_malformed_request_id_is_replaced(client: TestClient) -> None:
    response = client.get("/healthz", headers={"X-Request-ID": "bad id!\t"})
    assert response.headers["x-request-id"] != "bad id!\t"


def test_readiness_reports_failing_check(settings: object, client: TestClient) -> None:
    container: Container = client.app.state.container  # type: ignore[attr-defined]
    container.readiness_checks["database"] = lambda: False
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json() == {"status": "degraded", "checks": {"database": False}}


def test_readiness_ok_without_checks(client: TestClient) -> None:
    assert client.get("/readyz").status_code == 200


def _app_raising(container: Container, error: Exception) -> TestClient:
    app: FastAPI = create_app(container)

    @app.get("/boom")
    def boom() -> None:
        raise error

    return TestClient(app, raise_server_exceptions=False)


def test_domain_error_becomes_problem_details(client: TestClient) -> None:
    container: Container = client.app.state.container  # type: ignore[attr-defined]
    response = _app_raising(container, NotFound("no such thing")).get("/boom")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["code"] == "not_found"
    assert body["detail"] == "no such thing"
    assert body["request_id"] == response.headers["x-request-id"]


def test_rate_limited_error_sets_retry_after(client: TestClient) -> None:
    container: Container = client.app.state.container  # type: ignore[attr-defined]
    response = _app_raising(container, RateLimited("slow down")).get("/boom")
    assert response.status_code == 429
    assert response.headers["retry-after"] == "60"


def test_unexpected_error_does_not_leak_details(client: TestClient) -> None:
    container: Container = client.app.state.container  # type: ignore[attr-defined]
    response = _app_raising(container, RuntimeError("secret internals")).get("/boom")
    assert response.status_code == 500
    assert "secret internals" not in response.text
    assert response.json()["code"] == "internal_error"


def test_unknown_route_is_problem_details(client: TestClient) -> None:
    response = client.get("/nope")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
