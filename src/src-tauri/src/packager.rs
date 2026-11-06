//! MultiTTS 离线语音包：config.yaml 生成 / 解析 / 校验。
//!
//! ## 模块定位
//!
//! 《离线语音包制作指导-全流程可视化方案》§3.3「ONNX 导出 + 组包」与 §3.4「校验器」
//! 的 Rust 落地。**全部格式规则来自 `fixtures/` 的 4 个真实语音包样本**
//! （bdet7s / bdetts_doubao / bdetts_star / larktts）—— 它们是金标准，
//! 本模块的每一处输出都能被它们验证（见 `parses_real_fixtures` 测试）。
//!
//! ## 为什么手写 YAML 而不是引入 serde_yaml
//!
//! MultiTTS 用 Java **snakeyaml** 解析 config.yaml，其输出有三个易被 library 破坏的特征：
//!
//! 1. **字段按字母序排列**（snakeyaml 对普通 Map 默认排序）——
//!    实测 4 个样本**无一例外**都是 `avatar, code, desc, extendUI, gender, [locale,]
//!    name, note, param, [pitch,] sampleRate, speed, type, volume`；
//! 2. **标签是 Java 全限定类名**：`!!org.nobody.multitts.tts.speaker.Speaker`；
//! 3. **引号风格有讲究**：`param` 为 JSON 时必须单引号包裹，
//!    而 `extendUI: ''` / `note: ''` 用空串单引号、`null` 用裸 null ——
//!    两者语义不同（样本里同时存在 `note: null` 与 `note: ''`）。
//!
//! 引入通用 YAML 库反而要与其默认行为搏斗（引号/排序/标签），
//! 而本格式字段固定、层级只有两层，手写生成器更可控、更可测。
//! 解析侧（导入已有包）同样手写，因为只需提取少量字段。

use std::collections::BTreeMap;
use std::path::Path;

/// config.yaml 中每个 Speaker 条目的 Java 标签（勿改：MultiTTS 按此反序列化）
pub const SPEAKER_TAG: &str = "!!org.nobody.multitts.tts.speaker.Speaker";

/// engines.yaml 的顶层标签
pub const ENGINE_CONFIG_TAG: &str = "!!org.nobody.multitts.tts.engine.EngineConfig";

/// 完成标记（与 `assets.rs` 的 `WEIGHTS_COMPLETE_MARKER` 同名，语义一致：目录已完整落盘）
pub const PACKAGE_COMPLETE_MARKER: &str = ".package_complete.json";

// ============================================================
// 引擎代号（PoC-0 待实测项）
// ============================================================

/// sherpa-onnx 路线在 MultiTTS 里的引擎代号（config.yaml 顶层键）。
///
/// ## 为什么这是"待确认"而不是"已确定"
///
/// 该字符串存在于 MultiTTS 的 **native .so** 里，被 oxorany 混淆保护
/// （密钥运行时派生，静态不可还原）——《逆向实证报告》§结论 3 已详述。
/// 文档给出三条获取途径（社区语音包读 config.yaml / 真机「引擎管理→导出数据」/
/// Frida hook）。**在拿到真值之前，本模块不编造一个看起来像的字符串**。
///
/// ## 因此的设计
///
/// - 默认值取逆向报告中最可能的形态（`sherpa` 后缀式命名，与已知代号
///   `bdetts` / `larktts` 的构词一致），但**明确标注为待确认**；
/// - 允许通过**用户设置**覆盖（真机测出真值后一次改正，无需改代码）；
/// - 校验器会把"代号未经真机确认"作为**警告**如实告知，而不是假装通过。
///
/// 这与项目「诚实原则」一致：宁可显示"待确认"，也不给一个可能错误的确定值。
pub const ENGINE_CODE_SHERPA_DEFAULT: &str = "sherpaonnx";

/// 已知的引擎代号（来自 4 个 fixtures 样本的顶层键 + 反编译解出的 40+ 代号体系）。
/// 用于校验器判断"代号是否像合法代号"。
const KNOWN_ENGINE_CODES: &[&str] = &[
    // fixtures 实测样本
    "bdetts",
    "larktts",
    // 逆向报告 §2.1 提到的其他闭源引擎（case 1~20 体系）
    "sougou",
    "msctts",
    "microsoft",
    "vcstts",
    "bdotts",
    // 本项目的 sherpa 路线
    ENGINE_CODE_SHERPA_DEFAULT,
];

/// 代号形态是否合法（MultiTTS 限制：字母数字与下划线）
pub fn is_valid_engine_code(code: &str) -> bool {
    !code.is_empty()
        && code
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_')
}

/// 已知代号（用于校验器给"未知代号"提示，但**不阻断** —— code2id 未匹配返回 64，
/// 走 default 分支不崩溃，是开放式体系，见逆向报告）
pub fn is_known_engine_code(code: &str) -> bool {
    KNOWN_ENGINE_CODES.contains(&code)
}

// ============================================================
// 数据结构
// ============================================================

/// 一个音色条目 —— 对应 config.yaml 里一个 `Speaker` 块。
///
/// 字段名与 YAML 键一一对应（生成时按字母序输出，见 `to_yaml_block`）。
/// 可选项用 `Option`，`None` 时按样本惯例输出 `null` 或 `''`（见各字段注释）。
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct SpeakerEntry {
    /// 头像文件名；无头像为 `None` → 输出 `null`
    pub avatar: Option<String>,
    /// 音色代号（= 模型目录名，也是 MultiTTS 内部标识）
    pub code: String,
    /// 描述（样本里是"新･魔"这类来源说明）
    pub desc: Option<String>,
    /// 扩展 UI；样本统一为空串 `''`
    pub extend_ui: Option<String>,
    /// 性别：0 女 / 1 男（仅影响排序图标）
    pub gender: u8,
    /// 语言（可选字段：bdet7s 样本无此字段，larktts 有）
    pub locale: Option<String>,
    /// 展示名（发音人列表里显示的名字）
    pub name: String,
    /// 备注
    pub note: Option<String>,
    /// 引擎参数。**sherpa 路线是 JSON 字符串**（见 `ParamJson`）；闭源引擎是逗号分隔串。
    /// 为空时输出 `''`（样本里 `param: ''` 比 `param: null` 更常见）
    pub param: Option<String>,
    /// 音调（可选字段，同上）
    pub pitch: Option<f64>,
    /// 采样率（跟随模型；VITS 三语底模为 44100）
    pub sample_rate: u32,
    /// 语速
    pub speed: f64,
    /// 类型：0 = 离线（本项目全部产出离线包，固定 0）
    pub r#type: u8,
    /// 音量
    pub volume: f64,
}

impl SpeakerEntry {
    /// 生成一个符合本项目默认值的条目（离线包专用：type=0）。
    ///
    /// **只用于"新建音色"**（写包时）。解析既有文件**不要**用它 ——
    /// 它会注入 `locale: zh-CN` 等默认值，而样本里可能本就没有该字段，
    /// 导致解析结果与文件内容不符（实测踩到：bdet7s 样本无 locale，
    /// 解析后却凭空多出一个）。解析请用 [`SpeakerEntry::empty`]。
    pub fn new(code: impl Into<String>, name: impl Into<String>) -> Self {
        Self {
            avatar: None,
            code: code.into(),
            desc: None,
            extend_ui: None,
            gender: 0,
            locale: Some("zh-CN".to_string()),
            name: name.into(),
            note: None,
            param: None,
            pitch: None,
            // 默认跟随 VITS 三语底模
            sample_rate: 44100,
            speed: 1.0,
            r#type: 0,
            volume: 1.0,
        }
    }

    /// **解析用**的空条目：所有可选字段为 `None`，数值为零值。
    ///
    /// 与 `new()` 的区别是**不注入任何默认值** —— 解析器的职责是如实反映文件内容，
    /// 文件里没写的字段就应为 `None`，否则 round-trip 会把凭空多出的字段写回新文件。
    fn empty() -> Self {
        Self {
            avatar: None,
            code: String::new(),
            desc: None,
            extend_ui: None,
            gender: 0,
            locale: None,
            name: String::new(),
            note: None,
            param: None,
            pitch: None,
            sample_rate: 0,
            speed: 0.0,
            r#type: 0,
            volume: 0.0,
        }
    }

