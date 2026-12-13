#!/usr/bin/env python3
"""
Build the standalone `colab-llm-server` binary sidecar for Tauri 2 desktop bundling.

Design principles:
- Bundles ONLY our open-source FastAPI dual-port control plane, Vue 3 frontend (`frontend/dist`),
  and remote Colab GPU script (`remote/deploy_model.py`).
- Explicitly EXCLUDES Google's `google-colab-cli`, `jupyter-kernel-client`, and `keyrings` — those
  are downloaded externally on demand via the desktop app's interactive Setup Wizard.
- Places the resulting binary at `desktop/src-tauri/binaries/colab-llm-server-<target-triple>[.exe]`
  matching Tauri 2's `bundle.externalBin` convention.
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BINARIES_DIR = ROOT / "desktop" / "src-tauri" / "binaries"


def detect_target_triple() -> str:
    sys_name = platform.system().lower()
    arch = platform.machine().lower()
    if arch in ("amd64", "x86_64"):
        arch_norm = "x86_64"
    elif arch in ("arm64", "aarch64"):
        arch_norm = "aarch64"
    else:
        arch_norm = arch

    if sys_name == "windows":
        return f"{arch_norm}-pc-windows-msvc"
    if sys_name == "darwin":
        return f"{arch_norm}-apple-darwin"
    if sys_name == "linux":
        return f"{arch_norm}-unknown-linux-gnu"
    raise RuntimeError(f"Unsupported host platform: {sys_name}/{arch}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build standalone colab-llm-server sidecar binary")
    parser.add_argument(
        "--target",
        default="",
        help="Rust/Tauri target triple (default: auto-detect host)",
    )
    args = parser.parse_args()

    target = args.target.strip() or detect_target_triple()
    ext = ".exe" if "windows" in target else ""
    out_name = f"colab-llm-server-{target}{ext}"

    frontend_dist = ROOT / "frontend" / "dist"
    remote_dir = ROOT / "remote"
    if not (frontend_dist / "index.html").exists():
        raise SystemExit(
            f"ERROR: {frontend_dist / 'index.html'} not found. Run `npm run build` inside `frontend/` first."
        )

    sep = ";" if os.name == "nt" else ":"
    build_work = ROOT / "build" / "sidecar-work"
    dist_tmp = ROOT / "build" / "sidecar-dist"
    spec_dir = ROOT / "build" / "sidecar-spec"
    for d in (build_work, dist_tmp, spec_dir):
        d.mkdir(parents=True, exist_ok=True)
    BINARIES_DIR.mkdir(parents=True, exist_ok=True)

    pyinstaller_cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name",
        "colab-llm-server",
        "--workpath",
        str(build_work),
        "--distpath",
        str(dist_tmp),
        "--specpath",
        str(spec_dir),
        "--paths",
        str(ROOT),
        "--add-data",
        f"{frontend_dist}{sep}frontend/dist",
        "--add-data",
        f"{remote_dir}{sep}remote",
        # Explicitly ensure Google Colab CLI & keyring packages are NOT bundled
        "--exclude-module",
        "colab_cli",
        "--exclude-module",
        "google_colab_cli",
        "--exclude-module",
        "jupyter_kernel_client",
        "--exclude-module",
        "keyrings",
        "--exclude-module",
        "keyring",
        # Hidden imports required by Uvicorn / FastAPI / tzdata
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.loops",
        "--hidden-import",
        "uvicorn.loops.auto",
        "--hidden-import",
        "uvicorn.protocols",
        "--hidden-import",
        "uvicorn.protocols.http",
        "--hidden-import",
        "uvicorn.protocols.http.auto",
        "--hidden-import",
        "uvicorn.protocols.http.h11_impl",
        "--hidden-import",
        "uvicorn.protocols.websockets",
        "--hidden-import",
        "uvicorn.protocols.websockets.auto",
        "--hidden-import",
        "uvicorn.lifespan",
        "--hidden-import",
        "uvicorn.lifespan.on",
        "--hidden-import",
        "tzdata",
        "--collect-data",
        "tzdata",
        str(ROOT / "backend" / "main.py"),
    ]

    print(f"[build_sidecar] Target: {target}")
    print(f"[build_sidecar] Running: {' '.join(pyinstaller_cmd)}")
    subprocess.run(pyinstaller_cmd, check=True, cwd=str(ROOT))

    built_bin = dist_tmp / f"colab-llm-server{ext}"
    if not built_bin.exists():
        raise SystemExit(f"ERROR: Expected PyInstaller output at {built_bin}")

    dest = BINARIES_DIR / out_name
    shutil.copy2(built_bin, dest)
    if os.name != "nt":
        os.chmod(dest, 0o755)
    size_mb = dest.stat().st_size / (1024 * 1024)
    print(f"[build_sidecar] Ready: {dest} ({size_mb:.2f} MB)")


if __name__ == "__main__":
    main()
