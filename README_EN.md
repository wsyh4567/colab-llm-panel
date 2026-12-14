<div align="center">

<p>
  <img src="./docs/assets/hero-banner.jpg" alt="Colab LLM Panel Hero Banner" width="100%" />
</p>

<h1>Colab LLM Panel</h1>

<p>
  <strong>Headless Google Colab GPU Control Plane, Observability Dashboard &amp; OpenAI-Compatible API Gateway</strong><br/>
  <sub>Single-Container Dual-Port Isolation · Multi-Account Quota Pool · Day/Night Auto-Release Scheduler · Rust + Tauri 2 Desktop Client</sub>
</p>

<p>
  <a href="https://github.com/wsyh4567/colab-llm-panel/releases/latest">
    <img src="https://img.shields.io/github/v/release/wsyh4567/colab-llm-panel?style=for-the-badge&color=6366f1&label=Release" alt="Latest Release" />
  </a>
  <a href="https://github.com/wsyh4567/colab-llm-panel/actions/workflows/release-desktop.yml">
    <img src="https://img.shields.io/github/actions/workflow/status/wsyh4567/colab-llm-panel/release-desktop.yml?style=for-the-badge&color=10b981&label=Desktop%20CI" alt="Desktop CI" />
  </a>
  <img src="https://img.shields.io/badge/Docker-361MB%20Slim-2496ED?style=for-the-badge&logo=docker&logoColor=white" alt="Docker" />
  <img src="https://img.shields.io/badge/Desktop-Rust%20%2B%20Tauri%202-F97316?style=for-the-badge&logo=rust&logoColor=white" alt="Tauri 2" />
  <a href="./LICENSE">
    <img src="https://img.shields.io/badge/License-MIT-71717a?style=for-the-badge" alt="MIT License" />
  </a>
</p>

<p>
  <a href="./README.md">简体中文</a> · <strong>English</strong> · <a href="#-quick-start">Quick Start</a> · <a href="#-desktop-client-6-platform-releases">Desktop App</a> · <a href="#-system-architecture">Architecture</a> · <a href="#-openai--codex-integration">SDK Examples</a>
</p>

</div>

---

## ✨ Visual Overview & Key Capabilities

<div align="center">
  <img src="./docs/assets/dashboard-showcase.jpg" alt="Colab LLM Panel Observability Dashboard & Desktop Client" width="100%" />
  <p><sub>Vercel / Linear-inspired Light &amp; Dark Console · Real-Time Request/Token/Latency Analytics · Lightweight Rust Desktop Shell</sub></p>
</div>

