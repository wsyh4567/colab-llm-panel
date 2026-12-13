use serde::{Deserialize, Serialize};
use std::fs;
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager, RunEvent, State, WebviewUrl, WebviewWindowBuilder};
use url::Url;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn apply_no_window(cmd: &mut Command) {
    #[cfg(target_os = "windows")]
    {
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = cmd;
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ServerBookmark {
    pub id: String,
    pub name: String,
    pub url: String,
    #[serde(default)]
    pub admin_token: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DesktopConfig {
    #[serde(default = "default_mode")]
    pub mode: String, // "local" | "remote"
    #[serde(default = "default_admin_port")]
    pub admin_port: u16,
    #[serde(default = "default_api_port")]
    pub api_port: u16,
    #[serde(default)]
    pub lan_access: bool,
    #[serde(default)]
    pub proxy_url: String,
    #[serde(default)]
    pub pypi_index: String,
    #[serde(default)]
    pub servers: Vec<ServerBookmark>,
    #[serde(default)]
    pub active_server_url: String,
    #[serde(default = "default_true")]
    pub auto_connect: bool,
    #[serde(default = "default_lang")]
    pub lang: String,
}

fn default_mode() -> String {
    "local".to_string()
}
fn default_admin_port() -> u16 {
    18091
}
fn default_api_port() -> u16 {
    18092
}
fn default_true() -> bool {
    true
}
fn default_lang() -> String {
    "zh".to_string()
}

impl Default for DesktopConfig {
    fn default() -> Self {
        Self {
            mode: default_mode(),
            admin_port: default_admin_port(),
            api_port: default_api_port(),
            lan_access: false,
            proxy_url: String::new(),
            pypi_index: String::new(),
            servers: vec![ServerBookmark {
                id: "remote_example".to_string(),
                name: "远程 Docker 面板".to_string(),
                url: "http://192.168.88.18:18091".to_string(),
                admin_token: String::new(),
            }],
            active_server_url: String::new(),
            auto_connect: true,
            lang: "zh".to_string(),
        }
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct EnvCheckResult {
    pub os: String,
    pub arch: String,
    pub data_dir: String,
    pub sidecar_found: bool,
    pub sidecar_path: String,
    pub openssh_found: bool,
    pub openssh_path: String,
    pub colab_cli_installed: bool,
    pub colab_cli_managed: bool,
    pub colab_cli_path: String,
    pub colab_cli_version: String,
    pub system_python_found: bool,
    pub uv_found: bool,
    pub backend_running: bool,
    pub local_admin_url: String,
    pub local_api_url: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct InstallCliResult {
    pub ok: bool,
    pub version: String,
    pub colab_path: String,
    pub message: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct ServerProbeResult {
    pub reachable: bool,
    pub latency_ms: u64,
    pub admin_token_required: bool,
    pub authenticated_accounts: usize,
    pub total_accounts: usize,
    pub cu_balance: Option<f64>,
    pub running_models: usize,
    pub total_models: usize,
    pub error: String,
}

struct AppState {
    launcher_url: Mutex<Option<Url>>,
    current_server: Mutex<String>,
    sidecar_child: Mutex<Option<Child>>,
}

fn app_data_root(app: &AppHandle) -> Result<PathBuf, String> {
    let dir = app
        .path()
        .app_data_dir()
        .map_err(|e| format!("无法获取应用数据目录: {e}"))?;
    fs::create_dir_all(&dir).map_err(|e| format!("无法创建应用数据目录: {e}"))?;
    Ok(dir)
}

fn config_file_path(app: &AppHandle) -> Result<PathBuf, String> {
    let dir = app
        .path()
        .app_config_dir()
        .map_err(|e| format!("无法获取配置目录: {e}"))?;
    fs::create_dir_all(&dir).map_err(|e| format!("无法创建配置目录: {e}"))?;
    Ok(dir.join("desktop_config.json"))
}

fn managed_venv_dir(app: &AppHandle) -> Result<PathBuf, String> {
    Ok(app_data_root(app)?.join("colab-cli-env"))
}

fn managed_tools_dir(app: &AppHandle) -> Result<PathBuf, String> {
    let dir = app_data_root(app)?.join("tools");
    fs::create_dir_all(&dir).map_err(|e| format!("无法创建工具目录: {e}"))?;
    Ok(dir)
}

fn managed_colab_bin(venv_dir: &Path) -> PathBuf {
    #[cfg(target_os = "windows")]
    {
        venv_dir.join("Scripts").join("colab.exe")
    }
    #[cfg(not(target_os = "windows"))]
    {
        venv_dir.join("bin").join("colab")
    }
}

fn managed_venv_python(venv_dir: &Path) -> PathBuf {
    #[cfg(target_os = "windows")]
    {
        venv_dir.join("Scripts").join("python.exe")
    }
    #[cfg(not(target_os = "windows"))]
    {
        venv_dir.join("bin").join("python")
    }
}

fn find_in_path(names: &[&str]) -> Option<PathBuf> {
    let path_var = std::env::var_os("PATH")?;
    for dir in std::env::split_paths(&path_var) {
        for name in names {
            let cand = dir.join(name);
            if cand.is_file() {
                return Some(cand);
            }
        }
    }
    None
}

fn find_openssh() -> Option<PathBuf> {
    #[cfg(target_os = "windows")]
    {
        if let Some(p) = find_in_path(&["ssh.exe"]) {
            return Some(p);
        }
        let sys = PathBuf::from(r"C:\Windows\System32\OpenSSH\ssh.exe");
        if sys.is_file() {
            return Some(sys);
        }
        None
    }
    #[cfg(not(target_os = "windows"))]
    {
        find_in_path(&["ssh"])
    }
}

fn find_system_python() -> Option<PathBuf> {
    #[cfg(target_os = "windows")]
    let candidates: &[&str] = &["python.exe", "python3.exe"];
    #[cfg(not(target_os = "windows"))]
    let candidates: &[&str] = &["python3", "python"];

    for name in candidates {
        if let Some(py) = find_in_path(&[name]) {
            let mut cmd = Command::new(&py);
            cmd.args([
                "-c",
                "import sys, venv; sys.exit(0 if sys.version_info >= (3, 10) else 1)",
            ]);
            apply_no_window(&mut cmd);
            if let Ok(st) = cmd.status() {
                if st.success() {
                    return Some(py);
                }
            }
        }
    }
    None
}

fn find_uv(app: &AppHandle) -> Option<PathBuf> {
    #[cfg(target_os = "windows")]
    let bin_name = "uv.exe";
    #[cfg(not(target_os = "windows"))]
    let bin_name = "uv";

    if let Ok(tools) = managed_tools_dir(app) {
        let local = tools.join(bin_name);
        if local.is_file() {
            return Some(local);
        }
    }
    find_in_path(&[bin_name])
}

fn find_colab_cli(app: &AppHandle) -> (Option<PathBuf>, bool) {
    if let Ok(venv) = managed_venv_dir(app) {
        let managed = managed_colab_bin(&venv);
        if managed.is_file() {
            return (Some(managed), true);
        }
    }
    #[cfg(target_os = "windows")]
    let sys_names: &[&str] = &["colab.exe"];
    #[cfg(not(target_os = "windows"))]
    let sys_names: &[&str] = &["colab"];

    if let Some(sys) = find_in_path(sys_names) {
        return (Some(sys), false);
    }
    (None, false)
}

fn read_colab_version(bin: &Path) -> String {
    let mut cmd = Command::new(bin);
    cmd.arg("--version");
    apply_no_window(&mut cmd);
    match cmd.output() {
        Ok(out) if out.status.success() => {
            let s = String::from_utf8_lossy(&out.stdout).trim().to_string();
            if s.is_empty() {
                String::from_utf8_lossy(&out.stderr).trim().to_string()
            } else {
                s
            }
        }
        _ => "installed".to_string(),
    }
}

fn find_sidecar_binary() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let dir = exe.parent()?;

    #[cfg(target_os = "windows")]
    let primary = "colab-llm-server.exe";
    #[cfg(not(target_os = "windows"))]
    let primary = "colab-llm-server";

    let direct = dir.join(primary);
    if direct.is_file() {
        return Some(direct);
    }

    // Fallback: target-tripled name during `cargo run` / dev testing
    if let Ok(entries) = fs::read_dir(dir) {
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            if name.starts_with("colab-llm-server") && entry.path().is_file() {
                return Some(entry.path());
            }
        }
    }

    // Fallback: binaries/ sibling in dev workspace
    let dev_bins = dir
        .parent()
        .and_then(|p| p.parent())
        .map(|p| p.join("binaries"));
    if let Some(bdir) = dev_bins {
        if let Ok(entries) = fs::read_dir(bdir) {
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().to_string();
                if name.starts_with("colab-llm-server") && entry.path().is_file() {
                    return Some(entry.path());
                }
            }
        }
    }
    None
}

fn normalize_url(raw: &str) -> Result<Url, String> {
    let trimmed = raw.trim().trim_end_matches('/');
    if trimmed.is_empty() {
        return Err("服务器地址不能为空".to_string());
    }
    let with_scheme = if trimmed.starts_with("http://") || trimmed.starts_with("https://") {
        trimmed.to_string()
    } else {
        format!("http://{trimmed}")
    };
    let parsed = Url::parse(&with_scheme).map_err(|e| format!("无效的服务器地址: {e}"))?;
    match parsed.scheme() {
        "http" | "https" => Ok(parsed),
        _ => Err("仅支持 http:// 或 https:// 协议".to_string()),
    }
}

fn read_config_from_disk(app: &AppHandle) -> DesktopConfig {
    if let Ok(path) = config_file_path(app) {
        if let Ok(text) = fs::read_to_string(path) {
            if let Ok(cfg) = serde_json::from_str::<DesktopConfig>(&text) {
                return cfg;
            }
        }
    }
    DesktopConfig::default()
}

fn write_config_to_disk(app: &AppHandle, cfg: &DesktopConfig) -> Result<(), String> {
    let path = config_file_path(app)?;
    let text = serde_json::to_string_pretty(cfg).map_err(|e| format!("序列化配置失败: {e}"))?;
    fs::write(path, text).map_err(|e| format!("写入配置失败: {e}"))
}

fn stop_sidecar_inner(app: &AppHandle) {
    let state = app.state::<AppState>();
    let mut guard = match state.sidecar_child.lock() {
        Ok(g) => g,
        Err(_) => return,
    };
    if let Some(mut child) = guard.take() {
        let _ = child.kill();
        let _ = child.wait();
    }
}

async fn check_http_ready(url: &str) -> bool {
    let client = match reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_millis(800))
        .build()
    {
        Ok(c) => c,
        Err(_) => return false,
    };
    match client.get(url).send().await {
        Ok(r) => r.status().is_success(),
        Err(_) => false,
    }
}

fn emit_log(app: &AppHandle, line: &str) {
    let _ = app.emit("setup-log", line.to_string());
}

fn emit_step(app: &AppHandle, step: u8, label: &str) {
    let _ = app.emit(
        "setup-step",
        serde_json::json!({ "step": step, "label": label }),
    );
}

fn run_streaming_command(
    app: &AppHandle,
    mut cmd: Command,
    step_desc: &str,
) -> Result<(), String> {
    apply_no_window(&mut cmd);
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped());
    let mut child = cmd
        .spawn()
        .map_err(|e| format!("{step_desc} 启动失败: {e}"))?;

    let stdout = child.stdout.take();
    let stderr = child.stderr.take();
    let app_out = app.clone();
    let app_err = app.clone();

    let t_out = std::thread::spawn(move || {
        if let Some(out) = stdout {
            for line in BufReader::new(out).lines().flatten() {
                if !line.trim().is_empty() {
                    emit_log(&app_out, &line);
                }
            }
        }
    });
    let t_err = std::thread::spawn(move || {
        if let Some(err) = stderr {
            for line in BufReader::new(err).lines().flatten() {
                if !line.trim().is_empty() {
                    emit_log(&app_err, &line);
                }
            }
        }
    });

    let status = child
        .wait()
        .map_err(|e| format!("{step_desc} 等待退出失败: {e}"))?;
    let _ = t_out.join();
    let _ = t_err.join();

    if !status.success() {
        return Err(format!("{step_desc} 失败 (exit code {:?})", status.code()));
    }
    Ok(())
}

fn uv_release_asset() -> Result<(&'static str, &'static str), String> {
    let os = std::env::consts::OS;
    let arch = std::env::consts::ARCH;
    match (os, arch) {
        ("windows", "x86_64") => Ok(("uv-x86_64-pc-windows-msvc.zip", "uv.exe")),
        ("windows", "aarch64") => Ok(("uv-aarch64-pc-windows-msvc.zip", "uv.exe")),
        ("macos", "aarch64") => Ok(("uv-aarch64-apple-darwin.tar.gz", "uv")),
        ("macos", "x86_64") => Ok(("uv-x86_64-apple-darwin.tar.gz", "uv")),
        ("linux", "x86_64") => Ok(("uv-x86_64-unknown-linux-gnu.tar.gz", "uv")),
        ("linux", "aarch64") => Ok(("uv-aarch64-unknown-linux-gnu.tar.gz", "uv")),
        _ => Err(format!("不支持自动拉取 uv 的平台: {os}/{arch}")),
    }
}

fn find_file_recursive(dir: &Path, filename: &str) -> Option<PathBuf> {
    let entries = fs::read_dir(dir).ok()?;
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_file() {
            if path
                .file_name()
                .map(|n| n.to_string_lossy().eq_ignore_ascii_case(filename))
                .unwrap_or(false)
            {
                return Some(path);
            }
        } else if path.is_dir() {
            if let Some(found) = find_file_recursive(&path, filename) {
                return Some(found);
            }
        }
    }
    None
}

async fn download_managed_uv(app: &AppHandle, proxy_url: &str) -> Result<PathBuf, String> {
    let (asset_name, bin_name) = uv_release_asset()?;
    let url = format!("https://github.com/astral-sh/uv/releases/latest/download/{asset_name}");
    emit_log(app, &format!("未检测到本机 Python 3.10+，正在下载轻量运行时管理器 uv: {url}"));

    let mut builder = reqwest::Client::builder().timeout(Duration::from_secs(120));
    if !proxy_url.trim().is_empty() {
        let proxy = reqwest::Proxy::all(proxy_url.trim())
            .map_err(|e| format!("代理地址无效 ({proxy_url}): {e}"))?;
        builder = builder.proxy(proxy);
    }
    let client = builder.build().map_err(|e| format!("初始化下载客户端失败: {e}"))?;
    let resp = client
        .get(&url)
        .header("User-Agent", "colab-llm-panel/2.2")
        .send()
        .await
        .map_err(|e| format!("下载 uv 失败（如在国内网络请先在上方填写 HTTP 代理）: {e}"))?;

    if !resp.status().is_success() {
        return Err(format!("下载 uv 失败，HTTP 状态码 {}", resp.status()));
    }
    let bytes = resp
        .bytes()
        .await
        .map_err(|e| format!("读取 uv 下载流失败: {e}"))?;

    let tools_dir = managed_tools_dir(app)?;
    let archive_path = tools_dir.join(asset_name);
    let unpack_dir = tools_dir.join("_unpack_uv");
    let _ = fs::remove_dir_all(&unpack_dir);
    fs::create_dir_all(&unpack_dir).map_err(|e| format!("创建解压目录失败: {e}"))?;
    fs::write(&archive_path, &bytes).map_err(|e| format!("保存 uv 安装包失败: {e}"))?;

    emit_log(app, "下载完成，正在解压 uv...");
    let mut tar_cmd = Command::new("tar");
    tar_cmd.args([
        "-xf",
        &archive_path.to_string_lossy(),
        "-C",
        &unpack_dir.to_string_lossy(),
    ]);
    run_streaming_command(app, tar_cmd, "解压 uv")?;

    let extracted = find_file_recursive(&unpack_dir, bin_name)
        .ok_or_else(|| format!("解压后未找到 {bin_name}"))?;
    let dest = tools_dir.join(bin_name);
    fs::copy(&extracted, &dest).map_err(|e| format!("部署 uv 失败: {e}"))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = fs::set_permissions(&dest, fs::Permissions::from_mode(0o755));
    }
    let _ = fs::remove_file(&archive_path);
    let _ = fs::remove_dir_all(&unpack_dir);
    emit_log(app, &format!("uv 运行时准备就绪: {}", dest.display()));
    Ok(dest)
}