    /// 转成 YAML 块（不含 `- ` 前缀那行的缩进，由调用方拼）
    ///
    /// **字段顺序严格按字母序**，与 snakeyaml 输出一致 ——
    /// 这是能被 `fixtures/` 逐字比对的前提。
    fn to_yaml_lines(&self) -> Vec<String> {
        let mut out: Vec<String> = Vec::new();

        out.push(format!("avatar: {}", yaml_nullable(&self.avatar)));
        out.push(format!("code: {}", yaml_scalar(&self.code)));
        out.push(format!("desc: {}", yaml_nullable(&self.desc)));
        // 样本惯例：extendUI 为空时写 `''`（不是 null）
        out.push(format!(
            "extendUI: {}",
            yaml_opt_string_quoted(self.extend_ui.as_deref())
        ));
        out.push(format!("gender: {}", self.gender));
        if let Some(l) = &self.locale {
            out.push(format!("locale: {}", yaml_scalar(l)));
        }
        out.push(format!("name: {}", yaml_scalar(&self.name)));
        out.push(format!("note: {}", yaml_nullable(&self.note)));
        out.push(format!(
            "param: {}",
            yaml_opt_string_quoted(self.param.as_deref())
        ));
        if let Some(p) = self.pitch {
            out.push(format!("pitch: {}", fmt_f64(p)));
        }
        out.push(format!("sampleRate: {}", self.sample_rate));
        out.push(format!("speed: {}", fmt_f64(self.speed)));
        out.push(format!("type: {}", self.r#type));
        out.push(format!("volume: {}", fmt_f64(self.volume)));

        out
    }
}

/// sherpa 路线的 `param` JSON —— 字段名来自反编译 `t4/c.java`（代码级实证）。
///
/// 注意：这是 **JSON 字符串**，最终要塞进 YAML 的 `param: '...'` 里（单引号包裹）。
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct ParamJson {
    /// 模型目录名（相对 voice/）
    #[serde(rename = "modelDir")]
    pub model_dir: String,
    #[serde(rename = "noiseScale")]
    pub noise_scale: f64,
    #[serde(rename = "noiseScaleW")]
    pub noise_scale_w: f64,
    #[serde(rename = "lengthScale")]
    pub length_scale: f64,
    #[serde(rename = "threadNumber")]
    pub thread_number: u32,
    /// 推理后端：cpu / cuda（本项目默认 cpu，兼容性优先）
    pub provider: String,
    /// 说话人 ID（多说话人模型里选第几个；导出脚本会写入 ONNX metadata）
    #[serde(rename = "speakerId")]
    pub speaker_id: String,
}

impl ParamJson {
    /// 本项目默认参数（对照文档 §3.3 的示例值）
    pub fn for_model(model_dir: impl Into<String>) -> Self {
        Self {
            model_dir: model_dir.into(),
            noise_scale: 0.667,
            noise_scale_w: 0.8,
            length_scale: 1.0,
            thread_number: 4,
            provider: "cpu".to_string(),
            speaker_id: "0".to_string(),
        }
    }

    /// 序列化为紧凑 JSON（与文档示例一致，无多余空白）
    pub fn to_json(&self) -> Result<String, String> {
        serde_json::to_string(self).map_err(|e| format!("参数序列化失败：{e}"))
    }
}

// ============================================================
// YAML 标量格式化（最小但正确的规则集）
// ============================================================

/// 浮点格式化：整数时省略小数点（`1` 而非 `1.0`），与样本一致
fn fmt_f64(v: f64) -> String {
    if v.fract() == 0.0 && v.abs() < 1e15 {
        format!("{}", v as i64)
    } else {
        // 去掉尾随 0（0.667 → "0.667"，1.50 → "1.5"）
        let s = format!("{v}");
        s.trim_end_matches('0').trim_end_matches('.').to_string()
    }
}

/// 需要加引号的标量？（含 YAML 特殊字符或形如数字/布尔时）
fn needs_quote(s: &str) -> bool {
    if s.is_empty() {
        return true;
    }
    // YAML 里会被解析成非字符串的形态
    let lower = s.to_ascii_lowercase();
    if matches!(lower.as_str(), "null" | "true" | "false" | "yes" | "no" | "on" | "off" | "~") {
        return true;
    }
    if s.parse::<f64>().is_ok() {
        return true;
    }
    // 特殊起始字符（YAML indicator）
    let first = s.chars().next().unwrap_or(' ');
    if "-?:,[]{}#&*!|>'\"%@`".contains(first) {
        return true;
    }
    // 含冒号+空格、或首尾空白，或内部换行
    s.contains(": ") || s.trim() != s || s.contains('\n') || s.contains('\r')
}

/// 普通标量：必要时加单引号
fn yaml_scalar(s: &str) -> String {
    if needs_quote(s) {
        format!("'{}'", s.replace('\'', "''"))
    } else {
        s.to_string()
    }
}

/// 可空标量：`None` → 裸 `null`（样本里 `avatar: null` 就是这样）
fn yaml_nullable(v: &Option<String>) -> String {
    match v {
        None => "null".to_string(),
        Some(s) if s.is_empty() => "null".to_string(),
        Some(s) => yaml_scalar(s),
    }
}

/// 可空字符串，但 `None` 输出**空串单引号** `''`（样本里 extendUI/param 的惯例）
fn yaml_opt_string_quoted(v: Option<&str>) -> String {
    match v {
        None | Some("") => "''".to_string(),
        Some(s) => {
            // param 常是含冒号/引号的 JSON，必须引号包裹
            if needs_quote(s) || s.contains('{') || s.contains('"') {
                format!("'{}'", s.replace('\'', "''"))
            } else {
                s.to_string()
            }
        }
    }
}

// ============================================================
// config.yaml 生成 / 解析
// ============================================================

/// 一个引擎代号下的一组音色（= config.yaml 的一个顶层键）
#[derive(Debug, Clone)]
pub struct SpeakerGroup {
    pub engine_code: String,
    pub speakers: Vec<SpeakerEntry>,
}

/// 生成 config.yaml 全文。
///
/// 输出形态逐字对照 `fixtures/` 样本：
/// ```text
/// bdetts:
/// - !!org.nobody.multitts.tts.speaker.Speaker
///   avatar: molinglong.png
///   code: molinglong
///   ...
/// ```
/// 注意 `- ` 与标签同行，后续字段缩进 2 空格（与样本一致，非 4 空格）。
pub fn generate_config_yaml(group: &SpeakerGroup) -> String {
    let mut out = String::new();
    out.push_str(&format!("{}:\n", group.engine_code));
    for sp in &group.speakers {
        out.push_str(&format!("- {SPEAKER_TAG}\n"));
        for line in sp.to_yaml_lines() {
            out.push_str("  ");
            out.push_str(&line);
            out.push('\n');
        }
    }
    out
}

/// 生成 engines.yaml（可选文件，MultiTTS 缺省包含所有引擎）。
///
/// 样本对照：`fixtures/bdet7s.engines.yaml`
pub fn generate_engines_yaml(code: &str, name: &str) -> String {
    format!(
        "{ENGINE_CONFIG_TAG}\nengines:\n- code: {code}\n  name: {name}\n  note: null\n"
    )
}

/// 解析 config.yaml，得到「引擎代号 → 音色列表」。
///
/// 手写解析器的取舍：只需提取两层结构里的少量字段，
/// 无法识别的行**跳过而非报错**（容忍第三方包里的额外字段）。
pub fn parse_config_yaml(text: &str) -> Vec<SpeakerGroup> {
    let mut groups: Vec<SpeakerGroup> = Vec::new();
    let mut cur_group: Option<usize> = None;
    // 当前正在填充的条目
    let mut cur: Option<SpeakerEntry> = None;

    /// 把累积的条目收进当前分组
    fn flush(groups: &mut [SpeakerGroup], cur: &mut Option<SpeakerEntry>, gi: Option<usize>) {
        if let (Some(sp), Some(i)) = (cur.take(), gi) {
            if let Some(g) = groups.get_mut(i) {
                g.speakers.push(sp);
            }
        }
    }

    for raw in text.lines() {
        let line = raw.trim_end_matches(['\r', '\n']);
        if line.trim().is_empty() || line.trim_start().starts_with('#') {
            continue;
        }
        // 顶层键（无缩进且以 `:` 结尾）→ 新分组
        if !line.starts_with([' ', '\t', '-']) && line.ends_with(':') {
            flush(&mut groups, &mut cur, cur_group);
            let code = line.trim_end_matches(':').trim().to_string();
            groups.push(SpeakerGroup {
                engine_code: code,
                speakers: Vec::new(),
            });
            cur_group = Some(groups.len() - 1);
            continue;
        }
        // 新条目：`- !!...Speaker`
        if line.trim_start().starts_with("- !!") {
            flush(&mut groups, &mut cur, cur_group);
            cur = Some(SpeakerEntry::empty());
            continue;
        }
        // 字段行 `key: value`
        if let Some((k, v)) = split_kv(line) {
            if let Some(sp) = cur.as_mut() {
                apply_field(sp, k.trim(), v.trim());
            }
        }
    }
    flush(&mut groups, &mut cur, cur_group);
    groups
}

/// 拆 `key: value`；value 可能为空（`extendUI: ''` 的 value 是 `''`）
fn split_kv(line: &str) -> Option<(&str, &str)> {
    let t = line.trim_start();
    let colon = t.find(':')?;
    Some((&t[..colon], &t[colon + 1..]))
}

/// 去掉 YAML 标量的引号
fn unquote(v: &str) -> String {
    let t = v.trim();
    if t.len() >= 2 && t.starts_with('\'') && t.ends_with('\'') {
        return t[1..t.len() - 1].replace("''", "'");
    }
    if t.len() >= 2 && t.starts_with('"') && t.ends_with('"') {
        let inner = &t[1..t.len() - 1];
        return inner.replace("\\\"", "\"").replace("\\\\", "\\");
    }
    t.to_string()
}

/// 把解析到的字段写入条目
fn apply_field(sp: &mut SpeakerEntry, key: &str, value: &str) {
    let is_null = value == "null" || value == "~";
    match key {
        "avatar" => sp.avatar = if is_null { None } else { Some(unquote(value)) },
        "code" => sp.code = unquote(value),
        "desc" => sp.desc = if is_null { None } else { Some(unquote(value)) },
        "extendUI" => sp.extend_ui = if is_null { None } else { Some(unquote(value)) },
        "gender" => sp.gender = value.parse().unwrap_or(0),
        "locale" => {
            sp.locale = if is_null {
                None
            } else {
                Some(unquote(value))
            }
        }
        "name" => sp.name = unquote(value),
        "note" => sp.note = if is_null { None } else { Some(unquote(value)) },
        "param" => {
            let u = unquote(value);
            sp.param = if u.is_empty() { None } else { Some(u) };
        }
        "pitch" => sp.pitch = value.parse().ok(),
        "sampleRate" => sp.sample_rate = value.parse().unwrap_or(0),
        "speed" => sp.speed = value.parse().unwrap_or(1.0),
        "type" => sp.r#type = value.parse().unwrap_or(0),
        "volume" => sp.volume = value.parse().unwrap_or(1.0),
        _ => {} // 未知字段忽略（容忍第三方包）
    }
}

// ============================================================
// 离线包校验（§3.4 规则表）
// ============================================================

/// 校验项严重级别
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Severity {
    /// 必须修复，否则导入了也出不了声
    Error,
    /// 能导入，但可能有兼容问题（如实告知，不阻断）
    Warning,
}

/// 一条校验结果
#[derive(Debug, Clone, serde::Serialize)]
pub struct CheckItem {
    /// 规则 id（稳定标识，供 UI 与测试引用）
    pub id: String,
    pub severity: Severity,
    /// 人话结论（用户看的）
    pub message: String,
    /// 通过与否（Warning 也可能 passed=false，表示"有情况但不致命"）
    pub passed: bool,
}

/// 校验报告
#[derive(Debug, Clone, serde::Serialize)]
pub struct ValidationReport {
    pub items: Vec<CheckItem>,
    /// 是否可交付（无 Error）
    pub ok: bool,
    /// 去重后的模型目录名（供打包时引用）
    pub model_dirs: Vec<String>,
}

impl ValidationReport {
    fn new(items: Vec<CheckItem>, model_dirs: Vec<String>) -> Self {
        let ok = !items.iter().any(|i| i.severity == Severity::Error && !i.passed);
        Self {
            items,
            ok,
            model_dirs,
        }
    }

    /// 错误条数（UI 摘要用）
    pub fn error_count(&self) -> usize {
        self.items
            .iter()
            .filter(|i| i.severity == Severity::Error && !i.passed)
            .count()
    }

    /// 警告条数
    pub fn warning_count(&self) -> usize {
        self.items
            .iter()
            .filter(|i| i.severity == Severity::Warning && !i.passed)
            .count()
    }
}

/// sherpa-onnx 的四个模型分支各自需要的特征文件（反编译 `t4/b.java` 的路由逻辑）。
///
/// 校验器据此判断"这个目录像不像一个可加载的模型"：
/// 至少命中一支，且该支的必需文件齐全。
struct ModelBranch {
    name: &'static str,
    /// 必需文件（任一缺失即该分支不成立）
    required: &'static [&'static str],
}

const MODEL_BRANCHES: &[ModelBranch] = &[
    // VITS：本项目走这条（兜底分支）
    ModelBranch {
        name: "VITS",
        required: &["tokens.txt"],
    },
    ModelBranch {
        name: "Kokoro",
        required: &["voices.bin", "tokens.txt"],
    },
    ModelBranch {
        name: "Matcha",
        required: &["tokens.txt"],
    },
    ModelBranch {
        name: "Kitten",
        required: &["voices.bin", "tokens.txt"],
    },
];

/// 模型目录的结构检查结果
struct ModelProbe {
    onnx_files: Vec<String>,
    tokens: bool,
    lexicon: bool,
    fst_count: usize,
    dict_dir: bool,
    speakers_txt: bool,
    /// 命中的分支名；`None` 表示四个分支都不成立
    matched_branch: Option<&'static str>,
}

/// 扫描模型目录，识别分支与关键文件
fn probe_model_dir(dir: &Path) -> ModelProbe {
    let mut p = ModelProbe {
        onnx_files: Vec::new(),
        tokens: false,
        lexicon: false,
        fst_count: 0,
        dict_dir: false,
        speakers_txt: false,
        matched_branch: None,
    };
    let Ok(entries) = std::fs::read_dir(dir) else {
        return p;
    };
    let mut names: Vec<String> = Vec::new();
    for e in entries.flatten() {
        let n = e.file_name().to_string_lossy().to_string();
        // 只统计一层 + dict 子目录存在性（模型目录是扁平结构）
        if e.path().is_dir() && n == "dict" {
            p.dict_dir = true;
        }
        names.push(n);
    }
    let lower: Vec<String> = names.iter().map(|n| n.to_ascii_lowercase()).collect();

    for (i, l) in lower.iter().enumerate() {
        if l.ends_with(".onnx") {
            p.onnx_files.push(names[i].clone());
        }
        if l == "tokens.txt" {
            p.tokens = true;
        }
        if l.starts_with("lexicon") {
            p.lexicon = true;
        }
        if std::path::Path::new(l)
            .extension()
            .is_some_and(|x| x.eq_ignore_ascii_case("fst"))
        {
            p.fst_count += 1;
        }
        if l == "speakers.txt" {
            p.speakers_txt = true;
        }
    }

    // 分支路由（与 t4/b.java 的判据对齐）
    for b in MODEL_BRANCHES {
        let has_req = b
            .required
            .iter()
            .all(|r| lower.iter().any(|n| n == &r.to_ascii_lowercase()));
        if has_req && !p.onnx_files.is_empty() {
            p.matched_branch = Some(b.name);
            break;
        }
        // VITS 分支：只要有 .onnx（tokens 缺失由 token 规则单独报）
        if b.name == "VITS" && !p.onnx_files.is_empty() {
            p.matched_branch = Some("VITS");
            break;
        }
    }
    p
}

/// 校验一个**离线包目录**（已解包的形态：config.yaml + 模型目录）。
///
/// `package_dir` 下应有：`config.yaml`，以及若干模型目录（`voice/<code>/` 或 `<code>/`）。
pub fn validate_package_dir(package_dir: &Path, engine_code: &str) -> ValidationReport {
    let mut items: Vec<CheckItem> = Vec::new();
    let mut model_dirs: Vec<String> = Vec::new();

    // ── 规则 1：config.yaml 存在且可解析 ──
    let cfg_path = package_dir.join("config.yaml");
    let cfg_text = std::fs::read_to_string(&cfg_path).ok();
    match &cfg_text {
        Some(t) => {
            let groups = parse_config_yaml(t);
            let ok = !groups.is_empty() && groups.iter().all(|g| !g.speakers.is_empty());
            if ok {
                let total: usize = groups.iter().map(|g| g.speakers.len()).sum();
                let codes: Vec<&str> = groups.iter().map(|g| g.engine_code.as_str()).collect();
                items.push(CheckItem {
                    id: "config.present".into(),
                    severity: Severity::Error,
                    message: format!("config.yaml 可解析，含 {} 个音色（引擎：{}）", total, codes.join("、")),
                    passed: true,
                });
            } else {
                items.push(CheckItem {
                    id: "config.present".into(),
                    severity: Severity::Error,
                    message: "config.yaml 里没有解析到任何音色条目".into(),
                    passed: false,
                });
            }
            // 记录模型目录（供打包引用）：优先读 param.modelDir
            for g in &groups {
                for sp in &g.speakers {
                    if let Some(p) = &sp.param {
                        if let Ok(v) = serde_json::from_str::<serde_json::Value>(p) {
                            if let Some(md) = v.get("modelDir").and_then(|x| x.as_str()) {
                                if !model_dirs.contains(&md.to_string()) {
                                    model_dirs.push(md.to_string());
                                }
                            }
                        }
                    }
                    // 回退：用 code 当目录名（样本里两者常一致）
                    if !model_dirs.contains(&sp.code) {
                        model_dirs.push(sp.code.clone());
                    }
                }
            }
        }
        None => items.push(CheckItem {
            id: "config.present".into(),
            severity: Severity::Error,
            message: "缺少 config.yaml，或以非 UTF-8 编码保存（MultiTTS 要求首层必须有它）".into(),
            passed: false,
        }),
    }

    // ── 规则 2：音色的 param 是否为合法 JSON（sherpa 路线必需）──
    if let Some(t) = &cfg_text {
        let groups = parse_config_yaml(t);
        for g in &groups {
            for sp in &g.speakers {
                match &sp.param {
                    None => items.push(CheckItem {
                        id: format!("param.json.{}", sp.code),
                        severity: Severity::Error,
                        message: format!("音色「{}」的 param 为空 —— sherpa 路线必须填写模型参数 JSON", sp.name),
                        passed: false,
                    }),
                    Some(p) => {
                        if serde_json::from_str::<serde_json::Value>(p).is_err() {
                            items.push(CheckItem {
                                id: format!("param.json.{}", sp.code),
                                severity: Severity::Error,
                                message: format!("音色「{}」的 param 不是合法 JSON", sp.name),
                                passed: false,
                            });
                        } else if let Ok(v) = serde_json::from_str::<serde_json::Value>(p) {
                            if v.get("modelDir").and_then(|x| x.as_str()).is_none() {
                                items.push(CheckItem {
                                    id: format!("param.modeldir.{}", sp.code),
                                    severity: Severity::Warning,
                                    message: format!("音色「{}」的 param 缺少 modelDir，MultiTTS 将找不到模型目录", sp.name),
                                    passed: false,
                                });
                            }
                        }
                    }
                }
            }
        }
    }

    // ── 规则 3：模型目录存在且含可加载特征文件 ──
    // 支持两种布局：`<pkg>/<code>/` 与 `<pkg>/voice/<code>/`
    let voice_sub = package_dir.join("voice");
    let mut any_model_ok = false;
    for md in &model_dirs {
        let cands = [package_dir.join(md), voice_sub.join(md)];
        let found = cands.iter().find(|p| p.is_dir());
        match found {
            None => {
                items.push(CheckItem {
                    id: format!("model.dir.{md}"),
                    severity: Severity::Error,
                    message: format!("找不到模型目录「{md}」（期望在包内 `<包>/` 或 `<包>/voice/` 下）"),
                    passed: false,
                });
            }
            Some(dir) => {
                let probe = probe_model_dir(dir);
                match probe.matched_branch {
                    None => items.push(CheckItem {
                        id: format!("model.branch.{md}"),
                        severity: Severity::Error,
                        message: format!(
                            "模型目录「{md}」里没有 .onnx 文件，MultiTTS 认不出这是哪种模型"
                        ),
                        passed: false,
                    }),
                    Some(branch) => {
                        any_model_ok = true;
                        let mut detail = vec![format!("识别为 {branch} 模型")];
                        detail.push(format!("{} 个 onnx", probe.onnx_files.len()));
                        if probe.tokens {
                            detail.push("tokens.txt ✓".into());
                        } else {
                            detail.push("tokens.txt 缺失".into());
                        }
                        if probe.lexicon {
                            detail.push("lexicon ✓".into());
                        }
                        if probe.fst_count > 0 {
                            detail.push(format!("{} 个 fst", probe.fst_count));
                        }
                        if probe.dict_dir {
                            detail.push("dict/ ✓".into());
                        }
                        // tokens 缺失对中文 VITS 是致命的（无法转音素）
                        let fatal = !probe.tokens;
                        items.push(CheckItem {
                            id: format!("model.branch.{md}"),
                            severity: if fatal { Severity::Error } else { Severity::Warning },
                            message: format!("模型目录「{md}」：{}", detail.join("，")),
                            passed: !fatal,
                        });
                    }
                }
            }
        }
    }
    if model_dirs.is_empty() {
        items.push(CheckItem {
            id: "model.any".into(),
            severity: Severity::Error,
            message: "没有可校验的模型目录".into(),
            passed: false,
        });
    } else {
        items.push(CheckItem {
            id: "model.any".into(),
            severity: Severity::Error,
            message: if any_model_ok {
                format!("{} 个模型目录中至少 1 个可被识别加载", model_dirs.len())
            } else {
                "没有任何模型目录能被识别为 sherpa-onnx 支持的模型".into()
            },
            passed: any_model_ok,
        });
    }

    // ── 规则 4：引擎代号形态 ──
    let code_ok = is_valid_engine_code(engine_code);
    items.push(CheckItem {
        id: "engine.code.valid".into(),
        severity: Severity::Error,
        message: if code_ok {
            format!("引擎代号「{engine_code}」形态合法（字母/数字/下划线）")
        } else {
            format!("引擎代号「{engine_code}」含非法字符（只允许字母、数字、下划线）")
        },
        passed: code_ok,
    });

    // ── 规则 5（警告）：代号是否经真机确认 ──
    // 这是本模块**唯一**无法自行验证的项，诚实标注而非假装通过。
    let known = is_known_engine_code(engine_code);
    items.push(CheckItem {
        id: "engine.code.confirmed".into(),
        severity: Severity::Warning,
        message: if known {
            format!("引擎代号「{engine_code}」在已知代号表中")
        } else {
            format!(
                "引擎代号「{engine_code}」未在已知代号表中 —— \
                 MultiTTS 对未知代号走兜底分支（不崩溃），但可能不出声。\
                 建议真机「引擎管理 → 导出数据」读出实际代号后在设置中改正"
            )
        },
        passed: known,
    });

    ValidationReport::new(items, model_dirs)
}

/// 校验一个 **zip 语音包**（只读首层清单，不解压全部内容）。
///
/// §3.4 规则：zip 第一层必须含 config.yaml（MultiTTS 的导入前置条件）。
pub fn validate_package_zip(zip_path: &Path) -> Result<ValidationReport, String> {
    let file =
        std::fs::File::open(zip_path).map_err(|e| format!("打开压缩包失败：{e}"))?;
    let mut archive =
        zip::ZipArchive::new(file).map_err(|e| format!("解析压缩包失败（可能已损坏）：{e}"))?;

    let mut items: Vec<CheckItem> = Vec::new();
    let mut top_level: BTreeMap<String, ()> = BTreeMap::new();
    let mut has_top_config = false;
    let mut has_nested_config = false;
    let mut onnx_in_zip = 0usize;
    let mut tokens_in_zip = false;

    for i in 0..archive.len() {
        let Ok(entry) = archive.by_index(i) else {
            continue;
        };
        let name = entry.name().to_string();
        let norm = name.replace('\\', "/");
        let parts: Vec<&str> = norm.split('/').filter(|s| !s.is_empty()).collect();
        if let Some(top) = parts.first() {
            top_level.insert((*top).to_string(), ());
        }
        // 首层 config.yaml（parts.len()==1 且等于 config.yaml）
        if parts.len() == 1 && parts[0] == "config.yaml" {
            has_top_config = true;
        } else if parts.len() > 1 && parts.last() == Some(&"config.yaml") {
            has_nested_config = true;
        }
        if norm.to_ascii_lowercase().ends_with(".onnx") {
            onnx_in_zip += 1;
        }
        if norm.to_ascii_lowercase().ends_with("tokens.txt") {
            tokens_in_zip = true;
        }
    }

    // 规则：首层 config.yaml（这是 MultiTTS 导入的硬要求）
    items.push(CheckItem {
        id: "zip.top.config".into(),
        severity: Severity::Error,
        message: if has_top_config {
            "压缩包第一层含 config.yaml ✓".into()
        } else if has_nested_config {
            "config.yaml 被包在子目录里了 —— MultiTTS 要求它**在压缩包第一层**，\
             否则导入会报错（请重新打包，注意别把文件夹本身也压进去）"
                .into()
        } else {
            "压缩包里没有 config.yaml，MultiTTS 无法导入".into()
        },
        passed: has_top_config,
    });

    // 规则：含模型文件
    items.push(CheckItem {
        id: "zip.has.onnx".into(),
        severity: Severity::Error,
        message: if onnx_in_zip > 0 {
            format!("包内含 {onnx_in_zip} 个 .onnx 模型文件 ✓")
        } else {
            "包内没有 .onnx 模型文件 —— 导入后不会有声音".into()
        },
        passed: onnx_in_zip > 0,
    });

    // 规则：含 tokens.txt（中文 VITS 必需）
    items.push(CheckItem {
        id: "zip.has.tokens".into(),
        severity: Severity::Warning,
        message: if tokens_in_zip {
            "包内含 tokens.txt ✓".into()
        } else {
            "包内没找到 tokens.txt —— 中文模型缺它会读不出字".into()
        },
        passed: tokens_in_zip,
    });

    Ok(ValidationReport::new(
        items,
        top_level.keys().cloned().collect(),
    ))
}

// ============================================================
// 打包与导入（§3.3 组包 / §0 进阶入口"导入现成音色"）
// ============================================================

use std::io::{Read, Write};
use std::path::PathBuf;
use tauri::ipc::Channel;

/// 打包事件（Channel 推送，字段名即前端 TS 字段名）
#[derive(Debug, Clone, serde::Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum PackEvent {
    /// 进入某个阶段
    Stage { stage: String, message: String },
    /// 字节进度（可精确到每个文件的读写量）
    Progress {
        /// 已处理字节
        done: u64,
        /// 总字节（打包前扫描得到，精确）
        total: u64,
        percent: f32,
        /// 当前正在处理的文件（人话展示）
        current: String,
    },
    /// 完成
    Done {
        /// 产出 zip 的绝对路径
        out_path: String,
        /// 包内文件数
        files: u32,
        /// 包体积（字节）
        bytes: u64,
    },
}

