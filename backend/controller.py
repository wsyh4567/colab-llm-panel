"""
Core headless controller for multi-model Google Colab GPU + llama.cpp (GGUF LLM) + SSH tunnels
and multi-API-key OpenAI Gateway authentication.
Shared in-memory between the isolated Admin Console ASGI app and OpenAI Gateway ASGI app.
"""

from __future__ import annotations

import asyncio
import base64
import configparser
import gzip
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncIterator
from zoneinfo import ZoneInfo

import httpx

_COLAB_DOMAIN = "https://colab.research.google.com"
_COLAB_TUN_ENDPOINT = "/tun/m"
_COLAB_XSSI_PREFIX = ")]}'\n"
_KEYRING_SECTION = "google_2Dcolab_2Dcli"
_KEYRING_KEY = "oauth_5ftoken"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", str(PROJECT_ROOT)))
REMOTE_SCRIPT = RESOURCE_ROOT / "remote" / "deploy_model.py"
DATA_DIR = Path(os.environ.get("DATA_DIR", str(PROJECT_ROOT / "data")))
STATE_FILE = DATA_DIR / "panel_state.json"
METRICS_FILE = DATA_DIR / "usage_metrics.jsonl"
BIN_CACHE_DIR = DATA_DIR / "bin_cache"
ACCOUNTS_DIR = DATA_DIR / "accounts"
_SUBPROC_KWARGS: dict[str, Any] = (
    {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    if os.name == "nt"
    else {}
)
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

INTERNAL_TUNNEL_PORT = int(os.environ.get("INTERNAL_TUNNEL_PORT", "18089"))
REMOTE_LLAMA_PORT = int(os.environ.get("REMOTE_LLAMA_PORT", "18080"))

_RESERVED_PORTS = {
    8091,
    8092,
    18091,
    18092,
    int(os.environ.get("ADMIN_PORT", "8091")),
    int(os.environ.get("API_PORT", "8092")),
}

_COLAB_LOG_LINE_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2},\d{3}\s+-\s+(?P<logger>[^\s]+)\s+-\s+(?P<lvl>[A-Z]+)\s+-\s+(?P<msg>.*)$"
)
_COLAB_HTTP_RESPONSE_RE = re.compile(r"^Response:\s+(\d{3})\b(.*)$")
_COLAB_EXCEPTION_LINE_RE = re.compile(
    r"^(?:requests\.exceptions\.\w+|urllib3\.exceptions\.\w+|ColabRequestError|TimeoutError|ConnectionError):"
)


def _parse_colab_log_line(raw_line: str) -> tuple[str, str] | None:
    """Extract user-actionable Colab CLI retry/error/progress lines from ~/.config/colab-cli/colab.log."""
    line = raw_line.strip()
    if not line:
        return None

    m = _COLAB_LOG_LINE_RE.match(line)
    if not m:
        if _COLAB_EXCEPTION_LINE_RE.match(line):
            return ("error", f"[colab-cli] {line}")
        return None

    lvl = m.group("lvl")
    msg = m.group("msg").strip()
    if not msg:
        return None

    if lvl in ("ERROR", "CRITICAL"):
        return ("error", f"[colab-cli] {msg}")
    if lvl == "WARNING":
        return ("warn", f"[colab-cli] {msg}")

    # Surface key HTTP milestones & failures normally hidden at DEBUG level in colab.log
    if msg.startswith("Request: POST ") and "/tun/m/assign" in msg:
        acc_m = re.search(r"[?&]accelerator=([A-Za-z0-9_-]+)", msg)
        hint = f"GPU={acc_m.group(1)}" if acc_m else "runtime"
        return ("info", f"[colab-cli] Requesting Colab runtime allocation ({hint})...")

    resp_m = _COLAB_HTTP_RESPONSE_RE.match(msg)
    if resp_m:
        status = int(resp_m.group(1))
        reason = resp_m.group(2).strip()
        if status >= 400:
            suffix = f" {reason}" if reason else ""
            level = "error" if status >= 500 else "warn"
            return (level, f"[colab-cli] Colab API returned HTTP {status}{suffix}")

    return None


def _classify_stream_level(line: str) -> str:
    """Classify subprocess stdout/stderr line severity for the live log console."""
    low = line.lower()
    if any(
        tok in low
        for tok in (
            "backend returned http",
            "allocation refused",
            "backend rejected",
            "timed out",
            "failed (exit",
            "traceback (most recent call last)",
            "runtimeerror:",
            "error:",
            "fatal:",
            "[error]",
        )
    ):
        return "error"
    if any(tok in low for tok in ("warning:", "warn:", "[warn]", "retrying in", "--high-mem ignored")):
        return "warn"
    return "info"


def _slugify_id(raw: str, fallback: str = "model") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", (raw or "").strip().lower()).strip("-_")
    return (cleaned[:40] or fallback)


def _derive_model_alias(hf_repo: str, fallback: str = "local-model") -> str:
    tail = (hf_repo or "").strip().split("/")[-1]
    tail = re.sub(r"[-_]?gguf$", "", tail, flags=re.IGNORECASE)
    return _slugify_id(tail, fallback=fallback)


def _derive_display_name(hf_repo: str, fallback: str = "Colab Model") -> str:
    tail = (hf_repo or "").strip().split("/")[-1]
    tail = re.sub(r"[-_]?gguf$", "", tail, flags=re.IGNORECASE)
    return tail or fallback


def _generate_api_key() -> str:
    return f"sk-colab-{secrets.token_hex(16)}"


def _allocate_tunnel_port(used_ports: set[int]) -> int:
    port = INTERNAL_TUNNEL_PORT
    while port in used_ports or port in _RESERVED_PORTS:
        port += 1
    return port


def _parse_hhmm(raw: str, default_min: int) -> int:
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", raw or "")
    if not m:
        return default_min
    hh, mm = int(m.group(1)), int(m.group(2))
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return hh * 60 + mm
    return default_min


def _resolve_tz(tz_name: str) -> timezone | ZoneInfo:
    name = (tz_name or "Asia/Shanghai").strip()
    try:
        return ZoneInfo(name)
    except Exception:
        if name == "Asia/Shanghai":
            return timezone(timedelta(hours=8))
        return timezone.utc


def evaluate_schedule_window(
    cfg: "DeployConfig", now_utc: datetime | None = None
) -> dict[str, Any]:
    """Evaluate whether a model instance is currently inside its scheduled active window."""
    tz = _resolve_tz(cfg.schedule_timezone)
    now_local = (now_utc or datetime.now(timezone.utc)).astimezone(tz)
    cur_min = now_local.hour * 60 + now_local.minute
    start_min = _parse_hhmm(cfg.schedule_start, 9 * 60)
    end_min = _parse_hhmm(cfg.schedule_end, 23 * 60)
    days = set(cfg.schedule_days or [1, 2, 3, 4, 5, 6, 7])
    today_wd = now_local.isoweekday()  # 1=Mon .. 7=Sun
    yesterday_wd = 7 if today_wd == 1 else today_wd - 1

    if start_min == end_min:
        in_window = today_wd in days
        window_date = now_local.strftime("%Y-%m-%d")
    elif start_min < end_min:
        # Normal daytime window, e.g. 09:00 -> 23:00
        in_window = (today_wd in days) and (start_min <= cur_min < end_min)
        window_date = now_local.strftime("%Y-%m-%d")
    else:
        # Overnight cross-midnight window, e.g. 22:00 -> 06:00
        if cur_min >= start_min:
            in_window = today_wd in days
            window_date = now_local.strftime("%Y-%m-%d")
        elif cur_min < end_min:
            in_window = yesterday_wd in days
            window_date = (now_local - timedelta(days=1)).strftime("%Y-%m-%d")
        else:
            in_window = False
            window_date = now_local.strftime("%Y-%m-%d")

    window_key = f"{window_date}|{cfg.schedule_start}-{cfg.schedule_end}"
    return {
        "enabled": bool(cfg.schedule_enabled),
        "in_window": bool(in_window),
        "window_key": window_key,
        "local_time": now_local.strftime("%H:%M"),
        "local_weekday": today_wd,
        "timezone": cfg.schedule_timezone or "Asia/Shanghai",
        "start": cfg.schedule_start,
        "end": cfg.schedule_end,
        "auto_start": bool(cfg.schedule_auto_start),
    }


GPU_PRESETS: dict[str, dict[str, Any]] = {
    "L4": {
        "label": "NVIDIA L4 (24 GB)",
        "vram_gb": 24,
        "est_cu_hr": 2.73,
        "recommended_quant": "UD-IQ4_XS",
        "recommended_ctx": 32768,
        "recommended_ncmoe": 2,
        "recommended_ngram_gpu": False,
        "note": "性价比最高，全显存跑 UD-IQ4_XS (~40 t/s)",
    },
    "G4": {
        "label": "RTX PRO 6000 Blackwell (96 GB)",
        "vram_gb": 96,
        "est_cu_hr": 8.71,
        "recommended_quant": "UD-Q8_K_XL",
        "recommended_ctx": 131072,
        "recommended_ncmoe": 0,
        "recommended_ngram_gpu": True,
        "note": "旗舰 96GB，可把 Q8 主权重 + 完整 n-gram 表全锁进显存",
    },
    "A100": {
        "label": "NVIDIA A100 (40/80 GB)",
        "vram_gb": 40,
        "est_cu_hr": 6.5,
        "recommended_quant": "UD-Q4_K_XL",
        "recommended_ctx": 65536,
        "recommended_ncmoe": 0,
        "recommended_ngram_gpu": False,
        "note": "高带宽 HBM，适合高并发与高质量 4/5-bit 推理",
    },
    "T4": {
        "label": "NVIDIA T4 (16 GB)",
        "vram_gb": 16,
        "est_cu_hr": 1.6,
        "recommended_quant": "UD-Q2_K_XL",
        "recommended_ctx": 16384,
        "recommended_ncmoe": 14,
        "recommended_ngram_gpu": False,
        "note": "入门低耗档，需卸载部分 MoE 层到内存",
    },
    "H100": {
        "label": "NVIDIA H100 (80 GB)",
        "vram_gb": 80,
        "est_cu_hr": 18.0,
        "recommended_quant": "UD-Q8_K_XL",
        "recommended_ctx": 65536,
        "recommended_ncmoe": 0,
        "recommended_ngram_gpu": True,
        "note": "顶级算力但费率高，纯推理建议优先选 G4",
    },
}

QUANT_OPTIONS = [
    {"id": "auto", "label": "auto (按显卡自动匹配)", "size": "自动"},
    {"id": "UD-Q8_K_XL", "label": "UD-Q8_K_XL / Q8_0 (近无损 8-bit)", "size": "37.8 + 20.3 GiB"},
    {"id": "UD-Q5_K_XL", "label": "UD-Q5_K_XL / Q5_K_M (高精 5-bit)", "size": "25.9 + 14.3 GiB"},
    {"id": "UD-Q4_K_XL", "label": "UD-Q4_K_XL / Q4_K_M (基准 4-bit)", "size": "23.0 + 10.7 GiB"},
    {"id": "UD-IQ4_XS", "label": "UD-IQ4_XS / IQ4_XS (L4 甜点 4-bit)", "size": "19.1 + 10.7 GiB"},
    {"id": "UD-Q3_K_XL", "label": "UD-Q3_K_XL / Q3_K_M (紧凑 3-bit)", "size": "18.0 + 10.7 GiB"},
    {"id": "UD-Q2_K_XL", "label": "UD-Q2_K_XL / Q2_K (T4 极省 2-bit)", "size": "15.1 + 10.7 GiB"},
    {"id": "GSQ-RCO-IQ2_S", "label": "GSQ-RCO-IQ2_S (超低显存 2-bit)", "size": "12.5 + 20.3 GiB"},
]

MODEL_PRESETS = [
    {
        "repo": "unsloth/Qwen4-35B-A3B-GGUF",
        "label": "Qwen4-35B-A3B 官方原版 (Unsloth Dynamic)",
        "group": "Qwen4 系列",
        "min_gpu": "T4 / 推荐 L4, G4",
        "tag": "默认推荐",
    },
    {
        "repo": "OS-Software/Qwen4-35B-A3B-Uncensored-Heretic-v3-GGUF",
        "label": "Qwen4-35B-A3B Heretic v3 无审查版 (双分片)",
        "group": "Qwen4 系列",
        "min_gpu": "T4 / 推荐 L4, G4",
        "tag": "无审查",
    },
    {
        "repo": "synthetic0x/Qwen4-35B-A3B-Heretic-GGUF",
        "label": "Qwen4-35B-A3B Heretic 无审查版 (单文件)",
        "group": "Qwen4 系列",
        "min_gpu": "推荐 A100, G4",
        "tag": "无审查",
    },
    {
        "repo": "unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF",
        "label": "Qwen3-Coder-30B-A3B 代码专精 MoE",
        "group": "Qwen3 / 推理 / 代码",
        "min_gpu": "推荐 L4, A100, G4",
        "tag": "代码专精",
    },
    {
        "repo": "unsloth/Qwen3-30B-A3B-GGUF",
        "label": "Qwen3-30B-A3B 通用 MoE",
        "group": "Qwen3 / 推理 / 代码",
        "min_gpu": "推荐 L4, A100",
        "tag": "MoE",
    },
    {
        "repo": "unsloth/Qwen3-32B-GGUF",
        "label": "Qwen3-32B 稠密主力版",
        "group": "Qwen3 / 推理 / 代码",
        "min_gpu": "推荐 L4, A100, G4",
        "tag": "稠密 32B",
    },
    {
        "repo": "unsloth/Qwen3-14B-GGUF",
        "label": "Qwen3-14B 轻量高速版",
        "group": "Qwen3 / 推理 / 代码",
        "min_gpu": "T4 即可满血",
        "tag": "轻量高速",
    },
    {
        "repo": "unsloth/DeepSeek-R1-Distill-Qwen-32B-GGUF",
        "label": "DeepSeek-R1-Distill-Qwen-32B 强推理",
        "group": "Qwen3 / 推理 / 代码",
        "min_gpu": "推荐 L4, A100, G4",
        "tag": "深度推理",
    },
    {
        "repo": "unsloth/QwQ-32B-GGUF",
        "label": "QwQ-32B 深度思考推理模型",
        "group": "Qwen3 / 推理 / 代码",
        "min_gpu": "推荐 L4, A100, G4",
        "tag": "深度推理",
    },
    {
        "repo": "unsloth/gemma-4-26B-A4B-it-GGUF",
        "label": "Gemma-4-26B-A4B-it (Google MoE 多模态)",
        "group": "Gemma 4 / Llama / Mistral",
        "min_gpu": "推荐 L4, A100, G4",
        "tag": "Google MoE",
    },
    {
        "repo": "unsloth/gemma-4-31B-it-GGUF",
        "label": "Gemma-4-31B-it (Google 稠密旗舰)",
        "group": "Gemma 4 / Llama / Mistral",
        "min_gpu": "推荐 L4, A100, G4",
        "tag": "Google 31B",
    },
    {
        "repo": "unsloth/Mistral-Small-3.1-24B-Instruct-2503-GGUF",
        "label": "Mistral-Small-3.1-24B-Instruct",
        "group": "Gemma 4 / Llama / Mistral",
        "min_gpu": "推荐 L4, A100",
        "tag": "24B 均衡",
    },
    {
        "repo": "unsloth/Llama-3.3-70B-Instruct-GGUF",
        "label": "Llama-3.3-70B-Instruct (大杯旗舰)",
        "group": "Gemma 4 / Llama / Mistral",
        "min_gpu": "推荐 G4 96GB / A100-80G",
        "tag": "70B 大模型",
    },
]

CTX_PRESETS = [
    {"value": "auto", "label": "auto（按显卡自动：T4=16K / L4=32K / A100=64K / G4=128K）"},
    {"value": "8192", "label": "8,192 (8K · 极省显存)"},
    {"value": "16384", "label": "16,384 (16K · T4 推荐)"},
    {"value": "32768", "label": "32,768 (32K · L4 推荐)"},
    {"value": "65536", "label": "65,536 (64K · A100 推荐)"},
    {"value": "131072", "label": "131,072 (128K · G4 96GB 推荐)"},
    {"value": "262144", "label": "262,144 (256K · G4 超长文)"},
    {"value": "524288", "label": "524,288 (512K · 极限长文)"},
    {"value": "1048576", "label": "1,048,576 (1M · Qwen4 原生满血上限)"},
]


@dataclass
class DeployConfig:
    account_id: str = "default"
    session: str = "colab-llm"
    gpu: str = "L4"
    hf_repo: str = "unsloth/Qwen4-35B-A3B-GGUF"
    quant: str = "auto"
    ctx_size: str = "auto"
    n_cpu_moe: str = "auto"
    ngram_on_gpu: str = "auto"  # auto | 1 | 0
    thinking: str = "off"  # on | off
    enable_vision: bool = False
    enable_mtp: bool = True
    api_key: str = ""  # legacy single-key field kept for backward compatibility
    hf_token: str = ""
    idle_stop_minutes: int = 0  # 0 = disabled
    # Scheduled active window (e.g. daytime-only auto-start / nighttime auto-release GPU)
    schedule_enabled: bool = False
    schedule_start: str = "09:00"
    schedule_end: str = "23:00"
    schedule_days: list[int] = field(default_factory=lambda: [1, 2, 3, 4, 5, 6, 7])
    schedule_timezone: str = "Asia/Shanghai"
    schedule_auto_start: bool = True


@dataclass
class ApiKeyRecord:
    id: str
    name: str
    key: str
    enabled: bool = True
    allowed_models: list[str] = field(default_factory=list)
    note: str = ""
    created_at: str = ""
    last_used_at: str = ""
    request_count: int = 0


@dataclass
class RequestMetric:
    ts: float
    model: str
    instance_id: str = ""
    api_key_id: str = ""
    api_key_name: str = ""
    path: str = "/v1/chat/completions"
    status_code: int = 200
    duration_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    stream: bool = False
    source: str = "gateway"
    error: str = ""


@dataclass
class InstanceRuntime:
    phase: str = "idle"  # idle | deploying | starting | running | paused | stopping | stopped | error
    active_gpu: str = ""
    service_accepting_traffic: bool = False
    tunnel_connected: bool = False
    remote_healthy: bool = False
    last_error: str = ""
    deploy_summary: dict[str, Any] = field(default_factory=dict)
    total_api_requests: int = 0
    last_api_activity_ts: float = 0.0
    updated_at: str = ""


@dataclass
class ModelInstance:
    id: str
    name: str
    model_alias: str
    config: DeployConfig
    tunnel_port: int
    created_at: str = ""
    runtime: InstanceRuntime = field(default_factory=InstanceRuntime)
    _op_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False, compare=False)
    _active_proc: asyncio.subprocess.Process | None = field(default=None, repr=False, compare=False)
    _deploy_task: asyncio.Task[None] | None = field(default=None, repr=False, compare=False)
    _stop_task: asyncio.Task[dict[str, Any]] | None = field(default=None, repr=False, compare=False)
    _tunnel_proc: asyncio.subprocess.Process | None = field(default=None, repr=False, compare=False)
    _tunnel_task: asyncio.Task[None] | None = field(default=None, repr=False, compare=False)
    _manual_stopped_window_key: str = field(default="", repr=False, compare=False)
    _schedule_retry_after_ts: float = field(default=0.0, repr=False, compare=False)

    def idle_remaining_seconds(self) -> int | None:
        idle_min = self.config.idle_stop_minutes
        if (
            idle_min > 0
            and self.runtime.phase in ("running", "paused")
            and self.runtime.last_api_activity_ts > 0
        ):
            elapsed = time.time() - self.runtime.last_api_activity_ts
            return max(0, int(idle_min * 60 - elapsed))
        return None

    def to_persisted_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "model_alias": self.model_alias,
            "tunnel_port": self.tunnel_port,
            "created_at": self.created_at,
            "config": asdict(self.config),
            "deploy_summary": self.runtime.deploy_summary,
        }

    def to_snapshot_dict(self, *, account_name: str = "") -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "model_alias": self.model_alias,
            "account_id": self.config.account_id,
            "account_name": account_name or self.config.account_id,
            "tunnel_port": self.tunnel_port,
            "created_at": self.created_at,
            "config": asdict(self.config),
            "runtime": asdict(self.runtime),
            "idle_remaining_seconds": self.idle_remaining_seconds(),
            "schedule_status": evaluate_schedule_window(self.config),
        }


