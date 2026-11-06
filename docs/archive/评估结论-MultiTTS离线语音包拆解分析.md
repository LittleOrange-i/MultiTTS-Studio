# MultiTTS 离线语音包拆解分析与可行性评估结论

> 分析日期：2026-11-04 · 分析对象：4 个实际语音包（BDeTTS 豆包AI / BDeTTS 明星名人 / LarkTTS / BDeT7S 新元初雨）
> 交叉验证来源：点明圈论坛教程、天坦社区、MT 管理器论坛（binmt）、多家软件站教程与官方说明

---

## 一、四个语音包的实测结构

### 1.1 总体数据

| 语音包 | 引擎 | 音色数 | 模型文件数 | 头像数 | 模型格式 | 采样率 | 大小 |
|---|---|---|---|---|---|---|---|
| BDeTTS-豆包AI+剪映 | bdetts (90013) | 107 | 107 (18.7MB×58 / 19.9MB×49) | 2 | `.voc.dat` | 24000 | 1.84GB |
| BDeTTS-明星(76)名人(11) | bdetts (90013 + 6082724) | 87 | 90013:76 + 6082724:11 | 49 | `.voc.dat` + `.ext.dat`/`.res.dat` | 24000 | 1.44GB |
| LarkTTS | larktts | 46 | 46 (`.trf`×24 / `.irf`×22) + 主模型 larktrf.trf + libspeaker so | 36 | `.trf`/`.irf` | 16000 | 495MB |
| BDeT7S-新元初雨 | bdetts (90013) | 121 | 123 (18.7MB×123) | 106 | `.voc.dat` | 24000 | 2.05GB |
| **合计** | 2 种引擎 | **361** | — | — | — | — | **5.7GB** |

### 1.2 包内目录结构（实测还原）

```
【离线】xxx.zip                      ← 标准压缩（Deflate），第一层必须直接包含 config.yaml
├── config.yaml                      ← 发音人清单（SnakeYAML 序列化的 Java Speaker 对象数组）
├── engines.yaml                     ← 引擎声明（可选，MultiTTS 内置全引擎）
│   !!org.nobody.multitts.tts.engine.EngineConfig
│   engines:
│   - code: bdetts / larktts
│     name: BDeTTS / LarkTTS
│     note: null
│     type: inner                    ← LarkTTS 有此字段，bdetts 包无
└── <engine>/
    ├── avatar/                      ← 发音人头像（PNG/JPG，可空，可多音色复用）
    │   └── <code>.png
    └── <app-id>/                    ← 引擎数据目录（90013=百度地图，6082724=百度APP）
        ├── licence.dat              ← 512B 许可/指纹数据（全包共享一份）
        ├── text.dat                 ← 4.9~7.7MB 文本前端（正则/分词/多音字，全引擎共享）
        └── acoustic/                ← 声学模型目录（每音色一个文件）
            └── <code>.voc.dat / .trf / .irf
```

### 1.3 音色（Speaker）字段实测语义

`config.yaml` 中每个音色是 SnakeYAML 序列化对象，实测字段语义（与教程文档逐字段比对一致）：

| 字段 | 类型 | 实测语义 |
|---|---|--- Language
|---|---|---|
| `code` | String | 音色唯一 ID，**必须等于 acoustic 目录下模型文件名去后缀**，如 `molinglong` ↔ `molinglong.voc.dat`；同一 zip 内不可重复 |
| `name` | String | 显示名称，如"魔玲珑"，可含风格标签："开朗姐姐 女 \| 青年 \| 温柔" |
| `avatar` | String/null | avatar/ 下图片文件名；null=无头像；**多个音色可复用同一张图**（豆包 107 音色仅用 2 张图） |
| `desc` | String | 分组/来源描述，如"夕云""新･魔""王者荣耀""明星语音" |
| `gender` | int | 性别：0=女，1=男（教程"0是男"为笔误，实测以数据为准） |
| `locale` | String | 语言，如 `zh-CN`；BDeT7S 无此字段说明可省略 |
| `param` | String/null | **引擎内部参数**，多形态：<br>· null/''：单引擎包（豆包、BDeT7S），模型直接从 `{engine}/{code}.voc.dat` 加载<br>· `90013`：90013 目录模型<br>· `90013,com.baidu.BaiduMap`：百度地图提取的包<br>· `6082724,com.baidu.searchbox.tts.plugin,tac_dengyaping,44`：百度APP TAC 模型（带 sub/tac 前缀与编号）<br>· LarkTTS 中 '1'/'0'：区分自家 `.trf` 与讯飞 `.irf` 后端 |
| `sampleRate` | int | 采样率：BDeTTS=24000，LarkTTS=16000 |
| `speed` | float | 默认语速（0.5~2.0+，BDeT7S 全员 1.4，小燕 2.5） |
| `volume` | float | 默认音量（BDeT7S 全员 1.3，金莎 0.9） |
| `pitch` | float | 默认音调（可省略，BDeT7S 未写） |
| `type` | int | 0=离线（教程语义） |
| `extendUI`/`note` | String/null | 预留扩展字段，实测全部为 null/'' |

