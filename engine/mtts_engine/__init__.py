"""MultiTTS-Studio 离线音色引擎（Python 侧）。

把「一段参考音频 / 某个 TTS 引擎的音色」变成 sherpa-onnx 可加载的 VITS 模型目录，
交给 Rust 侧 `packager` 组装成 MultiTTS 可导入的离线语音包。
"""
__version__ = "1.0.0"
