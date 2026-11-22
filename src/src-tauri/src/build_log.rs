//! 离线语音包构建日志：把**一次构建的全部过程**持久化为 JSONL 文件。
//!
//! ## 为什么需要
//!
//! 构建链路跨 Rust / Python 子进程 / 第三方服务（GSV、IndexTTS、Breeze），
//! 此前只有 stdout 的 JSONL 事件被转成 UI 进度，**stderr 被直接丢弃**
//! （`Stdio::null()`），Python 的 traceback、第三方库告警、进程被系统杀掉的
//! 线索全部不可见。结果是排障只能"看现象猜原因"。
//!
//! 本模块把下面四类信息统一落到 `<data_dir>/logs/build/*.jsonl`：
//!
//! 1. **参数快照**：本次构建的完整 spec（档位、语料量、参考音频、路径）；
//! 2. **编排事件**：Rust 侧启动命令、解释器、引擎目录、每一条 stage/progress/log；
//! 3. **子进程 stderr**：逐行记录并标注级别（异常行同时推到 UI）；
//! 4. **结论**：退出码、耗时、错误摘要。
//!
//! 落盘即 flush，进程被强杀也不会丢已产出的部分 —— 这正是"隐形问题"最需要的证据。
//!
//! ## 设计约束
//!
//! - **不引入新依赖**：时间戳复用 `assets::now_rfc3339()`（无 chrono）；
//! - **不污染协议流**：日志只写文件，stdout 的 JSONL 协议不变；
//! - **读取必须受限**：`read_build_log` 只允许读 `logs/build` 下的文件，
//!   避免前端传入任意路径读全盘。

use serde::{Deserialize, Serialize};
use std::fs::{File, OpenOptions};
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::Instant;

/// 日志相对数据目录的位置（与 `build/` 作品目录分开，便于整体清理/导出）
pub const LOG_SUBDIR: &str = "logs/build";

/// 单条日志记录（一行 JSON）
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BuildLogRecord {
    /// 写入时刻（RFC3339，本地时区换算由前端完成）
    #[serde(default)]
    pub ts: String,
    /// 相对构建开始的毫秒数 —— 用于看"哪一步慢"，比绝对时间更有用
    #[serde(default)]
    pub elapsed_ms: u64,
    /// info / warn / error / debug
    #[serde(default)]
    pub level: String,
    /// lifecycle / spec / stage / progress / log / stderr / done / error
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub message: String,
    /// 结构化附加信息（度量、路径、分数等）
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub detail: Option<serde_json::Value>,
}

/// 一次构建的日志写入器（线程安全，可被 stderr 读取线程共享）
pub struct BuildLogWriter {
    path: PathBuf,
    /// `None` 表示日志不可用（目录不可写等）：此时所有写入退化为空操作，
    /// **日志系统自身绝不阻断构建**。
    file: Option<Mutex<File>>,
    started: Instant,
    /// progress 节流状态：(stage, 最近一次百分比)
    ///
    /// 语料生成阶段可能逐句上报，若每次都落盘会把关键信息淹没在进度行里。
    /// 只在「阶段变化」或「百分比前进 ≥1」时写一条。
    last_progress: Mutex<Option<(String, i64)>>,
}

impl BuildLogWriter {
    /// 空写入器：日志目录不可用时使用，保证构建流程不受影响。
    pub fn disabled() -> Self {
        Self {
            path: PathBuf::new(),
            file: None,
            started: Instant::now(),
            last_progress: Mutex::new(None),
        }
    }

    /// 创建日志文件并写入开篇的构建环境快照。
    ///
    /// 文件名带本地时间倒序可排序的前缀，`logs/build` 目录按名称排序即时间排序。
    pub fn create(
        data_dir: &Path,
        voice_code: &str,
        task_id: &str,
        spec: &serde_json::Value,
    ) -> std::io::Result<Self> {
        let dir = data_dir.join(LOG_SUBDIR);
        std::fs::create_dir_all(&dir)?;
        let stamp = file_stamp();
        // task_id 可能是前端生成的 uuid，只取前 8 位避免文件名过长
        let short_task: String = task_id.chars().take(8).collect();
        let safe_voice: String = voice_code
            .chars()
            .map(|c| if c.is_alphanumeric() || c == '-' || c == '_' { c } else { '_' })
            .take(24)
            .collect();
        let name = format!("{stamp}-{safe_voice}-{short_task}.jsonl");
        let path = dir.join(name);
        let file = OpenOptions::new().create(true).append(true).open(&path)?;
        let writer = Self {
            path,
            file: Some(Mutex::new(file)),
            started: Instant::now(),
            last_progress: Mutex::new(None),
        };
        writer.push(
            "info",
            "lifecycle",
            "构建开始",
            Some(serde_json::json!({
                "voice_code": voice_code,
                "task_id": task_id,
                "spec": spec,
            })),
        );
        Ok(writer)
    }

