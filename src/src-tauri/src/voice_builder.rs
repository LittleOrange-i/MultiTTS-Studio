//! 「参考音频 → 离线音色模型」的 IPC 编排层。
//!
//! 真正干活的是仓库 `engine/mtts_engine`（Python）：解码、声纹、说话人求解、ONNX 手术。
//! 本模块只负责：找到可用 Python、拼装参数、启动子进程、把 stdout 的 JSONL
//! 逐行翻译成 Tauri Channel 事件、支持取消、把最终结果交回前端。
//!
//! 设计原则与项目一致：**不伪造能力**。Python 缺依赖 / 底模没下载 / 某引擎服务没启动，
//! 都通过 `probe` 与 `list_voice_sources` 如实返回，前端按可用性渲染，而不是给一个死按钮。

use serde::{Deserialize, Serialize};
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::{Arc, Mutex};
use tauri::ipc::Channel;

/// 运行中的构建任务：保存子进程 PID，供取消时精确终止（Windows 用 taskkill /T）。
#[derive(Default)]
pub struct VoiceBuildTasks(pub Mutex<std::collections::HashMap<String, Arc<AtomicU32>>>);

#[derive(Debug, Clone, Serialize)]
#[serde(tag = "type", rename_all = "lowercase")]
pub enum BuildEvent {
    Stage { stage: String, message: String },
    Progress { done: u64, total: u64, percent: f64, message: String },
    Log { level: String, message: String },
    Done {
        model_dir: String,
        #[serde(skip_serializing_if = "Option::is_none")]
        meta_path: Option<String>,
        speaker_id: i64,
        sample_rate: u32,
        n_speakers: i64,
        /// 校准后的 z 分数（不是原始余弦 —— 原始余弦在该底模上没有区分度）
        score: f64,
        #[serde(skip_serializing_if = "Option::is_none")]
        preview_wav: Option<String>,
        seconds: f64,
        /// 人话裁定：匹配良好 / 音区超出底模能力 / 底模无法表达该音色
        #[serde(skip_serializing_if = "Option::is_none")]
        verdict: Option<String>,
        /// 音区诊断（reference_f0 / model_best_f0 / gap_semitones / reachable）
        #[serde(skip_serializing_if = "Option::is_none")]
        pitch: Option<serde_json::Value>,
        /// 交付态音色相似度 z 分数（finetune 路线；≥2.5 视为音色达标）
        #[serde(skip_serializing_if = "Option::is_none")]
        similarity_z: Option<f64>,
    },
    Error { message: String },
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BuildResult {
    pub model_dir: String,
    pub meta_path: Option<String>,
    pub speaker_id: i64,
    pub sample_rate: u32,
    pub n_speakers: i64,
    /// 校准 z 分数（原始余弦无区分度，见 engine/mtts_engine/metrics.py）
    pub score: f64,
    pub preview_wav: Option<String>,
    pub seconds: f64,
    /// 人话裁定
    pub verdict: Option<String>,
    /// 音区诊断
    pub pitch: Option<serde_json::Value>,
    /// 交付态音色相似度 z 分数（finetune 路线；≥2.5 视为音色达标）
    pub similarity_z: Option<f64>,
}

/// 数据目录：优先调用方传入，其次环境变量，最后用 `assets::app_data_dir()`。
fn data_dir(override_dir: Option<&str>) -> PathBuf {
    if let Some(d) = override_dir {
        if !d.trim().is_empty() {
            return PathBuf::from(d.trim());
        }
    }
    if let Ok(d) = std::env::var("MTTS_DATA_DIR") {
        if !d.trim().is_empty() {
            return PathBuf::from(d.trim());
        }
    }
    crate::assets::app_data_dir()
}

/// 定位 `engine/` 目录：开发态在仓库根；打包态由 Tauri resources 放到可执行目录旁。
fn engine_dir() -> Result<PathBuf, String> {
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Ok(d) = std::env::var("MTTS_ENGINE_DIR") {
        candidates.push(PathBuf::from(d));
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(p) = exe.parent() {
            candidates.push(p.join("engine"));
            candidates.push(p.join("resources").join("engine"));
        }
    }
    candidates.push(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("..").join("engine"));
    for c in candidates {
        if (c.join("mtts_engine").join("__main__.py")).is_file() {
            return Ok(c);
        }
    }
    Err("找不到 Python 引擎目录 engine/mtts_engine（请设置 MTTS_ENGINE_DIR）".into())
}

/// 逐个尝试候选解释器，选第一个能 import 全部必需依赖的。
fn resolve_python(data: &Path) -> Result<PathBuf, String> {
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Ok(p) = std::env::var("MTTS_PYTHON") {
        candidates.push(PathBuf::from(p));
    }
    candidates.push(data.join("runtimes/envs/pytorch-tts-py310/Scripts/python.exe"));
    // uv 安装的 Python 补丁版本会变化，按目录发现而不是硬编码 3.10.22。
    if let Ok(entries) = std::fs::read_dir(data.join("runtimes").join("python")) {
        for e in entries.flatten() {
            let p = e.path().join("python.exe");
            if p.is_file() {
                candidates.push(p);
            }
        }
    }
    for p in [r"C:\Python312\python.exe", r"C:\Python311\python.exe", r"C:\Python310\python.exe"] {
        candidates.push(PathBuf::from(p));
    }
    for n in ["python", "python3"] {
        if let Some(p) = which(n) {
            candidates.push(p);
        }
    }
    let mut seen = std::collections::HashSet::new();
    for c in candidates {
        let key = c.to_string_lossy().to_lowercase();
        if !seen.insert(key) || !c.is_file() {
            continue;
        }
        let ok = Command::new(&c)
            .args([
                "-c",
                "import numpy,scipy,soundfile,onnx,onnxruntime,transformers,torch,librosa",
            ])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .map(|s| s.success())
            .unwrap_or(false);
        if ok {
            return Ok(c);
        }
    }
    Err("找不到带齐依赖（numpy/scipy/soundfile/onnx/onnxruntime/transformers/torch/librosa）的 Python。请设置 MTTS_PYTHON 指向解释器。".into())
}

fn which(name: &str) -> Option<PathBuf> {
    let out = Command::new("where").arg(name).output().ok()?;
    if !out.status.success() {
        return None;
    }
    let line = String::from_utf8_lossy(&out.stdout).lines().next()?.trim().to_string();
    Some(PathBuf::from(line))
}

fn hide_console(cmd: &mut Command) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let _ = cmd;
}

