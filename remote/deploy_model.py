#!/usr/bin/env python3
"""
Headless Colab GPU deployer & lifecycle helper for any GGUF LLM via llama.cpp.
Executed remotely on a Colab VM via:
    colab exec -s <session> --timeout 0 --env KEY=VAL -f remote/deploy_model.py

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
HF_REPO = os.environ.get("HF_REPO", "unsloth/Qwen4-35B-A3B-GGUF")
QUANT = os.environ.get("QUANT", "auto").strip()
CTX_SIZE = os.environ.get("CTX_SIZE", "auto").strip()
N_CPU_MOE = os.environ.get("N_CPU_MOE", "auto").strip()
NGRAM_ON_GPU = os.environ.get("NGRAM_ON_GPU", "auto").strip().lower()  # auto | 1 | 0
THINKING = os.environ.get("THINKING", "off").strip().lower()  # on | off
ENABLE_VISION = os.environ.get("ENABLE_VISION", "0").strip() in ("1", "true", "yes")
ENABLE_MTP = os.environ.get("ENABLE_MTP", "1").strip() in ("1", "true", "yes")
PORT = int(os.environ.get("PORT", "18080"))
API_KEY = os.environ.get("API_KEY", "").strip()
MODEL_ALIAS = os.environ.get("MODEL_ALIAS", "").strip()
MODEL_DIR = Path(os.environ.get("MODEL_DIR", "/content/models/gguf"))
LLAMA_DIR = Path(os.environ.get("LLAMA_DIR", "/content/llama.cpp"))
LOG_FILE = Path("/content/llama-server.log")
PID_FILE = Path("/content/llama-server.pid")
HF_TOKEN = os.environ.get("HF_TOKEN", "").strip() or None


def log(msg: str) -> None:
    print(f"[colab-llm] {msg}", flush=True)


def run(
    cmd: list[str] | str,
    *,
    check: bool = True,
    env: dict | None = None,
    stream: bool = True,
) -> subprocess.CompletedProcess:
    shell = isinstance(cmd, str)
    log(f"$ {cmd if shell else ' '.join(cmd)}")
    if not stream:
        return subprocess.run(cmd, shell=shell, check=check, env=env)

    # Pipe child stdout/stderr through Python print() so Jupyter/colab exec streams live progress!
    proc = subprocess.Popen(
        cmd,
        shell=shell,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        errors="replace",
    )
    last_progress_ts = 0.0
    tail_lines: list[str] = []
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = raw.rstrip("\r\n")
        if not line:
            continue
        tail_lines.append(line)
        if len(tail_lines) > 40:
            tail_lines.pop(0)

        low = line.lower()
        is_important = any(
            k in low for k in ("error:", "fatal:", "failed", "warning:", "linking ", "built target")
        )
        now = time.time()
        if is_important or (now - last_progress_ts >= 3.0):
            print(f"[build] {line}", flush=True)
            last_progress_ts = now

    rc = proc.wait()
    if check and rc != 0:
        for ln in tail_lines[-15:]:
            print(f"[build-err] {ln}", flush=True)
        raise subprocess.CalledProcessError(rc, cmd)
    return subprocess.CompletedProcess(cmd, rc)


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
        default_quant, default_ctx, default_ncmoe, cache_kv, lazy, default_ngram_gpu = (
            "UD-Q8_K_XL", 131072, 0, "q8_0", "off", True
        )
    elif vram >= 70:
        default_quant, default_ctx, default_ncmoe, cache_kv, lazy, default_ngram_gpu = (
            "UD-Q8_K_XL", 65536, 0, "q8_0", "off", True
        )
    elif vram >= 36:
        default_quant, default_ctx, default_ncmoe, cache_kv, lazy, default_ngram_gpu = (
            "UD-Q4_K_XL", 65536, 0, "q8_0", "auto", False
        )
    elif vram >= 21:
        default_quant, default_ctx, default_ncmoe, cache_kv, lazy, default_ngram_gpu = (
            "UD-IQ4_XS", 32768, 2, "q8_0", "auto", False
        )
    elif vram >= 14:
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


def _bin_env(bin_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    lib_dir = str(bin_path.parent)
    prev = env.get("LD_LIBRARY_PATH", "")
    env["LD_LIBRARY_PATH"] = f"{lib_dir}:{prev}" if prev else lib_dir
    return env


def _detect_cuda_major() -> str:
    import re

    try:
        out = subprocess.check_output(["nvidia-smi"], text=True, stderr=subprocess.DEVNULL)
        m = re.search(r"CUDA Version:\s*(\d+)\.(\d+)", out)
        if m:
            return m.group(1)
    except Exception:
        pass
    try:
        out = subprocess.check_output(["nvcc", "--version"], text=True, stderr=subprocess.DEVNULL)
        m = re.search(r"release\s+(\d+)\.(\d+)", out)
        if m:
            return m.group(1)
    except Exception:
        pass
    return "12"


def _download_official_prebuilt_llama() -> Path | None:
    """Download official ggml-org/llama.cpp prebuilt Ubuntu CUDA release directly on Colab's 10Gbps network (~3s)."""
    prebuilt_root = Path("/content/llama-prebuilt")
    existing = [p for p in prebuilt_root.rglob("llama-server") if p.is_file()] if prebuilt_root.exists() else []
    for cand in existing:
        os.chmod(cand, 0o755)
        chk = subprocess.run([str(cand), "--help"], env=_bin_env(cand), capture_output=True, text=True, timeout=15)
        if chk.returncode == 0 or "llama-server" in (chk.stdout + chk.stderr).lower():
            log(f"Reusing existing prebuilt llama-server: {cand}")
            return cand

    cuda_major = _detect_cuda_major()
    log(f"Checking latest official ggml-org/llama.cpp CUDA prebuilt release (Colab CUDA {cuda_major}.x)...")
    try:
        req = urllib.request.Request(
            "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10",
            headers={"User-Agent": "colab-llm-panel/2.2", "Accept": "application/vnd.github+json"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            releases = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        log(f"Could not query GitHub releases ({exc}); will fall back to source compile.")
        return None

    chosen_asset = None
    chosen_cudart = None
    chosen_tag = ""
    preferred_majors = [cuda_major, "12", "13"] if cuda_major not in ("12", "13") else ([cuda_major, "12"] if cuda_major == "13" else ["12", "13"])

    for rel in releases:
        tag = str(rel.get("tag_name") or "")
        if not tag.startswith("b"):
            continue
        assets = rel.get("assets") or []
        by_name = {str(a.get("name") or ""): a for a in assets}
        for maj in preferred_majors:
            cands = [
                a for name, a in by_name.items()
                if name.startswith("llama-") and f"-bin-ubuntu-cuda-{maj}." in name and name.endswith("-x64.tar.gz")
            ]
            if cands:
                cands.sort(key=lambda a: a["name"], reverse=True)
                chosen_asset = cands[0]
                chosen_tag = tag
                cuda_ver_suffix = chosen_asset["name"].split("-bin-ubuntu-", 1)[1]
                for cname, ca in by_name.items():
                    if cname.startswith("cudart-llama-") and cname.endswith(cuda_ver_suffix):
                        chosen_cudart = ca
                        break
                break
        if chosen_asset:
            break

    if not chosen_asset:
        log("No matching official Ubuntu CUDA prebuilt asset found; falling back to source compile.")
        return None

    url = chosen_asset["browser_download_url"]
    size_mb = round((chosen_asset.get("size") or 0) / (1024 * 1024), 1)
    log(f"Downloading official prebuilt {chosen_asset['name']} ({size_mb} MB, tag={chosen_tag}) on Colab 10Gbps network...")

    shutil.rmtree(prebuilt_root, ignore_errors=True)
    prebuilt_root.mkdir(parents=True, exist_ok=True)
    archive = prebuilt_root / "llama-prebuilt.tar.gz"
    try:
        run(["curl", "-fSL", "--retry", "3", "-o", str(archive), url], stream=False)
        run(["tar", "-xzf", str(archive), "-C", str(prebuilt_root)], stream=False)
        archive.unlink(missing_ok=True)

        bins = [p for p in prebuilt_root.rglob("llama-server") if p.is_file()]
        if not bins:
            log("Prebuilt archive did not contain llama-server; falling back to source compile.")
            return None
        bin_path = bins[0]
        os.chmod(bin_path, 0o755)

        chk = subprocess.run([str(bin_path), "--help"], env=_bin_env(bin_path), capture_output=True, text=True, timeout=20)
        combined = chk.stdout + chk.stderr
        if chk.returncode != 0 and "cannot open shared object file" in combined and chosen_cudart:
            log(f"Fetching matching CUDA runtime libs ({chosen_cudart['name']})...")
            cudart_arc = prebuilt_root / "cudart.tar.gz"
            run(["curl", "-fSL", "--retry", "2", "-o", str(cudart_arc), chosen_cudart["browser_download_url"]], stream=False)
            run(["tar", "-xzf", str(cudart_arc), "-C", str(bin_path.parent)], stream=False)
            cudart_arc.unlink(missing_ok=True)
            chk = subprocess.run([str(bin_path), "--help"], env=_bin_env(bin_path), capture_output=True, text=True, timeout=20)
            combined = chk.stdout + chk.stderr

        if chk.returncode == 0 or "llama-server" in combined.lower():
            log(f"Official prebuilt llama-server ready ({chosen_tag}): {bin_path}")
            return bin_path
        log(f"Prebuilt llama-server check failed ({combined[:300]}); falling back to source compile.")
        return None
    except Exception as exc:
        log(f"Prebuilt llama-server setup failed ({exc}); falling back to source compile.")
        return None


def ensure_llama_server() -> Path:
    bin_path = LLAMA_DIR / "build" / "bin" / "llama-server"
    if bin_path.exists():
        log(f"Reusing existing llama-server binary: {bin_path}")
        return bin_path

    # Ultra-fast path: pull official prebuilt CUDA release directly on Colab's 10Gbps network (zero local upload, ~3s!)
    prebuilt = _download_official_prebuilt_llama()
    if prebuilt is not None:
        return prebuilt

    # Legacy fallback: cached binary uploaded to /content/llama-server-cached.gz
    cached_gz = Path("/content/llama-server-cached.gz")
    if cached_gz.exists() and cached_gz.stat().st_size > 1_000_000:
        import gzip

        log(f"Restoring cached prebuilt llama-server binary from {cached_gz} (skipping 10m CUDA compile)...")
        bin_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with gzip.open(cached_gz, "rb") as src, bin_path.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            os.chmod(bin_path, 0o755)
            cached_gz.unlink(missing_ok=True)
            check_res = subprocess.run([str(bin_path), "--help"], capture_output=True, text=True, timeout=15)
            if check_res.returncode == 0 or "llama-server" in (check_res.stdout + check_res.stderr).lower():
                log(f"Cached llama-server binary verified and ready: {bin_path}")
                return bin_path
            log("Cached binary verification failed; falling back to source build...")
            bin_path.unlink(missing_ok=True)
        except Exception as exc:
            log(f"Failed to restore cached binary ({exc}); falling back to source build...")
            bin_path.unlink(missing_ok=True)

    log("Installing build dependencies (cmake, ninja, ccache)...")
    run("apt-get update -qq && apt-get install -y -qq cmake ninja-build ccache libcurl4-openssl-dev")

    if not LLAMA_DIR.exists():
        log("Cloning latest ggml-org/llama.cpp...")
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
    if not MODEL_DIR.exists():
        return None, None
    local_ggufs = sorted(
        p for p in MODEL_DIR.rglob("*.gguf")
        if p.is_file() and not any(x in p.name.lower() for x in ("mmproj", "imatrix", "mtp-", "-lora"))
    )
    if not local_ggufs:
        return None, None
    hits = [p for p in local_ggufs if quant.lower() in p.name.lower()] if quant and quant != "auto" else local_ggufs
    if not hits:
        hits = local_ggufs
    first = hits[0]
    if "-00001-of-" in first.name:
        prefix = first.name.split("-00001-of-")[0]
        shards = sorted(p for p in local_ggufs if p.name.startswith(prefix))
        m_total = None
        try:
            m_total = int(first.name.split("-of-")[1].split(".")[0])
        except Exception:
            pass
        if m_total and len(shards) < m_total:
            return None, None
    mm = None
    if ENABLE_VISION:
        mm_hits = sorted(p for p in MODEL_DIR.rglob("*mmproj*.gguf") if p.is_file())
        if mm_hits:
            mm = mm_hits[0]
    return first, mm


def download_model(quant: str) -> tuple[Path, Path | None]:
    log("Ensuring huggingface_hub is installed...")
    run([sys.executable, "-m", "pip", "install", "-q", "-U", "huggingface_hub"])
    os.environ["HF_XET_HIGH_PERFORMANCE"] = "1"

    from huggingface_hub import hf_hub_download, list_repo_files

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    mmproj_local: Path | None = None

    all_files = list_repo_files(HF_REPO, token=HF_TOKEN)
    model_files = [
        f for f in all_files
        if f.endswith(".gguf")
        and not f.startswith(("v1/", "lora/"))
        and not any(x in f.lower() for x in ("mmproj", "imatrix", "mtp-", "-lora", "denseonly"))
    ]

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
    # 1. Exact path or filename match (when user selected a specific .gguf file from Inspector)
    exact_hits = [f for f in model_files if f.lower() == quant.lower() or f.split("/")[-1].lower() == quant.lower()]
    if exact_hits:
        first = exact_hits[0]
        if "-00001-of-" in first:
            prefix = first.split("-00001-of-")[0]
            matched = sorted(f for f in model_files if f.startswith(prefix))
        else:
            matched = [first]
        log(f"Matched exact GGUF file in {HF_REPO}: {matched}")

    # 2. Tier & smart fallback search
    if not matched:
        for tier in search_tiers:
            hits = sorted(f for f in model_files if tier.lower() in f.lower())
            if hits:
                first = hits[0]
                if "-00001-of-" in first:
                    prefix = first.split("-00001-of-")[0]
                    matched = sorted(f for f in hits if f.startswith(prefix))
                else:
                    matched = [first]
                log(f"Matched quant tier '{tier}' in {HF_REPO}: {matched}")
                break

    # 3. Last-resort dynamic fallback: pick the first available GGUF (or its shard group) in the repo
    if not matched and model_files:
        first = sorted(model_files)[0]
        if "-00001-of-" in first:
            prefix = first.split("-00001-of-")[0]
            matched = sorted(f for f in model_files if f.startswith(prefix))
        else:
            matched = [first]
        log(f"Quant '{quant}' not found explicitly; dynamically using available GGUF in {HF_REPO}: {matched}")

    if not matched:
        raise ValueError(f"No GGUF files found in {HF_REPO}")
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
        res = subprocess.run([str(bin_path), "--help"], env=_bin_env(bin_path), capture_output=True, text=True, timeout=15)
        return (res.stdout or "") + "\n" + (res.stderr or "")
    except Exception:
        return ""


def start_server(bin_path: Path, model_path: Path, mmproj_path: Path | None, profile: dict) -> subprocess.Popen:
    stop_existing_server()
    help_text = inspect_supported_flags(bin_path)

    is_qwen4 = "qwen4" in HF_REPO.lower() or "qwen4" in model_path.name.lower()
    repo_slug = HF_REPO.split("/")[-1].lower().replace("-gguf", "")
    effective_alias = MODEL_ALIAS or f"{repo_slug}-{profile['quant']}"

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
        effective_alias,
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
        env=_bin_env(bin_path),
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


def smoke_test(model_alias: str = "") -> None:
    url = f"http://127.0.0.1:{PORT}/v1/chat/completions"
    payload = {
        "model": model_alias or MODEL_ALIAS or "local-model",
        "messages": [{"role": "user", "content": "Reply in one short sentence confirming the inference server is ready."}],
        "max_tokens": 96,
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
        prebuilt_root = Path("/content/llama-prebuilt")
        bin_exists = (LLAMA_DIR / "build" / "bin" / "llama-server").exists() or (
            prebuilt_root.exists() and any(p.is_file() for p in prebuilt_root.rglob("llama-server"))
        )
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