    /// 创建日志；失败时降级为空写入器（不阻断构建）。
    pub fn create_or_disabled(
        data_dir: &Path,
        voice_code: &str,
        task_id: &str,
        spec: &serde_json::Value,
    ) -> Self {
        Self::create(data_dir, voice_code, task_id, spec).unwrap_or_else(|e| {
            eprintln!("[build_log] 创建构建日志失败（已降级为不落盘）：{e}");
            Self::disabled()
        })
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    /// 追加一条记录。写失败只吞掉错误：日志系统自身绝不能打断构建。
    pub fn push(
        &self,
        level: &str,
        kind: &str,
        message: &str,
        detail: Option<serde_json::Value>,
    ) {
        let Some(file) = &self.file else { return };
        let rec = BuildLogRecord {
            ts: crate::assets::now_rfc3339(),
            elapsed_ms: self.started.elapsed().as_millis() as u64,
            level: level.to_string(),
            kind: kind.to_string(),
            message: message.to_string(),
            detail,
        };
        let Ok(mut line) = serde_json::to_string(&rec) else { return };
        line.push('\n');
        if let Ok(mut f) = file.lock() {
            let _ = f.write_all(line.as_bytes());
            // 立即刷盘：构建进程可能被用户取消或 OOM 杀掉，缓冲区里的日志会一起消失
            let _ = f.flush();
        }
    }

    /// 记录进度（带节流，见 `last_progress` 说明）。
    pub fn push_progress(&self, stage: &str, percent: f64, message: &str) {
        let pct = percent.round() as i64;
        let should_write = {
            let mut guard = match self.last_progress.lock() {
                Ok(g) => g,
                Err(_) => return,
            };
            match guard.as_ref() {
                Some((last_stage, last_pct)) => {
                    let changed = last_stage != stage || (pct - *last_pct).abs() >= 1;
                    if changed {
                        *guard = Some((stage.to_string(), pct));
                    }
                    changed
                }
                None => {
                    *guard = Some((stage.to_string(), pct));
                    true
                }
            }
        };
        if should_write {
            self.push(
                "info",
                "progress",
                message,
                Some(serde_json::json!({ "stage": stage, "percent": percent })),
            );
        }
    }

    /// 写入结论行。`status` 形如 `success` / `cancelled` / `failed:<原因>`。
    pub fn finish(&self, status: &str, message: &str, detail: Option<serde_json::Value>) {
        let level = if status == "success" { "info" } else { "error" };
        self.push(
            level,
            "done",
            message,
            Some(serde_json::json!({
                "status": status,
                "duration_ms": self.started.elapsed().as_millis() as u64,
                "detail": detail,
            })),
        );
    }
}

/// 文件名时间戳：`YYYYMMDD-HHMMSS`（由 RFC3339 推导，避免再测一次系统时间）
fn file_stamp() -> String {
    let rfc = crate::assets::now_rfc3339();
    // RFC3339 形如 `2026-11-11T21:31:05+08:00`：日期去横线、时间取 6 位数字
    let date_part: String = rfc.split('T').next().unwrap_or("").replace('-', "");
    let time_part: String = rfc
        .split('T')
        .nth(1)
        .map(|t| t.chars().filter(|c| c.is_ascii_digit()).take(6).collect())
        .unwrap_or_default();
    if date_part.len() == 8 && time_part.len() == 6 {
        format!("{date_part}-{time_part}")
    } else {
        // 兜底：时间格式异常时用秒级时间戳，仍能保证文件名唯一可排序
        let secs = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0);
        format!("{secs}")
    }
}

/// 日志文件摘要（列表页用，不携带全部记录）
#[derive(Debug, Clone, Serialize)]
pub struct BuildLogFile {
    pub name: String,
    pub path: String,
    pub size_bytes: u64,
    pub modified: String,
    pub voice_code: String,
    pub task_id: String,
    pub started_at: String,
    pub lines: u64,
    pub error_count: u64,
    pub warn_count: u64,
    pub finished: bool,
    pub duration_s: f64,
    /// 最后一条 done/error 的文案，用于列表直接看出成败原因
    pub summary: String,
}