#[tauri::command]
fn load_config(app: AppHandle) -> DesktopConfig {
    read_config_from_disk(&app)
}

#[tauri::command]
fn save_config(app: AppHandle, cfg: DesktopConfig) -> Result<(), String> {
    write_config_to_disk(&app, &cfg)
}

#[tauri::command]
async fn check_local_environment(app: AppHandle) -> EnvCheckResult {
    let cfg = read_config_from_disk(&app);
    let data_dir = app_data_root(&app)
        .map(|p| p.join("data").to_string_lossy().to_string())
        .unwrap_or_default();
    let sidecar = find_sidecar_binary();
    let openssh = find_openssh();
    let (colab_opt, colab_managed) = find_colab_cli(&app);
    let colab_ver = colab_opt
        .as_ref()
        .map(|p| read_colab_version(p))
        .unwrap_or_default();
    let sys_py = find_system_python().is_some();
    let uv_ok = find_uv(&app).is_some();

    let local_admin_url = format!("http://127.0.0.1:{}", cfg.admin_port);
    let local_api_url = format!("http://127.0.0.1:{}/v1", cfg.api_port);
    let health_url = format!("{local_admin_url}/api/admin/auth-mode");
    let backend_running = check_http_ready(&health_url).await;

    EnvCheckResult {
        os: std::env::consts::OS.to_string(),
        arch: std::env::consts::ARCH.to_string(),
        data_dir,
        sidecar_found: sidecar.is_some(),
        sidecar_path: sidecar
            .map(|p| p.to_string_lossy().to_string())
            .unwrap_or_default(),
        openssh_found: openssh.is_some(),
        openssh_path: openssh
            .map(|p| p.to_string_lossy().to_string())
            .unwrap_or_default(),
        colab_cli_installed: colab_opt.is_some(),
        colab_cli_managed: colab_managed,
        colab_cli_path: colab_opt
            .map(|p| p.to_string_lossy().to_string())
            .unwrap_or_default(),
        colab_cli_version: colab_ver,
        system_python_found: sys_py,
        uv_found: uv_ok,
        backend_running,
        local_admin_url,
        local_api_url,
    }
}

