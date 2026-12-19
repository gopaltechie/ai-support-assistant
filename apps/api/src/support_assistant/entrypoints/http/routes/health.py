from __future__ import annotations

import hmac

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from support_assistant import __version__
from support_assistant.adapters.telemetry.prometheus import CONTENT_TYPE
from support_assistant.entrypoints.http.deps import ContainerDep

router = APIRouter(tags=["health"])


class Liveness(BaseModel):
    status: str
    version: str


class Readiness(BaseModel):
    status: str
    checks: dict[str, bool]


@router.get("/healthz", response_model=Liveness)
def liveness() -> Liveness:
    return Liveness(status="ok", version=__version__)


@router.get("/metrics", include_in_schema=False)
def metrics(request: Request, container: ContainerDep) -> Response:
    """Prometheus scrape endpoint. Off unless METRICS_TOKEN is set; then Bearer-protected."""
    expected = container.settings.metrics_token
    supplied = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not expected:
        return Response(status_code=404)
    if not hmac.compare_digest(supplied.encode(), expected.encode()):
        return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
    return Response(container.telemetry.render(), media_type=CONTENT_TYPE)


@router.get("/readyz", response_model=Readiness, responses={503: {"model": Readiness}})
def readiness(container: ContainerDep) -> Readiness | JSONResponse:
    checks: dict[str, bool] = {}
    for name, check in container.readiness_checks.items():
        try:
            checks[name] = bool(check())
        except Exception:
            checks[name] = False
    ready = all(checks.values())
    body = Readiness(status="ready" if ready else "degraded", checks=checks)
    if ready:
        return body
    return JSONResponse(body.model_dump(), status_code=503)
