"""
Core headless controller for Google Colab GPU + llama.cpp (GGUF LLM) + SSH tunnel.
Shared in-memory between the isolated Admin Console ASGI app and OpenAI Gateway ASGI app.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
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

INTERNAL_TUNNEL_PORT = int(os.environ.get("INTERNAL_TUNNEL_PORT", "18089"))
REMOTE_LLAMA_PORT = int(os.environ.get("REMOTE_LLAMA_PORT", "18080"))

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
        "repo": "OS-Software/Qwen4-35B-A3B-Uncensored-Heretic-v2-GGUF",
        "label": "Qwen4-35B-A3B Heretic v2 无审查版 (双分片)",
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
    api_key: str = ""
    hf_token: str = ""
    idle_stop_minutes: int = 0  # 0 = disabled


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
    phase: str = "idle"  # idle | deploying | starting | running | paused | stopping | stopped | error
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
        self.config = self._load_config()
        self.state = RuntimeState(updated_at=self._now_iso())

        self._logs: deque[dict[str, str]] = deque(maxlen=600)
        self._subscribers: set[asyncio.Queue[dict[str, str]]] = set()
        self._op_lock = asyncio.Lock()

        self._oauth_proc: asyncio.subprocess.Process | None = None
        self._active_proc: asyncio.subprocess.Process | None = None
        self._tunnel_proc: asyncio.subprocess.Process | None = None
        self._tunnel_task: asyncio.Task[None] | None = None
        self._deploy_task: asyncio.Task[None] | None = None
        self._watchdog_task: asyncio.Task[None] | None = None

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")

    def _load_config(self) -> DeployConfig:
        if STATE_FILE.exists():
            try:
                raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
                cfg_data = raw.get("config", {})
                valid_keys = {f.name for f in DeployConfig.__dataclass_fields__.values()}
                return DeployConfig(**{k: v for k, v in cfg_data.items() if k in valid_keys})
            except Exception:
                pass
        return DeployConfig(
            session=os.environ.get("DEFAULT_SESSION", "colab-llm"),
            gpu=os.environ.get("DEFAULT_GPU", "L4"),
            api_key=os.environ.get("GATEWAY_API_KEY", ""),
        )

    def _save_config(self) -> None:
        payload = {
            "config": asdict(self.config),
            "deploy_summary": self.state.deploy_summary,
        }
        STATE_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def emit_log(self, msg: str, level: str = "info") -> None:
        entry = {"ts": self._now_iso(), "level": level, "msg": msg}
        self._logs.append(entry)
        for q in list(self._subscribers):
            try:
                q.put_nowait(entry)
            except asyncio.QueueFull:
                pass

    async def subscribe_logs(
        self, *, keepalive_interval: float | None = None
    ) -> AsyncIterator[dict[str, str] | None]:
        q: asyncio.Queue[dict[str, str]] = asyncio.Queue(maxsize=200)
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

    def get_recent_logs(self, limit: int = 200) -> list[dict[str, str]]:
        return list(self._logs)[-limit:]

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

    def mark_api_activity(self) -> None:
        self.state.total_api_requests += 1
        self.state.last_api_activity_ts = time.time()

    async def startup(self) -> None:
        self.emit_log("Control Plane initialized. Checking Colab CLI status...")
        self._watchdog_task = asyncio.create_task(self._watchdog_loop())
        try:
            await self.refresh_status()
            # If user already has the configured active Colab session running, attach tunnel automatically
            if self.state.authenticated and self.config.session in self.state.sessions:
                self.emit_log(f"Detected existing active Colab session '{self.config.session}'; attaching tunnel...")
                await self._ensure_tunnel_running()
                for _ in range(5):
                    await asyncio.sleep(2.0)
                    if await self._probe_tunnel_health():
                        self.state.phase = "running"
                        self.state.service_accepting_traffic = True
                        self.state.remote_healthy = True
                        self.state.last_api_activity_ts = time.time()
                        self.emit_log("Attached to live remote llama-server successfully!")
                        break
        except Exception as exc:
            self.emit_log(f"Initial status check note: {exc}", level="warn")

    async def shutdown(self) -> None:
        if self._watchdog_task:
            self._watchdog_task.cancel()
        await self._stop_tunnel()
        if self._oauth_proc and self._oauth_proc.returncode is None:
            self._oauth_proc.kill()

    async def _watchdog_loop(self) -> None:
        while True:
            await asyncio.sleep(15)
            try:
                if self.state.tunnel_connected:
                    self.state.remote_healthy = await self._probe_tunnel_health()
                else:
                    self.state.remote_healthy = False

                # Idle auto-stop protection
                idle_min = self.config.idle_stop_minutes
                if (
                    idle_min > 0
                    and self.state.phase in ("running", "paused")
                    and self.state.last_api_activity_ts > 0
                ):
                    idle_elapsed = (time.time() - self.state.last_api_activity_ts) / 60.0
                    if idle_elapsed >= idle_min:
                        self.emit_log(
                            f"Idle timeout reached ({idle_elapsed:.1f}m >= {idle_min}m). Auto-stopping Colab VM to save Compute Units...",
                            level="warn",
                        )
                        await self.stop_service()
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
            cur = next((d for d in details if d["name"] == self.config.session), None)
            if not cur and details:
                cur = details[0]
            self.state.active_gpu = cur["hardware"] if cur else ""
            await self.check_gpu_availability(quiet=True)
        else:
            self.state.last_error = output.strip()[-400:] if output.strip() else "Failed to query colab usage"

        if self.state.tunnel_connected:
            self.state.remote_healthy = await self._probe_tunnel_health()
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
            if not clean or clean.startswith(("Name", "─", "╭", "╰", "│ Name", "No active")):
                continue
            m = re.match(r"^\[([^\]]+)\]\s+(\S+)(.*)$", clean)
            if m:
                sess_name = m.group(1).strip()
                endpoint = m.group(2).strip()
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
                for gpu_key in GPU_PRESETS:
                    if gpu_key.upper() not in eligible_set:
                        availability[gpu_key] = {
                            "available": False,
                            "reason": "当前 Colab 订阅/账号不可用",
                        }
                    elif balance <= 0.01 and gpu_key.upper() in ("G4", "A100", "H100"):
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

        # Fallback if colab_cli python API unavailable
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
            raise RuntimeError("`colab` CLI 未在当前环境安装。请在 Docker 容器或 Linux/WSL2 环境中运行。")

        if self._oauth_proc and self._oauth_proc.returncode is None:
            self._oauth_proc.kill()
            await self._oauth_proc.wait()

        # Clear stale token first so colab reliably prompts a fresh OAuth2 URL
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
        await self._stop_tunnel()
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
        self.state.service_accepting_traffic = False
        self.state.phase = "idle"
        self.emit_log("Logged out from Google Colab CLI.")
        return self.snapshot()

    # ------------------------------------------------------------------
    # Deploy / Start / Pause / Resume / Stop Lifecycle
    # ------------------------------------------------------------------
    def update_config(self, patch: dict[str, Any]) -> DeployConfig:
        valid_keys = {f.name for f in DeployConfig.__dataclass_fields__.values()}
        for k, v in patch.items():
            if k in valid_keys:
                setattr(self.config, k, v)
        self._save_config()
        return self.config

    def _colab_log_path(self) -> Path:
        return Path.home() / ".config" / "colab-cli" / "colab.log"

    async def _tail_colab_log(
        self,
        log_path: Path,
        start_offset: int,
        stop_event: asyncio.Event,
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
                    self.emit_log(msg, level=level)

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
                self.emit_log(msg, level=level)

    async def _run_streaming(
        self,
        cmd: list[str],
        *,
        capture_summary: bool = False,
        tail_colab_log: bool | None = None,
    ) -> tuple[int, dict[str, Any]]:
        self.emit_log("$ " + " ".join(cmd))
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
            tail_task = asyncio.create_task(self._tail_colab_log(log_path, start_offset, stop_tail))

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=self._base_env(),
        )
        self._active_proc = proc
        summary: dict[str, Any] = {}
        try:
            assert proc.stdout is not None
            async for raw_line in proc.stdout:
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                if not line:
                    continue
                self.emit_log(line, level=_classify_stream_level(line))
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
            if self._active_proc is proc:
                self._active_proc = None
            if tail_task is not None:
                stop_tail.set()
                try:
                    await asyncio.wait_for(tail_task, timeout=2.0)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    tail_task.cancel()

    async def _cancel_active_deploy(self) -> None:
        """Interrupt an in-progress deploy/start (e.g., stuck GPU allocation retries) before stopping."""
        proc = self._active_proc
        if proc and proc.returncode is None:
            proc.terminate()
        task = self._deploy_task
        if task and not task.done():
            self.emit_log("Cancelling in-progress deployment task...", level="warn")
            task.cancel()
            try:
                await asyncio.wait_for(task, timeout=5.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass

    def _remote_env_args(self, action: str) -> list[str]:
        cfg = self.config
        args = [
            "--env", f"ACTION={action}",
            "--env", f"HF_REPO={cfg.hf_repo}",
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

    async def trigger_deploy(self, config_patch: dict[str, Any] | None = None, *, recreate_vm: bool = False) -> dict[str, Any]:
        if config_patch:
            self.update_config(config_patch)
        if self._deploy_task and not self._deploy_task.done():
            raise RuntimeError("已有部署/启动任务正在执行，请等待完成。")
        self._deploy_task = asyncio.create_task(self._deploy_worker(action="deploy", recreate_vm=recreate_vm))
        return {"started": True, "phase": "deploying"}

    async def trigger_start(self) -> dict[str, Any]:
        if self._deploy_task and not self._deploy_task.done():
            raise RuntimeError("已有部署/启动任务正在执行，请等待完成。")
        self._deploy_task = asyncio.create_task(self._deploy_worker(action="start", recreate_vm=False))
        return {"started": True, "phase": "starting"}

    async def _deploy_worker(self, *, action: str, recreate_vm: bool) -> None:
        async with self._op_lock:
            colab = self._colab_bin()
            cfg = self.config
            self.state.phase = "deploying" if action == "deploy" else "starting"
            self.state.last_error = ""
            self.state.updated_at = self._now_iso()
            try:
                self._ensure_ssh_key()
                sessions = await self._list_sessions()
                if recreate_vm and cfg.session in sessions:
                    self.emit_log(f"Recreating VM: stopping existing session '{cfg.session}'...")
                    await self._stop_tunnel()
                    await self._run_streaming([colab, "stop", "-s", cfg.session])
                    sessions = await self._list_sessions()

                if cfg.session not in sessions:
                    self.emit_log(f"Provisioning Colab GPU runtime: session={cfg.session}, gpu={cfg.gpu}...")
                    rc, _ = await self._run_streaming([colab, "new", "-s", cfg.session, "--gpu", cfg.gpu])
                    if rc != 0:
                        raise RuntimeError(f"colab new --gpu {cfg.gpu} failed (exit {rc})")
                else:
                    self.emit_log(f"Reusing active Colab session '{cfg.session}'")

                # If action == "start" and tunnel + remote llama-server already healthy, fast resume!
                if action == "start":
                    await self._ensure_tunnel_running()
                    await asyncio.sleep(2.0)
                    if await self._probe_tunnel_health():
                        self.state.service_accepting_traffic = True
                        self.state.remote_healthy = True
                        self.state.phase = "running"
                        self.state.last_api_activity_ts = time.time()
                        self.emit_log("Service resumed immediately (remote llama-server already healthy).")
                        await self.refresh_status()
                        return

                cmd = [
                    colab, "exec", "-s", cfg.session, "--timeout", "0",
                    *self._remote_env_args(action),
                    "-f", str(REMOTE_SCRIPT),
                ]
                rc, summary = await self._run_streaming(cmd, capture_summary=True)
                if rc != 0:
                    raise RuntimeError(f"Remote {action} script failed with exit code {rc}")

                if summary:
                    self.state.deploy_summary = summary
                    self._save_config()

                await self._ensure_tunnel_running()
                # Wait up to 20s for tunnel to pass health check
                for _ in range(10):
                    if await self._probe_tunnel_health():
                        break
                    await asyncio.sleep(2.0)

                self.state.remote_healthy = await self._probe_tunnel_health()
                self.state.service_accepting_traffic = True
                self.state.phase = "running"
                self.state.last_api_activity_ts = time.time()
                self.emit_log("Model deployment & OpenAI API Gateway are LIVE!")
                await self.refresh_status()
            except asyncio.CancelledError:
                self.state.phase = "stopped"
                self.emit_log("Deployment/start task cancelled.", level="warn")
                raise
            except Exception as exc:
                self.state.phase = "error"
                self.state.last_error = str(exc)
                self.emit_log(f"Operation failed: {exc}", level="error")
            finally:
                self.state.updated_at = self._now_iso()

    async def pause_service(self, *, stop_remote_server: bool = False) -> dict[str, Any]:
        async with self._op_lock:
            self.state.service_accepting_traffic = False
            self.state.phase = "paused"
            self.emit_log("Paused OpenAI API Gateway traffic (returning HTTP 503 to clients).")
            if stop_remote_server:
                colab = self._colab_bin()
                cfg = self.config
                self.emit_log("Stopping remote llama-server to release GPU VRAM (keeping Colab VM & cached files)...")
                rc, _ = await self._run_streaming(
                    [colab, "exec", "-s", cfg.session, "--timeout", "60", *self._remote_env_args("stop_server"), "-f", str(REMOTE_SCRIPT)]
                )
                if rc == 0:
                    self.state.remote_healthy = False
                    self.emit_log("Remote llama-server stopped; VM stays warm for ~20s fast resume.")
            self.state.updated_at = self._now_iso()
            return self.snapshot()

    async def stop_service(self) -> dict[str, Any]:
        await self._cancel_active_deploy()
        async with self._op_lock:
            self.state.phase = "stopping"
            self.state.service_accepting_traffic = False
            self.state.remote_healthy = False
            await self._stop_tunnel()

            colab = self._colab_bin()
            cfg = self.config
            if shutil.which(colab) or Path(colab).exists():
                self.emit_log(f"Terminating Colab VM session '{cfg.session}' to stop Compute Units billing...")
                await self._run_streaming([colab, "stop", "-s", cfg.session])

            self.state.phase = "stopped"
            self.state.deploy_summary = {}
            self.state.updated_at = self._now_iso()
            self.emit_log("Colab VM released. Billing rate is now 0.00 CU/hr.")
            try:
                await self.refresh_status()
            except Exception:
                pass
            return self.snapshot()

    async def stop_all_sessions(self) -> dict[str, Any]:
        """Emergency kill-switch: stop ALL active Colab assignments (`colab stop --all`)."""
        await self._cancel_active_deploy()
        async with self._op_lock:
            self.state.phase = "stopping"
            self.state.service_accepting_traffic = False
            self.state.remote_healthy = False
            await self._stop_tunnel()
            colab = self._colab_bin()
            if shutil.which(colab) or Path(colab).exists():
                self.emit_log("Emergency stop: terminating ALL active Colab sessions (`colab stop --all`)...", level="warn")
                await self._run_streaming([colab, "stop", "--all"])
            self.state.phase = "stopped"
            self.state.deploy_summary = {}
            self.state.active_gpu = ""
            self.state.sessions = []
            self.state.sessions_detail = []
            self.state.updated_at = self._now_iso()
            self.emit_log("All Colab sessions terminated. Billing rate is now 0.00 CU/hr.")
            try:
                await self.refresh_status()
            except Exception:
                pass
            return self.snapshot()

    async def reconnect_tunnel(self) -> dict[str, Any]:
        """Restart the WebSocket-SSH port forward without restarting remote llama-server."""
        self.emit_log("Reconnecting internal SSH tunnel on demand...")
        await self._stop_tunnel()
        await self._ensure_tunnel_running()
        for _ in range(6):
            await asyncio.sleep(1.5)
            if await self._probe_tunnel_health():
                self.state.remote_healthy = True
                if self.state.phase in ("idle", "error"):
                    self.state.phase = "running"
                    self.state.service_accepting_traffic = True
                self.emit_log("SSH tunnel reconnected and upstream /health is OK.")
                break
        self.state.updated_at = self._now_iso()
        return self.snapshot()

    async def fetch_remote_telemetry(self) -> dict[str, Any]:
        """Fetch live nvidia-smi, disk space, cached models, and tail of llama-server.log via colab ssh."""
        colab = self._colab_bin()
        session = self.config.session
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
            "session": session,
            "gpu": gpu_info,
            "disk": disk_line,
            "cached_models": [ln for ln in models_raw.splitlines() if ln.strip()],
            "llama_log_tail": log_tail,
            "fetched_at": self._now_iso(),
        }

    async def inspect_hf_repo(self, repo_id: str) -> dict[str, Any]:
        """List available .gguf files and exact sizes in any Hugging Face repository."""
        repo_id = repo_id.strip()
        if not repo_id or "/" not in repo_id:
            raise ValueError("请输入有效的 Hugging Face 仓库名，格式为 owner/repo")
        url = f"https://huggingface.co/api/models/{repo_id}/tree/main?recursive=true"
        headers = {"User-Agent": "colab-llm-panel/2.0"}
        if self.config.hf_token:
            headers["Authorization"] = f"Bearer {self.config.hf_token}"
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
    # Auto-Reconnecting SSH Tunnel
    # ------------------------------------------------------------------
    async def _ensure_tunnel_running(self) -> None:
        if self._tunnel_task and not self._tunnel_task.done():
            return
        self._tunnel_task = asyncio.create_task(self._tunnel_supervisor())

    async def _stop_tunnel(self) -> None:
        if self._tunnel_task:
            self._tunnel_task.cancel()
            try:
                await self._tunnel_task
            except asyncio.CancelledError:
                pass
            self._tunnel_task = None
        if self._tunnel_proc and self._tunnel_proc.returncode is None:
            self._tunnel_proc.terminate()
            try:
                await asyncio.wait_for(self._tunnel_proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                self._tunnel_proc.kill()
        self._tunnel_proc = None
        self.state.tunnel_connected = False

    async def _tunnel_supervisor(self) -> None:
        colab = self._colab_bin()
        key_path = self._ensure_ssh_key()
        while True:
            session = self.config.session
            proxy_cmd = f"{colab} ssh --proxy-mode --force -s {session}"
            ssh_cmd = [
                "ssh",
                "-N",
                "-L", f"127.0.0.1:{INTERNAL_TUNNEL_PORT}:127.0.0.1:{REMOTE_LLAMA_PORT}",
                "-i", str(key_path),
                "-o", f"ProxyCommand={proxy_cmd}",
                "-o", "StrictHostKeyChecking=no",
                "-o", "UserKnownHostsFile=/dev/null",
                "-o", "ExitOnForwardFailure=yes",
                "-o", "ServerAliveInterval=30",
                "-o", "ServerAliveCountMax=3",
                "root@colab-runtime",
            ]
            self.emit_log(f"Starting internal SSH tunnel 127.0.0.1:{INTERNAL_TUNNEL_PORT} -> Colab({session}):{REMOTE_LLAMA_PORT}")
            try:
                self._tunnel_proc = await asyncio.create_subprocess_exec(
                    *ssh_cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    env=self._base_env(),
                )
                self.state.tunnel_connected = True
                assert self._tunnel_proc.stdout is not None
                async for raw in self._tunnel_proc.stdout:
                    line = raw.decode("utf-8", errors="replace").strip()
                    if line and "Permanently added" not in line:
                        self.emit_log(f"[tunnel] {line}")
                rc = await self._tunnel_proc.wait()
                self.state.tunnel_connected = False
                self.emit_log(f"SSH tunnel exited (code {rc}). Reconnecting in 4s...", level="warn")
                await asyncio.sleep(4)
            except asyncio.CancelledError:
                if self._tunnel_proc and self._tunnel_proc.returncode is None:
                    self._tunnel_proc.terminate()
                self.state.tunnel_connected = False
                raise
            except Exception as exc:
                self.state.tunnel_connected = False
                self.emit_log(f"SSH tunnel error: {exc}. Retrying in 5s...", level="error")
                await asyncio.sleep(5)

    async def _probe_tunnel_health(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                r = await client.get(f"http://127.0.0.1:{INTERNAL_TUNNEL_PORT}/health")
                return r.status_code == 200 and '"ok"' in r.text
        except Exception:
            return False

    def snapshot(self) -> dict[str, Any]:
        idle_remaining: int | None = None
        if (
            self.config.idle_stop_minutes > 0
            and self.state.phase in ("running", "paused")
            and self.state.last_api_activity_ts > 0
        ):
            elapsed = time.time() - self.state.last_api_activity_ts
            idle_remaining = max(0, int(self.config.idle_stop_minutes * 60 - elapsed))

        return {
            "state": asdict(self.state),
            "config": asdict(self.config),
            "idle_remaining_seconds": idle_remaining,
            "presets": {
                "gpus": GPU_PRESETS,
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