#[tauri::command]
async fn install_colab_cli(
    app: AppHandle,
    proxy_url: String,
    pypi_index: String,
    reinstall: bool,
) -> Result<InstallCliResult, String> {
    // Persist user's proxy & mirror settings right away
    let mut cfg = read_config_from_disk(&app);
    cfg.proxy_url = proxy_url.trim().to_string();
    cfg.pypi_index = pypi_index.trim().to_string();
    let _ = write_config_to_disk(&app, &cfg);

    let venv_dir = managed_venv_dir(&app)?;
    if reinstall && venv_dir.exists() {
        emit_log(&app, "正在清理旧的隔离环境...");
        let _ = fs::remove_dir_all(&venv_dir);
    }

    emit_step(&app, 1, "检测并准备独立 Python 运行时");
    let uv_bin = if let Some(u) = find_uv(&app) {
        Some(u)
    } else if find_system_python().is_none() {
        Some(download_managed_uv(&app, &proxy_url).await?)
    } else {
        None
    };

    let app_clone = app.clone();
    let proxy_clone = proxy_url.trim().to_string();
    let index_clone = pypi_index.trim().to_string();
    let venv_clone = venv_dir.clone();

    let (colab_path, version) = tauri::async_runtime::spawn_blocking(move || -> Result<(PathBuf, String), String> {
        let apply_proxy_env = |cmd: &mut Command| {
            if !proxy_clone.is_empty() {
                cmd.env("HTTP_PROXY", &proxy_clone)
                    .env("HTTPS_PROXY", &proxy_clone)
                    .env("http_proxy", &proxy_clone)
                    .env("https_proxy", &proxy_clone);
            }
        };

        if let Some(uv) = uv_bin {
            emit_step(&app_clone, 2, "使用 uv 创建独立隔离环境 (Python 3.13)");
            emit_log(&app_clone, &format!("$ {} venv --python 3.13 {}", uv.display(), venv_clone.display()));
            let mut venv_cmd = Command::new(&uv);
            venv_cmd.args(["venv", "--python", "3.13", "--clear", &venv_clone.to_string_lossy()]);
            apply_proxy_env(&mut venv_cmd);
            run_streaming_command(&app_clone, venv_cmd, "创建隔离环境")?;

            emit_step(&app_clone, 3, "从 PyPI 下载安装 google-colab-cli 外部依赖");
            let vpy = managed_venv_python(&venv_clone);
            let mut pip_cmd = Command::new(&uv);
            pip_cmd.args([
                "pip",
                "install",
                "--python",
                &vpy.to_string_lossy(),
                "--upgrade",
                "google-colab-cli",
                "jupyter-kernel-client<1.0",
                "keyrings.alt",
            ]);
            if !index_clone.is_empty() {
                pip_cmd.args(["--index-url", &index_clone]);
            }
            apply_proxy_env(&mut pip_cmd);
            emit_log(&app_clone, "正在下载 google-colab-cli + jupyter-kernel-client + keyrings.alt ...");
            run_streaming_command(&app_clone, pip_cmd, "安装 google-colab-cli")?;
        } else {
            let sys_py = find_system_python().ok_or_else(|| "未检测到可用的 Python 3.10+".to_string())?;
            emit_step(&app_clone, 2, "创建独立 Python 虚拟环境");
            emit_log(&app_clone, &format!("$ {} -m venv {}", sys_py.display(), venv_clone.display()));
            let mut venv_cmd = Command::new(&sys_py);
            venv_cmd.args(["-m", "venv", &venv_clone.to_string_lossy()]);
            run_streaming_command(&app_clone, venv_cmd, "创建 Python venv")?;

            emit_step(&app_clone, 3, "从 PyPI 下载安装 google-colab-cli 外部依赖");
            let vpy = managed_venv_python(&venv_clone);
            let mut pip_cmd = Command::new(&vpy);
            pip_cmd.args([
                "-m",
                "pip",
                "install",
                "--upgrade",
                "--disable-pip-version-check",
                "google-colab-cli",
                "jupyter-kernel-client<1.0",
                "keyrings.alt",
            ]);
            if !index_clone.is_empty() {
                pip_cmd.args(["-i", &index_clone]);
            }
            apply_proxy_env(&mut pip_cmd);
            emit_log(&app_clone, "正在通过 pip 下载 google-colab-cli + jupyter-kernel-client + keyrings.alt ...");
            run_streaming_command(&app_clone, pip_cmd, "pip 安装 google-colab-cli")?;
        }

        emit_step(&app_clone, 4, "校验外部依赖可用性");
        let colab_bin = managed_colab_bin(&venv_clone);
        if !colab_bin.is_file() {
            return Err(format!("安装完成但未找到可执行文件: {}", colab_bin.display()));
        }
        let ver = read_colab_version(&colab_bin);
        emit_log(&app_clone, &format!("安装成功！检测到版本: {ver}"));
        Ok((colab_bin, ver))
    })
    .await
    .map_err(|e| format!("安装任务异常中止: {e}"))??;

    Ok(InstallCliResult {
        ok: true,
        version,
        colab_path: colab_path.to_string_lossy().to_string(),
        message: "Google Colab CLI 外部依赖已就绪".to_string(),
    })
}