/// 单次读取结果
#[derive(Debug, Clone, Serialize)]
pub struct BuildLogPage {
    pub records: Vec<BuildLogRecord>,
    /// 文件总行数
    pub total: u64,
    /// 本次跳过的行数（>0 表示只返回了尾部）
    pub skipped: u64,
    pub path: String,
}

/// 解析日志目录下所有文件摘要（按文件修改时间倒序，最新在前）。
pub fn list_files(data_dir: &Path) -> Vec<BuildLogFile> {
    let dir = data_dir.join(LOG_SUBDIR);
    let Ok(entries) = std::fs::read_dir(&dir) else { return Vec::new() };
    let mut out: Vec<BuildLogFile> = Vec::new();
    for e in entries.flatten() {
        let path = e.path();
        if path.extension().and_then(|x| x.to_str()) != Some("jsonl") {
            continue;
        }
        let meta = match e.metadata() {
            Ok(m) => m,
            Err(_) => continue,
        };
        let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("").to_string();
        // 文件名的前两段是时间与音色编码：`20261111-213105-shala-ab12cd34.jsonl`
        let parts: Vec<&str> = name.trim_end_matches(".jsonl").split('-').collect();
        let mut voice_code = String::new();
        let mut task_id = String::new();
        if parts.len() >= 4 {
            voice_code = parts[2].to_string();
            // task_id 可能自带连字符（如 `task-123`），第 4 段起全部拼回
            task_id = parts[3..].join("-");
        }
        let mut summary = String::new();
        let mut started_at = String::new();
        let mut lines: u64 = 0;
        let mut error_count: u64 = 0;
        let mut warn_count: u64 = 0;
        let mut finished = false;
        let mut duration_s = 0.0f64;
        // 摘要统计需要通读；构建日志通常几百 KB，属可接受成本
        if let Ok(f) = File::open(&path) {
            for line in BufReader::new(f).lines().map_while(Result::ok) {
                if line.trim().is_empty() {
                    continue;
                }
                lines += 1;
                let Ok(v) = serde_json::from_str::<serde_json::Value>(&line) else { continue };
                let level = v.get("level").and_then(|x| x.as_str()).unwrap_or("");
                let kind = v.get("kind").and_then(|x| x.as_str()).unwrap_or("");
                if level == "error" {
                    error_count += 1;
                } else if level == "warn" {
                    warn_count += 1;
                }
                if started_at.is_empty() {
                    started_at = v.get("ts").and_then(|x| x.as_str()).unwrap_or("").to_string();
                }
                if kind == "done" {
                    finished = true;
                    summary = v.get("message").and_then(|x| x.as_str()).unwrap_or("").to_string();
                    duration_s = v
                        .get("detail")
                        .and_then(|d| d.get("duration_ms"))
                        .and_then(|x| x.as_u64())
                        .map(|ms| ms as f64 / 1000.0)
                        .unwrap_or(0.0);
                }
            }
        }
        let modified = meta
            .modified()
            .ok()
            .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
            .map(|d| {
                // 前端只用于排序展示，秒级时间戳足够
                format!("{}", d.as_secs())
            })
            .unwrap_or_default();
        out.push(BuildLogFile {
            name,
            path: path.to_string_lossy().into_owned(),
            size_bytes: meta.len(),
            modified,
            voice_code,
            task_id,
            started_at,
            lines,
            error_count,
            warn_count,
            finished,
            duration_s,
            summary,
        });
    }
    out.sort_by(|a, b| b.name.cmp(&a.name));
    out
}

/// 读取日志内容（只返回尾部 `limit` 条，防止超大文件卡死前端）。
///
/// `path` 必须位于 `<data_dir>/logs/build` 下（防任意文件读取）。
pub fn read_file(data_dir: &Path, path: &str, limit: usize) -> Result<BuildLogPage, String> {
    let dir = data_dir.join(LOG_SUBDIR);
    let want = std::fs::canonicalize(path).map_err(|e| format!("日志文件不存在：{e}"))?;
    let base = std::fs::canonicalize(&dir).map_err(|e| format!("日志目录不可用：{e}"))?;
    if !want.starts_with(&base) {
        return Err("拒绝读取构建日志目录之外的文件".into());
    }
    let file = File::open(&want).map_err(|e| format!("打开日志失败：{e}"))?;
    let all: Vec<String> = BufReader::new(file).lines().map_while(Result::ok).collect();
    let total = all.len() as u64;
    let keep = limit.max(1);
    let skip = all.len().saturating_sub(keep);
    let mut records = Vec::with_capacity(all.len() - skip);
    for line in all.iter().skip(skip) {
        if line.trim().is_empty() {
            continue;
        }
        if let Ok(rec) = serde_json::from_str::<BuildLogRecord>(line) {
            records.push(rec);
        }
    }
    Ok(BuildLogPage {
        records,
        total,
        skipped: skip as u64,
        path: want.to_string_lossy().into_owned(),
    })
}