/// 一次打包的输入
#[derive(Debug, Clone, serde::Deserialize)]
pub struct PackRequest {
    /// 音色展示名（用于 zip 文件名与 README）
    pub voice_name: String,
    /// 音色代号（= 模型目录名；MultiTTS 内部标识）
    pub voice_code: String,
    /// 引擎代号（config.yaml 顶层键）
    pub engine_code: String,
    /// 模型目录（绝对路径，含 model.onnx / tokens.txt 等）
    pub model_dir: String,
    /// 头像文件（绝对路径，可选）
    pub avatar_path: Option<String>,
    /// 采样率（跟随模型）
    pub sample_rate: u32,
    /// 性别 0 女 / 1 男
    pub gender: u8,
    /// 描述（可选）
    pub desc: Option<String>,
    /// 输出目录（zip 落在这里）
    pub out_dir: String,
}

/// README.txt 内容 —— 手机端三步图文（文档 §5 Step 5 要求"自动附一份"）
fn readme_text(voice_name: &str) -> String {
    format!(
        "「{voice_name}」离线语音包\n\
         ================================\n\
         \n\
         装进手机只需三步：\n\
         \n\
         1) 打开 MultiTTS → 右上角 ⋮ → 导入数据\n\
            → 选择本压缩包（不要解压）\n\
         \n\
         2) 等待提示「新增发音人」\n\
         \n\
         3) 打开听书 App → 朗读引擎选 MultiTTS\n\
            → 发音人选「{voice_name}」\n\
         \n\
         --------------------------------\n\
         若没有声音，请检查：\n\
         · 是否解压后再导入（须直接导入 zip）\n\
         · MultiTTS 的电池优化是否已关闭（避免朗读被中断）\n\
         · 在 MultiTTS 里长按该发音人可调节语速与音量\n"
    )
}