/// 逐行读取子进程输出，遇到非法 UTF-8 用替换字符继续，而不是静默停止。
fn for_each_line_lossy<R: BufRead>(mut reader: R, mut f: impl FnMut(String)) {
    let mut buf = Vec::new();
    loop {
        buf.clear();
        match reader.read_until(b'\n', &mut buf) {
            Ok(0) => break,
            Ok(_) => {
                let s = String::from_utf8_lossy(&buf);
                f(s.trim_end_matches(['\r', '\n']).to_string());
            }
            Err(_) => break,
        }
    }
}

fn run_json_command(python: &Path, engine: &Path, args: &[String], data: &Path,
                    on_line: &mut dyn FnMut(serde_json::Value)) -> Result<(), String> {
    let mut cmd = Command::new(python);
    cmd.arg("-m").arg("mtts_engine");
    cmd.args(args);
    cmd.current_dir(engine);
    cmd.env("PYTHONPATH", engine);
    cmd.env("PYTHONIOENCODING", "utf-8");
    cmd.env("MTTS_DATA_DIR", data);
    cmd.env("HF_HUB_DISABLE_SYMLINKS_WARNING", "1");
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped());
    hide_console(&mut cmd);
    let mut child = cmd.spawn().map_err(|e| format!("启动 Python 引擎失败：{e}"))?;
    let stdout = child.stdout.take().ok_or("无法读取引擎输出")?;
    for_each_line_lossy(BufReader::new(stdout), |line| {
        if let Ok(v) = serde_json::from_str::<serde_json::Value>(&line) {
            on_line(v);
        }
    });
    let _ = child.wait();
    Ok(())
}