### 1.4 模型文件格式实测发现

- **BDeTTS `.voc.dat`（18,746,403 字节）**：自定义二进制格式，头部结构：
  ```
  [0..14]   时间戳 "20231109034632"          ← 制作日期
  [16..33]  音色ID "4-1699472013674"          ← 百度语音包原始 ID
  [0x22]    0x03 0x02 0x02                   ← 格式标记
  [0x25..0x44] 32位hex 哈希                  ← 模型指纹（防篡改/校验）
  [0x55..0x6A] "4-1699472013674102"          ← 二级 ID
  ```
  同包 123 个 voc.dat **同尺寸但内容不同**（MD5 各异，差异字节约 22%），说明是同一架构、不同音色权重的声学模型。BDeT7S 与豆包的女声模型同为 18.7MB（同一架构）。
- **豆包男声用 19.9MB 模型**：49 个男声全部为 19,862,427 字节 —— 声学模型尺寸与性别架构相关。
- **明星包 TAC 结构**：6082724 目录下每音色两个文件 `sub_<code>.voc.dat`（2.2MB 声学）+ `tac_<code>.ext.dat`（8.3MB 扩展），param 需要带全 4 段参数。
- **LarkTTS `.trf`**：自定义 "TRF" 魔数格式（头 `TRF\x02ttsspeaker`/`ttscommon`），每音色 4~18MB；主模型 `larktrf.trf`（6.8MB）+ `libspeaker_xiaowu.so`（4.1MB ARM 共享库）为引擎共享。
- **text.dat / licence.dat 全引擎共享一份**，不需要每音色复制。

### 1.5 网络教程与实测数据的交叉验证结论

| 验证点 | 教程说法 | 实测结果 | 结论 |
|---|---|---|---|
| 目录结构 | `bdetts/90013/acoustic/xx.voc.dat` + avatar + config.yaml | 完全一致 | ✅ |
| config.yaml 字段语义 | code/name/avatar/desc/gender/param/speed/volume 等 | 完全一致（性别 0/1 教程有笔误，以实测为准） | ✅ |
| param 引擎参数 | `90013,com.baidu.BaiduMap` / `6082724,com.baidu.searchbox.tts.plugin,` | 完全一致，且实测发现第 4 段编号（如 `,44`）必填 | ✅+ |
| 导入要求 | "第一层必须包含合法的 config.yaml"，不要解压直接导入 | 4 包均满足 | ✅ |
| engines.yaml 可选 | "可以没有，默认包含所有引擎" | 4 包均带，LarkTTS 带 `type: inner` | ✅ |
| 手动导入路径 | `/storage/emulated/0/Android/data/org.nobody.multitts/files/voice/` | 与官方软件站说明一致 | ✅ |
| 模型来源 | 百度地图 baiduvoicedata/4-开头文件夹、百度APP personal_voices | voc.dat 头部 "4-1699472013674" 前缀证实来源 | ✅ |
| gender 语义 | 教程称"0是男" | 实测 0=女（魔玲珑等女声 gender:0） | ⚠️ 教程笔误 |
| 数量一致性 | — | BDeT7S 标称 123 女声，config 实登记 121（moxiaoqiao1/mmaya 两模型未注册） | ⚠️ 包本身缺陷 |

---