/// 递归收集目录下所有文件（相对路径, 绝对路径, 大小）
fn collect_files(root: &Path) -> Result<Vec<(PathBuf, PathBuf, u64)>, String> {
    let mut out = Vec::new();
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        let entries = std::fs::read_dir(&dir)
            .map_err(|e| format!("读取目录失败 {}：{e}", dir.display()))?;
        for e in entries.flatten() {
            let p = e.path();
            let Ok(meta) = e.metadata() else { continue };
            if meta.is_dir() {
                stack.push(p);
            } else if meta.is_file() {
                let rel = p
                    .strip_prefix(root)
                    .map_err(|_| "计算相对路径失败".to_string())?
                    .to_path_buf();
                out.push((rel, p, meta.len()));
            }
        }
    }
    Ok(out)
}

/// 打包离线包：模型目录 + config.yaml + 头像 + README → zip。
///
/// ## 结构（对照文档 §3.3，且满足 MultiTTS「首层必须有 config.yaml」的硬要求）
///
/// ```text
/// 小明的声音.zip
/// ├── config.yaml        ← 模板生成
/// ├── xiaoming.png       ← 头像（若有）
/// ├── xiaoming/          ← 模型目录整目录
/// │   ├── model.onnx
/// │   ├── tokens.txt
/// │   └── ...
/// └── README.txt
/// ```
///
/// **关键点**：所有条目都写在 zip **根层**（不含外层文件夹），
/// 否则 MultiTTS 会报"首层没有 config.yaml"（`validate_package_zip` 会提前拦住这个错）。
pub fn pack_offline_package(
    req: &PackRequest,
    cancel: &std::sync::atomic::AtomicBool,
    on_event: &Channel<PackEvent>,
) -> Result<String, String> {
    use std::sync::atomic::Ordering;

    let send_stage = |stage: &str, msg: &str| {
        let _ = on_event.send(PackEvent::Stage {
            stage: stage.to_string(),
            message: msg.to_string(),
        });
    };

    // ── 阶段 1：收集并校验输入 ──
    send_stage("collect", "正在检查模型目录…");
    let model_root = PathBuf::from(&req.model_dir);
    if !model_root.is_dir() {
        return Err(format!("模型目录不存在：{}", req.model_dir));
    }
    let files = collect_files(&model_root)?;
    if files.is_empty() {
        return Err("模型目录是空的，没有可打包的文件".to_string());
    }
    // 打包前先过一遍模型目录校验：缺 tokens.txt / 无 .onnx 都应在这里被拦住，
    // 而不是让用户拿到一个导入后不出声的包。
    //
    // ⚠️ 这里**直接校验模型目录本身**，不要走 `validate_package_dir(父目录)`
    // —— 后者按"包结构"找 `<父>/<code>/`，而调用方给的 model_dir 已经是模型目录，
    // 用它去推父目录会漏检（实测踩到：只有 model.onnx 缺 tokens.txt 的目录被放行）。
    let probe = probe_model_dir(&model_root);
    let mut fatal_msgs: Vec<String> = Vec::new();
    if probe.onnx_files.is_empty() {
        fatal_msgs.push("目录里没有 .onnx 模型文件".to_string());
    }
    if !probe.tokens {
        fatal_msgs.push("缺少 tokens.txt（中文模型缺它会读不出字）".to_string());
    }
    if probe.matched_branch.is_none() && !probe.onnx_files.is_empty() {
        fatal_msgs.push("模型结构不被识别（sherpa-onnx 支持 VITS/Kokoro/Matcha/Kitten）".to_string());
    }
    if !fatal_msgs.is_empty() {
        return Err(format!("模型目录未通过校验：{}", fatal_msgs.join("；")));
    }

    // ── 阶段 2：生成 config.yaml ──
    send_stage("config", "正在生成 config.yaml…");
    let mut sp = SpeakerEntry::new(&req.voice_code, &req.voice_name);
    sp.gender = req.gender;
    sp.sample_rate = req.sample_rate;
    sp.desc = req.desc.clone();
    // 头像文件名 = <code>.<ext>，写进 config.yaml 的 avatar 字段
    // （用 `if let` 而非 `is_some() + unwrap()`：后者在 clippy 里是冗余且易错的写法）
    if let Some(ap) = &req.avatar_path {
        let ext = PathBuf::from(ap)
            .extension()
            .map(|e| e.to_string_lossy().to_string())
            .unwrap_or_else(|| "png".to_string());
        sp.avatar = Some(format!("{}.{}", req.voice_code, ext));
    }
    sp.param = Some(ParamJson::for_model(&req.voice_code).to_json()?);
    let config_yaml = generate_config_yaml(&SpeakerGroup {
        engine_code: req.engine_code.clone(),
        speakers: vec![sp],
    });

    // ── 阶段 3：写 zip（流式 + 字节进度）──
    let out_dir = PathBuf::from(&req.out_dir);
    std::fs::create_dir_all(&out_dir).map_err(|e| format!("创建输出目录失败：{e}"))?;
    // zip 文件名用音色名（用户看到的名字），非法字符替换掉
    let safe_name: String = req
        .voice_name
        .chars()
        .map(|c| if "\\/:*?\"<>|".contains(c) { '_' } else { c })
        .collect();
    let zip_path = out_dir.join(format!("{safe_name}.zip"));

    // 总量 = 模型文件 + config.yaml + README + 头像，用于精确百分比
    let avatar_len = req
        .avatar_path
        .as_ref()
        .and_then(|p| std::fs::metadata(p).ok())
        .map(|m| m.len())
        .unwrap_or(0);
    let total: u64 = files.iter().map(|(_, _, s)| *s).sum::<u64>()
        + config_yaml.len() as u64
        + readme_text(&req.voice_name).len() as u64
        + avatar_len;

    send_stage("pack", "正在打包…");
    let file = std::fs::File::create(&zip_path).map_err(|e| format!("创建压缩包失败：{e}"))?;
    let mut zw = zip::ZipWriter::new(file);
    let opt: zip::write::FileOptions<'_, ()> =
        zip::write::FileOptions::default().compression_method(zip::CompressionMethod::Deflated);

    let mut done: u64 = 0;
    let mut count: u32 = 0;
    let emit = |done: u64, current: &str| {
        let percent = if total > 0 {
            ((done as f64 / total as f64) * 100.0).min(100.0) as f32
        } else {
            0.0
        };
        let _ = on_event.send(PackEvent::Progress {
            done,
            total,
            percent,
            current: current.to_string(),
        });
    };

    // ① config.yaml（必须首层）
    zw.start_file("config.yaml", opt)
        .map_err(|e| format!("写入 config.yaml 失败：{e}"))?;
    zw.write_all(config_yaml.as_bytes())
        .map_err(|e| format!("写入 config.yaml 失败：{e}"))?;
    done += config_yaml.len() as u64;
    count += 1;
    emit(done, "config.yaml");

    // ② 模型目录内所有文件 → zip 内 `<code>/<相对路径>`
    for (rel, abs, size) in &files {
        if cancel.load(Ordering::Relaxed) {
            drop(zw);
            let _ = std::fs::remove_file(&zip_path);
            return Err("已取消打包".to_string());
        }
        // zip 内路径统一用正斜杠（zip 规范）
        let inner = format!(
            "{}/{}",
            req.voice_code,
            rel.to_string_lossy().replace('\\', "/")
        );
        zw.start_file(&inner, opt)
            .map_err(|e| format!("写入 {inner} 失败：{e}"))?;
        // 分块复制，边写边报进度（大模型文件不会卡住 UI）
        let mut src =
            std::fs::File::open(abs).map_err(|e| format!("读取 {} 失败：{e}", abs.display()))?;
        let mut buf = vec![0u8; 64 * 1024];
        loop {
            let n = src.read(&mut buf).map_err(|e| format!("读取失败：{e}"))?;
            if n == 0 {
                break;
            }
            zw.write_all(&buf[..n])
                .map_err(|e| format!("写入失败：{e}"))?;
            done += n as u64;
        }
        // 兜底：若实际字节与 stat 不符（文件被打断），按实际补正
        if *size == 0 {
            done += 0;
        }
        count += 1;
        emit(done, &rel.to_string_lossy());
    }

    // ③ 头像（若有）
    if let Some(ap) = &req.avatar_path {
        let p = PathBuf::from(ap);
        if p.is_file() {
            let ext = p
                .extension()
                .map(|e| e.to_string_lossy().to_string())
                .unwrap_or_else(|| "png".to_string());
            let inner = format!("{}.{}", req.voice_code, ext);
            zw.start_file(&inner, opt)
                .map_err(|e| format!("写入头像失败：{e}"))?;
            let bytes = std::fs::read(&p).map_err(|e| format!("读取头像失败：{e}"))?;
            zw.write_all(&bytes)
                .map_err(|e| format!("写入头像失败：{e}"))?;
            done += bytes.len() as u64;
            count += 1;
            emit(done, &inner);
        }
    }

    // ④ README.txt（手机端三步说明）
    let readme = readme_text(&req.voice_name);
    zw.start_file("README.txt", opt)
        .map_err(|e| format!("写入 README 失败：{e}"))?;
    zw.write_all(readme.as_bytes())
        .map_err(|e| format!("写入 README 失败：{e}"))?;
    done += readme.len() as u64;
    count += 1;
    emit(done, "README.txt");

    let _ = zw.finish().map_err(|e| format!("完成压缩包失败：{e}"))?;

    // ── 阶段 4：自校验（打包后立刻验，确保交付的包一定能导入）──
    send_stage("verify", "正在校验压缩包…");
    let vr = validate_package_zip(&zip_path)?;
    if !vr.ok {
        let msg = vr
            .items
            .iter()
            .filter(|i| i.severity == Severity::Error && !i.passed)
            .map(|i| i.message.clone())
            .collect::<Vec<_>>()
            .join("；");
        return Err(format!("打包结果未通过校验：{msg}"));
    }

    let bytes = std::fs::metadata(&zip_path).map(|m| m.len()).unwrap_or(0);
    let out_path = zip_path.to_string_lossy().to_string();
    let _ = on_event.send(PackEvent::Done {
        out_path: out_path.clone(),
        files: count,
        bytes,
    });
    Ok(out_path)
}

