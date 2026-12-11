"""
Isolated OpenAI-compatible API Gateway ASGI application.
Runs on its OWN dedicated port (API_PORT, e.g. 18092) and exposes ONLY inference endpoints:
  - GET  /health
  - GET  /v1/models
  - ANY  /v1/{path:path}  (streaming-capable reverse proxy to internal SSH tunnel)

ZERO admin routes or web console assets exist on this port.
"""

from __future__ import annotations

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from backend.controller import INTERNAL_TUNNEL_PORT, controller

gateway_app = FastAPI(
    title="Colab Qwen4 OpenAI API Gateway",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

gateway_app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

UPSTREAM_BASE = f"http://127.0.0.1:{INTERNAL_TUNNEL_PORT}"


def _verify_api_key(request: Request) -> None:
    expected = controller.config.api_key.strip()
    if not expected:
        return
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else request.headers.get("x-api-key", "").strip()
    if token != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


@gateway_app.get("/health")
async def gateway_health():
    if not controller.state.service_accepting_traffic:
        return JSONResponse(
            status_code=503,
            content={"status": "paused_or_stopped", "phase": controller.state.phase},
        )
    ok = await controller._probe_tunnel_health()
    if not ok:
        return JSONResponse(
            status_code=503,
            content={"status": "upstream_unavailable", "phase": controller.state.phase},
        )
    return {"status": "ok", "model": controller.state.deploy_summary.get("quant", controller.config.quant)}


@gateway_app.api_route("/v1/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
async def proxy_openai_v1(path: str, request: Request):
    _verify_api_key(request)

    if not controller.state.service_accepting_traffic:
        return JSONResponse(
            status_code=503,
            content={
                "error": {
                    "message": f"Inference service is currently '{controller.state.phase}'. Start or resume it from the Admin Console.",
                    "type": "service_unavailable",
                }
            },
        )

    controller.mark_api_activity()
    target_url = f"{UPSTREAM_BASE}/v1/{path}"
    if request.url.query:
        target_url += f"?{request.url.query}"

    body = await request.body()
    fwd_headers = {
        k: v
        for k, v in request.headers.items()
        if k.lower() not in ("host", "content-length", "connection", "authorization")
    }

    client = httpx.AsyncClient(timeout=httpx.Timeout(connect=10.0, read=600.0, write=60.0, pool=10.0))
    try:
        req = client.build_request(
            method=request.method,
            url=target_url,
            headers=fwd_headers,
            content=body,
        )
        upstream_resp = await client.send(req, stream=True)
    except httpx.RequestError as exc:
        await client.aclose()
        return JSONResponse(
            status_code=502,
            content={
                "error": {
                    "message": f"Failed to reach Colab inference tunnel: {exc}",
                    "type": "upstream_connection_error",
                }
            },
        )

    async def _stream_body():
        try:
            async for chunk in upstream_resp.aiter_raw():
                yield chunk
        finally:
            await upstream_resp.aclose()
            await client.aclose()

    resp_headers = {
        k: v
        for k, v in upstream_resp.headers.items()
        if k.lower() not in ("content-length", "transfer-encoding", "connection", "content-encoding")
    }
    return StreamingResponse(
        _stream_body(),
        status_code=upstream_resp.status_code,
        headers=resp_headers,
        media_type=upstream_resp.headers.get("content-type"),
    )
