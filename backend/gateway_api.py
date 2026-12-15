"""
Isolated Multi-Protocol LLM API Gateway ASGI application (Big Three Protocols).
Runs on its OWN dedicated port (API_PORT, e.g. 18092) and exposes ONLY inference endpoints:
  - GET  /health
  - OpenAI:
      * GET  /v1/models
      * POST /v1/chat/completions, /v1/completions, /v1/responses, /v1/embeddings
  - Anthropic Claude:
      * POST /v1/messages, /anthropic/v1/messages
      * POST /v1/messages/count_tokens, /anthropic/v1/messages/count_tokens
  - Google Gemini (v1beta):
      * GET  /v1beta/models, /v1beta/models/{model}
      * POST /v1beta/models/{model}:generateContent
      * POST /v1beta/models/{model}:streamGenerateContent (?alt=sse supported)
      * POST /v1beta/models/{model}:countTokens
      * (plus /gemini/v1beta/... aliases)

Supports multi-API-key authentication via:
  - Authorization: Bearer <key>
  - x-api-key: <key>
  - x-goog-api-key: <key>
  - ?key=<key> (Gemini query param)
with per-key model access control and full observability telemetry.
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
from backend.protocol_adapters import (
    anthropic_to_openai_request,
    build_gemini_model_entry,
    estimate_anthropic_tokens,
    estimate_gemini_tokens,
    gemini_to_openai_request,
    openai_to_anthropic_response,
    openai_to_gemini_response,
    stream_openai_to_anthropic,
    stream_openai_to_gemini,
)

gateway_app = FastAPI(
    title="Colab LLM Multi-Protocol API Gateway (OpenAI / Anthropic / Gemini)",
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
    x_key = request.headers.get("x-api-key", "").strip()
    if x_key:
        return x_key
    goog_key = request.headers.get("x-goog-api-key", "").strip()
    if goog_key:
        return goog_key
    return (request.query_params.get("key") or "").strip()


def _error_response(
    protocol: str,
    status_code: int,
    message: str,
    err_type: str = "invalid_request_error",
    code: str | None = None,
) -> JSONResponse:
    if protocol == "anthropic":
        return JSONResponse(
            status_code=status_code,
            content={
                "type": "error",
                "error": {
                    "type": err_type,
                    "message": message,
                },
            },
        )
    if protocol == "gemini":
        status_map = {
            400: "INVALID_ARGUMENT",
            401: "UNAUTHENTICATED",
            403: "PERMISSION_DENIED",
            404: "NOT_FOUND",
            502: "UNAVAILABLE",
            503: "UNAVAILABLE",
        }
        return JSONResponse(
            status_code=status_code,
            content={
                "error": {
                    "code": status_code,
                    "message": message,
                    "status": status_map.get(status_code, "INTERNAL"),
                }
            },
        )
    err_obj: dict[str, Any] = {"message": message, "type": err_type}
    if code:
        err_obj["code"] = code
    return JSONResponse(status_code=status_code, content={"error": err_obj})


def _authenticate(
    request: Request,
    protocol: str = "openai",
) -> tuple[ApiKeyRecord | None, JSONResponse | None]:
    token = _extract_token(request)
    try:
        rec = controller.verify_gateway_api_key(token)
        return rec, None
    except PermissionError as exc:
        return None, _error_response(
            protocol=protocol,
            status_code=401,
            message=str(exc),
            err_type="authentication_error",
            code="invalid_api_key",
        )


def _resolve_and_authorize(
    requested_model: str | None,
    key_record: ApiKeyRecord | None,
    protocol: str,
    req_path: str,
    t0: float,
    is_stream: bool,
) -> tuple[ModelInstance | None, JSONResponse | None]:
    target_inst, reason = controller.resolve_gateway_instance(requested_model)
    if target_inst is None:
        if reason == "no_running_models":
            msg = (
                f"No running inference models (current phase: '{controller.state.phase}'). "
                "Start or deploy a model from the Admin Console."
            )
            controller.record_request_metric(
                model=requested_model or "-",
                path=req_path,
                status_code=503,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                api_key=key_record,
                stream=is_stream,
                error="No running inference models",
            )
            return None, _error_response(protocol, 503, msg, "overloaded_error" if protocol == "anthropic" else "service_unavailable")

        available = [
            i.model_alias
            for i in controller.get_running_instances()
            if controller.check_key_model_access(key_record, i)
        ]
        msg = f"Model '{requested_model}' is not running. Available models: {available}"
        controller.record_request_metric(
            model=requested_model or "-",
            path=req_path,
            status_code=404,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            api_key=key_record,
            stream=is_stream,
            error=f"Model '{requested_model}' not running",
        )
        return None, _error_response(protocol, 404, msg, "not_found_error" if protocol == "anthropic" else "invalid_request_error", "model_not_found")

    if not controller.check_key_model_access(key_record, target_inst):
        msg = f"API key is not authorized to access model '{target_inst.model_alias}'."
        controller.record_request_metric(
            model=target_inst.model_alias,
            instance_id=target_inst.id,
            path=req_path,
            status_code=403,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            api_key=key_record,
            stream=is_stream,
            error="API key not authorized for model",
        )
        return None, _error_response(protocol, 403, msg, "permission_error", "model_not_allowed")

    return target_inst, None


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


def _build_gemini_models_payload(key_record: ApiKeyRecord | None) -> dict[str, Any]:
    models: list[dict[str, Any]] = []
    for inst in controller.get_running_instances():
        if not controller.check_key_model_access(key_record, inst):
            continue
        ctx = inst.runtime.deploy_summary.get("ctx_size", inst.config.ctx_size)
        models.append(build_gemini_model_entry(inst.model_alias, inst.name, ctx))
    return {"models": models}


@gateway_app.get("/health")
async def gateway_health():
    running = controller.get_running_instances()
    protocols = ["openai", "anthropic", "gemini"]
    if not running:
        return JSONResponse(
            status_code=503,
            content={
                "status": "paused_or_stopped",
                "phase": controller.state.phase,
                "protocols": protocols,
                "models": [],
            },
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
            content={
                "status": "upstream_unavailable",
                "phase": controller.state.phase,
                "protocols": protocols,
                "models": models_status,
            },
        )
    return {
        "status": "ok",
        "protocols": protocols,
        "model": models_status[0]["id"],
        "models": models_status,
    }


# ============================================================================
# Anthropic Claude Messages Protocol (/v1/messages & /anthropic/v1/messages)
# ============================================================================

@gateway_app.get("/anthropic/v1/models")
async def anthropic_list_models(request: Request):
    key_record, auth_err = _authenticate(request, protocol="anthropic")
    if auth_err is not None:
        return auth_err
    controller.record_api_key_usage(key_record)
    return JSONResponse(status_code=200, content=_build_models_payload(key_record))


@gateway_app.post("/v1/messages/count_tokens")
@gateway_app.post("/anthropic/v1/messages/count_tokens")
async def anthropic_count_tokens(request: Request):
    key_record, auth_err = _authenticate(request, protocol="anthropic")
    if auth_err is not None:
        return auth_err
    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError("Request body must be a JSON object")
    except Exception as exc:
        return _error_response("anthropic", 400, f"Invalid JSON body: {exc}")
    controller.record_api_key_usage(key_record)
    return JSONResponse(status_code=200, content={"input_tokens": estimate_anthropic_tokens(payload)})


@gateway_app.post("/v1/messages")
@gateway_app.post("/anthropic/v1/messages")
async def anthropic_messages(request: Request):
    t0 = time.perf_counter()
    req_path = request.url.path

    key_record, auth_err = _authenticate(request, protocol="anthropic")
    if auth_err is not None:
        controller.record_request_metric(
            model="-",
            path=req_path,
            status_code=401,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            error="Invalid or missing API key",
        )
        return auth_err

    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError("Request body must be a JSON object")
    except Exception as exc:
        return _error_response("anthropic", 400, f"Invalid JSON body: {exc}")

    requested_model = payload.get("model") if isinstance(payload.get("model"), str) else None
    is_stream = bool(payload.get("stream", False))

    target_inst, route_err = _resolve_and_authorize(
        requested_model, key_record, "anthropic", req_path, t0, is_stream
    )
    if route_err is not None or target_inst is None:
        return route_err

    effective_thinking = str(
        target_inst.runtime.deploy_summary.get("thinking", target_inst.config.thinking)
    ).lower()
    oai_payload = anthropic_to_openai_request(payload, target_inst.model_alias, effective_thinking)

    controller.mark_api_activity(target_inst.id)
    controller.record_api_key_usage(key_record)

    upstream_url = f"http://127.0.0.1:{target_inst.tunnel_port}/v1/chat/completions"
    client = controller.local_http_client()
    resp_model_label = requested_model or target_inst.model_alias

    if is_stream:
        try:
            req = client.build_request(
                "POST",
                upstream_url,
                headers={"Content-Type": "application/json"},
                json=oai_payload,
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
                stream=True,
                error=str(exc),
            )
            return _error_response("anthropic", 502, f"Failed to reach Colab tunnel: {exc}", "api_error")

        if upstream_resp.status_code >= 400:
            err_raw = (await upstream_resp.aread()).decode("utf-8", errors="replace")
            await upstream_resp.aclose()
            controller.record_request_metric(
                model=target_inst.model_alias,
                instance_id=target_inst.id,
                path=req_path,
                status_code=upstream_resp.status_code,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                api_key=key_record,
                stream=True,
                error=err_raw[:200],
            )
            return _error_response("anthropic", upstream_resp.status_code, err_raw[:500], "api_error")

        usage_out: dict[str, int] = {}

        async def _anth_stream():
            try:
                async for chunk in stream_openai_to_anthropic(upstream_resp, resp_model_label, usage_out):
                    yield chunk
            finally:
                controller.record_request_metric(
                    model=target_inst.model_alias,
                    instance_id=target_inst.id,
                    path=req_path,
                    status_code=200,
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    prompt_tokens=usage_out.get("prompt_tokens", 0),
                    completion_tokens=usage_out.get("completion_tokens", 0),
                    total_tokens=usage_out.get("total_tokens", 0),
                    api_key=key_record,
                    stream=True,
                )

        return StreamingResponse(
            _anth_stream(),
            status_code=200,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # Non-streaming Anthropic request
    try:
        upstream_resp = await client.post(upstream_url, json=oai_payload)
    except httpx.RequestError as exc:
        controller.record_request_metric(
            model=target_inst.model_alias,
            instance_id=target_inst.id,
            path=req_path,
            status_code=502,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            api_key=key_record,
            stream=False,
            error=str(exc),
        )
        return _error_response("anthropic", 502, f"Failed to reach Colab tunnel: {exc}", "api_error")

    if upstream_resp.status_code >= 400:
        err_text = upstream_resp.text[:500]
        controller.record_request_metric(
            model=target_inst.model_alias,
            instance_id=target_inst.id,
            path=req_path,
            status_code=upstream_resp.status_code,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            api_key=key_record,
            stream=False,
            error=err_text[:200],
        )
        return _error_response("anthropic", upstream_resp.status_code, err_text, "api_error")

    oai_json = upstream_resp.json()
    anth_body, in_tok, out_tok = openai_to_anthropic_response(oai_json, resp_model_label)
    controller.record_request_metric(
        model=target_inst.model_alias,
        instance_id=target_inst.id,
        path=req_path,
        status_code=200,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
        prompt_tokens=in_tok,
        completion_tokens=out_tok,
        total_tokens=in_tok + out_tok,
        api_key=key_record,
        stream=False,
    )
    return JSONResponse(status_code=200, content=anth_body)


# ============================================================================
# Google Gemini REST v1beta Protocol (/v1beta/models... & /gemini/v1beta/...)
# ============================================================================

@gateway_app.get("/v1beta/models")
@gateway_app.get("/gemini/v1beta/models")
async def gemini_list_models(request: Request):
    key_record, auth_err = _authenticate(request, protocol="gemini")
    if auth_err is not None:
        return auth_err
    controller.record_api_key_usage(key_record)
    return JSONResponse(status_code=200, content=_build_gemini_models_payload(key_record))


@gateway_app.get("/v1beta/models/{model_id:path}")
@gateway_app.get("/gemini/v1beta/models/{model_id:path}")
async def gemini_get_model(model_id: str, request: Request):
    key_record, auth_err = _authenticate(request, protocol="gemini")
    if auth_err is not None:
        return auth_err
    clean_model = model_id.strip("/")
    if clean_model.startswith("models/"):
        clean_model = clean_model[7:]
    target_inst, route_err = _resolve_and_authorize(
        clean_model, key_record, "gemini", request.url.path, time.perf_counter(), False
    )
    if route_err is not None or target_inst is None:
        return route_err
    controller.record_api_key_usage(key_record)
    ctx = target_inst.runtime.deploy_summary.get("ctx_size", target_inst.config.ctx_size)
    return JSONResponse(
        status_code=200,
        content=build_gemini_model_entry(target_inst.model_alias, target_inst.name, ctx),
    )


@gateway_app.post("/v1beta/models/{model_action:path}")
@gateway_app.post("/gemini/v1beta/models/{model_action:path}")
async def gemini_model_action(model_action: str, request: Request):
    t0 = time.perf_counter()
    req_path = request.url.path

    key_record, auth_err = _authenticate(request, protocol="gemini")
    if auth_err is not None:
        controller.record_request_metric(
            model="-",
            path=req_path,
            status_code=401,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            error="Invalid or missing API key",
        )
        return auth_err

    if ":" not in model_action:
        return _error_response("gemini", 400, f"Invalid Gemini action path: '{model_action}'. Expected '<model>:generateContent' or '<model>:streamGenerateContent'.")

    raw_model, action = model_action.rsplit(":", 1)
    requested_model = raw_model.strip("/")
    if requested_model.startswith("models/"):
        requested_model = requested_model[7:]

    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError("Request body must be a JSON object")
    except Exception as exc:
        return _error_response("gemini", 400, f"Invalid JSON body: {exc}")

    if action == "countTokens":
        controller.record_api_key_usage(key_record)
        return JSONResponse(status_code=200, content={"totalTokens": estimate_gemini_tokens(payload)})

    if action not in ("generateContent", "streamGenerateContent"):
        return _error_response("gemini", 400, f"Unsupported Gemini method ':{action}'")

    is_stream = action == "streamGenerateContent"
    alt_sse = (request.query_params.get("alt") or "").lower() == "sse"

    target_inst, route_err = _resolve_and_authorize(
        requested_model or None, key_record, "gemini", req_path, t0, is_stream
    )
    if route_err is not None or target_inst is None:
        return route_err

    effective_thinking = str(
        target_inst.runtime.deploy_summary.get("thinking", target_inst.config.thinking)
    ).lower()
    oai_payload = gemini_to_openai_request(payload, target_inst.model_alias, is_stream, effective_thinking)

    controller.mark_api_activity(target_inst.id)
    controller.record_api_key_usage(key_record)

    upstream_url = f"http://127.0.0.1:{target_inst.tunnel_port}/v1/chat/completions"
    client = controller.local_http_client()
    model_ver = requested_model or target_inst.model_alias

    if is_stream:
        try:
            req = client.build_request(
                "POST",
                upstream_url,
                headers={"Content-Type": "application/json"},
                json=oai_payload,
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
                stream=True,
                error=str(exc),
            )
            return _error_response("gemini", 502, f"Failed to reach Colab tunnel: {exc}")

        if upstream_resp.status_code >= 400:
            err_raw = (await upstream_resp.aread()).decode("utf-8", errors="replace")
            await upstream_resp.aclose()
            controller.record_request_metric(
                model=target_inst.model_alias,
                instance_id=target_inst.id,
                path=req_path,
                status_code=upstream_resp.status_code,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                api_key=key_record,
                stream=True,
                error=err_raw[:200],
            )
            return _error_response("gemini", upstream_resp.status_code, err_raw[:500])

        usage_out: dict[str, int] = {}

        async def _gem_stream():
            try:
                async for chunk in stream_openai_to_gemini(upstream_resp, model_ver, alt_sse, usage_out):
                    yield chunk
            finally:
                controller.record_request_metric(
                    model=target_inst.model_alias,
                    instance_id=target_inst.id,
                    path=req_path,
                    status_code=200,
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    prompt_tokens=usage_out.get("prompt_tokens", 0),
                    completion_tokens=usage_out.get("completion_tokens", 0),
                    total_tokens=usage_out.get("total_tokens", 0),
                    api_key=key_record,
                    stream=True,
                )

        return StreamingResponse(
            _gem_stream(),
            status_code=200,
            media_type="text/event-stream" if alt_sse else "application/json",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # Non-streaming Gemini generateContent
    try:
        upstream_resp = await client.post(upstream_url, json=oai_payload)
    except httpx.RequestError as exc:
        controller.record_request_metric(
            model=target_inst.model_alias,
            instance_id=target_inst.id,
            path=req_path,
            status_code=502,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            api_key=key_record,
            stream=False,
            error=str(exc),
        )
        return _error_response("gemini", 502, f"Failed to reach Colab tunnel: {exc}")

    if upstream_resp.status_code >= 400:
        err_text = upstream_resp.text[:500]
        controller.record_request_metric(
            model=target_inst.model_alias,
            instance_id=target_inst.id,
            path=req_path,
            status_code=upstream_resp.status_code,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            api_key=key_record,
            stream=False,
            error=err_text[:200],
        )
        return _error_response("gemini", upstream_resp.status_code, err_text)

    oai_json = upstream_resp.json()
    gem_body, in_tok, out_tok = openai_to_gemini_response(oai_json, model_ver)
    controller.record_request_metric(
        model=target_inst.model_alias,
        instance_id=target_inst.id,
        path=req_path,
        status_code=200,
        duration_ms=(time.perf_counter() - t0) * 1000.0,
        prompt_tokens=in_tok,
        completion_tokens=out_tok,
        total_tokens=in_tok + out_tok,
        api_key=key_record,
        stream=False,
    )
    return JSONResponse(status_code=200, content=gem_body)


# ============================================================================
# OpenAI Compatible Protocol (/v1/* — Chat Completions, Responses, Models, etc.)
# ============================================================================

@gateway_app.api_route("/v1/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
async def proxy_openai_v1(path: str, request: Request):
    if request.method == "OPTIONS":
        return JSONResponse(status_code=200, content={})

    t0 = time.perf_counter()
    clean_path = path.strip("/")
    req_path = f"/v1/{clean_path}" if clean_path else "/v1"

    key_record, auth_err = _authenticate(request, protocol="openai")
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

    target_inst, route_err = _resolve_and_authorize(
        requested_model, key_record, "openai", req_path, t0, is_stream_req
    )
    if route_err is not None or target_inst is None:
        return route_err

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
        if k.lower() not in ("host", "content-length", "connection", "authorization", "x-api-key", "x-goog-api-key")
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
        err_detail = f"{type(exc).__name__}: {exc}" if str(exc).strip() else type(exc).__name__
        controller.record_request_metric(
            model=target_inst.model_alias,
            instance_id=target_inst.id,
            path=req_path,
            status_code=502,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            api_key=key_record,
            stream=is_stream_req,
            error=err_detail,
        )
        return _error_response(
            "openai",
            502,
            f"Failed to reach Colab inference tunnel for '{target_inst.model_alias}': {err_detail}",
            "upstream_connection_error",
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