@dataclass
class AccountRuntime:
    authenticated: bool = False
    oauth_pending: bool = False
    oauth_url: str = ""
    cu_balance: float | None = None
    cu_rate: float | None = None
    active_assignments: int = 0
    sessions: list[str] = field(default_factory=list)
    sessions_detail: list[dict[str, Any]] = field(default_factory=list)
    gpu_availability: dict[str, dict[str, Any]] = field(default_factory=dict)
    gpu_checked_at: str = ""
    last_error: str = ""
    updated_at: str = ""


@dataclass
class ColabAccount:
    id: str
    name: str
    home_dir: str
    email: str = ""
    note: str = ""
    created_at: str = ""
    runtime: AccountRuntime = field(default_factory=AccountRuntime)
    _oauth_proc: asyncio.subprocess.Process | None = field(default=None, repr=False, compare=False)

    def to_persisted_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "email": self.email,
            "note": self.note,
            "home_dir": self.home_dir,
            "created_at": self.created_at,
        }

    def to_snapshot_dict(self, *, is_default: bool = False, instance_count: int = 0) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "email": self.email,
            "note": self.note,
            "home_dir": self.home_dir,
            "created_at": self.created_at,
            "is_default": is_default,
            "instance_count": instance_count,
            "runtime": asdict(self.runtime),
        }


@dataclass
class RuntimeState:
    authenticated: bool = False
    oauth_pending: bool = False
    oauth_url: str = ""
    cu_balance: float | None = None
    cu_rate: float | None = None
    active_assignments: int = 0
    sessions: list[str] = field(default_factory=list)
    sessions_detail: list[dict[str, Any]] = field(default_factory=list)
    active_gpu: str = ""
    gpu_availability: dict[str, dict[str, Any]] = field(default_factory=dict)
    gpu_checked_at: str = ""
    phase: str = "idle"
    service_accepting_traffic: bool = False
    tunnel_connected: bool = False
    remote_healthy: bool = False
    last_error: str = ""
    deploy_summary: dict[str, Any] = field(default_factory=dict)
    total_api_requests: int = 0
    last_api_activity_ts: float = 0.0
    updated_at: str = ""


