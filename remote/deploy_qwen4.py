#!/usr/bin/env python3
"""
Headless Colab GPU deployer & lifecycle helper for Qwen4-35B-A3B quantized uncensored GGUF via llama.cpp.
Executed remotely on a Colab VM via:
    colab exec -s <session> --timeout 0 --env KEY=VAL -f remote/deploy_qwen4.py

Supported ACTION values:
  - deploy      : Build/reuse llama-server, download/reuse GGUF, launch server, healthcheck & smoke test
  - start       : Fast-start llama-server using existing binary & downloaded model (no build/download)
  - stop_server : Stop llama-server process to free VRAM while keeping Colab VM & cached files alive
  - status      : Print JSON status of GPU, VRAM, disk, and llama-server health
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ACTION = os.environ.get("ACTION", "deploy").strip().lower()
HF_REPO = os.environ.get(
    "HF_REPO", "OS-Software/Qwen4-35B-A3B-Uncensored-Heretic-v2-GGUF"
)
QUANT = os.environ.get("QUANT", "auto").strip()
CTX_SIZE = os.environ.get("CTX_SIZE", "auto").strip()
N_CPU_MOE = os.environ.get("N_CPU_MOE", "auto").strip()
NGRAM_ON_GPU = os.environ.get("NGRAM_ON_GPU", "auto").strip().lower()  # auto | 1 | 0
THINKING = os.environ.get("THINKING", "off").strip().lower()  # on | off
ENABLE_VISION = os.environ.get("ENABLE_VISION", "0").strip() in ("1", "true", "yes")
ENABLE_MTP = os.environ.get("ENABLE_MTP", "1").strip() in ("1", "true", "yes")
PORT = int(os.environ.get("PORT", "18080"))
API_KEY = os.environ.get("API_KEY", "").strip()
MODEL_DIR = Path(os.environ.get("MODEL_DIR", "/content/models/qwen4"))
LLAMA_DIR = Path(os.environ.get("LLAMA_DIR", "/content/llama.cpp"))
LOG_FILE = Path("/content/llama-server.log")
PID_FILE = Path("/content/llama-server.pid")
HF_TOKEN = os.environ.get("HF_TOKEN", "").strip() or None

OS_SOFTWARE_QUANTS = {
    "GSQ-RCO-IQ2_S": (
        "Qwen4-35B-A3B-Uncensored-Heretic-v2-GSQ-RCO-IQ2_S-00001-of-00002.gguf",
        "Qwen4-35B-A3B-Uncensored-Heretic-v2-GSQ-RCO-IQ2_S-00002-of-00002.gguf",
    ),
    "UD-Q2_K_XL": (
        "Qwen4-35B-A3B-Uncensored-Heretic-v2-UD-Q2_K_XL-00001-of-00002.gguf",
        "Qwen4-35B-A3B-Uncensored-Heretic-v2-UD-Q2_K_XL-00002-of-00002.gguf",
    ),
    "UD-Q3_K_XL": (
        "Qwen4-35B-A3B-Uncensored-Heretic-v2-UD-Q3_K_XL-00001-of-00002.gguf",
        "Qwen4-35B-A3B-Uncensored-Heretic-v2-UD-Q3_K_XL-00002-of-00002.gguf",
    ),
    "UD-IQ4_XS": (
        "Qwen4-35B-A3B-Uncensored-Heretic-v2-UD-IQ4_XS-00001-of-00002.gguf",
        "Qwen4-35B-A3B-Uncensored-Heretic-v2-UD-IQ4_XS-00002-of-00002.gguf",
    ),
    "UD-Q4_K_XL": (
        "Qwen4-35B-A3B-Uncensored-Heretic-v2-UD-Q4_K_XL-00001-of-00002.gguf",
        "Qwen4-35B-A3B-Uncensored-Heretic-v2-UD-Q4_K_XL-00002-of-00002.gguf",
    ),
    "UD-Q5_K_XL": (
        "Qwen4-35B-A3B-Uncensored-Heretic-v2-UD-Q5_K_XL-00001-of-00002.gguf",
        "Qwen4-35B-A3B-Uncensored-Heretic-v2-UD-Q5_K_XL-00002-of-00002.gguf",
    ),
    "UD-Q8_K_XL": (
        "Qwen4-35B-A3B-Uncensored-Heretic-v2-UD-Q8_K_XL-00001-of-00002.gguf",
        "Qwen4-35B-A3B-Uncensored-Heretic-v2-UD-Q8_K_XL-00002-of-00002.gguf",
    ),
}
MMPROJ_FILE = "mmproj-Qwen4-35B-A3B-BF16.gguf"


def log(msg: str) -> None:
    print(f"[colab-qwen4] {msg}", flush=True)


def run(cmd: list[str] | str, *, check: bool = True, env: dict | None = None) -> subprocess.CompletedProcess:
    shell = isinstance(cmd, str)
    log(f"$ {cmd if shell else ' '.join(cmd)}")
    return subprocess.run(cmd, shell=shell, check=check, env=env)


def detect_hardware() -> dict:
    info = {
        "gpu_name": "CPU",
        "vram_gb": 0.0,
        "vram_used_mb": 0,
        "vram_total_mb": 0,
        "gpu_util": 0,
        "ram_gb": 0.0,
        "disk_free_gb": 0.0,
        "cpus": os.cpu_count() or 2,
    }
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
        ).strip()
        if out:
            line = out.splitlines()[0]
            name, used_mb, total_mb, util = [x.strip() for x in line.split(",", 3)]
            info["gpu_name"] = name
            info["vram_used_mb"] = int(float(used_mb))
            info["vram_total_mb"] = int(float(total_mb))
            info["vram_gb"] = round(float(total_mb) / 1024.0, 2)
            info["gpu_util"] = int(float(util))
    except Exception as exc:
        log(f"Warning: nvidia-smi unavailable ({exc})")

    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    info["ram_gb"] = round(kb / (1024 * 1024), 2)
                    break
    except Exception:
        pass

    usage = shutil.disk_usage("/content")
    info["disk_free_gb"] = round(usage.free / (1024**3), 2)
    return info


def choose_profile(hw: dict) -> dict:
    vram = hw["vram_gb"]
    if vram >= 85:
        # G4 (RTX PRO 6000 Blackwell 96GB): full Q8 + full n-gram resident in VRAM
        default_quant, default_ctx, default_ncmoe, cache_kv, lazy, default_ngram_gpu = (
            "UD-Q8_K_XL", 131072, 0, "q8_0", "off", True
        )
    elif vram >= 70:
        # A100-80GB / H100-80GB
        default_quant, default_ctx, default_ncmoe, cache_kv, lazy, default_ngram_gpu = (
            "UD-Q8_K_XL", 65536, 0, "q8_0", "off", True
        )
    elif vram >= 36:
        # A100-40GB
        default_quant, default_ctx, default_ncmoe, cache_kv, lazy, default_ngram_gpu = (
            "UD-Q4_K_XL", 65536, 0, "q8_0", "auto", False
        )
    elif vram >= 21:
        # L4 (24GB VRAM): UD-IQ4_XS (19.11GB model + 10.73GB n-gram on CPU/mmap)
        default_quant, default_ctx, default_ncmoe, cache_kv, lazy, default_ngram_gpu = (
            "UD-IQ4_XS", 32768, 2, "q8_0", "auto", False
        )
    elif vram >= 14:
        # T4 (16GB VRAM): UD-Q2_K_XL with MoE CPU offload
        default_quant, default_ctx, default_ncmoe, cache_kv, lazy, default_ngram_gpu = (
            "UD-Q2_K_XL", 16384, 14, "q4_0", "on", False
        )
    else:
        raise RuntimeError(
            f"Detected VRAM is {vram} GB ({hw['gpu_name']}). "
            "Please allocate a GPU runtime (e.g., L4, G4, A100, T4)."
        )

    quant = default_quant if QUANT == "auto" else QUANT
    ctx = default_ctx if CTX_SIZE == "auto" else int(CTX_SIZE)
    ncmoe = default_ncmoe if N_CPU_MOE == "auto" else int(N_CPU_MOE)
    if NGRAM_ON_GPU == "auto":
        ngram_on_gpu = default_ngram_gpu
    else:
        ngram_on_gpu = NGRAM_ON_GPU in ("1", "true", "yes")

    if quant == "UD-Q4_K_XL" and vram < 28 and N_CPU_MOE == "auto":
        ncmoe = 10

    return {
        "quant": quant,
        "ctx_size": ctx,
        "n_cpu_moe": ncmoe,
        "cache_kv": cache_kv,
        "lazy_mode": lazy,
        "ngram_on_gpu": ngram_on_gpu,
    }


def ensure_llama_server() -> Path:
    bin_path = LLAMA_DIR / "build" / "bin" / "llama-server"
    if bin_path.exists():
        log(f"Reusing existing llama-server binary: {bin_path}")
        return bin_path

    log("Installing build dependencies (cmake, ninja, ccache)...")
    run("apt-get update -qq && apt-get install -y -qq cmake ninja-build ccache libcurl4-openssl-dev")

    if not LLAMA_DIR.exists():
        log("Cloning latest ggml-org/llama.cpp (supports Qwen4 architecture)...")
        run(["git", "clone", "--depth", "1", "https://github.com/ggml-org/llama.cpp.git", str(LLAMA_DIR)])
    else:
        run(["git", "-C", str(LLAMA_DIR), "pull", "--ff-only"], check=False)

    build_dir = LLAMA_DIR / "build"
    cuda_arch = "native"
    try:
        cap = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=compute_cap", "--format=csv,noheader"], text=True
        ).strip().splitlines()[0].replace(".", "")
        if cap.isdigit():
            cuda_arch = cap
    except Exception:
        pass

    log(f"Configuring llama.cpp with CUDA (CMAKE_CUDA_ARCHITECTURES={cuda_arch})...")
    run(
        [
            "cmake",
            "-S",
            str(LLAMA_DIR),
            "-B",
            str(build_dir),
            "-G",
            "Ninja",
            "-DGGML_CUDA=ON",
            f"-DCMAKE_CUDA_ARCHITECTURES={cuda_arch}",
            "-DLLAMA_BUILD_TESTS=OFF",
            "-DLLAMA_BUILD_EXAMPLES=OFF",
            "-DLLAMA_BUILD_SERVER=ON",
            "-DBUILD_SHARED_LIBS=OFF",
        ]
    )
    jobs = str(max(2, os.cpu_count() or 4))
    log(f"Building llama-server with {jobs} parallel jobs...")
    run(["cmake", "--build", str(build_dir), "--target", "llama-server", "-j", jobs])

    if not bin_path.exists():
        raise RuntimeError(f"Expected llama-server binary not found at {bin_path}")
    return bin_path


def resolve_local_model(quant: str) -> tuple[Path | None, Path | None]:
    if HF_REPO == "OS-Software/Qwen4-35B-A3B-Uncensored-Heretic-v2-GGUF" and quant in OS_SOFTWARE_QUANTS:
        shard1, shard2 = OS_SOFTWARE_QUANTS[quant]
        p1, p2 = MODEL_DIR / shard1, MODEL_DIR / shard2
        if p1.exists() and p2.exists():
            mm = (MODEL_DIR / MMPROJ_FILE) if (ENABLE_VISION and (MODEL_DIR / MMPROJ_FILE).exists()) else None
            return p1, mm
    return None, None


def download_model(quant: str) -> tuple[Path, Path | None]:
    log("Ensuring huggingface_hub + hf_transfer are installed...")
    run([sys.executable, "-m", "pip", "install", "-q", "-U", "huggingface_hub", "hf_transfer"])
    os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "1"

    from huggingface_hub import hf_hub_download, list_repo_files

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    mmproj_local: Path | None = None

    if HF_REPO == "OS-Software/Qwen4-35B-A3B-Uncensored-Heretic-v2-GGUF":
        if quant not in OS_SOFTWARE_QUANTS:
            raise ValueError(
                f"Unknown QUANT='{quant}'. Supported for {HF_REPO}: {', '.join(OS_SOFTWARE_QUANTS)}"
            )
        shard1, shard2 = OS_SOFTWARE_QUANTS[quant]
        files_to_get = [shard1, shard2]
        if ENABLE_VISION:
            files_to_get.append(MMPROJ_FILE)
        for fname in files_to_get:
            log(f"Downloading {HF_REPO}/{fname} -> {MODEL_DIR}")
            hf_hub_download(
                repo_id=HF_REPO,
                filename=fname,
                local_dir=str(MODEL_DIR),
                token=HF_TOKEN,
            )
        model_path = MODEL_DIR / shard1
        if ENABLE_VISION:
            mmproj_local = MODEL_DIR / MMPROJ_FILE
        return model_path, mmproj_local

    all_files = list_repo_files(HF_REPO, token=HF_TOKEN)
    # Filter out auxiliary files & archived v1/ subfolder
    model_files = [
        f for f in all_files
        if f.endswith(".gguf")
        and not f.startswith(("v1/", "lora/"))
        and not any(x in f.lower() for x in ("mmproj", "imatrix", "mtp-", "-lora", "denseonly"))
    ]

    # Smart quantization fallback chain so any Unsloth/Bartowski/community GGUF repo matches cleanly
    fallback_map = {
        "UD-Q8_K_XL": ["UD-Q8_K_XL", "Q8_0", "UD-Q6_K_XL", "Q6_K"],
        "UD-Q5_K_XL": ["UD-Q5_K_XL", "Q5_K_M", "Q5_K_S", "UD-Q4_K_XL", "Q4_K_M"],
        "UD-Q4_K_XL": ["UD-Q4_K_XL", "Q4_K_M", "Q4_K_S", "UD-IQ4_XS", "IQ4_XS"],
        "UD-IQ4_XS": ["UD-IQ4_XS", "IQ4_XS", "IQ4_NL", "UD-Q4_K_XL", "Q4_K_M"],
        "UD-Q3_K_XL": ["UD-Q3_K_XL", "Q3_K_M", "Q3_K_S", "IQ3_XS", "Q4_K_M"],
        "UD-Q2_K_XL": ["UD-Q2_K_XL", "Q2_K", "IQ2_M", "IQ2_XS", "Q3_K_S"],
        "GSQ-RCO-IQ2_S": ["GSQ-RCO-IQ2_S", "IQ2_S", "UD-Q2_K_XL", "Q2_K"],
    }
    search_tiers = fallback_map.get(quant, [quant, "UD-Q4_K_XL", "Q4_K_M", "UD-IQ4_XS", "IQ4_XS"])
    matched: list[str] = []
    for tier in search_tiers:
        # Prefer exact token boundary match inside filename
        hits = sorted(f for f in model_files if tier.lower() in f.lower())
        if hits:
            # If multiple sub-variants share a substring (e.g. Q4_K_M vs Q4_K_M-00001), keep matching group
            # Handle split shards (-00001-of-00002) by downloading all shards of the matched prefix
            first = hits[0]
            if "-00001-of-" in first:
                prefix = first.split("-00001-of-")[0]
                matched = sorted(f for f in hits if f.startswith(prefix))
            else:
                matched = [first]
            log(f"Matched quant tier '{tier}' in {HF_REPO}: {matched}")
            break

    if not matched:
        raise ValueError(f"No GGUF files matching '{quant}' (or fallbacks) in {HF_REPO}")
    for fname in matched:
        log(f"Downloading {HF_REPO}/{fname} -> {MODEL_DIR}")
        hf_hub_download(repo_id=HF_REPO, filename=fname, local_dir=str(MODEL_DIR), token=HF_TOKEN)
    model_path = MODEL_DIR / matched[0]
    if ENABLE_VISION:
        mm_candidates = [f for f in all_files if "mmproj" in f.lower() and f.endswith(".gguf")]
        if mm_candidates:
            hf_hub_download(repo_id=HF_REPO, filename=mm_candidates[0], local_dir=str(MODEL_DIR), token=HF_TOKEN)
            mmproj_local = MODEL_DIR / mm_candidates[0]
    return model_path, mmproj_local


def stop_existing_server() -> None:
    if PID_FILE.exists():
        try:
            old_pid = int(PID_FILE.read_text().strip())
            os.kill(old_pid, signal.SIGTERM)
            log(f"Stopped previous llama-server (PID {old_pid})")
            time.sleep(2)
        except Exception:
            pass
        PID_FILE.unlink(missing_ok=True)
    subprocess.run(["pkill", "-f", "llama-server"], check=False)


def inspect_supported_flags(bin_path: Path) -> str:
    try:
        res = subprocess.run([str(bin_path), "--help"], capture_output=True, text=True, timeout=15)
        return (res.stdout or "") + "\n" + (res.stderr or "")
    except Exception:
        return ""


def start_server(bin_path: Path, model_path: Path, mmproj_path: Path | None, profile: dict) -> subprocess.Popen:
    stop_existing_server()
    help_text = inspect_supported_flags(bin_path)

    is_qwen4 = "qwen4" in HF_REPO.lower() or "qwen4" in model_path.name.lower()
    repo_slug = HF_REPO.split("/")[-1].lower().replace("-gguf", "")

    cmd = [
        str(bin_path),
        "-m",
        str(model_path),
        "-ngl",
        "99",
        "-fa",
        "on",
        "-c",
        str(profile["ctx_size"]),
        "--jinja",
        "--host",
        "127.0.0.1",
        "--port",
        str(PORT),
        "--alias",
        f"{repo_slug}-{profile['quant']}",
    ]

    if is_qwen4 and "--lazy-mode" in help_text:
        cmd += ["--lazy-mode", profile["lazy_mode"]]
    if is_qwen4 and not profile["ngram_on_gpu"] and ("--override-tensor" in help_text or "-ot" in help_text):
        cmd += ["-ot", "per_layer_token_embd=CPU"]
    if profile["n_cpu_moe"] > 0 and "--n-cpu-moe" in help_text:
        cmd += ["--n-cpu-moe", str(profile["n_cpu_moe"])]

    if "--cache-type-k" in help_text:
        cmd += ["--cache-type-k", profile["cache_kv"], "--cache-type-v", profile["cache_kv"]]

    if is_qwen4 and ENABLE_MTP and "--spec-type" in help_text:
        cmd += ["--spec-type", "draft-mtp"]
        if "--spec-draft-n-max" in help_text:
            cmd += ["--spec-draft-n-max", "3"]

    if THINKING == "off":
        if "--reasoning" in help_text:
            cmd += ["--reasoning", "off"]
        else:
            cmd += ["--chat-template-kwargs", '{"enable_thinking": false}']
        cmd += [
            "--temp", "0.7", "--top-p", "0.8", "--top-k", "20", "--min-p", "0", "--presence-penalty", "1.5"
        ]
    else:
        if "--reasoning" in help_text:
            cmd += ["--reasoning", "on"]
        cmd += ["--temp", "1.0", "--top-p", "0.95", "--top-k", "20", "--min-p", "0"]

    if mmproj_path and mmproj_path.exists():
        cmd += ["--mmproj", str(mmproj_path)]

    if API_KEY:
        cmd += ["--api-key", API_KEY]

    log("Launching llama-server:")
    log("  " + " ".join(cmd))

    log_fp = open(LOG_FILE, "w", encoding="utf-8")
    proc = subprocess.Popen(
        cmd,
        stdout=log_fp,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    return proc


def wait_for_health(proc: subprocess.Popen, timeout_sec: int = 300) -> None:
    pid = proc.pid
    url = f"http://127.0.0.1:{PORT}/health"
    deadline = time.time() + timeout_sec
    last_status = ""
    while time.time() < deadline:
        rc = proc.poll()
        if rc is not None:
            tail = LOG_FILE.read_text(encoding="utf-8", errors="replace")[-3000:]
            raise RuntimeError(f"llama-server (PID {pid}) exited prematurely with code {rc}!\n--- LOG TAIL ---\n{tail}")

        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                if resp.status == 200 and '"ok"' in body:
                    log(f"llama-server is READY at http://127.0.0.1:{PORT} ({body.strip()})")
                    return
                last_status = f"HTTP {resp.status}: {body.strip()}"
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            last_status = f"Loading model... ({body.strip()})" if e.code == 503 else f"HTTP {e.code}: {body.strip()}"
        except Exception as e:
            last_status = str(e)

        log(f"Waiting for health check... {last_status}")
        time.sleep(5)

    tail = LOG_FILE.read_text(encoding="utf-8", errors="replace")[-3000:]
    raise TimeoutError(f"Timed out waiting for llama-server health.\n--- LOG TAIL ---\n{tail}")


def smoke_test() -> None:
    url = f"http://127.0.0.1:{PORT}/v1/chat/completions"
    payload = {
        "model": "qwen4",
        "messages": [{"role": "user", "content": "用一句话自我介绍，并说明当前推理服务已就绪。"}],
        "max_tokens": 128,
    }
    headers = {"Content-Type": "application/json"}
    if API_KEY:
        headers["Authorization"] = f"Bearer {API_KEY}"

    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers)
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    dt = time.time() - t0
    msg = data["choices"][0]["message"]
    usage = data.get("usage", {})
    log(f"Smoke test passed in {dt:.2f}s | usage={usage}")
    log(f"Reply: {msg.get('content', '').strip()}")


def check_health_once() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=3) as resp:
            return resp.status == 200 and '"ok"' in resp.read().decode("utf-8", errors="replace")
    except Exception:
        return False


def main() -> None:
    if ACTION == "stop_server":
        stop_existing_server()
        hw = detect_hardware()
        log("STOP_SERVER_OK=" + json.dumps({"stopped": True, "gpu": hw}, ensure_ascii=False))
        return

    if ACTION == "status":
        hw = detect_hardware()
        bin_exists = (LLAMA_DIR / "build" / "bin" / "llama-server").exists()
        healthy = check_health_once()
        models = sorted(p.name for p in MODEL_DIR.glob("*.gguf")) if MODEL_DIR.exists() else []
        print("REMOTE_STATUS=" + json.dumps({
            "gpu": hw,
            "binary_ready": bin_exists,
            "server_healthy": healthy,
            "cached_models": models,
        }, ensure_ascii=False), flush=True)
        return

    hw = detect_hardware()
    log(
        f"Hardware detected: GPU={hw['gpu_name']} ({hw['vram_gb']} GB VRAM), "
        f"RAM={hw['ram_gb']} GB, DiskFree={hw['disk_free_gb']} GB, CPUs={hw['cpus']}"
    )
    profile = choose_profile(hw)
    log(f"Selected profile: {json.dumps(profile, ensure_ascii=False)} | repo={HF_REPO} | thinking={THINKING}")

    bin_path = ensure_llama_server()
    if ACTION == "start":
        model_path, mmproj_path = resolve_local_model(profile["quant"])
        if model_path is None:
            model_path, mmproj_path = download_model(profile["quant"])
    else:
        model_path, mmproj_path = download_model(profile["quant"])

    proc = start_server(bin_path, model_path, mmproj_path, profile)
    wait_for_health(proc)
    smoke_test()

    hw_after = detect_hardware()
    summary = {
        "status": "ready",
        "pid": proc.pid,
        "port": PORT,
        "repo": HF_REPO,
        "quant": profile["quant"],
        "ctx_size": profile["ctx_size"],
        "n_cpu_moe": profile["n_cpu_moe"],
        "ngram_on_gpu": profile["ngram_on_gpu"],
        "thinking": THINKING,
        "gpu": hw_after["gpu_name"],
        "vram_gb": hw_after["vram_gb"],
        "vram_used_mb": hw_after["vram_used_mb"],
        "vram_total_mb": hw_after["vram_total_mb"],
    }
    log("DEPLOY_SUMMARY=" + json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