#[tauri::command]
fn uninstall_colab_cli(app: AppHandle) -> Result<(), String> {
    stop_sidecar_inner(&app);
    let venv_dir = managed_venv_dir(&app)?;
    if venv_dir.exists() {
        fs::remove_dir_all(&venv_dir).map_err(|e| format!("移除外部依赖失败: {e}"))?;
    }
    Ok(())
}

#[tauri::command]
async fn start_local_backend(
    app: AppHandle,
    state: State<'_, AppState>,
    navigate: bool,
) -> Result<String, String> {
    let cfg = read_config_from_disk(&app);
    let admin_url = format!("http://127.0.0.1:{}", cfg.admin_port);
    let health_url = format!("{admin_url}/api/admin/auth-mode");

    if !check_http_ready(&health_url).await {
        let sidecar_path = find_sidecar_binary().ok_or_else(|| {
            "未找到内置控制面二进制 colab-llm-server，请重新下载完整桌面安装包。".to_string()
        })?;
        let data_dir = app_data_root(&app)?.join("data");
        fs::create_dir_all(&data_dir).map_err(|e| format!("创建数据目录失败: {e}"))?;

        let (colab_opt, _) = find_colab_cli(&app);
        let api_host = if cfg.lan_access { "0.0.0.0" } else { "127.0.0.1" };
        let admin_host = if cfg.lan_access { "0.0.0.0" } else { "127.0.0.1" };

        let mut cmd = Command::new(&sidecar_path);
        cmd.env("DATA_DIR", &data_dir)
            .env("ADMIN_HOST", admin_host)
            .env("ADMIN_PORT", cfg.admin_port.to_string())
            .env("API_HOST", api_host)
            .env("API_PORT", cfg.api_port.to_string())
            .stdout(Stdio::null())
            .stderr(Stdio::piped());

        if let Some(cb) = colab_opt {
            cmd.env("COLAB_BIN", cb);
        }
        if !cfg.proxy_url.trim().is_empty() {
            let p = cfg.proxy_url.trim();
            cmd.env("COLAB_HTTP_PROXY", p)
                .env("HTTP_PROXY", p)
                .env("HTTPS_PROXY", p)
                .env("http_proxy", p)
                .env("https_proxy", p);
        }
        apply_no_window(&mut cmd);

        stop_sidecar_inner(&app);
        let child = cmd
            .spawn()
            .map_err(|e| format!("启动内置控制面失败 ({}): {e}", sidecar_path.display()))?;
        if let Ok(mut guard) = state.sidecar_child.lock() {
            *guard = Some(child);
        }

        // Wait up to 25 seconds for local Uvicorn server to become healthy
        let deadline = Instant::now() + Duration::from_secs(25);
        loop {
            if check_http_ready(&health_url).await {
                break;
            }
            // Check if child exited prematurely
            let exited_err: Option<String> = {
                if let Ok(mut guard) = state.sidecar_child.lock() {
                    if let Some(ch) = guard.as_mut() {
                        match ch.try_wait() {
                            Ok(Some(st)) => {
                                let mut err_msg = format!("内置控制面意外退出 ({st})");
                                if let Some(mut se) = ch.stderr.take() {
                                    let mut buf = String::new();
                                    let _ = std::io::Read::read_to_string(&mut se, &mut buf);
                                    if !buf.trim().is_empty() {
                                        let tail: String = buf
                                            .lines()
                                            .rev()
                                            .take(6)
                                            .collect::<Vec<_>>()
                                            .into_iter()
                                            .rev()
                                            .collect::<Vec<_>>()
                                            .join("\n");
                                        err_msg = format!("{err_msg}:\n{tail}");
                                    }
                                }
                                *guard = None;
                                Some(err_msg)
                            }
                            _ => None,
                        }
                    } else {
                        None
                    }
                } else {
                    None
                }
            };
            if let Some(err) = exited_err {
                return Err(err);
            }
            if Instant::now() >= deadline {
                return Err(format!("等待本地控制面启动超时 ({admin_url})"));
            }
            std::thread::sleep(Duration::from_millis(300));
        }
    }

    if let Ok(mut cur) = state.current_server.lock() {
        *cur = admin_url.clone();
    }

    if navigate {
        let parsed = Url::parse(&admin_url).map_err(|e| e.to_string())?;
        if let Some(win) = app.get_webview_window("main") {
            let _ = win.set_title("Colab LLM Panel — 本机独立模式");
            win.navigate(parsed).map_err(|e| format!("窗口跳转失败: {e}"))?;
            let _ = win.show();
            let _ = win.set_focus();
        }
    }

    Ok(admin_url)
}