/// 探测引擎环境：Python、依赖、GPU、ffmpeg、底模、四大音色来源可用性。
///
/// **v4.12：改为异步 + 阻塞线程池执行**。
/// 探测要拉起 Python 子进程（import torch + 探测各音色来源可用性），动辄 30~60 秒；
/// 同步命令会**占用 Tauri 的 IPC 处理线程**，期间界面上所有其他调用
/// （资源轮询、引擎状态等）一起冻结 —— 用户实测"首次进入向导页卡死一会儿"即此原因
/// （与 `lib.rs::get_engine_status` 当初修的是同一类问题，这三个命令漏改了）。
#[tauri::command]
pub async fn probe_voice_engine(data_dir_override: Option<String>) -> Result<serde_json::Value, String> {
    tauri::async_runtime::spawn_blocking(move || probe_voice_engine_blocking(data_dir_override))
        .await
        .map_err(|e| format!("探测任务异常：{e}"))?
}

/// `probe_voice_engine` 的阻塞内核（放阻塞线程池跑，不占 IPC 线程）。
fn probe_voice_engine_blocking(data_dir_override: Option<String>) -> Result<serde_json::Value, String> {
    let data = data_dir(data_dir_override.as_deref());
    let python = resolve_python(&data)?;
    let engine = engine_dir()?;
    let mut result = serde_json::json!({
        "python": python.to_string_lossy(),
        "engine_dir": engine.to_string_lossy(),
        "data_dir": data.to_string_lossy(),
    });
    let mut probe: Option<serde_json::Value> = None;
    let mut error: Option<String> = None;
    let mut cb = |v: serde_json::Value| {
        match v.get("type").and_then(|t| t.as_str()) {
            Some("done") => probe = v.get("probe").cloned(),
            Some("error") => error = v.get("message").and_then(|m| m.as_str()).map(String::from),
            _ => {}
        }
    };
    run_json_command(&python, &engine,
        &["probe".into(), "--data-dir".into(), data.to_string_lossy().into_owned()],
        &data, &mut cb)?;
    result["probe"] = probe.unwrap_or_else(|| serde_json::json!({"ok": false, "error": error}));
    Ok(result)
}

/// 列出音色来源的可用性，供 UI 决定按钮是否可点。
///
/// **v4.12：改为异步 + 阻塞线程池**（原因同 [`probe_voice_engine`]：
/// `IndexTtsSource.check()` 内部还要再起 Python 探测 torch/indextts，非常耗时）。
#[tauri::command]
pub async fn list_voice_sources(spec: serde_json::Value) -> Result<Vec<serde_json::Value>, String> {
    tauri::async_runtime::spawn_blocking(move || list_voice_sources_blocking(spec))
        .await
        .map_err(|e| format!("来源探测任务异常：{e}"))?
}

/// `list_voice_sources` 的阻塞内核。
fn list_voice_sources_blocking(spec: serde_json::Value) -> Result<Vec<serde_json::Value>, String> {
    let data = data_dir(spec.get("data_dir").and_then(|v| v.as_str()));
    let python = resolve_python(&data)?;
    let engine = engine_dir()?;
    // 注入本机 NVIDIA 显存：GSV / Breeze 走 HTTP 服务，推理跑在用户自己启动的
    // 进程里，Python 适配器拿不到硬件信息 —— 由 Rust 探测后随规格下发，
    // 适配器据此在 check() 里给出分档启动/精度建议（Breeze 12GB/24GB 档、
    // GSV 的半精度建议等）。
    let mut spec = spec;
    if let Some(obj) = spec.as_object_mut() {
        if !obj.contains_key("gpu_vram_gb") {
            if let Some(vram) = crate::runtime::nvidia_vram_gb_cached() {
                obj.insert("gpu_vram_gb".into(), serde_json::json!(vram));
            }
        }
    }
    let spec_str = serde_json::to_string(&spec).map_err(|e| e.to_string())?;
    let mut out: Vec<serde_json::Value> = Vec::new();
    let mut cb = |v: serde_json::Value| {
        if v.get("type").and_then(|t| t.as_str()) == Some("done") {
            if let Some(arr) = v.get("sources").and_then(|s| s.as_array()) {
                out = arr.clone();
            }
        }
    };
    run_json_command(&python, &engine, &["sources".into(), "--spec".into(), spec_str], &data, &mut cb)?;
    Ok(out)
}

