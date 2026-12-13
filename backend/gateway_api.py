"""
Isolated OpenAI-compatible Multi-Model API Gateway ASGI application.
Runs on its OWN dedicated port (API_PORT, e.g. 18092) and exposes ONLY inference endpoints:
  - GET  /health
  - GET  /v1/models
  - ANY  /v1/{path:path}  (streaming-capable multi-model reverse proxy to per-instance SSH tunnels)

Supports multi-API-key Bearer / X-API-Key authentication with per-key model access control.
ZERO admin routes or web console assets exist on this port.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from backend.controller import ApiKeyRecord, ModelInstance, controller

gateway_app = FastAPI(
    title="Colab LLM OpenAI API Gateway",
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


def _extract_token(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-api-key", "").strip()


def _authenticate(request: Request) -> tuple[ApiKeyRecord | None, JSONResponse | None]:
    token = _extract_token(request)
    try:
        rec = controller.verify_gateway_api_key(token)
        return rec, None
    except PermissionError as exc:
        return None, JSONResponse(
            status_code=401,
            content={
                "error": {
                    "message": str(exc),
                    "type": "authentication_error",
                    "code": "invalid_api_key",
                }
            },
        )


def _build_models_payload(key_record: ApiKeyRecord | None) -> dict[str, Any]:
    now_ts = int(time.time())
    data: list[dict[str, Any]] = []
    for inst in controller.get_running_instances():
        if not controller.check_key_model_access(key_record, inst):
            continue
        data.append(
            {
                "id": inst.model_alias,
                "object": "model",
                "created": now_ts,
                "owned_by": "colab-llm-panel",
                "meta": {
                    "instance_id": inst.id,
                    "name": inst.name,
                    "gpu": inst.runtime.active_gpu or inst.config.gpu,
                    "hf_repo": inst.config.hf_repo,
                    "quant": inst.runtime.deploy_summary.get("quant", inst.config.quant),
                    "ctx_size": inst.runtime.deploy_summary.get("ctx_size", inst.config.ctx_size),
                },
            }
        )
    return {"object": "list", "data": data}


@gateway_app.get("/health")
async def gateway_health():
    running = controller.get_running_instances()
    if not running:
        return JSONResponse(
            status_code=503,
            content={"status": "paused_or_stopped", "phase": controller.state.phase, "models": []},
        )

    models_status = []
    any_ok = False
    for inst in running:
        ok = await controller._probe_tunnel_health(inst)
        inst.runtime.remote_healthy = ok
        if ok:
            any_ok = True
        models_status.append(
            {
                "id": inst.model_alias,
                "instance_id": inst.id,
                "gpu": inst.runtime.active_gpu or inst.config.gpu,
                "healthy": ok,
            }
        )

    if not any_ok:
        return JSONResponse(
            status_code=503,
            content={"status": "upstream_unavailable", "phase": controller.state.phase, "models": models_status},
        )
    return {
        "status": "ok",
        "model": models_status[0]["id"],
        "models": models_status,
    }


@gateway_app.api_route("/v1/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
async def proxy_openai_v1(path: str, request: Request):
    if request.method == "OPTIONS":
        return JSONResponse(status_code=200, content={})

    t0 = time.perf_counter()
    clean_path = path.strip("/")
    req_path = f"/v1/{clean_path}" if clean_path else "/v1"

    key_record, auth_err = _authenticate(request)
    if auth_err is not None:
        if clean_path != "models":
            controller.record_request_metric(
                model="-",
                path=req_path,
                status_code=401,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                error="Invalid or missing API key",
            )
        return auth_err

    # Aggregate GET /v1/models across all running model instances authorized for this API key
    if request.method == "GET" and clean_path == "models":
        controller.record_api_key_usage(key_record)
        return JSONResponse(status_code=200, content=_build_models_payload(key_record))

    body = await request.body()
    parsed_body: dict[str, Any] | None = None
    requested_model: str | None = None
    is_stream_req = False
    if body and request.method in ("POST", "PUT", "PATCH"):
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict):
                parsed_body = parsed
                if isinstance(parsed.get("model"), str):
                    requested_model = parsed["model"]
                is_stream_req = bool(parsed.get("stream", False))
        except Exception:
            pass

    target_inst: ModelInstance | None
    target_inst, reason = controller.resolve_gateway_instance(requested_model)

    if target_inst is None:
        if reason == "no_running_models":
            controller.record_request_metric(
                model=requested_model or "-",
                path=req_path,
                status_code=503,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                api_key=key_record,
                stream=is_stream_req,
                error="No running inference models",
            )
            return JSONResponse(
                status_code=503,
                content={
                    "error": {
                        "message": f"No running inference models (current phase: '{controller.state.phase}'). Start or deploy a model from the Admin Console.",
                        "type": "service_unavailable",
                    }
                },
            )
        available = [
            i.model_alias
            for i in controller.get_running_instances()
            if controller.check_key_model_access(key_record, i)
        ]
        controller.record_request_metric(
            model=requested_model or "-",
            path=req_path,
            status_code=404,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            api_key=key_record,
            stream=is_stream_req,
            error=f"Model '{requested_model}' not running",
        )
        return JSONResponse(
            status_code=404,
            content={
                "error": {
                    "message": f"Model '{requested_model}' is not running. Available models: {available}",
                    "type": "invalid_request_error",
                    "code": "model_not_found",
                }
            },
        )

    if not controller.check_key_model_access(key_record, target_inst):
        controller.record_request_metric(
            model=target_inst.model_alias,
            instance_id=target_inst.id,
            path=req_path,
            status_code=403,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            api_key=key_record,
            stream=is_stream_req,
            error="API key not authorized for model",
        )
        return JSONResponse(
            status_code=403,
            content={
                "error": {
                    "message": f"API key is not authorized to access model '{target_inst.model_alias}'.",
                    "type": "permission_error",
                    "code": "model_not_allowed",
                }
            },
        )

    # Prevent Qwen4 / Jinja template 500 error when client (e.g. Codex /v1/responses) sends
    # reasoning.effort=high|medium|low while the deployed llama-server runs with thinking=off.
    effective_thinking = str(
        target_inst.runtime.deploy_summary.get("thinking", target_inst.config.thinking)
    ).lower()
    if parsed_body is not None and effective_thinking == "off":
        changed = False
        if "reasoning" in parsed_body:
            parsed_body.pop("reasoning", None)
            changed = True
        if "reasoning_effort" in parsed_body:
            parsed_body.pop("reasoning_effort", None)
            changed = True
        if changed:
            body = json.dumps(parsed_body, ensure_ascii=False).encode("utf-8")

    controller.mark_api_activity(target_inst.id)
    controller.record_api_key_usage(key_record)

    upstream_base = f"http://127.0.0.1:{target_inst.tunnel_port}"
    target_url = f"{upstream_base}/v1/{path}"
    if request.url.query:
        target_url += f"?{request.url.query}"

    fwd_headers = {
        k: v
        for k, v in request.headers.items()
        if k.lower() not in ("host", "content-length", "connection", "authorization", "x-api-key")
    }

    client = controller.local_http_client()
    try:
        req = client.build_request(
            method=request.method,
            url=target_url,
            headers=fwd_headers,
            content=body,
        )
        upstream_resp = await client.send(req, stream=True)
    except httpx.RequestError as exc:
        controller.record_request_metric(
            model=target_inst.model_alias,
            instance_id=target_inst.id,
            path=req_path,
            status_code=502,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            api_key=key_record,
            stream=is_stream_req,
            error=str(exc),
        )
        return JSONResponse(
            status_code=502,
            content={
                "error": {
                    "message": f"Failed to reach Colab inference tunnel for '{target_inst.model_alias}': {exc}",
                    "type": "upstream_connection_error",
                }
            },
        )

    status_code = upstream_resp.status_code

    async def _stream_body():
        prompt_toks = 0
        comp_toks = 0
        total_toks = 0
        tail_buf = b""
        try:
            async for chunk in upstream_resp.aiter_raw():
                yield chunk
                if chunk:
                    # Keep a small sliding tail (16KB) to extract OpenAI usage JSON without buffering full response
                    tail_buf = (tail_buf + chunk)[-16384:]
        finally:
            await upstream_resp.aclose()
            try:
                text = tail_buf.decode("utf-8", errors="ignore")
                if '"usage"' in text:
                    for raw_ln in reversed(text.splitlines()):
                        ln = raw_ln.strip()
                        if ln.startswith("data:"):
                            ln = ln[5:].strip()
                        if not ln or ln == "[DONE]" or '"usage"' not in ln:
                            continue
                        obj = json.loads(ln)
                        usage = obj.get("usage") or (obj.get("response") or {}).get("usage")
                        if isinstance(usage, dict):
                            prompt_toks = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
                            comp_toks = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
                            total_toks = int(usage.get("total_tokens") or (prompt_toks + comp_toks))
                            break
            except Exception:
                pass
            controller.record_request_metric(
                model=target_inst.model_alias,
                instance_id=target_inst.id,
                path=req_path,
                status_code=status_code,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                prompt_tokens=prompt_toks,
                completion_tokens=comp_toks,
                total_tokens=total_toks,
                api_key=key_record,
                stream=is_stream_req,
                error=f"HTTP {status_code}" if status_code >= 400 else "",
            )

    resp_headers = {
        k: v
        for k, v in upstream_resp.headers.items()
        if k.lower() not in ("content-length", "transfer-encoding", "connection", "content-encoding")
    }
    return StreamingResponse(
        _stream_body(),
        status_code=status_code,
        headers=resp_headers,
        media_type=upstream_resp.headers.get("content-type"),
    )