#[tauri::command]
fn stop_local_backend(app: AppHandle) -> Result<(), String> {
    stop_sidecar_inner(&app);
    Ok(())
}

#[tauri::command]
async fn probe_server(url: String, admin_token: String) -> ServerProbeResult {
    let base = match normalize_url(&url) {
        Ok(u) => u,
        Err(err) => {
            return ServerProbeResult {
                reachable: false,
                latency_ms: 0,
                admin_token_required: false,
                authenticated_accounts: 0,
                total_accounts: 0,
                cu_balance: None,
                running_models: 0,
                total_models: 0,
                error: err,
            };
        }
    };

    let client = match reqwest::Client::builder()
        .timeout(Duration::from_secs(5))
        .build()
    {
        Ok(c) => c,
        Err(e) => {
            return ServerProbeResult {
                reachable: false,
                latency_ms: 0,
                admin_token_required: false,
                authenticated_accounts: 0,
                total_accounts: 0,
                cu_balance: None,
                running_models: 0,
                total_models: 0,
                error: e.to_string(),
            };
        }
    };

    let base_str = base.as_str().trim_end_matches('/');
    let t0 = Instant::now();
    let auth_url = format!("{base_str}/api/admin/auth-mode");
    let auth_resp = match client.get(&auth_url).send().await {
        Ok(r) => r,
        Err(e) => {
            return ServerProbeResult {
                reachable: false,
                latency_ms: t0.elapsed().as_millis() as u64,
                admin_token_required: false,
                authenticated_accounts: 0,
                total_accounts: 0,
                cu_balance: None,
                running_models: 0,
                total_models: 0,
                error: format!("无法连接服务器: {e}"),
            };
        }
    };

    let latency_ms = t0.elapsed().as_millis() as u64;
    if !auth_resp.status().is_success() {
        return ServerProbeResult {
            reachable: false,
            latency_ms,
            admin_token_required: false,
            authenticated_accounts: 0,
            total_accounts: 0,
            cu_balance: None,
            running_models: 0,
            total_models: 0,
            error: format!("服务器返回 HTTP {}", auth_resp.status().as_u16()),
        };
    }

    let auth_json: serde_json::Value = auth_resp.json().await.unwrap_or_default();
    let admin_token_required = auth_json
        .get("admin_token_required")
        .and_then(|v| v.as_bool())
        .unwrap_or(false);

    let status_url = format!("{base_str}/api/admin/status");
    let mut req = client.get(&status_url);
    if !admin_token.trim().is_empty() {
        req = req.header("X-Admin-Token", admin_token.trim());
    }

    let mut authenticated_accounts = 0usize;
    let mut total_accounts = 0usize;
    let mut cu_balance = None;
    let mut running_models = 0usize;
    let mut total_models = 0usize;

    if let Ok(sr) = req.send().await {
        if sr.status().is_success() {
            if let Ok(sj) = sr.json::<serde_json::Value>().await {
                cu_balance = sj.pointer("/state/cu_balance").and_then(|v| v.as_f64());
                if let Some(accts) = sj.get("accounts").and_then(|v| v.as_array()) {
                    total_accounts = accts.len();
                    authenticated_accounts = accts
                        .iter()
                        .filter(|a| {
                            a.pointer("/runtime/authenticated")
                                .and_then(|v| v.as_bool())
                                .unwrap_or(false)
                        })
                        .count();
                }
                if let Some(insts) = sj.get("instances").and_then(|v| v.as_array()) {
                    total_models = insts.len();
                    running_models = insts
                        .iter()
                        .filter(|i| {
                            i.pointer("/runtime/service_accepting_traffic")
                                .and_then(|v| v.as_bool())
                                .unwrap_or(false)
                        })
                        .count();
                }
            }
        }
    }

    ServerProbeResult {
        reachable: true,
        latency_ms,
        admin_token_required,
        authenticated_accounts,
        total_accounts,
        cu_balance,
        running_models,
        total_models,
        error: String::new(),
    }
}