## 二、制作原理总结（逆向结论）

一个 MultiTTS 离线语音包 = **「引擎声明 + 发音人清单 + 静态资源」的纯文件目录结构**，无任何编译或加密环节：

1. **选引擎**：确定目标引擎（bdetts/larktts），从源头 APP 提取或复用已有模型文件（`xxx.voc.dat`/`.trf`）。
2. **配发音人**：编辑 `config.yaml`，为每个音色写一条 Speaker 记录（code 对应模型文件名、name/avatar/desc/gender/speed 等元数据与试听默认参数）。
3. **放资源**：按 `<engine>/<app-id>/acoustic/` 放模型、`<engine>/avatar/` 放头像。
4. **打包**：目录整体打成 zip（config.yaml 必须在第一层），即得到可导入的语音包。

**核心结论：语音包制作是"纯配置工程"，不涉及模型训练**——模型本身从百度地图/百度APP/讯飞等源头提取，制作者只做"提取→改名→配置→打包"四步。音色定义完全由 config.yaml 雱管理，音色音质由模型文件决定（不可改），可调节项仅 speed/volume/pitch 默认值和头像/名称等展示层。

---

## 三、可行性评估

### 3.1 评估结论：✅ 通过 —— 开发 Tauri + Vue3 可视化工作台完全可行，且非常有价值

### 3.2 依据

1. **格式全开放**：config.yaml 是明文 YAML，engines.yaml 结构简单，avatar 是普通图片，zip 是标准压缩——Tauri 后端可 100% 读写，无技术黑盒。
2. **制作流程短**：核心链路只有"选引擎→注册音色→放模型→打包"四步，天然适合向导式 UI。
3. **数据规律清晰可校验**：
   - code ↔ 模型文件名强对应；
   - 同包模型尺寸分组规律（性别架构分组）；
   - 实测发现的真实缺陷（BDeT7S 2 个模型未注册）证明**自动校验有实际价值**。
4. **交叉验证充分**：网络教程（点明圈/天坦/MT管理器论坛）与 4 个真实包 361 个音色的实测数据高度一致，无认知盲区。
5. **用户痛点真实**：手工编辑 YAML 极易出错（缩进/字段名/编码），GB 级文件手工搬运繁琐，小白根本无从下手——工作台可把这些全部屏蔽。

### 3.3 风险与注意事项

| 风险 | 等级 | 说明与对策 |
|---|---|---|
| 声学模型不可训练 | 中 | 工作台定位为"打包/管理工具"，不做声音克隆；文案需明确"模型来自用户自备" |
| TAC 双文件结构复杂 | 低 | 明星包结构（sub+tac 双文件+4段param）已逆向清楚，可做成高级模式模板 |
| 声音版权与合规 | 中 | 明星/艺人音色涉及人格权，工作台应内置免责声明与本地处理承诺（不上传） |
| SnakeYAML 标签解析 | 低 | 前端/后端需正确生成 `!!org.nobody.multitts.tts.speaker.Speaker` 标签，已在实测中确认格式细节 |
| 2GB+ 大包性能 | 低 | Rust 后端流式处理 zip（chunked read/write），避免内存溢出；实测 5.7GB 数据可全程流式操作 |
| BDeT7S 类"漏注册"缺陷 | 低 | 已发现真实案例，校验器需覆盖"模型文件↔config 双向对账" |

### 3.4 关键实现约束（从实测数据得出）

- zip 打包时 config.yaml 必须位于根层（不能嵌套文件夹）；
- Speaker 对象必须带 Java 类标签 `!!org.nobody.multitts.tts.speaker.Speaker`；
- `null` 与 `''` 两种空值写法均合法（豆包用 null，BDeT7S 用 ''）；
- 头像可复用（多个音色指向同一 PNG），可不设（null）；
- 同一 zip 可包含多个引擎目录与多个 app-id 数据目录（明星包 = 90013+6082724 双目录）；
- engines.yaml 可省略（MultiTTS 内置引擎表），但建议保留以明确声明。

---

*本评估结论基于 4 个真实语音包的逐文件实测（含二进制头部逆向、MD5 哈希对比、CRC 校验）与 3 个独立来源的网络教程交叉验证。*
