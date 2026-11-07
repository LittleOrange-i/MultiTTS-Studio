# 深度逆向报告 · MultiTTS 离线语音包构造原理、数据格式与资源加载机制

> 版本：v1.0 · 日期：2026-11-06
> 分析对象：`C:\Users\LY\Music\MultiTTS_1.8.3.apk`（SHA-256 `d3f7736b1bf162829677c0772a344696f8f5940e99f45879aa5e26070d0416af`，145 MB）
> 　`C:\Users\LY\Music\离线语音包\` 下 5 个真实离线语音包（4.174 GiB 压缩 / 4.788 GiB 展开）
> 方法：**REA MCP**（`open_binary` → `inspect_android_package` / `inspect_artifact` / `search_android_classes` / `inspect_android_class` / `inspect_android_method` / `trace_android_references` / `inspect_native_exports` 等）+ 独立 DEX 字节码级字符串还原 + 5 个包的逐文件二进制对账
> 定位：对 `docs/archive/评估结论-MultiTTS离线语音包拆解分析.md`、`docs/逆向实证报告-MultiTTS反编译与离线通道验证.md`、`docs/离线语音包制作指导-全流程可视化方案.md` 的**增量复核与纠错**。差异清单见 §9。
>
> **v1.1 更新（同日 19:35 后）**：启用独立 IDA MCP + Unicorn 模拟执行，已把 §0-6 / §9-24 / §11 中标注为「高置信推断」的**引擎代号 `sherpa` 升级为静态实证**，并还原出 MultiTTS 1.8.3 全部 36 个引擎代号。详见新报告 `docs/离线语音包独立制作规格与缺口清单.md` §1，以及下方 §11 的更新说明。该报告同时给出可直接照做的包规格与「还缺什么」清单。

---

## 0. 结论速览

1. **离线包是「纯静态目录 + 两份 YAML」的开放容器**，无签名、无加密、无清单校验、无安装脚本。导入即解压到 App 私有外部目录 `…/Android/data/org.nobody.multitts/files/voice/`。
2. **包内不存在统一的目录模板**。顶层键（`config.yaml` 的 group）= 引擎代号 = 该引擎的资源根目录名；但每个引擎内部的资源拓扑完全不同。本次在既有 `bdetts` 之外，首次完整拆解了 **`sougou`、`xiaomi`** 两种引擎拓扑，以及 `bdetts` 的**双 app-id 混合包**形态。
3. **`config.yaml` 不是「Speaker 数组」，而是 `Map<引擎代号, List<Speaker>>`**；`Speaker` 实体有 **16 个字段**（含运行时字段 `group`/`id`），`Engine` 有 8 个字段。YAML 至少支持 3 种根形态。
4. **加载链路已代码级闭合**：`zip → 解包到 voice/ → SnakeYAML 读 config.yaml/engines.yaml → group 字符串 → native code2id → 36 分支引擎工厂 → 各引擎按自身规则拼资源路径`。
5. **既有文档对 sherpa-onnx 通道的目录规格是错的**：模型必须放在 `voice/sherpa/<modelDir>/`，即 zip 内需要 `sherpa/<modelDir>/` 这一层；且 `engines.yaml` 会**整体替换**引擎表，不是"可选补充"。
6. **引擎代号 PoC-0 已结案（v1.1 实证）**：`config.yaml` 顶层键就是 **`sherpa`**（不是 `sherpaonnx`）。用 IDA 反编译 `code2id` + Unicorn 模拟 `initCodeMap`，还原出 1.8.3 全部 36 个代号，sherpa-onnx 对应 **id 21**，与工厂 case 21 = `t4.d` 完全吻合。详见 §11 与新报告。
7. **发现多个包内真实缺陷**（漏注册模型/头像、重复模型、拼写错误、macOS 隔离属性残留、同一模型复制到两个音色），证明自动双向对账校验有实际价值。

---

## 1. 分析能力与边界（诚实声明）

| 能力 | 状态 | 说明 |
|---|---|---|
| REA Android 反编译通道（`jadx-headless-mcp 0.7.1`） | ✅ 可用 | 加载 7674 类 / 1317 资源；类摘要、方法体 Java/Smali、引用追踪全部实测 |
| REA APK/AAB 静态清单（`inspect_artifact` / `inspect_android_package` / `inspect_apk_signature` 视图） | ✅ 可用 | 1318 个 ZIP 条目、Manifest、组件、权限、SDK |
| REA ELF 导出表（`inspect_native_exports`） | ✅ 可用 | `libspeexdsp.so` 2221 个导出符号 |
| REA 深度 native 反汇编（Ghidra / Hopper / IDA / Kuna） | ❌ 未配置 | Windows 主机上 `GHIDRA_INSTALL_DIR` 未设、Hopper 不支持 win32、IDA/Kuna 未注册；`rizin`/`objdump` 可执行文件亦缺失 |
| **独立 IDA MCP（v1.1 追加）** | ✅ **已启用** | 打开 `libspeexdsp.so`（2954 函数），Hex-Rays 反编译、IDAPython `run_script`、数据 xrefs 全部可用；**已完全替代上面缺失的 native 能力**，详见 §11 |
| 独立 JADX-GUI MCP（8650 端口） | ❌ 仍未连接 | 需在 JADX-GUI 里启用 AI MCP 插件；Android 侧全部走 REA 自带 jadx-headless 通道，结论无缺口 |
| 补偿手段 | ✅ | 自行解析 3 个 DEX 的 `fill-array-data` 载荷 + 还原 `o0.c.l(byte[],byte[])` 循环 XOR，恢复 Java 层全部混淆字符串；逐文件 ZIP/二进制对账；**v1.1 追加 Unicorn 模拟执行 oxorany 解密块** |

> 因此，**`code2id` 的 native 内部映射表仍未静态还原**。本报告所有关于引擎代号字符串的结论均标注了证据等级；未把它伪装成 100% 实证。

### 1.1 逆向对象完整性

| 项 | 值 |
|---|---|
| 包名 / 版本 | `org.nobody.multitts` / 1.8.3（versionCode 84） |
| SDK | min 21 / target 35 |
| DEX | `classes.dex` 6,718,588 B、`classes2.dex` 492,448 B、`classes3.dex` 6,216,932 B；共 80,204 条字符串、8.7 万个带代码方法 |
| Native | `lib/arm64-v8a/` 73 个 `.so`（含 `libsherpa-onnx-jni.so`、`libspeexdsp.so`、`libsgtts.so`、`libsgsplit.so`、`libtts-offline.so`、`libonnxruntime.so` 等） |
| 关键资产 | `assets/html/help_zh.html`（7,363 B）、`assets/model/*.onnx`、`data/dictionary/*.bin`（HanLP 词典） |
| 权限 | `MANAGE_EXTERNAL_STORAGE` / `READ|WRITE_EXTERNAL_STORAGE` / `INTERNET` / `FOREGROUND_SERVICE_MEDIA_PLAYBACK` / `RECORD_AUDIO` 等 |
| 组件 | `TTSService`（`android.intent.action.TTS_SERVICE`）、`MainActivity`、`EngineActivity`、`VoicePoolActivity`、`ReplaceActivity`、`DownloadVoiceData` 等 |

---

## 2. 样本总览（新增 3 个包、2 种引擎）

| # | 包 | 顶层键 | 音色数 | 资源文件 | 模型格式 | 采样率 | 压缩 / 展开 |
|---|---|---|---|---|---|---|---|
| 1 | BDeT7S 新元初雨123女声(修正版) | `bdetts` | 121（登记）/ 123（模型） | 123 `.voc.dat` + 106 PNG + `licence.dat` + `text.dat` | BDeTTS voc.dat | 24000 | 1.913 / 2.157 GiB |
| 2 | BDeTTS 番茄畅听AI(10) | `bdetts` | 10 | 10 `.voc.dat`（**2 个 app-id 目录**）+ 2 PNG + 2×`licence.dat` + 2×`text.dat` | 同上（3 种尺寸） | 24000 | 0.151 / 0.172 GiB |
| 3 | BDeTTS 豆包AI(105)+剪映(2) | `bdetts` | 107 | 107 `.voc.dat` + 2 PNG + `licence.dat` + `text.dat` | 同上（2 种尺寸） | 24000 | 1.710 / 1.926 GiB |
| 4 | **小米语音（新）** | `xiaomi` | 4 | 4 `tts.model` + 4 `__MACOSX/._tts.model` + 4 PNG | 小米私有分段容器 | 16000 | 0.255 / 0.351 GiB |
| 5 | **搜狗TTS+24（新）** | `sougou` | 24 | 24 `acoustic/*.bin` + 3 共享词典 + 9 PNG | 搜狗 DNN 声学模型 | 16000 | 0.146 / 0.181 GiB |
| | **合计** | 4 种引擎代号 | **266 个音色** | | | | **4.174 / 4.788 GiB** |

> 与既有文档的样本集差异：既有文档分析的是 4 包（豆包 / 明星名人 / LarkTTS / BDeT7S，361 音色、5.7 GB）。本次 5 包中 **3 包是全新样本**（番茄畅听、小米、搜狗），另有 2 包（豆包、BDeT7S）可用于复核既有结论；明星名人包、LarkTTS 包本次不在目录中，其结论沿用既有文档但未被本次实证覆盖。两次合计覆盖 **7 个不同语音包、4 种引擎代号**。

---

## 3. 离线包的构造原理

### 3.1 三层模型

```
┌─ 第 0 层：ZIP 容器 ─────────────────────────────────────────────┐
│  标准 Deflate ZIP；config.yaml 必须在「第一层路径」（不是第一条    │
│  目录项）；无签名、无校验清单、无 manifest、无 README（除自制包）  │
└───────────────────────────┬────────────────────────────────────┘
                            ▼
┌─ 第 1 层：声明层（根层） ────────────────────────────────────────┐
│  config.yaml   Map<引擎代号, List<!!…speaker.Speaker>>             │
│  engines.yaml  !!…engine.EngineConfig { engines: [Engine…] }       │
└───────────────────────────┬────────────────────────────────────┘
                            ▼
┌─ 第 2 层：资源层（按引擎代号分目录，拓扑因引擎而异） ────────────┐
│  bdetts/<appid>/{licence.dat,text.dat,acoustic/<code>.voc.dat}     │
│  sougou/{dict_zh.dat,dict_en.dat,engdict.dat,acoustic/<code>.bin}  │
│  xiaomi/<code>/tts.model                                          │
│  sherpa/<modelDir>/{model.onnx,tokens.txt,lexicon*,*.fst,*.far,…} │
│  所有引擎： <引擎代号>/avatar/<avatar 文件名>                       │
└─────────────────────────────────────────────────────────────────┘
```

### 3.2 ZIP 容器指纹（5 包完全一致 → 同一类打包工具）

| 特征 | 实测值 | 含义 |
|---|---|---|
| 压缩方法 | 全部 `8 = Deflate`（含目录项，目录项压缩后固定 2 B） | 标准 ZIP，无 LZMA/Zstd |
| 通用标志位 | 全部 `0x808` = bit3（data descriptor）+ bit11（UTF-8 文件名） | 本地头 CRC/尺寸为 0，真实值在数据描述符与中央目录；中文文件名以 UTF-8 存储 |
| 本地头实测 | `flag=0x808`，`crc=0, csize=0, usize=0` | 必须由中央目录读取，流式写入器特征 |
| 版本 | `create_version=20 / extract_version=20`（ZIP 2.0） | 无 ZIP64；最大单文件 148 MB、最大包 2.05 GB 均 < 4 GB |
| `create_system` | 0（MS-DOS/FAT），`external_attr=0` | 不携带 Unix 权限位 |
| 时间戳 | FAT 2 秒粒度；同一包内连续递增（如豆包 15:50:30→15:55:40） | 一次连续打包会话，可据此推断制作时长 |
| extra / comment | 全部 `extra=0`，`zip comment=b''` | 无附加元数据 |
| 目录项 | 3–10 个显式目录条目 | 显式目录，非仅隐式路径 |
| 根层顺序 | 4 包 `config.yaml`/`engines.yaml` 位于**前两条**；**BDeT7S 位于最后两条**（第 235/236 项，共 237） | 证明"第一层"指路径层级而非条目顺序，校验器不应要求首个条目 |

### 3.3 编码

5 个 `config.yaml` 与 `engines.yaml` 全部：**UTF-8、无 BOM、仅 LF（CRLF=0）**，YAML 1.1 风格 SnakeYAML 序列化（`!!org.nobody.multitts.tts.speaker.Speaker` 标签数分别为 121/10/107/4/24，与音色数严格一致）。截图 UI 中"缺少 config.yaml，或以非 UTF-8 编码保存"的校验口径**与实测一致**。

---

## 4. `config.yaml`：数据格式与字段语义（代码级）

### 4.1 根形态（REA `Q6.c.U(P2.a, String)` 实证）

```java
Object obj = yaml.load(fileInputStream);
map = (obj instanceof Config) ? r((Config)obj) : m((Map)obj);   // → HashMap
```

即支持 **2 种根形态 + 1 条兼容投影路径**：

| 形态 | 说明 | 本次样本 |
|---|---|---|
| `Map<String, List<Speaker>>` | 顶层键 = 引擎代号，值 = 该引擎的音色列表 | ✅ 5 包全部 |
| `!!org.nobody.multitts.tts.engine.Config` | REA 类摘要：固定 6 字段 `bdetts / bdotts / msctts / sougou / vcstts / xfpeiyin`，各为 `List<Speaker>` | 遗留格式，未见于样本 |
| `Q6.c.r(Config)` 投影 | 命中上面的 Config 形态时，把固定字段转成 HashMap | 兼容代码路径 |

> **纠正**：既有文档称 config.yaml 是"SnakeYAML 序列化的 Java Speaker 对象数组"——实际是 **Map（按引擎分组）**，且存在第二种带类型标签的 Config 形态。

### 4.2 `Speaker` 实体（REA `inspect_android_class`）

**16 个字段**，`short`/`int`/`float` 类型明确：

| 字段 | 类型 | 语义 / 本次实测 |
|---|---|---|
| `code` | String | 音色唯一 ID；**必须等于声学模型文件名去后缀**（`Z1.a.<init>` 直接拼 `…/acoustic/<code>.voc.dat`） |
| `name` | String | 显示名，可含风格标签 |
| `avatar` | String/null | `<引擎代号>/avatar/` 下的文件名；可复用（豆包 105 个音色共用 `DB.png`）、可空（搜狗 14/24 为 null） |
| `desc` | String/null | 分组/风格描述；搜狗有 3 条 `null` |
| `gender` | **short** | 0=女 / 1=男（实测一致；既有文档"教程称 0 是男"为笔误的判断正确） |
| `locale` | String | `zh-CN`；**可整体省略**（BDeT7S 121 条、小米 4 条均无此字段）→ 生成器不能强制写 |
| `param` | String/null | **引擎专属**，见 §6；不是通用字段 |
| `pitch` | float | 默认 `1.0f`（构造函数硬编码）；BDeT7S 整包省略 |
| `sampleRate` | int | bdetts=24000；sougou/xiaomi=16000 |
| `speed` / `volume` | float | 试听默认倍率；实测范围 speed 1.0–1.65、volume 0.5–3.5 |
| `type` | short | 全部样本 `0` |
| `extendUI` | String | 全部 `''` 或 `null`；**sherpa 引擎用它承载 speakerId 引用**（§7.4） |
| `note` | String | 备注；番茄包用它标记"番茄小说"来源 |
| `group` | String | **运行时字段**，由 YAML 顶层键注入，不写在文件里 |
| `id` | String | **运行时字段**（全局音色 id），不写在文件里；查不到音色时工厂用 `new Speaker("unknown", str)` 兜底 |

`Speaker(Map)` 构造器只读取 **15 个键**（`id/code/name/avatar/desc/group/param/extendUI/type/gender/volume/speed/pitch/sampleRate/locale`），**不读 `note`**；数值用 `((Integer)…).shortValue()` / `((Double)…).floatValue()` 强转 → YAML 里写成字符串会抛异常。`pitch` 默认 1.0f，其余未写的数值字段保持 Java 默认 0。

> **纠正**：既有文档表格列出 13 个字段、把 `type`/`gender` 记为 int、`param` 当作通用多形态字段，并漏掉 `group`/`id` 两个运行时字段及 `note` 不被 Map 构造器读取这一细节。

---

## 5. `engines.yaml` 与引擎注册表（`K6.d` 类）

### 5.1 实测文件

5 包全部带 `engines.yaml`，均为：

```yaml
!!org.nobody.multitts.tts.engine.EngineConfig
engines:
- code: bdetts            # 或 xiaomi / sougou
  name: BDeTTS            # 或 小米语音 / 搜狗TTS
  note: null
  type: inner             # ★ 仅「小米语音」带此字段
```

`Engine` 实体 8 字段：`code, name, note, type, url, header, param, count(int)`。

### 5.2 加载语义（REA `K6.d.i / g / m / k / h`）——**重要纠正**

```java
// K6.d.i(Context)：启动时
File f = new File(getExternalFilesDir("voice") + "/engines.yaml");
if (!f.exists())  g();                       // 不存在 → 灌入 8 个内置引擎
else { EngineConfig c = yaml.load(f); m(c.engines); }   // 存在 → 整体替换引擎表

// K6.d.m(List)：先 DELETE ALL，再逐条 INSERT（Room 事务）
// K6.d.k()：「引擎管理 → 导出数据」把 DB 中当前 engines 表写回 voice/engines.yaml
```

- **`g()` 的 8 个内置引擎**（XOR 解密实证）：`sougou/搜狗TTS`、`msctts/MscTTS`、`microsoft/微软语音`、`bdetts/BDeTTS`、`vcstts/VcsTTS`、`bdotts/BDoTTS`、`mstrans/微软翻译`、`edgetts/Edge接口`。
- `K6.d.h(String)` 是 **12 个代号白名单**：`guagua, azure, mstrans, clipchamp, edgetts, peiyinya, filmora, espeak, google, namiai, doubao, system`（在线/可编辑类引擎）。
- 引擎工厂 `O6.i.load` 另有分支：若 `speaker.group` 以 **`http_`** 开头，则查 DB 的 `Engine` 表并构造 `l(context, engine, speaker)`（HTTP 引擎，与内置帮助文档"目前仅支持添加 http 引擎"一致）。

> **纠正 ①**：既有文档称"engines.yaml 可选，MultiTTS 内置全引擎"——实际 **engines.yaml 一旦存在就是权威全量表**，会清空并替换引擎 DB；不存在时只有 8 个内置引擎。
> **纠正 ②**：既有文档把"真机 → 引擎管理 → 导出 engines.yaml"列为获取 sherpa 引擎代号的最便宜途径——**这条路拿不到 sherpa**：导出的是 DB 中的引擎表（默认仅 8 个或包内声明的那几个），不含硬编码在 `code2id` 里的 sherpa 分支。PoC-0 需改走 §11 的路径。
> **纠正 ③**：`type: inner` 并非 LarkTTS 独有（小米语音也有）；它是 `Engine` 的字符串字段，表示内置引擎。

### 5.3 引擎工厂（REA `O6.i.load`，1.8.3 实测）

```java
Speaker s = Q6.b.b(voiceId);                    // 全局 ConcurrentHashMap 索引
if (s == null) s = new Speaker("unknown", id); // 兜底
if (!s.group.startsWith("http_")) {
    switch (SpeexBridge.code2id(s.group)) {    // native 字符串 → 整数
        case 1 … case 36: 各引擎实现（case 9 = com.xiaomi.ai.local.a；case 21 = t4.d sherpa）
        default: new R6.b(s, 0);               // 未知代号兜底，不崩溃
    }
} else { /* 查 DB 的自定义 HTTP 引擎 */ }
```

> **纠正**：既有文档基于 1.8.1 反编译写"工厂 case 1~20，case 21 = sherpa"；**1.8.3 实际有 36 个 case + default**，且工厂类已从 `i6/f.java` 变为 `O6.i.load`（Guava `CacheLoader`），引擎实例按音色 id 缓存复用。

---

## 6. 索引方式与加载机制（完整链路）

```
用户选择 xxx.zip
  │ h7.r.i() → d.p(uri) 判定包类型(zip/yaml/…)
  │ 解包目标 = context.getExternalFilesDir("voice").getAbsolutePath()
  ▼
