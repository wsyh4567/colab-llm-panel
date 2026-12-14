<div align="center">

<p>
  <img src="./docs/assets/hero-banner.jpg" alt="Colab LLM Panel Hero Banner" width="100%" />
</p>

<h1>Colab LLM Panel</h1>

<p>
  <strong>无头驱动 Google Colab 云端 GPU 的多模型调度控制面、可观测性仪表盘 &amp; OpenAI 兼容网关</strong><br/>
  <sub>单容器双端口隔离 · 多账号算力池 · 定时启停省钱护栏 · Rust + Tauri 2 六平台原生桌面壳</sub>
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
  <strong>简体中文</strong> · <a href="./README_EN.md">English</a> · <a href="#-快速开始">快速部署</a> · <a href="#-桌面客户端下载六平台自动构建">桌面客户端</a> · <a href="#-系统架构">系统架构</a> · <a href="#-openai--codex-接入示例">接入示例</a>
</p>

</div>

---

## ✨ 界面与核心体验一览

<div align="center">
  <img src="./docs/assets/dashboard-showcase.jpg" alt="Colab LLM Panel Observability Dashboard & Desktop Client" width="100%" />
  <p><sub>Vercel / Linear 极简精密风格双主题控制台 · 实时请求流量/Token/延迟可观测性仪表盘 · Rust 轻量桌面客户端</sub></p>
</div>

