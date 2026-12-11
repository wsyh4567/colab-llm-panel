# Colab LLM Panel (`colab-llm-panel`)

通过 Google 官方 `google-colab-cli` **无头驱动 Google Colab GPU**（支持 **L4 / G4 96GB Blackwell / A100 / T4 / H100**），一套**单容器、双独立端口**的通用 GGUF 大模型部署管理平台与 OpenAI 兼容推理网关。

支持一键部署任意 Hugging Face GGUF 开源/量化模型（内置 Qwen4、Qwen3、Qwen3-Coder、DeepSeek-R1、QwQ、Gemma 4、Mistral、Llama-3.3 等 13 款主流预置仓库），自动编译最新 CUDA 版 `llama.cpp` (`llama-server`)，通过 Colab 原生 WebSocket-SSH 隧道免第三方内网穿透映射到本地，并提供基于 **Naive UI (Vue 3)** 的现代管理后台与独立全屏流式对话工作台。

---

## 核心特性

- **双独立端口严格隔离**：单 Python 进程内并行运行两套隔离 FastAPI ASGI 应用，零 Redis / Nginx / 数据库依赖：
  - **管理台端口**（默认 `18091`）：Naive UI Web 控制台 + `/api/admin/*`（支持可选 `ADMIN_TOKEN` 保护）
  - **OpenAI API 端口**（默认 `18092`）：仅暴露 `/v1/*` 与 `/health`（零管理路由），支持 Bearer API Key 鉴权与流式反代
- **零扣费可用 GPU 自动检测**：直连 Colab 官方 `ccu-info` 接口读取 `eligibleGpus`，自动识别当前账号可用显卡，不可用显卡灰显禁用并标注原因；同时实时展示云端实际运行 GPU、Compute Units 余额与实时小时费率
- **通用 GGUF 模型部署 + 13 款预置 + 在线文件探测**：
  - 下拉预置 `Qwen4` / `Qwen3` / `Qwen3-Coder` / `DeepSeek-R1` / `QwQ` / `Gemma 4` / `Mistral` / `Llama-3.3` 等主流 GGUF 仓库，同时支持直接键入任意 Hugging Face `owner/repo`
  - 内置「探测仓库 GGUF」弹窗，实时列出目标仓库全部 `.gguf` 文件及精确体积；部署脚本内置通用量化智能回退与双分片自动识别
  - 上下文窗口支持 9 档预设（`auto` / `8K` ~ `1M`）与自由输入
- **完整生命周期控制与省钱护栏**：
  - **开始 / 恢复服务**、**暂停转发 (503)**、**暂停并清显存**、**结束服务 (`colab stop`)**、**紧急清空全部会话 (`colab stop --all`)**
  - 支持 **空闲自动释放 GPU**（倒计时无请求自动销毁 VM 停扣费）与 **SSH 隧道一键/断线自动重连**
  - 内置远端 `nvidia-smi` 显存/温度/磁盘/`llama-server.log` 实时遥测
- **独立全屏流式对话工作台 (`/chat` & `/chat?standalone=1`)**：
  - SSE 流式打字机输出、Markdown 表格与代码块高亮、`<think>` 深度思考过程折叠、多轮历史会话持久化、可调 `max_tokens`（默认 `4096`，最高 `32768`）与随时中止生成
- **多阶段轻量 Docker 构建**：构建阶段编译 Vue 3 静态资源，运行阶段仅含 `python:3.13-slim-bookworm` + `google-colab-cli` + `openssh-client`（不含 Node.js，不依赖外网 CDN），通过 Docker Named Volume 持久化 OAuth2 令牌与 SSH 密钥

---

## 快速开始（Docker Compose）

```bash
git clone https://github.com/wsyh4567/colab-llm-panel.git
cd colab-llm-panel

cp .env.example .env
# 按需编辑 .env（修改端口、设置 ADMIN_TOKEN / GATEWAY_API_KEY 或配置出网代理 COLAB_HTTP_PROXY）

docker compose up -d --build
```

启动后访问：
- **Web 管理控制台**：`http://127.0.0.1:18091`
- **独立全屏对话工作台**：`http://127.0.0.1:18091/chat?standalone=1`
- **独立 OpenAI API Base URL**：`http://127.0.0.1:18092/v1`

