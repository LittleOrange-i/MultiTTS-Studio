//! MultiTTS 离线语音包：config.yaml 生成 / 解析 / 校验。
//!
//! ## 模块定位
//!
//! 组包与校验器的 Rust 落地（格式依据见 `docs/深度逆向报告-MultiTTS离线语音包构造与加载机制.md`）。
//! **全部格式规则来自 `fixtures/` 的 4 个真实语音包样本**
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
// 引擎代号（PoC-0 已结案：2026-11-06 IDA + Unicorn 静态实证）
// ============================================================

/// sherpa-onnx 路线在 MultiTTS 里的引擎代号（config.yaml 顶层键）= **`sherpa`**。
///
/// ## 证据（不再是推断）
///
/// `libspeexdsp.so` 的 `Java_..._SpeexBridge_code2id`（0x8FF4C）是对全局
/// `std::map<std::string,int> codeMap` 的查找；该 map 由 `initCodeMap`（0x7C9FC）
/// 用 36 次 `_lxy_oxor_any_1::X()/Y()` 运行时解密后逐个 insert 填充。
/// 用 IDA MCP 定位解密块、Unicorn 逐块模拟到 `strlen` 调用点截获明文，
/// 还原出完整 36 个代号（见 `analysis/re2026/engine_codes_final.txt`）：
///
/// ```text
/// 1 azure · 2 microsoft · 3 sougou · 4 clipchamp · 5 vcstts · 6 bdotts
/// 7 msspeech · 8 larktts · 9 xiaomi · 10 huoshan · 11 bdetts · 12 msctts
/// 13 bytedance · 14 xfpeiyin · 15 mstrans · 16 guagua · 17 edgetts
/// 18 peiyinya · 19 readspk · 20 weread · **21 sherpa** · 22 isstts
/// 23 vivo · 24 acapela · 25 samsung · 26 vocalizer · 27 ggtrans
/// 28 cereproc · 29 gemini · 30 filmora · 31 espeak · 32 google
/// 33 namiai · 34 doubao · 35 audio · 36 system
/// ```
///
/// 与 Java 层四处独立交叉吻合：`O6.i.load` 工厂 **case 21 = `t4.d`**（sherpa 引擎）、
/// `K6.d.g()` 8 个内置引擎、`K6.d.h()` 12 个 UI 白名单、`Config` 6 个遗留字段、
/// 以及 5 个真实包的顶层键，全部落在这 36 个之内。
///
/// 仍保留"用户可覆盖"设计（换版本/换分支包时无需改代码），但不再标为待确认。
pub const ENGINE_CODE_SHERPA_DEFAULT: &str = "sherpa";

/// MultiTTS 1.8.3 的全部 36 个引擎代号（IDA + Unicorn 静态实证，见上）。
/// 校验器据此提示"代号是否会被 code2id 认识"，但**不阻断**未知代号。
const KNOWN_ENGINE_CODES: &[&str] = &[
    "azure",
    "microsoft",
    "sougou",
    "clipchamp",
    "vcstts",
    "bdotts",
    "msspeech",
    "larktts",
    "xiaomi",
    "huoshan",
    "bdetts",
    "msctts",
    "bytedance",
    "xfpeiyin",
    "mstrans",
    "guagua",
    "edgetts",
    "peiyinya",
    "readspk",
    "weread",
    ENGINE_CODE_SHERPA_DEFAULT, // 21 sherpa
    "isstts",
    "vivo",
    "acapela",
    "samsung",
    "vocalizer",
    "ggtrans",
    "cereproc",
    "gemini",
    "filmora",
    "espeak",
    "google",
    "namiai",
    "doubao",
    "audio",
    "system",
];

/// 代号形态是否合法（MultiTTS 限制：字母数字与下划线）
pub fn is_valid_engine_code(code: &str) -> bool {
    !code.is_empty()
        && code
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_')
}

/// 已知代号（用于校验器给"未知代号"提示，但**不阻断**）。
///
/// 1.8.3 实证：`code2id` 未匹配时会把该字符串以 value=0 **插入 codeMap 并返回 0**，
/// 工厂走 `default` 分支（`R6.b`），不崩溃。旧文档写的"返回 64"实际是
/// `operator new(0x40)` 的分配大小被误读成了返回值。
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
    /// 采样率（跟随模型；本项目 AISHELL3 底模为 8000）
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
            // 本项目实际底模是 AISHELL3 8 kHz（不是三语 44.1k）
            sample_rate: 8000,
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
    /// 通用缺省参数（对照文档 §3.3 的示例值）。
    ///
    /// ⚠️ 仅作**缺省回退**：本项目构建产物（finetune/adapt/match）会把按音色
    /// 标定的采样参数写进 ONNX metadata（`mtts_noise_scale` 等键，由
    /// `build.calibrate_synth_params` 产出），`resolve_speaker_params`
    /// 会用 metadata 值覆盖这里。第三方底模没有这些键时才落到这里的
    /// 通用缺省 —— 不再对任何音色硬编码采样参数。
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

