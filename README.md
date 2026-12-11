# Colab Headless GPU LLM Panel (`colab-qwen4-panel`)

通过 Google 官方 `google-colab-cli` **无头驱动 Google Colab GPU**（支持 **L4 / G4 96GB Blackwell / A100 / T4 / H100**），提供一套**单容器、双独立端口**的 Docker 全栈模型部署与 OpenAI 推理网关管理平台。

默认预置 **Qwen4-35B-A3B** 及 13 款主流开源/量化 GGUF 模型仓库，支持自动编译最新 CUDA 版 `llama.cpp` (`llama-server`)、通过内置 WebSocket-SSH 隧道免第三方内网穿透将推理接口映射到本地，并提供基于 **Naive UI (Vue 3)** 的现代管理后台与独立全屏流式对话工作台。

---

## 核心特性

- **双独立端口严格隔离**：单 Python 进程内并行运行两套隔离 FastAPI ASGI 应用，零 Redis / Nginx / 数据库依赖：
  - **管理台端口**（默认 `18091`）：Naive UI Web 控制台 + `/api/admin/*`（支持可选 `ADMIN_TOKEN` 保护）
  - **OpenAI API 端口**（默认 `18092`）：仅暴露 `/v1/*` 与 `/health`（零管理路由），支持 Bearer API Key 鉴权与流式反代
- **零扣费可用 GPU 自动检测**：直连 Colab 官方 `ccu-info` 接口读取 `eligibleGpus`，自动识别当前账号可用显卡，不可用显卡灰显禁用并标注原因；同时实时展示云端实际运行 GPU、Compute Units 余额与实时小时费率
- **13 款主流模型预置 + 自由输入 + GGUF 在线探测**：
  - 预置 `Qwen4-35B-A3B`（原版 / Heretic 无审查版）、`Qwen3-Coder-30B-A3B`、`Qwen3-30B-A3B / 32B / 14B`、`DeepSeek-R1-Distill-Qwen-32B`、`QwQ-32B`、`Gemma-4-26B-A4B / 31B`、`Mistral-Small-3.1-24B`、`Llama-3.3-70B`
  - 支持输入任意 Hugging Face `owner/repo`，并可一键探测仓库内全部 `.gguf` 文件与精确体积；部署脚本内置通用量化智能回退匹配
- **完整服务生命周期与省钱护栏**：
  - **开始 / 恢复服务**、**暂停转发 (503)**、**暂停并清显存**、**结束服务 (`colab stop`)**、**紧急清空全部会话 (`colab stop --all`)**
  - 支持 **空闲自动释放 GPU**（倒计时无请求自动销毁 VM 停扣费）与 **SSH 隧道一键/断线自动重连**
  - 内置远端 `nvidia-smi` 显存/温度/磁盘/`llama-server.log` 实时遥测
- **独立全屏流式对话工作台 (`/chat` & `/chat?standalone=1`)**：
  - SSE 流式打字机输出、Markdown 表格与代码块高亮、`<think>` 深度思考过程折叠、多轮历史会话持久化、可调 `max_tokens`（默认 `4096`，最高 `32768`）与随时中止生成
- **多阶段轻量 Docker 构建**：构建阶段编译 Vue 3 静态资源，运行阶段仅含 `python:3.13-slim-bookworm` + `google-colab-cli` + `openssh-client`（不含 Node.js，不依赖任何外网 CDN），通过 Docker Named Volume 持久化 OAuth2 令牌与 SSH 密钥

---

## 快速开始（Docker Compose）

```bash
git clone https://github.com/wsyh4567/colab-qwen4-panel.git
cd colab-qwen4-panel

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
2. 进入左侧 **「GPU 与模型部署」**，系统会自动检测当前账号可用的 GPU，选择显卡（如 `L4` 或 `G4 96GB`）、模型仓库、量化档位与上下文窗口。
3. 点击 **「部署模型」**（切换新显卡时点击 **「切换 GPU 重建并部署」**），在 **「实时日志终端」** 观察远端编译与拉取进度。
4. 状态变为 **「运行中」** 后，即可直接通过 `http://127.0.0.1:18092/v1` 接入任意 OpenAI 客户端（Cherry Studio / Chatbox / OpenAI SDK 等），或打开 `/chat` 开始流式对话。
5. 使用完毕后点击 **「结束服务 (释放 GPU)」** 立即停止 Compute Units 计费。

---

## Colab GPU 选型参考（以 Qwen4-35B-A3B 为例）

| GPU | 显存 | 默认推荐量化 | 默认上下文 | 特点 |
| :--- | :---: | :--- | :---: | :--- |
| **`L4`** | 24 GB | `UD-IQ4_XS` | `32768` | 性价比高，约 40 t/s，适合日常主力 |
| **`G4`** | 96 GB Blackwell | `UD-Q8_K_XL` | `131072` | 旗舰显存，可将 Q8 主权重与完整 n-gram 表全驻显存 |
| **`A100`** | 40 / 80 GB | `UD-Q4_K_XL` / `UD-Q8_K_XL` | `65536` | 高带宽 HBM，适合高并发推理 |
| **`T4`** | 16 GB | `UD-Q2_K_XL` | `16384` | 低耗入门档，自动卸载部分 MoE 层到内存 |
| **`H100`** | 80 GB | `UD-Q8_K_XL` | `65536` | 顶级算力，费率较高 |

---

## 纯 CLI 驱动方式（可选，Linux / WSL2）

如果你只需要终端脚本而不需要 Web 面板，项目中同时保留了独立 CLI 脚本：

```bash
# Linux / WSL2
./colab-qwen4.sh auth
./colab-qwen4.sh up --gpu L4
./colab-qwen4.sh tunnel --port 18080
./colab-qwen4.sh down
```

Windows PowerShell 可通过 `colab-qwen4.ps1` 透传到 WSL2（可通过 `$env:WSL_DISTRO` 指定发行版）。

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
│   └── deploy_qwen4.py  # 在 Colab GPU VM 内执行的远程部署、硬件适配与启停脚本
├── Dockerfile           # 多阶段构建镜像
├── docker-compose.yml   # 双端口编排与 Named Volume 持久化配置
├── .env.example         # 环境变量配置模板
├── colab-qwen4.sh       # 纯 CLI 无头驱动脚本
└── colab-qwen4.ps1      # Windows PowerShell -> WSL2 包装脚本
```

---

## 安全与合规声明

- 本项目仅作为 Google Colab 官方 CLI (`google-colab-cli`) 与开源推理引擎 (`llama.cpp`) 的自动化编排与管理工具。
- 请遵守 Google Colab 服务条款、各开源模型的许可证协议以及当地法律法规；任何第三方社区微调或去审查模型仅限本地研究与安全对齐评测使用，切勿对外公开暴露未鉴权的推理接口。

## License

[MIT](./LICENSE)