#[tauri::command]
fn connect_server(
    app: AppHandle,
    state: State<'_, AppState>,
    url: String,
    admin_token: String,
) -> Result<(), String> {
    let parsed = normalize_url(&url)?;
    let clean_url = parsed.as_str().trim_end_matches('/').to_string();

    if let Ok(mut cur) = state.current_server.lock() {
        *cur = clean_url.clone();
    }

    let mut cfg = read_config_from_disk(&app);
    cfg.mode = "remote".to_string();
    cfg.active_server_url = clean_url.clone();
    if let Some(existing) = cfg
        .servers
        .iter_mut()
        .find(|s| s.url.trim_end_matches('/') == clean_url)
    {
        if !admin_token.trim().is_empty() {
            existing.admin_token = admin_token.trim().to_string();
        }
    } else {
        let host = parsed.host_str().unwrap_or("Server");
        cfg.servers.insert(
            0,
            ServerBookmark {
                id: format!("srv_{}", host.replace('.', "_")),
                name: format!("远程控制台 ({host})"),
                url: clean_url,
                admin_token: admin_token.trim().to_string(),
            },
        );
    }
    let _ = write_config_to_disk(&app, &cfg);

    if let Some(win) = app.get_webview_window("main") {
        let _ = win.set_title(&format!(
            "Colab LLM Panel — {}",
            parsed.host_str().unwrap_or("")
        ));
        win.navigate(parsed)
            .map_err(|e| format!("窗口跳转失败: {e}"))?;
        let _ = win.show();
        let _ = win.set_focus();
    }
    Ok(())
}