<br/>

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>📊 Real-Time Observability Dashboard</h3>
      <p>Persists every gateway &amp; playground inference call (<code>usage_metrics.jsonl</code>) with interactive <code>1H / 24H / 7D / 30D</code> filtering for <strong>RPM / TPM, Avg &amp; P95 Latency, 2xx/4xx/5xx breakdown, Token Trends, Model Share, and API Key rankings</strong>.</p>
    </td>
    <td width="50%" valign="top">
      <h3>👥 Multi-Account Colab Quota Pool</h3>
      <p>Bind multiple Google Colab accounts with fully isolated OAuth2 credentials and SSH keys. Concurrent direct-HTTP polling (<strong>17× faster</strong>) aggregates <strong>Compute Units (CU)</strong>, hourly burn rate, and eligible GPU tiers across accounts.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>🚀 Multi-Model GGUF Concurrent Deployment</h3>
      <p>Run multiple GPU runtimes in parallel (e.g., <code>L4</code> + <code>G4 96GB</code> + <code>A100</code>). Deploy any Hugging Face GGUF repo with live file inspection, automatic CUDA <code>llama.cpp</code> compilation, and per-SM binary caching for instant restarts.</p>
    </td>
    <td width="50%" valign="top">
      <h3>🌙 Scheduled Active Windows &amp; Cost Guard</h3>
      <p>Configure daytime run windows and automatic nighttime GPU release (with timezone, weekday rules, and manual-stop suppression) plus idle auto-stop so billing drops immediately to <code>0.00 CU/hr</code> when unused.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>🔐 Dual-Port Isolation &amp; Big Three Protocols</h3>
      <p>Runs two strictly isolated FastAPI apps: <code>:18091</code> for the Admin Console and <code>:18092</code> natively speaking <strong>OpenAI</strong> (<code>/v1/chat/completions</code>, <code>/v1/responses</code>), <strong>Anthropic Claude</strong> (<code>/v1/messages</code> for Claude Code &amp; Anthropic SDK), and <strong>Google Gemini</strong> (<code>/v1beta/models/*:generateContent</code> / <code>:streamGenerateContent</code>), all with unified API Key auth &amp; telemetry.</p>
    </td>
    <td width="50%" valign="top">
      <h3>🖥️ Standalone Desktop App (No Docker / No WSL)</h3>
      <p>Built with <strong>Rust + Tauri 2</strong> and bundles the compiled standalone control-plane binary (<code>colab-llm-server</code>) out of the box. Google's <code>google-colab-cli</code> is never bundled — installed externally on first run via a guided wizard with proxy/mirror support (auto-bootstraps <code>uv</code> if Python is absent), plus optional remote Docker connection mode.</p>
    </td>
  </tr>
</table>

---

## 🏗️ System Architecture

<div align="center">
  <img src="./docs/assets/architecture.jpg" alt="Colab LLM Panel System Architecture" width="100%" />
</div>

> **Zero Third-Party Tunneling**: Uses Google's official `google-colab-cli` with persistent SSH `ControlMaster` multiplexing directly over Colab's WebSocket tunnel — no frp, ngrok, or external relay servers required.

---

## 🚀 Quick Start

```bash
git clone https://github.com/wsyh4567/colab-llm-panel.git
cd colab-llm-panel

cp .env.example .env
# Edit .env as needed (ports, ADMIN_TOKEN, optional COLAB_HTTP_PROXY)

docker compose up -d --build
```

| Endpoint | Default URL | Description |
| :--- | :--- | :--- |
| **Admin Console** | `http://127.0.0.1:18091` | Observability dashboard, accounts pool, model deploy, API keys & live logs |
| **Standalone Chat** | `http://127.0.0.1:18091/chat?standalone=1` | Multi-model streaming playground with Markdown & `<think>` folding |
| **OpenAI API Gateway** | `http://127.0.0.1:18092/v1` | Isolated OpenAI-compatible gateway (`/v1/chat/completions`, `/v1/responses`) |

---

## 🖥️ Standalone Desktop App (No Docker · No WSL · 6-Platform Releases)

Download standalone installers from **[GitHub Releases](https://github.com/wsyh4567/colab-llm-panel/releases/latest)** — **no Docker, no WSL, and no pre-installed Python required**:

- **Bundled Control Plane**: Ships with the compiled `colab-llm-server` sidecar binary + Vue 3 SPA, running locally on `127.0.0.1:18091` / `18092`.
- **External On-Demand Google Colab CLI**: Respects Google's licensing by never bundling `google-colab-cli`; an interactive first-run setup wizard downloads it into an isolated app directory (with HTTP proxy & mirror support, auto-fetching `uv` if Python is missing).
- **Optional Remote Server Mode**: Switch seamlessly from the system tray to connect to a remote Docker instance (NAS / PVE / VPS) anytime.

| Platform | Architecture | Installer | Portable (App + Sidecar) |
| :--- | :--- | :--- | :--- |
| **Windows** | `x86_64` | `.exe` (NSIS) / `.msi` | `windows-x64-portable.zip` |
| **Windows** | `ARM64` | `.exe` (NSIS) | `windows-arm64-portable.zip` |
| **macOS** | `Apple Silicon (ARM64)` | `aarch64.dmg` | `macos-arm64.app.tar.gz` |
| **macOS** | `Intel (x86_64)` | `x64.dmg` | `macos-x64.app.tar.gz` |
| **Linux** | `x86_64` | `.deb` / `.AppImage` | `linux-x64-portable.tar.gz` |
| **Linux** | `ARM64` | `.deb` | `linux-arm64-portable.tar.gz` |

---

## 🔌 Big Three Protocol Integration (OpenAI / Anthropic Claude / Google Gemini)

- **OpenAI**: `POST /v1/chat/completions`, `POST /v1/responses`, `GET /v1/models` (`Authorization: Bearer <key>`)
- **Anthropic Claude**: `POST /v1/messages`, `POST /v1/messages/count_tokens` (`x-api-key: <key>`, works with **Claude Code**)
- **Google Gemini**: `GET /v1beta/models`, `POST /v1beta/models/{model}:generateContent`, `:streamGenerateContent?alt=sse`, `:countTokens` (`?key=<key>` or `x-goog-api-key`)

```python
# OpenAI SDK
from openai import OpenAI
client = OpenAI(base_url="http://127.0.0.1:18092/v1", api_key="sk-colab-your-key")

# Anthropic SDK / Claude Code (ANTHROPIC_BASE_URL=http://127.0.0.1:18092)
from anthropic import Anthropic
claude = Anthropic(base_url="http://127.0.0.1:18092", api_key="sk-colab-your-key")

# Google GenAI SDK
from google import genai
from google.genai import types
gemini = genai.Client(api_key="sk-colab-your-key", http_options=types.HttpOptions(base_url="http://127.0.0.1:18092"))
```

---

## 📄 Disclaimer & License

This project orchestrates Google's official `google-colab-cli` and open-source `llama.cpp`. Please comply with Google Colab Terms of Service and model licenses, and always enable API Key authentication and `ADMIN_TOKEN` when exposed beyond localhost.

Released under the **[MIT License](./LICENSE)**.
