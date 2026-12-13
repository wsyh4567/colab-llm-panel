"""
Single-process dual-port launcher:
  - Admin Console (Vue 3 SPA + /api/admin/*) listens on ADMIN_HOST:ADMIN_PORT (default 0.0.0.0:8091)
  - OpenAI API Gateway (/v1/* + /health ONLY) listens on API_HOST:API_PORT   (default 0.0.0.0:8092)

Both ASGI servers run inside one asyncio event loop and share the same ColabServiceController instance,
providing strict port isolation without Redis/IPC overhead.
"""

from __future__ import annotations

import asyncio
import os
import signal

import uvicorn

from backend.admin_api import admin_app
from backend.controller import controller
from backend.gateway_api import gateway_app


async def serve_both() -> None:
    proxy = os.environ.get("COLAB_HTTP_PROXY", "").strip()
    if proxy:
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            os.environ.setdefault(k, proxy)

    admin_host = os.environ.get("ADMIN_HOST", "0.0.0.0")
    admin_port = int(os.environ.get("ADMIN_PORT", "8091"))
    api_host = os.environ.get("API_HOST", "0.0.0.0")
    api_port = int(os.environ.get("API_PORT", "8092"))

    await controller.startup()

    admin_server = uvicorn.Server(
        uvicorn.Config(admin_app, host=admin_host, port=admin_port, log_level="info")
    )
    gateway_server = uvicorn.Server(
        uvicorn.Config(gateway_app, host=api_host, port=api_port, log_level="info")
    )

    # Disable uvicorn's own signal handlers so both servers shut down cleanly together
    admin_server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    gateway_server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

    loop = asyncio.get_running_loop()

    def _request_exit() -> None:
        admin_server.should_exit = True
        gateway_server.should_exit = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _request_exit)
        except NotImplementedError:
            pass

    print(f"[colab-llm] Admin Console listening on http://{admin_host}:{admin_port}", flush=True)
    print(f"[colab-llm] OpenAI Gateway listening on http://{api_host}:{api_port}/v1", flush=True)

    try:
        await asyncio.gather(admin_server.serve(), gateway_server.serve())
    finally:
        await controller.shutdown()


if __name__ == "__main__":
    asyncio.run(serve_both())