…/files/voice/
  ├── config.yaml      ← Q6.c.U() 用 SnakeYAML 读成 HashMap<group, List<Speaker>>
  ├── engines.yaml     ← K6.d.i() 读成 EngineConfig，整体替换 Room engines 表
  ├── bdetts/  sougou/  xiaomi/  sherpa/   ← 顶层目录名 = 引擎代号 = group
  │      └── avatar/…                       ← 头像独立目录
  ▼
音色索引：Q6.b (ConcurrentHashMap<id, Speaker>)，id 为运行时键
  │
  ├─ 展示层：name/avatar/desc/gender/locale/speed/volume/pitch/sampleRate
  └─ 合成层：Speaker.group → SpeexBridge.code2id(group) → 36 分支工厂
              → 各引擎按 Speaker.code / Speaker.param 拼出本地资源路径
              → 加载 native so（libbd_etts / libsgtts / libtts-offline / libsherpa-onnx-jni）
```

**关键结论：包内没有任何"索引文件"**。索引完全由两份 YAML 生成；`code` 是唯一的资源寻址键（或 xiaomi 的目录名 / sherpa 的 `modelDir`）。因此 `code ↔ 文件` 双向对账是唯一有效的完整性校验。

### 6.1 各引擎的资源寻址规则（全部来自 REA 方法体解密）

| 引擎 | 代码位置 | 路径规则 |
|---|---|---|
| `bdetts` | `Z1.a.<init>` / `Z1.a.b` | `<voice>/bdetts/<appid>/text.dat`、`…/licence.dat`、`…/acoustic/<code>.voc.dat`；可选 `…/acoustic/<sub>.ext.dat`、`<code>.res.dat` |
| `sougou` | `E4.a.<clinit>` | `<voice>/sougou/acoustic/`、`…/dict_zh.dat`、`…/engdict.dat`（另见 `dict_en.dat`） |
| `xiaomi` | `com.xiaomi.ai.local.a.<init>` | `<voice>/xiaomi/<code>/`（模型文件名固定 `tts.model`）；`param` 直接 `Integer.parseInt` 成 `TtsOptions(speakerId)` |
| `larktts` | `I4.a.o` / `f4.a.e` | `<voice>/larktts/…`（另有 `/sdcard/larklite/` 兼容路径） |
| `msctts` | `d4.c.<clinit>` | `<voice>/msctts/…` |
| `microsoft` | `r4.b` | `<voice>/microsoft/…` |
| `sherpa` | `t4.b.a` | `<voice>/sherpa/<modelDir>/…`（**详见 §7.4**） |

### 6.2 `param` 的真实语义（推翻既有"5 种形态"的模糊描述）

`param` 是**按引擎分发的字符串**，不是通用配置：

- **bdetts（CSV，最多 6 段，`Z1.a.b` 实证）**：`param.split(",")`，逐段 `a()` 清洗，空段跳过；默认 `["90013", "com.baidu.BaiduMap"]`。
  段义：`[0]=appid`、`[1]=源包名`、`[2]=<sub>.ext.dat 前缀`、`[3]=参数标志`、`[4]=覆盖 text.dat 的字典名`、`[5]=忽略`。
  当 `appid=="6082724"` 且存在第 3 段时，**主/副模型路径互换**并置标志 `"5"`。
- **xiaomi（整数字符串）**：`'1'/'2'/'4'/'6'` = 小米 SDK 的 `speakerId`，直接 `Integer.parseInt`。
- **sougou（null）**：无需参数，靠 `<code>.bin` 文件名寻址。
- **sherpa（JSON）**：见 §7.4。

> **纠正**：既有文档称"明星包 TAC 结构第 4 段编号（如 `,44`）必填"。本次番茄包 4 条 `param: 6082724,com.baidu.searchbox.tts.plugin,`（**第 3 段起全空，Java `split` 会丢弃尾部空串，实际只有 2 段**）依然可用 → 所有段都是可选的，第 4 段并非必填。
> **纠正**：既有文档称 `param: null/''` 时"模型直接从 `{engine}/{code}.voc.dat` 加载"——实际路径是 `<voice>/bdetts/90013/acoustic/<code>.voc.dat`，其中 `90013` 是代码内硬编码的**默认 app-id**。

---

## 7. 语音资源深度剖析

### 7.1 `bdetts` · `.voc.dat`（18.7 / 19.9 / 13.8 MB 三架构）

精确头部布局（对 123+10+107 个文件逐一验证）：

| 偏移 | 内容 | 示例 |
|---|---|---|
| `0x00` | 14 字符制作时间戳 + `\0\0` | `20231109034632` |
| `0x10` | 源音色 ID（15–18 字符）+ `\0` | `4-1699472013674`；百度 APP TAC 模型为 `62_8dc29e26-22d…` |
| `0x20` | 3 字节架构标记 `03 02 XX` | `XX`=01/02/03，见下 |
| `0x23` | **32 位 hex 摘要**（模型指纹） | `94c1f17afa0e8bd3da9140ce93276a8a` |
| `0x56` | 二级 ID（源 ID + 3 位编号） | `4-1699472013674102` |
| `0xDF` | **第二处 32 位 hex 摘要**（既有文档未发现） | `b40ad060be31c367854ec1ea7c214aad` |
| `0x100+` | 高熵权重体（1 MB 采样熵 7.50/8） | 已压缩/量化 |

- 同包同尺寸模型**内容不同**：`jinggongzi` vs `jiuweihu` 差异 **4,196,768 / 18,746,403 = 22.39%**（与既有文档"约 22%"一致）。
- **架构标记 ≠ 性别**：豆包 `gender × size × 0x22` 交叉统计为 `{(女,18.74MB,2):49, (女,18.74MB,3):5, (男,19.86MB,1):49, (男,18.74MB,2):2, (男,18.74MB,3):2}`。即**49 个男声是 19.86 MB，但另有 4 个男声是 18.74 MB**；既有文档"49 个男声全部 19.9 MB、尺寸与性别架构相关"表述过强。
- `licence.dat`：**512 个纯 ASCII hex 字符 = 256 字节许可数据**，3 个 bdetts 包、4 个 app-id 目录内容完全相同（CRC `c2d34936`），是全局共享常量。
- `text.dat`：**自带目录表的文本前端容器**（既有文档只写"文本前端"）。头部 `20230302 / txt_all / <32位hex>`，随后是 17 条 `(文件名, 起始偏移, 长度)` 索引：`term_jiami.dict`、`name.gbk.dict`、`feat_index.dict`、`word2vec.feat`、`segment_label_index.dict`、`segment_postag_lstm.model`、`prosody_lstm.model`、`polyphone_lstm.model`、`chs_tn_disambiguate.model`、`tn_translate.dict`、`polyphone.conf` 等；尾部是可读规则 `21 s@l\r\n22 t@l…`。
  - 豆包与 BDeT7S 的 `text.dat` **字节完全相同**（CRC `a5684c18`）；番茄 `90013` 为 7,267,747 B（17 条索引）、`6082724` 为 6,756,712 B（12 条索引）→ **按 app-id 目录 + 源版本共享**，不是"全引擎共享一份"。

### 7.2 `sougou`（新）· 24 音色

```
sougou/
├── dict_zh.dat   14,623,364 B  头：06 00 00 00 "v1.1.0" + 索引数组
├── dict_en.dat    9,561,198 B  头：5c d8 00 00 58 d8 00 00 …（与 dict_zh 同构，无版本串）
├── engdict.dat      741,649 B  头："v0.2.0" + 长度前缀词条 LSTM0/KISS1/LOVE1/MIUI1/AAAA0…
├── acoustic/<code>.bin ×24
│    23 个 = 7,065,280 B；1 个（yaxinpro.bin）= 7,068,372 B
│    头 44 字节为 11 个 u32 超参，24 个模型完全一致：
│      (15, 235, 256, 6144, 5, 1, 2, 2, 1, 1, 1)
│    紧随一个 float32（各音色不同，如 0x42B6E79F），之后为浮点权重
└── avatar/*.png ×9（14/24 音色 avatar: null）
```

- 24 个 `code` ↔ 24 个 `.bin` **一一对应**；`lvxiaobingx.bin` 与 `lvxiaobing.bin` 头部相同但内容不同（"小冰 X"变体）。
- **重复模型**：`guishu.bin` 与 `guishux.bin` 内容完全相同（CRC `1cf6788c`）→ 同一声学模型被注册为 2 个音色（"诡叔"/"诡叔X"）。
- 原生依赖由 `E4.a.<clinit>` 解密得出：`System.loadLibrary` 依次加载 `omv / evalite_uapi / sgsplit / sgtts / sgproxy_lib` 等 6 个 so，与 APK 内 `libsgtts.so`(5.1 MB)、`libsgsplit.so`(3.7 MB)、`libsgproxy_lib.so`、`libevalite_uapi.so` 对应。

### 7.3 `xiaomi`（新）· 4 音色

```
xiaomi/
├── <code>/tts.model     ← 每音色一个私有容器，66–149 MB
│    mitang   66,443,358    param '4'   小爱同学
│    moli    148,640,756    param '1'   小爱木棉
│    qingcong 78,167,326    param '2'   小爱青葱
│    xinghe   83,611,410    param '6'   小爱星河
├── <code>/__MACOSX/._tts.model   ← 4 份，均 176 B 且内容完全相同
└── avatar/<code>.png ×4
```

- **`tts.model` 是自定义分段容器**：首个 u32 = 段表长度（55/64/67/68 个 u32），其后为连续的 `(起始偏移, 长度)` 对。以 `qingcong` 为例：`(6485,870) → (7355,2208) → (9563,214) → …`，实测 31 段**全部满足 `start[i]+len[i] == start[i+1]`**，末段结束于 14,371,635 B（后续为大块权重）。
- **macOS 打包痕迹**：`__MACOSX/._tts.model` 是 AppleDouble 文件，内嵌 `com.apple.quarantine` 扩展属性：`q/0082;6465f011;Feishu;` → **源文件经飞书下载后，在 macOS 上用 Finder「压缩」打包**，未清理资源分支。这是 5 个包中唯一的来源链证据。
- `engines.yaml` 带 `type: inner`；`param` 是小米 SDK 的 `speakerId`（`TtsOptions(int)`），与 bdetts 的 CSV、sherpa 的 JSON 完全不同。

### 7.4 `sherpa-onnx`（无样本，纯 APK 逆向，REA `t4.b.a` / `t4.c` / `t4.d`）

**模型根目录（决定性）**：

```
context.getExternalFilesDir("voice") + "/sherpa/" + <modelDir>
```

即 zip 内必须是 `sherpa/<modelDir>/…`，**不是** `voice/<modelDir>/`，也不是把模型目录直接放在 zip 根层。

**目录扫描规则（逐条解密，比既有文档完整）**：

| 文件名特征 | 去向 |
|---|---|
| `dict`（精确目录名） | `dictDir` |
| `lexicon` 前缀 | `lexicon` |
| `hifigan` 前缀 | `vocoder`（Matcha 分支） |
| `*.onnx` 后缀 | 主模型（保存文件名，之后拼 `<dir>/<name>`） |
| `*.fst` 后缀 | 追加到 `ruleFsts`（逗号分隔全路径） |
| `*.far` 后缀 | 追加到 `ruleFars`（逗号分隔全路径） |
| `espeak-` 前缀 | `dataDir` |
| `voices.bin`（精确） | `voices` |
| `README` 前缀 | 读文本内容用于判定模型家族 |
| Kokoro 分支额外收集所有 `lexicon*` 文件 | 逗号分隔的 `lexicon` 列表 |

**四分支优先级**（既有文档只写了条件，未写顺序）：

1. `voices.bin` 存在 且（`README` 含 `Kokoro` 或 `modelDir` 小写含 `kokoro`）→ **Kokoro**
2. 否则 `voices.bin` 存在 且（含 `Kitten`/`kitten`）→ **Kitten**
3. 否则 有 `hifigan` vocoder 或 含 `Matcha`/`matcha` → **Matcha**
4. 其余全部 → **VITS**（`OfflineTtsVitsModelConfig`）

最终 `OfflineTtsConfig`：`numThreads`/`provider` 来自 param，`debug=false`，`maxNumSentences=2`，`ruleFsts`/`ruleFars` 为逗号拼接路径。`tokens.txt` 在所有分支里都是**硬编码相对路径** `<dir>/tokens.txt`，不扫描。

**`param` JSON 的精确语义（`t4.c.b`，纠正既有文档）**：

| 键 | 类型 | 默认值 | 备注 |
|---|---|---|---|
| `modelDir` | String | **回退为 `speaker.code`**（`t4.c.a`） | 唯一用 `isNull` 保护的可选键 |
| `noiseScale` | double→float | 0.667 | |
| `noiseScaleW` | double→float | 0.8 | |
| `lengthScale` | double→float | 1.0 | |
| `threadNumber` | int | 4 | |
| `provider` | String | `cpu` | |
| `speakerId` | String | `""` → sid 0 | **不是直接的 sid 数值**：先 `trim()`，若以 `@` 开头则作为 `ExtendUI` 引用键，从 `speaker.extendUI` 解析出的 Map 中取值，再 `Integer.parseInt`；否则直接把字符串解析成整数 |

> ⚠️ `t4.c.b` 的 `getDouble/getInt/getString` 无 `opt*` 保护，**整个 JSON 被一个 try/catch 包住**：只要 param 非空但缺少任一必填键，就会抛异常并被吞掉，后续字段全部退回默认值。因此 sherpa 的 param JSON **必须写全 7 个键**，不能只写 `modelDir`。
> 另：`t4.d.<init>` 依据 `locale` 是否以 `zh`/`ja` 开头或含 `-CN` 决定分句阈值 25 / 50；`speaker.locale` 为 null 时会 NPE，故 sherpa 音色**必须显式写 locale**。

### 7.5 头像资源

- 统一放在 `<引擎代号>/avatar/`，文件名为 `Speaker.avatar` 的值；PNG（IHDR + IDAT，`sBIT`/`gAMA`/`cHRM` 块各异）。
- **可复用**、**可缺省**（`null`）、**可不与 code 同名**（搜狗 `yujiewoman.png` 对应 `xiyue`）。
- 实测缺陷：BDeT7S 有 106 张头像但只登记 121 个音色中的 103 个不同文件名，`meinv.png` 被 19 个音色复用；`moyiji.png` 与 `moyuji.png` 内容完全相同（CRC `91c9c4f8`）。

---

## 8. 制作流程复原

```
① 取模型      从源 APP 私有目录提取（百度地图 90013 / 百度APP 6082724 /
              搜狗输入法 / 小米语音 SDK），或从社区分享包复用
              ↳ voc.dat 头部的 4-<毫秒时间戳> / 62_UUID 直接暴露来源
② 建目录      按 <引擎代号>/… 建立资源树；重命名模型文件为 <code>.<ext>
              ↳ 同包混用两个 app-id 时，各自带一份 licence.dat + text.dat
③ 写声明      config.yaml（UTF-8/LF，Map 形态，逐音色写 12–14 个字段）
              engines.yaml（EngineConfig 标签 + 该包用到的引擎）
④ 打包        zip，config.yaml 位于第一层；头像放 <引擎>/avatar/
              ↳ 5 包共用同一类写入器（0x808 / Deflate / FAT 2s / 无 extra）
              ↳ 小米包在 macOS Finder 压缩，残留 __MACOSX 隔离属性
⑤ 分发/导入   手机 MultiTTS「⋮ → 导入数据」选 zip → 解包到 files/voice/
              → 重载数据 → 发音人列表出现新音色
```

**没有任何编译、加密、签名、哈希校验步骤**；模型本身闭源且不可自产（`.voc.dat`/`.bin`/`tts.model` 均为厂商二进制），制作者做的是"提取 → 改名 → 配置 → 打包"四步。这与既有文档"纯配置工程"的总判断一致，但本次证明了**每个引擎的目录/参数规则都必须单独实现**。

### 8.1 实测到的包内缺陷（校验器应覆盖）

| 包 | 缺陷 |
|---|---|
| BDeT7S | 123 模型 / 121 注册 → `mmaya.voc.dat`、`moxiaoqiao1.voc.dat` **漏注册**；对应头像也成孤儿；另有 `meinv.png`/`moyiji.png` 无对应 code；`moyiji.png` ≡ `moyuji.png` |
| 番茄 | `fanqienv.voc.dat` ≡ `fanqiewenrou.voc.dat`（CRC `6458574d`，同一模型注册两次，仅 speed/volume/pitch 不同）；代码拼写错误 `fenqietianmei`（其它均为 `fanqie*`） |
| 搜狗 | `guishu.bin` ≡ `guishux.bin`（CRC `1cf6788c`） |
| 小米 | 4 份 `__MACOSX/._tts.model` 冗余条目；4 份内容完全相同 |
| 全部 | 目录项与各资源条目混排，无显式校验清单 |

---

## 9. 与现有文档的差异与补充（逐条）

| # | 类别 | 现有文档的说法 | 本次结论 | 证据 |
|---|---|---|---|---|
| 1 | **新增样本** | 4 包 / 361 音色 / 5.7 GB | 本次 5 包 / 266 音色 / 4.174 GiB；**新增番茄畅听、小米、搜狗 3 包与 xiaomi/sougou 2 种引擎**；两次合计 7 包 | `pkg_analyze.py` |
| 2 | **新增拓扑** | 只有 `<engine>/<appid>/acoustic/` 一种结构 | 至少 4 种：bdetts(共享前端+逐音色 voc.dat)、sougou(共享词典+逐音色 .bin)、xiaomi(逐音色目录 tts.model)、sherpa(逐模型 ONNX 目录) | 文件清单 + REA 路径解密 |
| 3 | **纠正** | config.yaml 是 Speaker 对象数组 | 是 `Map<引擎代号, List<Speaker>>`；另支持 `!!…engine.Config` 标签形态（固定 6 字段） | `Q6.c.U`、`inspect_android_class(Config)` |
| 4 | **纠正** | Speaker 13 字段，type/gender 为 int | **16 字段**；`gender/type=short`、`speed/volume/pitch=float`；`group`/`id` 为运行时注入，不写进 YAML；`note` 不被 Map 构造器读取 | `inspect_android_class(Speaker)`、`Speaker.<init>(Map)` |
| 5 | **纠正** | engines.yaml 可选，"内置全引擎" | `K6.d.i()`：存在即 **DELETE ALL + INSERT 整体替换**；不存在才灌入 8 个内置引擎 | `K6.d.i/g/m` |
| 6 | **纠正** | 真机导出 engines.yaml 可拿到 sherpa 代号 | 导出的是 Room `engines` 表（8 个默认或包内声明），**不含硬编码的 sherpa 分支** | `K6.d.k/c/d/g` |
| 7 | **纠正** | 工厂 case 1~20，case 21=sherpa（1.8.1） | 1.8.3 为 `O6.i.load` 的 **36 个 case + default**；case 9=xiaomi、case 21=sherpa；`http_` 前缀走 DB 自定义引擎 | `O6.i.load` |
| 8 | **纠正** | sherpa 包放在 `voice/<modelDir>/`（待实测） | 确认为 **`<external>/voice/sherpa/<modelDir>/`**，且 `modelDir` 缺省时回退为 `speaker.code` | `t4.b.a` + `t4.c.a` |
| 9 | **补充** | sherpa 只列 4 分支粗略条件 | 给出 9 条文件名扫描规则、4 分支**优先级**、`tokens.txt` 硬编码路径、`maxNumSentences=2`、`ruleFsts/Fars` 逗号拼接、Kokoro 多 lexicon 合并 | `t4.b.a` 全量解密 |
| 10 | **纠正** | `Speaker.param = {"speakerId":"<sid>"}` 直接是 sid | `speakerId` 先 trim；若以 `@` 开头是 `extendUI` 引用键，否则才解析为整数；且 **param 必须写全 7 键**，缺键会整段被 catch 吞掉退回默认 | `t4.c.b`、`ExtendUI.getRefValue`(前缀 `@`)、`S6.b.c`(trim) |
| 11 | **纠正** | `param: null/''` → 模型从 `{engine}/{code}.voc.dat` 加载 | 实际 `<voice>/bdetts/90013/acoustic/<code>.voc.dat`，`90013` 是代码内硬编码默认 app-id | `Z1.a.<init>/b` |
| 12 | **纠正** | param 第 4 段编号（`,44`）必填 | param 是最多 6 段的 CSV，全部可选；番茄包第 3 段起为空仍可用（Java `split` 丢弃尾空串） | `Z1.a.b` + 番茄包实证 |
| 13 | **补充** | param "多形态"未说明按引擎分发 | **bdetts=CSV、xiaomi=整数、sougou=null、sherpa=JSON**，四套完全不同的解析代码 | 4 个引擎类的构造器 |
| 14 | **补充** | voc.dat 头部给到 0x6A | 精确布局：`0x00` 时间戳、`0x10` 源 ID、`0x20` `03 02 XX` 架构标记、`0x23` 32-hex、`0x56` 二级 ID、**`0xDF` 第二处 32-hex**；`XX` 与模型架构相关 | 240 个模型逐一比对 |
| 15 | **纠正** | 豆包"49 个男声全部 19.9 MB，尺寸与性别架构相关" | 53 个男声中 4 个为 18.74 MB；54 个女声中 5 个架构标记为 3；**性别不严格决定尺寸** | gender×size×flag 交叉表 |
| 16 | **纠正** | text.dat "全引擎共享一份" | 是**自带 17 条 (文件名,偏移,长度) 目录表的容器**；豆包/BDeT7S 字节相同、番茄 90013 与 6082724 各不同（17/12 条） | text.dat TOC 提取 |
| 17 | **补充** | licence.dat 512B 许可/指纹 | 512 个 **纯 ASCII hex 字符（=256 字节）**，4 个 app-id 目录内容完全相同（CRC `c2d34936`） | 全文解码 + 跨包 CRC |
| 18 | **纠正** | `type: inner` 仅 LarkTTS 有 | 小米语音同样带 `type: inner`；`Engine` 共 8 字段含 `count/url/header/param` | `Engine` 类摘要 + 5 份 engines.yaml |
| 19 | **补充** | zip "标准 Deflate" | 5 包指纹完全一致：flag `0x808`（data descriptor + UTF-8）、本地头 CRC/尺寸为 0、ZIP 2.0、FAT 2 秒时间戳、`extra=0`、无 comment、无 ZIP64；**config.yaml 可以是最后一条**（BDeT7S 第 235 项） | ZIP 中央目录 + 本地头解析 |
| 20 | **补充** | 未涉及制作工具痕迹 | 小米包 `__MACOSX/._tts.model` 内嵌 `com.apple.quarantine; q/0082;6465f011;Feishu;` → **飞书下载 + macOS Finder 压缩** | AppleDouble 全文 |
| 21 | **补充** | 仅发现 BDeT7S 2 个模型漏注册 | 新增：番茄/搜狗各有 1 组**完全相同内容被注册为两个音色**、番茄代码拼写错误 `fenqietianmei`、BDeT7S 孤儿头像与重复头像、小米 4 份冗余 AppleDouble | 跨包 CRC 对账 |
| 22 | **补充** | 未给出内置引擎清单 | 解密 `K6.d.g()` 得 8 个内置引擎代号+名称；`K6.d.h()` 得 12 个白名单代号；`Config` 遗留 6 字段 | XOR 解密 |
| 23 | **补充** | 混淆字符串"运行时派生，静态不可还原" | Java 层 `o0.c.l(byte[],byte[])` 是**简单循环异或**（密钥 8 字节循环，输出 UTF-8）；本报告据此还原了引擎表、全部路径常量、YAML 键名、模型扫描特征 | `o0.c.l` 方法体 + DEX `fill-array-data` 全量还原 |
| 24 | **已实证（v1.1 升级）** | 默认候选 `sherpaonnx`，PoC-0 待实测 | **引擎代号就是 `sherpa`（id 21）**，非推断：IDA 反编译 `code2id` 定位全局 `codeMap`，Unicorn 逐块模拟 `initCodeMap` 的 36 次 oxorany 解密，在 `strlen` 处截获全部明文；与工厂 case 21 / `K6.d.g()` / `K6.d.h()` / `Config` / 5 个真实包五处交叉吻合 | 见 §11、新报告 §1 |
| 25 | **能力边界** | 声称"native so 深度静态分析、oxorany 静态不可还原" | 本次 REA 的 Ghidra/Hopper/IDA/Kuna 与 rizin/objdump 在本机均未配置，**`code2id` 内部表仍未反汇编**；结论基于 REA 的 JADX 通道 + ELF 导出表 + 独立 DEX 分析 | §1 |

---

## 10. 对本项目的直接影响（可执行项）

> 以下针对 `docs/离线语音包制作指导-全流程可视化方案.md` §3.3 的组包规格与截图中的 Step 4 打包面板。

| 优先级 | 问题 | 建议修正 |
|---|---|---|
| **P0** | 组包把模型目录直接放在 zip 根层（`xiaoming/`），但 App 解析的是 `voice/sherpa/<modelDir>/` | zip 内改为 **`sherpa/<modelDir>/`**；或至少提供"引擎子目录"可配置项 |
| **P0** | 引擎代号默认 `sherpaonnx` | 改为 **`sherpa` 为首选、`sherpaonnx` 为备选**，Step 4 提示语同步；真机 PoC 两个各试一次（`code2id` 未匹配走 default，不崩溃） |
| **P0** | param JSON 的 `speakerId` 被当成 sid 值，且可能漏字段 | 写全 7 键；`speakerId` 用纯数字字符串（或以 `@` 引用 `extendUI`）；`locale` 必须显式写（否则 `t4.d.<init>` 会 NPE） |
| **P1** | 头像放在 zip 根层（`xiaoming.png`） | 移到 **`<引擎代号>/avatar/`**，与 5 个真实包一致；需复核 App 的 `/avatar/` 拼接 |
| **P1** | `engines.yaml` 被当作可选 | 生成器应**总是写出**并明确只声明所用引擎；同时提示用户"导入会替换整个引擎表" |
| **P1** | 校验器只查 `model.onnx/tokens/lexicon` 三件套 | 补齐 §7.4 的 9 类文件识别、`*.fst`/`*.far` 逗号路径、`dict`/`espeak-*` 目录、`README` 家族判定；并做 **code ↔ 资源双向对账 + 跨音色 CRC 去重** |
| **P2** | `config.yaml` 生成器按"13 字段"写 | 按 16 字段实体建模，允许 `locale`/`pitch`/`note` 等字段按包省略；数值保持 YAML 数值类型（不要加引号），文件 UTF-8 无 BOM、LF |
| **P2** | `fixtures/` 金标准只有 4 包 | 本次新增 3 包可提取为 `sougou` / `xiaomi` / `bdetts_hybrid` 三组新夹具；`analysis/re2026/text_files.json` 已含 5 份完整 YAML 原文 |

---

## 11. 引擎代号（PoC-0）—— v1.1 已结案：`sherpa`

> 本节在 v1.0 里是「高置信推断」。同日启用**独立 IDA MCP** 后已升级为静态实证，
> 完整方法与 36 个代号全表见 `docs/离线语音包独立制作规格与缺口清单.md` §1。

**v1.0 已确证**：`code2id` 是 `libspeexdsp.so` 的 JNI 导出，输入为 `config.yaml` 顶层键；
该 so 的 23,109 条可打印字符串中没有任何明文代号（oxorany 运行时解密）；
Java 层的 8 内置 + 12 白名单 + `Config` 6 字段均不含 sherpa。

**v1.1 新增实证链**：

1. IDA 反编译 `Java_..._SpeexBridge_code2id`（`0x8FF4C`, 468 B）：它是对全局
   `std::map<std::string,int> codeMap` 的 `__find_equal` 查找；**未匹配时新建 value=0
   的节点插入 map 并返回 0**（旧文档的「返回 64」实为 `operator new(0x40)` 的分配大小）。
2. 定位 `initCodeMap`（`0x7C9FC`, 41,456 B）：含 **36 次** `_lxy_oxor_any_1::X()/Y()` 调用。
   `X()/Y()` 返回全局 `x`/`y` 地址，IDA 数据 xrefs 显示**只有读、没有写** → 运行时恒为 0，
   解密是确定性的（旧文档「密钥运行时派生、静态不可还原」的判断在此被推翻）。
3. Unicorn 逐块模拟 36 个解密块，在 `strlen` 调用点截获明文；IDA 静态导出每个块的
   `MOV W?,#id` / `STR W?,[node+0x38]` 得到 id 映射。脚本见 `analysis/re2026/emulate_blocks.py`。
4. 结果：**id 21 = `sherpa`**，与 `O6.i.load` 工厂 case 21 = `t4.d` 完全吻合；
   8 内置、12 白名单、`Config` 6 字段、5 个真实包顶层键全部落在同一张 36 代号表内。

**结论**：`config.yaml` 顶层键、zip 内资源根目录名均应为 **`sherpa`**。
项目代码 `ENGINE_CODE_SHERPA_DEFAULT` 已由 `"sherpaonnx"` 修正为 `"sherpa"`。
`K6.d.h()` 白名单（12 个）只有 2 个 UI 调用点（长按编辑/删除），与加载无关，
sherpa 不在其中不影响导入。

**仍需做的**：静态实证 ≠ 真机出声。剩下只需按新报告 §6 的 PoC-1，用官方
`vits-icefall-zh-aishell3` 组一个包在真机跑一次，即可闭环验证 opset、sampleRate、
`engines.yaml` 替换副作用等运行时问题。旧的「真机导出 engines.yaml 拿代号」路径依旧无效。

---

## 12. 证据索引与局限

**本次产出（本地工作区，不入库）**：`analysis/re2026/`

| 文件 | 内容 |
|---|---|
| `zip_index.json` / `apk_index.json` | 5 个语音包 + APK 的完整中央目录（文件名/尺寸/CRC/时间戳/标志位） |
| `text_files.json` | 5 份 config.yaml / engines.yaml 全文 |
| `pkg_summary.json` / `pkg_analyze.py` / `pkg_deep.py` / `pkg_deep.out` | 音色字段统计、code↔资源对账、逐条目清单 |
| `bin_forensics.py` / `.out`、`final_forensics.py` | voc.dat 头、text.dat TOC、sougou .bin、xiaomi 段表、AppleDouble、ZIP 元数据 |
| `apk_extract/` | 3 个 DEX、`libspeexdsp.so`、`libsherpa-onnx-jni.so` 等、help_zh.html |
| `decrypt.py` / `dex_recover.py` / `dex_locate2.py` / `dex_xor_strings.txt` | `o0.c.l` 解密器与 DEX 全量混淆字符串还原 |
| `k6g.txt` / `t4b.txt` / `t4c.txt` / `z1.txt` / `more.txt` | 关键方法体的加密字符串原文与解密结果 |

**局限**：
1. 未接真机，所有运行时行为均为静态反编译/模拟推断。**v1.1 更新**：`code2id` 的 native 映射表已用独立 IDA MCP 反汇编 + Unicorn 模拟完整还原（§11），不再是未知项；剩余未知集中在真机 ONNX 运行时兼容性。
2. 明星名人包、LarkTTS 包本次不在样本目录，其 `.ext.dat/.res.dat/.trf/.irf` 结论沿用既有文档，未做二次实证（但 `Z1.a.<init>` 已代码级确认 `.ext.dat` / `.res.dat` 路径规则）。
3. sherpa 分支无真实语音包样本，目录规则完全来自 APK 代码，缺端到端出声验证。
4. DEX 字符串全量还原采用方法内 `fill-array-data` 配对穷举，含少量伪阳性；本报告中所有关键结论均已用 REA `inspect_android_method` 的 Java 方法体二次确认。

---

*本报告的所有"纠正"项均以 1.8.3 APK 的类/方法体或 5 个真实包的逐文件字节为直接依据；推断项已单独标注置信度。*