/// 日志目录绝对路径（UI 显示与"打开目录"用）
pub fn log_dir(data_dir: &Path) -> String {
    data_dir.join(LOG_SUBDIR).to_string_lossy().into_owned()
}

/// 清空构建日志：删除日志目录下全部 `*.jsonl`，返回（已删数，跳过明细）。
///
/// 正在进行的构建持有打开的文件句柄，Windows 上 `remove_file` 会失败——
/// 此类文件计入 `skipped`（通常 0 或 1 个），不做部分截断：构建还在写，
/// 截断会让句柄继续追加到已清空的文件里，产生"清了又有"的错觉。
pub fn clear_files(data_dir: &Path) -> Result<(u32, Vec<String>), String> {
    let dir = data_dir.join(LOG_SUBDIR);
    let Ok(entries) = std::fs::read_dir(&dir) else {
        return Ok((0, Vec::new())); // 目录不存在 = 没有日志可清
    };
    let mut deleted = 0u32;
    let mut skipped: Vec<String> = Vec::new();
    for e in entries.flatten() {
        let path = e.path();
        if path.extension().and_then(|x| x.to_str()) != Some("jsonl") {
            continue;
        }
        let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("").to_string();
        match std::fs::remove_file(&path) {
            Ok(()) => deleted += 1,
            Err(err) => skipped.push(format!("{name}：{err}")),
        }
    }
    Ok((deleted, skipped))
}

// ============================================================
// Tauri 命令
// ============================================================

/// 列出历史构建日志（新的在前）。`data_dir` 为空时使用默认数据目录。
///
/// **异步 + 阻塞线程池**：列表要逐个通读日志文件统计级别与结论，
/// 日志积累多时会占用较久；同步命令会卡住 Tauri 的 IPC 线程，
/// 期间界面其它调用一起冻结（与 `probe_voice_engine` 修的是同一类问题）。
#[tauri::command]
pub async fn list_build_logs(data_dir_override: Option<String>) -> Result<Vec<BuildLogFile>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let data = crate::voice_builder::data_dir(data_dir_override.as_deref());
        list_files(&data)
    })
    .await
    .map_err(|e| format!("读取构建日志列表失败：{e}"))
}

/// 读取某个日志文件的尾部内容（默认 5000 条）。
#[tauri::command]
pub async fn read_build_log(
    path: String,
    data_dir_override: Option<String>,
    limit: Option<usize>,
) -> Result<BuildLogPage, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let data = crate::voice_builder::data_dir(data_dir_override.as_deref());
        read_file(&data, &path, limit.unwrap_or(5000))
    })
    .await
    .map_err(|e| format!("读取构建日志失败：{e}"))?
}

/// 返回构建日志目录（用于 UI 展示位置与"在资源管理器中打开"）。
/// 只拼路径，不读文件，保持同步。
#[tauri::command]
pub fn build_log_dir(data_dir_override: Option<String>) -> Result<String, String> {
    let data = crate::voice_builder::data_dir(data_dir_override.as_deref());
    Ok(log_dir(&data))
}