fn event_from_json(v: &serde_json::Value) -> Option<BuildEvent> {
    let s = |k: &str| v.get(k).and_then(|x| x.as_str()).unwrap_or("").to_string();
    match v.get("type").and_then(|t| t.as_str())? {
        "stage" => Some(BuildEvent::Stage { stage: s("stage"), message: s("message") }),
        "progress" => Some(BuildEvent::Progress {
            done: v.get("done").and_then(|x| x.as_u64()).unwrap_or(0),
            total: v.get("total").and_then(|x| x.as_u64()).unwrap_or(1),
            percent: v.get("percent").and_then(|x| x.as_f64()).unwrap_or(0.0),
            message: s("message"),
        }),
        "log" => Some(BuildEvent::Log { level: s("level"), message: s("message") }),
        "error" => Some(BuildEvent::Error { message: s("message") }),
        "done" => Some(BuildEvent::Done {
            model_dir: s("model_dir"),
            meta_path: v.get("meta_path").and_then(|x| x.as_str()).map(String::from),
            speaker_id: v.get("speaker_id").and_then(|x| x.as_i64()).unwrap_or(0),
            sample_rate: v.get("sample_rate").and_then(|x| x.as_u64()).unwrap_or(8000) as u32,
            n_speakers: v.get("n_speakers").and_then(|x| x.as_i64()).unwrap_or(0),
            score: v.get("score").and_then(|x| x.as_f64()).unwrap_or(0.0),
            preview_wav: v.get("preview_wav").and_then(|x| x.as_str()).map(String::from),
            seconds: v.get("seconds").and_then(|x| x.as_f64()).unwrap_or(0.0),
            verdict: v.get("verdict").and_then(|x| x.as_str()).map(String::from),
            pitch: v.get("pitch").cloned(),
            similarity_z: v.get("similarity_z").and_then(|x| x.as_f64()),
        }),
        _ => None,
    }
}

/// 启动一次音色模型构建（长任务，进度走 Channel）。
#[tauri::command]
pub async fn build_voice_model(
    mut spec: serde_json::Value,
    task_id: String,
    tasks: tauri::State<'_, VoiceBuildTasks>,
    on_event: Channel<BuildEvent>,
) -> Result<BuildResult, String> {
    let data = data_dir(spec.get("data_dir").and_then(|v| v.as_str()));
    let python = resolve_python(&data)?;
    let engine = engine_dir()?;
    // 把数据目录、work_dir、编码器缓存补成绝对路径，避免 Python 侧相对路径歧义
    if spec.get("data_dir").is_none() {
        spec["data_dir"] = serde_json::json!(data.to_string_lossy());
    }
    if spec.get("work_dir").is_none() {
        spec["work_dir"] = serde_json::json!(data.join("build").join(
            spec.get("voice_code").and_then(|v| v.as_str()).unwrap_or("voice")
        ).to_string_lossy());
    }
    if spec.get("encoder_cache").is_none() {
        spec["encoder_cache"] = serde_json::json!(data.join("models").join("spkrec").to_string_lossy());
    }
    let spec_str = serde_json::to_string(&spec).map_err(|e| e.to_string())?;
    let spec_file = {
        let p = PathBuf::from(spec.get("work_dir").and_then(|v| v.as_str()).unwrap_or("."));
        std::fs::create_dir_all(&p).map_err(|e| format!("创建工作目录失败：{e}"))?;
        let f = p.join(format!("build-spec-{task_id}.json"));
        std::fs::write(&f, spec_str).map_err(|e| format!("写入构建参数失败：{e}"))?;
        f
    };

    let pid = Arc::new(AtomicU32::new(0));
    {
        let mut map = tasks.0.lock().map_err(|_| "构建任务表已中毒".to_string())?;
        map.insert(task_id.clone(), Arc::clone(&pid));
    }

    let result = tokio::task::spawn_blocking(move || -> Result<BuildResult, String> {
        let mut cmd = Command::new(&python);
        cmd.arg("-m").arg("mtts_engine").arg("build")
            .arg("--data-dir").arg(&data)
            .arg("--spec-file").arg(&spec_file);
        cmd.current_dir(&engine);
        cmd.env("PYTHONPATH", &engine);
        cmd.env("PYTHONIOENCODING", "utf-8");
        cmd.env("MTTS_DATA_DIR", &data);
        cmd.env("HF_HUB_DISABLE_SYMLINKS_WARNING", "1");
        cmd.stdout(Stdio::piped()).stderr(Stdio::null());
        hide_console(&mut cmd);
        let mut child = cmd.spawn().map_err(|e| format!("启动构建失败：{e}"))?;
        pid.store(child.id(), Ordering::Relaxed);
        let stdout = child.stdout.take().ok_or("无法读取构建输出")?;
        let mut final_result: Option<BuildResult> = None;
        let mut error: Option<String> = None;
        for_each_line_lossy(BufReader::new(stdout), |line| {
            let Ok(v) = serde_json::from_str::<serde_json::Value>(&line) else { return };
            if let Some(ev) = event_from_json(&v) {
                if let BuildEvent::Done { model_dir, meta_path, speaker_id, sample_rate,
                                         n_speakers, score, preview_wav, seconds,
                                         verdict, pitch, similarity_z } = &ev {
                    final_result = Some(BuildResult {
                        model_dir: model_dir.clone(), meta_path: meta_path.clone(),
                        speaker_id: *speaker_id, sample_rate: *sample_rate,
                        n_speakers: *n_speakers, score: *score,
                        preview_wav: preview_wav.clone(), seconds: *seconds,
                        verdict: verdict.clone(), pitch: pitch.clone(),
                        similarity_z: *similarity_z,
                    });
                }
                if let BuildEvent::Error { message } = &ev {
                    error = Some(message.clone());
                }
                let _ = on_event.send(ev);
            }
        });
        let status = child.wait().map_err(|e| format!("等待构建进程失败：{e}"))?;
        if let Some(e) = error {
            return Err(e);
        }
        if !status.success() {
            return Err(format!("构建进程异常退出（{status}）"));
        }
        final_result.ok_or_else(|| "构建未产出模型目录".into())
    })
    .await
    .map_err(|e| format!("构建任务异常：{e}"))?;

    if let Ok(mut map) = tasks.0.lock() {
        map.remove(&task_id);
    }
    result
}