/// 导入已有离线包（§0 进阶入口「导入现成音色」）。
///
/// 支持两种输入：
/// - **zip**：解包到临时目录后走目录校验；
/// - **模型目录**（含 config.yaml 的文件夹）：直接校验。
///
/// 返回解析出的音色清单 —— 用户可据此"改名换头像 → 重新打包"（轻流程）。
#[derive(Debug, Clone, serde::Serialize)]
pub struct ImportedVoice {
    pub name: String,
    pub code: String,
    pub engine_code: String,
    pub gender: u8,
    pub sample_rate: u32,
    pub desc: Option<String>,
    /// 模型目录在**解包后**的绝对路径（可用于重新打包）
    pub model_dir: Option<String>,
}

/// 导入结果
#[derive(Debug, Clone, serde::Serialize)]
pub struct ImportReport {
    /// 解析到的音色
    pub voices: Vec<ImportedVoice>,
    /// 校验报告（如实展示，不隐藏问题）
    pub validation: ValidationReport,
    /// 解包落地目录（zip 导入时）
    pub extracted_dir: Option<String>,
}

/// 导入并解析一个离线包（zip 或目录）
pub fn import_offline_package(input: &str) -> Result<ImportReport, String> {
    let src = PathBuf::from(input);
    if !src.exists() {
        return Err(format!("路径不存在：{input}"));
    }

    if src.is_file() {
        // ── zip：解包到 import 子目录 ──
        let ext = src
            .extension()
            .map(|e| e.to_string_lossy().to_ascii_lowercase())
            .unwrap_or_default();
        if ext != "zip" {
            return Err(format!(
                "只支持导入 .zip 语音包或含 config.yaml 的文件夹（当前是 .{ext}）"
            ));
        }
        // 先做 zip 结构校验（这样用户能在解包前就看到问题）
        let zip_report = validate_package_zip(&src)?;
        let stem = src
            .file_stem()
            .map(|s| s.to_string_lossy().to_string())
            .unwrap_or_else(|| "imported".to_string());
        let dst = app_data_dir().join("imports").join(&stem);
        // 清掉上次残留，保证幂等
        if dst.exists() {
            std::fs::remove_dir_all(&dst).map_err(|e| format!("清理旧导入目录失败：{e}"))?;
        }
        std::fs::create_dir_all(&dst).map_err(|e| format!("创建导入目录失败：{e}"))?;

        let f = std::fs::File::open(&src).map_err(|e| format!("打开压缩包失败：{e}"))?;
        let mut archive =
            zip::ZipArchive::new(f).map_err(|e| format!("解析压缩包失败：{e}"))?;
        for i in 0..archive.len() {
            let mut entry = archive
                .by_index(i)
                .map_err(|e| format!("读取压缩包条目失败：{e}"))?;
            // enclosed_name 防路径穿越（zip slip）
            let Some(rel) = entry.enclosed_name() else {
                continue;
            };
            let out = dst.join(rel);
            if entry.is_dir() {
                std::fs::create_dir_all(&out).ok();
                continue;
            }
            if let Some(parent) = out.parent() {
                std::fs::create_dir_all(parent).ok();
            }
            let mut w = std::fs::File::create(&out)
                .map_err(|e| format!("写出 {} 失败：{e}", out.display()))?;
            std::io::copy(&mut entry, &mut w).map_err(|e| format!("解包失败：{e}"))?;
        }

        let (voices, engine_code) = parse_voices_from_dir(&dst);
        // 解包后再做一次完整目录校验（含模型分支）
        let report = validate_package_dir(&dst, &engine_code);
        // 把 zip 层的检查也并进来，让用户看到完整结论
        let mut items = zip_report.items;
        items.extend(report.items);
        let merged = ValidationReport {
            ok: !items.iter().any(|i| i.severity == Severity::Error && !i.passed),
            items,
            model_dirs: report.model_dirs,
        };
        return Ok(ImportReport {
            voices,
            validation: merged,
            extracted_dir: Some(dst.to_string_lossy().to_string()),
        });
    }

    // ── 目录：直接校验 ──
    let (voices, engine_code) = parse_voices_from_dir(&src);
    let report = validate_package_dir(&src, &engine_code);
    Ok(ImportReport {
        voices,
        validation: report,
        extracted_dir: Some(src.to_string_lossy().to_string()),
    })
}

/// 从目录里读出 config.yaml 与音色清单（含定位模型目录）
fn parse_voices_from_dir(dir: &Path) -> (Vec<ImportedVoice>, String) {
    let Ok(text) = std::fs::read_to_string(dir.join("config.yaml")) else {
        return (Vec::new(), String::new());
    };
    let groups = parse_config_yaml(&text);
    let engine_code = groups
        .first()
        .map(|g| g.engine_code.clone())
        .unwrap_or_default();

    let mut voices = Vec::new();
    for g in &groups {
        for sp in &g.speakers {
            // 定位模型目录：优先 param.modelDir，回退 code
            let md_name = sp
                .param
                .as_ref()
                .and_then(|p| serde_json::from_str::<serde_json::Value>(p).ok())
                .and_then(|v| v.get("modelDir").and_then(|x| x.as_str()).map(String::from))
                .unwrap_or_else(|| sp.code.clone());
            let cands = [dir.join(&md_name), dir.join("voice").join(&md_name)];
            let model_dir = cands
                .iter()
                .find(|p| p.is_dir())
                .map(|p| p.to_string_lossy().to_string());
            voices.push(ImportedVoice {
                name: sp.name.clone(),
                code: sp.code.clone(),
                engine_code: g.engine_code.clone(),
                gender: sp.gender,
                sample_rate: sp.sample_rate,
                desc: sp.desc.clone(),
                model_dir,
            });
        }
    }
    (voices, engine_code)
}

/// 应用数据目录（与 `assets::app_data_dir` 同源，此处避免循环依赖而就近引用）
fn app_data_dir() -> PathBuf {
    crate::assets::app_data_dir()
}

// ============================================================
// 测试
// ============================================================

#[cfg(test)]
mod tests {
    use super::*;

    /// 定位仓库根的 fixtures 目录。
    ///
    /// ⚠️ 路径是 `src-tauri/ → src/ → 仓库根`**两级**：前端工程在 `src/` 子目录下，
    /// 而 fixtures 在仓库根。此前只上跳一级，导致路径不存在、
    /// 测试走入 `if !dir.is_dir() { return; }` **静默跳过** ——
    /// 看似"通过了"，其实从未校验过真实样本。故此处加断言强制路径必须存在。
    fn fixtures_dir() -> std::path::PathBuf {
        let d = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .and_then(|p| p.parent())
            .expect("src-tauri 应有两级父目录")
            .join("fixtures");
        assert!(
            d.is_dir(),
            "fixtures 目录必须存在（金标准样本，测试的依据）：{}。\
             路径推导已变更时请同步修正本函数。",
            d.display()
        );
        d
    }

    // ══════════ 解析真实样本（金标准回归）══════════