### 首次使用流程
1. 打开管理台 `http://127.0.0.1:18091`，点击 **「Google OAuth2 登录」**，在浏览器完成授权后将 Authorization Code 粘贴回页面提交。
2. 进入左侧 **「GPU 与模型部署」**，系统会自动检测当前账号可用的 GPU，选择显卡（如 `L4`、`A100` 或 `G4 96GB`）、模型仓库、量化档位与上下文窗口。
3. 点击 **「部署模型」**（切换新显卡时点击 **「切换 GPU 重建并部署」**），在 **「实时日志终端」** 观察远端编译与拉取进度。
4. 状态变为 **「运行中」** 后，即可直接通过 `http://127.0.0.1:18092/v1` 接入任意 OpenAI 客户端（Cherry Studio / Chatbox / OneAPI / OpenAI SDK 等），或打开 `/chat` 开始流式对话。
5. 使用完毕后点击 **「结束服务 (释放 GPU)」** 立即停止 Compute Units 计费。

---

## Colab GPU 自动配置参考

| GPU | 显存 | 默认推荐量化 | 默认上下文 | 适用模型规模参考 |
| :--- | :---: | :--- | :---: | :--- |
| **`T4`** | 16 GB | `UD-Q2_K_XL` / `Q4_K_M` | `16384` | 7B–14B 稠密满血，或 30B MoE 轻量化 |
| **`L4`** | 24 GB | `UD-IQ4_XS` / `Q4_K_M` | `32768` | 24B–35B (MoE/稠密) 4-bit 主力性价比档 |
| **`A100`** | 40 / 80 GB | `UD-Q4_K_XL` / `UD-Q8_K_XL` | `65536` | 30B–70B 高质量高并发推理 |
| **`G4`** | 96 GB Blackwell | `UD-Q8_K_XL` | `131072` | 35B 近无损 Q8 全显存 / 70B 高精度 + 超长上下文 |
| **`H100`** | 80 GB | `UD-Q8_K_XL` | `65536` | 顶级吞吐（费率较高） |

---

## 纯 CLI 驱动方式（可选，Linux / WSL2）

项目同时保留了独立无头 CLI 脚本：

```bash
# Linux / WSL2
./colab-llm.sh auth
./colab-llm.sh up --gpu L4 --repo unsloth/Qwen4-35B-A3B-GGUF
./colab-llm.sh tunnel --port 18080
./colab-llm.sh down
```

Windows PowerShell 可通过 `colab-llm.ps1` 透传到 WSL2（可通过 `$env:WSL_DISTRO` 指定发行版）。

---

## 目录结构

```text
├── backend/
│   ├── main.py          # 双独立端口 Uvicorn 异步启动器 (8091 Admin + 8092 OpenAI Gateway)
│   ├── controller.py    # Colab CLI / OAuth2 / GPU 检测 / 部署 / SSH 隧道 / 空闲停机核心状态机
│   ├── admin_api.py     # 管理台 REST + SSE 日志流 + 流式对话 + 静态前端托管
│   └── gateway_api.py   # 独立 OpenAI 透明流式反向代理网关
├── frontend/            # Vue 3 + Vite + TypeScript + Naive UI + Markdown-it 管理台与 /chat 工作台
├── remote/
│   └── deploy_model.py  # 在 Colab GPU VM 内执行的通用 GGUF 模型部署、硬件适配与启停脚本
├── Dockerfile           # 多阶段构建镜像
├── docker-compose.yml   # 双端口编排与 Named Volume 持久化配置
├── .env.example         # 环境变量配置模板
├── colab-llm.sh         # 纯 CLI 无头驱动脚本
└── colab-llm.ps1        # Windows PowerShell -> WSL2 包装脚本
```

---

## 安全与合规声明

- 本项目仅作为 Google Colab 官方 CLI (`google-colab-cli`) 与开源推理引擎 (`llama.cpp`) 的自动化编排与管理工具。
- 请遵守 Google Colab 服务条款、各开源模型的许可证协议以及当地法律法规，切勿对外公开暴露未鉴权的推理接口。

## License

[MIT](./LICENSE)