#[tauri::command]
fn open_chat_window(app: AppHandle, url: String) -> Result<(), String> {
    let base = normalize_url(&url)?;
    let chat_str = format!("{}/chat?standalone=1", base.as_str().trim_end_matches('/'));
    let chat_url = Url::parse(&chat_str).map_err(|e| e.to_string())?;

    if let Some(existing) = app.get_webview_window("chat") {
        let _ = existing.navigate(chat_url);
        let _ = existing.show();
        let _ = existing.set_focus();
        return Ok(());
    }

    WebviewWindowBuilder::new(&app, "chat", WebviewUrl::External(chat_url))
        .title("Colab LLM Panel — 在线对话")
        .inner_size(1120.0, 760.0)
        .min_inner_size(720.0, 520.0)
        .center()
        .build()
        .map_err(|e| format!("打开独立对话窗口失败: {e}"))?;
    Ok(())
}

fn navigate_back_to_launcher(app: &AppHandle) {
    let state = app.state::<AppState>();
    let target = state.launcher_url.lock().ok().and_then(|g| g.clone());
    if let (Some(win), Some(mut url)) = (app.get_webview_window("main"), target) {
        url.set_query(Some("manual=1"));
        let _ = win.set_title("Colab LLM Panel — 启动器与环境设置");
        let _ = win.navigate(url);
        let _ = win.show();
        let _ = win.set_focus();
    }
}

