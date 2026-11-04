# analysis/ 说明（本地分析工作区，不入库）

此目录是**五轮验证的原始工作现场**，全部内容不入库（见根 `.gitignore`）。
入库内容已收敛：设计文档 → `docs/`；yaml 金标准样本 → `fixtures/`。

## 本地保留但不入库的关键证据（如何重新获取）

| 证据 | 重新获取方式 |
|---|---|
| MultiTTS.1.8.1.Release.apk（SHA256: 61233278...7c12ca） | `github.com/samitooooo/MultiTTS/releases`（tag: Hello） |
| 反编译源码 jadx_out/ | jadx 1.5.3 对上述 APK 反编译（--no-res） |
| libspeexdsp.so（code2id native） | 从 APK `lib/arm64-v8a/` 提取 |
| vits-icefall-zh-aishell3 官方模型 | `github.com/k2-fsa/sherpa-onnx/releases`（tag: tts-models） |
| 4 个原始语音包 zip | 用户本地 D:\Videos\未分类\（版权内容，不分发） |

## 逆向结论速查（详见 docs/逆向实证报告）

- sherpa-onnx 引擎 = 工厂 case 21（i6/f.java → t4.d）
- VITS 模型分支 = t4/b.java else 兜底（扫描 model.onnx/tokens.txt/lexicon.txt/fst）
- Speaker.param = JSON（modelDir/noiseScale/noiseScaleW/lengthScale/threadNumber/provider/speakerId）
- code2id 未匹配返回 64；引擎代号字符串在 native oxorany 加密 map（待 PoC-0）