<br/>

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>📊 可观测性仪表盘</h3>
      <p>实时记录每一次 OpenAI 网关与对话工作台的推理请求（持久化至 <code>usage_metrics.jsonl</code>），支持 <code>1H / 24H / 7D / 30D</code> 维度联动查看 <strong>RPM / TPM、平均与 P95 延迟、2xx/4xx/5xx 状态码、Token 趋势、模型占比与 API 密钥排行</strong>。</p>
    </td>
    <td width="50%" valign="top">
      <h3>👥 多账号算力池（隔离登录）</h3>
      <p>支持绑定多个 Google Colab 账号，每个账号拥有独立隔离的 OAuth2 令牌与 SSH 密钥目录。直连 Colab 官方接口并发查询（速度提升 <strong>17×</strong>），自动汇总全账号 <strong>CU 总余额</strong>、实时小时耗率与可用 GPU 解锁矩阵。</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>🚀 任意 GGUF 多模型并发部署</h3>
      <p>只要计算单元充足，可同时并发运行多台 GPU 会话（如 <code>L4</code> + <code>G4 96GB</code> + <code>A100</code>）。支持任意 Hugging Face GGUF 仓库与在线文件探测，自动编译最新 CUDA 版 <code>llama.cpp</code> 并按 GPU 架构缓存二进制复用以秒级重装。</p>
    </td>
    <td width="50%" valign="top">
      <h3>🌙 白天启动 · 夜间自动释放 GPU</h3>
      <p>内置精细化<strong>定时运行窗口</strong>（支持时区、生效星期、白天模式预设与手动释放当天防误拉起）以及<strong>空闲自动停机</strong>，夜间或闲置时自动销毁云端 VM，计费瞬间归零（<code>0.00 CU/hr</code>）。</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>🔐 双端口隔离与御三家全协议网关</h3>
      <p>单容器内运行两套物理隔离的 FastAPI 服务：<code>:18091</code> 仅提供管理台，<code>:18092</code> 统一暴露 <strong>OpenAI</strong>（<code>/v1/chat/completions</code>、<code>/v1/responses</code>）、<strong>Anthropic Claude</strong>（<code>/v1/messages</code>，原生兼容 Claude Code）与 <strong>Google Gemini</strong>（<code>/v1beta/models/*:generateContent</code> / <code>:streamGenerateContent</code>）三大协议，支持多 API Key 统一鉴权与模型范围控制。</p>
    </td>
    <td width="50%" valign="top">
      <h3>🖥️ 开箱即用独立桌面版（免 Docker / 免 WSL）</h3>
      <p>基于 <strong>Rust + Tauri 2</strong>，内置独立编译的双端口控制面二进制（<code>colab-llm-server</code>），双击即跑无需 Docker 或 WSL；Google 官方 <code>google-colab-cli</code> 不内置封装，首次运行通过图形化向导从 PyPI 外部隔离下载（支持代理与镜像加速，同时可选连接远程 Docker 节点）。</p>
    </td>
  </tr>
</table>

---

## 🏗️ 系统架构

<div align="center">
  <img src="./docs/assets/architecture.jpg" alt="Colab LLM Panel System Architecture" width="100%" />
</div>

> **零第三方内网穿透**：基于 Google 官方 `google-colab-cli` 建立原生 WebSocket-SSH 持久化复用隧道（`ControlMaster`），直连云端 `llama-server`，免 frp / ngrok / Cloudflare Tunnel，兼顾隐私与稳定吞吐。

---

## 🚀 快速开始

### 方式一：Docker Compose 一键部署服务端（推荐）

```bash
git clone https://github.com/wsyh4567/colab-llm-panel.git
cd colab-llm-panel

cp .env.example .env
# 按需编辑 .env（自定义端口、ADMIN_TOKEN、出网代理 COLAB_HTTP_PROXY 等）

docker compose up -d --build
```

部署完成后直接访问：

| 服务入口 | 默认地址 | 说明 |
| :--- | :--- | :--- |
| **Web 管理控制台** | `http://127.0.0.1:18091` | 数据总览、多账号算力池、模型部署、API 密钥与实时终端 |
| **独立全屏对话工作台** | `http://127.0.0.1:18091/chat?standalone=1` | 支持多模型切换、Markdown/代码高亮、`<think>` 深度思考折叠 |
| **OpenAI 兼容 API 网关** | `http://127.0.0.1:18092/v1` | 纯净推理端口（零管理路由），兼容 Codex / Cherry Studio / OpenAI SDK |

> 💡 **三步上手流程**：
> 1. 打开管理台 → **「算力账号」** → 点击 **OAuth2 登录** 完成 Google 授权，系统自动拉取邮箱、CU 余额与可用显卡；
> 2. 进入 **「模型实例」** → 选择显卡与 Hugging Face GGUF 仓库（支持在线探测仓库内所有 `.gguf` 文件）→ 点击 **部署此模型**；
> 3. 状态变为 **运行中** 后，在 **「API 网关」** 创建密钥并复制 Base URL，即可接入任意 AI 客户端。

---

## 🖥️ 独立桌面版下载（免 Docker · 免 WSL · 六平台自动构建）

前往 **[GitHub Releases 最新版本](https://github.com/wsyh4567/colab-llm-panel/releases/latest)** 下载对应架构的独立安装包，**无需安装 Docker、无需配置 WSL、也无需预装 Python**：

1. **内置控制面引擎**：安装包内直接封装了编译好的 `colab-llm-server` 独立二进制 + 新版控制台前端，启动后自动在 `127.0.0.1:18091` / `18092` 运行；
2. **外部按需下载 Google Colab CLI**：遵循 Google 许可协议，安装包**不封装** Google 依赖；首次打开桌面版会展示透明的图形化引导，支持填写 HTTP 代理 / 国内 PyPI 镜像，一键下载 `google-colab-cli` 到应用独立隔离目录（无系统 Python 时自动拉取轻量 `uv` 运行时）；
3. **双模式切换**：默认「本机独立运行」，同时支持随时在托盘切换到「连接远程 Docker 服务器」（例如局域网 NAS / PVE 节点）。

| 操作系统 | CPU 架构 | 安装包格式 | 便携版（含完整内置引擎） |
| :--- | :--- | :--- | :--- |
| **Windows** | `x86_64` | `.exe` (NSIS) / `.msi` | `windows-x64-portable.zip` |
| **Windows** | `ARM64` | `.exe` (NSIS) | `windows-arm64-portable.zip` |
| **macOS** | `Apple Silicon (ARM64)` | `aarch64.dmg` | `macos-arm64.app.tar.gz` |
| **macOS** | `Intel (x86_64)` | `x64.dmg` | `macos-x64.app.tar.gz` |
| **Linux** | `x86_64` | `.deb` / `.AppImage` | `linux-x64-portable.tar.gz` |
| **Linux** | `ARM64` | `.deb` | `linux-arm64-portable.tar.gz` |

> 所有构建产物均由 [.github/workflows/release-desktop.yml](./.github/workflows/release-desktop.yml) 在 6 个原生平台自动编译并附带 `SHA256SUMS.txt` 校验文件。

---

## ⚡ Colab GPU 规格与推荐模型对照

| GPU 规格 | 显存 | 参考费率 | 默认推荐量化 | 推荐上下文 | 适用场景 |
| :--- | :---: | :---: | :--- | :---: | :--- |
| **`T4`** | 16 GB | ~1.2 CU/时 | `UD-Q2_K_XL` / `Q4_K_M` | `16K – 32K` | 7B–14B 稠密满血或 30B MoE 轻量推理 |
| **`L4`** | 24 GB | ~2.7 CU/时 | `UD-IQ4_XS` / `Q4_K_M` | `32K – 128K` | **性价比主力**：Qwen4-35B-A3B / Qwen3-Coder 30B |
| **`A100`** | 40 / 80 GB | ~5.4 CU/时 | `UD-Q4_K_XL` / `UD-Q8_K_XL` | `64K – 128K` | 30B–70B 高质量高并发推理 |
| **`G4`** | 96 GB Blackwell | ~6.5 CU/时 | `UD-Q8_K_XL` | `128K – 256K` | **旗舰超大显存**：35B Q8 全显存 / DeepSeek-V4.1 / 70B+ |
| **`H100`** | 80 GB | ~11.0 CU/时 | `UD-Q8_K_XL` | `64K – 128K` | 极限吞吐与超快首字延迟 |

---

## 🔌 御三家协议接入示例（OpenAI / Anthropic Claude / Google Gemini）

| 协议家族 | 接口路径 | 鉴权方式 | 典型客户端 |
| :--- | :--- | :--- | :--- |
| **OpenAI** | `/v1/chat/completions`, `/v1/responses`, `/v1/models` | `Authorization: Bearer <key>` | OpenAI SDK、Codex CLI、Cursor、Cherry Studio |
| **Anthropic Claude** | `/v1/messages`, `/v1/messages/count_tokens` | `x-api-key: <key>` 或 `Bearer` | **Claude Code**、Anthropic SDK、Cline、Roo Code |
| **Google Gemini** | `/v1beta/models/{model}:generateContent`, `:streamGenerateContent` | `?key=<key>` 或 `x-goog-api-key` | **Google GenAI SDK**、Gemini CLI、Cherry Studio |

<details open>
<summary><b>OpenAI Python SDK</b></summary>

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://127.0.0.1:18092/v1",
    api_key="sk-colab-your-key",  # 关闭鉴权时可填任意非空字符串
)

resp = client.chat.completions.create(
    model="qwen4-35b-a3b-uncensored-heretic-v2",
    messages=[{"role": "user", "content": "用三句话介绍 MoE 架构的优势"}],
    stream=True,
)
for chunk in resp:
    print(chunk.choices[0].delta.content or "", end="", flush=True)
```

</details>

<details>
<summary><b>Anthropic Claude SDK &amp; Claude Code</b></summary>

```bash
# Claude Code 直连（支持流式输出、思考块与工具调用）
export ANTHROPIC_BASE_URL="http://127.0.0.1:18092"
export ANTHROPIC_API_KEY="sk-colab-your-key"
export ANTHROPIC_MODEL="qwen4-35b-a3b-uncensored-heretic-v2"
claude
```

```python
from anthropic import Anthropic

client = Anthropic(
    base_url="http://127.0.0.1:18092",
    api_key="sk-colab-your-key",
)
msg = client.messages.create(
    model="qwen4-35b-a3b-uncensored-heretic-v2",
    max_tokens=1024,
    messages=[{"role": "user", "content": "Hello from Claude SDK!"}],
)
print(msg.content[0].text)
```

</details>

<details>
<summary><b>Google Gemini REST &amp; Google GenAI SDK</b></summary>

```bash
curl "http://127.0.0.1:18092/v1beta/models/qwen4-35b-a3b-uncensored-heretic-v2:generateContent?key=sk-colab-your-key" \
  -H "Content-Type: application/json" \
  -d '{"contents": [{"role": "user", "parts": [{"text": "Hello Gemini!"}]}]}'
```

```python
from google import genai
from google.genai import types

client = genai.Client(
    api_key="sk-colab-your-key",
    http_options=types.HttpOptions(base_url="http://127.0.0.1:18092"),
)
resp = client.models.generate_content(
    model="qwen4-35b-a3b-uncensored-heretic-v2",
    contents="Hello from Google GenAI SDK!",
)
print(resp.text)
```

</details>

<details>
<summary><b>OpenAI Codex CLI (<code>~/.codex/config.toml</code>)</b></summary>

```toml
model_provider = "colab"
model = "qwen4-35b-a3b-uncensored-heretic-v2"

[model_providers.colab]
name = "Colab LLM Gateway"
base_url = "http://192.168.88.18:18092/v1"
wire_api = "responses"
env_key = "COLAB_API_KEY"
```

</details>

---

## 🗂️ 项目目录结构

```text
colab-llm-panel/
├── backend/                     # FastAPI 双端口异步控制面与 OpenAI 网关
│   ├── main.py                  # 单进程双 ASGI 启动器 (:8091 Admin + :8092 Gateway)
│   ├── controller.py            # 多账号算力池、模型调度、定时启停、SSH 复用与遥测统计
│   ├── admin_api.py             # 管理台 REST API、SSE 日志流、可观测性分析与流式对话
│   └── gateway_api.py           # 独立 OpenAI /v1/* 流式反代与 API Key 鉴权中间件
├── frontend/                    # Vue 3 + Vite + TypeScript + Chart.js 控制台（Vercel/Linear 风格）
├── desktop/                     # Rust + Tauri 2 跨平台轻量桌面客户端源码
├── remote/
│   └── deploy_model.py          # Colab 云端自动化脚本（编译缓存、GGUF 动态解析、llama-server）
├── .github/workflows/
│   └── release-desktop.yml      # Win / macOS / Linux (x64 & ARM64) 六平台自动构建发布
├── Dockerfile                   # 多阶段轻量镜像构建 (~361 MB)
├── docker-compose.yml           # 双端口编排与持久化卷配置
└── colab-llm.sh / .ps1          # 可选纯 CLI 无头驱动脚本
```

---

## 📄 安全与合规声明

- 本项目仅作为 Google 官方 CLI（`google-colab-cli`）与开源推理引擎（`llama.cpp`）的自动化编排与可观测性管理工具。
- 请遵守 Google Colab 服务条款、各开源模型许可证协议及当地法律法规；对外暴露接口时务必开启 **API Key 鉴权** 与 `ADMIN_TOKEN` 保护。

<div align="center">
  <br/>
  <sub>Released under the <a href="./LICENSE">MIT License</a> · Built with FastAPI, Vue 3, Chart.js &amp; Rust Tauri 2</sub>
</div>