/// 取消构建（终止整棵子进程树，避免残留 Python 占显存）。
#[tauri::command]
pub fn cancel_voice_build(task_id: String, tasks: tauri::State<'_, VoiceBuildTasks>) -> Result<bool, String> {
    let pid = {
        let map = tasks.0.lock().map_err(|_| "构建任务表已中毒".to_string())?;
        map.get(&task_id).map(|p| p.load(Ordering::Relaxed))
    };
    let Some(pid) = pid else { return Ok(false) };
    if pid == 0 {
        return Ok(false);
    }
    #[cfg(windows)]
    let status = {
        let mut c = Command::new("taskkill");
        c.args(["/PID", &pid.to_string(), "/T", "/F"]);
        hide_console(&mut c);
        c.stdout(Stdio::null()).stderr(Stdio::null()).status()
    };
    #[cfg(not(windows))]
    let status = Command::new("kill").arg(pid.to_string()).status();
    Ok(status.map(|s| s.success()).unwrap_or(false))
}

/// 用构建出的模型合成一句试听音频（走交付态 ONNX，确保与手机上一致）。
///
/// **v4.12：改为异步 + 阻塞线程池** —— 单句合成要真实跑 ONNX 推理（数秒~数十秒），
/// 同步命令占死 IPC 线程会让整个界面冻结（同 [`probe_voice_engine`]）。
#[tauri::command]
pub async fn synth_voice_preview(spec: serde_json::Value) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || synth_voice_preview_blocking(spec))
        .await
        .map_err(|e| format!("试听合成任务异常：{e}"))?
}

/// `synth_voice_preview` 的阻塞内核。
fn synth_voice_preview_blocking(spec: serde_json::Value) -> Result<String, String> {
    let data = data_dir(spec.get("data_dir").and_then(|v| v.as_str()));
    let python = resolve_python(&data)?;
    let engine = engine_dir()?;
    let mut out: Option<String> = None;
    let mut err: Option<String> = None;
    let spec_str = serde_json::to_string(&spec).map_err(|e| e.to_string())?;
    let mut cb = |v: serde_json::Value| {
        match v.get("type").and_then(|t| t.as_str()) {
            Some("done") => out = v.get("out").and_then(|x| x.as_str()).map(String::from),
            Some("error") => err = v.get("message").and_then(|x| x.as_str()).map(String::from),
            _ => {}
        }
    };
    run_json_command(&python, &engine, &["synth".into(), "--spec".into(), spec_str], &data, &mut cb)?;
    if let Some(e) = err {
        return Err(e);
    }
    out.ok_or_else(|| "试听合成未产出音频".into())
}
