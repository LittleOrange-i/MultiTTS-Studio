"""MeloTTS 官方模型定义（vendored，源 myshell-ai/MeloTTS main 分支）。

为什么整包 vendor 而不是移植改写：checkpoint 的键位/形状/前向由这套代码
决定，任何「等价改写」都要靠对拍兜底；原样 vendor 则权重加载天然匹配，
推理对拍只需要验证「权重+超参装配正确」一件事。
训练/导出的差异点（BERT 旁路、tones 输入形态）在 mtts_engine.melo_finetune
与导出器里处理，本目录保持官方原样，便于 diff 上游更新。
"""