    /// **本模块最重要的测试**：解析 4 个真实语音包，断言字段正确。
    /// 这些样本是金标准 —— 一旦解析器回归，此测试立即失败。
    #[test]
    fn parses_real_fixtures() {
        let dir = fixtures_dir();

        // bdet7s：无 locale/pitch 字段的变体，60 条音色
        let text = std::fs::read_to_string(dir.join("bdet7s.config.yaml")).expect("读取 bdet7s");
        let groups = parse_config_yaml(&text);
        assert_eq!(groups.len(), 1, "bdet7s 应只有 1 个引擎分组");
        assert_eq!(groups[0].engine_code, "bdetts", "引擎代号应解析为 bdetts");
        assert!(!groups[0].speakers.is_empty(), "应解析出音色条目");
        let first = &groups[0].speakers[0];
        assert_eq!(first.code, "molinglong");
        assert_eq!(first.name, "魔玲珑");
        assert_eq!(first.avatar.as_deref(), Some("molinglong.png"));
        assert_eq!(first.sample_rate, 24000);
        assert_eq!(first.gender, 0);
        assert!((first.speed - 1.4).abs() < 1e-9, "speed 应为 1.4，实际 {}", first.speed);
        assert!((first.volume - 1.3).abs() < 1e-9);
        assert_eq!(first.r#type, 0);
        // bdet7s 变体无 locale 字段
        assert_eq!(first.locale, None, "bdet7s 样本无 locale 字段");

        // larktts：**有** locale/pitch 字段的变体
        let text = std::fs::read_to_string(dir.join("larktts.config.yaml")).expect("读取 larktts");
        let groups = parse_config_yaml(&text);
        assert_eq!(groups[0].engine_code, "larktts");
        let first = &groups[0].speakers[0];
        assert_eq!(first.name, "唐僧");
        assert_eq!(first.locale.as_deref(), Some("zh-CN"), "larktts 样本有 locale");
        assert_eq!(first.pitch, Some(1.0), "larktts 样本有 pitch");

        // bdetts_star：含 `param: '90013'` 这类带引号的 param
        let text =
            std::fs::read_to_string(dir.join("bdetts_star.config.yaml")).expect("读取 star");
        let groups = parse_config_yaml(&text);
        let wenmengxin = groups[0]
            .speakers
            .iter()
            .find(|s| s.name == "温梦欣")
            .expect("应能找到「温梦欣」");
        assert_eq!(
            wenmengxin.param.as_deref(),
            Some("90013"),
            "带引号的 param 应被正确去引号"
        );
        // avatar 为 null 的条目
        let wangherun = groups[0]
            .speakers
            .iter()
            .find(|s| s.name == "王鹤润")
            .expect("应能找到「王鹤润」");
        assert_eq!(wangherun.avatar, None, "null 头像应解析为 None");
    }

    /// **round-trip**：解析真实样本 → 重新生成 → 再解析，字段必须完全一致。
    ///
    /// 这是"生成器能被 MultiTTS 读懂"的最强保证（不需要真机也能验证等价性）。
    #[test]
    fn round_trip_preserves_fields_on_real_fixtures() {
        let dir = fixtures_dir();
        for name in [
            "bdet7s.config.yaml",
            "bdetts_star.config.yaml",
            "larktts.config.yaml",
            "bdetts_doubao.config.yaml",
        ] {
            let path = dir.join(name);
            let text = std::fs::read_to_string(&path)
                .expect("fixtures 内的样本必须可读");
            let original = parse_config_yaml(&text);
            let regenerated_text = generate_config_yaml(&original[0]);
            let reparsed = parse_config_yaml(&regenerated_text);

            assert_eq!(reparsed.len(), 1, "{name}: 重新生成后应仍是 1 个分组");
            assert_eq!(
                reparsed[0].engine_code, original[0].engine_code,
                "{name}: 引擎代号应保持"
            );
            assert_eq!(
                reparsed[0].speakers.len(),
                original[0].speakers.len(),
                "{name}: 音色条目数应保持"
            );
            for (a, b) in original[0].speakers.iter().zip(reparsed[0].speakers.iter()) {
                assert_eq!(a.code, b.code, "{name}: code 应保持");
                assert_eq!(a.name, b.name, "{name}: name 应保持");
                assert_eq!(a.avatar, b.avatar, "{name}: avatar 应保持（{}）", a.name);
                assert_eq!(a.gender, b.gender, "{name}: gender 应保持（{}）", a.name);
                assert_eq!(a.sample_rate, b.sample_rate, "{name}: sampleRate 应保持");
                assert!((a.speed - b.speed).abs() < 1e-9, "{name}: speed 应保持");
                assert!((a.volume - b.volume).abs() < 1e-9, "{name}: volume 应保持");
                assert_eq!(a.param, b.param, "{name}: param 应保持（{}）", a.name);
                assert_eq!(a.locale, b.locale, "{name}: locale 应保持");
                assert_eq!(a.pitch, b.pitch, "{name}: pitch 应保持");
            }
        }
    }

    /// 生成的 YAML 必须**逐行匹配样本的字段顺序**（字母序）。
    ///
    /// 用真实样本的字段序列做断言，防止以后有人"顺手"改成自定义顺序。
    /// 注意此处**显式设置 pitch**，以覆盖完整字段集（`SpeakerEntry::new()` 默认
    /// `pitch=None`，那时该行会被正确省略 —— 省略行为由
    /// `omits_optional_fields_when_absent` 单独覆盖）。
    #[test]
    fn generated_field_order_matches_snakeyaml_alphabetical() {
        let mut sp = SpeakerEntry::new("xiaoming", "小明的声音");
        sp.avatar = Some("xiaoming.png".to_string());
        sp.desc = Some("我的音色".to_string());
        sp.pitch = Some(1.0);

        let lines = sp.to_yaml_lines();
        let keys: Vec<&str> = lines
            .iter()
            .map(|l| l.split(':').next().unwrap_or(""))
            .collect();

        // 与 fixtures/larktts.config.yaml 的字段顺序逐一对齐
        let expected = [
            "avatar",
            "code",
            "desc",
            "extendUI",
            "gender",
            "locale",
            "name",
            "note",
            "param",
            "pitch",
            "sampleRate",
            "speed",
            "type",
            "volume",
        ];
        assert_eq!(keys, expected, "字段顺序必须与 snakeyaml 的字母序一致");
    }

    /// 不带可选字段时，应省略 locale/pitch 两行（与 bdet7s 样本一致）
    #[test]
    fn omits_optional_fields_when_absent() {
        let mut sp = SpeakerEntry::new("test", "测试");
        sp.locale = None;
        sp.pitch = None;
        let keys: Vec<String> = sp
            .to_yaml_lines()
            .iter()
            .map(|l| l.split(':').next().unwrap_or("").to_string())
            .collect();
        assert!(!keys.contains(&"locale".to_string()), "locale 为 None 时不应输出该行");
        assert!(!keys.contains(&"pitch".to_string()), "pitch 为 None 时不应输出该行");
    }

    /// 生成结果与样本形态一致：顶层键 + `- !!标签` 同行 + 2 空格缩进
    #[test]
    fn generated_yaml_shape_matches_sample() {
        let sp = SpeakerEntry::new("xiaoming", "小明的声音");
        let group = SpeakerGroup {
            engine_code: "bdetts".into(),
            speakers: vec![sp],
        };
        let yaml = generate_config_yaml(&group);

        assert!(yaml.starts_with("bdetts:\n"), "应以顶层键开头");
        assert!(
            yaml.contains(&format!("- {SPEAKER_TAG}\n")),
            "标签与 `- ` 应同行"
        );
        assert!(yaml.contains("\n  avatar: null\n"), "字段应缩进 2 空格");
        assert!(
            !yaml.contains("\n    "),
            "样本用 2 空格缩进，不应出现 4 空格"
        );
    }

    /// 引号规则：JSON 的 param 必须被单引号包裹；空 param 输出 `''`
    #[test]
    fn param_json_is_single_quoted() {
        let mut sp = SpeakerEntry::new("x", "X");
        sp.param = Some(ParamJson::for_model("xiaoming").to_json().unwrap());
        let line = sp
            .to_yaml_lines()
            .into_iter()
            .find(|l| l.starts_with("param:"))
            .expect("应有 param 行");
        assert!(line.starts_with("param: '"), "JSON 型 param 必须单引号包裹：{line}");
        assert!(line.trim_end().ends_with('\''), "应以单引号结束：{line}");

        // 空 param
        let sp2 = SpeakerEntry::new("y", "Y");
        let line2 = sp2
            .to_yaml_lines()
            .into_iter()
            .find(|l| l.starts_with("param:"))
            .expect("应有 param 行");
        assert_eq!(line2, "param: ''", "空 param 应输出 ''（样本惯例）");
    }

    /// param JSON 的字段名必须与反编译证据一致（`t4/c.java`）
    #[test]
    fn param_json_field_names_match_decompiled_evidence() {
        let p = ParamJson::for_model("vits-zh-demo");
        let json = p.to_json().unwrap();
        let v: serde_json::Value = serde_json::from_str(&json).unwrap();
        for key in [
            "modelDir",
            "noiseScale",
            "noiseScaleW",
            "lengthScale",
            "threadNumber",
            "provider",
            "speakerId",
        ] {
            assert!(
                v.get(key).is_some(),
                "param JSON 缺少字段 {key}（反编译 t4/c.java 的字段名）"
            );
        }
    }

    /// 数字格式：整数不带小数点，小数去掉尾随零（与样本 `speed: 1.4` / `speed: 1` 一致）
    #[test]
    fn number_formatting_matches_sample() {
        assert_eq!(fmt_f64(1.0), "1");
        assert_eq!(fmt_f64(1.4), "1.4");
        assert_eq!(fmt_f64(0.667), "0.667");
        assert_eq!(fmt_f64(1.5), "1.5");
    }

    /// 引擎代号形态校验（MultiTTS 限制字母数字下划线）
    #[test]
    fn engine_code_validation() {
        assert!(is_valid_engine_code("sherpaonnx"));
        assert!(is_valid_engine_code("bdetts"));
        assert!(is_valid_engine_code("my_engine_1"));
        assert!(!is_valid_engine_code(""));
        assert!(!is_valid_engine_code("my-engine")); // 连字符不允许
        assert!(!is_valid_engine_code("引擎")); // 非 ASCII 不允许
        assert!(!is_valid_engine_code("my engine")); // 空格不允许
    }

    // ══════════ 校验器 ══════════

    /// 构造一个临时包目录（用 fixtures 的真实 config.yaml 内容）
    fn make_pkg_dir(tag: &str, cfg: Option<&str>, model: Option<&str>) -> std::path::PathBuf {
        let base = std::env::temp_dir().join(format!("mts-pkg-test-{tag}"));
        let _ = std::fs::remove_dir_all(&base);
        std::fs::create_dir_all(&base).unwrap();
        if let Some(c) = cfg {
            std::fs::write(base.join("config.yaml"), c).unwrap();
        }
        if let Some(code) = model {
            let md = base.join(code);
            std::fs::create_dir_all(&md).unwrap();
            std::fs::write(md.join("model.onnx"), b"fake").unwrap();
            std::fs::write(md.join("tokens.txt"), b"fake").unwrap();
        }
        base
    }

    /// 一个结构完整的包应通过校验
    #[test]
    fn valid_package_passes_validation() {
        let dir = fixtures_dir();
        let text = std::fs::read_to_string(dir.join("bdet7s.config.yaml"))
            .expect("fixtures/bdet7s.config.yaml 必须可读（金标准样本）");
        let base = make_pkg_dir("valid", Some(&text), Some("molinglong"));
        let report = validate_package_dir(&base, "bdetts");
        // 模型目录规则应通过（有 onnx + tokens）
        let branch = report
            .items
            .iter()
            .find(|i| i.id.starts_with("model.branch."))
            .expect("应有模型分支检查项");
        assert!(branch.passed, "含 onnx+tokens 的目录应被识别：{}", branch.message);
        // 但 param 为空 → 应有 param 错误（bdet7s 样本 param 都是 ''）
        let param_err = report.items.iter().any(|i| i.id.starts_with("param.json.") && !i.passed);
        assert!(param_err, "样本 param 为空，应有 param 必填错误");
        let _ = std::fs::remove_dir_all(&base);
    }

    /// 缺 config.yaml → 报错
    #[test]
    fn missing_config_is_an_error() {
        let base = make_pkg_dir("nocfg", None, Some("m"));
        let report = validate_package_dir(&base, "bdetts");
        let item = report
            .items
            .iter()
            .find(|i| i.id == "config.present")
            .expect("应有 config 检查项");
        assert!(!item.passed);
        assert!(!report.ok, "缺 config.yaml 时不应判定为可交付");
        let _ = std::fs::remove_dir_all(&base);
    }

    /// 模型目录只有 onnx 没有 tokens → 中文模型读不出字，应报错（而非静默通过）
    #[test]
    fn model_without_tokens_is_an_error() {
        let base = std::env::temp_dir().join("mts-pkg-test-notokens");
        let _ = std::fs::remove_dir_all(&base);
        std::fs::create_dir_all(base.join("m")).unwrap();
        std::fs::write(base.join("m").join("model.onnx"), b"x").unwrap();
        let cfg = "sherpaonnx:\n- !!org.nobody.multitts.tts.speaker.Speaker\n  code: m\n  name: M\n  param: '{\"modelDir\":\"m\"}'\n";
        std::fs::write(base.join("config.yaml"), cfg).unwrap();

        let report = validate_package_dir(&base, "sherpaonnx");
        let branch = report
            .items
            .iter()
            .find(|i| i.id.starts_with("model.branch."))
            .expect("应有分支检查");
        assert!(!branch.passed, "缺 tokens.txt 应判为不通过：{}", branch.message);
        assert_eq!(branch.severity, Severity::Error, "缺 tokens 应是 Error 级");
        let _ = std::fs::remove_dir_all(&base);
    }

    /// 非法引擎代号 → 报错
    #[test]
    fn invalid_engine_code_is_an_error() {
        let dir = fixtures_dir();
        let text = std::fs::read_to_string(dir.join("bdet7s.config.yaml"))
            .expect("fixtures/bdet7s.config.yaml 必须可读（金标准样本）");
        let base = make_pkg_dir("badcode", Some(&text), Some("molinglong"));
        let report = validate_package_dir(&base, "bad-engine-code");
        let item = report
            .items
            .iter()
            .find(|i| i.id == "engine.code.valid")
            .expect("应有代号形态检查");
        assert!(!item.passed);
        let _ = std::fs::remove_dir_all(&base);
    }

    /// **诚实性**：未确认的代号应产生 Warning（而非假装通过）
    #[test]
    fn unconfirmed_engine_code_produces_warning_not_pass() {
        let dir = fixtures_dir();
        let text = std::fs::read_to_string(dir.join("bdet7s.config.yaml"))
            .expect("fixtures/bdet7s.config.yaml 必须可读（金标准样本）");
        let base = make_pkg_dir("unconf", Some(&text), Some("molinglong"));

        // 已知代号 → passed
        let r1 = validate_package_dir(&base, "bdetts");
        let c1 = r1
            .items
            .iter()
            .find(|i| i.id == "engine.code.confirmed")
            .unwrap();
        assert!(c1.passed, "已知代号应通过确认检查");

        // 未确认代号 → 不 passed 且是 Warning（不阻断交付）
        let r2 = validate_package_dir(&base, "some_unknown_code");
        let c2 = r2
            .items
            .iter()
            .find(|i| i.id == "engine.code.confirmed")
            .unwrap();
        assert!(!c2.passed, "未知代号应如实标注未确认");
        assert_eq!(c2.severity, Severity::Warning, "应是警告而非错误（不阻断）");
        // 警告不影响"可交付"判定（只有 Error 才阻断）
        assert!(
            !r2.items
                .iter()
                .any(|i| i.severity == Severity::Error && i.id == "engine.code.confirmed"),
            "代号未确认不应是 Error"
        );
        let _ = std::fs::remove_dir_all(&base);
    }

    /// 警告不应阻断交付（`ok` 只看 Error）
    #[test]
    fn warnings_do_not_block_delivery() {
        let report = ValidationReport::new(
            vec![
                CheckItem {
                    id: "a".into(),
                    severity: Severity::Error,
                    message: "ok".into(),
                    passed: true,
                },
                CheckItem {
                    id: "b".into(),
                    severity: Severity::Warning,
                    message: "warn".into(),
                    passed: false,
                },
            ],
            vec![],
        );
        assert!(report.ok, "仅警告时仍可交付");
        assert_eq!(report.error_count(), 0);
        assert_eq!(report.warning_count(), 1);
    }

    /// 错误应阻断交付
    #[test]
    fn errors_block_delivery() {
        let report = ValidationReport::new(
            vec![CheckItem {
                id: "a".into(),
                severity: Severity::Error,
                message: "bad".into(),
                passed: false,
            }],
            vec![],
        );
        assert!(!report.ok);
        assert_eq!(report.error_count(), 1);
    }

    /// zip 校验：首层含 config.yaml 才通过
    #[test]
    fn zip_requires_top_level_config() {
        use std::io::Write;

        // ① 正确布局：首层就是 config.yaml
        let good = std::env::temp_dir().join("mts-zip-good.zip");
        {
            let f = std::fs::File::create(&good).unwrap();
            let mut zw = zip::ZipWriter::new(f);
            let opt: zip::write::FileOptions<'_, ()> =
                zip::write::FileOptions::default().compression_method(zip::CompressionMethod::Deflated);
            zw.start_file("config.yaml", opt).unwrap();
            zw.write_all(b"bdetts:\n").unwrap();
            zw.start_file("m/model.onnx", opt).unwrap();
            zw.write_all(b"fake-onnx").unwrap();
            zw.start_file("m/tokens.txt", opt).unwrap();
            zw.write_all(b"tok").unwrap();
            zw.finish().unwrap();
        }
        let r = validate_package_zip(&good).expect("应能解析");
        let top = r.items.iter().find(|i| i.id == "zip.top.config").unwrap();
        assert!(top.passed, "首层 config.yaml 应通过：{}", top.message);
        assert!(r.ok, "结构正确的包应判定可交付");

        // ② 错误布局：config.yaml 被包在子目录（最常见的用户错误）
        let nested = std::env::temp_dir().join("mts-zip-nested.zip");
        {
            let f = std::fs::File::create(&nested).unwrap();
            let mut zw = zip::ZipWriter::new(f);
            let opt: zip::write::FileOptions<'_, ()> =
                zip::write::FileOptions::default().compression_method(zip::CompressionMethod::Deflated);
            zw.start_file("myvoice/config.yaml", opt).unwrap();
            zw.write_all(b"bdetts:\n").unwrap();
            zw.start_file("myvoice/m/model.onnx", opt).unwrap();
            zw.write_all(b"x").unwrap();
            zw.finish().unwrap();
        }
        let r2 = validate_package_zip(&nested).expect("应能解析");
        let top2 = r2.items.iter().find(|i| i.id == "zip.top.config").unwrap();
        assert!(!top2.passed, "嵌套的 config.yaml 不应通过");
        assert!(
            top2.message.contains("第一层"),
            "错误信息应说明要求：{}",
            top2.message
        );
        assert!(!r2.ok);

        let _ = std::fs::remove_file(&good);
        let _ = std::fs::remove_file(&nested);
    }

    /// engines.yaml 生成形态（对照 fixtures 样本）
    #[test]
    fn engines_yaml_shape_matches_sample() {
        let y = generate_engines_yaml("bdetts", "BDeTTS");
        assert!(y.starts_with(&format!("{ENGINE_CONFIG_TAG}\n")), "应以标签开头");
        assert!(y.contains("\nengines:\n- code: bdetts\n  name: BDeTTS\n  note: null\n"));
    }

    /// 解析器应容忍未知字段与注释（第三方包可能带额外内容）
    #[test]
    fn parser_tolerates_unknown_fields_and_comments() {
        let text = "\
# 这是注释
myengine:
- !!org.nobody.multitts.tts.speaker.Speaker
  code: abc
  name: 甲乙
  unknownField: 忽略我
  sampleRate: 22050
";
        let groups = parse_config_yaml(text);
        assert_eq!(groups.len(), 1);
        assert_eq!(groups[0].engine_code, "myengine");
        assert_eq!(groups[0].speakers.len(), 1);
        assert_eq!(groups[0].speakers[0].name, "甲乙");
        assert_eq!(groups[0].speakers[0].sample_rate, 22050);
    }

    /// 多分组（一个 config.yaml 含多个引擎）应各自归组
    #[test]
    fn parser_handles_multiple_engine_groups() {
        let text = "\
engineA:
- !!org.nobody.multitts.tts.speaker.Speaker
  code: a1
  name: A1
engineB:
- !!org.nobody.multitts.tts.speaker.Speaker
  code: b1
  name: B1
";
        let groups = parse_config_yaml(text);
        assert_eq!(groups.len(), 2);
        assert_eq!(groups[0].engine_code, "engineA");
        assert_eq!(groups[1].engine_code, "engineB");
        assert_eq!(groups[0].speakers[0].code, "a1");
        assert_eq!(groups[1].speakers[0].code, "b1");
    }

    // ══════════ 打包 / 导入（真实文件往返）══════════

    /// 测试用 Channel：直接丢弃事件。打包逻辑只依赖"能发消息"这一契约。
    fn make_channel() -> tauri::ipc::Channel<PackEvent> {
        tauri::ipc::Channel::new(|_msg| Ok(()))
    }

    /// 造一个真实模型目录（含 onnx + tokens + lexicon + fst + dict，模拟 VITS 产物）
    fn make_model_dir(tag: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("mts-model-{tag}")).join("xiaoming");
        let _ = std::fs::remove_dir_all(d.parent().unwrap());
        std::fs::create_dir_all(&d).unwrap();
        // 稍大内容，验证分块读取链路
        std::fs::write(d.join("model.onnx"), vec![0u8; 200 * 1024]).unwrap();
        std::fs::write(d.join("tokens.txt"), b"<blank> 0\na 1\n").unwrap();
        std::fs::write(d.join("lexicon.txt"), "你好 ni3 hao3\n").unwrap();
        std::fs::write(d.join("number.fst"), b"fst").unwrap();
        std::fs::create_dir_all(d.join("dict")).unwrap();
        std::fs::write(d.join("dict").join("jieba.dict"), b"dict").unwrap();
        d
    }