/// 清空构建日志（删除 `logs/build` 下全部 `*.jsonl`）。
///
/// 返回已删除文件数与被占用跳过的文件明细（正在进行的构建持有句柄时
/// Windows 删除会失败——跳过而不是截断，见 `clear_files` 注释）。
/// **异步 + 阻塞线程池**：删除本身很快，但与列表/读取保持同一调度约定。
#[tauri::command]
pub async fn clear_build_logs(
    data_dir_override: Option<String>,
) -> Result<serde_json::Value, String> {
    let result = tokio::task::spawn_blocking(move || {
        let data = crate::voice_builder::data_dir(data_dir_override.as_deref());
        clear_files(&data)
    })
    .await
    .map_err(|e| format!("清空构建日志任务失败：{e}"))?;
    let (deleted, skipped) = result.map_err(|e| format!("清空构建日志失败：{e}"))?;
    Ok(serde_json::json!({ "deleted": deleted, "skipped": skipped }))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `clear_files`：删除全部 *.jsonl，保留其它扩展名；目录不存在时返回 0。
    #[test]
    fn clear_files_deletes_jsonl_only() {
        let dir = std::env::temp_dir().join(format!(
            "mtts-clearlog-test-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_millis())
                .unwrap_or(0)
        ));
        let _ = std::fs::remove_dir_all(&dir);
        // clear_files 以 data_dir 为入口、自动拼接 LOG_SUBDIR，与真实布局一致
        let logs_dir = dir.join(LOG_SUBDIR);
        std::fs::create_dir_all(&logs_dir).expect("建目录失败");
        for name in ["a.jsonl", "b.jsonl", "notes.txt"] {
            std::fs::write(logs_dir.join(name), "x").expect("写文件失败");
        }
        let (deleted, skipped) = clear_files(&dir).expect("clear 失败");
        assert_eq!(deleted, 2, "应删除 2 个 jsonl");
        assert!(skipped.is_empty(), "无占用文件时不应有跳过");
        // 非 jsonl 保留
        assert!(logs_dir.join("notes.txt").is_file(), "非日志文件不应被删");
        // 再清一次：目录还在但没有 jsonl → deleted=0
        let (deleted2, _) = clear_files(&dir).expect("二次 clear 失败");
        assert_eq!(deleted2, 0);
        // 目录不存在 → 也是 0（不报错）
        let (deleted3, _) = clear_files(&dir.join("nonexistent")).expect("目录缺失应优雅处理");
        assert_eq!(deleted3, 0);
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// 写入 → 列表 → 读取 的完整往返，以及**目录外路径必须被拒绝**。
    ///
    /// 用临时目录，不触碰真实数据目录。
    #[test]
    fn write_list_read_roundtrip() {
        let dir = std::env::temp_dir().join(format!(
            "mtts-buildlog-test-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_millis())
                .unwrap_or(0)
        ));
        let _ = std::fs::remove_dir_all(&dir);

        let w = BuildLogWriter::create(
            &dir,
            "shala",
            "task123456",
            &serde_json::json!({"mode": "finetune", "epochs": 12}),
        )
        .expect("创建日志失败");
        w.push("info", "stage", "准备语料", None);
        w.push(
            "warn",
            "log",
            "语料时长偏短",
            Some(serde_json::json!({ "seconds": 65 })),
        );
        w.push_progress("progress", 10.0, "epoch 1/12");
        // 同阶段 +1% 以内的重复进度应被节流掉
        w.push_progress("progress", 10.4, "epoch 1/12");
        w.finish("success", "构建完成", Some(serde_json::json!({ "duration_ms": 1234 })));

        let files = list_files(&dir);
        assert_eq!(files.len(), 1, "应只产出一个日志文件");
        // 文件名里的 task 段会被截断到 8 位（避免文件名过长）
        assert_eq!(files[0].voice_code, "shala");
        assert_eq!(files[0].task_id, "task1234");
        assert_eq!(files[0].warn_count, 1);
        assert_eq!(files[0].error_count, 0);
        assert!(files[0].finished, "finish 后应标记为已结束");
        // duration_s 来自 finish 时记录的真实耗时（毫秒级），测试瞬时完成故接近 0
        assert!(files[0].duration_s >= 0.0 && files[0].duration_s < 5.0);

        let page = read_file(&dir, &files[0].path, 100).expect("读取日志失败");
        // 生命周期 + stage + warn + 1 条进度（第二条被节流）+ done
        assert!(page.records.len() >= 4, "记录条数不足：{}", page.records.len());
        assert!(page.records.iter().any(|r| r.kind == "stage"));
        assert!(page.records.iter().any(|r| r.level == "warn"));
        // 结构化 detail 必须原样保留（这是日志页"展开结构化数据"的数据源）
        assert!(page
            .records
            .iter()
            .any(|r| r.detail.as_ref().and_then(|d| d.get("seconds")).is_some()));
        // 进度节流：10.0 与 10.4 同属 10%，应只有一条
        assert_eq!(
            page.records.iter().filter(|r| r.kind == "progress").count(),
            1,
            "1% 以内的重复进度应被节流"
        );

        // 目录外文件必须拒绝（防止前端传入任意路径）
        let outside = dir.join("evil.jsonl");
        std::fs::write(&outside, "{}\n").expect("写测试文件失败");
        assert!(
            read_file(&dir, outside.to_str().unwrap(), 10).is_err(),
            "日志目录之外的路径不应被读取"
        );

        let _ = std::fs::remove_dir_all(&dir);
    }
}
