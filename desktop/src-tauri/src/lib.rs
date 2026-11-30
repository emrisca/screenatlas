use base64::Engine;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::fs::File;
use std::io::Read;
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::{Manager, State, WebviewUrl, WebviewWindowBuilder};

struct InnerState {
    library_root: Option<String>,
    gallery_port: Option<u16>,
    gallery_child: Option<Child>,
    capture_port: u16,
    capture_child: Option<Child>,
    repo_root: PathBuf,
}

impl InnerState {
    fn stop_gallery(&mut self) {
        if let Some(mut child) = self.gallery_child.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
        self.gallery_port = None;
    }

    fn stop_capture(&mut self) {
        if let Some(mut child) = self.capture_child.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

impl Drop for InnerState {
    fn drop(&mut self) {
        self.stop_capture();
        self.stop_gallery();
    }
}

struct ManagedState(Mutex<InnerState>);

#[derive(Serialize)]
struct AppStateDto {
    library_root: Option<String>,
    gallery_port: Option<u16>,
    capture_running: bool,
    capture_port: u16,
    repo_root: String,
}

#[derive(Deserialize)]
struct SavedSettings {
    library: Option<String>,
}

fn find_repo_root() -> PathBuf {
    if let Ok(explicit) = std::env::var("SCREENATLAS_REPO_ROOT") {
        let p = PathBuf::from(explicit);
        if p.join("screenatlas").join("__main__.py").exists() {
            return p;
        }
    }
    if let Ok(cwd) = std::env::current_dir() {
        for ancestor in cwd.ancestors() {
            if ancestor.join("screenatlas").join("__main__.py").exists() {
                return ancestor.to_path_buf();
            }
        }
    }
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    for ancestor in manifest_dir.ancestors() {
        if ancestor.join("screenatlas").join("__main__.py").exists() {
            return ancestor.to_path_buf();
        }
    }
    manifest_dir
}

fn python_bin() -> String {
    std::env::var("SCREENATLAS_PYTHON").unwrap_or_else(|_| "python".to_string())
}

fn free_loopback_port() -> Result<u16, String> {
    let listener = TcpListener::bind("127.0.0.1:0").map_err(|e| e.to_string())?;
    let port = listener.local_addr().map_err(|e| e.to_string())?.port();
    Ok(port)
}

fn port_is_free(port: u16) -> bool {
    TcpListener::bind(("127.0.0.1", port)).is_ok()
}

/// Prefer the extension's default port, but never fail just because it is taken by
/// a stale bridge or another program.
fn choose_capture_port(preferred: u16) -> Result<u16, String> {
    if port_is_free(preferred) {
        Ok(preferred)
    } else {
        free_loopback_port()
    }
}

fn wait_for_healthz(port: u16) -> Result<(), String> {
    let url = format!("http://127.0.0.1:{port}/healthz");
    let deadline = Instant::now() + Duration::from_secs(8);
    while Instant::now() < deadline {
        if let Ok(resp) = ureq::get(&url).timeout(Duration::from_millis(400)).call() {
            if resp.status() == 200 {
                return Ok(());
            }
        }
        std::thread::sleep(Duration::from_millis(120));
    }
    Err(format!("Gallery server did not become ready on 127.0.0.1:{port}"))
}

fn load_saved_library(repo_root: &Path) -> Option<String> {
    let out = Command::new(python_bin())
        .current_dir(repo_root)
        .args([
            "-c",
            "import json; from screenatlas.settings import load_settings; print(json.dumps(load_settings()))",
        ])
        .output()
        .ok()?;
    if !out.status.success() {
        return None;
    }
    let parsed: SavedSettings = serde_json::from_slice(&out.stdout).ok()?;
    parsed.library
}

fn gallery_log_path() -> PathBuf {
    std::env::temp_dir().join("screenatlas-gallery.log")
}

fn start_gallery_process(repo_root: &Path, root: &str) -> Result<(u16, Child), String> {
    let port = free_loopback_port()?;
    // The gallery logs every request. A pipe that nobody drains fills after a few
    // hundred requests and blocks every handler, so log to a file instead, and
    // let the server stop itself if this process is gone.
    let log = File::create(gallery_log_path())
        .map_err(|e| format!("Failed to open the gallery log: {e}"))?;
    let child = Command::new(python_bin())
        .current_dir(repo_root)
        .args([
            "-m",
            "screenatlas",
            "serve",
            root,
            "--port",
            &port.to_string(),
            "--parent-pid",
            &std::process::id().to_string(),
        ])
        .stdout(Stdio::null())
        .stderr(Stdio::from(log))
        .spawn()
        .map_err(|e| format!("Failed to start Python gallery server: {e}"))?;
    wait_for_healthz(port)?;
    Ok((port, child))
}

fn dto_from(state: &InnerState) -> AppStateDto {
    AppStateDto {
        library_root: state.library_root.clone(),
        gallery_port: state.gallery_port,
        capture_running: state.capture_child.is_some(),
        capture_port: state.capture_port,
        repo_root: state.repo_root.display().to_string(),
    }
}

#[tauri::command]
fn init_app_state(state: State<'_, ManagedState>) -> Result<AppStateDto, String> {
    let mut inner = state.0.lock().map_err(|e| e.to_string())?;
    if inner.gallery_port.is_none() {
        if let Some(saved) = load_saved_library(&inner.repo_root) {
            if let Ok((port, child)) = start_gallery_process(&inner.repo_root, &saved) {
                inner.library_root = Some(saved);
                inner.gallery_port = Some(port);
                inner.gallery_child = Some(child);
            }
        }
    }
    Ok(dto_from(&inner))
}

#[tauri::command]
fn open_capture_window(app: tauri::AppHandle, url: String) -> Result<(), String> {
    let trimmed = url.trim();
    if trimmed.is_empty() {
        return Err("Enter a URL to open".to_string());
    }
    let normalized = if trimmed.starts_with("http://") || trimmed.starts_with("https://") {
        trimmed.to_string()
    } else {
        format!("https://{trimmed}")
    };
    let parsed: tauri::Url = normalized.parse().map_err(|e| format!("Invalid URL: {e}"))?;
    if parsed.scheme() != "http" && parsed.scheme() != "https" {
        return Err("Only http and https URLs are supported".to_string());
    }

    if let Some(win) = app.get_webview_window("capture") {
        win.navigate(parsed).map_err(|e| e.to_string())?;
        let _ = win.set_focus();
        return Ok(());
    }

    WebviewWindowBuilder::new(&app, "capture", WebviewUrl::External(parsed))
        .title("ScreenAtlas Capture")
        .inner_size(1280.0, 860.0)
        .build()
        .map_err(|e| e.to_string())?;
    Ok(())
}

#[cfg(target_os = "windows")]
fn cdp_call(
    webview: &tauri::WebviewWindow,
    method: &str,
    params_json: &str,
) -> Result<Value, String> {
    use std::sync::mpsc;
    use webview2_com::CallDevToolsProtocolMethodCompletedHandler;
    use windows::core::HSTRING;

    let (tx, rx) = mpsc::channel::<Result<String, String>>();
    let method_h = HSTRING::from(method);
    let params_h = HSTRING::from(params_json);

    webview
        .with_webview(move |platform_wv| unsafe {
            let core = match platform_wv.controller().CoreWebView2() {
                Ok(c) => c,
                Err(e) => {
                    let _ = tx.send(Err(format!("CoreWebView2 unavailable: {e}")));
                    return;
                }
            };
            let tx_cb = tx.clone();
            let handler = CallDevToolsProtocolMethodCompletedHandler::create(Box::new(
                move |err, result_pwstr| {
                    if let Err(e) = err {
                        let _ = tx_cb.send(Err(format!("CDP error: {e}")));
                        return Ok(());
                    }
                    let text = result_pwstr.to_string();
                    let _ = tx_cb.send(Ok(text));
                    Ok(())
                },
            ));
            if let Err(e) = core.CallDevToolsProtocolMethod(&method_h, &params_h, &handler) {
                let _ = tx.send(Err(format!("CallDevToolsProtocolMethod failed: {e}")));
            }
        })
        .map_err(|e| format!("with_webview failed: {e}"))?;

    let raw = rx
        .recv_timeout(Duration::from_secs(30))
        .map_err(|_| format!("Timed out waiting for {method}"))??;
    if raw.is_empty() {
        Ok(Value::Null)
    } else {
        serde_json::from_str(&raw).map_err(|e| format!("Invalid CDP JSON from {method}: {e}"))
    }
}

#[cfg(not(target_os = "windows"))]
fn cdp_call(
    _webview: &tauri::WebviewWindow,
    _method: &str,
    _params_json: &str,
) -> Result<Value, String> {
    Err("In-app WebView capture is currently implemented on Windows".to_string())
}

fn wait_for_capture_health(port: u16, expected_root: &str) -> Result<(), String> {
    let health_url = format!("http://127.0.0.1:{port}/capture/health");
    let deadline = Instant::now() + Duration::from_secs(6);
    let expected = std::fs::canonicalize(expected_root).ok();
    while Instant::now() < deadline {
        if let Ok(resp) = ureq::get(&health_url).timeout(Duration::from_millis(400)).call() {
            if resp.status() == 200 {
                let reported = resp
                    .into_json::<Value>()
                    .ok()
                    .and_then(|v| v.get("library").and_then(|l| l.as_str()).map(str::to_string));
                if let (Some(expected), Some(reported)) = (&expected, reported.as_deref()) {
                    if std::fs::canonicalize(reported).ok().as_deref() != Some(expected.as_path()) {
                        return Err(format!(
                            "Capture bridge on 127.0.0.1:{port} serves a different library; stop the other bridge and try again"
                        ));
                    }
                }
                return Ok(());
            }
        }
        std::thread::sleep(Duration::from_millis(120));
    }
    Err(format!("Capture bridge did not become ready on 127.0.0.1:{port}"))
}

fn capture_bridge_log_path() -> PathBuf {
    std::env::temp_dir().join("screenatlas-capture-bridge.log")
}

fn start_capture_bridge(repo_root: &Path, root: &str, port: u16) -> Result<Child, String> {
    // A pipe that nobody drains breaks every response once the app exits, and the
    // bridge outlives the app with no way to learn its error. Log to a file instead
    // and let the bridge stop itself when this process is gone.
    let log_path = capture_bridge_log_path();
    let log = File::create(&log_path)
        .map_err(|e| format!("Failed to open the capture bridge log: {e}"))?;
    let mut child = Command::new(python_bin())
        .current_dir(repo_root)
        .args([
            "-m",
            "screenatlas",
            "capture",
            root,
            "--port",
            &port.to_string(),
            "--parent-pid",
            &std::process::id().to_string(),
        ])
        .stdout(Stdio::null())
        .stderr(Stdio::from(log))
        .spawn()
        .map_err(|e| format!("Failed to start capture bridge: {e}"))?;
    if let Err(err) = wait_for_capture_health(port, root) {
        let _ = child.kill();
        let _ = child.wait();
        let detail = std::fs::read_to_string(&log_path).unwrap_or_default();
        let detail = detail.trim();
        return Err(if detail.is_empty() {
            err
        } else {
            format!("{err}: {detail}")
        });
    }
    Ok(child)
}

fn capture_child_running(inner: &mut InnerState) -> bool {
    let exited = match inner.capture_child.as_mut() {
        Some(child) => !matches!(child.try_wait(), Ok(None)),
        None => false,
    };
    if exited {
        inner.capture_child = None;
    }
    inner.capture_child.is_some()
}

fn ensure_capture_bridge(state: &ManagedState) -> Result<u16, String> {
    let mut inner = state.0.lock().map_err(|e| e.to_string())?;
    if !capture_child_running(&mut inner) {
        let root = inner
            .library_root
            .clone()
            .ok_or_else(|| "Open a library before capturing".to_string())?;
        let port = choose_capture_port(inner.capture_port)?;
        let child = start_capture_bridge(&inner.repo_root, &root, port)?;
        inner.capture_port = port;
        inner.capture_child = Some(child);
    }
    Ok(inner.capture_port)
}

fn bridge_http_error(err: ureq::Error) -> String {
    match err {
        ureq::Error::Status(_, response) => response
            .into_json::<Value>()
            .ok()
            .and_then(|v| v.get("detail").and_then(|d| d.as_str()).map(str::to_string))
            .unwrap_or_else(|| "The capture bridge rejected the request".to_string()),
        other => other.to_string(),
    }
}

fn bridge_run_token(port: u16) -> Result<String, String> {
    let resp = ureq::get(&format!("http://127.0.0.1:{port}/capture/pair"))
        .timeout(Duration::from_secs(5))
        .call()
        .map_err(bridge_http_error)?;
    let payload = resp.into_json::<Value>().map_err(|e| e.to_string())?;
    payload
        .get("token")
        .and_then(|v| v.as_str())
        .map(str::to_string)
        .ok_or_else(|| "The capture bridge did not return a pairing token".to_string())
}

#[tauri::command]
async fn capture_webview(
    app: tauri::AppHandle,
    full_page: bool,
    state: State<'_, ManagedState>,
) -> Result<Value, String> {
    let win = app
        .get_webview_window("capture")
        .ok_or_else(|| "Open a URL in the Capture window first".to_string())?;

    let eval_res = cdp_call(
        &win,
        "Runtime.evaluate",
        r#"{"expression":"(() => { const meta = (s) => { const n = document.querySelector(s); return n && typeof n.content === 'string' ? n.content.trim() : ''; }; return JSON.stringify({url: location.href, title: (document.title || '').trim(), width: window.innerWidth, height: window.innerHeight, metadata: {title: (document.title || '').trim(), site_name: meta('meta[property=\"og:site_name\"]') || meta('meta[name=\"application-name\"]'), description: meta('meta[name=\"description\"]') || meta('meta[property=\"og:description\"]'), keywords: meta('meta[name=\"keywords\"]'), generator: meta('meta[name=\"generator\"]'), og_type: meta('meta[property=\"og:type\"]')}}); })()","returnByValue":true}"#,
    )?;
    let meta_str = eval_res
        .pointer("/result/value")
        .and_then(|v| v.as_str())
        .ok_or_else(|| "Could not read page URL and title".to_string())?;
    let meta: Value = serde_json::from_str(meta_str).map_err(|e| e.to_string())?;
    let page_url = meta
        .get("url")
        .and_then(|v| v.as_str())
        .ok_or_else(|| "Missing page URL".to_string())?
        .to_string();
    let page_title = meta.get("title").and_then(|v| v.as_str()).unwrap_or("").to_string();
    let mut page_metadata = meta.get("metadata").cloned().unwrap_or(Value::Null);
    if !page_metadata.is_object() {
        page_metadata = serde_json::json!({});
    }
    let shot_b64 = if full_page {
        let metrics = cdp_call(&win, "Page.getLayoutMetrics", "{}")?;
        let size = metrics
            .get("cssContentSize")
            .or_else(|| metrics.get("contentSize"))
            .ok_or_else(|| "Could not read page layout metrics".to_string())?;
        let width = size.get("width").and_then(|v| v.as_f64()).unwrap_or(0.0).ceil() as u64;
        let height = size.get("height").and_then(|v| v.as_f64()).unwrap_or(0.0).ceil() as u64;
        if width == 0 || height == 0 {
            return Err("Page reported zero capture dimensions".to_string());
        }
        if width > 16000 || height > 16000 {
            return Err(format!(
                "Page is {width}x{height} px; full-page capture is limited to 16000 px per side"
            ));
        }
        let override_params = serde_json::json!({
            "width": width,
            "height": height,
            "deviceScaleFactor": 1,
            "mobile": false
        });
        cdp_call(&win, "Emulation.setDeviceMetricsOverride", &override_params.to_string())?;
        std::thread::sleep(Duration::from_millis(150));
        let shot_res = cdp_call(
            &win,
            "Page.captureScreenshot",
            r#"{"format":"png","captureBeyondViewport":true}"#,
        );
        let _ = cdp_call(&win, "Emulation.clearDeviceMetricsOverride", "{}");
        shot_res?
            .get("data")
            .and_then(|v| v.as_str())
            .ok_or_else(|| "Browser returned no screenshot data".to_string())?
            .to_string()
    } else {
        let shot_res = cdp_call(&win, "Page.captureScreenshot", r#"{"format":"png"}"#)?;
        shot_res
            .get("data")
            .and_then(|v| v.as_str())
            .ok_or_else(|| "Browser returned no screenshot data".to_string())?
            .to_string()
    };

    let port = ensure_capture_bridge(&state)?;
    let pair_resp = ureq::get(&format!("http://127.0.0.1:{port}/capture/pair"))
        .timeout(Duration::from_secs(5))
        .call()
        .map_err(|e| e.to_string())?
        .into_json::<Value>()
        .map_err(|e| e.to_string())?;
    let token = pair_resp
        .get("token")
        .and_then(|v| v.as_str())
        .ok_or_else(|| "Capture bridge did not return a pairing token".to_string())?;

    let payload = serde_json::json!({
        "image": shot_b64,
        "url": page_url,
        "title": page_title,
        "full_page": full_page,
        "metadata": page_metadata
    });
    let capture_resp = ureq::post(&format!("http://127.0.0.1:{port}/capture"))
        .set("X-ScreenAtlas-Token", token)
        .timeout(Duration::from_secs(30))
        .send_json(payload)
        .map_err(|e| format!("Capture failed: {e}"))?
        .into_json::<Value>()
        .map_err(|e| e.to_string())?;

    Ok(capture_resp)
}

#[tauri::command]
async fn capture_bridge_status(state: State<'_, ManagedState>) -> Result<Value, String> {
    let running_port = {
        let mut inner = state.0.lock().map_err(|e| e.to_string())?;
        if capture_child_running(&mut inner) {
            Some(inner.capture_port)
        } else {
            None
        }
    };
    let port = match running_port {
        Some(port) => port,
        None => {
            return Ok(serde_json::json!({
                "running": false, "queued": 0, "captures": 0,
                "last_capture_at": Value::Null, "last_url": Value::Null
            }));
        }
    };
    let token = bridge_run_token(port)?;
    let resp = ureq::get(&format!("http://127.0.0.1:{port}/capture/status"))
        .set("X-ScreenAtlas-Token", &token)
        .timeout(Duration::from_secs(5))
        .call()
        .map_err(bridge_http_error)?;
    let mut payload = resp.into_json::<Value>().map_err(|e| e.to_string())?;
    if let Some(map) = payload.as_object_mut() {
        map.insert("running".to_string(), Value::Bool(true));
        map.insert("port".to_string(), serde_json::json!(port));
    }
    Ok(payload)
}

#[tauri::command]
fn queue_capture_urls(
    urls: Vec<String>,
    full_page: bool,
    tags: Vec<String>,
    notes: Option<String>,
    state: State<'_, ManagedState>,
) -> Result<Value, String> {
    let port = {
        let mut inner = state.0.lock().map_err(|e| e.to_string())?;
        if !capture_child_running(&mut inner) {
            return Err("Turn on the Capture Bridge before sending URLs".to_string());
        }
        inner.capture_port
    };
    let token = bridge_run_token(port)?;
    let payload = serde_json::json!({
        "urls": urls,
        "full_page": full_page,
        "tags": tags,
        "notes": notes
    });
    let resp = ureq::post(&format!("http://127.0.0.1:{port}/capture/queue"))
        .set("X-ScreenAtlas-Token", &token)
        .timeout(Duration::from_secs(10))
        .send_json(payload)
        .map_err(bridge_http_error)?;
    resp.into_json::<Value>().map_err(|e| e.to_string())
}

#[tauri::command]
fn open_library(
    root: String,
    create_if_missing: bool,
    state: State<'_, ManagedState>,
) -> Result<AppStateDto, String> {
    let mut inner = state.0.lock().map_err(|e| e.to_string())?;
    if create_if_missing {
        let out = Command::new(python_bin())
            .current_dir(&inner.repo_root)
            .args(["-m", "screenatlas", "init", &root])
            .output()
            .map_err(|e| format!("Failed to run init: {e}"))?;
        if !out.status.success() {
            let err = String::from_utf8_lossy(&out.stderr);
            return Err(format!("Could not initialize library: {}", err.trim()));
        }
    }
    let save_out = Command::new(python_bin())
        .current_dir(&inner.repo_root)
        .args([
            "-c",
            "import sys; from screenatlas.settings import select_library; select_library(sys.argv[1])",
            &root,
        ])
        .output()
        .map_err(|e| format!("Failed to save library selection: {e}"))?;
    if !save_out.status.success() {
        let err = String::from_utf8_lossy(&save_out.stderr);
        return Err(format!("Could not select library: {}", err.trim()));
    }

    inner.stop_capture();
    inner.stop_gallery();

    let (port, child) = start_gallery_process(&inner.repo_root, &root)?;
    inner.library_root = Some(root);
    inner.gallery_port = Some(port);
    inner.gallery_child = Some(child);
    Ok(dto_from(&inner))
}

#[tauri::command]
async fn fetch_screens(query: String, state: State<'_, ManagedState>) -> Result<Value, String> {
    let port = {
        let inner = state.0.lock().map_err(|e| e.to_string())?;
        inner
            .gallery_port
            .ok_or_else(|| "No library is currently open".to_string())?
    };
    let url = if query.is_empty() {
        format!("http://127.0.0.1:{port}/api/screens")
    } else {
        format!("http://127.0.0.1:{port}/api/screens?{query}")
    };
    let resp = ureq::get(&url)
        .timeout(Duration::from_secs(10))
        .call()
        .map_err(|e| e.to_string())?;
    resp.into_json::<Value>().map_err(|e| e.to_string())
}

#[tauri::command]
async fn update_screen(id: u64, payload: Value, state: State<'_, ManagedState>) -> Result<Value, String> {
    let port = {
        let inner = state.0.lock().map_err(|e| e.to_string())?;
        inner
            .gallery_port
            .ok_or_else(|| "No library is currently open".to_string())?
    };
    let url = format!("http://127.0.0.1:{port}/api/screens/{id}");
    let resp = ureq::post(&url)
        .timeout(Duration::from_secs(10))
        .send_json(payload)
        .map_err(|e| e.to_string())?;
    resp.into_json::<Value>().map_err(|e| e.to_string())
}

#[tauri::command]
async fn delete_screen(id: u64, state: State<'_, ManagedState>) -> Result<Value, String> {
    let port = {
        let inner = state.0.lock().map_err(|e| e.to_string())?;
        inner
            .gallery_port
            .ok_or_else(|| "No library is currently open".to_string())?
    };
    let url = format!("http://127.0.0.1:{port}/api/screens/{id}");
    let resp = ureq::delete(&url)
        .timeout(Duration::from_secs(10))
        .call()
        .map_err(bridge_http_error)?;
    resp.into_json::<Value>().map_err(|e| e.to_string())
}

#[tauri::command]
async fn find_duplicates(state: State<'_, ManagedState>) -> Result<Value, String> {
    let port = {
        let inner = state.0.lock().map_err(|e| e.to_string())?;
        inner
            .gallery_port
            .ok_or_else(|| "No library is currently open".to_string())?
    };
    let url = format!("http://127.0.0.1:{port}/api/duplicates");
    let resp = ureq::get(&url)
        .timeout(Duration::from_secs(10))
        .call()
        .map_err(bridge_http_error)?;
    resp.into_json::<Value>().map_err(|e| e.to_string())
}

#[tauri::command]
async fn remove_duplicates(state: State<'_, ManagedState>) -> Result<Value, String> {
    let port = {
        let inner = state.0.lock().map_err(|e| e.to_string())?;
        inner
            .gallery_port
            .ok_or_else(|| "No library is currently open".to_string())?
    };
    let url = format!("http://127.0.0.1:{port}/api/duplicates");
    let resp = ureq::post(&url)
        .timeout(Duration::from_secs(30))
        .send_json(serde_json::json!({}))
        .map_err(bridge_http_error)?;
    resp.into_json::<Value>().map_err(|e| e.to_string())
}

#[tauri::command]
async fn import_folder(folder: String, state: State<'_, ManagedState>) -> Result<Value, String> {
    let port = {
        let inner = state.0.lock().map_err(|e| e.to_string())?;
        inner
            .gallery_port
            .ok_or_else(|| "No library is currently open".to_string())?
    };
    let url = format!("http://127.0.0.1:{port}/api/import");
    let resp = ureq::post(&url)
        .timeout(Duration::from_secs(60))
        .send_json(serde_json::json!({ "folder": folder }))
        .map_err(|e| e.to_string())?;
    resp.into_json::<Value>().map_err(|e| e.to_string())
}

#[tauri::command]
async fn get_screen_image(id: u64, state: State<'_, ManagedState>) -> Result<String, String> {
    let port = {
        let inner = state.0.lock().map_err(|e| e.to_string())?;
        inner
            .gallery_port
            .ok_or_else(|| "No library is currently open".to_string())?
    };
    let url = format!("http://127.0.0.1:{port}/image/{id}");
    let resp = ureq::get(&url)
        .timeout(Duration::from_secs(10))
        .call()
        .map_err(|e| e.to_string())?;
    let mut bytes = Vec::new();
    resp.into_reader()
        .read_to_end(&mut bytes)
        .map_err(|e| e.to_string())?;
    let encoded = base64::engine::general_purpose::STANDARD.encode(bytes);
    Ok(format!("data:image/png;base64,{encoded}"))
}

#[tauri::command]
fn toggle_capture(enable: bool, state: State<'_, ManagedState>) -> Result<AppStateDto, String> {
    let mut inner = state.0.lock().map_err(|e| e.to_string())?;
    if !enable {
        inner.stop_capture();
        return Ok(dto_from(&inner));
    }
    if !capture_child_running(&mut inner) {
        let root = inner
            .library_root
            .clone()
            .ok_or_else(|| "Open a library before starting the capture bridge".to_string())?;
        let port = choose_capture_port(inner.capture_port)?;
        let child = start_capture_bridge(&inner.repo_root, &root, port)?;
        inner.capture_port = port;
        inner.capture_child = Some(child);
    }
    Ok(dto_from(&inner))
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let repo_root = find_repo_root();
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(ManagedState(Mutex::new(InnerState {
            library_root: None,
            gallery_port: None,
            gallery_child: None,
            capture_port: 8766,
            capture_child: None,
            repo_root,
        })))
        .invoke_handler(tauri::generate_handler![
            init_app_state,
            open_library,
            fetch_screens,
            update_screen,
            import_folder,
            get_screen_image,
            toggle_capture,
            open_capture_window,
            capture_webview,
            capture_bridge_status,
            queue_capture_urls,
            delete_screen,
            find_duplicates,
            remove_duplicates
        ])
        .run(tauri::generate_context!())
        .expect("error while running ScreenAtlas desktop");
}