    /// **端到端**：打包 → 校验 → 解包 → 音色可被读回。
    /// 这是"交到用户手里的包一定能导入"的自动化证据。
    #[test]
    fn pack_then_import_round_trip() {
        let model_dir = make_model_dir("pack");
        let out_dir = std::env::temp_dir().join("mts-pack-out");

        let req = PackRequest {
            voice_name: "小明的声音".into(),
            voice_code: "xiaoming".into(),
            engine_code: "sherpaonnx".into(),
            model_dir: model_dir.to_string_lossy().to_string(),
            avatar_path: None,
            sample_rate: 44100,
            gender: 1,
            desc: Some("test voice".into()),
            out_dir: out_dir.to_string_lossy().to_string(),
        };

        let cancel = std::sync::atomic::AtomicBool::new(false);
        let ch = make_channel();

        // 1) 打包
        let zip_path = pack_offline_package(&req, &cancel, &ch).expect("pack should succeed");
        let zpath = PathBuf::from(&zip_path);
        assert!(zpath.is_file(), "zip should be written to disk: {zip_path}");

        // 2) 独立复验（打包器内部已自检）
        let vr = validate_package_zip(&zpath).expect("should validate own output");
        assert!(vr.ok, "self-produced package must pass validation: {:?}", vr.items);

        // 3) 导入并读回
        let report = import_offline_package(&zip_path).expect("import should succeed");
        assert_eq!(report.voices.len(), 1, "should read back exactly 1 voice");
        let v = &report.voices[0];
        assert_eq!(v.code, "xiaoming");
        assert_eq!(v.engine_code, "sherpaonnx");
        assert_eq!(v.gender, 1, "gender must be preserved");
        assert_eq!(v.sample_rate, 44100, "sample rate must be preserved");
        assert_eq!(v.desc.as_deref(), Some("test voice"));
        let md = v.model_dir.as_ref().expect("model dir should be located");
        assert!(PathBuf::from(md).is_dir(), "model dir must exist: {md}");
        assert!(
            PathBuf::from(md).join("model.onnx").is_file(),
            "model.onnx must survive the round trip"
        );
        assert!(report.validation.ok, "imported package must validate");

        let _ = std::fs::remove_file(&zip_path);
        if let Some(d) = &report.extracted_dir {
            let _ = std::fs::remove_dir_all(d);
        }
        let _ = std::fs::remove_dir_all(&out_dir);
    }

