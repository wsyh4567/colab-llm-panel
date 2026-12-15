"""
Dedicated Admin Web Console ASGI application.
Runs on its OWN port (ADMIN_PORT, e.g. 18091):
  - Serves /api/admin/* control-plane REST endpoints (multi-model instances, multi-API-key CRUD,
    Colab OAuth2, telemetry, streaming chat) + SSE /api/admin/logs/stream
  - Optional X-Admin-Token / Bearer protection when ADMIN_TOKEN env var is configured
  - Serves the static Vite-built Vue 3 SPA from frontend/dist/
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import asdict
from typing import Any

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.controller import RESOURCE_ROOT, controller

ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "").strip()
FRONTEND_DIST = RESOURCE_ROOT / "frontend" / "dist"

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
    account_id: str | None = None


class AccountCreatePayload(BaseModel):
    name: str
    email: str = ""
    note: str = ""


class AccountUpdatePayload(BaseModel):
    name: str | None = None
    email: str | None = None
    note: str | None = None
    set_default: bool | None = None


class StopSessionPayload(BaseModel):
    target: str = ""
    endpoint: str = ""


class ConfigPatchPayload(BaseModel):
    account_id: str | None = None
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
    schedule_enabled: bool | None = None
    schedule_start: str | None = None
    schedule_end: str | None = None
    schedule_days: list[int] | None = None
    schedule_timezone: str | None = None
    schedule_auto_start: bool | None = None


class InstanceCreatePayload(BaseModel):
    id: str | None = None
    name: str | None = None
    model_alias: str | None = None
    config: ConfigPatchPayload | None = None
    auto_deploy: bool = False


class InstanceUpdatePayload(BaseModel):
    name: str | None = None
    model_alias: str | None = None
    config: ConfigPatchPayload | None = None


class DeployRequest(BaseModel):
    instance_id: str | None = None
    name: str | None = None
    model_alias: str | None = None
    config: ConfigPatchPayload | None = None
    recreate_vm: bool = False


class PauseRequest(BaseModel):
    instance_id: str | None = None
    stop_remote_server: bool = False


class ApiKeyCreatePayload(BaseModel):
    name: str
    key: str = ""
    enabled: bool = True
    allowed_models: list[str] = []
    note: str = ""


class ApiKeyUpdatePayload(BaseModel):
    name: str | None = None
    key: str | None = None
    regenerate: bool = False
    enabled: bool | None = None
    allowed_models: list[str] | None = None
    note: str | None = None


class ApiKeySettingsPayload(BaseModel):
    require_api_key: bool


class QuickChatRequest(BaseModel):
    prompt: str
    max_tokens: int = 2048
    instance_id: str | None = None
    model: str | None = None


class StreamChatRequest(BaseModel):
    messages: list[dict[str, Any]]
    max_tokens: int = 4096
    temperature: float | None = None
    top_p: float | None = None
    stream: bool = True
    instance_id: str | None = None
    model: str | None = None


# ------------------------------------------------------------------
# Core Status & Account
# ------------------------------------------------------------------
@admin_app.get("/api/admin/auth-mode")
async def get_auth_mode():
    return {"admin_token_required": bool(ADMIN_TOKEN)}


@admin_app.get("/api/admin/status", dependencies=[Depends(verify_admin)])
async def get_status(refresh: bool = False):
    if refresh:
        return await controller.refresh_status()
    return controller.snapshot()


@admin_app.get("/api/admin/dashboard/analytics", dependencies=[Depends(verify_admin)])
async def get_dashboard_analytics(
    range: str = Query(default="24h"),
    granularity: str = Query(default="auto"),
    tz: str = Query(default="Asia/Shanghai"),
):
    return controller.get_dashboard_analytics(range_key=range, granularity=granularity, tz_name=tz)


@admin_app.get("/api/admin/usage/logs", dependencies=[Depends(verify_admin)])
async def get_usage_logs(
    range: str = Query(default="7d"),
    model: str = Query(default=""),
    api_key: str = Query(default=""),
    protocol: str = Query(default="all"),
    status: str = Query(default="all"),
    stream: str = Query(default="all"),
    q: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    tz: str = Query(default="Asia/Shanghai"),
):
    return controller.get_usage_logs(
        range_key=range,
        model=model,
        api_key=api_key,
        protocol=protocol,
        status=status,
        stream_mode=stream,
        q=q,
        page=page,
        page_size=page_size,
        tz_name=tz,
    )


@admin_app.get("/api/admin/usage/export", dependencies=[Depends(verify_admin)])
async def export_usage_logs(
    range: str = Query(default="7d"),
    model: str = Query(default=""),
    api_key: str = Query(default=""),
    protocol: str = Query(default="all"),
    status: str = Query(default="all"),
    stream: str = Query(default="all"),
    q: str = Query(default=""),
    tz: str = Query(default="Asia/Shanghai"),
):
    csv_bytes = controller.export_usage_csv(
        range_key=range,
        model=model,
        api_key=api_key,
        protocol=protocol,
        status=status,
        stream_mode=stream,
        q=q,
        tz_name=tz,
    )
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="colab-llm-usage.csv"'},
    )


@admin_app.delete("/api/admin/usage/logs", dependencies=[Depends(verify_admin)])
async def clear_usage_logs():
    cleared = controller.clear_usage_logs()
    return {"cleared": cleared}


@admin_app.post("/api/admin/gpus/check", dependencies=[Depends(verify_admin)])
async def check_gpus(account_id: str | None = None):
    try:
        return await controller.check_gpu_availability(account_id=account_id, quiet=False)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@admin_app.post("/api/admin/sessions/stop-all", dependencies=[Depends(verify_admin)])
async def stop_all_sessions(account_id: str | None = None):
    try:
        return await controller.stop_all_sessions(account_id=account_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@admin_app.get("/api/admin/hf/inspect", dependencies=[Depends(verify_admin)])
async def hf_inspect(repo: str = Query(..., min_length=3)):
    try:
        return await controller.inspect_hf_repo(repo)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@admin_app.post("/api/admin/colab/oauth/start", dependencies=[Depends(verify_admin)])
async def oauth_start(account_id: str | None = None):
    try:
        return await controller.start_oauth_login(account_id=account_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@admin_app.post("/api/admin/colab/oauth/submit", dependencies=[Depends(verify_admin)])
async def oauth_submit(payload: OAuthCodePayload):
    try:
        return await controller.submit_oauth_code(payload.code, account_id=payload.account_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@admin_app.post("/api/admin/colab/logout", dependencies=[Depends(verify_admin)])
async def colab_logout(account_id: str | None = None):
    try:
        return await controller.logout(account_id=account_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# ------------------------------------------------------------------
# Multi-Account Google Colab Management & Quota
# ------------------------------------------------------------------
@admin_app.get("/api/admin/accounts", dependencies=[Depends(verify_admin)])
async def list_accounts():
    return controller.list_accounts()


@admin_app.post("/api/admin/accounts", dependencies=[Depends(verify_admin)])
async def create_account(payload: AccountCreatePayload):
    try:
        acc = controller.create_account(name=payload.name, email=payload.email, note=payload.note)
        return {
            "account": acc.to_snapshot_dict(
                is_default=(acc.id == controller.default_account_id),
                instance_count=0,
            ),
            "snapshot": controller.snapshot(),
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@admin_app.put("/api/admin/accounts/{account_id}", dependencies=[Depends(verify_admin)])
async def update_account(account_id: str, payload: AccountUpdatePayload):
    try:
        acc = controller.update_account(account_id, payload.model_dump(exclude_none=True))
        return {
            "account": acc.to_snapshot_dict(
                is_default=(acc.id == controller.default_account_id),
                instance_count=sum(1 for i in controller.instances.values() if i.config.account_id == acc.id),
            ),
            "snapshot": controller.snapshot(),
        }
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@admin_app.delete("/api/admin/accounts/{account_id}", dependencies=[Depends(verify_admin)])
async def delete_account(account_id: str):
    try:
        return await controller.delete_account(account_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@admin_app.post("/api/admin/accounts/{account_id}/refresh", dependencies=[Depends(verify_admin)])
async def refresh_account(account_id: str):
    try:
        return await controller.refresh_account(account_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@admin_app.post("/api/admin/accounts/{account_id}/gpus/check", dependencies=[Depends(verify_admin)])
async def check_account_gpus(account_id: str):
    try:
        return await controller.check_gpu_availability(account_id=account_id, quiet=False)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@admin_app.post("/api/admin/accounts/{account_id}/oauth/start", dependencies=[Depends(verify_admin)])
async def account_oauth_start(account_id: str):
    try:
        return await controller.start_oauth_login(account_id=account_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@admin_app.post("/api/admin/accounts/{account_id}/oauth/submit", dependencies=[Depends(verify_admin)])
async def account_oauth_submit(account_id: str, payload: OAuthCodePayload):
    try:
        return await controller.submit_oauth_code(payload.code, account_id=account_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@admin_app.post("/api/admin/accounts/{account_id}/logout", dependencies=[Depends(verify_admin)])
async def account_logout(account_id: str):
    try:
        return await controller.logout(account_id=account_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@admin_app.post("/api/admin/accounts/{account_id}/stop-all", dependencies=[Depends(verify_admin)])
async def account_stop_all(account_id: str):
    try:
        return await controller.stop_all_sessions(account_id=account_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@admin_app.post("/api/admin/accounts/{account_id}/sessions/stop", dependencies=[Depends(verify_admin)])
async def account_stop_session(account_id: str, payload: StopSessionPayload):
    try:
        return await controller.stop_account_session(
            account_id=account_id,
            target=payload.target,
            endpoint=payload.endpoint,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ------------------------------------------------------------------
# Multi-Model Instance CRUD & Per-Instance Lifecycle
# ------------------------------------------------------------------
@admin_app.get("/api/admin/instances", dependencies=[Depends(verify_admin)])
async def list_instances():
    return {
        "default_instance_id": controller.default_instance_id,
        "instances": [controller._instance_snapshot(inst) for inst in controller.instances.values()],
    }


@admin_app.post("/api/admin/instances", dependencies=[Depends(verify_admin)])
async def create_instance(payload: InstanceCreatePayload):
    try:
        data: dict[str, Any] = {}
        if payload.id:
            data["id"] = payload.id
        if payload.name:
            data["name"] = payload.name
        if payload.model_alias:
            data["model_alias"] = payload.model_alias
        if payload.config:
            data["config"] = {k: v for k, v in payload.config.model_dump().items() if v is not None}
        inst = controller.create_instance(data)
        if payload.auto_deploy:
            await controller.trigger_deploy(instance_id=inst.id)
        return {"instance": controller._instance_snapshot(inst), "snapshot": controller.snapshot()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@admin_app.put("/api/admin/instances/{instance_id}", dependencies=[Depends(verify_admin)])
async def update_instance(instance_id: str, payload: InstanceUpdatePayload):
    try:
        patch: dict[str, Any] = {}
        if payload.name is not None:
            patch["name"] = payload.name
        if payload.model_alias is not None:
            patch["model_alias"] = payload.model_alias
        if payload.config is not None:
            patch["config"] = {k: v for k, v in payload.config.model_dump().items() if v is not None}
        inst = controller.update_instance(instance_id, patch)
        controller.emit_log(
            f"Configuration saved for '{inst.name}' (GPU={inst.config.gpu}, quant={inst.config.quant}).",
            instance_id=inst.id,
        )
        return {"instance": controller._instance_snapshot(inst), "snapshot": controller.snapshot()}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@admin_app.delete("/api/admin/instances/{instance_id}", dependencies=[Depends(verify_admin)])
async def delete_instance(instance_id: str):
    try:
        return await controller.delete_instance(instance_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@admin_app.post("/api/admin/instances/{instance_id}/deploy", dependencies=[Depends(verify_admin)])
async def deploy_instance(instance_id: str, req: DeployRequest):
    patch: dict[str, Any] = {}
    if req.name is not None:
        patch["name"] = req.name
    if req.model_alias is not None:
        patch["model_alias"] = req.model_alias
    if req.config is not None:
        patch["config"] = {k: v for k, v in req.config.model_dump().items() if v is not None}
    try:
        return await controller.trigger_deploy(patch or None, recreate_vm=req.recreate_vm, instance_id=instance_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@admin_app.post("/api/admin/instances/{instance_id}/start", dependencies=[Depends(verify_admin)])
async def start_instance(instance_id: str):
    try:
        return await controller.trigger_start(instance_id=instance_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@admin_app.post("/api/admin/instances/{instance_id}/pause", dependencies=[Depends(verify_admin)])
async def pause_instance(instance_id: str, req: PauseRequest):
    try:
        return await controller.pause_service(stop_remote_server=req.stop_remote_server, instance_id=instance_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@admin_app.post("/api/admin/instances/{instance_id}/stop", dependencies=[Depends(verify_admin)])
async def stop_instance(instance_id: str):
    try:
        return await controller.stop_service(instance_id=instance_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@admin_app.post("/api/admin/instances/{instance_id}/tunnel/reconnect", dependencies=[Depends(verify_admin)])
async def reconnect_instance_tunnel(instance_id: str):
    try:
        return await controller.reconnect_tunnel(instance_id=instance_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@admin_app.get("/api/admin/instances/{instance_id}/telemetry", dependencies=[Depends(verify_admin)])
async def instance_telemetry(instance_id: str):
    try:
        return await controller.fetch_remote_telemetry(instance_id=instance_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"拉取远端遥测失败: {exc}")


# ------------------------------------------------------------------
# Multi-API-Key CRUD & Gateway Auth Settings
# ------------------------------------------------------------------
@admin_app.get("/api/admin/api-keys", dependencies=[Depends(verify_admin)])
async def get_api_keys():
    return controller.list_api_keys()


@admin_app.post("/api/admin/api-keys", dependencies=[Depends(verify_admin)])
async def create_api_key(payload: ApiKeyCreatePayload):
    try:
        rec = controller.create_api_key(
            name=payload.name,
            key=payload.key,
            enabled=payload.enabled,
            allowed_models=payload.allowed_models,
            note=payload.note,
        )
        return {"key": asdict(rec), **controller.list_api_keys()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@admin_app.put("/api/admin/api-keys/{key_id}", dependencies=[Depends(verify_admin)])
async def update_api_key(key_id: str, payload: ApiKeyUpdatePayload):
    try:
        rec = controller.update_api_key(key_id, payload.model_dump(exclude_none=True))
        return {"key": asdict(rec), **controller.list_api_keys()}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@admin_app.delete("/api/admin/api-keys/{key_id}", dependencies=[Depends(verify_admin)])
async def delete_api_key(key_id: str):
    try:
        controller.delete_api_key(key_id)
        return controller.list_api_keys()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@admin_app.post("/api/admin/api-keys/settings", dependencies=[Depends(verify_admin)])
async def update_api_key_settings(payload: ApiKeySettingsPayload):
    controller.set_require_api_key(payload.require_api_key)
    return controller.list_api_keys()


# ------------------------------------------------------------------
# Backward-Compatible Single-Instance Routes (operate on default or specified instance)
# ------------------------------------------------------------------
@admin_app.post("/api/admin/tunnel/reconnect", dependencies=[Depends(verify_admin)])
async def reconnect_tunnel(instance_id: str | None = None):
    try:
        return await controller.reconnect_tunnel(instance_id=instance_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@admin_app.get("/api/admin/remote/telemetry", dependencies=[Depends(verify_admin)])
async def remote_telemetry(instance_id: str | None = None):
    try:
        return await controller.fetch_remote_telemetry(instance_id=instance_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"拉取远端遥测失败: {exc}")


@admin_app.post("/api/admin/config", dependencies=[Depends(verify_admin)])
async def save_config(payload: ConfigPatchPayload, instance_id: str | None = None):
    patch = {k: v for k, v in payload.model_dump().items() if v is not None}
    try:
        inst = controller.get_instance(instance_id)
        controller.update_instance(inst.id, {"config": patch})
        controller.emit_log(
            f"Configuration saved (GPU={inst.config.gpu}, quant={inst.config.quant}).",
            instance_id=inst.id,
        )
        return controller.snapshot()
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@admin_app.post("/api/admin/service/deploy", dependencies=[Depends(verify_admin)])
async def deploy_model(req: DeployRequest):
    patch = {k: v for k, v in req.config.model_dump().items() if v is not None} if req.config else None
    try:
        return await controller.trigger_deploy(
            {"config": patch} if patch else None,
            recreate_vm=req.recreate_vm,
            instance_id=req.instance_id,
        )
    except Exception as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@admin_app.post("/api/admin/service/start", dependencies=[Depends(verify_admin)])
async def start_service(instance_id: str | None = None):
    try:
        return await controller.trigger_start(instance_id=instance_id)
    except Exception as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@admin_app.post("/api/admin/service/pause", dependencies=[Depends(verify_admin)])
async def pause_service(req: PauseRequest):
    return await controller.pause_service(
        stop_remote_server=req.stop_remote_server,
        instance_id=req.instance_id,
    )


@admin_app.post("/api/admin/service/stop", dependencies=[Depends(verify_admin)])
async def stop_service(instance_id: str | None = None):
    return await controller.stop_service(instance_id=instance_id)


# ------------------------------------------------------------------
# Logs & Multi-Model Streaming Chat
# ------------------------------------------------------------------
@admin_app.get("/api/admin/logs", dependencies=[Depends(verify_admin)])
async def get_logs(limit: int = 200, instance_id: str = ""):
    return {"logs": controller.get_recent_logs(limit, instance_id=instance_id)}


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


def _resolve_chat_target(instance_id: str | None, model: str | None):
    if instance_id:
        try:
            inst = controller.get_instance(instance_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        if not inst.runtime.service_accepting_traffic:
            raise HTTPException(
                status_code=503,
                detail=f"模型「{inst.name}」当前状态为 {inst.runtime.phase}，请先启动或部署该模型。",
            )
        return inst

    inst, reason = controller.resolve_gateway_instance(model)
    if inst is None:
        if reason == "no_running_models":
            raise HTTPException(
                status_code=503,
                detail=f"当前没有运行中的模型（状态：{controller.state.phase}），请先在控制台部署或启动模型。",
            )
        raise HTTPException(status_code=404, detail=f"未找到运行中的模型: {model}")
    return inst


@admin_app.post("/api/admin/test-chat", dependencies=[Depends(verify_admin)])
async def test_chat(req: QuickChatRequest):
    inst = _resolve_chat_target(req.instance_id, req.model)
    controller.mark_api_activity(inst.id)
    payload: dict[str, Any] = {
        "model": inst.model_alias,
        "messages": [{"role": "user", "content": req.prompt}],
        "max_tokens": req.max_tokens,
    }
    try:
        client = controller.local_http_client()
        r = await client.post(
            f"http://127.0.0.1:{inst.tunnel_port}/v1/chat/completions",
            json=payload,
            timeout=120.0,
        )
        r.raise_for_status()
        data = r.json()
        return {
            "instance_id": inst.id,
            "model": inst.model_alias,
            "reply": data["choices"][0]["message"].get("content", ""),
            "usage": data.get("usage", {}),
            "timings": data.get("timings", {}),
        }
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连通性测试失败: {exc}")


@admin_app.post("/api/admin/chat/stream", dependencies=[Depends(verify_admin)])
async def stream_chat(req: StreamChatRequest):
    t0 = time.perf_counter()
    inst = _resolve_chat_target(req.instance_id, req.model)
    controller.mark_api_activity(inst.id)
    payload: dict[str, Any] = {
        "model": inst.model_alias,
        "messages": req.messages,
        "max_tokens": max(64, min(req.max_tokens, 32768)),
        "stream": req.stream,
        "stream_options": {"include_usage": True},
    }
    if req.temperature is not None:
        payload["temperature"] = req.temperature
    if req.top_p is not None:
        payload["top_p"] = req.top_p

    upstream_url = f"http://127.0.0.1:{inst.tunnel_port}/v1/chat/completions"
    client = controller.local_http_client()

    if not req.stream:
        r = await client.post(upstream_url, json=payload, timeout=300.0)
        r.raise_for_status()
        data = r.json()
        usage = data.get("usage") or {}
        controller.record_request_metric(
            model=inst.model_alias,
            instance_id=inst.id,
            path="/v1/chat/completions",
            status_code=r.status_code,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            total_tokens=int(usage.get("total_tokens") or 0),
            stream=False,
            source="console_chat",
        )
        return data

    try:
        upstream_req = client.build_request("POST", upstream_url, json=payload)
        upstream_resp = await client.send(upstream_req, stream=True)
        if upstream_resp.status_code >= 400:
            err_body = (await upstream_resp.aread()).decode("utf-8", errors="replace")
            await upstream_resp.aclose()
            controller.record_request_metric(
                model=inst.model_alias,
                instance_id=inst.id,
                path="/v1/chat/completions",
                status_code=upstream_resp.status_code,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                stream=True,
                source="console_chat",
                error=err_body[:200],
            )
            raise HTTPException(status_code=upstream_resp.status_code, detail=err_body)
    except HTTPException:
        raise
    except Exception as exc:
        err_detail = f"{type(exc).__name__}: {exc}" if str(exc).strip() else type(exc).__name__
        hint = ""
        if not inst.runtime.remote_healthy or not inst.runtime.active_gpu:
            hint = "（远端 llama-server 未响应或 Colab GPU 运行时已到期/被回收，请释放 GPU 后重新部署）"
        controller.record_request_metric(
            model=inst.model_alias,
            instance_id=inst.id,
            path="/v1/chat/completions",
            status_code=502,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            stream=True,
            source="console_chat",
            error=err_detail,
        )
        raise HTTPException(status_code=502, detail=f"连接推理隧道失败: {err_detail}{hint}")

    async def _gen():
        prompt_toks = 0
        comp_toks = 0
        total_toks = 0
        tail_buf = b""
        try:
            async for chunk in upstream_resp.aiter_raw():
                yield chunk
                if chunk:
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
                        usage = obj.get("usage")
                        if isinstance(usage, dict):
                            prompt_toks = int(usage.get("prompt_tokens") or 0)
                            comp_toks = int(usage.get("completion_tokens") or 0)
                            total_toks = int(usage.get("total_tokens") or (prompt_toks + comp_toks))
                            break
            except Exception:
                pass
            controller.record_request_metric(
                model=inst.model_alias,
                instance_id=inst.id,
                path="/v1/chat/completions",
                status_code=upstream_resp.status_code,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                prompt_tokens=prompt_toks,
                completion_tokens=comp_toks,
                total_tokens=total_toks,
                stream=True,
                source="console_chat",
            )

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