class ColabServiceController:
    def __init__(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.state = RuntimeState(updated_at=self._now_iso())

        self.accounts: dict[str, ColabAccount] = {}
        self.default_account_id: str = "default"
        self.instances: dict[str, ModelInstance] = {}
        self.default_instance_id: str = ""
        self.api_keys: list[ApiKeyRecord] = []
        self._api_key_map: dict[str, ApiKeyRecord] = {}
        self.require_api_key: bool = False

        self._logs: deque[dict[str, str]] = deque(maxlen=1000)
        self._metrics: deque[RequestMetric] = deque(maxlen=20000)
        self._subscribers: set[asyncio.Queue[dict[str, str]]] = set()

        self._watchdog_task: asyncio.Task[None] | None = None
        self._usage_dirty_count: int = 0
        self._local_http: httpx.AsyncClient | None = None
        self._outbound_http: httpx.AsyncClient | None = None
        self._hf_cache: dict[str, tuple[float, dict[str, Any]]] = {}

        self._load_state()
        self._load_metrics()
        self._rebuild_api_key_index()
        self._sync_aggregate_state()

    def local_http_client(self) -> httpx.AsyncClient:
        """Shared high-throughput HTTP/1.1 Keep-Alive pool for localhost SSH tunnels (trust_env=False)."""
        if self._local_http is None or self._local_http.is_closed:
            self._local_http = httpx.AsyncClient(
                trust_env=False,
                limits=httpx.Limits(
                    max_connections=256,
                    max_keepalive_connections=128,
                    keepalive_expiry=90.0,
                ),
                timeout=httpx.Timeout(connect=10.0, read=600.0, write=60.0, pool=10.0),
            )
        return self._local_http

    def outbound_http_client(self) -> httpx.AsyncClient:
        """Shared proxy-aware HTTP Keep-Alive pool for Google Colab / OAuth2 / HuggingFace APIs."""
        if self._outbound_http is None or self._outbound_http.is_closed:
            self._outbound_http = httpx.AsyncClient(
                trust_env=True,
                follow_redirects=True,
                limits=httpx.Limits(
                    max_connections=64,
                    max_keepalive_connections=32,
                    keepalive_expiry=60.0,
                ),
                timeout=httpx.Timeout(connect=10.0, read=20.0, write=15.0, pool=10.0),
            )
        return self._outbound_http

    def _rebuild_api_key_index(self) -> None:
        self._api_key_map = {rec.key: rec for rec in self.api_keys}

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")

    @property
    def config(self) -> DeployConfig:
        inst = self._primary_instance()
        if inst is not None:
            return inst.config
        return DeployConfig(
            session=os.environ.get("DEFAULT_SESSION", "colab-llm"),
            gpu=os.environ.get("DEFAULT_GPU", "L4"),
            api_key="",
        )

    def _primary_instance(self) -> ModelInstance | None:
        if self.default_instance_id and self.default_instance_id in self.instances:
            return self.instances[self.default_instance_id]
        if self.instances:
            first_id = next(iter(self.instances))
            self.default_instance_id = first_id
            return self.instances[first_id]
        return None

    def get_instance(self, instance_id: str | None = None) -> ModelInstance:
        if instance_id:
            inst = self.instances.get(instance_id)
            if inst is None:
                raise KeyError(f"模型实例不存在: {instance_id}")
            return inst
        inst = self._primary_instance()
        if inst is None:
            raise KeyError("尚未创建任何模型实例，请先新建一个模型实例。")
        return inst

    def _default_home_dir(self) -> str:
        return os.environ.get("HOME") or str(Path.home())

    def get_account(self, account_id: str | None = None) -> ColabAccount:
        if account_id:
            acc = self.accounts.get(account_id)
            if acc is None:
                raise KeyError(f"Colab 账号不存在: {account_id}")
            return acc
        if self.default_account_id and self.default_account_id in self.accounts:
            return self.accounts[self.default_account_id]
        if self.accounts:
            first_id = next(iter(self.accounts))
            self.default_account_id = first_id
            return self.accounts[first_id]
        raise KeyError("尚未配置任何 Colab 账号。")

    def _account_name(self, account_id: str) -> str:
        acc = self.accounts.get(account_id)
        return acc.name if acc else account_id

    def _instance_snapshot(self, inst: ModelInstance) -> dict[str, Any]:
        return inst.to_snapshot_dict(account_name=self._account_name(inst.config.account_id))

    def list_accounts(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for inst in self.instances.values():
            counts[inst.config.account_id] = counts.get(inst.config.account_id, 0) + 1
        return {
            "default_account_id": self.default_account_id,
            "accounts": [
                acc.to_snapshot_dict(
                    is_default=(acc.id == self.default_account_id),
                    instance_count=counts.get(acc.id, 0),
                )
                for acc in self.accounts.values()
            ],
        }

    def create_account(self, *, name: str, note: str = "", email: str = "") -> ColabAccount:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("账号名称不能为空")
        acc_id = f"acc_{secrets.token_hex(4)}"
        home_dir = str((ACCOUNTS_DIR / acc_id).resolve())
        Path(home_dir).mkdir(parents=True, exist_ok=True)
        acc = ColabAccount(
            id=acc_id,
            name=clean_name,
            email=email.strip(),
            note=note.strip(),
            home_dir=home_dir,
            created_at=self._now_iso(),
            runtime=AccountRuntime(updated_at=self._now_iso()),
        )
        self.accounts[acc_id] = acc
        if not self.default_account_id or self.default_account_id not in self.accounts:
            self.default_account_id = acc_id
        self._save_state()
        self._sync_aggregate_state()
        self.emit_log(f"Created Colab account '{acc.name}' ({acc.id}).")
        return acc

    def update_account(self, account_id: str, patch: dict[str, Any]) -> ColabAccount:
        acc = self.get_account(account_id)
        if "name" in patch and patch["name"] is not None:
            clean_name = str(patch["name"]).strip()
            if not clean_name:
                raise ValueError("账号名称不能为空")
            acc.name = clean_name
        if "email" in patch and patch["email"] is not None:
            acc.email = str(patch["email"]).strip()
        if "note" in patch and patch["note"] is not None:
            acc.note = str(patch["note"]).strip()
        if patch.get("set_default"):
            self.default_account_id = acc.id
        acc.runtime.updated_at = self._now_iso()
        self._save_state()
        self._sync_aggregate_state()
        self.emit_log(f"Updated Colab account '{acc.name}' ({acc.id}).")
        return acc

    async def delete_account(self, account_id: str) -> dict[str, Any]:
        acc = self.get_account(account_id)
        if len(self.accounts) <= 1:
            raise ValueError("至少需要保留 1 个 Colab 账号，不能删除最后一个账号。")
        bound = [inst.name for inst in self.instances.values() if inst.config.account_id == acc.id]
        if bound:
            raise ValueError(
                f"账号「{acc.name}」仍绑定了模型实例（{', '.join(bound)}），请先切换这些模型的绑定账号或删除对应实例。"
            )
        if acc._oauth_proc and acc._oauth_proc.returncode is None:
            acc._oauth_proc.kill()
            await acc._oauth_proc.wait()
        self.accounts.pop(acc.id, None)
        if self.default_account_id == acc.id:
            self.default_account_id = next(iter(self.accounts))
        # Clean up isolated account directory ONLY if inside ACCOUNTS_DIR (never touch /data/home)
        try:
            acc_path = Path(acc.home_dir).resolve()
            if ACCOUNTS_DIR.resolve() in acc_path.parents and acc_path.exists():
                shutil.rmtree(acc_path, ignore_errors=True)
        except Exception:
            pass
        self._save_state()
        self._sync_aggregate_state()
        self.emit_log(f"Deleted Colab account '{acc.name}' ({acc.id}).", level="warn")
        return self.snapshot()

    def _load_state(self) -> None:
        valid_cfg_keys = {f.name for f in DeployConfig.__dataclass_fields__.values()}
        valid_key_fields = {f.name for f in ApiKeyRecord.__dataclass_fields__.values()}
        raw: dict[str, Any] = {}
        if STATE_FILE.exists():
            try:
                raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            except Exception:
                raw = {}

        # Load Colab accounts (v3) or auto-migrate existing primary HOME as 'default' (zero re-login)
        accounts_migrated = False
        if isinstance(raw.get("accounts"), list) and raw["accounts"]:
            for item in raw["accounts"]:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                acc_id = str(item["id"]).strip()
                home_dir = str(item.get("home_dir") or "").strip()
                if not home_dir:
                    home_dir = self._default_home_dir() if acc_id == "default" else str((ACCOUNTS_DIR / acc_id).resolve())
                self.accounts[acc_id] = ColabAccount(
                    id=acc_id,
                    name=str(item.get("name") or ("主账号" if acc_id == "default" else acc_id)),
                    email=str(item.get("email") or ""),
                    note=str(item.get("note") or ""),
                    home_dir=home_dir,
                    created_at=str(item.get("created_at") or self._now_iso()),
                    runtime=AccountRuntime(updated_at=self._now_iso()),
                )
            self.default_account_id = str(raw.get("default_account_id") or "")
        if not self.accounts:
            self.accounts["default"] = ColabAccount(
                id="default",
                name="主账号",
                email="",
                note="默认 Colab 账号（保留既有登录态）",
                home_dir=self._default_home_dir(),
                created_at=self._now_iso(),
                runtime=AccountRuntime(updated_at=self._now_iso()),
            )
            self.default_account_id = "default"
            accounts_migrated = True
        elif self.default_account_id not in self.accounts:
            self.default_account_id = "default" if "default" in self.accounts else next(iter(self.accounts))

        # Load API keys (v2)
        if isinstance(raw.get("api_keys"), list):
            for item in raw["api_keys"]:
                if isinstance(item, dict) and item.get("id") and item.get("key"):
                    filtered = {k: v for k, v in item.items() if k in valid_key_fields}
                    self.api_keys.append(ApiKeyRecord(**filtered))
        self.require_api_key = bool(raw.get("require_api_key", False))

        # Load instances (v2) or migrate from v1
        used_ports: set[int] = set()
        if isinstance(raw.get("instances"), list) and raw["instances"]:
            for item in raw["instances"]:
                if not isinstance(item, dict):
                    continue
                cfg_data = item.get("config") or {}
                cfg = DeployConfig(**{k: v for k, v in cfg_data.items() if k in valid_cfg_keys})
                if not cfg.account_id or cfg.account_id not in self.accounts:
                    cfg.account_id = self.default_account_id
                inst_id = _slugify_id(str(item.get("id") or cfg.session), fallback="colab-llm")
                while inst_id in self.instances:
                    inst_id = f"{inst_id}-{len(self.instances) + 1}"
                port = int(item.get("tunnel_port") or 0)
                if port <= 0 or port in used_ports or port in _RESERVED_PORTS:
                    port = _allocate_tunnel_port(used_ports)
                used_ports.add(port)
                alias = _slugify_id(
                    str(item.get("model_alias") or _derive_model_alias(cfg.hf_repo, inst_id)),
                    fallback=inst_id,
                )
                name = str(item.get("name") or _derive_display_name(cfg.hf_repo, inst_id))
                inst = ModelInstance(
                    id=inst_id,
                    name=name,
                    model_alias=alias,
                    config=cfg,
                    tunnel_port=port,
                    created_at=str(item.get("created_at") or self._now_iso()),
                    runtime=InstanceRuntime(
                        deploy_summary=dict(item.get("deploy_summary") or {}),
                        updated_at=self._now_iso(),
                    ),
                )
                self.instances[inst_id] = inst
            self.default_instance_id = str(raw.get("default_instance_id") or "")
        else:
            # Migrate v1 single config or bootstrap default instance
            cfg_data = raw.get("config") if isinstance(raw.get("config"), dict) else {}
            if cfg_data:
                cfg = DeployConfig(**{k: v for k, v in cfg_data.items() if k in valid_cfg_keys})
            else:
                cfg = DeployConfig(
                    account_id=self.default_account_id,
                    session=os.environ.get("DEFAULT_SESSION", "colab-llm"),
                    gpu=os.environ.get("DEFAULT_GPU", "L4"),
                    api_key=os.environ.get("GATEWAY_API_KEY", ""),
                )
            if not cfg.account_id or cfg.account_id not in self.accounts:
                cfg.account_id = self.default_account_id
            inst_id = _slugify_id(cfg.session, fallback="colab-llm")
            port = _allocate_tunnel_port(used_ports)
            inst = ModelInstance(
                id=inst_id,
                name=_derive_display_name(cfg.hf_repo, "Qwen4-35B-A3B"),
                model_alias=_derive_model_alias(cfg.hf_repo, inst_id),
                config=cfg,
                tunnel_port=port,
                created_at=self._now_iso(),
                runtime=InstanceRuntime(
                    deploy_summary=dict(raw.get("deploy_summary") or {}),
                    updated_at=self._now_iso(),
                ),
            )
            self.instances[inst_id] = inst
            self.default_instance_id = inst_id

        # Auto-migrate legacy GATEWAY_API_KEY / config.api_key into multi-API-key store
        legacy_keys: list[tuple[str, str]] = []
        env_key = os.environ.get("GATEWAY_API_KEY", "").strip()
        if env_key:
            legacy_keys.append(("环境变量默认 Key (GATEWAY_API_KEY)", env_key))
        for inst in self.instances.values():
            if inst.config.api_key.strip():
                legacy_keys.append((f"已迁移 Key ({inst.name})", inst.config.api_key.strip()))
                inst.config.api_key = ""

        existing_secret_set = {k.key for k in self.api_keys}
        migrated = False
        for label, secret in legacy_keys:
            if secret and secret not in existing_secret_set:
                self.api_keys.append(
                    ApiKeyRecord(
                        id=f"key_{secrets.token_hex(4)}",
                        name=label,
                        key=secret,
                        enabled=True,
                        allowed_models=[],
                        note="自动迁移自旧版单 Key 配置",
                        created_at=self._now_iso(),
                    )
                )
                existing_secret_set.add(secret)
                self.require_api_key = True
                migrated = True

        if migrated or accounts_migrated or not STATE_FILE.exists():
            self._save_state()

    def _save_state(self) -> None:
        primary = self._primary_instance()
        payload = {
            "version": 3,
            "default_account_id": self.default_account_id,
            "accounts": [acc.to_persisted_dict() for acc in self.accounts.values()],
            "default_instance_id": self.default_instance_id,
            "require_api_key": self.require_api_key,
            "api_keys": [asdict(k) for k in self.api_keys],
            "instances": [inst.to_persisted_dict() for inst in self.instances.values()],
            # Backward-compatible mirrors
            "config": asdict(primary.config) if primary else asdict(DeployConfig()),
            "deploy_summary": primary.runtime.deploy_summary if primary else {},
        }
        STATE_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _save_config(self) -> None:
        self._save_state()

    # ------------------------------------------------------------------
    # Request / Token / Latency Analytics (Sub2API / Codex2API Dashboard)
    # ------------------------------------------------------------------
    def _load_metrics(self) -> None:
        if not METRICS_FILE.exists():
            return
        valid_fields = {f.name for f in RequestMetric.__dataclass_fields__.values()}
        cutoff = time.time() - 30 * 86400
        try:
            lines = METRICS_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
            for raw_ln in lines[-20000:]:
                raw_ln = raw_ln.strip()
                if not raw_ln:
                    continue
                try:
                    obj = json.loads(raw_ln)
                    if isinstance(obj, dict) and float(obj.get("ts", 0)) >= cutoff:
                        filtered = {k: v for k, v in obj.items() if k in valid_fields}
                        self._metrics.append(RequestMetric(**filtered))
                except Exception:
                    continue
        except Exception:
            pass

    def record_request_metric(
        self,
        *,
        model: str,
        path: str = "/v1/chat/completions",
        status_code: int = 200,
        duration_ms: float = 0.0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        stream: bool = False,
        instance_id: str = "",
        api_key: ApiKeyRecord | None = None,
        source: str = "gateway",
        error: str = "",
    ) -> RequestMetric:
        if total_tokens <= 0 and (prompt_tokens > 0 or completion_tokens > 0):
            total_tokens = prompt_tokens + completion_tokens
        rec = RequestMetric(
            ts=time.time(),
            model=(model or "unknown").strip(),
            instance_id=instance_id,
            api_key_id=api_key.id if api_key else "",
            api_key_name=api_key.name if api_key else ("控制台对话" if source == "console_chat" else "匿名/免鉴权"),
            path=path,
            status_code=int(status_code),
            duration_ms=round(max(0.0, float(duration_ms)), 1),
            prompt_tokens=max(0, int(prompt_tokens)),
            completion_tokens=max(0, int(completion_tokens)),
            total_tokens=max(0, int(total_tokens)),
            stream=bool(stream),
            source=source,
            error=(error or "")[:240],
        )
        self._metrics.append(rec)
        try:
            with METRICS_FILE.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(asdict(rec), ensure_ascii=False) + "\n")
        except Exception:
            pass
        return rec

    @staticmethod
    def _infer_protocol(path: str, source: str) -> str:
        p = (path or "").lower()
        if source == "console_chat" or "/api/admin/chat" in p:
            return "chat"
        if "/messages" in p or "/anthropic/" in p:
            return "anthropic"
        if "/v1beta/" in p or "/gemini/" in p:
            return "gemini"
        return "openai"

    def _filter_usage_records(
        self,
        *,
        range_key: str = "7d",
        model: str = "",
        api_key: str = "",
        protocol: str = "all",
        status: str = "all",
        stream_mode: str = "all",
        q: str = "",
    ) -> list[RequestMetric]:
        now_ts = time.time()
        range_map = {
            "1h": 3600.0,
            "24h": 86400.0,
            "7d": 7 * 86400.0,
            "30d": 30 * 86400.0,
            "all": 0.0,
        }
        window = range_map.get(range_key, 7 * 86400.0)
        cutoff = now_ts - window if window > 0 else 0.0
        q_low = (q or "").strip().lower()
        model_f = (model or "").strip()
        key_f = (api_key or "").strip()
        proto_f = (protocol or "all").strip().lower()
        status_f = (status or "all").strip().lower()
        stream_f = (stream_mode or "all").strip().lower()

        matched: list[RequestMetric] = []
        for r in reversed(self._metrics):
            if cutoff > 0 and r.ts < cutoff:
                continue
            if model_f and r.model != model_f:
                continue
            if key_f and r.api_key_name != key_f:
                continue
            r_proto = self._infer_protocol(r.path, r.source)
            if proto_f != "all" and r_proto != proto_f:
                continue
            if status_f == "2xx" and not (200 <= r.status_code < 300):
                continue
            elif status_f == "4xx" and not (400 <= r.status_code < 500):
                continue
            elif status_f == "5xx" and r.status_code < 500:
                continue
            elif status_f == "errors" and r.status_code < 400:
                continue
            if stream_f == "stream" and not r.stream:
                continue
            elif stream_f == "sync" and r.stream:
                continue
            if q_low:
                hay = f"{r.model} {r.api_key_name} {r.path} {r.error} {r.status_code} {r_proto}".lower()
                if q_low not in hay:
                    continue
            matched.append(r)
        return matched

    def get_usage_logs(
        self,
        *,
        range_key: str = "7d",
        model: str = "",
        api_key: str = "",
        protocol: str = "all",
        status: str = "all",
        stream_mode: str = "all",
        q: str = "",
        page: int = 1,
        page_size: int = 20,
        tz_name: str = "Asia/Shanghai",
    ) -> dict[str, Any]:
        tz = _resolve_tz(tz_name)
        all_recs = list(self._metrics)
        filter_models = sorted({r.model for r in all_recs if r.model and r.model != "-"})
        filter_keys = sorted({r.api_key_name for r in all_recs if r.api_key_name})

        matched = self._filter_usage_records(
            range_key=range_key,
            model=model,
            api_key=api_key,
            protocol=protocol,
            status=status,
            stream_mode=stream_mode,
            q=q,
        )

        total = len(matched)
        err_4xx = sum(1 for r in matched if 400 <= r.status_code < 500)
        err_5xx = sum(1 for r in matched if r.status_code >= 500)
        errors = err_4xx + err_5xx
        ok_count = total - errors
        prompt_sum = sum(r.prompt_tokens for r in matched)
        comp_sum = sum(r.completion_tokens for r in matched)
        tok_sum = sum(r.total_tokens for r in matched)
        dur_vals = [r.duration_ms for r in matched if r.duration_ms > 0]
        avg_dur = round(sum(dur_vals) / len(dur_vals), 1) if dur_vals else 0.0
        tps_vals = [
            r.completion_tokens / (r.duration_ms / 1000.0)
            for r in matched
            if r.completion_tokens > 0 and r.duration_ms > 50
        ]
        avg_tps = round(sum(tps_vals) / len(tps_vals), 1) if tps_vals else 0.0

        key_agg: dict[str, dict[str, Any]] = {}
        model_agg: dict[str, dict[str, Any]] = {}
        for r in matched:
            kn = r.api_key_name or "匿名/免鉴权"
            ka = key_agg.setdefault(
                kn,
                {"name": kn, "requests": 0, "errors": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "_dur": 0.0},
            )
            ka["requests"] += 1
            if r.status_code >= 400:
                ka["errors"] += 1
            ka["prompt_tokens"] += r.prompt_tokens
            ka["completion_tokens"] += r.completion_tokens
            ka["total_tokens"] += r.total_tokens
            ka["_dur"] += r.duration_ms

            mn = r.model or "unknown"
            ma = model_agg.setdefault(
                mn,
                {"name": mn, "requests": 0, "errors": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "_dur": 0.0},
            )
            ma["requests"] += 1
            if r.status_code >= 400:
                ma["errors"] += 1
            ma["prompt_tokens"] += r.prompt_tokens
            ma["completion_tokens"] += r.completion_tokens
            ma["total_tokens"] += r.total_tokens
            ma["_dur"] += r.duration_ms

        def _finalize_rank(agg: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
            rows = []
            for v in agg.values():
                cnt = max(1, v["requests"])
                rows.append(
                    {
                        "name": v["name"],
                        "requests": v["requests"],
                        "errors": v["errors"],
                        "prompt_tokens": v["prompt_tokens"],
                        "completion_tokens": v["completion_tokens"],
                        "total_tokens": v["total_tokens"],
                        "avg_duration_ms": round(v["_dur"] / cnt, 1),
                        "token_share": round((v["total_tokens"] / tok_sum) * 100.0, 1) if tok_sum > 0 else 0.0,
                    }
                )
            rows.sort(key=lambda x: (x["total_tokens"], x["requests"]), reverse=True)
            return rows[:50]

        safe_page_size = max(1, min(int(page_size), 200))
        safe_page = max(1, int(page))
        start = (safe_page - 1) * safe_page_size
        page_slice = matched[start : start + safe_page_size]

        items = []
        for idx, r in enumerate(page_slice):
            dt_local = datetime.fromtimestamp(r.ts, tz=tz)
            tps = (
                round(r.completion_tokens / (r.duration_ms / 1000.0), 1)
                if r.completion_tokens > 0 and r.duration_ms > 50
                else 0.0
            )
            items.append(
                {
                    "id": f"{int(r.ts * 1000)}_{start + idx}",
                    "ts": dt_local.strftime("%Y-%m-%d %H:%M:%S"),
                    "ts_short": dt_local.strftime("%m-%d %H:%M:%S"),
                    "ts_epoch": r.ts,
                    "protocol": self._infer_protocol(r.path, r.source),
                    "model": r.model,
                    "instance_id": r.instance_id,
                    "api_key_name": r.api_key_name,
                    "path": r.path,
                    "status_code": r.status_code,
                    "duration_ms": r.duration_ms,
                    "prompt_tokens": r.prompt_tokens,
                    "completion_tokens": r.completion_tokens,
                    "total_tokens": r.total_tokens,
                    "tps": tps,
                    "stream": r.stream,
                    "source": r.source,
                    "error": r.error,
                }
            )

        return {
            "total": total,
            "page": safe_page,
            "page_size": safe_page_size,
            "summary": {
                "total_requests": total,
                "success_requests": ok_count,
                "error_requests": errors,
                "err_4xx": err_4xx,
                "err_5xx": err_5xx,
                "success_rate": round((ok_count / total) * 100.0, 1) if total > 0 else 100.0,
                "prompt_tokens": prompt_sum,
                "completion_tokens": comp_sum,
                "total_tokens": tok_sum,
                "avg_duration_ms": avg_dur,
                "avg_tps": avg_tps,
            },
            "items": items,
            "rankings": {
                "by_key": _finalize_rank(key_agg),
                "by_model": _finalize_rank(model_agg),
            },
            "filter_options": {
                "models": filter_models,
                "api_keys": filter_keys,
            },
        }

    def export_usage_csv(
        self,
        *,
        range_key: str = "7d",
        model: str = "",
        api_key: str = "",
        protocol: str = "all",
        status: str = "all",
        stream_mode: str = "all",
        q: str = "",
        tz_name: str = "Asia/Shanghai",
    ) -> bytes:
        import csv
        import io

        tz = _resolve_tz(tz_name)
        matched = self._filter_usage_records(
            range_key=range_key,
            model=model,
            api_key=api_key,
            protocol=protocol,
            status=status,
            stream_mode=stream_mode,
            q=q,
        )
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "Time", "Protocol", "Status", "Model", "API Key", "Endpoint",
            "Mode", "Prompt Tokens", "Completion Tokens", "Total Tokens",
            "Duration (ms)", "Speed (t/s)", "Error",
        ])
        for r in matched:
            dt_str = datetime.fromtimestamp(r.ts, tz=tz).strftime("%Y-%m-%d %H:%M:%S")
            tps = (
                round(r.completion_tokens / (r.duration_ms / 1000.0), 1)
                if r.completion_tokens > 0 and r.duration_ms > 50
                else 0.0
            )
            writer.writerow([
                dt_str,
                self._infer_protocol(r.path, r.source),
                r.status_code,
                r.model,
                r.api_key_name,
                r.path,
                "stream" if r.stream else "sync",
                r.prompt_tokens,
                r.completion_tokens,
                r.total_tokens,
                r.duration_ms,
                tps,
                r.error,
            ])
        return ("\ufeff" + buf.getvalue()).encode("utf-8")

    def clear_usage_logs(self) -> int:
        cleared = len(self._metrics)
        self._metrics.clear()
        try:
            METRICS_FILE.write_text("", encoding="utf-8")
        except Exception:
            pass
        return cleared

    def get_dashboard_analytics(
        self,
        *,
        range_key: str = "24h",
        granularity: str = "auto",
        tz_name: str = "Asia/Shanghai",
    ) -> dict[str, Any]:
        tz = _resolve_tz(tz_name)
        now_ts = time.time()
        now_local = datetime.fromtimestamp(now_ts, tz=tz)
        today_start_ts = now_local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

        all_recs = list(self._metrics)
        today_recs = [r for r in all_recs if r.ts >= today_start_ts]
        recent_5m = [r for r in all_recs if r.ts >= now_ts - 300.0]

        today_requests = len(today_recs)
        today_errors = sum(1 for r in today_recs if r.status_code >= 400)
        today_prompt = sum(r.prompt_tokens for r in today_recs)
        today_completion = sum(r.completion_tokens for r in today_recs)
        today_tokens = sum(r.total_tokens for r in today_recs)

        total_requests = len(all_recs)
        total_errors = sum(1 for r in all_recs if r.status_code >= 400)
        total_prompt = sum(r.prompt_tokens for r in all_recs)
        total_completion = sum(r.completion_tokens for r in all_recs)
        total_tokens = sum(r.total_tokens for r in all_recs)

        rpm = round(len(recent_5m) / 5.0, 2)
        tpm = round(sum(r.total_tokens for r in recent_5m) / 5.0, 1)

        # Range & bucket setup
        rk = (range_key or "24h").lower()
        if rk == "1h":
            span_sec = 3600
            step_sec = 300  # 12 x 5m buckets
            fmt = "%H:%M"
        elif rk == "7d":
            span_sec = 7 * 86400
            step_sec = 86400 if granularity != "hour" else 3600 * 6
            fmt = "%m-%d" if step_sec >= 86400 else "%m-%d %H:00"
        elif rk == "30d":
            span_sec = 30 * 86400
            step_sec = 86400
            fmt = "%m-%d"
        else:
            rk = "24h"
            span_sec = 24 * 3600
            step_sec = 3600 if granularity != "day" else 86400
            fmt = "%H:00" if step_sec < 86400 else "%m-%d"

        range_start_ts = now_ts - span_sec
        # Align start to bucket boundary
        if step_sec >= 86400:
            aligned_start = (now_local - timedelta(seconds=span_sec)).replace(
                hour=0, minute=0, second=0, microsecond=0
            ).timestamp()
        else:
            aligned_start = (int(range_start_ts) // step_sec) * step_sec

        buckets: list[dict[str, Any]] = []
        bucket_index: dict[int, dict[str, Any]] = {}
        cur_t = aligned_start
        while cur_t <= now_ts + 1:
            idx = int((cur_t - aligned_start) // step_sec)
            lbl = datetime.fromtimestamp(cur_t, tz=tz).strftime(fmt)
            b = {
                "label": lbl,
                "ts": cur_t,
                "requests": 0,
                "errors": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "_dur_sum": 0.0,
                "avg_duration_ms": 0.0,
            }
            buckets.append(b)
            bucket_index[idx] = b
            cur_t += step_sec

        range_recs = [r for r in all_recs if r.ts >= aligned_start]
        durations: list[float] = []
        status_breakdown = {"2xx": 0, "4xx": 0, "5xx": 0}
        by_model: dict[str, dict[str, Any]] = {}
        by_key: dict[str, dict[str, Any]] = {}

        for r in range_recs:
            idx = int((r.ts - aligned_start) // step_sec)
            b = bucket_index.get(idx)
            if b is not None:
                b["requests"] += 1
                if r.status_code >= 400:
                    b["errors"] += 1
                b["prompt_tokens"] += r.prompt_tokens
                b["completion_tokens"] += r.completion_tokens
                b["total_tokens"] += r.total_tokens
                b["_dur_sum"] += r.duration_ms

            if r.duration_ms > 0:
                durations.append(r.duration_ms)
            if 200 <= r.status_code < 400:
                status_breakdown["2xx"] += 1
            elif 400 <= r.status_code < 500:
                status_breakdown["4xx"] += 1
            else:
                status_breakdown["5xx"] += 1

            ms = by_model.setdefault(
                r.model,
                {
                    "model": r.model,
                    "requests": 0,
                    "errors": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "_dur_sum": 0.0,
                },
            )
            ms["requests"] += 1
            if r.status_code >= 400:
                ms["errors"] += 1
            ms["prompt_tokens"] += r.prompt_tokens
            ms["completion_tokens"] += r.completion_tokens
            ms["total_tokens"] += r.total_tokens
            ms["_dur_sum"] += r.duration_ms

            kname = r.api_key_name or "匿名"
            ks = by_key.setdefault(
                kname,
                {"key_name": kname, "requests": 0, "errors": 0, "total_tokens": 0},
            )
            ks["requests"] += 1
            if r.status_code >= 400:
                ks["errors"] += 1
            ks["total_tokens"] += r.total_tokens

        trend_out = []
        for b in buckets:
            cnt = b["requests"]
            trend_out.append({
                "label": b["label"],
                "requests": cnt,
                "errors": b["errors"],
                "prompt_tokens": b["prompt_tokens"],
                "completion_tokens": b["completion_tokens"],
                "total_tokens": b["total_tokens"],
                "avg_duration_ms": round(b["_dur_sum"] / cnt, 1) if cnt > 0 else 0.0,
            })

        model_dist = []
        for ms in by_model.values():
            cnt = ms["requests"]
            model_dist.append({
                "model": ms["model"],
                "requests": cnt,
                "errors": ms["errors"],
                "prompt_tokens": ms["prompt_tokens"],
                "completion_tokens": ms["completion_tokens"],
                "total_tokens": ms["total_tokens"],
                "avg_duration_ms": round(ms["_dur_sum"] / cnt, 1) if cnt > 0 else 0.0,
                "success_rate": round(((cnt - ms["errors"]) / cnt) * 100.0, 1) if cnt > 0 else 100.0,
            })
        model_dist.sort(key=lambda x: (x["total_tokens"], x["requests"]), reverse=True)

        key_dist = sorted(by_key.values(), key=lambda x: (x["requests"], x["total_tokens"]), reverse=True)[:12]

        durations.sort()
        avg_dur = round(sum(durations) / len(durations), 1) if durations else 0.0
        p95_dur = round(durations[int(len(durations) * 0.95) - 1], 1) if durations else 0.0
        range_requests = len(range_recs)
        range_errors = sum(1 for r in range_recs if r.status_code >= 400)

        recent_out = []
        for r in reversed(all_recs[-40:]):
            dt_str = datetime.fromtimestamp(r.ts, tz=tz).strftime("%m-%d %H:%M:%S")
            tps = round(r.completion_tokens / (r.duration_ms / 1000.0), 1) if (r.completion_tokens > 0 and r.duration_ms > 50) else 0.0
            recent_out.append({
                "ts": dt_str,
                "model": r.model,
                "api_key_name": r.api_key_name,
                "path": r.path,
                "status_code": r.status_code,
                "prompt_tokens": r.prompt_tokens,
                "completion_tokens": r.completion_tokens,
                "total_tokens": r.total_tokens,
                "duration_ms": r.duration_ms,
                "tps": tps,
                "stream": r.stream,
                "source": r.source,
                "error": r.error,
            })

        return {
            "range": rk,
            "granularity": "day" if step_sec >= 86400 else "hour",
            "summary": {
                "today_requests": today_requests,
                "today_errors": today_errors,
                "today_success_rate": round(((today_requests - today_errors) / today_requests) * 100.0, 1) if today_requests else 100.0,
                "total_requests": max(total_requests, self.state.total_api_requests),
                "total_errors": total_errors,
                "range_requests": range_requests,
                "range_errors": range_errors,
                "range_success_rate": round(((range_requests - range_errors) / range_requests) * 100.0, 1) if range_requests else 100.0,
                "today_tokens": today_tokens,
                "today_prompt_tokens": today_prompt,
                "today_completion_tokens": today_completion,
                "total_tokens": total_tokens,
                "total_prompt_tokens": total_prompt,
                "total_completion_tokens": total_completion,
                "rpm": rpm,
                "tpm": tpm,
                "avg_duration_ms": avg_dur,
                "p95_duration_ms": p95_dur,
                "status_breakdown": status_breakdown,
            },
            "trend": trend_out,
            "model_distribution": model_dist,
            "key_distribution": key_dist,
            "recent_requests": recent_out,
        }

    def _sync_aggregate_state(self) -> None:
        """Keep top-level RuntimeState coherent across multiple Colab accounts & model instances."""
        all_accounts = list(self.accounts.values())
        default_acc = self.accounts.get(self.default_account_id) or (all_accounts[0] if all_accounts else None)

        self.state.authenticated = any(a.runtime.authenticated for a in all_accounts)
        if default_acc is not None:
            self.state.oauth_pending = default_acc.runtime.oauth_pending
            self.state.oauth_url = default_acc.runtime.oauth_url
            self.state.gpu_availability = dict(default_acc.runtime.gpu_availability)
            self.state.gpu_checked_at = default_acc.runtime.gpu_checked_at

        balances = [a.runtime.cu_balance for a in all_accounts if a.runtime.authenticated and a.runtime.cu_balance is not None]
        rates = [a.runtime.cu_rate for a in all_accounts if a.runtime.authenticated and a.runtime.cu_rate is not None]
        self.state.cu_balance = round(sum(balances), 2) if balances else None
        self.state.cu_rate = round(sum(rates), 2) if rates else (0.0 if self.state.authenticated else None)
        self.state.active_assignments = sum(a.runtime.active_assignments for a in all_accounts if a.runtime.authenticated)

        all_sessions: list[str] = []
        all_details: list[dict[str, str]] = []
        for acc in all_accounts:
            if acc.runtime.authenticated:
                all_sessions.extend(acc.runtime.sessions)
                all_details.extend(acc.runtime.sessions_detail)
        self.state.sessions = all_sessions
        self.state.sessions_detail = all_details

        all_insts = list(self.instances.values())
        running = [i for i in all_insts if i.runtime.phase == "running"]
        deploying = [i for i in all_insts if i.runtime.phase in ("deploying", "starting")]
        paused = [i for i in all_insts if i.runtime.phase == "paused"]
        stopping = [i for i in all_insts if i.runtime.phase == "stopping"]
        primary = self._primary_instance()

        if running:
            self.state.phase = "running"
        elif deploying:
            self.state.phase = deploying[0].runtime.phase
        elif stopping:
            self.state.phase = "stopping"
        elif paused:
            self.state.phase = "paused"
        elif primary:
            self.state.phase = primary.runtime.phase
        else:
            self.state.phase = "idle"

        self.state.service_accepting_traffic = any(i.runtime.service_accepting_traffic for i in all_insts)
        self.state.tunnel_connected = any(i.runtime.tunnel_connected for i in all_insts)
        self.state.remote_healthy = any(i.runtime.remote_healthy for i in all_insts)
        self.state.total_api_requests = sum(i.runtime.total_api_requests for i in all_insts)
        self.state.last_api_activity_ts = max(
            (i.runtime.last_api_activity_ts for i in all_insts), default=0.0
        )

        active_gpus = [i.runtime.active_gpu for i in all_insts if i.runtime.active_gpu]
        if active_gpus:
            self.state.active_gpu = ", ".join(active_gpus)
        elif self.state.sessions_detail:
            hw = [d["hardware"] for d in self.state.sessions_detail if d.get("hardware")]
            self.state.active_gpu = ", ".join(hw)
        else:
            self.state.active_gpu = ""

        if primary:
            self.state.deploy_summary = primary.runtime.deploy_summary
            if primary.runtime.last_error:
                self.state.last_error = primary.runtime.last_error

    # ------------------------------------------------------------------
    # Logging & SSE Stream
    # ------------------------------------------------------------------
    def emit_log(self, msg: str, level: str = "info", instance_id: str = "") -> None:
        entry = {"ts": self._now_iso(), "level": level, "msg": msg, "instance_id": instance_id}
        self._logs.append(entry)
        for q in list(self._subscribers):
            try:
                q.put_nowait(entry)
            except asyncio.QueueFull:
                pass

    async def subscribe_logs(
        self, *, keepalive_interval: float | None = None
    ) -> AsyncIterator[dict[str, str] | None]:
        q: asyncio.Queue[dict[str, str]] = asyncio.Queue(maxsize=300)
        self._subscribers.add(q)
        try:
            for item in list(self._logs):
                yield item
            while True:
                if keepalive_interval:
                    try:
                        item = await asyncio.wait_for(q.get(), timeout=keepalive_interval)
                    except asyncio.TimeoutError:
                        yield None
                        continue
                else:
                    item = await q.get()
                yield item
        finally:
            self._subscribers.discard(q)

    def get_recent_logs(self, limit: int = 200, instance_id: str = "") -> list[dict[str, str]]:
        if instance_id:
            filtered = [e for e in self._logs if e.get("instance_id") in (instance_id, "")]
            return filtered[-limit:]
        return list(self._logs)[-limit:]

    # ------------------------------------------------------------------
    # API Key Management & Gateway Verification
    # ------------------------------------------------------------------
    def list_api_keys(self) -> dict[str, Any]:
        return {
            "require_api_key": self.require_api_key,
            "keys": [asdict(k) for k in self.api_keys],
        }

    def create_api_key(
        self,
        *,
        name: str,
        key: str = "",
        enabled: bool = True,
        allowed_models: list[str] | None = None,
        note: str = "",
        auto_enable_auth: bool = True,
    ) -> ApiKeyRecord:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("API Key 名称不能为空")
        secret = key.strip() or _generate_api_key()
        if len(secret) < 6:
            raise ValueError("API Key 长度至少 6 个字符")
        if any(hmac.compare_digest(existing.key, secret) for existing in self.api_keys):
            raise ValueError("该 API Key 已存在，请更换或留空自动生成")

        clean_models = [m.strip() for m in (allowed_models or []) if m and m.strip()]
        record = ApiKeyRecord(
            id=f"key_{secrets.token_hex(4)}",
            name=clean_name,
            key=secret,
            enabled=bool(enabled),
            allowed_models=clean_models,
            note=note.strip(),
            created_at=self._now_iso(),
        )
        self.api_keys.append(record)
        self._rebuild_api_key_index()
        if auto_enable_auth and len(self.api_keys) == 1:
            self.require_api_key = True
        self._save_state()
        self.emit_log(f"Created API key '{record.name}' ({record.id}).")
        return record

    def update_api_key(self, key_id: str, patch: dict[str, Any]) -> ApiKeyRecord:
        record = next((k for k in self.api_keys if k.id == key_id), None)
        if record is None:
            raise KeyError(f"API Key 不存在: {key_id}")

        if "name" in patch and patch["name"] is not None:
            clean_name = str(patch["name"]).strip()
            if not clean_name:
                raise ValueError("API Key 名称不能为空")
            record.name = clean_name

        if patch.get("regenerate"):
            record.key = _generate_api_key()
        elif "key" in patch and patch["key"] is not None and str(patch["key"]).strip():
            new_secret = str(patch["key"]).strip()
            if len(new_secret) < 6:
                raise ValueError("API Key 长度至少 6 个字符")
            if any(k.id != key_id and hmac.compare_digest(k.key, new_secret) for k in self.api_keys):
                raise ValueError("该 API Key 已被其他记录占用")
            record.key = new_secret

        if "enabled" in patch and patch["enabled"] is not None:
            record.enabled = bool(patch["enabled"])
        if "allowed_models" in patch and patch["allowed_models"] is not None:
            record.allowed_models = [str(m).strip() for m in patch["allowed_models"] if str(m).strip()]
        if "note" in patch and patch["note"] is not None:
            record.note = str(patch["note"]).strip()

        self._rebuild_api_key_index()
        self._save_state()
        self.emit_log(f"Updated API key '{record.name}' ({record.id}, enabled={record.enabled}).")
        return record

    def delete_api_key(self, key_id: str) -> None:
        idx = next((i for i, k in enumerate(self.api_keys) if k.id == key_id), None)
        if idx is None:
            raise KeyError(f"API Key 不存在: {key_id}")
        removed = self.api_keys.pop(idx)
        self._rebuild_api_key_index()
        self._save_state()
        self.emit_log(f"Deleted API key '{removed.name}' ({removed.id}).", level="warn")

    def set_require_api_key(self, enabled: bool) -> bool:
        self.require_api_key = bool(enabled)
        self._save_state()
        self.emit_log(f"OpenAI Gateway API Key auth {'ENABLED' if self.require_api_key else 'DISABLED'}.")
        return self.require_api_key

    def verify_gateway_api_key(self, token: str) -> ApiKeyRecord | None:
        cleaned = (token or "").strip()
        matched: ApiKeyRecord | None = None
        if cleaned:
            cand = self._api_key_map.get(cleaned)
            if cand is not None and hmac.compare_digest(cand.key, cleaned):
                matched = cand

        if self.require_api_key:
            if matched is None:
                raise PermissionError("Invalid or missing API key")
            if not matched.enabled:
                raise PermissionError(f"API key '{matched.name}' is disabled")
            return matched

        # Auth not strictly required, but reject explicitly disabled keys if provided
        if matched is not None and not matched.enabled:
            raise PermissionError(f"API key '{matched.name}' is disabled")
        return matched

    @staticmethod
    def check_key_model_access(key_record: ApiKeyRecord | None, inst: ModelInstance) -> bool:
        if key_record is None or not key_record.allowed_models:
            return True
        allowed_lower = {m.lower() for m in key_record.allowed_models}
        return (
            inst.id.lower() in allowed_lower
            or inst.model_alias.lower() in allowed_lower
            or inst.config.session.lower() in allowed_lower
        )

    def record_api_key_usage(self, key_record: ApiKeyRecord | None) -> None:
        if key_record is None:
            return
        key_record.request_count += 1
        key_record.last_used_at = self._now_iso()
        self._usage_dirty_count += 1
        if self._usage_dirty_count >= 5:
            self._usage_dirty_count = 0
            try:
                self._save_state()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Multi-Model Instance CRUD & Routing
    # ------------------------------------------------------------------
    def _ensure_unique_session(self, desired: str, *, account_id: str = "", exclude_id: str = "") -> str:
        base = _slugify_id(desired, fallback="colab-llm")
        target_acc = account_id or self.default_account_id
        used = {
            inst.config.session.lower()
            for inst in self.instances.values()
            if inst.id != exclude_id and inst.config.account_id == target_acc
        }
        if base.lower() not in used:
            return base
        idx = 2
        while f"{base}-{idx}".lower() in used:
            idx += 1
        return f"{base}-{idx}"

    def _ensure_unique_alias(self, desired: str, *, exclude_id: str = "") -> str:
        base = _slugify_id(desired, fallback="local-model")
        used = {
            inst.model_alias.lower()
            for inst in self.instances.values()
            if inst.id != exclude_id
        }
        if base.lower() not in used:
            return base
        idx = 2
        while f"{base}-{idx}".lower() in used:
            idx += 1
        return f"{base}-{idx}"

    def create_instance(self, payload: dict[str, Any]) -> ModelInstance:
        valid_cfg_keys = {f.name for f in DeployConfig.__dataclass_fields__.values()}
        cfg_patch = payload.get("config") if isinstance(payload.get("config"), dict) else payload
        cfg = DeployConfig(**{k: v for k, v in cfg_patch.items() if k in valid_cfg_keys and v is not None})
        cfg.api_key = ""  # Managed via multi-API-key store
        if not cfg.account_id:
            cfg.account_id = self.default_account_id
        if cfg.account_id not in self.accounts:
            raise ValueError(f"绑定的 Colab 账号不存在: {cfg.account_id}")

        raw_session = str(cfg.session or "").strip()
        if not raw_session or any(
            i.config.account_id == cfg.account_id and i.config.session.lower() == raw_session.lower()
            for i in self.instances.values()
        ):
            base_sess = raw_session or f"colab-{_derive_model_alias(cfg.hf_repo, 'llm')[:20]}"
            cfg.session = self._ensure_unique_session(base_sess, account_id=cfg.account_id)

        desired_id = _slugify_id(str(payload.get("id") or cfg.session), fallback="model")
        inst_id = desired_id
        idx = 2
        while inst_id in self.instances:
            inst_id = f"{desired_id}-{idx}"
            idx += 1

        desired_alias = str(payload.get("model_alias") or _derive_model_alias(cfg.hf_repo, inst_id))
        model_alias = self._ensure_unique_alias(desired_alias)
        name = str(payload.get("name") or _derive_display_name(cfg.hf_repo, inst_id)).strip() or inst_id

        used_ports = {i.tunnel_port for i in self.instances.values()}
        tunnel_port = _allocate_tunnel_port(used_ports)

        inst = ModelInstance(
            id=inst_id,
            name=name,
            model_alias=model_alias,
            config=cfg,
            tunnel_port=tunnel_port,
            created_at=self._now_iso(),
            runtime=InstanceRuntime(updated_at=self._now_iso()),
        )
        self.instances[inst_id] = inst
        if not self.default_instance_id or self.default_instance_id not in self.instances:
            self.default_instance_id = inst_id
        self._save_state()
        self._sync_aggregate_state()
        self.emit_log(
            f"Created model instance '{inst.name}' (id={inst.id}, account={self._account_name(inst.config.account_id)}, model={inst.model_alias}, session={inst.config.session}, GPU={inst.config.gpu}, tunnel=127.0.0.1:{inst.tunnel_port}).",
            instance_id=inst.id,
        )
        return inst

    def update_instance(self, instance_id: str, patch: dict[str, Any]) -> ModelInstance:
        inst = self.get_instance(instance_id)
        cfg_patch = patch.get("config") if isinstance(patch.get("config"), dict) else patch
        valid_cfg_keys = {f.name for f in DeployConfig.__dataclass_fields__.values()}

        target_account_id = inst.config.account_id
        if "account_id" in cfg_patch and cfg_patch["account_id"] is not None:
            cand_acc = str(cfg_patch["account_id"]).strip()
            if cand_acc not in self.accounts:
                raise ValueError(f"绑定的 Colab 账号不存在: {cand_acc}")
            target_account_id = cand_acc

        target_session = inst.config.session
        if "session" in cfg_patch and cfg_patch["session"] is not None:
            target_session = _slugify_id(str(cfg_patch["session"]), fallback=inst.config.session)

        if any(
            other.id != inst.id
            and other.config.account_id == target_account_id
            and other.config.session.lower() == target_session.lower()
            for other in self.instances.values()
        ):
            raise ValueError(
                f"同一账号下的 Colab 会话名 '{target_session}' 已被其他模型实例占用，请更换会话名。"
            )
        inst.config.account_id = target_account_id
        inst.config.session = target_session

        for k, v in cfg_patch.items():
            if k in valid_cfg_keys and k not in ("session", "account_id", "api_key") and v is not None:
                setattr(inst.config, k, v)

        # Updating schedule settings clears manual-stop suppression so new schedule takes effect
        if any(k.startswith("schedule_") for k in cfg_patch):
            inst._manual_stopped_window_key = ""
            inst._schedule_retry_after_ts = 0.0

        if "name" in patch and patch["name"] is not None:
            clean_name = str(patch["name"]).strip()
            if clean_name:
                inst.name = clean_name

        if "model_alias" in patch and patch["model_alias"] is not None:
            new_alias = _slugify_id(str(patch["model_alias"]), fallback=inst.model_alias)
            if any(
                other.id != inst.id and other.model_alias.lower() == new_alias.lower()
                for other in self.instances.values()
            ):
                raise ValueError(f"对外模型 ID '{new_alias}' 已被其他模型实例占用。")
            inst.model_alias = new_alias

        inst.runtime.updated_at = self._now_iso()
        self._save_state()
        self._sync_aggregate_state()
        return inst

    async def delete_instance(self, instance_id: str) -> dict[str, Any]:
        inst = self.get_instance(instance_id)
        acc = self.get_account(inst.config.account_id)
        await self._cancel_active_deploy(inst)
        async with inst._op_lock:
            await self._stop_tunnel(inst)
            colab = self._colab_bin()
            if inst.config.session in acc.runtime.sessions and (shutil.which(colab) or Path(colab).exists()):
                self.emit_log(
                    f"Stopping Colab VM '{inst.config.session}' before removing instance '{inst.name}'...",
                    level="warn",
                    instance_id=inst.id,
                )
                await self._run_streaming(
                    [colab, "stop", "-s", inst.config.session],
                    instance_id=inst.id,
                    inst=inst,
                    account=acc,
                )
            self.instances.pop(inst.id, None)
            if self.default_instance_id == inst.id:
                self.default_instance_id = next(iter(self.instances), "")
            self._save_state()
            self._sync_aggregate_state()
            self.emit_log(f"Deleted model instance '{inst.name}' ({inst.id}).", level="warn", instance_id=inst.id)
        try:
            await self.refresh_account(acc.id)
        except Exception:
            pass
        return self.snapshot()

    def get_running_instances(self) -> list[ModelInstance]:
        return [i for i in self.instances.values() if i.runtime.service_accepting_traffic]

    def resolve_gateway_instance(self, requested_model: str | None) -> tuple[ModelInstance | None, str]:
        running = self.get_running_instances()
        if not running:
            return None, "no_running_models"

        req = (requested_model or "").strip()
        if not req or req.lower() in ("local-model", "default"):
            primary = self._primary_instance()
            if primary and primary.runtime.service_accepting_traffic:
                return primary, "default"
            return running[0], "default"

        req_low = req.lower()
        for inst in running:
            candidates = {
                inst.model_alias.lower(),
                inst.id.lower(),
                inst.name.lower(),
                inst.config.session.lower(),
                inst.config.hf_repo.lower(),
                inst.config.hf_repo.split("/")[-1].lower(),
            }
            if req_low in candidates:
                return inst, "matched"

        # If only one model is running, still allow OpenAI clients that send a fixed model name?
        # No: explicit unknown model when multiple models exist should return model_not_found so users
        # notice routing typos; when only 1 model is running and client didn't match, still return clear error
        # UNLESS it was local-model/default (handled above).
        return None, "model_not_found"

    # ------------------------------------------------------------------
    # Colab CLI / Environment Helpers
    # ------------------------------------------------------------------
    def _colab_bin(self) -> str:
        env_bin = os.environ.get("COLAB_BIN", "").strip()
        if env_bin and Path(env_bin).exists():
            return env_bin
        managed_candidates = [
            DATA_DIR.parent / "colab-cli-env" / ("Scripts" if os.name == "nt" else "bin") / ("colab.exe" if os.name == "nt" else "colab"),
            DATA_DIR / "colab-cli-env" / ("Scripts" if os.name == "nt" else "bin") / ("colab.exe" if os.name == "nt" else "colab"),
        ]
        for cand in managed_candidates:
            if cand.exists():
                return str(cand)
        found = shutil.which("colab")
        if found:
            return found
        fallback = Path.home() / ".local" / "bin" / ("colab.exe" if os.name == "nt" else "colab")
        if fallback.exists():
            return str(fallback)
        return "colab"

    def _account_home(self, account: ColabAccount | None = None) -> Path:
        acc = account or self.get_account()
        home = Path(acc.home_dir)
        home.mkdir(parents=True, exist_ok=True)
        return home

    def _account_env(self, account: ColabAccount | None = None) -> dict[str, str]:
        acc = account or self.get_account()
        acc_home = self._account_home(acc)
        cfg_dir = acc_home / ".config"
        data_dir = acc_home / ".local" / "share"
        cache_dir = acc_home / ".cache"
        for d in (cfg_dir, data_dir, cache_dir):
            d.mkdir(parents=True, exist_ok=True)

        env = os.environ.copy()
        base_local_bin = str(Path.home() / ".local" / "bin")
        acc_local_bin = str(acc_home / ".local" / "bin")
        extra_paths = [acc_local_bin, base_local_bin]
        colab_path = Path(self._colab_bin())
        if colab_path.exists():
            extra_paths.insert(0, str(colab_path.parent))
        env["PATH"] = f"{os.pathsep.join(extra_paths)}{os.pathsep}{env.get('PATH', '')}"
        env["HOME"] = str(acc_home)
        if os.name == "nt":
            env["USERPROFILE"] = str(acc_home)
            env["APPDATA"] = str(cfg_dir)
            env["LOCALAPPDATA"] = str(data_dir)
        env["XDG_CONFIG_HOME"] = str(cfg_dir)
        env["XDG_DATA_HOME"] = str(data_dir)
        env["XDG_CACHE_HOME"] = str(cache_dir)
        env["PYTHONUNBUFFERED"] = "1"
        env.setdefault("PYTHON_KEYRING_BACKEND", "keyrings.alt.file.PlaintextKeyring")
        proxy = env.get("COLAB_HTTP_PROXY", "").strip()
        if proxy:
            env.setdefault("HTTP_PROXY", proxy)
            env.setdefault("HTTPS_PROXY", proxy)
            env.setdefault("http_proxy", proxy)
            env.setdefault("https_proxy", proxy)
        return env

    def _base_env(self) -> dict[str, str]:
        return self._account_env(self.get_account())

    def _ensure_ssh_key(self, account: ColabAccount | None = None) -> Path:
        acc = account or self.get_account()
        ssh_dir = self._account_home(acc) / ".ssh"
        ssh_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(ssh_dir, 0o700)
        except OSError:
            pass
        key_path = ssh_dir / "id_ed25519"
        if not key_path.exists():
            ssh_keygen = shutil.which("ssh-keygen")
            if ssh_keygen:
                import subprocess

                subprocess.run(
                    [ssh_keygen, "-t", "ed25519", "-N", "", "-f", str(key_path), "-C", f"colab-llm-panel-{acc.id}"],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    **_SUBPROC_KWARGS,
                )
                self.emit_log(f"Generated SSH keypair for account '{acc.name}': {key_path}")
        return key_path

    def mark_api_activity(self, instance_id: str | None = None) -> None:
        try:
            inst = self.get_instance(instance_id)
            inst.runtime.total_api_requests += 1
            inst.runtime.last_api_activity_ts = time.time()
        except KeyError:
            pass
        self._sync_aggregate_state()

    async def startup(self) -> None:
        self.emit_log(
            f"Control Plane initialized ({len(self.accounts)} account(s), {len(self.instances)} model instance(s)). Checking Colab CLI status..."
        )
        self._watchdog_task = asyncio.create_task(self._watchdog_loop())
        try:
            await self.refresh_status()
            attach_tasks = []
            for inst in self.instances.values():
                acc = self.accounts.get(inst.config.account_id)
                if acc and acc.runtime.authenticated and inst.config.session in acc.runtime.sessions:
                    attach_tasks.append(self._try_attach_existing(inst))
            if attach_tasks:
                await asyncio.gather(*attach_tasks, return_exceptions=True)
        except Exception as exc:
            self.emit_log(f"Initial status check note: {exc}", level="warn")

    async def _try_attach_existing(self, inst: ModelInstance) -> None:
        self.emit_log(
            f"Detected existing active Colab session '{inst.config.session}'; attaching tunnel on 127.0.0.1:{inst.tunnel_port}...",
            instance_id=inst.id,
        )
        await self._ensure_tunnel_running(inst)
        for _ in range(5):
            await asyncio.sleep(2.0)
            if await self._probe_tunnel_health(inst):
                inst.runtime.phase = "running"
                inst.runtime.service_accepting_traffic = True
                inst.runtime.remote_healthy = True
                inst.runtime.last_api_activity_ts = time.time()
                inst.runtime.updated_at = self._now_iso()
                self._sync_aggregate_state()
                self.emit_log(
                    f"Attached to live remote llama-server for '{inst.name}' ({inst.model_alias})!",
                    instance_id=inst.id,
                )
                return
        # Session VM is alive, but llama-server is not listening yet: close idle tunnel to avoid probe spam
        await self._stop_tunnel(inst)
        self.emit_log(
            f"Colab session '{inst.config.session}' is active ({inst.runtime.active_gpu or inst.config.gpu}), but llama-server is not running yet. Click Deploy/Start to launch.",
            level="info",
            instance_id=inst.id,
        )

    async def shutdown(self) -> None:
        if self._watchdog_task:
            self._watchdog_task.cancel()
        for inst in list(self.instances.values()):
            await self._stop_tunnel(inst)
        for acc in list(self.accounts.values()):
            if acc._oauth_proc and acc._oauth_proc.returncode is None:
                acc._oauth_proc.kill()
        for client in (self._local_http, self._outbound_http):
            if client is not None and not client.is_closed:
                try:
                    await client.aclose()
                except Exception:
                    pass
        try:
            self._save_state()
        except Exception:
            pass

    async def _watchdog_loop(self) -> None:
        while True:
            await asyncio.sleep(15)
            try:
                for inst in list(self.instances.values()):
                    if inst.runtime.tunnel_connected:
                        inst.runtime.remote_healthy = await self._probe_tunnel_health(inst)
                    else:
                        inst.runtime.remote_healthy = False

                    idle_min = inst.config.idle_stop_minutes
                    if (
                        idle_min > 0
                        and inst.runtime.phase in ("running", "paused")
                        and inst.runtime.last_api_activity_ts > 0
                    ):
                        idle_elapsed = (time.time() - inst.runtime.last_api_activity_ts) / 60.0
                        if idle_elapsed >= idle_min:
                            self.emit_log(
                                f"Idle timeout reached ({idle_elapsed:.1f}m >= {idle_min}m) for '{inst.name}'. Auto-stopping Colab VM...",
                                level="warn",
                                instance_id=inst.id,
                            )
                            await self.stop_service(instance_id=inst.id, manual=False)

                    # Scheduled active hours (e.g. daytime auto-start, nighttime auto-release GPU)
                    bound_acc = self.accounts.get(inst.config.account_id)
                    if inst.config.schedule_enabled and bound_acc and bound_acc.runtime.authenticated:
                        sched = evaluate_schedule_window(inst.config)
                        in_win = sched["in_window"]
                        win_key = sched["window_key"]
                        if not in_win:
                            if inst.runtime.phase in ("running", "paused", "deploying", "starting"):
                                self.emit_log(
                                    f"Schedule window ended for '{inst.name}' ({sched['local_time']} outside {sched['start']}-{sched['end']} {sched['timezone']}). Auto-releasing Colab GPU...",
                                    level="warn",
                                    instance_id=inst.id,
                                )
                                await self.stop_service(instance_id=inst.id, manual=False)
                            inst._manual_stopped_window_key = ""
                            inst._schedule_retry_after_ts = 0.0
                        elif sched["auto_start"]:
                            if (
                                inst.runtime.phase in ("idle", "stopped", "error")
                                and inst._manual_stopped_window_key != win_key
                                and time.time() >= inst._schedule_retry_after_ts
                                and not (inst._deploy_task and not inst._deploy_task.done())
                            ):
                                inst._schedule_retry_after_ts = time.time() + 600.0
                                self.emit_log(
                                    f"Schedule window active for '{inst.name}' ({sched['local_time']} in {sched['start']}-{sched['end']} {sched['timezone']}). Auto-deploying Colab GPU...",
                                    instance_id=inst.id,
                                )
                                await self.trigger_deploy(instance_id=inst.id)
                self._sync_aggregate_state()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.emit_log(f"Watchdog warning: {exc}", level="warn")

    # ------------------------------------------------------------------
    # Colab Authentication & Account Telemetry (Multi-Account Isolated)
    # ------------------------------------------------------------------
    async def refresh_account(self, account_id: str | None = None) -> dict[str, Any]:
        acc = self.get_account(account_id)
        await self._refresh_single_account(acc)
        self._sync_aggregate_state()
        self.state.updated_at = self._now_iso()
        return self.snapshot()

    async def refresh_status(self) -> dict[str, Any]:
        colab = self._colab_bin()
        if not shutil.which(colab) and not Path(colab).exists():
            for acc in self.accounts.values():
                acc.runtime.authenticated = False
                acc.runtime.last_error = "colab CLI not found in container/environment (running in preview/local-mock mode on Windows host)."
                acc.runtime.updated_at = self._now_iso()
            self.state.authenticated = False
            self.state.last_error = "colab CLI not found in container/environment (running in preview/local-mock mode on Windows host)."
            self.state.updated_at = self._now_iso()
            self._sync_aggregate_state()
            return self.snapshot()

        await asyncio.gather(
            *(self._refresh_single_account(acc) for acc in list(self.accounts.values())),
            return_exceptions=True,
        )
        self._sync_aggregate_state()
        self.state.updated_at = self._now_iso()
        return self.snapshot()

    # ------------------------------------------------------------------
    # Fast Direct HTTP Colab Token / Quota / Sessions Helpers
    # ------------------------------------------------------------------
    def _keyring_file(self, acc: ColabAccount) -> Path:
        home = self._account_home(acc)
        candidates = [
            home / ".local" / "share" / "python_keyring" / "keyring_pass.cfg",
            home / ".local" / "share" / "Python Keyring" / "keyring_pass.cfg",
            home / ".config" / "Python Keyring" / "keyring_pass.cfg",
            home / "Library" / "Application Support" / "Python Keyring" / "keyring_pass.cfg",
        ]
        for cand in candidates:
            if cand.exists():
                return cand
        return candidates[0]

    def _legacy_token_file(self, acc: ColabAccount) -> Path:
        return self._account_home(acc) / ".config" / "colab-cli" / "token.json"

    def _read_account_oauth_token(self, acc: ColabAccount) -> tuple[dict[str, Any] | None, str]:
        """Read colab-cli OAuth2 token from PlaintextKeyring or legacy token.json (zero subprocess)."""
        kr_path = self._keyring_file(acc)
        if kr_path.exists():
            try:
                cp = configparser.RawConfigParser()
                cp.read(kr_path, encoding="utf-8")
                if cp.has_option(_KEYRING_SECTION, _KEYRING_KEY):
                    raw_val = cp.get(_KEYRING_SECTION, _KEYRING_KEY).strip()
                    if raw_val:
                        try:
                            decoded = base64.b64decode(raw_val).decode("utf-8")
                            obj = json.loads(decoded)
                        except Exception:
                            obj = json.loads(raw_val)
                        if isinstance(obj, dict) and (obj.get("token") or obj.get("refresh_token")):
                            return obj, "keyring"
            except Exception:
                pass

        tok_path = self._legacy_token_file(acc)
        if tok_path.exists():
            try:
                obj = json.loads(tok_path.read_text(encoding="utf-8"))
                if isinstance(obj, dict) and (obj.get("token") or obj.get("refresh_token")):
                    return obj, "legacy"
            except Exception:
                pass
        return None, ""

    def _write_account_oauth_token(self, acc: ColabAccount, token_obj: dict[str, Any], source: str) -> None:
        if source == "keyring":
            kr_path = self._keyring_file(acc)
            kr_path.parent.mkdir(parents=True, exist_ok=True)
            cp = configparser.RawConfigParser()
            if kr_path.exists():
                cp.read(kr_path, encoding="utf-8")
            if not cp.has_section(_KEYRING_SECTION):
                cp.add_section(_KEYRING_SECTION)
            encoded = base64.b64encode(json.dumps(token_obj).encode("utf-8")).decode("ascii")
            cp.set(_KEYRING_SECTION, _KEYRING_KEY, encoded)
            with kr_path.open("w", encoding="utf-8") as fh:
                cp.write(fh)
        elif source == "legacy":
            tok_path = self._legacy_token_file(acc)
            tok_path.parent.mkdir(parents=True, exist_ok=True)
            tok_path.write_text(json.dumps(token_obj), encoding="utf-8")

    @staticmethod
    def _is_token_expired(token_obj: dict[str, Any]) -> bool:
        if not token_obj.get("token"):
            return True
        expiry_raw = str(token_obj.get("expiry") or "").strip()
        if not expiry_raw:
            return False
        try:
            iso = expiry_raw.replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt <= datetime.now(timezone.utc) + timedelta(seconds=120)
        except Exception:
            return False

    async def _get_valid_access_token(self, acc: ColabAccount) -> tuple[str | None, bool]:
        """Return (access_token, has_credentials). Refreshes OAuth2 access token directly via HTTP pool."""
        token_obj, source = self._read_account_oauth_token(acc)
        if token_obj is None:
            return None, False

        if not self._is_token_expired(token_obj):
            return str(token_obj["token"]), True

        refresh_tok = str(token_obj.get("refresh_token") or "").strip()
        client_id = str(token_obj.get("client_id") or "").strip()
        client_secret = str(token_obj.get("client_secret") or "").strip()
        token_uri = str(token_obj.get("token_uri") or "https://oauth2.googleapis.com/token").strip()
        if not refresh_tok or not client_id:
            return None, True

        client = self.outbound_http_client()
        resp = await client.post(
            token_uri,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_tok,
                "grant_type": "refresh_token",
            },
            timeout=15.0,
        )
        if resp.status_code in (400, 401):
            return None, False
        resp.raise_for_status()
        refreshed = resp.json()
        new_tok = str(refreshed.get("access_token") or "").strip()
        if not new_tok:
            return None, True
        expires_in = int(refreshed.get("expires_in") or 3500)
        new_expiry = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        token_obj["token"] = new_tok
        token_obj["expiry"] = new_expiry
        try:
            self._write_account_oauth_token(acc, token_obj, source)
        except Exception:
            pass
        return new_tok, True

    @staticmethod
    def _parse_colab_json(text: str) -> Any:
        cleaned = text[len(_COLAB_XSSI_PREFIX):] if text.startswith(_COLAB_XSSI_PREFIX) else text
        return json.loads(cleaned) if cleaned.strip() else {}

    def _prune_local_session_entry(
        self, acc: ColabAccount, *, endpoint: str = "", name: str = ""
    ) -> None:
        """Remove a stopped session entry from ~/.config/colab-cli/sessions.json if present."""
        sess_file = self._account_home(acc) / ".config" / "colab-cli" / "sessions.json"
        if not sess_file.exists():
            return
        try:
            raw = json.loads(sess_file.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return
            wrapped = isinstance(raw.get("sessions"), dict)
            entries = raw["sessions"] if wrapped else raw
            changed = False
            for k in list(entries.keys()):
                v = entries.get(k)
                v_ep = str(v.get("endpoint") or "").strip() if isinstance(v, dict) else ""
                if (name and k == name) or (endpoint and v_ep == endpoint):
                    entries.pop(k, None)
                    changed = True
            if changed:
                sess_file.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
                try:
                    os.chmod(sess_file, 0o600)
                except OSError:
                    pass
        except Exception:
            pass

    async def _unassign_endpoint_http(self, acc: ColabAccount, endpoint: str) -> bool:
        """Directly terminate a Google Colab assignment by endpoint via /tun/m/unassign/{endpoint}."""
        ep = (endpoint or "").strip()
        if not ep:
            return False
        access_token, _ = await self._get_valid_access_token(acc)
        if not access_token:
            return False

        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
            "X-Colab-Client-Agent": "colab-cli",
        }
        url = f"{_COLAB_DOMAIN}{_COLAB_TUN_ENDPOINT}/unassign/{ep}"
        client = self.outbound_http_client()
        try:
            get_resp = await client.get(url, params={"authuser": "0"}, headers=headers, timeout=15.0)
            if get_resp.status_code == 404:
                self._prune_local_session_entry(acc, endpoint=ep)
                return True
            if get_resp.status_code != 200:
                return False
            token_data = self._parse_colab_json(get_resp.text)
            xsrf_token = str(token_data.get("token") or "").strip() if isinstance(token_data, dict) else ""
            if not xsrf_token:
                return False
            post_headers = {**headers, "X-Goog-Colab-Token": xsrf_token}
            post_resp = await client.post(
                url,
                params={"authuser": "0"},
                headers=post_headers,
                json={},
                timeout=15.0,
            )
            if post_resp.status_code in (200, 204, 404):
                self._prune_local_session_entry(acc, endpoint=ep)
                return True
        except Exception:
            return False
        return False

    @staticmethod
    def _format_sessions_summary(details: list[dict[str, Any]]) -> str:
        parts: list[str] = []
        for d in details:
            hw = str(d.get("hardware") or "").strip() or "CPU"
            ep = str(d.get("endpoint") or "").strip()
            name = str(d.get("name") or "").strip() or ep or "?"
            if d.get("orphaned"):
                parts.append(f"[orphan/web] {ep or name} ({hw})")
            else:
                parts.append(f"{name} ({hw})")
        return ", ".join(parts)

    def _endpoint_to_session_name_map(self, acc: ColabAccount) -> dict[str, str]:
        mapping: dict[str, str] = {}
        sess_file = self._account_home(acc) / ".config" / "colab-cli" / "sessions.json"
        if not sess_file.exists():
            return mapping
        try:
            raw = json.loads(sess_file.read_text(encoding="utf-8"))
            entries = raw.get("sessions") if isinstance(raw, dict) and isinstance(raw.get("sessions"), dict) else raw
            if isinstance(entries, dict):
                for s_name, s_val in entries.items():
                    if isinstance(s_val, dict):
                        ep = str(s_val.get("endpoint") or "").strip()
                        if ep:
                            mapping[ep] = str(s_name)
        except Exception:
            pass
        return mapping

    def _apply_ccu_availability(self, acc: ColabAccount, ccu_raw: dict[str, Any]) -> bool:
        eligible_raw = ccu_raw.get("eligibleGpus")
        if not isinstance(eligible_raw, list):
            return False
        balance = float(ccu_raw.get("currentBalance", acc.runtime.cu_balance or 0.0))
        eligible_set = {str(g).upper() for g in eligible_raw}
        all_gpu_keys = list(GPU_PRESETS.keys()) + [
            g for g in sorted(eligible_set) if g not in {k.upper() for k in GPU_PRESETS}
        ]
        availability: dict[str, dict[str, Any]] = {}
        for gpu_key in all_gpu_keys:
            if gpu_key.upper() not in eligible_set:
                availability[gpu_key] = {
                    "available": False,
                    "reason": "当前 Colab 订阅/账号不可用",
                }
            elif balance <= 0.01 and gpu_key.upper() not in ("T4",):
                availability[gpu_key] = {
                    "available": False,
                    "reason": "Compute Units 余额不足",
                }
            else:
                availability[gpu_key] = {
                    "available": True,
                    "reason": "账号已解锁可用",
                }
        acc.runtime.gpu_availability = availability
        acc.runtime.gpu_checked_at = self._now_iso()
        return True

    def _mark_account_unauthenticated(self, acc: ColabAccount) -> None:
        acc.runtime.authenticated = False
        acc.runtime.cu_balance = None
        acc.runtime.cu_rate = None
        acc.runtime.active_assignments = 0
        acc.runtime.sessions = []
        acc.runtime.sessions_detail = []
        acc.runtime.gpu_availability = {
            k: {"available": False, "reason": "请先登录 Google Colab"}
            for k in GPU_PRESETS
        }
        acc.runtime.gpu_checked_at = self._now_iso()
        acc.runtime.updated_at = self._now_iso()
        for inst in self.instances.values():
            if inst.config.account_id == acc.id:
                inst.runtime.active_gpu = ""

    async def _fast_refresh_single_account(self, acc: ColabAccount) -> bool:
        """Fast direct-HTTP refresh via shared connection pool (~20x faster than spawning colab CLI)."""
        access_token, has_creds = await self._get_valid_access_token(acc)
        if not has_creds:
            self._mark_account_unauthenticated(acc)
            return True
        if not access_token:
            return False

        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
            "X-Colab-Client-Agent": "colab-cli",
        }
        client = self.outbound_http_client()

        async def _get_ccu() -> httpx.Response:
            return await client.get(
                f"{_COLAB_DOMAIN}{_COLAB_TUN_ENDPOINT}/ccu-info",
                params={"authuser": "0"},
                headers=headers,
                timeout=12.0,
            )

        async def _get_assignments() -> httpx.Response:
            return await client.get(
                f"{_COLAB_DOMAIN}{_COLAB_TUN_ENDPOINT}/assignments",
                params={"authuser": "0"},
                headers=headers,
                timeout=12.0,
            )

        async def _get_email() -> str:
            if acc.email:
                return acc.email
            try:
                r = await client.get(
                    "https://www.googleapis.com/oauth2/v2/userinfo",
                    headers={"Authorization": f"Bearer {access_token}"},
                    timeout=5.0,
                )
                if r.status_code == 200:
                    return str(r.json().get("email") or "").strip()
            except Exception:
                pass
            return ""

        ccu_resp, assign_resp, detected_email = await asyncio.gather(
            _get_ccu(), _get_assignments(), _get_email()
        )

        if ccu_resp.status_code in (401, 403):
            self._mark_account_unauthenticated(acc)
            return True
        if ccu_resp.status_code != 200:
            return False

        ccu_raw = self._parse_colab_json(ccu_resp.text)
        if not isinstance(ccu_raw, dict) or "currentBalance" not in ccu_raw:
            return False

        acc.runtime.authenticated = True
        acc.runtime.cu_balance = round(float(ccu_raw.get("currentBalance", 0.0)), 2)
        acc.runtime.cu_rate = round(float(ccu_raw.get("consumptionRateHourly", 0.0)), 2)
        acc.runtime.active_assignments = int(ccu_raw.get("assignmentsCount", 0))
        acc.runtime.last_error = ""
        self._apply_ccu_availability(acc, ccu_raw)

        if detected_email and acc.email != detected_email:
            acc.email = detected_email
            self._save_state()

        details: list[dict[str, Any]] = []
        if assign_resp.status_code == 200:
            assign_raw = self._parse_colab_json(assign_resp.text)
            raw_list = assign_raw.get("assignments") if isinstance(assign_raw, dict) else []
            ep_map = self._endpoint_to_session_name_map(acc)
            shape_labels = {0: "Standard", 1: "High-RAM", "STANDARD": "Standard", "HIGH_RAM": "High-RAM"}
            var_labels = {0: "Default", 1: "GPU", 2: "TPU", "DEFAULT": "Default", "GPU": "GPU", "TPU": "TPU"}
            for item in (raw_list or []):
                if not isinstance(item, dict):
                    continue
                ep = str(item.get("endpoint") or "").strip()
                hw = str(item.get("accelerator") or "").strip()
                if hw.upper() == "NONE":
                    hw = ""
                mapped_name = ep_map.get(ep, "")
                details.append({
                    "account_id": acc.id,
                    "account_name": acc.name,
                    "name": mapped_name or ep or "?",
                    "endpoint": ep,
                    "hardware": hw,
                    "shape": shape_labels.get(item.get("machineShape"), str(item.get("machineShape") or "")),
                    "variant": var_labels.get(item.get("variant"), str(item.get("variant") or "")),
                    "orphaned": not bool(mapped_name),
                })
            acc.runtime.active_assignments = max(acc.runtime.active_assignments, len(details))
        elif acc.runtime.active_assignments > 0:
            details = await self._list_sessions_detail(acc)

        acc.runtime.sessions_detail = details
        acc.runtime.sessions = [
            str(d["name"]) for d in details if d.get("name") not in ("", "?") and not d.get("orphaned")
        ]

        by_session = {d["name"]: d for d in details}
        for inst in self.instances.values():
            if inst.config.account_id == acc.id:
                sess_info = by_session.get(inst.config.session)
                inst.runtime.active_gpu = sess_info["hardware"] if sess_info else ""
                wants_gpu = (inst.config.gpu or "").strip().upper() not in ("", "CPU", "NONE")
                if inst.runtime.phase == "running" and sess_info and wants_gpu and not sess_info.get("hardware"):
                    inst.runtime.remote_healthy = False
                    inst.runtime.last_error = (
                        f"Colab 会话 '{inst.config.session}' 已降级为无 GPU 的 CPU 实例"
                        f"（原 GPU={inst.config.gpu} 可能已达 12 小时运行时上限被回收），请释放后重新部署。"
                    )
                elif inst.runtime.tunnel_connected:
                    inst.runtime.remote_healthy = await self._probe_tunnel_health(inst)

        acc.runtime.updated_at = self._now_iso()
        return True

    async def _refresh_single_account(self, acc: ColabAccount) -> None:
        # Fast direct HTTP path (~20x faster, zero subprocesses); falls back to colab CLI on any edge case
        try:
            if await self._fast_refresh_single_account(acc):
                return
        except Exception:
            pass

        colab = self._colab_bin()
        if not shutil.which(colab) and not Path(colab).exists():
            acc.runtime.authenticated = False
            acc.runtime.last_error = "colab CLI not found"
            acc.runtime.updated_at = self._now_iso()
            return

        proc = await asyncio.create_subprocess_exec(
            colab,
            "usage",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=self._account_env(acc),
        )
        chunks: list[str] = []
        needs_auth = False
        try:
            async def _read_until_done() -> None:
                nonlocal needs_auth
                assert proc.stdout is not None
                while True:
                    data = await proc.stdout.read(512)
                    if not data:
                        break
                    text = data.decode("utf-8", errors="replace")
                    chunks.append(text)
                    joined = "".join(chunks)
                    if "Enter the authorization code" in joined or "accounts.google.com/o/oauth2/auth" in joined:
                        needs_auth = True
                        proc.kill()
                        break

            await asyncio.wait_for(_read_until_done(), timeout=15)
        except asyncio.TimeoutError:
            proc.kill()
        finally:
            await proc.wait()

        output = "".join(chunks)
        if needs_auth:
            self._mark_account_unauthenticated(acc)
            return

        m_bal = re.search(r"Current balance:\s*([0-9.]+)", output)
        m_rate = re.search(r"Usage rate:\s*([0-9.]+)/hr", output)
        m_act = re.search(r"Active assignments:\s*(\d+)", output)

        if m_bal:
            acc.runtime.authenticated = True
            acc.runtime.cu_balance = float(m_bal.group(1))
            acc.runtime.cu_rate = float(m_rate.group(1)) if m_rate else 0.0
            acc.runtime.active_assignments = int(m_act.group(1)) if m_act else 0
            acc.runtime.last_error = ""
            details = await self._list_sessions_detail(acc)
            acc.runtime.sessions_detail = details
            acc.runtime.sessions = [
                str(d["name"]) for d in details if d.get("name") not in ("", "?") and not d.get("orphaned")
            ]
            acc.runtime.active_assignments = max(acc.runtime.active_assignments, len(details))

            by_session = {d["name"]: d for d in details}
            for inst in self.instances.values():
                if inst.config.account_id == acc.id:
                    sess_info = by_session.get(inst.config.session)
                    inst.runtime.active_gpu = sess_info["hardware"] if sess_info else ""
                    if inst.runtime.tunnel_connected:
                        inst.runtime.remote_healthy = await self._probe_tunnel_health(inst)

            await self.check_gpu_availability(account_id=acc.id, quiet=True)
        else:
            acc.runtime.last_error = output.strip()[-400:] if output.strip() else "Failed to query colab usage"

        acc.runtime.updated_at = self._now_iso()

    async def _list_sessions_detail(self, account: ColabAccount | None = None) -> list[dict[str, Any]]:
        acc = account or self.get_account()
        colab = self._colab_bin()
        proc = await asyncio.create_subprocess_exec(
            colab,
            "sessions",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=self._account_env(acc),
        )
        out_bytes, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
        text = out_bytes.decode("utf-8", errors="replace")
        items: list[dict[str, Any]] = []
        for line in text.splitlines():
            clean = line.strip()
            if (
                not clean
                or clean.startswith(("Name", "─", "╭", "╰", "│ Name", "No active"))
                or clean.lower().startswith("[colab] no ")
            ):
                continue
            m = re.match(r"^\[([^\]]+)\]\s+(\S+)(.*)$", clean)
            if m:
                sess_name = m.group(1).strip()
                endpoint = m.group(2).strip()
                if sess_name.lower() == "colab" and endpoint.lower() in ("no", "error", "warning"):
                    continue
                rest = m.group(3)
                hw_m = re.search(r"Hardware:\s*([^|]+)", rest)
                shape_m = re.search(r"Shape:\s*([^|]+)", rest)
                var_m = re.search(r"Variant:\s*([^|]+)", rest)
                is_orphaned = sess_name == "?"
                items.append({
                    "account_id": acc.id,
                    "account_name": acc.name,
                    "name": endpoint if (is_orphaned and endpoint) else sess_name,
                    "endpoint": endpoint,
                    "hardware": hw_m.group(1).strip() if hw_m else "",
                    "shape": shape_m.group(1).strip() if shape_m else "",
                    "variant": var_m.group(1).strip() if var_m else "",
                    "orphaned": is_orphaned,
                })
                continue
            parts = [p.strip() for p in re.split(r"[│|\t]+|\s{2,}", clean) if p.strip()]
            if parts and re.match(r"^[A-Za-z0-9_.-]+$", parts[0]) and parts[0].lower() not in ("session", "name", "active"):
                items.append({
                    "account_id": acc.id,
                    "account_name": acc.name,
                    "name": parts[0],
                    "endpoint": "",
                    "hardware": "",
                    "shape": "",
                    "variant": "",
                    "orphaned": False,
                })
        return items

    async def _list_sessions(self, account: ColabAccount | None = None) -> list[str]:
        details = await self._list_sessions_detail(account)
        return [
            str(d["name"]) for d in details if d.get("name") not in ("", "?") and not d.get("orphaned")
        ]

    async def check_gpu_availability(
        self, account_id: str | None = None, *, quiet: bool = False
    ) -> dict[str, Any]:
        """Query Google Colab ccu-info directly via pooled HTTP (with isolated subprocess fallback)."""
        acc = self.get_account(account_id)
        # Fast direct HTTP path first (zero subprocess)
        try:
            access_token, has_creds = await self._get_valid_access_token(acc)
            if not has_creds:
                self._mark_account_unauthenticated(acc)
                self._sync_aggregate_state()
                return self.snapshot()
            if access_token:
                r = await self.outbound_http_client().get(
                    f"{_COLAB_DOMAIN}{_COLAB_TUN_ENDPOINT}/ccu-info",
                    params={"authuser": "0"},
                    headers={
                        "Authorization": f"Bearer {access_token}",
                        "Accept": "application/json",
                        "X-Colab-Client-Agent": "colab-cli",
                    },
                    timeout=12.0,
                )
                if r.status_code == 200:
                    ccu_raw = self._parse_colab_json(r.text)
                    if isinstance(ccu_raw, dict) and self._apply_ccu_availability(acc, ccu_raw):
                        self._sync_aggregate_state()
                        if not quiet:
                            ok_list = [k for k, v in acc.runtime.gpu_availability.items() if v["available"]]
                            self.emit_log(
                                f"GPU availability detected for account '{acc.name}' (zero-cost): eligible={ok_list}"
                            )
                        return self.snapshot()
        except Exception:
            pass

        probe_script = (
            "import json\n"
            "from urllib.parse import urljoin\n"
            "from colab_cli.common import state as colab_state\n"
            "from colab_cli.client import TUN_ENDPOINT\n"
            "url = urljoin(colab_state.client.colab_domain, f'{TUN_ENDPOINT}/ccu-info')\n"
            "raw = colab_state.client._issue_request(url, schema=dict) or {}\n"
            "email = ''\n"
            "try:\n"
            "    import requests\n"
            "    creds = getattr(colab_state.client, 'credentials', None) or getattr(colab_state.client, '_credentials', None)\n"
            "    tok = getattr(creds, 'token', None) if creds else None\n"
            "    if tok:\n"
            "        r = requests.get('https://www.googleapis.com/oauth2/v2/userinfo', headers={'Authorization': f'Bearer {tok}'}, timeout=5)\n"
            "        if r.ok:\n"
            "            email = str(r.json().get('email') or '').strip()\n"
            "except Exception:\n"
            "    pass\n"
            "print(json.dumps({'ccu_info': raw, 'email': email}, ensure_ascii=False))\n"
        )

        availability: dict[str, dict[str, Any]] = {}
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                probe_script,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self._account_env(acc),
            )
            out_bytes, err_bytes = await asyncio.wait_for(proc.communicate(), timeout=20)
            if proc.returncode != 0:
                err_msg = err_bytes.decode("utf-8", errors="replace").strip().splitlines()
                raise RuntimeError(err_msg[-1] if err_msg else f"exit {proc.returncode}")
            lines = [ln.strip() for ln in out_bytes.decode("utf-8", errors="replace").splitlines() if ln.strip()]
            parsed = json.loads(lines[-1]) if lines else {}
            raw = parsed.get("ccu_info") if isinstance(parsed, dict) else {}
            detected_email = str(parsed.get("email") or "").strip() if isinstance(parsed, dict) else ""
            if detected_email and acc.email != detected_email:
                acc.email = detected_email
                self._save_state()

            eligible_raw = raw.get("eligibleGpus") if isinstance(raw, dict) else None
            balance = float(raw.get("currentBalance", acc.runtime.cu_balance or 0.0)) if isinstance(raw, dict) else (acc.runtime.cu_balance or 0.0)
            if isinstance(eligible_raw, list):
                eligible_set = {str(g).upper() for g in eligible_raw}
                all_gpu_keys = list(GPU_PRESETS.keys()) + [
                    g for g in sorted(eligible_set) if g not in {k.upper() for k in GPU_PRESETS}
                ]
                for gpu_key in all_gpu_keys:
                    if gpu_key.upper() not in eligible_set:
                        availability[gpu_key] = {
                            "available": False,
                            "reason": "当前 Colab 订阅/账号不可用",
                        }
                    elif balance <= 0.01 and gpu_key.upper() not in ("T4",):
                        availability[gpu_key] = {
                            "available": False,
                            "reason": "Compute Units 余额不足",
                        }
                    else:
                        availability[gpu_key] = {
                            "available": True,
                            "reason": "账号已解锁可用",
                        }
                acc.runtime.gpu_availability = availability
                acc.runtime.gpu_checked_at = self._now_iso()
                self._sync_aggregate_state()
                if not quiet:
                    ok_list = [k for k, v in availability.items() if v["available"]]
                    self.emit_log(
                        f"GPU availability detected for account '{acc.name}' (zero-cost): eligible={ok_list}"
                    )
                return self.snapshot()
        except Exception as exc:
            if not quiet:
                self.emit_log(f"GPU eligibility check warning ({acc.name}): {exc}", level="warn")

        for gpu_key in GPU_PRESETS:
            availability[gpu_key] = {
                "available": acc.runtime.authenticated,
                "reason": "未能拉取配额接口" if acc.runtime.authenticated else "请先登录 Google Colab",
            }
        acc.runtime.gpu_availability = availability
        acc.runtime.gpu_checked_at = self._now_iso()
        self._sync_aggregate_state()
        return self.snapshot()

    async def start_oauth_login(self, account_id: str | None = None) -> dict[str, Any]:
        acc = self.get_account(account_id)
        colab = self._colab_bin()
        if not shutil.which(colab) and not Path(colab).exists():
            raise RuntimeError("未检测到 google-colab-cli，请在 Docker 容器或已安装 colab CLI 的 Linux/WSL 环境中运行。")

        if acc._oauth_proc and acc._oauth_proc.returncode is None:
            acc._oauth_proc.kill()
            await acc._oauth_proc.wait()

        acc_env = self._account_env(acc)
        logout_p = await asyncio.create_subprocess_exec(
            colab, "logout", stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, env=acc_env
        )
        await logout_p.wait()

        self.emit_log(f"Initiating Colab OAuth2 authorization flow for account '{acc.name}'...")
        acc._oauth_proc = await asyncio.create_subprocess_exec(
            colab,
            "usage",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=acc_env,
        )

        buf = ""
        url = ""
        deadline = time.time() + 20
        assert acc._oauth_proc.stdout is not None
        while time.time() < deadline:
            try:
                chunk = await asyncio.wait_for(acc._oauth_proc.stdout.read(512), timeout=2.0)
            except asyncio.TimeoutError:
                if url:
                    break
                continue
            if not chunk:
                break
            buf += chunk.decode("utf-8", errors="replace")
            m = re.search(r"(https://accounts\.google\.com/o/oauth2/auth\S+)", buf)
            if m:
                url = m.group(1)
            if "Enter the authorization code" in buf and url:
                break

        if not url:
            if acc._oauth_proc.returncode is None:
                acc._oauth_proc.kill()
            raise RuntimeError(f"未能获取 Google OAuth2 授权链接，输出：{buf[-500:]}")

        acc.runtime.oauth_pending = True
        acc.runtime.oauth_url = url
        acc.runtime.authenticated = False
        acc.runtime.updated_at = self._now_iso()
        self._sync_aggregate_state()
        self.emit_log(f"OAuth2 authorization URL generated for account '{acc.name}'. Waiting for user code submission.")
        return {"account_id": acc.id, "oauth_url": url}

    async def submit_oauth_code(self, code: str, account_id: str | None = None) -> dict[str, Any]:
        acc = self.get_account(account_id)
        code = code.strip()
        if not code:
            raise ValueError("Authorization code 不能为空")
        if not acc._oauth_proc or acc._oauth_proc.returncode is not None:
            raise RuntimeError("当前没有等待中的 OAuth2 授权流程，请先点击「获取登录链接」。")

        assert acc._oauth_proc.stdin is not None
        assert acc._oauth_proc.stdout is not None
        self.emit_log(f"Submitting OAuth2 authorization code for account '{acc.name}'...")
        acc._oauth_proc.stdin.write((code + "\n").encode("utf-8"))
        await acc._oauth_proc.stdin.drain()
        acc._oauth_proc.stdin.close()

        out_bytes = await asyncio.wait_for(acc._oauth_proc.stdout.read(), timeout=30)
        rc = await acc._oauth_proc.wait()
        out_text = out_bytes.decode("utf-8", errors="replace").strip()

        acc.runtime.oauth_pending = False
        acc.runtime.oauth_url = ""
        if rc != 0:
            err_msg = out_text[-400:] or f"OAuth2 failed with exit code {rc}"
            acc.runtime.last_error = err_msg
            self.state.last_error = err_msg
            self._sync_aggregate_state()
            self.emit_log(f"OAuth2 login failed for account '{acc.name}': {err_msg}", level="error")
            raise RuntimeError(err_msg)

        self.emit_log(f"Colab OAuth2 login succeeded for account '{acc.name}'!")
        self._ensure_ssh_key(acc)
        return await self.refresh_account(acc.id)

    async def logout(self, account_id: str | None = None) -> dict[str, Any]:
        acc = self.get_account(account_id)
        for inst in list(self.instances.values()):
            if inst.config.account_id == acc.id:
                await self._stop_tunnel(inst)
                inst.runtime.service_accepting_traffic = False
                inst.runtime.remote_healthy = False
                inst.runtime.active_gpu = ""
                if inst.runtime.phase in ("running", "paused"):
                    inst.runtime.phase = "idle"
        colab = self._colab_bin()
        if shutil.which(colab) or Path(colab).exists():
            proc = await asyncio.create_subprocess_exec(
                colab, "logout", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=self._account_env(acc)
            )
            await proc.communicate()
        acc.runtime.authenticated = False
        acc.runtime.oauth_pending = False
        acc.runtime.oauth_url = ""
        acc.runtime.cu_balance = None
        acc.runtime.cu_rate = None
        acc.runtime.active_assignments = 0
        acc.runtime.sessions = []
        acc.runtime.sessions_detail = []
        acc.runtime.gpu_availability = {
            k: {"available": False, "reason": "请先登录 Google Colab"}
            for k in GPU_PRESETS
        }
        acc.runtime.updated_at = self._now_iso()
        self._sync_aggregate_state()
        self.emit_log(f"Logged out Google Colab account '{acc.name}'.")
        return self.snapshot()

    # ------------------------------------------------------------------
    # Deploy / Start / Pause / Resume / Stop Lifecycle (Per-Instance)
    # ------------------------------------------------------------------
    def update_config(self, patch: dict[str, Any], instance_id: str | None = None) -> DeployConfig:
        inst = self.get_instance(instance_id)
        self.update_instance(inst.id, patch)
        return inst.config

    def _colab_log_path(self, account: ColabAccount | None = None) -> Path:
        return self._account_home(account) / ".config" / "colab-cli" / "colab.log"

    async def _tail_colab_log(
        self,
        log_path: Path,
        start_offset: int,
        stop_event: asyncio.Event,
        instance_id: str = "",
        capture_lines: list[str] | None = None,
    ) -> None:
        """Tail colab-cli's internal file log so retries, 503s, and timeouts appear live in the UI."""
        offset = start_offset
        partial = ""

        def _drain_once() -> None:
            nonlocal offset, partial
            if not log_path.exists():
                return
            try:
                size = log_path.stat().st_size
                if size < offset:
                    offset = 0
                    partial = ""
                if size <= offset:
                    return
                with log_path.open("rb") as fh:
                    fh.seek(offset)
                    chunk = fh.read(size - offset)
                offset += len(chunk)
            except OSError:
                return

            text = partial + chunk.decode("utf-8", errors="replace")
            lines = text.splitlines(keepends=True)
            partial = ""
            if lines and not lines[-1].endswith(("\n", "\r")):
                partial = lines.pop()

            for raw in lines:
                parsed = _parse_colab_log_line(raw)
                if parsed is not None:
                    level, msg = parsed
                    if capture_lines is not None:
                        capture_lines.append(msg)
                    self.emit_log(msg, level=level, instance_id=instance_id)

        while not stop_event.is_set():
            _drain_once()
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=0.5)
            except asyncio.TimeoutError:
                pass
        _drain_once()
        if partial:
            parsed = _parse_colab_log_line(partial)
            if parsed is not None:
                level, msg = parsed
                if capture_lines is not None:
                    capture_lines.append(msg)
                self.emit_log(msg, level=level, instance_id=instance_id)

    async def _run_streaming(
        self,
        cmd: list[str],
        *,
        capture_summary: bool = False,
        capture_lines: list[str] | None = None,
        tail_colab_log: bool | None = None,
        track_proc: bool = True,
        instance_id: str = "",
        inst: ModelInstance | None = None,
        account: ColabAccount | None = None,
    ) -> tuple[int, dict[str, Any]]:
        acc = account or (self.get_account(inst.config.account_id) if inst is not None else self.get_account())
        self.emit_log("$ " + " ".join(cmd), instance_id=instance_id)
        if tail_colab_log is None:
            tail_colab_log = bool(cmd) and Path(cmd[0]).name == "colab"

        stop_tail = asyncio.Event()
        tail_task: asyncio.Task[None] | None = None
        if tail_colab_log:
            log_path = self._colab_log_path(acc)
            try:
                start_offset = log_path.stat().st_size if log_path.exists() else 0
            except OSError:
                start_offset = 0
            tail_task = asyncio.create_task(
                self._tail_colab_log(
                    log_path,
                    start_offset,
                    stop_tail,
                    instance_id=instance_id,
                    capture_lines=capture_lines,
                )
            )

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=self._account_env(acc),
        )
        if inst is not None and track_proc:
            inst._active_proc = proc
        summary: dict[str, Any] = {}
        try:
            assert proc.stdout is not None
            async for raw_line in proc.stdout:
                line = _ANSI_ESCAPE_RE.sub("", raw_line.decode("utf-8", errors="replace")).rstrip("\r\n")
                if not line:
                    continue
                if capture_lines is not None:
                    capture_lines.append(line)
                self.emit_log(line, level=_classify_stream_level(line), instance_id=instance_id)
                if capture_summary and "DEPLOY_SUMMARY=" in line:
                    try:
                        summary = json.loads(line.split("DEPLOY_SUMMARY=", 1)[1].strip())
                    except Exception:
                        pass
            rc = await proc.wait()
            return rc, summary
        except asyncio.CancelledError:
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=3.0)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
            raise
        finally:
            if inst is not None and track_proc and inst._active_proc is proc:
                inst._active_proc = None
            if tail_task is not None:
                stop_tail.set()
                try:
                    await asyncio.wait_for(tail_task, timeout=2.0)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    tail_task.cancel()

    async def _cancel_active_deploy(self, inst: ModelInstance) -> None:
        """Interrupt an in-progress deploy/start for an instance before stopping."""
        task = inst._deploy_task
        if task and not task.done():
            proc = inst._active_proc
            if proc and proc.returncode is None:
                proc.terminate()
            self.emit_log(
                f"Cancelling in-progress deployment task for '{inst.name}'...",
                level="warn",
                instance_id=inst.id,
            )
            task.cancel()
            try:
                await asyncio.wait_for(task, timeout=5.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass

    async def _diagnose_allocation_failure(
        self,
        inst: ModelInstance,
        acc: ColabAccount,
        gpu: str,
        output_lines: list[str],
    ) -> str:
        """Query live Google Colab account/assignments right after `colab new` fails to pinpoint HTTP 412 cause."""
        joined = "\n".join(output_lines).lower()
        is_412 = any(
            tok in joined
            for tok in ("412", "precondition failed", "allocation refused", "toomanyassignmentserror")
        )
        try:
            await self._refresh_single_account(acc)
            self._sync_aggregate_state()
        except Exception:
            return ""

        if not is_412:
            return ""

        details = list(acc.runtime.sessions_detail or [])
        active_cnt = max(int(acc.runtime.active_assignments or 0), len(details))
        bal = acc.runtime.cu_balance
        bal_str = f"{bal:.2f}" if bal is not None else "--"
        rate_str = f"{acc.runtime.cu_rate:.2f}" if acc.runtime.cu_rate is not None else "--"

        if active_cnt > 0:
            summary = self._format_sessions_summary(details) or f"{active_cnt} active assignment(s)"
            self.emit_log(
                f"HTTP 412 diagnosis (account={acc.name}): found {active_cnt} active remote session(s) on Google Colab [{summary}] (balance={bal_str} CU, rate={rate_str} CU/hr). Single-instance stop only stops '{inst.config.session}'; release orphaned/other sessions in Accounts or run Stop All.",
                level="warn",
                instance_id=inst.id,
            )
            return f"HTTP 412: {active_cnt} active remote session(s) on account"

        if bal is not None and bal <= 0.01 and gpu.upper() != "T4":
            self.emit_log(
                f"HTTP 412 diagnosis (account={acc.name}): Compute Units balance is {bal:.2f} CU, insufficient for {gpu}. Top up CU, switch to T4, or bind another Colab account.",
                level="warn",
                instance_id=inst.id,
            )
            return f"HTTP 412: insufficient CU ({bal:.2f} CU)"

        self.emit_log(
            f"HTTP 412 diagnosis (account={acc.name}): 0 active remote sessions on Google Colab (balance={bal_str} CU). This is NOT a concurrent session limit — Google Colab temporarily refused {gpu} allocation (GPU pool capacity, dynamic usage limit, or cooldown). Wait and retry, switch GPU, or try another Colab account.",
            level="warn",
            instance_id=inst.id,
        )
        return f"HTTP 412: Google Colab {gpu} capacity/usage limit (0 active sessions)"

    def _remote_env_args(self, cfg: DeployConfig, action: str, model_alias: str = "") -> list[str]:
        args = [
            "--env", f"ACTION={action}",
            "--env", f"HF_REPO={cfg.hf_repo}",
            "--env", f"MODEL_ALIAS={model_alias}",
            "--env", f"QUANT={cfg.quant}",
            "--env", f"CTX_SIZE={cfg.ctx_size}",
            "--env", f"N_CPU_MOE={cfg.n_cpu_moe}",
            "--env", f"NGRAM_ON_GPU={cfg.ngram_on_gpu}",
            "--env", f"THINKING={cfg.thinking}",
            "--env", f"ENABLE_VISION={'1' if cfg.enable_vision else '0'}",
            "--env", f"ENABLE_MTP={'1' if cfg.enable_mtp else '0'}",
            "--env", f"PORT={REMOTE_LLAMA_PORT}",
        ]
        if cfg.hf_token:
            args += ["--env", f"HF_TOKEN={cfg.hf_token}"]
        return args

    async def trigger_deploy(
        self,
        config_patch: dict[str, Any] | None = None,
        *,
        recreate_vm: bool = False,
        instance_id: str | None = None,
    ) -> dict[str, Any]:
        inst = self.get_instance(instance_id)
        inst._manual_stopped_window_key = ""
        if config_patch:
            self.update_instance(inst.id, config_patch)
        if inst._deploy_task and not inst._deploy_task.done():
            raise RuntimeError(f"模型实例「{inst.name}」已有部署/启动任务正在执行，请等待完成。")
        inst._deploy_task = asyncio.create_task(
            self._deploy_worker(inst, action="deploy", recreate_vm=recreate_vm)
        )
        return {"started": True, "phase": "deploying", "instance_id": inst.id}

    async def trigger_start(self, instance_id: str | None = None) -> dict[str, Any]:
        inst = self.get_instance(instance_id)
        inst._manual_stopped_window_key = ""
        if inst._deploy_task and not inst._deploy_task.done():
            raise RuntimeError(f"模型实例「{inst.name}」已有部署/启动任务正在执行，请等待完成。")
        inst._deploy_task = asyncio.create_task(
            self._deploy_worker(inst, action="start", recreate_vm=False)
        )
        return {"started": True, "phase": "starting", "instance_id": inst.id}

    async def _cleanup_orphaned_endpoints(
        self,
        acc: ColabAccount,
        *,
        gpu_filter: str = "",
        instance_id: str = "",
    ) -> list[str]:
        """Directly unassign orphaned remote Colab VMs (not mapped in local sessions.json)."""
        try:
            await self._refresh_single_account(acc)
        except Exception:
            pass
        orphans = [
            d for d in (acc.runtime.sessions_detail or [])
            if d.get("orphaned") and str(d.get("endpoint") or "").strip()
        ]
        if gpu_filter:
            gf = gpu_filter.strip().upper()
            matched = [d for d in orphans if str(d.get("hardware") or "").strip().upper() == gf]
            if matched:
                orphans = matched
        released: list[str] = []
        for d in orphans:
            ep = str(d.get("endpoint") or "").strip()
            hw = str(d.get("hardware") or "").strip() or "CPU"
            ok = await self._unassign_endpoint_http(acc, ep)
            if ok:
                released.append(f"{ep} ({hw})")
                self.emit_log(
                    f"Auto-released orphaned remote Colab VM '{ep}' ({hw}) on account '{acc.name}' via Colab API.",
                    level="warn",
                    instance_id=instance_id,
                )
        if released:
            try:
                await self._refresh_single_account(acc)
                self._sync_aggregate_state()
            except Exception:
                pass
        return released

    async def _deploy_worker(self, inst: ModelInstance, *, action: str, recreate_vm: bool) -> None:
        async with inst._op_lock:
            colab = self._colab_bin()
            cfg = inst.config
            acc = self.get_account(cfg.account_id)
            inst.runtime.phase = "deploying" if action == "deploy" else "starting"
            inst.runtime.last_error = ""
            inst.runtime.updated_at = self._now_iso()
            self._sync_aggregate_state()
            try:
                self._ensure_ssh_key(acc)
                sessions = await self._list_sessions(acc)
                if recreate_vm and cfg.session in sessions:
                    self.emit_log(
                        f"Recreating VM for '{inst.name}': stopping existing session '{cfg.session}'...",
                        instance_id=inst.id,
                    )
                    await self._stop_tunnel(inst)
                    await self._run_streaming(
                        [colab, "stop", "-s", cfg.session], instance_id=inst.id, inst=inst, account=acc
                    )
                    sessions = await self._list_sessions(acc)

                freshly_created = False
                if cfg.session not in sessions:
                    self.emit_log(
                        f"Provisioning Colab GPU runtime for '{inst.name}' (account={acc.name}): session={cfg.session}, gpu={cfg.gpu}...",
                        instance_id=inst.id,
                    )
                    alloc_lines: list[str] = []
                    rc, _ = await self._run_streaming(
                        [colab, "new", "-s", cfg.session, "--gpu", cfg.gpu],
                        capture_lines=alloc_lines,
                        instance_id=inst.id,
                        inst=inst,
                        account=acc,
                    )
                    if rc != 0:
                        diag = await self._diagnose_allocation_failure(inst, acc, cfg.gpu, alloc_lines)
                        orphans = [
                            d for d in (acc.runtime.sessions_detail or [])
                            if d.get("orphaned") and str(d.get("endpoint") or "").strip()
                        ]
                        if diag.startswith("HTTP 412:") and orphans:
                            summary_str = self._format_sessions_summary(orphans)
                            self.emit_log(
                                f"Detected {len(orphans)} orphaned remote Colab VM(s) blocking allocation [{summary_str}]; auto-releasing and retrying once...",
                                level="warn",
                                instance_id=inst.id,
                            )
                            released = await self._cleanup_orphaned_endpoints(acc, instance_id=inst.id)
                            if released:
                                await asyncio.sleep(2.0)
                                alloc_lines = []
                                rc, _ = await self._run_streaming(
                                    [colab, "new", "-s", cfg.session, "--gpu", cfg.gpu],
                                    capture_lines=alloc_lines,
                                    instance_id=inst.id,
                                    inst=inst,
                                    account=acc,
                                )
                                if rc != 0:
                                    diag = await self._diagnose_allocation_failure(inst, acc, cfg.gpu, alloc_lines)
                        if rc != 0:
                            suffix = f" ({diag})" if diag else ""
                            raise RuntimeError(f"colab new --gpu {cfg.gpu} failed (exit {rc}){suffix}")
                    freshly_created = True
                    # Give Colab's fresh runtime proxy a brief moment to settle before hitting Jupyter exec
                    await asyncio.sleep(3.0)
                else:
                    self.emit_log(
                        f"Reusing active Colab session '{cfg.session}' for '{inst.name}' (account={acc.name})",
                        instance_id=inst.id,
                    )

                if action == "start" and inst.runtime.tunnel_connected:
                    if await self._probe_tunnel_health(inst):
                        inst.runtime.service_accepting_traffic = True
                        inst.runtime.remote_healthy = True
                        inst.runtime.phase = "running"
                        inst.runtime.last_api_activity_ts = time.time()
                        inst.runtime.updated_at = self._now_iso()
                        self._sync_aggregate_state()
                        self.emit_log(
                            f"Service '{inst.name}' resumed immediately (remote llama-server already healthy).",
                            instance_id=inst.id,
                        )
                        await self.refresh_account(acc.id)
                        return

                # Never run `colab ssh --force` concurrently with `colab exec` on the same Jupyter kernel
                await self._stop_tunnel(inst)

                # NOTE: We no longer upload 60MB+ prebuilt binaries via `colab upload` (which sends an
                # 80MB+ base64 JSON PUT through Colab's Jupyter Contents proxy and frequently triggers
                # 404/401 runtime loss). Instead, remote/deploy_model.py pulls official llama.cpp CUDA
                # prebuilt releases directly on Colab's 10Gbps network in ~3 seconds!

                cmd = [
                    colab, "exec", "-s", cfg.session, "--timeout", "0",
                    *self._remote_env_args(cfg, action, model_alias=inst.model_alias),
                    "-f", str(REMOTE_SCRIPT),
                ]
                exec_lines: list[str] = []
                rc, summary = await self._run_streaming(
                    cmd, capture_summary=True, capture_lines=exec_lines, instance_id=inst.id, inst=inst, account=acc
                )
                # If a freshly provisioned Colab session transiently lost its proxy (404/401), clean orphan & re-provision once
                if rc != 0 and freshly_created and any("appears to be lost" in ln.lower() for ln in exec_lines):
                    self.emit_log(
                        f"Fresh Colab session '{cfg.session}' lost proxy handshake (404/401); cleaning orphaned VM and retrying allocation once...",
                        level="warn",
                        instance_id=inst.id,
                    )
                    await self._cleanup_orphaned_endpoints(acc, gpu_filter=cfg.gpu, instance_id=inst.id)
                    await asyncio.sleep(2.0)
                    rc_new, _ = await self._run_streaming(
                        [colab, "new", "-s", cfg.session, "--gpu", cfg.gpu],
                        instance_id=inst.id,
                        inst=inst,
                        account=acc,
                    )
                    if rc_new == 0:
                        await asyncio.sleep(3.0)
                        rc, summary = await self._run_streaming(
                            cmd, capture_summary=True, instance_id=inst.id, inst=inst, account=acc
                        )
                if rc != 0:
                    raise RuntimeError(f"Remote {action} script failed with exit code {rc}")

                if summary:
                    inst.runtime.deploy_summary = summary
                    self._save_state()

                await self._ensure_tunnel_running(inst)
                for _ in range(10):
                    if await self._probe_tunnel_health(inst):
                        break
                    await asyncio.sleep(2.0)

                inst.runtime.remote_healthy = await self._probe_tunnel_health(inst)
                inst.runtime.service_accepting_traffic = True
                inst.runtime.phase = "running"
                inst.runtime.last_api_activity_ts = time.time()
                inst.runtime.updated_at = self._now_iso()
                self._sync_aggregate_state()
                self.emit_log(
                    f"Model '{inst.name}' (model={inst.model_alias}) is LIVE on OpenAI API Gateway!",
                    instance_id=inst.id,
                )
                await self.refresh_account(acc.id)
            except asyncio.CancelledError:
                inst.runtime.phase = "stopped"
                inst.runtime.updated_at = self._now_iso()
                self._sync_aggregate_state()
                self.emit_log(
                    f"Deployment/start task cancelled for '{inst.name}'.",
                    level="warn",
                    instance_id=inst.id,
                )
                raise
            except Exception as exc:
                inst.runtime.phase = "error"
                inst.runtime.last_error = str(exc)
                inst.runtime.updated_at = self._now_iso()
                self.state.last_error = f"[{inst.name}] {exc}"
                self._sync_aggregate_state()
                self.emit_log(f"Operation failed ({inst.name}): {exc}", level="error", instance_id=inst.id)
            finally:
                inst.runtime.updated_at = self._now_iso()
                self._sync_aggregate_state()

    def _bin_cache_path(self, gpu: str) -> Path:
        safe_gpu = re.sub(r"[^A-Za-z0-9_-]+", "", (gpu or "L4").upper()) or "L4"
        return BIN_CACHE_DIR / f"llama-server-{safe_gpu}.gz"

    async def _maybe_upload_cached_llama(self, inst: ModelInstance, acc: ColabAccount | None = None) -> None:
        gpu = (inst.runtime.active_gpu or inst.config.gpu or "L4").upper()
        cache_file = self._bin_cache_path(gpu)
        if not cache_file.exists() or cache_file.stat().st_size < 1_000_000:
            return
        colab = self._colab_bin()
        size_mb = cache_file.stat().st_size / (1024 * 1024)
        self.emit_log(
            f"Found cached prebuilt llama-server for {gpu} ({size_mb:.1f} MB). Uploading to skip CUDA compile...",
            instance_id=inst.id,
        )
        try:
            rc, _ = await self._run_streaming(
                [colab, "upload", "-s", inst.config.session, str(cache_file), "/content/llama-server-cached.gz"],
                instance_id=inst.id,
                inst=inst,
                account=acc,
            )
            if rc != 0:
                self.emit_log(
                    f"Prebuilt binary upload exited with code {rc}; will compile on Colab instead.",
                    level="warn",
                    instance_id=inst.id,
                )
        except Exception as exc:
            self.emit_log(f"Prebuilt binary upload skipped: {exc}", level="warn", instance_id=inst.id)

    async def _maybe_cache_compiled_llama(self, inst: ModelInstance, acc: ColabAccount | None = None) -> None:
        gpu = (inst.runtime.active_gpu or inst.config.gpu or "L4").upper()
        cache_file = self._bin_cache_path(gpu)
        if cache_file.exists() and cache_file.stat().st_size > 1_000_000:
            return
        colab = self._colab_bin()
        target_acc = acc or self.get_account(inst.config.account_id)
        BIN_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp_raw = BIN_CACHE_DIR / f".tmp-llama-server-{gpu}-{secrets.token_hex(4)}"
        tmp_gz = BIN_CACHE_DIR / f".tmp-llama-server-{gpu}-{secrets.token_hex(4)}.gz"
        self.emit_log(
            f"Caching compiled llama-server binary for {gpu} into persistent /data/bin_cache for instant future deploys...",
            instance_id=inst.id,
        )
        try:
            proc = await asyncio.create_subprocess_exec(
                colab, "download", "-s", inst.config.session,
                "/content/llama.cpp/build/bin/llama-server", str(tmp_raw),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=self._account_env(target_acc),
            )
            await asyncio.wait_for(proc.communicate(), timeout=180)
            if proc.returncode == 0 and tmp_raw.exists() and tmp_raw.stat().st_size > 1_000_000:
                def _compress() -> float:
                    with tmp_raw.open("rb") as src, gzip.open(tmp_gz, "wb", compresslevel=5) as dst:
                        shutil.copyfileobj(src, dst)
                    tmp_gz.replace(cache_file)
                    return cache_file.stat().st_size / (1024 * 1024)

                mb = await asyncio.to_thread(_compress)
                self.emit_log(
                    f"Saved prebuilt llama-server cache for {gpu} ({mb:.1f} MB). Future {gpu} VMs will skip compilation!",
                    instance_id=inst.id,
                )
        except Exception as exc:
            self.emit_log(f"Binary cache save skipped: {exc}", level="warn", instance_id=inst.id)
        finally:
            tmp_raw.unlink(missing_ok=True)
            tmp_gz.unlink(missing_ok=True)

    async def pause_service(
        self, *, stop_remote_server: bool = False, instance_id: str | None = None
    ) -> dict[str, Any]:
        inst = self.get_instance(instance_id)
        async with inst._op_lock:
            inst.runtime.service_accepting_traffic = False
            inst.runtime.phase = "paused"
            self._sync_aggregate_state()
            self.emit_log(
                f"Paused OpenAI traffic for '{inst.name}' (model={inst.model_alias}).",
                instance_id=inst.id,
            )
            if stop_remote_server:
                colab = self._colab_bin()
                self.emit_log(
                    f"Stopping remote llama-server for '{inst.name}' to release GPU VRAM...",
                    instance_id=inst.id,
                )
                rc, _ = await self._run_streaming(
                    [
                        colab, "exec", "-s", inst.config.session, "--timeout", "60",
                        *self._remote_env_args(inst.config, "stop_server"),
                        "-f", str(REMOTE_SCRIPT),
                    ],
                    instance_id=inst.id,
                    inst=inst,
                )
                if rc == 0:
                    inst.runtime.remote_healthy = False
                    self.emit_log(
                        f"Remote llama-server stopped for '{inst.name}'; VM stays warm for fast resume.",
                        instance_id=inst.id,
                    )
            inst.runtime.updated_at = self._now_iso()
            self._sync_aggregate_state()
            return self.snapshot()

    async def stop_service(self, instance_id: str | None = None, *, manual: bool = True) -> dict[str, Any]:
        inst = self.get_instance(instance_id)
        if inst._stop_task and not inst._stop_task.done():
            return await asyncio.shield(inst._stop_task)
        task = asyncio.create_task(self._stop_service_impl(inst, manual=manual))
        inst._stop_task = task
        try:
            return await asyncio.shield(task)
        finally:
            if inst._stop_task is task and task.done():
                inst._stop_task = None

    async def _stop_service_impl(self, inst: ModelInstance, *, manual: bool = True) -> dict[str, Any]:
        acc = self.get_account(inst.config.account_id)
        if manual and inst.config.schedule_enabled:
            sched = evaluate_schedule_window(inst.config)
            if sched["in_window"]:
                inst._manual_stopped_window_key = sched["window_key"]
        await self._cancel_active_deploy(inst)
        async with inst._op_lock:
            inst.runtime.phase = "stopping"
            inst.runtime.service_accepting_traffic = False
            inst.runtime.remote_healthy = False
            self._sync_aggregate_state()
            await self._stop_tunnel(inst)

            colab = self._colab_bin()
            stop_lines: list[str] = []
            stop_rc = 0
            ran_cli = False
            if shutil.which(colab) or Path(colab).exists():
                ran_cli = True
                self.emit_log(
                    f"Terminating Colab VM session '{inst.config.session}' for '{inst.name}' (account={acc.name})...",
                    instance_id=inst.id,
                )
                stop_rc, _ = await self._run_streaming(
                    [colab, "stop", "-s", inst.config.session],
                    capture_lines=stop_lines,
                    track_proc=False,
                    instance_id=inst.id,
                    inst=inst,
                    account=acc,
                )

            inst.runtime.phase = "stopped"
            inst.runtime.active_gpu = ""
            inst.runtime.deploy_summary = {}
            inst.runtime.updated_at = self._now_iso()
            self._save_state()
            self._sync_aggregate_state()

            try:
                await self.refresh_account(acc.id)
            except Exception:
                pass

            not_found = ran_cli and any("not found" in ln.lower() for ln in stop_lines)
            rem_details = list(acc.runtime.sessions_detail or [])
            rem_cnt = max(int(acc.runtime.active_assignments or 0), len(rem_details))

            # If local session entry was missing (e.g. after colab-cli auto-cleaned a lost session),
            # automatically unassign matching orphaned remote VM(s) on this account so billing truly stops!
            if not_found and any(d.get("orphaned") for d in rem_details):
                released = await self._cleanup_orphaned_endpoints(
                    acc, gpu_filter=inst.config.gpu, instance_id=inst.id
                )
                if released:
                    rem_details = list(acc.runtime.sessions_detail or [])
                    rem_cnt = max(int(acc.runtime.active_assignments or 0), len(rem_details))
                    not_found = False
                    stop_rc = 0

            if not_found:
                if rem_cnt > 0:
                    summary = self._format_sessions_summary(rem_details) or f"{rem_cnt} active assignment(s)"
                    rate_str = f"{acc.runtime.cu_rate:.2f}" if acc.runtime.cu_rate is not None else "--"
                    self.emit_log(
                        f"Local session '{inst.config.session}' was not found, but account '{acc.name}' still has {rem_cnt} active remote session(s) on Google Colab [{summary}] ({rate_str} CU/hr). Stop them in Accounts or click Stop All to halt billing.",
                        level="warn",
                        instance_id=inst.id,
                    )
                else:
                    self.emit_log(
                        f"Session '{inst.config.session}' was already inactive for '{inst.name}' (0 active VMs on account '{acc.name}').",
                        instance_id=inst.id,
                    )
            elif stop_rc != 0 and ran_cli:
                self.emit_log(
                    f"Colab stop for '{inst.name}' exited with code {stop_rc}; current active VMs on account '{acc.name}': {rem_cnt}.",
                    level="warn",
                    instance_id=inst.id,
                )
            else:
                self.emit_log(f"Colab VM released for '{inst.name}'.", instance_id=inst.id)
                if rem_cnt > 0:
                    summary = self._format_sessions_summary(rem_details) or f"{rem_cnt} active assignment(s)"
                    self.emit_log(
                        f"Note: account '{acc.name}' still has {rem_cnt} other active remote session(s) [{summary}].",
                        level="warn",
                        instance_id=inst.id,
                    )
            return self.snapshot()

    async def stop_account_session(
        self,
        account_id: str,
        *,
        target: str = "",
        endpoint: str = "",
    ) -> dict[str, Any]:
        """Stop a single Colab session or orphaned/browser remote endpoint on an account."""
        acc = self.get_account(account_id)
        clean_target = (target or "").strip()
        clean_ep = (endpoint or "").strip()
        if not clean_target and not clean_ep:
            raise ValueError("必须指定会话名称或远端 Endpoint ID")

        # Resolve paired name/endpoint from cached session details when only one was supplied
        matched_name = clean_target
        matched_ep = clean_ep
        for item in acc.runtime.sessions_detail:
            i_name = str(item.get("name") or "").strip()
            i_ep = str(item.get("endpoint") or "").strip()
            if (clean_ep and i_ep == clean_ep) or (clean_target and (i_name == clean_target or i_ep == clean_target)):
                if not matched_ep and i_ep:
                    matched_ep = i_ep
                if (not matched_name or matched_name == "?") and i_name and i_name != "?":
                    matched_name = i_name
                break
        if not matched_ep and matched_name.startswith(("m-s-", "gpu-", "tpu-", "cpu-")):
            matched_ep = matched_name

        # Disconnect any local model instance bound to this named session
        for inst in list(self.instances.values()):
            if inst.config.account_id == acc.id and matched_name and inst.config.session == matched_name:
                await self._cancel_active_deploy(inst)
                await self._stop_tunnel(inst)
                inst.runtime.phase = "stopped"
                inst.runtime.service_accepting_traffic = False
                inst.runtime.remote_healthy = False
                inst.runtime.active_gpu = ""
                inst.runtime.deploy_summary = {}
                inst.runtime.updated_at = self._now_iso()

        display_target = matched_name or matched_ep
        self.emit_log(
            f"Terminating Colab session '{display_target}' on account '{acc.name}'...",
            level="warn",
        )

        colab = self._colab_bin()
        cli_lines: list[str] = []
        cli_ok = False
        cli_arg = matched_name if (matched_name and matched_name != "?") else matched_ep
        if cli_arg and (shutil.which(colab) or Path(colab).exists()):
            rc, _ = await self._run_streaming(
                [colab, "stop", "-s", cli_arg],
                capture_lines=cli_lines,
                track_proc=False,
                account=acc,
            )
            not_found = any("not found" in ln.lower() for ln in cli_lines)
            cli_ok = (rc == 0) and not not_found

        used_direct = False
        if matched_ep and not cli_ok:
            used_direct = await self._unassign_endpoint_http(acc, matched_ep)
            if used_direct:
                self.emit_log(
                    f"Directly unassigned remote Colab endpoint '{matched_ep}' on account '{acc.name}' via Colab API.",
                )

        try:
            await self.refresh_account(acc.id)
        except Exception:
            pass

        # Double-check whether the remote endpoint is still active even after CLI exit 0
        if matched_ep and any(str(d.get("endpoint") or "").strip() == matched_ep for d in acc.runtime.sessions_detail):
            if await self._unassign_endpoint_http(acc, matched_ep):
                used_direct = True
                self.emit_log(
                    f"Directly unassigned remaining remote Colab endpoint '{matched_ep}' on account '{acc.name}' via Colab API.",
                )
                try:
                    await self.refresh_account(acc.id)
                except Exception:
                    pass

        self._save_state()
        self._sync_aggregate_state()
        if cli_ok or used_direct:
            self.emit_log(f"Colab session '{display_target}' released on account '{acc.name}'.")
        else:
            self.emit_log(
                f"Could not confirm termination of session '{display_target}' on account '{acc.name}'.",
                level="warn",
            )
        return self.snapshot()

    async def stop_all_sessions(self, account_id: str | None = None) -> dict[str, Any]:
        """Emergency kill-switch: stop ALL active Colab assignments for one account or across all accounts."""
        target_accounts = (
            [self.get_account(account_id)]
            if account_id
            else list(self.accounts.values())
        )
        target_ids = {a.id for a in target_accounts}

        for inst in list(self.instances.values()):
            if inst.config.account_id not in target_ids:
                continue
            if inst.config.schedule_enabled:
                sched = evaluate_schedule_window(inst.config)
                if sched["in_window"]:
                    inst._manual_stopped_window_key = sched["window_key"]
            await self._cancel_active_deploy(inst)
            await self._stop_tunnel(inst)
            inst.runtime.phase = "stopping"
            inst.runtime.service_accepting_traffic = False
            inst.runtime.remote_healthy = False
        self._sync_aggregate_state()

        colab = self._colab_bin()
        has_cli = bool(shutil.which(colab) or Path(colab).exists())
        for acc in target_accounts:
            if not (account_id or acc.runtime.authenticated):
                acc.runtime.sessions = []
                acc.runtime.sessions_detail = []
                continue
            if has_cli:
                self.emit_log(
                    f"Emergency stop: terminating ALL active Colab sessions for account '{acc.name}' (`colab stop --all`)...",
                    level="warn",
                )
                await self._run_streaming([colab, "stop", "--all"], track_proc=False, account=acc)

            # Verify via live Colab API and directly unassign any residual/orphaned remote endpoints
            try:
                await self._refresh_single_account(acc)
            except Exception:
                pass
            residual = [
                str(d.get("endpoint") or "").strip()
                for d in acc.runtime.sessions_detail
                if str(d.get("endpoint") or "").strip()
            ]
            if residual:
                self.emit_log(
                    f"Cleaning up {len(residual)} residual remote Colab endpoint(s) on account '{acc.name}' via direct API...",
                    level="warn",
                )
                for ep in residual:
                    ok = await self._unassign_endpoint_http(acc, ep)
                    if ok:
                        self.emit_log(
                            f"Directly unassigned remote Colab endpoint '{ep}' on account '{acc.name}' via Colab API.",
                        )

        for inst in list(self.instances.values()):
            if inst.config.account_id not in target_ids:
                continue
            inst.runtime.phase = "stopped"
            inst.runtime.deploy_summary = {}
            inst.runtime.active_gpu = ""
            inst.runtime.updated_at = self._now_iso()

        self._save_state()
        self._sync_aggregate_state()
        try:
            if account_id:
                await self.refresh_account(account_id)
            else:
                await self.refresh_status()
        except Exception:
            pass
        if account_id:
            self.emit_log(f"All Colab sessions terminated for account '{target_accounts[0].name}'.")
        else:
            self.emit_log("All Colab sessions terminated. Billing rate is now 0.00 CU/hr.")
        return self.snapshot()

    async def reconnect_tunnel(self, instance_id: str | None = None) -> dict[str, Any]:
        """Restart the WebSocket-SSH port forward for a specific model instance."""
        inst = self.get_instance(instance_id)
        self.emit_log(
            f"Reconnecting internal SSH tunnel for '{inst.name}' (127.0.0.1:{inst.tunnel_port})...",
            instance_id=inst.id,
        )
        await self._stop_tunnel(inst)
        await self._ensure_tunnel_running(inst)
        for _ in range(6):
            await asyncio.sleep(1.5)
            if await self._probe_tunnel_health(inst):
                inst.runtime.remote_healthy = True
                if inst.runtime.phase in ("idle", "error", "stopped"):
                    inst.runtime.phase = "running"
                    inst.runtime.service_accepting_traffic = True
                self.emit_log(
                    f"SSH tunnel reconnected for '{inst.name}' and upstream /health is OK.",
                    instance_id=inst.id,
                )
                break
        inst.runtime.updated_at = self._now_iso()
        self._sync_aggregate_state()
        return self.snapshot()

    @staticmethod
    def _ssh_control_path(inst: ModelInstance) -> Path | None:
        if os.name == "nt":
            return None
        safe_id = re.sub(r"[^a-zA-Z0-9_-]+", "_", inst.id)[:40]
        return Path(f"/tmp/colab-ssh-{safe_id}.sock")

    async def fetch_remote_telemetry(self, instance_id: str | None = None) -> dict[str, Any]:
        """Fetch live nvidia-smi, disk space, cached models, and tail of llama-server.log (reuses SSH ControlMaster)."""
        inst = self.get_instance(instance_id)
        acc = self.get_account(inst.config.account_id)
        colab = self._colab_bin()
        session = inst.config.session
        script = (
            "nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu "
            "--format=csv,noheader,nounits 2>/dev/null || echo 'NO_GPU'; "
            "echo '---DISK---'; df -h /content | tail -n 1; "
            "echo '---MODELS---'; ls -lh /content/models/gguf/*.gguf /content/models/*/*.gguf 2>/dev/null || true; "
            "echo '---LOG---'; tail -n 80 /content/llama-server.log 2>/dev/null || echo 'No llama-server.log'"
        )
        raw = ""
        ctrl_sock = self._ssh_control_path(inst)
        if ctrl_sock is not None and ctrl_sock.exists():
            try:
                proc_mux = await asyncio.create_subprocess_exec(
                    "ssh",
                    "-S", str(ctrl_sock),
                    "-o", "BatchMode=yes",
                    "-o", "ConnectTimeout=5",
                    "root@colab-runtime",
                    "bash", "-lc", script,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    env=self._account_env(acc),
                )
                mux_bytes, _ = await asyncio.wait_for(proc_mux.communicate(), timeout=15)
                if proc_mux.returncode == 0 and b"---DISK---" in mux_bytes:
                    raw = mux_bytes.decode("utf-8", errors="replace")
            except Exception:
                raw = ""

        if not raw:
            proc = await asyncio.create_subprocess_exec(
                colab, "ssh", "-s", session, "--", "bash", "-lc", script,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=self._account_env(acc),
            )
            out_bytes, _ = await asyncio.wait_for(proc.communicate(), timeout=25)
            raw = out_bytes.decode("utf-8", errors="replace")
        gpu_info: dict[str, Any] = {}
        disk_line = ""
        models_raw = ""
        log_tail = ""
        try:
            part_gpu, rest = raw.split("---DISK---", 1)
            part_disk, rest = rest.split("---MODELS---", 1)
            part_models, part_log = rest.split("---LOG---", 1)
            first_gpu = [ln.strip() for ln in part_gpu.splitlines() if "," in ln]
            if first_gpu:
                cols = [c.strip() for c in first_gpu[0].split(",")]
                if len(cols) >= 5:
                    gpu_info = {
                        "name": cols[0],
                        "vram_used_mb": int(float(cols[1])),
                        "vram_total_mb": int(float(cols[2])),
                        "util_pct": int(float(cols[3])),
                        "temp_c": int(float(cols[4])),
                    }
            disk_line = part_disk.strip()
            models_raw = part_models.strip()
            log_tail = part_log.strip()
        except ValueError:
            log_tail = raw.strip()
        return {
            "instance_id": inst.id,
            "instance_name": inst.name,
            "session": session,
            "gpu": gpu_info,
            "disk": disk_line,
            "cached_models": [ln for ln in models_raw.splitlines() if ln.strip()],
            "llama_log_tail": log_tail,
            "fetched_at": self._now_iso(),
        }

    async def inspect_hf_repo(self, repo_id: str, hf_token: str = "") -> dict[str, Any]:
        """List available .gguf files and exact sizes in any Hugging Face repository (60s TTL cache)."""
        repo_id = repo_id.strip()
        if not repo_id or "/" not in repo_id:
            raise ValueError("请输入有效的 Hugging Face 仓库名，格式为 owner/repo")
        cached = self._hf_cache.get(repo_id.lower())
        if cached and (time.time() - cached[0]) < 60.0:
            return cached[1]
        url = f"https://huggingface.co/api/models/{repo_id}/tree/main?recursive=true"
        headers = {"User-Agent": "colab-llm-panel/2.1"}
        token = hf_token.strip() or self.config.hf_token
        if token:
            headers["Authorization"] = f"Bearer {token}"
        r = await self.outbound_http_client().get(url, headers=headers, timeout=15.0)
        if r.status_code == 404:
            raise RuntimeError(f"仓库不存在或无访问权限：{repo_id}")
        r.raise_for_status()
        items = r.json()
        files = []
        for it in items:
            p = it.get("path", "")
            if it.get("type") == "file" and p.endswith(".gguf"):
                files.append({
                    "path": p,
                    "size_gb": round(it.get("size", 0) / (1024**3), 2),
                })
        files.sort(key=lambda x: x["path"])
        result = {"repo": repo_id, "count": len(files), "files": files}
        self._hf_cache[repo_id.lower()] = (time.time(), result)
        return result

    # ------------------------------------------------------------------
    # Auto-Reconnecting SSH Tunnels (Per-Instance, ControlMaster Multiplexed)
    # ------------------------------------------------------------------
    async def _ensure_tunnel_running(self, inst: ModelInstance) -> None:
        if inst._tunnel_task and not inst._tunnel_task.done():
            return
        inst._tunnel_task = asyncio.create_task(self._tunnel_supervisor(inst))

    async def _stop_tunnel(self, inst: ModelInstance) -> None:
        if inst._tunnel_task:
            inst._tunnel_task.cancel()
            try:
                await inst._tunnel_task
            except asyncio.CancelledError:
                pass
            inst._tunnel_task = None
        if inst._tunnel_proc and inst._tunnel_proc.returncode is None:
            inst._tunnel_proc.terminate()
            try:
                await asyncio.wait_for(inst._tunnel_proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                inst._tunnel_proc.kill()
        inst._tunnel_proc = None
        ctrl_sock = self._ssh_control_path(inst)
        if ctrl_sock is not None:
            ctrl_sock.unlink(missing_ok=True)
        inst.runtime.tunnel_connected = False
        self._sync_aggregate_state()

    async def _tunnel_supervisor(self, inst: ModelInstance) -> None:
        colab = self._colab_bin()
        acc = self.get_account(inst.config.account_id)
        key_path = self._ensure_ssh_key(acc)
        ctrl_sock = self._ssh_control_path(inst)
        attempt = 0
        while True:
            acc = self.get_account(inst.config.account_id)
            key_path = self._ensure_ssh_key(acc)
            session = inst.config.session
            # Before reconnecting after a disconnect, verify the remote GPU session still exists
            # so `colab ssh --force` never silently spawns an empty CPU-only VM!
            if attempt > 0:
                try:
                    await self._refresh_single_account(acc)
                    sess_info = next(
                        (d for d in (acc.runtime.sessions_detail or []) if d.get("name") == session),
                        None,
                    )
                    wants_gpu = (inst.config.gpu or "").strip().upper() not in ("", "CPU", "NONE")
                    if sess_info is None or (wants_gpu and not str(sess_info.get("hardware") or "").strip()):
                        reason = (
                            "downgraded to empty CPU runtime"
                            if sess_info is not None
                            else "no longer exists on Google Colab"
                        )
                        inst.runtime.tunnel_connected = False
                        inst.runtime.remote_healthy = False
                        inst.runtime.service_accepting_traffic = False
                        inst.runtime.phase = "error"
                        inst.runtime.last_error = (
                            f"Colab GPU runtime '{session}' expired ({reason}); "
                            f"release and re-deploy to allocate a fresh {inst.config.gpu}."
                        )
                        inst.runtime.updated_at = self._now_iso()
                        self._sync_aggregate_state()
                        self.emit_log(
                            f"Colab GPU runtime '{session}' for '{inst.name}' expired ({reason}); stopping SSH auto-reconnect to avoid billing an empty CPU VM.",
                            level="error",
                            instance_id=inst.id,
                        )
                        return
                except Exception:
                    pass
            attempt += 1
            local_port = inst.tunnel_port
            colab_exec = Path(colab).as_posix() if os.name == "nt" else colab
            proxy_cmd = f'"{colab_exec}" ssh --proxy-mode --force -s {session}'
            null_dev = "NUL" if os.name == "nt" else "/dev/null"
            mux_opts: list[str] = []
            if ctrl_sock is not None:
                ctrl_sock.unlink(missing_ok=True)
                mux_opts = [
                    "-o", "ControlMaster=auto",
                    "-o", f"ControlPath={ctrl_sock}",
                    "-o", "ControlPersist=no",
                ]
            ssh_cmd = [
                "ssh",
                "-N",
                "-L", f"127.0.0.1:{local_port}:127.0.0.1:{REMOTE_LLAMA_PORT}",
                "-i", str(key_path),
                "-o", f"ProxyCommand={proxy_cmd}",
                *mux_opts,
                "-o", "StrictHostKeyChecking=no",
                "-o", f"UserKnownHostsFile={null_dev}",
                "-o", "ExitOnForwardFailure=yes",
                "-o", "ServerAliveInterval=30",
                "-o", "ServerAliveCountMax=3",
                "root@colab-runtime",
            ]
            self.emit_log(
                f"Starting internal SSH tunnel 127.0.0.1:{local_port} -> Colab({session}):{REMOTE_LLAMA_PORT}",
                instance_id=inst.id,
            )
            try:
                inst._tunnel_proc = await asyncio.create_subprocess_exec(
                    *ssh_cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    env=self._account_env(acc),
                )
                inst.runtime.tunnel_connected = True
                self._sync_aggregate_state()
                assert inst._tunnel_proc.stdout is not None
                async for raw in inst._tunnel_proc.stdout:
                    line = raw.decode("utf-8", errors="replace").strip()
                    if (
                        not line
                        or "Permanently added" in line
                        or "open failed: connect failed: Connection refused" in line
                    ):
                        continue
                    self.emit_log(f"[tunnel:{inst.id}] {line}", instance_id=inst.id)
                rc = await inst._tunnel_proc.wait()
                inst.runtime.tunnel_connected = False
                self._sync_aggregate_state()
                self.emit_log(
                    f"SSH tunnel for '{inst.name}' exited (code {rc}). Reconnecting in 4s...",
                    level="warn",
                    instance_id=inst.id,
                )
                await asyncio.sleep(4)
            except asyncio.CancelledError:
                if inst._tunnel_proc and inst._tunnel_proc.returncode is None:
                    inst._tunnel_proc.terminate()
                inst.runtime.tunnel_connected = False
                self._sync_aggregate_state()
                raise
            except Exception as exc:
                inst.runtime.tunnel_connected = False
                self._sync_aggregate_state()
                self.emit_log(
                    f"SSH tunnel error ({inst.name}): {exc}. Retrying in 5s...",
                    level="error",
                    instance_id=inst.id,
                )
                await asyncio.sleep(5)

    async def _probe_tunnel_health(self, inst: ModelInstance | None = None) -> bool:
        target = inst or self._primary_instance()
        if target is None:
            return False
        try:
            r = await self.local_http_client().get(
                f"http://127.0.0.1:{target.tunnel_port}/health",
                timeout=3.0,
            )
            return r.status_code == 200 and '"ok"' in r.text
        except Exception:
            return False

    def snapshot(self) -> dict[str, Any]:
        self._sync_aggregate_state()
        primary = self._primary_instance()
        dynamic_gpus: dict[str, dict[str, Any]] = dict(GPU_PRESETS)
        gpu_keys_seen: set[str] = set(self.state.gpu_availability.keys())
        for acc in self.accounts.values():
            gpu_keys_seen.update(acc.runtime.gpu_availability.keys())
        for gpu_key in gpu_keys_seen:
            if gpu_key not in dynamic_gpus:
                dynamic_gpus[gpu_key] = {
                    "label": f"Colab {gpu_key}",
                    "vram_gb": 0,
                    "est_cu_hr": 0.0,
                    "recommended_quant": "auto",
                    "recommended_ctx": 32768,
                    "recommended_ncmoe": 0,
                    "recommended_ngram_gpu": False,
                    "note": "Colab 账号动态检测解锁的新显卡规格",
                }
        acct_data = self.list_accounts()
        return {
            "state": asdict(self.state),
            "config": asdict(primary.config) if primary else asdict(DeployConfig()),
            "default_account_id": acct_data["default_account_id"],
            "accounts": acct_data["accounts"],
            "default_instance_id": self.default_instance_id,
            "instances": [self._instance_snapshot(inst) for inst in self.instances.values()],
            "require_api_key": self.require_api_key,
            "api_keys": [asdict(k) for k in self.api_keys],
            "idle_remaining_seconds": primary.idle_remaining_seconds() if primary else None,
            "presets": {
                "gpus": dynamic_gpus,
                "quants": QUANT_OPTIONS,
                "models": MODEL_PRESETS,
                "ctx_sizes": CTX_PRESETS,
            },
            "ports": {
                "admin_port": int(os.environ.get("ADMIN_PORT_DISPLAY", os.environ.get("ADMIN_PORT", "18091"))),
                "api_port": int(os.environ.get("API_PORT_DISPLAY", os.environ.get("API_PORT", "18092"))),
            },
        }


controller = ColabServiceController()