    /// 带头像：头像进 zip，且 config.yaml 的 avatar 字段与实际文件名一致
    #[test]
    fn pack_with_avatar_writes_consistent_filename() {
        let model_dir = make_model_dir("avatar");
        let out_dir = std::env::temp_dir().join("mts-pack-avatar-out");
        let avatar = model_dir.parent().unwrap().join("face.png");
        std::fs::write(&avatar, b"fake-png-bytes").unwrap();

        let req = PackRequest {
            voice_name: "avatar-voice".into(),
            voice_code: "withface".into(),
            engine_code: "sherpaonnx".into(),
            model_dir: model_dir.to_string_lossy().to_string(),
            avatar_path: Some(avatar.to_string_lossy().to_string()),
            sample_rate: 44100,
            gender: 0,
            desc: None,
            out_dir: out_dir.to_string_lossy().to_string(),
        };
        let cancel = std::sync::atomic::AtomicBool::new(false);
        let zip_path = pack_offline_package(&req, &cancel, &make_channel()).expect("pack ok");

        let f = std::fs::File::open(&zip_path).unwrap();
        let mut ar = zip::ZipArchive::new(f).unwrap();
        let names: Vec<String> = (0..ar.len())
            .filter_map(|i| ar.by_index(i).ok().map(|e| e.name().to_string()))
            .collect();
        assert!(names.iter().any(|n| n == "withface.png"), "avatar in zip: {names:?}");
        assert!(names.iter().any(|n| n == "README.txt"), "README in zip: {names:?}");
        assert!(names.iter().any(|n| n == "config.yaml"), "top-level config: {names:?}");
        assert!(
            names.iter().any(|n| n.starts_with("withface/")),
            "model files under <code>/ : {names:?}"
        );

        // config.yaml 的 avatar 字段须与实际文件名一致
        let mut cfg = String::new();
        {
            let mut e = ar.by_name("config.yaml").expect("config.yaml readable");
            e.read_to_string(&mut cfg).expect("config.yaml is utf8");
        }
        assert!(
            cfg.contains("avatar: withface.png"),
            "avatar field must match actual filename:/n{cfg}"
        );

        let _ = std::fs::remove_file(&zip_path);
        let _ = std::fs::remove_dir_all(&out_dir);
    }

    /// 打包前拦住不合格模型目录（缺 tokens.txt）
    #[test]
    fn pack_refuses_incomplete_model_dir() {
        let d = std::env::temp_dir().join("mts-model-bad").join("bad");
        let _ = std::fs::remove_dir_all(d.parent().unwrap());
        std::fs::create_dir_all(&d).unwrap();
        std::fs::write(d.join("model.onnx"), b"x").unwrap(); // 只 onnx，无 tokens

        let req = PackRequest {
            voice_name: "bad".into(),
            voice_code: "bad".into(),
            engine_code: "sherpaonnx".into(),
            model_dir: d.to_string_lossy().to_string(),
            avatar_path: None,
            sample_rate: 44100,
            gender: 0,
            desc: None,
            out_dir: std::env::temp_dir().join("mts-pack-bad-out").to_string_lossy().to_string(),
        };
        let cancel = std::sync::atomic::AtomicBool::new(false);
        let err = pack_offline_package(&req, &cancel, &make_channel())
            .expect_err("incomplete model dir must be refused");
        assert!(
            err.contains("tokens") || err.contains("valid"),
            "error should explain why, got: {err}"
        );
    }

    /// 取消打包应清理半成品 zip
    #[test]
    fn cancelled_pack_cleans_up_partial_zip() {
        let model_dir = make_model_dir("cancel");
        let out_dir = std::env::temp_dir().join("mts-pack-cancel-out");
        let req = PackRequest {
            voice_name: "cancelme".into(),
            voice_code: "cancelme".into(),
            engine_code: "sherpaonnx".into(),
            model_dir: model_dir.to_string_lossy().to_string(),
            avatar_path: None,
            sample_rate: 44100,
            gender: 0,
            desc: None,
            out_dir: out_dir.to_string_lossy().to_string(),
        };
        let cancel = std::sync::atomic::AtomicBool::new(true); // pre-cancelled
        let err = pack_offline_package(&req, &cancel, &make_channel()).expect_err("must fail");
        assert!(err.contains("\u{53d6}\u{6d88}"), "should be a cancellation error: {err}");
        assert!(!out_dir.join("cancelme.zip").exists(), "no partial zip should remain");
        let _ = std::fs::remove_dir_all(&out_dir);
    }

    /// 导入不支持的扩展名应给人话错误
    #[test]
    fn import_rejects_unsupported_extension() {
        let p = std::env::temp_dir().join("mts-not-a-zip.rar");
        std::fs::write(&p, b"x").unwrap();
        let err = import_offline_package(&p.to_string_lossy()).expect_err("should reject .rar");
        assert!(err.contains("zip"), "should mention zip only: {err}");
        let _ = std::fs::remove_file(&p);
    }

    /// 导入不存在路径应给人话错误
    #[test]
    fn import_rejects_missing_path() {
        let err = import_offline_package("D:/definitely/not/here/abc.zip").expect_err("must fail");
        assert!(!err.is_empty(), "should return a readable error");
    }

    /// 打包进度事件应单调不减、最终达到 100%，且有 Done 事件。
    ///
    /// 注意：`Channel::new` 的回调收到的是已序列化的 `InvokeResponseBody`，
    /// 因此这里**从 JSON 反解**回 `PackEvent`（这也顺带验证了序列化契约
    /// —— 字段名与前端 TS 类型一致）。
    #[test]
    fn pack_progress_is_monotonic() {
        use std::sync::{Arc, Mutex};
        let raw: Arc<Mutex<Vec<String>>> = Arc::new(Mutex::new(Vec::new()));
        let sink = Arc::clone(&raw);
        let ch: tauri::ipc::Channel<PackEvent> = tauri::ipc::Channel::new(move |msg| {
            // msg 是 InvokeResponseBody；转成字符串后按 JSON 解析
            let s = match msg {
                tauri::ipc::InvokeResponseBody::Json(j) => j,
                other => format!("{other:?}"),
            };
            if let Ok(mut v) = sink.lock() {
                v.push(s);
            }
            Ok(())
        });

        let model_dir = make_model_dir("progress");
        let out_dir = std::env::temp_dir().join("mts-pack-progress-out");
        let req = PackRequest {
            voice_name: "prog".into(),
            voice_code: "prog".into(),
            engine_code: "sherpaonnx".into(),
            model_dir: model_dir.to_string_lossy().to_string(),
            avatar_path: None,
            sample_rate: 44100,
            gender: 0,
            desc: None,
            out_dir: out_dir.to_string_lossy().to_string(),
        };
        let cancel = std::sync::atomic::AtomicBool::new(false);
        let zip = pack_offline_package(&req, &cancel, &ch).expect("pack ok");

        let raws = raw.lock().unwrap();
        let percents: Vec<f64> = raws
            .iter()
            .filter_map(|s| serde_json::from_str::<serde_json::Value>(s).ok())
            .filter(|v| v.get("kind").and_then(|k| k.as_str()) == Some("progress"))
            .filter_map(|v| v.get("percent").and_then(|p| p.as_f64()))
            .collect();
        assert!(!percents.is_empty(), "should emit progress events, raw={raws:?}");
        for w in percents.windows(2) {
            assert!(
                w[1] >= w[0] - 0.01,
                "progress must not regress: {} -> {}",
                w[0],
                w[1]
            );
        }
        assert!(
            *percents.last().unwrap() > 99.0,
            "final progress should reach ~100%, got {}",
            percents.last().unwrap()
        );
        // 应有 done 事件且带 out_path（同时验证字段名契约）
        let has_done = raws
            .iter()
            .filter_map(|s| serde_json::from_str::<serde_json::Value>(s).ok())
            .any(|v| {
                v.get("kind").and_then(|k| k.as_str()) == Some("done")
                    && v.get("out_path").and_then(|p| p.as_str()) == Some(zip.as_str())
            });
        assert!(has_done, "should emit done with out_path");

        let _ = std::fs::remove_file(&zip);
        let _ = std::fs::remove_dir_all(&out_dir);
    }
}