/// 浮点格式化：**始终带小数点**（`1.0` 而非 `1`），与金标准样本一致。
///
/// 依据（两条独立证据）：
/// 1. `fixtures/larktts.config.yaml` 的 `speed: 1.0` / `volume: 1.0` / `pitch: 1.0`
///    —— 真实包在这些 float 字段上一律写带小数的形式；
/// 2. 逆向报告 §4.2：这些字段在 Java 侧按 `((Double)…).floatValue()` 强转，
///    YAML 里写成整数（`1`）会被 SnakeYAML 解析成 Integer，存在 ClassCastException 风险。
///
/// 故整数也输出 `1.0`；非整数去尾随零但保证含小数点（`0.667`、`1.4`）。
fn fmt_f64(v: f64) -> String {
    if v.fract() == 0.0 && v.abs() < 1e15 {
        return format!("{:.1}", v);
    }
    // 去掉尾随 0（0.667 → "0.667"，1.50 → "1.5"），并保证含小数点
    let s = format!("{v}");
    let t = s.trim_end_matches('0').trim_end_matches('.');
    if t.contains('.') {
        t.to_string()
    } else {
        format!("{t}.0")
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
    // 含冒号+空格、#（YAML 注释）、制表符、首尾空白或内部换行
    s.contains(": ")
        || s.contains('#')
        || s.contains('\t')
        || s.trim() != s
        || s.contains('\n')
        || s.contains('\r')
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

/// 引擎显示名：与 5 个真实语音包的 `engines.yaml` 逐字一致。
/// 未知代号回退为代号本身（不编造名字）。
pub fn engine_display_name(code: &str) -> &str {
    match code {
        "bdetts" => "BDeTTS",
        "xiaomi" => "小米语音",
        "sougou" => "搜狗TTS",
        "sherpa" => "Sherpa ONNX",
        _ => code, // 未实证的代号如实回退，不编造名字
    }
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
        // 容忍 UTF-8 BOM：Windows 编辑器保存的 config.yaml 首行可能带 \uFEFF，
        // 否则顶层键会变成 "\uFEFFsherpa" 而解析不到分组。
        let line = raw
            .trim_start_matches('\u{feff}')
            .trim_end_matches(['\r', '\n']);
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
    let mut sizes: Vec<u64> = Vec::new();
    for e in entries.flatten() {
        let n = e.file_name().to_string_lossy().to_string();
        // 只统计一层 + dict 子目录存在性（模型目录是扁平结构）
        if e.path().is_dir() && n == "dict" {
            p.dict_dir = true;
        }
        sizes.push(e.metadata().map(|m| m.len()).unwrap_or(0));
        names.push(n);
    }
    let lower: Vec<String> = names.iter().map(|n| n.to_ascii_lowercase()).collect();

    for (i, l) in lower.iter().enumerate() {
        if l.ends_with(".onnx") {
            // 过小的 .onnx 不是模型：Git LFS 指针（133 字节）/ 下载中断残片
            // 不能计入「多个 .onnx」判定，也不该被打进包（与 assets/validate 同口径）。
            if sizes.get(i).copied().unwrap_or(0) > 1024 * 1024 {
                p.onnx_files.push(names[i].clone());
            }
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

    // 分支路由（与 t4/b.java 的判据/优先级对齐）：
    //   Kokoro > Kitten > Matcha > VITS。
    // 旧实现把 VITS 放在首位并“只要有 onnx 就命中”，导致后三种分支永不可达。
    let has_voices = lower.iter().any(|n| n == "voices.bin");
    let has_hifigan = lower.iter().any(|n| n.starts_with("hifigan"));
    let model_name = dir
        .file_name()
        .map(|n| n.to_string_lossy().to_ascii_lowercase())
        .unwrap_or_default();
    // README 内容只用于判定模型家族；限制读取长度，避免异常大文件。
    let readme = names
        .iter()
        .find(|n| n.to_ascii_lowercase().starts_with("readme"))
        .and_then(|n| std::fs::read_to_string(dir.join(n)).ok())
        .map(|s| s.chars().take(4096).collect::<String>())
        .unwrap_or_default()
        .to_ascii_lowercase();
    let family_hint = format!("{model_name} {readme}");

    if !p.onnx_files.is_empty() {
        if has_voices && family_hint.contains("kokoro") {
            p.matched_branch = Some("Kokoro");
        } else if has_voices && family_hint.contains("kitten") {
            p.matched_branch = Some("Kitten");
        } else if has_hifigan || family_hint.contains("matcha") {
            p.matched_branch = Some("Matcha");
        } else {
            // VITS 是兜底分支；tokens 缺失由 token 规则单独报 Error。
            p.matched_branch = Some("VITS");
        }
    }
    p
}

/// 手机端（MultiTTS 1.8.3 / sherpa-onnx 1.12.10）不支持、且动态量化会产出的
/// ONNX 算子。
///
/// 2026-12-12 真机崩溃实证：`quantize_dynamic` 把 Conv 换成 `ConvInteger`，
/// 桌面 ORT 1.31 有这个 kernel（本地烟测全绿），手机端没有 ——
/// `OfflineTts_newFromFile: Could not find an implementation for
/// ConvInteger(10) node with name '/sdp/cond/Conv_quant'`，导入即闪退。
///
/// ONNX 是 protobuf，op_type 以明文字符串存放，直接扫字节即可（170 MB 约 0.1 s）。
const UNSAFE_ONNX_OPS: &[&str] = &["ConvInteger"];

fn onnx_unsafe_ops(path: &Path) -> Vec<&'static str> {
    let Ok(bytes) = std::fs::read(path) else {
        return Vec::new();
    };
    UNSAFE_ONNX_OPS
        .iter()
        .filter(|op| {
            let needle = op.as_bytes();
            bytes.len() >= needle.len() && bytes.windows(needle.len()).any(|w| w == needle)
        })
        .copied()
        .collect()
}

/// 校验一个**离线包目录**（已解包的形态：config.yaml + 模型目录）。
///
/// `package_dir` 下应有：`config.yaml`，以及若干模型目录（`voice/<code>/` 或 `<code>/`）。
/// 校验**转译输出目录**（向导 Step ② 的对象：`model.onnx` + 元数据）。
///
/// 它**不是**离线包根目录 —— config.yaml 由「生成离线包」时自动生成，
/// 在这里要求它属于规则误用（2026-11-07 用户实测：对转译目录跑包级校验，
/// 出现"缺少 config.yaml / 没有可校验的模型目录"两条吓人但不成立的误报）。
pub fn validate_model_dir(dir: &Path) -> ValidationReport {
    let mut items: Vec<CheckItem> = Vec::new();
    let onnx = dir.join("model.onnx");
    match std::fs::metadata(&onnx) {
        // 1 MiB 下限：1024 字节会把 Git LFS 指针（133 字节）以外的截断残片
        // 也放进「存在」分支。VITS 图最小几十 MB，这个门不会误杀正常模型。
        Ok(m) if m.len() > 1024 * 1024 => items.push(CheckItem {
            id: "model.onnx".into(),
            severity: Severity::Error,
            message: format!("model.onnx 存在（{:.1} MiB）", m.len() as f64 / 1048576.0),
            passed: true,
        }),
        Ok(m) => items.push(CheckItem {
            id: "model.onnx".into(),
            severity: Severity::Error,
            message: format!(
                "model.onnx 只有 {} 字节 —— 疑似 Git LFS 指针或导出不完整，请重新转译/下载",
                m.len()
            ),
            passed: false,
        }),
        Err(_) => items.push(CheckItem {
            id: "model.onnx".into(),
            severity: Severity::Error,
            message: "缺少 model.onnx（转译尚未完成，或目录不是转译输出目录）".into(),
            passed: false,
        }),
    }
    let meta = dir.join("meta.json");
    match std::fs::metadata(&meta) {
        Ok(m) if m.len() > 0 => items.push(CheckItem {
            id: "meta.json".into(),
            severity: Severity::Error,
            message: "meta.json 存在（音色元数据）".into(),
            passed: true,
        }),
        _ => items.push(CheckItem {
            id: "meta.json".into(),
            severity: Severity::Warning,
            message: "缺少 meta.json（仅提示，不影响打包）".into(),
            passed: false,
        }),
    }
    // 端侧算子兼容：只在主模型存在且够大时扫（LFS 指针没有扫描价值）。
    if std::fs::metadata(&onnx).map(|m| m.len() > 1024 * 1024).unwrap_or(false) {
        let bad = onnx_unsafe_ops(&onnx);
        if bad.is_empty() {
            items.push(CheckItem {
                id: "model.ops".into(),
                severity: Severity::Error,
                message: "模型算子与手机端 sherpa-onnx 兼容".into(),
                passed: true,
            });
        } else {
            items.push(CheckItem {
                id: "model.ops".into(),
                severity: Severity::Error,
                message: format!(
                    "模型含手机端不支持的算子 {} —— MultiTTS 1.8.3（sherpa-onnx 1.12.10）\
                     会在加载时抛 OfflineTts_newFromFile 并闪退；请用 fp32 交付\
                     （构建 spec 里 quantize=false）",
                    bad.join("、")
                ),
                passed: false,
            });
        }
    }
    items.push(CheckItem {
        id: "layout.note".into(),
        severity: Severity::Warning,
        message: "这是转译模型目录：config.yaml 由「生成离线包」时自动生成，无需在此出现".into(),
        passed: true,
    });
    // 与 ValidationReport::new 的口径一致：Warning 不影响可交付判定。
    let ok = !items
        .iter()
        .any(|i| i.severity == Severity::Error && !i.passed);
    ValidationReport { items, ok, model_dirs: Vec::new() }
}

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
                    let mut resolved = false;
                    if let Some(p) = &sp.param {
                        if let Ok(v) = serde_json::from_str::<serde_json::Value>(p) {
                            if let Some(md) = v.get("modelDir").and_then(|x| x.as_str()) {
                                if !md.is_empty() {
                                    if !model_dirs.contains(&md.to_string()) {
                                        model_dirs.push(md.to_string());
                                    }
                                    resolved = true;
                                }
                            }
                        }
                    }
                    // 只有 param 没有 modelDir 时才回退 code；否则 code 与
                    // modelDir 不同（合法包）会被误报成“缺少模型目录”。
                    if !resolved && !sp.code.is_empty() && !model_dirs.contains(&sp.code) {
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
            // 规则 2 只适用于本项目产出的 sherpa 包。bdetts 等真实第三方包
            // 的 param 是 CSV/整数/空串，按 JSON 强校验会把合法包误判为错误。
            if g.engine_code != ENGINE_CODE_SHERPA_DEFAULT {
                continue;
            }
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
    // 支持三种布局：
    //   `<pkg>/<engine_code>/<modelDir>/` ← sherpa 包实证布局（t4.b.a 拼 voice/sherpa/<modelDir>）
    //   `<pkg>/<code>/`                    ← 旧版组包器 / 部分第三方包
    //   `<pkg>/voice/<code>/`              ← 手工摆放
    let voice_sub = package_dir.join("voice");
    let engine_sub = package_dir.join(engine_code);
    let mut any_model_ok = false;
    for md in &model_dirs {
        let cands = [
            engine_sub.join(md),
            package_dir.join(md),
            voice_sub.join(md),
        ];
        let found = cands.iter().find(|p| p.is_dir());
        match found {
            None => {
                items.push(CheckItem {
                    id: format!("model.dir.{md}"),
                    severity: Severity::Error,
                    message: format!(
                        "找不到模型目录「{md}」（期望 `<包>/{engine_code}/{md}/`、`<包>/{md}/` 或 `<包>/voice/{md}/`）"
                    ),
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

    // ── 规则 5（警告）：代号是否在 1.8.3 实证的 36 个代号表内 ──
    // 该表由 IDA + Unicorn 静态还原（见 ENGINE_CODE_SHERPA_DEFAULT 注释）。
    // 不在此表通常意味着用户手填了别的代号，或目标机是其它 MultiTTS 版本。
    let known = is_known_engine_code(engine_code);
    items.push(CheckItem {
        id: "engine.code.confirmed".into(),
        severity: Severity::Warning,
        message: if known {
            format!("引擎代号「{engine_code}」在 MultiTTS 1.8.3 实证代号表内")
        } else {
            format!(
                "引擎代号「{engine_code}」不在 1.8.3 实证的 36 个代号中 —— \
                 code2id 会把它记为 0 走兜底分支（不崩溃），但不会出声。\
                 若目标机是其它版本，请在引擎代号输入框中覆盖"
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
    let mut dir_entries: std::collections::BTreeSet<String> = std::collections::BTreeSet::new();
    // 文件条目**需要**的父目录前缀（与其实际条目顺序无关；缺失判定留到扫描结束后统一做）
    let mut file_parent_prefixes: std::collections::BTreeSet<String> =
        std::collections::BTreeSet::new();
    let mut first_entry: Option<String> = None;

    for i in 0..archive.len() {
        let Ok(entry) = archive.by_index(i) else {
            continue;
        };
        let name = entry.name().to_string();
        if i == 0 {
            first_entry = Some(name.clone());
        }
        let norm = name.replace('\\', "/");
        if entry.is_dir() {
            let d = norm.trim_end_matches('/');
            let mut prefix = String::new();
            for part in d.split('/').filter(|s| !s.is_empty()) {
                prefix.push_str(part);
                prefix.push('/');
                dir_entries.insert(prefix.clone());
            }
        }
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
        if !entry.is_dir() {
            let mut prefix = String::new();
            for part in &parts[..parts.len().saturating_sub(1)] {
                prefix.push_str(part);
                prefix.push('/');
                // 只记录需求；是否缺失在扫描结束后用「全部目录条目」统一判定 ——
                // 真实样本里目录条目与文件可能混排，单遍边扫边判会把
                // 「目录条目排在文件之后」的合法包误报为缺目录。
                file_parent_prefixes.insert(prefix.clone());
            }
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

    // 规则：条目顺序 —— **提示级（Warning），不阻断**。
    //
    // 修正（2026-11-11）：旧实现把「config.yaml 必须是第 0 条」设为 Error，依据是
    // 「5 个真实包一律 config.yaml 第 0 条」。但本项目自己的逆向报告 §3.2 / §9#19
    // 明确记载 **BDeT7S 的 config.yaml 位于最后两条（第 235/236 项）**，并下结论
    // 「『第一层』指路径层级而非条目顺序，校验器不应要求首个条目」。据此：
    //   · 导出侧仍把 config.yaml 写在最前（与多数真实包一致，零成本）；
    //   · 导入侧只把它当**提示**，否则会误拒合法的 BDeT7S 式包。
    items.push(CheckItem {
        id: "zip.entry.order".into(),
        severity: Severity::Warning,
        message: if first_entry.as_deref() == Some("config.yaml") {
            "config.yaml 位于压缩包第 0 条（与多数真实包一致）✓".into()
        } else {
            format!(
                "config.yaml 不在第 0 条（当前第 0 条是「{}」）—— 这**不影响导入**\
                 （App 按路径层级识别包，真实样本 BDeT7S 的 config.yaml 就在末尾）；\
                 仅为与多数真实包一致，建议放到最前",
                first_entry.as_deref().unwrap_or("空包")
            )
        },
        passed: first_entry.as_deref() == Some("config.yaml"),
    });

    // 规则：**显式目录条目**（真机导入的硬性要求，2026-11-06 真机失败后补上）
    //
    // `h7.d.a()` 只对目录条目调 mkdirs()，对文件条目直接 createNewFile() 且
    // 不创建父目录。缺目录条目 → `IOException: No such file or directory`。
    // 5 个真实可导入包全部满足此规则，故这里设为 Error 级阻断交付。
    // 顺序无关的缺失判定：文件需要的父目录 - 全部目录条目
    let missing_dirs: std::collections::BTreeSet<String> = file_parent_prefixes
        .difference(&dir_entries)
        .cloned()
        .collect();
    let mut missing: Vec<String> = missing_dirs.iter().cloned().collect();
    missing.sort();
    // 只有存在“带路径的文件”时才需要目录条目；纯根层文件的包不应被误拒。
    let needs_dir_entries = !file_parent_prefixes.is_empty();
    items.push(CheckItem {
        id: "zip.dir.entries".into(),
        severity: Severity::Error,
        message: if !needs_dir_entries && dir_entries.is_empty() {
            "包内文件都在根层，无需目录条目 ✓".into()
        } else if missing.is_empty() && !dir_entries.is_empty() {
            format!("包内 {} 个目录条目齐全，每一级父目录都有显式目录项 ✓", dir_entries.len())
        } else if dir_entries.is_empty() {
            "包内没有任何目录条目 —— MultiTTS 解压时不会创建子目录，\
             导入必然报 IOException: No such file or directory（请用本项目组包器重新打包）"
                .into()
        } else {
            format!(
                "这些父目录缺少显式目录条目，真机解压会失败：{}",
                missing.join("、")
            )
        },
        passed: missing.is_empty() && (!needs_dir_entries || !dir_entries.is_empty()),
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

/// 从模型目录向上找 build meta（`work_dir/model_meta-*.json`），读 `quality_ok`。
///
/// 标准布局：`work_dir/models/<code>` → `work_dir/model_meta-<code>.json`。
/// 2026-12-12 Phase 0：UI 手动选目录时没有 `buildResult`，`req.quality_ok`
/// 为 None；如果只信请求字段，用户重选目录即可绕过门禁。Rust 边界再从
/// 磁盘 meta 兜一层：找到且为 false 就拒绝。
fn quality_ok_from_build_meta(model_root: &std::path::Path, voice_code: &str) -> Option<bool> {
    let expected = format!("model_meta-{voice_code}.json");
    let mut dirs: Vec<std::path::PathBuf> = vec![model_root.to_path_buf()];
    if let Some(p) = model_root.parent() {
        dirs.push(p.to_path_buf());
        if let Some(pp) = p.parent() {
            dirs.push(pp.to_path_buf());
        }
    }
    for d in dirs {
        let Ok(rd) = std::fs::read_dir(&d) else { continue };
        for e in rd.flatten() {
            let p = e.path();
            let name = p.file_name().and_then(|n| n.to_str()).unwrap_or("");
            if name != expected {
                continue;
            }
            let Ok(txt) = std::fs::read_to_string(&p) else { continue };
            let Ok(v) = serde_json::from_str::<serde_json::Value>(&txt) else { continue };
            if let Some(q) = v.get("quality_ok").and_then(|x| x.as_bool()) {
                return Some(q);
            }
        }
    }
    None
}

/// P1 复审：build meta JSON 不在目录链上时（手动指定模型目录的最常见形态），
/// 从目录内 `model.onnx` 的 metadata `mtts_quality_ok` 兜底读取质量门禁结论。
///
/// 引擎侧在构建收尾把门禁结论固化进交付模型（`build._patch_quality_meta`），
/// 与 `mtts_noise_scale` 等键同一机制。只有显式 `false` 才拒绝：旧底模
/// （手工摆放/三方底模）没有该键，保持「未知不拦」的历史行为。
fn quality_ok_from_onnx_meta(model_root: &std::path::Path) -> Option<bool> {
    let onnx = model_root.join("model.onnx");
    if !onnx.is_file() {
        // 组包器接受的 onnx 可能不止 model.onnx（probe_model_dir 扫描）；
        // 兜底只认主模型名，其余形态回退 build meta 路径。
        return None;
    }
    let meta = onnx_metadata(&onnx);
    match meta.get("mtts_quality_ok").map(|s| s.as_str()) {
        Some("false") => Some(false),
        Some("true") => Some(true),
        _ => None,
    }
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
    /// 采样率（跟随模型）。传 0 时从 model.onnx 的 metadata `sample_rate` 自动读取；
    /// 若模型也没有该 metadata（第三方底模），**必须显式传值**，否则拒绝打包
    /// （P2-4：旧实现静默回退 8000，会让 22.05k/24k/44.1k 模型慢 5.5 倍）。
    #[serde(default)]
    pub sample_rate: u32,
    /// 多说话人模型里的 sid。省略时从 ONNX metadata 自动推断（见 `resolve_speaker_id`）。
    ///
    /// 本项目的声纹适配流程会把新音色烘焙成第 175 个说话人，必须显式传 "174"；
    /// 旧版硬编码 "0" 会让手机端永远播底模第 0 号音色。
    #[serde(default)]
    pub speaker_id: Option<String>,
    /// 构建质量门禁（build meta 的 `quality_ok`）。Some(false) 时拒绝打包 ——
    /// 2026-12-12 Phase 0：旧实现 UI 组包完全不看裁定，用户看到「质量不达标」
    /// 仍能导出 cos 0.9455 的包；CLI 会拦、UI 不拦是结构性漏洞。
    #[serde(default)]
    pub quality_ok: Option<bool>,
    /// 性别 0 女 / 1 男
    pub gender: u8,
    /// 描述（可选）
    pub desc: Option<String>,
    /// 输出目录（zip 落在这里）
    pub out_dir: String,
}

/// 极简 ONNX protobuf 解析：只取 `ModelProto.metadata_props`（field 14，
/// 嵌套 `StringStringEntryProto{key=1,value=2}`）。
///
/// 不引入 protobuf 依赖即可读出 sherpa-onnx 写入的 `sample_rate` / `n_speakers` /
/// `model_type` —— 这三个值决定 config.yaml 的 `sampleRate` 与 `speakerId` 是否合法。
pub fn onnx_metadata(path: &std::path::Path) -> std::collections::HashMap<String, String> {
    use std::collections::HashMap;
    let mut out = HashMap::new();
    let Ok(bytes) = std::fs::read(path) else {
        return out;
    };
    let mut p = 0usize;

    fn varint(b: &[u8], p: &mut usize) -> Option<u64> {
        let mut v = 0u64;
        for s in (0..70).step_by(7) {
            if *p >= b.len() {
                return None;
            }
            let c = b[*p];
            *p += 1;
            v |= ((c & 0x7f) as u64) << s;
            if c & 0x80 == 0 {
                return Some(v);
            }
        }
        None
    }
    fn field(b: &[u8], p: &mut usize) -> Option<(u32, u8)> {
        let tag = varint(b, p)?;
        Some(((tag >> 3) as u32, (tag & 7) as u8))
    }
    fn skip(b: &[u8], p: &mut usize, wire: u8) -> Option<()> {
        match wire {
            0 => { varint(b, p)?; }
            1 => *p += 8,
            2 => {
                let n = varint(b, p)? as usize;
                *p += n;
            }
            5 => *p += 4,
            _ => return None,
        }
        Some(())
    }
    fn read_bytes<'a>(b: &'a [u8], p: &mut usize) -> Option<&'a [u8]> {
        let n = varint(b, p)? as usize;
        if *p + n > b.len() {
            return None;
        }
        let s = &b[*p..*p + n];
        *p += n;
        Some(s)
    }

    while p < bytes.len() {
        let Ok(_) = (|| -> Result<(), ()> {
            let (num, wire) = field(&bytes, &mut p).ok_or(())?;
            if num == 14 && wire == 2 {
                let sub = read_bytes(&bytes, &mut p).ok_or(())?;
                let mut q = 0usize;
                let mut key = String::new();
                let mut val = String::new();
                while q < sub.len() {
                    let (n2, w2) = field(sub, &mut q).ok_or(())?;
                    if w2 != 2 {
                        break;
                    }
                    let s = read_bytes(sub, &mut q).ok_or(())?;
                    if n2 == 1 {
                        key = String::from_utf8_lossy(s).into_owned();
                    } else if n2 == 2 {
                        val = String::from_utf8_lossy(s).into_owned();
                    }
                }
                if !key.is_empty() {
                    out.insert(key, val);
                }
            } else {
                skip(&bytes, &mut p, wire).ok_or(())?;
            }
            Ok(())
        })() else {
            break;
        };
    }
    out
}

/// 交付态采样参数（可选）：ONNX metadata 标定值优先，全部缺省时才回退通用值。
#[derive(Debug, Clone, Default)]
pub struct SynthParams {
    pub noise_scale: Option<f64>,
    pub noise_scale_w: Option<f64>,
    pub length_scale: Option<f64>,
}

impl SynthParams {
    /// 与 ParamJson 通用缺省合并：None 的键用缺省值补齐。
    fn or_defaults(&self) -> (f64, f64, f64) {
        (
            self.noise_scale.unwrap_or(0.667),
            self.noise_scale_w.unwrap_or(0.8),
            self.length_scale.unwrap_or(1.0),
        )
    }
}

/// 解析本次打包应写入的实际参数：sample_rate、speaker_id、n_speakers、
/// 模型导出时记录的 `mtts_speaker_id`（用于一致性校验），以及**按音色标定**
/// 的交付态采样参数（`mtts_noise_scale` 等键；第三方底模缺省为 None）。
///
/// 采样率缺失时**不再静默回退 8000**（P2-4）：8000 只对 AISHELL3 老底模成立，
/// 第三方 22.05k/24k/44.1k 模型按 8000 打包会让手机端以错误采样率播放
/// （慢/快 5.5 倍，且听感严重失真）。必须由调用方显式传 sample_rate。
fn resolve_speaker_params(
    req: &PackRequest,
    model_root: &std::path::Path,
) -> Result<(u32, String, Option<u32>, Option<String>, SynthParams), String> {
    let mut sample_rate = req.sample_rate;
    let mut n_speakers: Option<u32> = None;
    let mut recorded_sid: Option<String> = None;
    let mut synth_params = SynthParams::default();
    let mut speaker_id = req.speaker_id.clone().unwrap_or_else(|| "0".to_string());

    // 优先读主模型 model.onnx；旧实现取 read_dir 的第一个 .onnx，
    // 多模型目录可能读到旧模型/量化模型的 metadata。
    let onnx = std::fs::read_dir(model_root).ok().and_then(|it| {
        let paths: Vec<PathBuf> = it
            .flatten()
            .map(|e| e.path())
            .filter(|p| p.extension().map(|x| x.eq_ignore_ascii_case("onnx")).unwrap_or(false))
            .collect();
        paths
            .iter()
            .find(|p| {
                p.file_name()
                    .map(|n| n.eq_ignore_ascii_case("model.onnx"))
                    .unwrap_or(false)
            })
            .cloned()
            .or_else(|| paths.into_iter().next())
    });
    if let Some(onnx) = onnx {
        let meta = onnx_metadata(&onnx);
        if sample_rate == 0 {
            sample_rate = meta.get("sample_rate").and_then(|v| v.parse().ok()).unwrap_or(0);
        }
        n_speakers = meta.get("n_speakers").and_then(|v| v.parse().ok());
        recorded_sid = meta
            .get("mtts_speaker_id")
            .filter(|s| s.parse::<u32>().is_ok())
            .cloned();
        // 按音色标定的采样参数（Python 侧 calibrate_synth_params 写入）。
        // 解析失败（缺键/非法浮点）保持 None → 回退通用缺省，不阻断打包。
        synth_params.noise_scale = meta
            .get("mtts_noise_scale")
            .and_then(|v| v.parse::<f64>().ok());
        synth_params.noise_scale_w = meta
            .get("mtts_noise_scale_w")
            .and_then(|v| v.parse::<f64>().ok());
        synth_params.length_scale = meta
            .get("mtts_length_scale")
            .and_then(|v| v.parse::<f64>().ok());
        if req.speaker_id.is_none() {
            // 本项目微调/适配产物会把新音色写在 ONNX metadata。没有该标记的
            // 第三方底模保持旧的 0 号缺省。
            speaker_id = recorded_sid
                .clone()
                .unwrap_or_else(|| "0".to_string());
        }
    }
    if sample_rate == 0 {
        // P2-4：不再静默回退 8000。手机端 config.yaml 的 sampleRate 决定
        // 播放器按什么速率解码；错误采样率会让 22.05k/24k/44.1k 模型慢 5.5×
        // 或快若干倍。模型没写 metadata 时只能要求调用方显式给出。
        return Err(
            "无法确定模型采样率：model.onnx 缺 `sample_rate` metadata，且组包请求未显式传 \
             sample_rate。第三方底模请在组包时传入实际采样率（如 22050 / 24000 / 44100）；\
             静默按 8000 打包会让手机端以错误速率播放。"
                .to_string(),
        );
    }
    Ok((sample_rate, speaker_id, n_speakers, recorded_sid, synth_params))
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

/// 该文件是否属于「下载器残留 / macOS 隔离属性 / 说明文档」，不应进包。
///
/// 依据 5 个真实语音包逐条对账：包内只有 `config.yaml`、`engines.yaml`、
/// `<引擎>/...` 下的模型与头像资源，没有 `.download_complete.json`、
/// `__MACOSX/._*`（AppleDouble）、`.gitattributes`、`README.md`。
/// 尤其 `t4.b.a` 会用 README 里的关键字判定 Kokoro/Kitten/Matcha 分支，
/// 混入一个无关的 README.md 可能让分支判定走错。
fn is_packaging_noise(rel: &Path) -> bool {
    rel.components().any(|c| {
        let s = c.as_os_str().to_string_lossy();
        s.starts_with('.') || s == "__MACOSX"
    }) || rel
        .extension()
        .map(|e| e.eq_ignore_ascii_case("md"))
        .unwrap_or(false)
        // 试听产物（preview-*.wav / preview_*.wav）不应进包
        || rel
            .file_name()
            .map(|n| {
                let name = n.to_string_lossy().to_lowercase();
                // README* 也不应进包：sherpa 加载器会读模型目录里的 README
                // 判定 Kokoro/Kitten/Matcha 分支，混入无关说明可能走错分支。
                name.starts_with("preview") || name.starts_with("readme")
            })
            .unwrap_or(false)
}

/// 临时 zip 的清理守卫：任何提前返回（写失败/自检失败/取消）都会删掉半成品。
struct RemoveOnDrop(PathBuf);

impl Drop for RemoveOnDrop {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
    }
}

/// 递归收集目录下所有文件（相对路径, 绝对路径, 大小），过滤非资源文件。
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
                if is_packaging_noise(&rel) {
                    continue;
                }
                // 过小的 .onnx（LFS 指针/截断残片）不打进包：手机端若扫描到
                // 这份「模型」会直接加载失败。真正的主模型由 probe_model_dir
                // 的 1 MiB 门保证存在。
                if rel
                    .extension()
                    .is_some_and(|x| x.eq_ignore_ascii_case("onnx"))
                    && meta.len() <= 1024 * 1024
                {
                    continue;
                }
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
    // 引擎代号/音色代号会进入 config.yaml 顶层键、zip 路径与 param.modelDir。
    // 前端虽然有校验，但 Rust/CLI/API 是最终边界，必须在这里拒绝空值与非法字符。
    if !is_valid_engine_code(&req.engine_code) {
        return Err(format!(
            "引擎代号「{}」非法：只允许字母、数字、下划线，且不能为空",
            req.engine_code
        ));
    }
    if !is_valid_engine_code(&req.voice_code) {
        return Err(format!(
            "音色代号「{}」非法：只允许字母、数字、下划线，且不能为空",
            req.voice_code
        ));
    }
    if req.voice_name.trim().is_empty() {
        return Err("音色名称不能为空".to_string());
    }
    // 2026-12-12 Phase 0：质量门禁必须在 Rust 边界生效。UI 的 packReady 只是
    // 第一道；这里拒绝 Some(false)，并回读磁盘 meta 兜底手动选目录的绕过。
    // P1 复审：meta JSON 不在目录链上时，再从 ONNX metadata 的
    // `mtts_quality_ok` 兜一层（引擎构建收尾固化，与标定参数同机制）。
    let mut meta_quality = quality_ok_from_build_meta(&model_root, &req.voice_code);
    if meta_quality.is_none() {
        meta_quality = quality_ok_from_onnx_meta(&model_root);
    }
    if req.quality_ok == Some(false) || meta_quality == Some(false) {
        return Err("构建质量门禁未通过（音色相似度 / 谱形 / 噪声底不达标）：\
                    已拒绝打包。请重新转译、提高参考音频时长与质量，或显式确认后再导出。"
            .to_string());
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
    if probe.onnx_files.len() > 1 {
        fatal_msgs.push(format!(
            "模型目录含多个 .onnx（{} 个：{}）—— 手机端扫描到哪个模型不确定，请只保留一个主模型",
            probe.onnx_files.len(),
            probe.onnx_files.join("、")
        ));
    }
    // 端侧算子兼容：动态量化（QOperator）会把 Conv 换成 ConvInteger，
    // 桌面 ORT 有该 kernel、手机 sherpa-onnx 1.12.10 没有 —— 2026-12-12
    // 真机实测导入即闪退：
    //   OfflineTts_newFromFile: Could not find an implementation for
    //   ConvInteger(10) node with name '/sdp/cond/Conv_quant'
    // 本地 CPU 烟测能出声，所以必须在组包这一层拦住。
    for name in &probe.onnx_files {
        let bad = onnx_unsafe_ops(&model_root.join(name));
        if !bad.is_empty() {
            fatal_msgs.push(format!(
                "{name} 含手机端不支持的算子 {} —— MultiTTS 1.8.3（sherpa-onnx 1.12.10）\
                 会在加载时抛 OfflineTts_newFromFile 并闪退；请用 fp32 交付\
                 （构建 spec 里 quantize=false）",
                bad.join("、")
            ));
        }
    }
    if !fatal_msgs.is_empty() {
        return Err(format!("模型目录未通过校验：{}", fatal_msgs.join("；")));
    }

    // ── 阶段 2：生成 config.yaml ──
    send_stage("config", "正在生成 config.yaml…");
    let (sample_rate, speaker_id, n_speakers, recorded_sid, synth_params) =
        resolve_speaker_params(req, &model_root)?;
    // 音色参数一致性：调用方显式传入的 speakerId 必须与模型导出时记录的
    // 实际训练行一致。不一致时宁可拒绝打包，也不产出“能导入但播放错误
    // 说话人”的包（本地试听正常、手机上音色完全不对，极难排查）。
    if let (Some(req_sid), Some(rec_sid)) = (req.speaker_id.as_deref(), recorded_sid.as_deref()) {
        if req_sid.trim() != rec_sid.trim() {
            return Err(format!(
                "speakerId「{}」与模型导出时记录的 mtts_speaker_id「{}」不一致：\
                 继续打包会让手机播放错误的说话人。请重新转译，或清空手动填写的 \
                 speakerId，让后端使用模型记录值。",
                req_sid, rec_sid
            ));
        }
    }
    if let Some(n) = n_speakers {
        let sid: u32 = speaker_id.parse().unwrap_or(u32::MAX);
        if sid >= n {
            return Err(format!(
                "speakerId「{speaker_id}」越界：模型只有 {n} 个说话人（合法范围 0..{}）",
                n - 1
            ));
        }
    }
    let mut sp = SpeakerEntry::new(&req.voice_code, &req.voice_name);
    sp.gender = req.gender;
    sp.sample_rate = sample_rate;
    sp.desc = req.desc.clone();
    // pitch: 1.0（2026-12-12 对齐参考包字段集）：可用包样本（BDeTTS 105 条）
    // 每个 Speaker 都带 `pitch: 1.0`，缺字段在端侧反序列化时落到引擎默认值
    // —— 显式写出，不赌默认行为。
    sp.pitch = Some(1.0);
    // 头像文件名 = <code>.<ext>，写进 config.yaml 的 avatar 字段
    // （用 `if let` 而非 `is_some() + unwrap()`：后者在 clippy 里是冗余且易错的写法）
    if let Some(ap) = &req.avatar_path {
        let ext = PathBuf::from(ap)
            .extension()
            .map(|e| e.to_string_lossy().to_string())
            .unwrap_or_else(|| "png".to_string());
        sp.avatar = Some(format!("{}.{}", req.voice_code, ext));
    }
    let mut param = ParamJson::for_model(&req.voice_code);
    param.speaker_id = speaker_id.clone();
    // 按音色标定的交付态采样参数（ONNX metadata `mtts_noise_scale` 等键）
    // 优先于通用缺省 —— 这是「手机端按目标音色的最佳参数合成」的关键路径。
    // 全部缺省（第三方底模）时 or_defaults() 回退通用值，行为与旧版一致。
    let (ns, nsw, ls) = synth_params.or_defaults();
    param.noise_scale = ns;
    param.noise_scale_w = nsw;
    param.length_scale = ls;
    if synth_params.noise_scale.is_some() || synth_params.noise_scale_w.is_some()
        || synth_params.length_scale.is_some()
    {
        send_stage("config", &format!(
            "采用按音色标定的采样参数：noiseScale={ns} / noiseScaleW={nsw} / lengthScale={ls}"
        ));
    }
    sp.param = Some(param.to_json()?);
    let config_yaml = generate_config_yaml(&SpeakerGroup {
        engine_code: req.engine_code.clone(),
        speakers: vec![sp],
    });
    // engines.yaml 一旦存在就会**整体替换** MultiTTS 的引擎表（K6.d.i/m：
    // 先 DELETE ALL 再 INSERT），不是"可选补充"。显式写出可保证声明与包一致。
    // engines.yaml 的 name 是**引擎显示名**，不是音色名。
    // 5 个真实包逐字实证：bdetts→"BDeTTS"、xiaomi→"小米语音"、sougou→"搜狗TTS"。
    // 旧代码把 voice_name 写在这里，导入后引擎列表会显示成音色名，语义错误。
    let engines_yaml = generate_engines_yaml(&req.engine_code, engine_display_name(&req.engine_code));

    // 生成物语义自检：validate_package_zip 只检查 zip 结构，不解析 YAML。
    // 这里立刻把刚生成的 config.yaml 反解析一遍，确保顶层键、音色数、
    // param 7 键（至少 modelDir/speakerId）都真实存在，避免"结构合法但导入失败"。
    let parsed_cfg = parse_config_yaml(&config_yaml);
    let cfg_ok = parsed_cfg.len() == 1
        && parsed_cfg[0].engine_code == req.engine_code
        && parsed_cfg[0].speakers.len() == 1
        && parsed_cfg[0].speakers[0].code == req.voice_code
        && parsed_cfg[0].speakers[0]
            .param
            .as_deref()
            .and_then(|p| serde_json::from_str::<serde_json::Value>(p).ok())
            .map(|v| {
                v.get("modelDir").and_then(|x| x.as_str()).is_some()
                    && v.get("speakerId").and_then(|x| x.as_str()).is_some()
                    && v.get("noiseScale").is_some()
                    && v.get("noiseScaleW").is_some()
                    && v.get("lengthScale").is_some()
                    && v.get("threadNumber").is_some()
                    && v.get("provider").is_some()
            })
            .unwrap_or(false);
    if !cfg_ok {
        return Err(
            "生成的 config.yaml 语义校验失败（顶层键/音色代号/param 7 键不完整）".to_string(),
        );
    }
    if !engines_yaml.contains(&format!("code: {}", req.engine_code)) {
        return Err("生成的 engines.yaml 未声明当前引擎".to_string());
    }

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
    // 先写临时文件，自检通过后再 rename；避免失败时留下半成品 zip。
    let tmp_zip = out_dir.join(format!(".{}.part.zip", safe_name));
    let _cleanup = RemoveOnDrop(tmp_zip.clone());

    // 总量 = 模型文件 + config.yaml + README + 头像 ×2（<engine>/avatar 与根层各一份）
    let avatar_len = req
        .avatar_path
        .as_ref()
        .and_then(|p| std::fs::metadata(p).ok())
        .map(|m| m.len())
        .unwrap_or(0);
    let total: u64 = files.iter().map(|(_, _, s)| *s).sum::<u64>()
        + config_yaml.len() as u64
        + engines_yaml.len() as u64
        + readme_text(&req.voice_name).len() as u64
        + avatar_len * 2;

    send_stage("pack", "正在打包…");
    let file = std::fs::File::create(&tmp_zip).map_err(|e| format!("创建压缩包失败：{e}"))?;
    let mut zw = zip::ZipWriter::new(file);
    let opt: zip::write::FileOptions<'_, ()> =
        zip::write::FileOptions::default().compression_method(zip::CompressionMethod::Deflated);

    // ── 显式目录条目（真机导入的硬性要求，缺了必失败）──
    //
    // 反编译 `h7.d.a()`（MultiTTS 1.8.3 的解压函数）：
    //   ZipInputStream 逐条遍历；
    //   if (entry.isDirectory()) new File(dest, name).mkdirs();
    //   else new File(dest, name).createNewFile();   ← **不创建父目录**
    //
    // 也就是说，只要 zip 里没有 `<engine>/`、`sherpa/shala/` 这样的目录条目，
    // 写到第一个带路径的文件时 `createNewFile()` 就会抛
    // `IOException: No such file or directory`，解压中断。
    // 5 个真实可导入包逐条核对：每个文件的**每一级**父目录都有显式目录条目，
    // 且都放在文件条目之前。这里完全照做。
    let mut inner_files: Vec<String> = files
        .iter()
        .map(|(rel, _, _)| {
            format!(
                "{}/{}/{}",
                req.engine_code,
                req.voice_code,
                rel.to_string_lossy().replace('\\', "/")
            )
        })
        .collect();
    if let Some(ap) = &req.avatar_path {
        let p = PathBuf::from(ap);
        if p.is_file() {
            let ext = p
                .extension()
                .map(|e| e.to_string_lossy().to_string())
                .unwrap_or_else(|| "png".to_string());
            let name = format!("{}.{}", req.voice_code, ext);
            inner_files.push(format!("{}/avatar/{}", req.engine_code, name));
            inner_files.push(name);
        }
    }
    let mut dirs: std::collections::BTreeSet<String> = std::collections::BTreeSet::new();
    for inner in &inner_files {
        let parts: Vec<&str> = inner.split('/').collect();
        for k in 1..parts.len() {
            dirs.insert(format!("{}/", parts[..k].join("/")));
        }
    }
    // 真实包无论有没有头像都带 `<engine>/avatar/`；保持一致，避免某些版本取图失败
    dirs.insert(format!("{}/avatar/", req.engine_code));
    let mut dir_list: Vec<String> = dirs.into_iter().collect();
    dir_list.sort_by_key(|d| (d.matches('/').count(), d.clone()));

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

    // ① config.yaml —— **必须是 zip 的第一个条目**
    //
    // 反编译 `h7.d.p()`：它用 ZipInputStream **顺序扫描**条目名，
    // 命中 `config.yaml / engines.yaml / roles.yaml / voice_pool.yaml / hanlp.properties`
    // 之一就立刻 close() 并据此判定包类型。5 个真实包一律把 config.yaml 放第 0 条、
    // engines.yaml 放第 1 条 —— 顺序不是习惯，是导入器判定逻辑依赖的。
    // 旧实现把目录条目排在最前，config.yaml 落到第 4 条，属于**偏离真实包结构**。
    zw.start_file("config.yaml", opt)
        .map_err(|e| format!("写入 config.yaml 失败：{e}"))?;
    zw.write_all(config_yaml.as_bytes())
        .map_err(|e| format!("写入 config.yaml 失败：{e}"))?;
    done += config_yaml.len() as u64;
    count += 1;
    emit(done, "config.yaml");

    // ①-b engines.yaml（同为根层声明文件，真实包固定在第 1 条）
    zw.start_file("engines.yaml", opt)
        .map_err(|e| format!("写入 engines.yaml 失败：{e}"))?;
    zw.write_all(engines_yaml.as_bytes())
        .map_err(|e| format!("写入 engines.yaml 失败：{e}"))?;
    done += engines_yaml.len() as u64;
    count += 1;
    emit(done, "engines.yaml");

    // ①-c 目录条目（必须在所有带路径的文件之前）
    //
    // `h7.d.a()` 只对 isDirectory 条目调 mkdirs()，文件条目直接 createNewFile()。
    // 所以目录条目必须**先于**其下的文件出现，否则真机抛
    // `IOException: No such file or directory`（2026-11-06 真机实证）。
    for d in &dir_list {
        zw.add_directory(d.clone(), opt)
            .map_err(|e| format!("写入目录条目 {d} 失败：{e}"))?;
    }

    // ② 模型目录内所有文件 → zip 内 `<引擎代号>/<code>/<相对路径>`
    //
    // 依据 REA 反编译 t4.b.a：模型根目录 =
    //   context.getExternalFilesDir("voice") + "/sherpa/" + <modelDir>
    // 而导入时 zip 解压目标就是 getExternalFilesDir("voice")（h7.r.i），
    // 因此 zip 内必须带 `<引擎代号>/` 这一层，否则 App 在 voice/<modelDir>/
    // 找不到模型，报 "Model directory [...] can not be empty."。
    for (rel, abs, size) in &files {
        if cancel.load(Ordering::Relaxed) {
            drop(zw);
            let _ = std::fs::remove_file(&tmp_zip);
            return Err("已取消打包".to_string());
        }
        // zip 内路径统一用正斜杠（zip 规范）
        let inner = format!(
            "{}/{}/{}",
            req.engine_code,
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
    //
    // 5 个真实包一律把头像放在 `<引擎代号>/avatar/`，故主路径写这里；
    // 同时在根层再放一份同名文件，兼容旧版实现/其它取图路径（成本仅数 KB）。
    // config.yaml 的 avatar 字段仍只写文件名 `<code>.<ext>`。
    if let Some(ap) = &req.avatar_path {
        let p = PathBuf::from(ap);
        if p.is_file() {
            let ext = p
                .extension()
                .map(|e| e.to_string_lossy().to_string())
                .unwrap_or_else(|| "png".to_string());
            let file_name = format!("{}.{}", req.voice_code, ext);
            let bytes = std::fs::read(&p).map_err(|e| format!("读取头像失败：{e}"))?;
            for inner in [
                format!("{}/avatar/{}", req.engine_code, file_name),
                file_name.clone(),
            ] {
                zw.start_file(&inner, opt)
                    .map_err(|e| format!("写入头像失败：{e}"))?;
                zw.write_all(&bytes)
                    .map_err(|e| format!("写入头像失败：{e}"))?;
            }
            // 头像实际写了两份（<engine>/avatar 与根层），进度与文件数都按两份计。
            done += (bytes.len() as u64) * 2;
            count += 2;
            emit(done, &file_name);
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
    let vr = validate_package_zip(&tmp_zip)?;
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

    // 自检通过后才把临时文件转正；失败路径由 RemoveOnDrop 清理。
    // Windows 的 rename 不能覆盖已存在文件，先删旧包保持“重新打包覆盖”的旧行为。
    let _ = std::fs::remove_file(&zip_path);
    std::fs::rename(&tmp_zip, &zip_path).map_err(|e| format!("保存压缩包失败：{e}"))?;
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

/// 解包上限：防止恶意 zip 用超大解压体积/海量条目写满磁盘。
const MAX_EXTRACT_BYTES: u64 = 8 * 1024 * 1024 * 1024;
const MAX_EXTRACT_ENTRIES: usize = 20_000;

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
        let mut total_size: u64 = 0;
        let mut entries: usize = 0;
        for i in 0..archive.len() {
            entries += 1;
            if entries > MAX_EXTRACT_ENTRIES {
                let _ = std::fs::remove_dir_all(&dst);
                return Err(format!(
                    "压缩包条目数超过上限（{}），已拒绝解包",
                    MAX_EXTRACT_ENTRIES
                ));
            }
            let mut entry = archive
                .by_index(i)
                .map_err(|e| format!("读取压缩包条目失败：{e}"))?;
            if !entry.is_dir() {
                total_size = total_size.saturating_add(entry.size());
                if total_size > MAX_EXTRACT_BYTES {
                    let _ = std::fs::remove_dir_all(&dst);
                    return Err(format!(
                        "压缩包解压后体积超过上限（{} GiB），已拒绝解包",
                        MAX_EXTRACT_BYTES / 1024 / 1024 / 1024
                    ));
                }
            }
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
            let cands = [
                dir.join(&g.engine_code).join(&md_name),
                dir.join(&md_name),
                dir.join("voice").join(&md_name),
            ];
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

    /// 按音色标定的采样参数（mtts_noise_scale 等键）必须被 resolve_speaker_params
    /// 读出并覆盖通用缺省（2026-11-16 C 修复的回归防护）。
    #[test]
    fn synth_params_read_from_onnx_metadata() {
        // 构造一个带标定 metadata 的最小 ONNX：直接用 onnx_metadata 能解析的
        // protobuf 布局（ModelProto metadata_props field 14）。
        fn entry(buf: &mut Vec<u8>, key: &str, val: &str) {
            // StringStringEntryProto{key=1,value=2}，wire type 2
            let mut sub = Vec::new();
            for (n, s) in [(1u32, key), (2u32, val)] {
                sub.push((n << 3 | 2) as u8);
                sub.push(s.len() as u8);
                sub.extend_from_slice(s.as_bytes());
            }
            buf.push((14u32 << 3 | 2) as u8);
            // varint 长度（sub 不超过 127 字节即可）
            assert!(sub.len() < 128);
            buf.push(sub.len() as u8);
            buf.extend_from_slice(&sub);
        }
        let dir = std::env::temp_dir().join(format!(
            "mtts-test-synth-{}",
            std::process::id()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        let mut buf = b"\x0a\x08ir_model".to_vec(); // graph field，最小占位
        // ⚠️ 长度必须是 8（"ir_model" 的实际字节数）：旧值 0x0d 多吞 5 字节，
        // 恰好对齐到第二条 metadata 把 sample_rate 漏掉 —— 旧代码靠 8000
        // 静默回退掩盖了这个 fixture 错误（P2-4 回归时暴露）。
        entry(&mut buf, "sample_rate", "22050");
        entry(&mut buf, "n_speakers", "175");
        entry(&mut buf, "mtts_speaker_id", "174");
        entry(&mut buf, "mtts_noise_scale", "0.8");
        entry(&mut buf, "mtts_noise_scale_w", "0.9");
        entry(&mut buf, "mtts_length_scale", "1.15");
        // 尺寸门要求 >1 MiB：重复写合法的 metadata_props 条目把体积撑大，
        // 比补零安全（补零会变成非法 protobuf 字段）。
        let pad = "x".repeat(100);
        for _ in 0..10_000 {
            entry(&mut buf, "pad", &pad);
        }
        assert!(buf.len() > 1024 * 1024);
        std::fs::write(dir.join("model.onnx"), &buf).unwrap();
        let req = PackRequest {
            voice_name: "t".into(),
            voice_code: "t".into(),
            engine_code: "sherpa".into(),
            model_dir: dir.to_string_lossy().into_owned(),
            avatar_path: None,
            sample_rate: 0,
            speaker_id: None,
            quality_ok: None,
            gender: 0,
            desc: None,
            out_dir: dir.to_string_lossy().into_owned(),
        };
        let (sr, sid, n, rec, sp) =
            resolve_speaker_params(&req, &dir).expect("metadata 完整时应成功解析");
        assert_eq!(sr, 22050, "sample_rate 必须来自 metadata（22050，不是 8000 兜底）");
        assert_eq!(sid, "174");
        assert_eq!(n, Some(175));
        assert_eq!(rec.as_deref(), Some("174"));
        assert_eq!(sp.noise_scale, Some(0.8));
        assert_eq!(sp.noise_scale_w, Some(0.9));
        assert_eq!(sp.length_scale, Some(1.15));
        let (ns, nsw, ls) = sp.or_defaults();
        assert_eq!(ns, 0.8);
        assert_eq!(nsw, 0.9);
        assert_eq!(ls, 1.15);
        std::fs::remove_dir_all(&dir).ok();
    }

    /// 第三方底模（无 mtts_* 采样参数键）必须回退通用缺省，不阻断打包。
    #[test]
    fn synth_params_fallback_to_defaults() {
        let sp = SynthParams::default();
        let (ns, nsw, ls) = sp.or_defaults();
        assert_eq!(ns, 0.667);
        assert_eq!(nsw, 0.8);
        assert_eq!(ls, 1.0);
    }

    /// P2-4：模型缺 `sample_rate` metadata 时不得静默按 8000 打包。
    ///
    /// 8000 只对 AISHELL3 老底模成立；第三方 22.05k/24k/44.1k 模型按 8000
    /// 打包会让手机端以错误速率播放（慢 5.5 倍）。必须要求调用方显式传值。
    #[test]
    fn missing_sample_rate_is_rejected() {
        fn entry(buf: &mut Vec<u8>, key: &str, val: &str) {
            let mut sub = Vec::new();
            for (n, s) in [(1u32, key), (2u32, val)] {
                sub.push((n << 3 | 2) as u8);
                sub.push(s.len() as u8);
                sub.extend_from_slice(s.as_bytes());
            }
            buf.push((14u32 << 3 | 2) as u8);
            assert!(sub.len() < 128);
            buf.push(sub.len() as u8);
            buf.extend_from_slice(&sub);
        }
        let dir = std::env::temp_dir().join(format!(
            "mtts-test-nosr-{}",
            std::process::id()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        let mut buf = b"\x0a\x08ir_model".to_vec();
        entry(&mut buf, "n_speakers", "1");
        let pad = "x".repeat(100);
        for _ in 0..10_000 {
            entry(&mut buf, "pad", &pad);
        }
        assert!(buf.len() > 1024 * 1024);
        std::fs::write(dir.join("model.onnx"), &buf).unwrap();
        let mut req = PackRequest {
            voice_name: "t".into(),
            voice_code: "t".into(),
            engine_code: "sherpa".into(),
            model_dir: dir.to_string_lossy().into_owned(),
            avatar_path: None,
            sample_rate: 0,
            speaker_id: None,
            quality_ok: None,
            gender: 0,
            desc: None,
            out_dir: dir.to_string_lossy().into_owned(),
        };
        let err = resolve_speaker_params(&req, &dir)
            .expect_err("缺 sample_rate 必须报错，不能回退 8000");
        assert!(err.contains("sample_rate"), "错误应点名 sample_rate：{err}");
        // 显式传采样率时正常通过（第三方底模的唯一正确用法）。
        req.sample_rate = 24000;
        let (sr, ..) = resolve_speaker_params(&req, &dir).expect("显式 sample_rate 应通过");
        assert_eq!(sr, 24000);
        std::fs::remove_dir_all(&dir).ok();
    }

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

    /// 数字格式：**浮点始终带小数点**（与样本 `speed: 1.0` / `speed: 1.4` 一致）。
    ///
    /// 回归防护（2026-11-11）：旧实现把整数输出成 `1`，与 `fixtures/larktts.config.yaml`
    /// 的 `1.0` 不符，且按逆向报告 §4.2 会触发 Java 侧 `((Double)…)` 的 ClassCastException。
    #[test]
    fn number_formatting_matches_sample() {
        assert_eq!(fmt_f64(1.0), "1.0", "整数浮点必须写出小数点（样本 speed: 1.0）");
        assert_eq!(fmt_f64(0.0), "0.0");
        assert_eq!(fmt_f64(1.4), "1.4");
        assert_eq!(fmt_f64(0.667), "0.667");
        assert_eq!(fmt_f64(1.5), "1.5");
    }

    /// 引擎代号形态校验（MultiTTS 限制字母数字下划线）
    #[test]
    fn engine_code_validation() {
        assert!(is_valid_engine_code("sherpa"));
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
            std::fs::write(md.join("model.onnx"), vec![0u8; 2 * 1024 * 1024]).unwrap();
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
        // bdet7s 是 bdetts 引擎，param 是 CSV/空串；不应按 sherpa 的 JSON 规则误报
        let param_err = report.items.iter().any(|i| i.id.starts_with("param.json.") && !i.passed);
        assert!(!param_err, "非 sherpa 分组不应按 JSON 校验 param");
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
        std::fs::write(base.join("m").join("model.onnx"), vec![0u8; 2 * 1024 * 1024]).unwrap();
        let cfg = "sherpaonnx:\n- !!org.nobody.multitts.tts.speaker.Speaker\n  code: m\n  name: M\n  param: '{\"modelDir\":\"m\"}'\n";
        std::fs::write(base.join("config.yaml"), cfg).unwrap();

        let report = validate_package_dir(&base, "sherpa");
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

    /// **诚实性**：不在实证代号表内的代号应产生 Warning（而非假装通过）
    #[test]
    fn unconfirmed_engine_code_produces_warning_not_pass() {
        // 2026-11-06 实证结论：sherpa-onnx 的代号是 `sherpa`（case 21），必须被识别
        assert!(is_known_engine_code("sherpa"), "sherpa 必须在 36 代号表内");
        assert_eq!(ENGINE_CODE_SHERPA_DEFAULT, "sherpa");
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
            // 顺序对齐真实包：config.yaml 必须第 0 条
            zw.start_file("config.yaml", opt).unwrap();
            zw.write_all(b"bdetts:\n").unwrap();
            zw.add_directory("m/", opt).unwrap();
            zw.start_file("m/model.onnx", opt).unwrap();
            zw.write_all(b"fake-onnx").unwrap();
            zw.start_file("m/tokens.txt", opt).unwrap();
            zw.write_all(b"tok").unwrap();
            zw.finish().unwrap();
        }
        let r = validate_package_zip(&good).expect("应能解析");
        let top = r.items.iter().find(|i| i.id == "zip.top.config").unwrap();
        assert!(top.passed, "首层 config.yaml 应通过：{}", top.message);
        // 缺 tokens.txt 时该条为 Warning，但仍应可交付
        assert!(r.ok, "结构正确的包应判定可交付：{:?}", r.items);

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

    /// 真机回归：没有显式目录条目的包必须被判为不可交付
    /// （2026-11-06 真机报 `IOException: No such file or directory` 的根因）
    #[test]
    fn zip_without_directory_entries_is_rejected() {
        use std::io::Write;
        let p = std::env::temp_dir().join("mts-zip-nodirs.zip");
        {
            let f = std::fs::File::create(&p).unwrap();
            let mut zw = zip::ZipWriter::new(f);
            let opt: zip::write::FileOptions<'_, ()> =
                zip::write::FileOptions::default().compression_method(zip::CompressionMethod::Deflated);
            zw.start_file("config.yaml", opt).unwrap();
            zw.write_all(b"sherpa:\n").unwrap();
            zw.start_file("sherpa/abc/model.onnx", opt).unwrap();
            zw.write_all(b"x").unwrap();
            zw.finish().unwrap();
        }
        let r = validate_package_zip(&p).expect("应能解析");
        let item = r.items.iter().find(|i| i.id == "zip.dir.entries").unwrap();
        assert!(!item.passed, "无目录条目必须判失败：{}", item.message);
        assert_eq!(item.severity, Severity::Error);
        assert!(item.message.contains("No such file or directory"));
        assert!(!r.ok);

        // 补上两级目录条目后应通过
        let p2 = std::env::temp_dir().join("mts-zip-withdirs.zip");
        {
            let f = std::fs::File::create(&p2).unwrap();
            let mut zw = zip::ZipWriter::new(f);
            let opt: zip::write::FileOptions<'_, ()> =
                zip::write::FileOptions::default().compression_method(zip::CompressionMethod::Deflated);
            zw.add_directory("sherpa/", opt).unwrap();
            zw.add_directory("sherpa/abc/", opt).unwrap();
            zw.start_file("config.yaml", opt).unwrap();
            zw.write_all(b"sherpa:\n").unwrap();
            zw.start_file("sherpa/abc/model.onnx", opt).unwrap();
            zw.write_all(b"x").unwrap();
            zw.start_file("sherpa/abc/tokens.txt", opt).unwrap();
            zw.write_all(b"tok").unwrap();
            zw.finish().unwrap();
        }
        let r2 = validate_package_zip(&p2).expect("应能解析");
        let item2 = r2.items.iter().find(|i| i.id == "zip.dir.entries").unwrap();
        assert!(item2.passed, "两级目录条目齐全应通过：{}", item2.message);
        let _ = std::fs::remove_file(&p);
        let _ = std::fs::remove_file(&p2);
    }

    /// 目录条目与文件**混排**（目录条目排在文件之后）也应通过 —— 校验必须与条目顺序无关。
    /// 回归防护（2026-11-11）：旧实现单遍边扫边判，会把这种合法包误报为缺目录。
    #[test]
    fn zip_dir_entries_after_files_still_pass() {
        use std::io::Write;
        let p = std::env::temp_dir().join("mts-zip-dir-after-files.zip");
        {
            let f = std::fs::File::create(&p).unwrap();
            let mut zw = zip::ZipWriter::new(f);
            let opt: zip::write::FileOptions<'_, ()> =
                zip::write::FileOptions::default().compression_method(zip::CompressionMethod::Deflated);
            zw.start_file("config.yaml", opt).unwrap();
            zw.write_all(b"sherpa:\n").unwrap();
            // 先写文件（其父目录条目尚未出现）
            zw.start_file("sherpa/abc/model.onnx", opt).unwrap();
            zw.write_all(b"x").unwrap();
            zw.start_file("sherpa/abc/tokens.txt", opt).unwrap();
            zw.write_all(b"t").unwrap();
            // 目录条目排在文件之后（真实样本存在此形态）
            zw.add_directory("sherpa/", opt).unwrap();
            zw.add_directory("sherpa/abc/", opt).unwrap();
            zw.finish().unwrap();
        }
        let r = validate_package_zip(&p).expect("应能解析");
        let item = r.items.iter().find(|i| i.id == "zip.dir.entries").unwrap();
        assert!(item.passed, "目录条目与文件混排也应通过（顺序无关）：{}", item.message);
        let _ = std::fs::remove_file(&p);
    }

    /// 条目顺序只能是 Warning，**不得阻断导入**。
    /// 依据：逆向报告 §3.2/§9#19 实证 BDeT7S 的 config.yaml 位于最后一条仍可导入。
    #[test]
    fn zip_entry_order_is_warning_not_error() {
        use std::io::Write;
        let p = std::env::temp_dir().join("mts-zip-config-last.zip");
        {
            let f = std::fs::File::create(&p).unwrap();
            let mut zw = zip::ZipWriter::new(f);
            let opt: zip::write::FileOptions<'_, ()> =
                zip::write::FileOptions::default().compression_method(zip::CompressionMethod::Deflated);
            zw.add_directory("sherpa/", opt).unwrap();
            zw.start_file("sherpa/model.onnx", opt).unwrap();
            zw.write_all(b"x").unwrap();
            zw.start_file("sherpa/tokens.txt", opt).unwrap();
            zw.write_all(b"t").unwrap();
            // config.yaml 放最后（BDeT7S 真实形态）
            zw.start_file("config.yaml", opt).unwrap();
            zw.write_all(b"sherpa:\n").unwrap();
            zw.finish().unwrap();
        }
        let r = validate_package_zip(&p).expect("应能解析");
        let order = r.items.iter().find(|i| i.id == "zip.entry.order").unwrap();
        assert!(!order.passed, "config 不在第 0 条时应如实提示");
        assert_eq!(order.severity, Severity::Warning, "顺序只能是提示，不得阻断");
        let top = r.items.iter().find(|i| i.id == "zip.top.config").unwrap();
        assert!(top.passed, "config.yaml 在首层即可，与条目顺序无关");
        assert!(r.ok, "BDeT7S 式（config 在末尾）的包必须可交付：{:?}", r.items);
        let _ = std::fs::remove_file(&p);
    }

    /// engines.yaml 生成形态（对照 fixtures 样本）
    #[test]
    fn engines_yaml_shape_matches_sample() {
        let y = generate_engines_yaml("bdetts", "BDeTTS");
        assert!(y.starts_with(&format!("{ENGINE_CONFIG_TAG}\n")), "应以标签开头");
        assert!(y.contains("\nengines:\n- code: bdetts\n  name: BDeTTS\n  note: null\n"));
    }

    /// engines.yaml 里必须是引擎显示名，不能把音色名写进去（真实样本逐字实证）
    #[test]
    fn engines_yaml_uses_engine_display_name() {
        let y = generate_engines_yaml("sherpa", engine_display_name("sherpa"));
        assert!(y.contains("name: Sherpa ONNX"), "引擎名应来自实证映射：{y}");
        assert_eq!(engine_display_name("bdetts"), "BDeTTS");
        assert_eq!(engine_display_name("xiaomi"), "小米语音");
        assert_eq!(engine_display_name("sougou"), "搜狗TTS");
        assert_eq!(engine_display_name("some_future_engine"), "some_future_engine");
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

    /// 真实出包（2026-12-12 realvoice）：用真实组包器打包两阶段微调产物。
    /// `#[ignore]` 手动跑：`cargo test pack_realvoice_e2e -- --ignored --nocapture`
    /// 与 UI「导出离线语音包」走同一条 `pack_offline_package` 路径。
    #[test]
    #[ignore]
    fn pack_realvoice_e2e() {
        let model_dir = std::path::PathBuf::from(
            r"C:\Users\LY\Desktop\MultiTTS-Studio\build\realvoice\models\realvoice",
        );
        if !model_dir.is_dir() {
            panic!("模型目录不存在：{}", model_dir.display());
        }
        let out_dir = std::path::PathBuf::from(
            r"C:\Users\LY\Desktop\MultiTTS-Studio\outputs",
        );
        std::fs::create_dir_all(&out_dir).unwrap();
        let req = PackRequest {
            voice_name: "真实音色演示".into(),
            voice_code: "realvoice".into(),
            engine_code: "sherpa".into(),
            model_dir: model_dir.to_string_lossy().into_owned(),
            avatar_path: None,
            sample_rate: 44100,
            speaker_id: Some("256".into()),
            quality_ok: Some(true),
            gender: 0,
            desc: Some("两阶段微调（真声优先 + 高质量语料）· demomusic 真实素材".into()),
            out_dir: out_dir.to_string_lossy().into_owned(),
        };
        let zip = pack_offline_package(
            &req,
            &std::sync::atomic::AtomicBool::new(false),
            &make_channel(),
        )
        .expect("真实出包应成功");
        println!("PACKED: {}", zip);
        assert!(std::path::Path::new(&zip).is_file());
    }

    /// 官方底模对照包（2026-12-13 跳段排查）：官方 melo 图 sid=1 直接组包，
    /// 未微调、零改动。用户端决定性判别——若对照包听书同样跳段/吞字，
    /// 则为 MultiTTS 对 melo 类包的长文本引擎缺陷（包侧无解，需 app 侧修
    /// 或换底座路线）；若对照包正常，才是微调图的问题。`#[ignore]` 手动跑。
    #[test]
    #[ignore]
    fn pack_official_base_e2e() {
        let model_dir = std::path::PathBuf::from(
            r"C:\Users\LY\Desktop\MultiTTS-Studio\build\official-base",
        );
        if !model_dir.is_dir() {
            panic!("模型目录不存在：{}", model_dir.display());
        }
        let out_dir = std::path::PathBuf::from(
            r"C:\Users\LY\Desktop\MultiTTS-Studio\outputs",
        );
        std::fs::create_dir_all(&out_dir).unwrap();
        let req = PackRequest {
            voice_name: "官方底模女声-对照".into(),
            voice_code: "officialbase".into(),
            engine_code: "sherpa".into(),
            model_dir: model_dir.to_string_lossy().into_owned(),
            avatar_path: None,
            sample_rate: 44100,
            speaker_id: Some("1".into()),
            quality_ok: Some(true),
            gender: 0,
            desc: Some("未微调官方底模 sid=1 · 跳段问题对照包".into()),
            out_dir: out_dir.to_string_lossy().into_owned(),
        };
        let zip = pack_offline_package(
            &req,
            &std::sync::atomic::AtomicBool::new(false),
            &make_channel(),
        )
        .expect("官方对照包应成功");
        println!("PACKED: {}", zip);
        assert!(std::path::Path::new(&zip).is_file());
    }

    /// int8 快载版（2026-12-12）：量化保护版模型（52MiB）单独成包 ——
    /// fp32 162MB 在端侧 ORT 初始化慢（用户实测「试听卡一下 / 系统 TTS
    /// 超时不生效」的头号嫌疑）。`#[ignore]` 手动跑，同 UI 组包路径。
    #[test]
    #[ignore]
    fn pack_realvoice_fast_e2e() {
        let model_dir = std::path::PathBuf::from(
            r"C:\Users\LY\Desktop\MultiTTS-Studio\build\realvoice\models\realvoice-fast",
        );
        if !model_dir.is_dir() {
            panic!("模型目录不存在：{}", model_dir.display());
        }
        let out_dir = std::path::PathBuf::from(
            r"C:\Users\LY\Desktop\MultiTTS-Studio\outputs",
        );
        std::fs::create_dir_all(&out_dir).unwrap();
        let req = PackRequest {
            voice_name: "真实音色演示-快载版".into(),
            voice_code: "realvoice".into(),
            engine_code: "sherpa".into(),
            model_dir: model_dir.to_string_lossy().into_owned(),
            avatar_path: None,
            sample_rate: 44100,
            speaker_id: Some("256".into()),
            quality_ok: Some(true),
            gender: 0,
            desc: Some("int8 快载版 · 两阶段微调 · demomusic 真实素材".into()),
            out_dir: out_dir.to_string_lossy().into_owned(),
        };
        let zip = pack_offline_package(
            &req,
            &std::sync::atomic::AtomicBool::new(false),
            &make_channel(),
        )
        .expect("int8 快载出包应成功");
        println!("PACKED: {}", zip);
        assert!(std::path::Path::new(&zip).is_file());
    }

    /// 造一个真实模型目录（含 onnx + tokens + lexicon + fst + dict，模拟 VITS 产物）
    fn make_model_dir(tag: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("mts-model-{tag}")).join("xiaoming");
        let _ = std::fs::remove_dir_all(d.parent().unwrap());
        std::fs::create_dir_all(&d).unwrap();
        // 稍大内容，验证分块读取链路
        std::fs::write(d.join("model.onnx"), vec![0u8; 2 * 1024 * 1024]).unwrap();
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
            engine_code: "sherpa".into(),
            model_dir: model_dir.to_string_lossy().to_string(),
            avatar_path: None,
            sample_rate: 44100,
            speaker_id: None,
            quality_ok: None,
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
        assert_eq!(v.engine_code, "sherpa");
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
            engine_code: "sherpa".into(),
            model_dir: model_dir.to_string_lossy().to_string(),
            avatar_path: Some(avatar.to_string_lossy().to_string()),
            sample_rate: 44100,
            speaker_id: None,
            quality_ok: None,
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
        assert!(names.iter().any(|n| n == "withface.png"), "legacy root avatar: {names:?}");
        assert!(
            names.iter().any(|n| n == "sherpa/avatar/withface.png"),
            "avatar under <engine>/avatar/: {names:?}"
        );
        assert!(names.iter().any(|n| n == "README.txt"), "README in zip: {names:?}");
        assert!(names.iter().any(|n| n == "config.yaml"), "top-level config: {names:?}");
        assert!(names.iter().any(|n| n == "engines.yaml"), "engines.yaml: {names:?}");
        // 实证布局：模型必须带 <引擎代号>/ 这一层，否则 App 找不到模型目录
        assert!(
            names.iter().any(|n| n.starts_with("sherpa/withface/")),
            "model files under <engine>/<code>/ : {names:?}"
        );
        assert!(
            !names.iter().any(|n| n.starts_with("withface/")),
            "model files must NOT be at zip root: {names:?}"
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
        std::fs::write(d.join("model.onnx"), vec![0u8; 2 * 1024 * 1024]).unwrap(); // 只 onnx，无 tokens

        let req = PackRequest {
            voice_name: "bad".into(),
            voice_code: "bad".into(),
            engine_code: "sherpa".into(),
            model_dir: d.to_string_lossy().to_string(),
            avatar_path: None,
            sample_rate: 44100,
            speaker_id: None,
            quality_ok: None,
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
            engine_code: "sherpa".into(),
            model_dir: model_dir.to_string_lossy().to_string(),
            avatar_path: None,
            sample_rate: 44100,
            speaker_id: None,
            quality_ok: None,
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
            engine_code: "sherpa".into(),
            model_dir: model_dir.to_string_lossy().to_string(),
            avatar_path: None,
            sample_rate: 44100,
            speaker_id: None,
            quality_ok: None,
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

    /// **真实交付验证**：用 Python 引擎生成的模型目录打出一个可导入 zip。
    ///
    /// 由环境变量触发（`MTTS_REAL_MODEL_DIR` 必填），CI 未设置时静默跳过。
    /// 这条测试同时守住本轮补上的两个关键契约：`sample_rate` 从 ONNX metadata
    /// 自动读取（8000，而非旧版写死的 44100），`speakerId` 指向烘焙出的新音色。
    #[test]
    fn real_voice_package_from_build_output() {
        let Ok(model_dir) = std::env::var("MTTS_REAL_MODEL_DIR") else {
            return;
        };
        assert!(Path::new(&model_dir).is_dir(), "模型目录不存在：{model_dir}");
        let out_dir = std::env::var("MTTS_REAL_OUT_DIR").unwrap_or_else(|_| {
            std::env::temp_dir().join("mts-real-package").to_string_lossy().into_owned()
        });
        let speaker_id = std::env::var("MTTS_REAL_SPEAKER_ID").unwrap_or_else(|_| "174".into());
        let voice_name = std::env::var("MTTS_REAL_VOICE_NAME").unwrap_or_else(|_| "沙拉".into());
        std::fs::create_dir_all(&out_dir).unwrap();

        let req = PackRequest {
            voice_name: voice_name.clone(),
            voice_code: "shala".into(),
            engine_code: "sherpa".into(),
            model_dir: model_dir.clone(),
            avatar_path: None,
            sample_rate: 0, // 强制走 ONNX metadata 自动读取
            speaker_id: Some(speaker_id.clone()),
            quality_ok: None,
            gender: 0,
            desc: Some("由参考音频经声纹适配生成的专属离线音色".into()),
            out_dir: out_dir.clone(),
        };
        let cancel = std::sync::atomic::AtomicBool::new(false);
        let zip_path = pack_offline_package(&req, &cancel, &make_channel())
            .expect("真实模型应能成功打包");

        let report = validate_package_zip(Path::new(&zip_path)).expect("应能读取产出 zip");
        assert!(report.ok, "产出包必须通过结构校验：{:?}", report.items);

        let f = std::fs::File::open(&zip_path).unwrap();
        let mut z = zip::ZipArchive::new(f).unwrap();
        let cfg = {
            let mut buf = String::new();
            use std::io::Read;
            z.by_name("config.yaml").unwrap().read_to_string(&mut buf).unwrap();
            buf
        };
        assert!(cfg.starts_with("sherpa:\n"), "顶层键应为 sherpa：{cfg}");
        assert!(cfg.contains(&format!("\"speakerId\":\"{speaker_id}\"")),
                "config.yaml 必须写入正确的 speakerId：{cfg}");
        assert!(cfg.contains("sampleRate: 8000"),
                "sampleRate 必须来自 ONNX metadata（8000），而非写死 44100：{cfg}");
        assert!(z.by_name("sherpa/shala/model.onnx").is_ok(), "模型应在 sherpa/<code>/ 下");
        assert!(z.by_name("engines.yaml").is_ok(), "应写出 engines.yaml");
        let names: Vec<String> = (0..z.len())
            .map(|i| z.by_index(i).unwrap().name().to_string())
            .collect();
        // 真机回归①：条目顺序必须与真实包一致
        //   h7.d.p() 顺序扫描条目名判定包类型，真实包固定 config 在第 0 条
        assert_eq!(names.first().map(|s| s.as_str()), Some("config.yaml"),
                   "config.yaml 必须是第 0 条：{names:?}");
        assert_eq!(names.get(1).map(|s| s.as_str()), Some("engines.yaml"),
                   "engines.yaml 必须是第 1 条：{names:?}");
        // 真机回归②：目录条目必须在带路径的文件之前出现
        let first_file_with_dir = names.iter().position(|n| n.contains('/') && !n.ends_with('/'));
        let last_dir = names.iter().rposition(|n| n.ends_with('/'));
        if let (Some(ff), Some(ld)) = (first_file_with_dir, last_dir) {
            assert!(ld < ff, "所有目录条目必须早于带路径的文件：{names:?}");
        }
        // 真机回归③：每一级父目录都要有显式目录条目
        for d in ["sherpa/", "sherpa/shala/", "sherpa/avatar/"] {
            assert!(names.iter().any(|n| n == d), "缺少显式目录条目 {d}：{names:?}");
        }
        assert!(!names.iter().any(|n| n.contains(".download_complete.json")),
                "下载器残留文件不应进包：{names:?}");
        let dir_item = report.items.iter().find(|i| i.id == "zip.dir.entries").unwrap();
        assert!(dir_item.passed, "目录条目校验必须通过：{}", dir_item.message);

        println!("REAL_PACKAGE_ZIP={zip_path}");
    }

    /// 纯根层文件（没有子目录）的合法包不应因“无目录条目”被拒。
    #[test]
    fn zip_flat_package_without_dirs_passes() {
        use std::io::Write;
        let p = std::env::temp_dir().join("mts-zip-flat.zip");
        {
            let f = std::fs::File::create(&p).unwrap();
            let mut zw = zip::ZipWriter::new(f);
            let opt: zip::write::FileOptions<'_, ()> =
                zip::write::FileOptions::default().compression_method(zip::CompressionMethod::Deflated);
            zw.start_file("config.yaml", opt).unwrap();
            zw.write_all(b"sherpa:\n").unwrap();
            zw.start_file("model.onnx", opt).unwrap();
            zw.write_all(b"x").unwrap();
            zw.start_file("tokens.txt", opt).unwrap();
            zw.write_all(b"t").unwrap();
            zw.finish().unwrap();
        }
        let r = validate_package_zip(&p).expect("应能解析");
        let item = r.items.iter().find(|i| i.id == "zip.dir.entries").unwrap();
        assert!(item.passed, "纯根层文件无需目录条目：{}", item.message);
        assert!(r.ok, "扁平合法包应可交付：{:?}", r.items);
        let _ = std::fs::remove_file(&p);
    }

    /// validate_model_dir 的 Warning（缺 meta.json）不应把 ok 判成 false。
    #[test]
    fn model_dir_warning_does_not_block() {
        let d = std::env::temp_dir().join("mts-model-warning").join("m");
        let _ = std::fs::remove_dir_all(d.parent().unwrap());
        std::fs::create_dir_all(&d).unwrap();
        // 必须大于 1 MiB 的模型尺寸门（Git LFS 指针/截断残片会被判 Error）
        std::fs::write(d.join("model.onnx"), vec![0u8; 2 * 1024 * 1024]).unwrap();
        let r = validate_model_dir(&d);
        assert!(r.ok, "只有 Warning 时 ok 应为 true：{:?}", r.items);
        assert!(r.items.iter().any(|i| i.id == "meta.json"
            && i.severity == Severity::Warning
            && !i.passed));
        let _ = std::fs::remove_dir_all(d.parent().unwrap());
    }

    /// 133 字节的 Git LFS 指针不能被当成有效模型（2026-12-12 实测数据目录里
    /// 就有这样一个 `model.int8.onnx`，旧实现只看「文件存在」会误判就绪）。
    #[test]
    fn model_dir_rejects_lfs_pointer() {
        let d = std::env::temp_dir().join("mts-model-lfs").join("m");
        let _ = std::fs::remove_dir_all(d.parent().unwrap());
        std::fs::create_dir_all(&d).unwrap();
        std::fs::write(d.join("model.onnx"), vec![0u8; 133]).unwrap();
        let r = validate_model_dir(&d);
        assert!(!r.ok, "LFS 指针不应通过校验：{:?}", r.items);
        assert!(r.items.iter().any(|i| i.id == "model.onnx"
            && !i.passed
            && i.message.contains("LFS")));
        let _ = std::fs::remove_dir_all(d.parent().unwrap());
    }

    /// 打包链路：过小的 .onnx 既不能计入「多个模型」，也不能被打进包。
    #[test]
    fn packer_ignores_small_onnx_sidecar() {
        let d = std::env::temp_dir().join("mts-model-sidecar").join("m");
        let _ = std::fs::remove_dir_all(d.parent().unwrap());
        std::fs::create_dir_all(&d).unwrap();
        std::fs::write(d.join("model.onnx"), vec![0u8; 2 * 1024 * 1024]).unwrap();
        std::fs::write(d.join("model.int8.onnx"), vec![0u8; 133]).unwrap();
        std::fs::write(d.join("tokens.txt"), b"a\n").unwrap();

        let p = probe_model_dir(&d);
        assert_eq!(p.onnx_files, vec!["model.onnx".to_string()],
                   "133 字节指针不应计入模型数：{:?}", p.onnx_files);

        let files = collect_files(&d).unwrap();
        assert!(
            files.iter().all(|(rel, _, _)| rel
                .file_name()
                .and_then(|s| s.to_str())
                != Some("model.int8.onnx")),
            "LFS 指针不应被打进包：{:?}",
            files
        );
        assert!(files.iter().any(|(rel, _, _)| rel
            .file_name()
            .and_then(|s| s.to_str())
            == Some("model.onnx")));
        let _ = std::fs::remove_dir_all(d.parent().unwrap());
    }

    /// ConvInteger 是动态量化的产物，手机 sherpa-onnx 1.12.10 无该 kernel
    /// （真机 `OfflineTts_newFromFile` 闪退）；组包前必须能识别出来。
    #[test]
    fn onnx_unsafe_ops_flags_conv_integer() {
        let d = std::env::temp_dir().join("mts-unsafe-ops").join("m.onnx");
        let _ = std::fs::remove_dir_all(d.parent().unwrap());
        std::fs::create_dir_all(d.parent().unwrap()).unwrap();
        // ONNX 是 protobuf，op_type 以明文字符串存放
        std::fs::write(&d, b"\x0a\x03abcConvInteger\x12\x00").unwrap();
        assert_eq!(onnx_unsafe_ops(&d), vec!["ConvInteger"]);
        std::fs::write(&d, vec![0u8; 4096]).unwrap();
        assert!(onnx_unsafe_ops(&d).is_empty(), "干净模型不应误报");
        let _ = std::fs::remove_dir_all(d.parent().unwrap());
    }

    /// 组包入口必须拒绝空/非法引擎代号，而不是产出坏 YAML。
    #[test]
    fn pack_rejects_invalid_engine_code() {        let model_dir = make_model_dir("bad-engine");
        let req = PackRequest {
            voice_name: "bad".into(),
            voice_code: "bad".into(),
            engine_code: String::new(),
            model_dir: model_dir.to_string_lossy().to_string(),
            avatar_path: None,
            sample_rate: 0,
            speaker_id: None,
            quality_ok: None,
            gender: 0,
            desc: None,
            out_dir: std::env::temp_dir().join("mts-pack-bad-engine").to_string_lossy().to_string(),
        };
        let err = pack_offline_package(
            &req,
            &std::sync::atomic::AtomicBool::new(false),
            &make_channel(),
        )
        .expect_err("空引擎代号必须被拒绝");
        assert!(err.contains("引擎代号"), "错误应说明引擎代号：{err}");
    }

    /// Phase 0：build meta 的 quality_ok=false 必须在 Rust 边界拒绝打包，
    /// 不能只靠前端提示（旧实现 UI 完全不校验裁定）。
    #[test]
    fn pack_rejects_quality_ok_false() {
        let model_dir = make_model_dir("quality-gate");
        let req = PackRequest {
            voice_name: "bad-quality".into(),
            voice_code: "badquality".into(),
            engine_code: "sherpa".into(),
            model_dir: model_dir.to_string_lossy().to_string(),
            avatar_path: None,
            sample_rate: 0,
            speaker_id: None,
            quality_ok: Some(false),
            gender: 0,
            desc: None,
            out_dir: std::env::temp_dir()
                .join("mts-pack-quality-gate")
                .to_string_lossy()
                .to_string(),
        };
        let err = pack_offline_package(
            &req,
            &std::sync::atomic::AtomicBool::new(false),
            &make_channel(),
        )
        .expect_err("quality_ok=false 必须被拒绝");
        assert!(err.contains("质量门禁"), "错误应说明质量门禁：{err}");
    }

    /// P1 复审：build meta JSON 不在目录链上（手动选目录）时，从 ONNX
    /// metadata `mtts_quality_ok` 兜底拦截 —— 门禁不再可通过换目录绕过。
    #[test]
    fn pack_rejects_quality_ok_false_from_onnx_meta() {
        // 构造带 mtts_quality_ok=false 的最小 ONNX（与
        // synth_params_read_from_onnx_metadata 同一套 protobuf 布局）
        fn entry(buf: &mut Vec<u8>, key: &str, val: &str) {
            let mut sub = Vec::new();
            for (n, s) in [(1u32, key), (2u32, val)] {
                sub.push((n << 3 | 2) as u8);
                sub.push(s.len() as u8);
                sub.extend_from_slice(s.as_bytes());
            }
            buf.push((14u32 << 3 | 2) as u8);
            assert!(sub.len() < 128);
            buf.push(sub.len() as u8);
            buf.extend_from_slice(&sub);
        }
        let model_dir = make_model_dir("quality-onnx");
        let mut buf = b"\x0a\x08ir_model".to_vec();
        entry(&mut buf, "sample_rate", "22050");
        entry(&mut buf, "mtts_quality_ok", "false");
        let pad = "x".repeat(100);
        for _ in 0..10_000 {
            entry(&mut buf, "pad", &pad);
        }
        std::fs::write(model_dir.join("model.onnx"), &buf).unwrap();

        let req = PackRequest {
            voice_name: "bad-quality-onnx".into(),
            voice_code: "badqualityonnx".into(),
            engine_code: "sherpa".into(),
            model_dir: model_dir.to_string_lossy().to_string(),
            avatar_path: None,
            sample_rate: 22050,
            speaker_id: Some("0".into()),
            quality_ok: None,
            gender: 0,
            desc: None,
            out_dir: std::env::temp_dir()
                .join("mts-pack-quality-onnx")
                .to_string_lossy()
                .to_string(),
        };
        let err = pack_offline_package(
            &req,
            &std::sync::atomic::AtomicBool::new(false),
            &make_channel(),
        )
        .expect_err("ONNX metadata quality_ok=false 必须被拒绝");
        assert!(err.contains("质量门禁"), "错误应说明质量门禁：{err}");
    }

    /// Phase 0：请求里没带 quality_ok（手动选目录）时，Rust 仍要从磁盘
    /// build meta 读到 false 并拒绝，堵住「重选目录绕过门禁」。
    #[test]
    fn pack_rejects_quality_ok_false_from_meta() {
        let model_dir = make_model_dir("quality-meta");
        let meta = model_dir.parent().unwrap().join("model_meta-badqualitymeta.json");
        std::fs::write(&meta, r#"{"quality_ok": false, "verdict": "x"}"#).unwrap();
        let req = PackRequest {
            voice_name: "bad-quality-meta".into(),
            voice_code: "badqualitymeta".into(),
            engine_code: "sherpa".into(),
            model_dir: model_dir.to_string_lossy().to_string(),
            avatar_path: None,
            sample_rate: 0,
            speaker_id: None,
            quality_ok: None,
            gender: 0,
            desc: None,
            out_dir: std::env::temp_dir()
                .join("mts-pack-quality-meta")
                .to_string_lossy()
                .to_string(),
        };
        let err = pack_offline_package(
            &req,
            &std::sync::atomic::AtomicBool::new(false),
            &make_channel(),
        )
        .expect_err("磁盘 meta quality_ok=false 必须被拒绝");
        assert!(err.contains("质量门禁"), "错误应说明质量门禁：{err}");
    }

    /// 多 ONNX 目录必须拒绝，避免手机端加载到旧模型。
    #[test]
    fn pack_rejects_multiple_onnx() {
        let model_dir = make_model_dir("multi-onnx");
        std::fs::write(model_dir.join("old.onnx"), vec![0u8; 2 * 1024 * 1024]).unwrap();
        let req = PackRequest {
            voice_name: "multi".into(),
            voice_code: "multi".into(),
            engine_code: "sherpa".into(),
            model_dir: model_dir.to_string_lossy().to_string(),
            avatar_path: None,
            sample_rate: 0,
            speaker_id: None,
            quality_ok: None,
            gender: 0,
            desc: None,
            out_dir: std::env::temp_dir().join("mts-pack-multi-onnx").to_string_lossy().to_string(),
        };
        let err = pack_offline_package(
            &req,
            &std::sync::atomic::AtomicBool::new(false),
            &make_channel(),
        )
        .expect_err("多 ONNX 必须被拒绝");
        assert!(err.contains("多个 .onnx"), "错误应说明多 ONNX：{err}");
    }
}
