"""
Core headless controller for multi-model Google Colab GPU + llama.cpp (GGUF LLM) + SSH tunnels
and multi-API-key OpenAI Gateway authentication.
Shared in-memory between the isolated Admin Console ASGI app and OpenAI Gateway ASGI app.
"""

from __future__ import annotations

import asyncio
import gzip
import hmac
import json
import os
import re
import secrets
import shutil
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REMOTE_SCRIPT = PROJECT_ROOT / "remote" / "deploy_model.py"
DATA_DIR = Path(os.environ.get("DATA_DIR", str(PROJECT_ROOT / "data")))
STATE_FILE = DATA_DIR / "panel_state.json"
BIN_CACHE_DIR = DATA_DIR / "bin_cache"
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
    _tunnel_proc: asyncio.subprocess.Process | None = field(default=None, repr=False, compare=False)
    _tunnel_task: asyncio.Task[None] | None = field(default=None, repr=False, compare=False)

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

    def to_snapshot_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "model_alias": self.model_alias,
            "tunnel_port": self.tunnel_port,
            "created_at": self.created_at,
            "config": asdict(self.config),
            "runtime": asdict(self.runtime),
            "idle_remaining_seconds": self.idle_remaining_seconds(),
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
    sessions_detail: list[dict[str, str]] = field(default_factory=list)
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

        self.instances: dict[str, ModelInstance] = {}
        self.default_instance_id: str = ""
        self.api_keys: list[ApiKeyRecord] = []
        self.require_api_key: bool = False

        self._logs: deque[dict[str, str]] = deque(maxlen=1000)
        self._subscribers: set[asyncio.Queue[dict[str, str]]] = set()

        self._oauth_proc: asyncio.subprocess.Process | None = None
        self._watchdog_task: asyncio.Task[None] | None = None
        self._usage_dirty_count: int = 0

        self._load_state()
        self._sync_aggregate_state()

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

    def _load_state(self) -> None:
        valid_cfg_keys = {f.name for f in DeployConfig.__dataclass_fields__.values()}
        valid_key_fields = {f.name for f in ApiKeyRecord.__dataclass_fields__.values()}
        raw: dict[str, Any] = {}
        if STATE_FILE.exists():
            try:
                raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            except Exception:
                raw = {}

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
                    session=os.environ.get("DEFAULT_SESSION", "colab-llm"),
                    gpu=os.environ.get("DEFAULT_GPU", "L4"),
                    api_key=os.environ.get("GATEWAY_API_KEY", ""),
                )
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

        if migrated or not STATE_FILE.exists():
            self._save_state()

    def _save_state(self) -> None:
        primary = self._primary_instance()
        payload = {
            "version": 2,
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

    def _sync_aggregate_state(self) -> None:
        """Keep top-level RuntimeState coherent across multiple running model instances."""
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

        self._save_state()
        self.emit_log(f"Updated API key '{record.name}' ({record.id}, enabled={record.enabled}).")
        return record

    def delete_api_key(self, key_id: str) -> None:
        idx = next((i for i, k in enumerate(self.api_keys) if k.id == key_id), None)
        if idx is None:
            raise KeyError(f"API Key 不存在: {key_id}")
        removed = self.api_keys.pop(idx)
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
            for rec in self.api_keys:
                if hmac.compare_digest(rec.key, cleaned):
                    matched = rec
                    break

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
    def _ensure_unique_session(self, desired: str, *, exclude_id: str = "") -> str:
        base = _slugify_id(desired, fallback="colab-llm")
        used = {
            inst.config.session.lower()
            for inst in self.instances.values()
            if inst.id != exclude_id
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

        raw_session = str(cfg.session or "").strip()
        if not raw_session or any(i.config.session.lower() == raw_session.lower() for i in self.instances.values()):
            base_sess = raw_session or f"colab-{_derive_model_alias(cfg.hf_repo, 'llm')[:20]}"
            cfg.session = self._ensure_unique_session(base_sess)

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
            f"Created model instance '{inst.name}' (id={inst.id}, model={inst.model_alias}, session={inst.config.session}, GPU={inst.config.gpu}, tunnel=127.0.0.1:{inst.tunnel_port}).",
            instance_id=inst.id,
        )
        return inst

    def update_instance(self, instance_id: str, patch: dict[str, Any]) -> ModelInstance:
        inst = self.get_instance(instance_id)
        cfg_patch = patch.get("config") if isinstance(patch.get("config"), dict) else patch
        valid_cfg_keys = {f.name for f in DeployConfig.__dataclass_fields__.values()}

        if "session" in cfg_patch and cfg_patch["session"] is not None:
            new_sess = _slugify_id(str(cfg_patch["session"]), fallback=inst.config.session)
            if any(
                other.id != inst.id and other.config.session.lower() == new_sess.lower()
                for other in self.instances.values()
            ):
                raise ValueError(f"Colab 会话名 '{new_sess}' 已被其他模型实例占用，请更换会话名。")
            inst.config.session = new_sess

        for k, v in cfg_patch.items():
            if k in valid_cfg_keys and k not in ("session", "api_key") and v is not None:
                setattr(inst.config, k, v)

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
        await self._cancel_active_deploy(inst)
        async with inst._op_lock:
            await self._stop_tunnel(inst)
            colab = self._colab_bin()
            if inst.config.session in self.state.sessions and (shutil.which(colab) or Path(colab).exists()):
                self.emit_log(
                    f"Stopping Colab VM '{inst.config.session}' before removing instance '{inst.name}'...",
                    level="warn",
                    instance_id=inst.id,
                )
                await self._run_streaming([colab, "stop", "-s", inst.config.session], instance_id=inst.id, inst=inst)
            self.instances.pop(inst.id, None)
            if self.default_instance_id == inst.id:
                self.default_instance_id = next(iter(self.instances), "")
            self._save_state()
            self._sync_aggregate_state()
            self.emit_log(f"Deleted model instance '{inst.name}' ({inst.id}).", level="warn", instance_id=inst.id)
        try:
            await self.refresh_status()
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
        found = shutil.which("colab")
        if found:
            return found
        fallback = Path.home() / ".local" / "bin" / "colab"
        if fallback.exists():
            return str(fallback)
        return "colab"

    def _base_env(self) -> dict[str, str]:
        env = os.environ.copy()
        local_bin = str(Path.home() / ".local" / "bin")
        env["PATH"] = f"{local_bin}{os.pathsep}{env.get('PATH', '')}"
        env["PYTHONUNBUFFERED"] = "1"
        env.setdefault("PYTHON_KEYRING_BACKEND", "keyrings.alt.file.PlaintextKeyring")
        return env

    def _ensure_ssh_key(self) -> Path:
        ssh_dir = Path.home() / ".ssh"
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
                    [ssh_keygen, "-t", "ed25519", "-N", "", "-f", str(key_path), "-C", "colab-llm-panel"],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self.emit_log(f"Generated SSH keypair: {key_path}")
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
        self.emit_log(f"Control Plane initialized ({len(self.instances)} model instance(s)). Checking Colab CLI status...")
        self._watchdog_task = asyncio.create_task(self._watchdog_loop())
        try:
            await self.refresh_status()
            if self.state.authenticated and self.state.sessions:
                attach_tasks = [
                    self._try_attach_existing(inst)
                    for inst in self.instances.values()
                    if inst.config.session in self.state.sessions
                ]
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
        if self._oauth_proc and self._oauth_proc.returncode is None:
            self._oauth_proc.kill()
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
                            await self.stop_service(instance_id=inst.id)
                self._sync_aggregate_state()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.emit_log(f"Watchdog warning: {exc}", level="warn")

    # ------------------------------------------------------------------
    # Colab Authentication & Account Telemetry
    # ------------------------------------------------------------------
    async def refresh_status(self) -> dict[str, Any]:
        colab = self._colab_bin()
        if not shutil.which(colab) and not Path(colab).exists():
            self.state.authenticated = False
            self.state.last_error = "colab CLI not found in container/environment (running in preview/local-mock mode on Windows host)."
            self.state.updated_at = self._now_iso()
            self._sync_aggregate_state()
            return self.snapshot()

        proc = await asyncio.create_subprocess_exec(
            colab,
            "usage",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=self._base_env(),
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
            self.state.authenticated = False
            self.state.cu_balance = None
            self.state.cu_rate = None
            self.state.active_assignments = 0
            self.state.sessions = []
            self.state.sessions_detail = []
            self.state.active_gpu = ""
            self.state.gpu_availability = {
                k: {"available": False, "reason": "请先登录 Google Colab"}
                for k in GPU_PRESETS
            }
            self.state.gpu_checked_at = self._now_iso()
            self.state.updated_at = self._now_iso()
            for inst in self.instances.values():
                inst.runtime.active_gpu = ""
            self._sync_aggregate_state()
            return self.snapshot()

        m_bal = re.search(r"Current balance:\s*([0-9.]+)", output)
        m_rate = re.search(r"Usage rate:\s*([0-9.]+)/hr", output)
        m_act = re.search(r"Active assignments:\s*(\d+)", output)

        if m_bal:
            self.state.authenticated = True
            self.state.cu_balance = float(m_bal.group(1))
            self.state.cu_rate = float(m_rate.group(1)) if m_rate else 0.0
            self.state.active_assignments = int(m_act.group(1)) if m_act else 0
            self.state.last_error = ""
            details = await self._list_sessions_detail()
            self.state.sessions_detail = details
            self.state.sessions = [d["name"] for d in details if d["name"] != "?"]

            by_session = {d["name"]: d for d in details}
            for inst in self.instances.values():
                sess_info = by_session.get(inst.config.session)
                inst.runtime.active_gpu = sess_info["hardware"] if sess_info else ""
                if inst.runtime.tunnel_connected:
                    inst.runtime.remote_healthy = await self._probe_tunnel_health(inst)

            await self.check_gpu_availability(quiet=True)
        else:
            self.state.last_error = output.strip()[-400:] if output.strip() else "Failed to query colab usage"

        self._sync_aggregate_state()
        self.state.updated_at = self._now_iso()
        return self.snapshot()

    async def _list_sessions_detail(self) -> list[dict[str, str]]:
        colab = self._colab_bin()
        proc = await asyncio.create_subprocess_exec(
            colab,
            "sessions",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=self._base_env(),
        )
        out_bytes, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
        text = out_bytes.decode("utf-8", errors="replace")
        items: list[dict[str, str]] = []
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
                items.append({
                    "name": sess_name,
                    "endpoint": endpoint,
                    "hardware": hw_m.group(1).strip() if hw_m else "",
                    "shape": shape_m.group(1).strip() if shape_m else "",
                    "variant": var_m.group(1).strip() if var_m else "",
                })
                continue
            parts = [p.strip() for p in re.split(r"[│|\t]+|\s{2,}", clean) if p.strip()]
            if parts and re.match(r"^[A-Za-z0-9_.-]+$", parts[0]) and parts[0].lower() not in ("session", "name", "active"):
                items.append({"name": parts[0], "endpoint": "", "hardware": "", "shape": "", "variant": ""})
        return items

    async def _list_sessions(self) -> list[str]:
        details = await self._list_sessions_detail()
        return [d["name"] for d in details if d["name"] != "?"]

    async def check_gpu_availability(self, *, quiet: bool = False) -> dict[str, Any]:
        """Query Google Colab ccu-info via official colab_cli client to detect eligible GPUs (zero cost)."""
        def _query() -> dict[str, Any]:
            from urllib.parse import urljoin
            from colab_cli.common import state as colab_state
            from colab_cli.client import TUN_ENDPOINT

            url = urljoin(colab_state.client.colab_domain, f"{TUN_ENDPOINT}/ccu-info")
            raw = colab_state.client._issue_request(url, schema=dict) or {}
            return raw

        availability: dict[str, dict[str, Any]] = {}
        try:
            raw = await asyncio.to_thread(_query)
            eligible_raw = raw.get("eligibleGpus")
            balance = float(raw.get("currentBalance", self.state.cu_balance or 0.0))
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
                self.state.gpu_availability = availability
                self.state.gpu_checked_at = self._now_iso()
                if not quiet:
                    ok_list = [k for k, v in availability.items() if v["available"]]
                    self.emit_log(f"GPU availability detected (zero-cost): eligible={ok_list}")
                return self.snapshot()
        except Exception as exc:
            if not quiet:
                self.emit_log(f"GPU eligibility check warning: {exc}", level="warn")

        for gpu_key in GPU_PRESETS:
            availability[gpu_key] = {
                "available": self.state.authenticated,
                "reason": "未能拉取配额接口" if self.state.authenticated else "请先登录 Google Colab",
            }
        self.state.gpu_availability = availability
        self.state.gpu_checked_at = self._now_iso()
        return self.snapshot()

    async def start_oauth_login(self) -> dict[str, Any]:
        colab = self._colab_bin()
        if not shutil.which(colab) and not Path(colab).exists():
            raise RuntimeError("未检测到 google-colab-cli，请在 Docker 容器或已安装 colab CLI 的 Linux/WSL 环境中运行。")

        if self._oauth_proc and self._oauth_proc.returncode is None:
            self._oauth_proc.kill()
            await self._oauth_proc.wait()

        logout_p = await asyncio.create_subprocess_exec(
            colab, "logout", stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, env=self._base_env()
        )
        await logout_p.wait()

        self.emit_log("Initiating Colab OAuth2 authorization flow...")
        self._oauth_proc = await asyncio.create_subprocess_exec(
            colab,
            "usage",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=self._base_env(),
        )

        buf = ""
        url = ""
        deadline = time.time() + 20
        assert self._oauth_proc.stdout is not None
        while time.time() < deadline:
            try:
                chunk = await asyncio.wait_for(self._oauth_proc.stdout.read(512), timeout=2.0)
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
            if self._oauth_proc.returncode is None:
                self._oauth_proc.kill()
            raise RuntimeError(f"未能获取 Google OAuth2 授权链接，输出：{buf[-500:]}")

        self.state.oauth_pending = True
        self.state.oauth_url = url
        self.state.authenticated = False
        self.state.updated_at = self._now_iso()
        self.emit_log("OAuth2 authorization URL generated. Waiting for user code submission.")
        return {"oauth_url": url}

    async def submit_oauth_code(self, code: str) -> dict[str, Any]:
        code = code.strip()
        if not code:
            raise ValueError("Authorization code 不能为空")
        if not self._oauth_proc or self._oauth_proc.returncode is not None:
            raise RuntimeError("当前没有等待中的 OAuth2 授权流程，请先点击「获取登录链接」。")

        assert self._oauth_proc.stdin is not None
        assert self._oauth_proc.stdout is not None
        self.emit_log("Submitting OAuth2 authorization code to colab-cli...")
        self._oauth_proc.stdin.write((code + "\n").encode("utf-8"))
        await self._oauth_proc.stdin.drain()
        self._oauth_proc.stdin.close()

        out_bytes = await asyncio.wait_for(self._oauth_proc.stdout.read(), timeout=30)
        rc = await self._oauth_proc.wait()
        out_text = out_bytes.decode("utf-8", errors="replace").strip()

        self.state.oauth_pending = False
        self.state.oauth_url = ""
        if rc != 0:
            self.state.last_error = out_text[-400:] or f"OAuth2 failed with exit code {rc}"
            self.emit_log(f"OAuth2 login failed: {self.state.last_error}", level="error")
            raise RuntimeError(self.state.last_error)

        self.emit_log("Colab OAuth2 login succeeded!")
        self._ensure_ssh_key()
        return await self.refresh_status()

    async def logout(self) -> dict[str, Any]:
        for inst in list(self.instances.values()):
            await self._stop_tunnel(inst)
            inst.runtime.service_accepting_traffic = False
            inst.runtime.remote_healthy = False
            inst.runtime.active_gpu = ""
            if inst.runtime.phase in ("running", "paused"):
                inst.runtime.phase = "idle"
        colab = self._colab_bin()
        if shutil.which(colab) or Path(colab).exists():
            proc = await asyncio.create_subprocess_exec(
                colab, "logout", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=self._base_env()
            )
            await proc.communicate()
        self.state.authenticated = False
        self.state.oauth_pending = False
        self.state.oauth_url = ""
        self.state.cu_balance = None
        self.state.cu_rate = None
        self.state.active_assignments = 0
        self.state.sessions = []
        self.state.sessions_detail = []
        self._sync_aggregate_state()
        self.emit_log("Logged out from Google Colab CLI.")
        return self.snapshot()

    # ------------------------------------------------------------------
    # Deploy / Start / Pause / Resume / Stop Lifecycle (Per-Instance)
    # ------------------------------------------------------------------
    def update_config(self, patch: dict[str, Any], instance_id: str | None = None) -> DeployConfig:
        inst = self.get_instance(instance_id)
        self.update_instance(inst.id, patch)
        return inst.config

    def _colab_log_path(self) -> Path:
        return Path.home() / ".config" / "colab-cli" / "colab.log"

    async def _tail_colab_log(
        self,
        log_path: Path,
        start_offset: int,
        stop_event: asyncio.Event,
        instance_id: str = "",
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
                self.emit_log(msg, level=level, instance_id=instance_id)

    async def _run_streaming(
        self,
        cmd: list[str],
        *,
        capture_summary: bool = False,
        tail_colab_log: bool | None = None,
        instance_id: str = "",
        inst: ModelInstance | None = None,
    ) -> tuple[int, dict[str, Any]]:
        self.emit_log("$ " + " ".join(cmd), instance_id=instance_id)
        if tail_colab_log is None:
            tail_colab_log = bool(cmd) and Path(cmd[0]).name == "colab"

        stop_tail = asyncio.Event()
        tail_task: asyncio.Task[None] | None = None
        if tail_colab_log:
            log_path = self._colab_log_path()
            try:
                start_offset = log_path.stat().st_size if log_path.exists() else 0
            except OSError:
                start_offset = 0
            tail_task = asyncio.create_task(
                self._tail_colab_log(log_path, start_offset, stop_tail, instance_id=instance_id)
            )

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=self._base_env(),
        )
        if inst is not None:
            inst._active_proc = proc
        summary: dict[str, Any] = {}
        try:
            assert proc.stdout is not None
            async for raw_line in proc.stdout:
                line = _ANSI_ESCAPE_RE.sub("", raw_line.decode("utf-8", errors="replace")).rstrip("\r\n")
                if not line:
                    continue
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
            if inst is not None and inst._active_proc is proc:
                inst._active_proc = None
            if tail_task is not None:
                stop_tail.set()
                try:
                    await asyncio.wait_for(tail_task, timeout=2.0)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    tail_task.cancel()

    async def _cancel_active_deploy(self, inst: ModelInstance) -> None:
        """Interrupt an in-progress deploy/start for an instance before stopping."""
        proc = inst._active_proc
        if proc and proc.returncode is None:
            proc.terminate()
        task = inst._deploy_task
        if task and not task.done():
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
        if inst._deploy_task and not inst._deploy_task.done():
            raise RuntimeError(f"模型实例「{inst.name}」已有部署/启动任务正在执行，请等待完成。")
        inst._deploy_task = asyncio.create_task(
            self._deploy_worker(inst, action="start", recreate_vm=False)
        )
        return {"started": True, "phase": "starting", "instance_id": inst.id}

    async def _deploy_worker(self, inst: ModelInstance, *, action: str, recreate_vm: bool) -> None:
        async with inst._op_lock:
            colab = self._colab_bin()
            cfg = inst.config
            inst.runtime.phase = "deploying" if action == "deploy" else "starting"
            inst.runtime.last_error = ""
            inst.runtime.updated_at = self._now_iso()
            self._sync_aggregate_state()
            try:
                self._ensure_ssh_key()
                sessions = await self._list_sessions()
                if recreate_vm and cfg.session in sessions:
                    self.emit_log(
                        f"Recreating VM for '{inst.name}': stopping existing session '{cfg.session}'...",
                        instance_id=inst.id,
                    )
                    await self._stop_tunnel(inst)
                    await self._run_streaming(
                        [colab, "stop", "-s", cfg.session], instance_id=inst.id, inst=inst
                    )
                    sessions = await self._list_sessions()

                if cfg.session not in sessions:
                    self.emit_log(
                        f"Provisioning Colab GPU runtime for '{inst.name}': session={cfg.session}, gpu={cfg.gpu}...",
                        instance_id=inst.id,
                    )
                    rc, _ = await self._run_streaming(
                        [colab, "new", "-s", cfg.session, "--gpu", cfg.gpu],
                        instance_id=inst.id,
                        inst=inst,
                    )
                    if rc != 0:
                        raise RuntimeError(f"colab new --gpu {cfg.gpu} failed (exit {rc})")
                else:
                    self.emit_log(
                        f"Reusing active Colab session '{cfg.session}' for '{inst.name}'",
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
                        await self.refresh_status()
                        return

                # Never run `colab ssh --force` concurrently with `colab exec` on the same Jupyter kernel
                await self._stop_tunnel(inst)

                if action == "deploy":
                    await self._maybe_upload_cached_llama(inst)

                cmd = [
                    colab, "exec", "-s", cfg.session, "--timeout", "0",
                    *self._remote_env_args(cfg, action, model_alias=inst.model_alias),
                    "-f", str(REMOTE_SCRIPT),
                ]
                rc, summary = await self._run_streaming(
                    cmd, capture_summary=True, instance_id=inst.id, inst=inst
                )
                if rc != 0:
                    raise RuntimeError(f"Remote {action} script failed with exit code {rc}")

                if action == "deploy":
                    await self._maybe_cache_compiled_llama(inst)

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
                await self.refresh_status()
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

    async def _maybe_upload_cached_llama(self, inst: ModelInstance) -> None:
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
            )
            if rc != 0:
                self.emit_log(
                    f"Prebuilt binary upload exited with code {rc}; will compile on Colab instead.",
                    level="warn",
                    instance_id=inst.id,
                )
        except Exception as exc:
            self.emit_log(f"Prebuilt binary upload skipped: {exc}", level="warn", instance_id=inst.id)

    async def _maybe_cache_compiled_llama(self, inst: ModelInstance) -> None:
        gpu = (inst.runtime.active_gpu or inst.config.gpu or "L4").upper()
        cache_file = self._bin_cache_path(gpu)
        if cache_file.exists() and cache_file.stat().st_size > 1_000_000:
            return
        colab = self._colab_bin()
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
                env=self._base_env(),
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

    async def stop_service(self, instance_id: str | None = None) -> dict[str, Any]:
        inst = self.get_instance(instance_id)
        await self._cancel_active_deploy(inst)
        async with inst._op_lock:
            inst.runtime.phase = "stopping"
            inst.runtime.service_accepting_traffic = False
            inst.runtime.remote_healthy = False
            self._sync_aggregate_state()
            await self._stop_tunnel(inst)

            colab = self._colab_bin()
            if shutil.which(colab) or Path(colab).exists():
                self.emit_log(
                    f"Terminating Colab VM session '{inst.config.session}' for '{inst.name}'...",
                    instance_id=inst.id,
                )
                await self._run_streaming(
                    [colab, "stop", "-s", inst.config.session], instance_id=inst.id, inst=inst
                )

            inst.runtime.phase = "stopped"
            inst.runtime.active_gpu = ""
            inst.runtime.deploy_summary = {}
            inst.runtime.updated_at = self._now_iso()
            self._save_state()
            self._sync_aggregate_state()
            self.emit_log(f"Colab VM released for '{inst.name}'.", instance_id=inst.id)
            try:
                await self.refresh_status()
            except Exception:
                pass
            return self.snapshot()

    async def stop_all_sessions(self) -> dict[str, Any]:
        """Emergency kill-switch: stop ALL active Colab assignments (`colab stop --all`)."""
        for inst in list(self.instances.values()):
            await self._cancel_active_deploy(inst)
            await self._stop_tunnel(inst)
            inst.runtime.phase = "stopping"
            inst.runtime.service_accepting_traffic = False
            inst.runtime.remote_healthy = False
        self._sync_aggregate_state()

        colab = self._colab_bin()
        if shutil.which(colab) or Path(colab).exists():
            self.emit_log("Emergency stop: terminating ALL active Colab sessions (`colab stop --all`)...", level="warn")
            await self._run_streaming([colab, "stop", "--all"])

        for inst in list(self.instances.values()):
            inst.runtime.phase = "stopped"
            inst.runtime.deploy_summary = {}
            inst.runtime.active_gpu = ""
            inst.runtime.updated_at = self._now_iso()

        self.state.sessions = []
        self.state.sessions_detail = []
        self._save_state()
        self._sync_aggregate_state()
        self.emit_log("All Colab sessions terminated. Billing rate is now 0.00 CU/hr.")
        try:
            await self.refresh_status()
        except Exception:
            pass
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

    async def fetch_remote_telemetry(self, instance_id: str | None = None) -> dict[str, Any]:
        """Fetch live nvidia-smi, disk space, cached models, and tail of llama-server.log via colab ssh."""
        inst = self.get_instance(instance_id)
        colab = self._colab_bin()
        session = inst.config.session
        script = (
            "nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu "
            "--format=csv,noheader,nounits 2>/dev/null || echo 'NO_GPU'; "
            "echo '---DISK---'; df -h /content | tail -n 1; "
            "echo '---MODELS---'; ls -lh /content/models/gguf/*.gguf /content/models/*/*.gguf 2>/dev/null || true; "
            "echo '---LOG---'; tail -n 80 /content/llama-server.log 2>/dev/null || echo 'No llama-server.log'"
        )
        proc = await asyncio.create_subprocess_exec(
            colab, "ssh", "-s", session, "--", "bash", "-lc", script,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=self._base_env(),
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
        """List available .gguf files and exact sizes in any Hugging Face repository."""
        repo_id = repo_id.strip()
        if not repo_id or "/" not in repo_id:
            raise ValueError("请输入有效的 Hugging Face 仓库名，格式为 owner/repo")
        url = f"https://huggingface.co/api/models/{repo_id}/tree/main?recursive=true"
        headers = {"User-Agent": "colab-llm-panel/2.1"}
        token = hf_token.strip() or self.config.hf_token
        if token:
            headers["Authorization"] = f"Bearer {token}"
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            r = await client.get(url, headers=headers)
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
        return {"repo": repo_id, "count": len(files), "files": files}

    # ------------------------------------------------------------------
    # Auto-Reconnecting SSH Tunnels (Per-Instance)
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
        inst.runtime.tunnel_connected = False
        self._sync_aggregate_state()

    async def _tunnel_supervisor(self, inst: ModelInstance) -> None:
        colab = self._colab_bin()
        key_path = self._ensure_ssh_key()
        while True:
            session = inst.config.session
            local_port = inst.tunnel_port
            proxy_cmd = f"{colab} ssh --proxy-mode --force -s {session}"
            ssh_cmd = [
                "ssh",
                "-N",
                "-L", f"127.0.0.1:{local_port}:127.0.0.1:{REMOTE_LLAMA_PORT}",
                "-i", str(key_path),
                "-o", f"ProxyCommand={proxy_cmd}",
                "-o", "StrictHostKeyChecking=no",
                "-o", "UserKnownHostsFile=/dev/null",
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
                    env=self._base_env(),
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
            async with httpx.AsyncClient(timeout=3.0) as client:
                r = await client.get(f"http://127.0.0.1:{target.tunnel_port}/health")
                return r.status_code == 200 and '"ok"' in r.text
        except Exception:
            return False

    def snapshot(self) -> dict[str, Any]:
        self._sync_aggregate_state()
        primary = self._primary_instance()
        dynamic_gpus: dict[str, dict[str, Any]] = dict(GPU_PRESETS)
        for gpu_key in self.state.gpu_availability:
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
        return {
            "state": asdict(self.state),
            "config": asdict(primary.config) if primary else asdict(DeployConfig()),
            "default_instance_id": self.default_instance_id,
            "instances": [inst.to_snapshot_dict() for inst in self.instances.values()],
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
