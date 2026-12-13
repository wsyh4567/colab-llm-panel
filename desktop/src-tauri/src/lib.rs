use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, State, WebviewUrl, WebviewWindowBuilder};
use url::Url;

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
    #[serde(default)]
    pub servers: Vec<ServerBookmark>,
    #[serde(default)]
    pub active_server_url: String,
    #[serde(default = "default_true")]
    pub auto_connect: bool,
    #[serde(default = "default_lang")]
    pub lang: String,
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
            servers: vec![
                ServerBookmark {
                    id: "local".to_string(),
                    name: "本机服务 (Localhost)".to_string(),
                    url: "http://127.0.0.1:18091".to_string(),
                    admin_token: String::new(),
                },
            ],
            active_server_url: String::new(),
            auto_connect: true,
            lang: "zh".to_string(),
        }
    }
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
}

fn config_file_path(app: &AppHandle) -> Result<PathBuf, String> {
    let dir = app
        .path()
        .app_config_dir()
        .map_err(|e| format!("无法获取配置目录: {e}"))?;
    fs::create_dir_all(&dir).map_err(|e| format!("无法创建配置目录: {e}"))?;
    Ok(dir.join("servers.json"))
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

#[tauri::command]
fn load_config(app: AppHandle) -> DesktopConfig {
    read_config_from_disk(&app)
}

#[tauri::command]
fn save_config(app: AppHandle, cfg: DesktopConfig) -> Result<(), String> {
    write_config_to_disk(&app, &cfg)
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
                cu_balance = sj
                    .pointer("/state/cu_balance")
                    .and_then(|v| v.as_f64());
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
    cfg.active_server_url = clean_url.clone();
    if let Some(existing) = cfg.servers.iter_mut().find(|s| s.url.trim_end_matches('/') == clean_url) {
        if !admin_token.trim().is_empty() {
            existing.admin_token = admin_token.trim().to_string();
        }
    } else {
        let host = parsed.host_str().unwrap_or("Server");
        cfg.servers.insert(
            0,
            ServerBookmark {
                id: format!("srv_{}", host.replace('.', "_")),
                name: format!("控制台 ({host})"),
                url: clean_url,
                admin_token: admin_token.trim().to_string(),
            },
        );
    }
    let _ = write_config_to_disk(&app, &cfg);

    if let Some(win) = app.get_webview_window("main") {
        let _ = win.set_title(&format!("Colab LLM Panel — {}", parsed.host_str().unwrap_or("")));
        win.navigate(parsed).map_err(|e| format!("窗口跳转失败: {e}"))?;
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
        let _ = win.set_title("Colab LLM Panel — 选择服务器");
        let _ = win.navigate(url);
        let _ = win.show();
        let _ = win.set_focus();
    }
}

pub fn run() {
    tauri::Builder::default()
        .manage(AppState {
            launcher_url: Mutex::new(None),
            current_server: Mutex::new(String::new()),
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
            let switch_i = MenuItem::with_id(app, "switch_server", "切换服务器 / Switch Server", true, None::<&str>)?;
            let chat_i = MenuItem::with_id(app, "open_chat", "独立对话窗口 / Chat Window", true, None::<&str>)?;
            let reload_i = MenuItem::with_id(app, "reload", "刷新页面 / Reload", true, None::<&str>)?;
            let sep = PredefinedMenuItem::separator(app)?;
            let quit_i = MenuItem::with_id(app, "quit", "退出 / Quit", true, None::<&str>)?;

            let menu = Menu::with_items(app, &[&show_i, &switch_i, &chat_i, &reload_i, &sep, &quit_i])?;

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
                    "switch_server" => {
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
                        let fallback = if cur.is_empty() {
                            read_config_from_disk(app).active_server_url
                        } else {
                            cur
                        };
                        if !fallback.is_empty() {
                            let _ = open_chat_window(app.clone(), fallback);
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
            probe_server,
            connect_server,
            open_chat_window
        ])
        .run(tauri::generate_context!())
        .expect("error while running Colab LLM Panel desktop application");
}