pub fn run() {
    let app = tauri::Builder::default()
        .manage(AppState {
            launcher_url: Mutex::new(None),
            current_server: Mutex::new(String::new()),
            sidecar_child: Mutex::new(None),
        })
        .setup(|app| {
            let handle = app.handle().clone();
            if let Some(win) = app.get_webview_window("main") {
                if let Ok(u) = win.url() {
                    if let Ok(mut guard) = app.state::<AppState>().launcher_url.lock() {
                        *guard = Some(u);
                    }
                }
            }

            let show_i = MenuItem::with_id(app, "show", "显示主窗口 / Show", true, None::<&str>)?;
            let launcher_i = MenuItem::with_id(
                app,
                "open_launcher",
                "环境设置与切换模式 / Setup & Servers",
                true,
                None::<&str>,
            )?;
            let chat_i = MenuItem::with_id(
                app,
                "open_chat",
                "独立对话窗口 / Chat Window",
                true,
                None::<&str>,
            )?;
            let reload_i = MenuItem::with_id(app, "reload", "刷新页面 / Reload", true, None::<&str>)?;
            let sep = PredefinedMenuItem::separator(app)?;
            let quit_i = MenuItem::with_id(app, "quit", "退出并停止本地引擎 / Quit", true, None::<&str>)?;

            let menu = Menu::with_items(
                app,
                &[&show_i, &launcher_i, &chat_i, &reload_i, &sep, &quit_i],
            )?;

            let mut tray_builder = TrayIconBuilder::with_id("main-tray")
                .menu(&menu)
                .tooltip("Colab LLM Panel")
                .on_menu_event(move |app, event| match event.id.as_ref() {
                    "show" => {
                        if let Some(win) = app.get_webview_window("main") {
                            let _ = win.show();
                            let _ = win.unminimize();
                            let _ = win.set_focus();
                        }
                    }
                    "open_launcher" => {
                        navigate_back_to_launcher(app);
                    }
                    "open_chat" => {
                        let cur = app
                            .state::<AppState>()
                            .current_server
                            .lock()
                            .ok()
                            .map(|g| g.clone())
                            .unwrap_or_default();
                        let cfg = read_config_from_disk(app);
                        let target = if !cur.is_empty() {
                            cur
                        } else if cfg.mode == "local" {
                            format!("http://127.0.0.1:{}", cfg.admin_port)
                        } else {
                            cfg.active_server_url
                        };
                        if !target.is_empty() {
                            let _ = open_chat_window(app.clone(), target);
                        } else {
                            navigate_back_to_launcher(app);
                        }
                    }
                    "reload" => {
                        if let Some(win) = app.get_webview_window("main") {
                            let _ = win.eval("window.location.reload()");
                        }
                    }
                    "quit" => {
                        stop_sidecar_inner(app);
                        app.exit(0);
                    }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        let app = tray.app_handle();
                        if let Some(win) = app.get_webview_window("main") {
                            let _ = win.show();
                            let _ = win.unminimize();
                            let _ = win.set_focus();
                        }
                    }
                });

            if let Some(icon) = app.default_window_icon().cloned() {
                tray_builder = tray_builder.icon(icon);
            }
            let _ = tray_builder.build(&handle)?;

            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            load_config,
            save_config,
            check_local_environment,
            install_colab_cli,
            uninstall_colab_cli,
            start_local_backend,
            stop_local_backend,
            probe_server,
            connect_server,
            open_chat_window
        ])
        .build(tauri::generate_context!())
        .expect("error while building Colab LLM Panel desktop application");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            stop_sidecar_inner(app_handle);
        }
    });
}
