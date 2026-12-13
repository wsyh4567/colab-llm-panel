"""
Dedicated Admin Web Console ASGI application.
Runs on its OWN port (ADMIN_PORT, e.g. 18091):
  - Serves /api/admin/* control-plane REST endpoints + SSE /api/admin/logs/stream
  - Optional X-Admin-Token / Bearer protection when ADMIN_TOKEN env var is configured
  - Serves the static Vite-built Vue 3 SPA from frontend/dist/
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.controller import INTERNAL_TUNNEL_PORT, PROJECT_ROOT, controller

ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "").strip()
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"

admin_app = FastAPI(title="Colab LLM Admin Console")


def verify_admin(
    x_admin_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
    token: str | None = Query(default=None),
) -> None:
    if not ADMIN_TOKEN:
        return
    provided = x_admin_token or token or ""
    if not provided and authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    if provided != ADMIN_TOKEN:
        raise HTTPException(status_code=401, detail="Admin token required or invalid")


class OAuthCodePayload(BaseModel):
    code: str


class ConfigPatchPayload(BaseModel):
    session: str | None = None
    gpu: str | None = None
    hf_repo: str | None = None
    quant: str | None = None
    ctx_size: str | None = None
    n_cpu_moe: str | None = None
    ngram_on_gpu: str | None = None
    thinking: str | None = None
    enable_vision: bool | None = None
    enable_mtp: bool | None = None
    api_key: str | None = None
    hf_token: str | None = None
    idle_stop_minutes: int | None = None


class DeployRequest(BaseModel):
    config: ConfigPatchPayload | None = None
    recreate_vm: bool = False


class PauseRequest(BaseModel):
    stop_remote_server: bool = False


class QuickChatRequest(BaseModel):
    prompt: str
    max_tokens: int = 2048


class StreamChatRequest(BaseModel):
    messages: list[dict[str, Any]]
    max_tokens: int = 4096
    temperature: float | None = None
    top_p: float | None = None
    stream: bool = True


@admin_app.get("/api/admin/auth-mode")
async def get_auth_mode():
    return {"admin_token_required": bool(ADMIN_TOKEN)}


@admin_app.get("/api/admin/status", dependencies=[Depends(verify_admin)])
async def get_status(refresh: bool = False):
    if refresh:
        return await controller.refresh_status()
    return controller.snapshot()


@admin_app.post("/api/admin/gpus/check", dependencies=[Depends(verify_admin)])
async def check_gpus():
    return await controller.check_gpu_availability(quiet=False)


@admin_app.post("/api/admin/sessions/stop-all", dependencies=[Depends(verify_admin)])
async def stop_all_sessions():
    return await controller.stop_all_sessions()


@admin_app.post("/api/admin/tunnel/reconnect", dependencies=[Depends(verify_admin)])
async def reconnect_tunnel():
    return await controller.reconnect_tunnel()


@admin_app.get("/api/admin/remote/telemetry", dependencies=[Depends(verify_admin)])
async def remote_telemetry():
    try:
        return await controller.fetch_remote_telemetry()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"拉取远端遥测失败: {exc}")


@admin_app.get("/api/admin/hf/inspect", dependencies=[Depends(verify_admin)])
async def hf_inspect(repo: str = Query(..., min_length=3)):
    try:
        return await controller.inspect_hf_repo(repo)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@admin_app.post("/api/admin/colab/oauth/start", dependencies=[Depends(verify_admin)])
async def oauth_start():
    try:
        return await controller.start_oauth_login()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@admin_app.post("/api/admin/colab/oauth/submit", dependencies=[Depends(verify_admin)])
async def oauth_submit(payload: OAuthCodePayload):
    try:
        return await controller.submit_oauth_code(payload.code)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@admin_app.post("/api/admin/colab/logout", dependencies=[Depends(verify_admin)])
async def colab_logout():
    return await controller.logout()


@admin_app.post("/api/admin/config", dependencies=[Depends(verify_admin)])
async def save_config(payload: ConfigPatchPayload):
    patch = {k: v for k, v in payload.model_dump().items() if v is not None}
    controller.update_config(patch)
    controller.emit_log(f"Configuration saved (GPU={controller.config.gpu}, quant={controller.config.quant}).")
    return controller.snapshot()


@admin_app.post("/api/admin/service/deploy", dependencies=[Depends(verify_admin)])
async def deploy_model(req: DeployRequest):
    patch = {k: v for k, v in req.config.model_dump().items() if v is not None} if req.config else None
    try:
        return await controller.trigger_deploy(patch, recreate_vm=req.recreate_vm)
    except Exception as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@admin_app.post("/api/admin/service/start", dependencies=[Depends(verify_admin)])
async def start_service():
    try:
        return await controller.trigger_start()
    except Exception as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@admin_app.post("/api/admin/service/pause", dependencies=[Depends(verify_admin)])
async def pause_service(req: PauseRequest):
    return await controller.pause_service(stop_remote_server=req.stop_remote_server)


@admin_app.post("/api/admin/service/stop", dependencies=[Depends(verify_admin)])
async def stop_service():
    return await controller.stop_service()


@admin_app.get("/api/admin/logs", dependencies=[Depends(verify_admin)])
async def get_logs(limit: int = 200):
    return {"logs": controller.get_recent_logs(limit)}


@admin_app.get("/api/admin/logs/stream", dependencies=[Depends(verify_admin)])
async def stream_logs():
    async def _gen():
        async for entry in controller.subscribe_logs(keepalive_interval=20.0):
            if entry is None:
                yield ": keepalive\n\n"
            else:
                yield f"data: {json.dumps(entry, ensure_ascii=False)}\n\n"
            await asyncio.sleep(0)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@admin_app.post("/api/admin/test-chat", dependencies=[Depends(verify_admin)])
async def test_chat(req: QuickChatRequest):
    if not controller.state.service_accepting_traffic:
        raise HTTPException(
            status_code=503,
            detail=f"推理服务当前状态为 {controller.state.phase}，请先点击「部署模型」或「开始服务」。",
        )
    controller.mark_api_activity()
    payload: dict[str, Any] = {
        "model": "local-model",
        "messages": [{"role": "user", "content": req.prompt}],
        "max_tokens": req.max_tokens,
    }
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            r = await client.post(
                f"http://127.0.0.1:{INTERNAL_TUNNEL_PORT}/v1/chat/completions",
                json=payload,
            )
            r.raise_for_status()
            data = r.json()
        return {
            "reply": data["choices"][0]["message"].get("content", ""),
            "usage": data.get("usage", {}),
            "timings": data.get("timings", {}),
        }
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连通性测试失败: {exc}")


@admin_app.post("/api/admin/chat/stream", dependencies=[Depends(verify_admin)])
async def stream_chat(req: StreamChatRequest):
    if not controller.state.service_accepting_traffic:
        raise HTTPException(
            status_code=503,
            detail=f"推理服务当前状态为 {controller.state.phase}，请先在控制台启动服务。",
        )
    controller.mark_api_activity()
    payload: dict[str, Any] = {
        "model": "local-model",
        "messages": req.messages,
        "max_tokens": max(64, min(req.max_tokens, 32768)),
        "stream": req.stream,
        "stream_options": {"include_usage": True},
    }
    if req.temperature is not None:
        payload["temperature"] = req.temperature
    if req.top_p is not None:
        payload["top_p"] = req.top_p

    if not req.stream:
        async with httpx.AsyncClient(timeout=300.0) as client:
            r = await client.post(
                f"http://127.0.0.1:{INTERNAL_TUNNEL_PORT}/v1/chat/completions",
                json=payload,
            )
            r.raise_for_status()
            return r.json()

    client = httpx.AsyncClient(timeout=httpx.Timeout(connect=15.0, read=600.0, write=60.0, pool=15.0))
    try:
        upstream_req = client.build_request(
            "POST",
            f"http://127.0.0.1:{INTERNAL_TUNNEL_PORT}/v1/chat/completions",
            json=payload,
        )
        upstream_resp = await client.send(upstream_req, stream=True)
        if upstream_resp.status_code >= 400:
            err_body = (await upstream_resp.aread()).decode("utf-8", errors="replace")
            await upstream_resp.aclose()
            await client.aclose()
            raise HTTPException(status_code=upstream_resp.status_code, detail=err_body)
    except HTTPException:
        raise
    except Exception as exc:
        await client.aclose()
        raise HTTPException(status_code=502, detail=f"连接推理隧道失败: {exc}")

    async def _gen():
        try:
            async for chunk in upstream_resp.aiter_raw():
                yield chunk
        finally:
            await upstream_resp.aclose()
            await client.aclose()

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# Serve compiled Vue 3 SPA statically (no Node.js needed at runtime)
if (FRONTEND_DIST / "assets").exists():
    admin_app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")


@admin_app.get("/{full_path:path}")
async def serve_spa(full_path: str):
    index_file = FRONTEND_DIST / "index.html"
    if not index_file.exists():
        return JSONResponse(
            status_code=503,
            content={"detail": "Frontend dist/ not built yet. Run `npm run build` in frontend/."},
        )
    candidate = FRONTEND_DIST / full_path
    if full_path and candidate.is_file() and FRONTEND_DIST.resolve() in candidate.resolve().parents:
        return FileResponse(str(candidate))
    return FileResponse(str(index_file))
