"""音色来源适配器：参考音频 / GPT-SoVITS / IndexTTS / BreezeTTS。

三者统一契约：给一批文本，产出一批**该音色的 wav**。离线包流水线只认这批 wav，
因此「三大模型制作离线包」与「参考音频制作离线包」走的是同一条已验证的链路。

每个适配器都必须实现 `check()`，如实报告可用性与缺什么 —— 不做"点了没反应"的假按钮。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable

import numpy as np

from .audio_io import decode, save_wav
from .util import log, run

ProgressFn = Callable[[int, int, str], None]

# 音素覆盖较均衡的中文语料（数字、多音字、常见声韵母、长句短句混合）
# 语料设计原则（实测调优）：
# 1. **短句优先**：自回归 mel 步数与文本长度强相关，把句子控制在 8–14 字
#    能把单句压到数秒（GPU）/ 1-2 分钟（CPU），也降低采样跑飞的概率；
# 2. **音素覆盖优先于语义**：微调主要学说话人的频谱与音区，不需要长句；
# 3. 保留少量长句让模型见过连贯语调。
CORPUS_TEXTS = [
    "今天天气很好，我们一起去公园散步吧。", "百川东到海，何时复西归。",
    "少壮不努力，老大徒伤悲。", "科学技术是第一生产力。",
    "请你把窗户打开，让新鲜空气进来。", "这家餐厅的招牌菜是红烧肉。",
    "明天上午九点，我们在会议室集合。", "他喜欢听古典音乐，也喜欢看纪录片。",
    "春天的花开得很早，公园里到处都是人。", "学习一门新语言需要耐心和坚持。",
    "请把这份文件打印三份，下午交给我。", "天气预报说今天下午可能会下雨。",
    "这本书讲的是人工智能的发展历史。", "从北京到上海的高铁大约需要四个半小时。",
    "她说话的声音很轻，但每个人都听得很清楚。", "我们先吃饭，然后再讨论下一步的计划。",
    "记得带上身份证、充电器和换洗的衣服。", "山上的空气很清新，远处的云层慢慢散开。",
    "这个软件支持中文、英文、日文和韩文。", "如果遇到问题，请随时给我打电话。",
    "孩子们在操场上跑步，笑声传得很远。", "咖啡已经凉了，要不要我再帮你热一下。",
    "二零二六年十一月六号，星期五。", "一共有三百二十七个人参加了这次活动。",
    "银行门口排着长长的队伍，大家都很安静。", "音乐响起来的时候，所有人都站了起来。",
    "实验数据表明，新的方法比原来快了两倍。", "他重新检查了一遍代码，终于找到了错误。",
    "请不要在图书馆里大声说话，谢谢配合。", "这条街走到尽头，右转就能看到邮局。",
    # —— 扩充语料（2026-11-08）—————————————————————————————————————
    # 历史实验（.workbuddy 2026-11-06）：高音女声（365.9Hz）音区达标需要
    # ≥100 句 + 30~50 epochs；30 句只够"初步成形"。扩充原则与上面一致，
    # 另加重：数字/日期读法、常见多音字成对出现、疑问与感叹语调、
    # 前后鼻音与平翘舌覆盖。前 30 句保持不动（极速档取前 30，行为不变）。
    # 数字 / 日期 / 时间 / 量词（底模 lexicon 只认汉字，一律写成汉字读法）
    "星期三下午两点四十，我们在三号楼门口碰头。", "一共六百五十八元三角，请拿好您的小票。",
    "他今年二十六岁，已经工作四年了。", "会议改到五月十二号上午十点，请准时参加。",
    "这次考试他得了九十八分，全班第三名。", "房间在八楼八零六，电梯就在左手边。",
    "车子限速一百二十公里，请不要超速。", "今天是二零二六年八月十五，中秋节。",
    "快递大概三天能到，最迟星期五之前。", "他穿四十二码的鞋，个子一米七八。",
    "机票钱一共三千二百块，比火车贵一点。", "二月只有二十八天，闰年才有二十九天。",
    # 多音字成对出现（还/种/长/地/行）
    "我还以为你今天不来了呢。", "借的书看完要按时归还。",
    "他沿着人行道走，去银行取了钱。", "这种花春天开得最早。",
    "爷爷在院子里种了两棵葡萄。", "长长的火车穿过隧道。",
    "孩子长高了，鞋子又小了。", "地铁站离这里不算太远。",
    "她仔细地核对了每一页报表。",
    # 四声对比与陈述语调
    "他今天心情很好，一路哼着歌。", "别着急，慢慢说，我听着呢。",
    "这件衣服的布料摸起来很舒服。", "雨过天晴，远山显得格外清晰。",
    "请各位旅客注意，火车即将到站。", "夏天到了，西瓜又甜又便宜。",
    "他用尽全力，终于爬上了山顶。", "这个问题我们下次再讨论。",
    # 疑问与感叹语调（微调只见过陈述句会导致问句语调平淡）
    "你吃晚饭了没有？", "这也太好吃了，是怎么做的？",
    "真的吗？我怎么一点都不知道。", "明天要不要一起去爬山？",
    "哇，今天的晚霞真漂亮啊！", "快看，那边出现彩虹了！",
    "你怎么又迟到啦？", "难道就这样放弃了吗？",
    # 日常叙述：前后鼻音、平翘舌、长短句混合（最后几句偏长，练连贯语调）
    "春天的公园里到处都是放风筝的人。", "商场十点开门，我们可以早点过去。",
    "他把钥匙忘在了办公室的抽屉里。", "医生建议他每天散步半小时。",
    "这个牌子的酸奶味道不错，价格也合理。", "停车场满了，我们把车停在路边吧。",
    "她戴着眼镜，看起来很有学问。", "锅里的汤快煮开了，小心别烫着手。",
    "网络中断了，视频会议只能改期。", "他一边喝茶，一边看报纸。",
    "这款手机拍照很清楚，电池也耐用。", "弟弟的作业写完了，正在看电视。",
    "出门记得带伞，傍晚可能有雷阵雨。", "图书馆里很安静，大家都在看书。",
    "火车站人很多，我们提前出发吧。", "这个季节的螃蟹最肥，价格也便宜。",
    "他修好了那台旧收音机。", "邻居家的小猫总爱趴在窗台上晒太阳。",
    "地图显示前方正在修路，需要绕行。", "老师表扬了他这学期的进步。",
    "他的普通话说得很标准。",
    "超市的塑料袋要收费，自带环保袋吧。", "她把房间收拾得干干净净。",
    "这首歌的旋律一直在我脑子里转。", "山脚下有一条清澈的小溪。",
    "他订了两张周末的电影票。", "空调温度别开太低，容易感冒。",
    "公交车每隔十分钟发一班。", "这个结论还需要更多证据支持。", "时间过得真快，转眼又是一年。",
    "从家里到公司坐地铁要四十分钟，中间换乘一次。",
    "他把行李放到房间，就急着出去看风景了。",
    "明天上午九点在会议室开项目评审会，请大家别迟到。",
]

# 一次性批量合成脚本：模型只加载一次，避免逐句启动（IndexTTS 冷启动 >30s）
INDEX_BATCH_SCRIPT = r'''# -*- coding: utf-8 -*-
"""由 mtts_engine.sources 生成：批量把同一音色的文本合成成语料 wav。"""
import argparse, hashlib, importlib.util, json, os, shutil, subprocess, sys, traceback
from pathlib import Path


def load_denoise_module(engine_dir, src_dir=None):
    """按文件路径加载 engine/mtts_engine/denoise.py（不 import 整个包）。"""
    candidates = []
    if engine_dir:
        candidates.append(Path(engine_dir) / "mtts_engine" / "denoise.py")
    env_dir = os.environ.get("MTTS_ENGINE_DIR")
    if env_dir:
        candidates.append(Path(env_dir) / "mtts_engine" / "denoise.py")
    if src_dir:
        candidates.append(Path(src_dir) / "mtts_denoise.py")
    candidates.append(Path(__file__).resolve().parent / "mtts_engine" / "denoise.py")
    candidates.append(Path(__file__).resolve().parent / "mtts_denoise.py")
    candidates.append(Path(__file__).resolve().parent / "denoise.py")
    for p in candidates:
        try:
            if p.is_file():
                spec = importlib.util.spec_from_file_location("mtts_denoise", str(p))
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
        except Exception as e:  # noqa: BLE001
            print("[mt] denoise module unavailable at %s: %s" % (p, e))
    return None


def load_timbre_module(engine_dir, src_dir=None):
    """按文件路径加载 engine/mtts_engine/timbre.py（音色对齐模块）。"""
    candidates = []
    if engine_dir:
        candidates.append(Path(engine_dir) / "mtts_engine" / "timbre.py")
    env_dir = os.environ.get("MTTS_ENGINE_DIR")
    if env_dir:
        candidates.append(Path(env_dir) / "mtts_engine" / "timbre.py")
    if src_dir:
        candidates.append(Path(src_dir) / "mtts_timbre.py")
    candidates.append(Path(__file__).resolve().parent / "mtts_engine" / "timbre.py")
    candidates.append(Path(__file__).resolve().parent / "mtts_timbre.py")
    for p in candidates:
        try:
            if p.is_file():
                spec = importlib.util.spec_from_file_location("mtts_timbre", str(p))
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
        except Exception as e:  # noqa: BLE001
            print("[mt] timbre module unavailable at %s: %s" % (p, e))
    return None


# IndexTTS-2.5 构造模型时加载的辅助模型（相对 <model-dir>/hf_cache）。
# 与应用 Rust 侧 download.rs 的 INDEX_AUX_REPOS 是同一份清单：应用下载权重时会一并下好，
# 试听入口也会在合成前补齐；这里只做最后一道确认 —— 官方 infer_v2_5.py 发现文件缺失时
# 会在**本进程里**静默联网下载（约 4.7GB，构建日志里没有任何说明），
# 2026-12-05 用户在试听路径上实测即「卡住」。宁可在这里给出可操作的提示。
# ⚠️ 以下 check_aux_models / find_ffmpeg / ensure_readable_ref 与试听入口脚本
# （src/src-tauri/src/runtime.rs 的 INDEX_ENTRY_SCRIPT）是同一段实现的两份拷贝，
# 两边脚本都刻意自包含（不 import mtts_engine 包）；改其中一份必须同步另一份。
AUX_MODEL_FILES = (
    "w2v-bert-2.0/config.json",
    "w2v-bert-2.0/model.safetensors",
    "w2v-bert-2.0/preprocessor_config.json",
    "campplus_cn_common.bin",
    "bigvgan/config.json",
    "bigvgan/bigvgan_generator.pt",
)


def check_aux_models(model_dir):
    """确认辅助模型齐备；缺失时打印清单并抛错，绝不触发联网下载。"""
    cache = Path(model_dir) / "hf_cache"
    missing = []
    for rel in AUX_MODEL_FILES:
        p = cache / rel
        try:
            ok = p.is_file() and p.stat().st_size > 0
        except OSError:
            ok = False
        if not ok:
            missing.append(rel)
    if missing:
        print("[mt] 辅助模型不完整，缺少：" + "、".join(missing), flush=True)
        print("[mt] 请在向导里对 IndexTTS 点一次「合成试听」（应用会自动补齐后再合成），"
              "或在设置页重新下载 IndexTTS-2.5 权重，然后重新构建", flush=True)
        raise RuntimeError(f"辅助模型不完整（缺 {len(missing)} 个文件），详见上方日志")


# libsndfile（soundfile）读不了的格式要靠 ffmpeg 解码。候选顺序与 util.py::find_ffmpeg 一致：
# 显式环境变量 → PATH → 常见分发目录（Windows 上这些桌面软件会随包分发 ffmpeg）。
FFMPEG_TIMEOUT_S = 1800  # 单次解码上限：异常文件不能把构建永久挂住


def find_ffmpeg():
    """定位 ffmpeg；找不到返回 None（由调用方给出人话提示，不在这里抛错）。"""
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    explicit = os.environ.get("MTTS_FFMPEG", "").strip()
    if explicit and Path(explicit).is_file():
        return explicit
    hit = shutil.which("ffmpeg")
    if hit:
        return hit
    candidates = [
        # B 站客户端按用户目录展开，不写死用户名
        os.path.join(os.environ.get("APPDATA") or "", "bilibili", "ffmpeg", exe),
        "C:/Users/LY/Desktop/LosslessCut-win-x64/resources/" + exe,
        "C:/Users/LY/Desktop/Topaz Video AI/App/Topaz Video AI/" + exe,
    ]
    # ffprobe 同目录：LosslessCut 这类分发把 ffmpeg / ffprobe 放在一起
    for probe in (os.environ.get("MTTS_FFPROBE", "").strip(), shutil.which("ffprobe") or ""):
        if probe:
            candidates.append(str(Path(probe).with_name(exe)))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def _remove_quietly(path):
    """删临时文件；不存在或被占用都忽略。"""
    try:
        os.remove(path)
    except OSError:
        pass


def ensure_readable_ref(path, cache_dir):
    """参考音频准入第 0 步：确认 libsndfile 能读；读不了就用 ffmpeg 解成 WAV。

    以 soundfile 能否打开为准（而不是看扩展名）：下游降噪、音色门与 IndexTTS 的
    librosa.load 全部经由 libsndfile —— 这里能读 = 下游都能读。
    wav / mp3 / flac / ogg 原样返回（零改动）；m4a / aac / wma / mp4 / mkv 等
    解成 WAV 后返回缓存路径。返回 (路径, 说明文字或 None)。

    解码**只解码，不做任何有损处理**：不加 -ar / -ac（保持原生采样率与声道），
    输出 32-bit 线性 PCM（整数格式，播放器兼容性与 16-bit WAV 相同）：
    - m4a 里若本就是无损编码（ALAC 16/24-bit、PCM），解出来与源**逐样本一致**；
    - 有损编码（AAC / MP3 等）的解码器输出是 32-bit float（24 位尾数），写成 32-bit
      整数只保留到第 31 位（误差 ≤ 2^-31，约 -186 dBFS），低于 float 自身的分辨率。
    注意 m4a 常见的 AAC 本身是有损编码：解码不会让它「变无损」，但也不会再引入新损失。
    """
    import soundfile as sf
    src = Path(path)
    reason = ""
    try:
        with sf.SoundFile(str(src)) as f:
            if f.frames > 0:
                return str(src), None  # libsndfile 直接可读：原样使用
        reason = "文件里没有音频帧"
    except Exception as e:  # noqa: BLE001 - 任何打开失败都走解码
        # libsndfile 的报错带完整路径与换行，压成一句再进日志
        reason = " ".join(str(e).split())
    print(f"[mt] reference: libsndfile 无法直接读取 {src.name}（{reason}），改用 ffmpeg 解码",
          flush=True)

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            f"参考音频 {src.name} 的格式需要 ffmpeg 解码（libsndfile 不支持该格式），"
            "但找不到 ffmpeg。请安装 ffmpeg 到 PATH，或用环境变量 MTTS_FFMPEG "
            "指向 ffmpeg.exe；也可以先把该文件另存为 wav 再构建。")

    # 按源文件内容哈希缓存：同一个文件再次构建不重复解码，源文件被替换后自动重解
    digest = hashlib.sha256()
    with open(src, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    out = Path(cache_dir) / f"{src.stem[:40]}.{digest.hexdigest()[:16]}.wav"
    if out.is_file() and out.stat().st_size > 44:
        info = sf.info(str(out))
        return str(out), (f"命中解码缓存：{info.samplerate} Hz / {info.channels} 声道 / "
                          f"{info.subtype} / {info.duration:.2f} 秒")
    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f"{out.stem}.{os.getpid()}.tmp.wav")
    # 只解码、不重采样、不混单声道；-map 0:a:0 取第一条音轨（视频文件同样适用）。
    # pcm_s32le：整数 PCM 里精度最高的常见格式，有损/无损编码的解码结果都原样保留
    cmd = [ffmpeg, "-v", "error", "-nostdin", "-y", "-i", str(src),
           "-map", "0:a:0", "-vn", "-sn", "-dn",
           "-c:a", "pcm_s32le", "-f", "wav", str(tmp)]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, timeout=FFMPEG_TIMEOUT_S,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        _remove_quietly(tmp)
        raise RuntimeError(f"ffmpeg 解码 {src.name} 超时（{FFMPEG_TIMEOUT_S} 秒），已中止")
    if proc.returncode != 0 or not tmp.is_file() or tmp.stat().st_size <= 44:
        _remove_quietly(tmp)
        err = " ".join(proc.stderr.decode("utf-8", "replace").split())
        raise RuntimeError(
            f"ffmpeg 解码 {src.name} 失败（退出码 {proc.returncode}）：{err[-300:]}")
    info = sf.info(str(tmp))
    if info.frames <= 0:
        _remove_quietly(tmp)
        raise RuntimeError(f"{src.name} 里没有可用的音频轨（解不出任何音频帧）")
    os.replace(tmp, out)
    note = (f"已解码为 {info.subtype} WAV：{info.samplerate} Hz / {info.channels} 声道 / "
            f"{info.duration:.2f} 秒（原生采样率与声道，未重采样）")
    return str(out), note


def _mel_cap(text):
    """按句长收紧 GPT 生成上限（mel token）。

    IndexTTS-2.5 输出 ≈25 mel token/s（实测默认上限 1500 ≈ 59.9s 音频），
    中文语速 ≈4 字/秒 → 期望 ≈6.25 token/字；取 3 倍余量 + 200 底座，封顶 1500。
    采样跑飞的句子最多烧到 ~20s 音频，而不是把 60s 上限烧满。
    """
    n = max(1, len((text or "").strip()))
    return min(1500, max(300, n * 20 + 200))


def _dur_limit(text):
    """产物时长哨兵：期望秒数（4 字/秒 + 1s 首尾余量）× 2.5，下限 10s。

    超限即判为生成失控（复读 / 长静音），拦在语料阶段，避免垃圾音频
    烧掉一小时之后才被下游 ASR 门（默认 CER>0.15）兜住。
    """
    n = max(1, len((text or "").strip()))
    return max(10.0, (n / 4.0 + 1.0) * 2.5)


def _dur_floor(text):
    """截断下限：期望秒数 × 0.4，≥0.8s（2026-11-22 新增）。

    旧时长哨兵只拦"过长"（失控），不拦"过短"——lll 实测 24 字句仅合成出
    1.3s（应为 ≥6s），内容残缺的截断句漏进语料目录。内容残缺比缺一句
    伤害更大（音素-音频错位），必须与上限对称拦截。
    """
    n = max(1, len((text or "").strip()))
    return max(0.8, (n / 4.0 + 1.0) * 0.4)


def _wav_seconds(path):
    import contextlib, wave
    with contextlib.closing(wave.open(str(path))) as w:
        return w.getnframes() / float(w.getframerate() or 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--ref", required=True)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--src-dir", default=None)
    ap.add_argument("--engine-dir", default=None)
    ap.add_argument("--denoise", default="auto", choices=("auto", "on", "off"))
    ap.add_argument("--beams", type=int, default=0,
                    help=">0 强制 num_beams（父进程看门狗重启用）；0=按机器能力自动")
    a = ap.parse_args()
    # 行缓冲（2026-11-26）：[mt]/>> 诊断行与 JSON 事件**同序实时**到达父进程。
    # 旧版 stdout 块缓冲：[mt] 日志攒到下个 flush=True 才一起吐，构建日志里
    # 「先见句失败、后见音色门开启」这种时序错乱就是这么来的，排障时误导。
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:  # noqa: BLE001 —— 环境不支持时退回块缓冲，不影响功能
        pass
    if a.src_dir:
        sys.path.insert(0, a.src_dir)
    spec = json.load(open(a.spec, encoding="utf-8"))

    # 降噪默认开启（MTTS_DENOISE=0 可关）：克隆前净化参考音频，
    # 否则背景声会进入 wav2vec2-BERT / CAMPPlus 条件，污染整批语料。
    # 谱门按素材自适应：只有带连成片的稳态底噪时才启用，干净素材不谱门 ——
    # 强谱门会把齿音 / 气声当噪声削掉，整批语料都会偏离本人的音色（2026-12-05）。
    dn = None if a.denoise == "off" else load_denoise_module(a.engine_dir, a.src_dir)
    denoise_on = dn is not None and a.denoise != "off" and (
        a.denoise == "on" or dn.enabled()
    )
    print("[mt] denoise=%s module=%s" % ("on" if denoise_on else "off",
                                         "ok" if dn else "missing"))

    # ── 参考音频准入第 0 步：格式可读性 ──
    # m4a / aac / wma / mp4 等先解成 WAV，之后的降噪 / 音色门 / IndexTTS 拿到的都是
    # libsndfile 可读的路径（此前 m4a 参考会让整批句子全部合成失败且报空错误）。
    # 解码失败**先记下不抛**：断点续跑扫描可能发现所有句子都已完成（此时参考音频
    # 根本用不上，必须照常秒退）；确有句子要合成时再在装载模型前抛出明确原因。
    ref_src, ref_note, ref_decode_error = a.ref, None, None
    try:
        ref_src, ref_note = ensure_readable_ref(
            a.ref, Path(spec["out_wavs"][0]).parent / ".ref_wav")
    except Exception as e:  # noqa: BLE001 - 见上：延后到确认需要合成时再抛
        ref_decode_error = e
        print(f"[mt] reference: 参考音频解码失败：{e}", flush=True)
    if ref_note:
        print("[mt] reference: %s -> %s" % (Path(a.ref).name, ref_src))
        print("[mt] reference: %s" % ref_note)

    ref = ref_src
    clean_ref = None
    emo_alpha = 1.0
    # 解码失败时不拿原始文件去降噪（必然失败，只会多一行误导性的报错）：
    # 这种情况下要么全部句子已完成而直接秒退，要么上面记下的原因马上会被抛出
    if denoise_on and ref_decode_error is None:
        try:
            clean_ref = str(Path(spec["out_wavs"][0]).parent / ".ref_clean.wav")
            info = dn.denoise_wav(ref_src, clean_ref, stage="reference")
            ref = clean_ref
            emo_alpha = float(info.get("reference", {}).get("emo_alpha", 1.0))
            # gate=off 表示素材干净、没做谱门（不是降噪失效）
            print("[mt] denoise reference noise_floor %.1f -> %.1f dBFS (gate=%s)" % (
                info["before"]["noise_floor_dbfs"], info["after"]["noise_floor_dbfs"],
                info.get("reference", {}).get("gate", {}).get("mode", "fixed")))
        except Exception as e:  # noqa: BLE001
            print("[mt] denoise reference failed (using raw audio): %s" % e)
            # 退回的「原始音频」是 libsndfile 可读的那一份（m4a 已在上一步解码）
            ref = ref_src
            clean_ref = None
            emo_alpha = 0.5

    tm = None if os.environ.get("MTTS_TIMBRE_MATCH", "1").strip().lower() in (
        "0", "false", "off", "no", "disabled") else load_timbre_module(a.engine_dir, a.src_dir)
    timbre_on = tm is not None and tm.enabled()
    print("[mt] timbre=%s module=%s" % ("on" if timbre_on else "off",
                                         "ok" if tm else "missing"))

    # 逐句音色门（2026-11-22 新增）：以净化参考为锚的 CMN 倒谱余弦，拦
    # "内容对但音色漂"的句子（ASR 门拦不住）。门限 MTTS_CORPUS_TIMBRE_GATE
    #（默认 0.975，0 = 关闭）。编码器轻量（无模型下载，约 1~2s），放在
    # 断点续跑扫描**之前**——复用校验也要用它给旧产物把质量关。
    # engine_dir 缺失或依赖不可用时降级跳过（与降噪/音色对齐同一策略）。
    timbre_enc = None
    timbre_ref = None
    timbre_gate = 0.0
    try:
        _tg = float(os.environ.get("MTTS_CORPUS_TIMBRE_GATE", "0.975"))
    except ValueError:
        _tg = 0.975
    if _tg > 0 and a.engine_dir:
        try:
            import numpy as np  # noqa: F401 —— _timbre_cos 闭包内也要用
            import soundfile as sf
            if a.engine_dir not in sys.path:
                sys.path.insert(0, a.engine_dir)
            from mtts_engine.speaker import SpeakerEncoder as _SE
            timbre_enc = _SE(prefer=os.environ.get("MTTS_SPEAKER_PREFER", "auto"))
            _rx, _rsr = sf.read(ref, dtype="float64", always_2d=True)
            timbre_ref = timbre_enc.embed(_rx.mean(axis=1), _rsr, model_sr=8000)
            timbre_gate = _tg
            if timbre_enc.kind != "cepstral":
                # 全带宽声纹（campplus）的余弦分布与倒谱完全不同：同人跨录音
                # 带 ≥0.64、异人 ≤0.18，克隆输出落在同人带（典型 0.5~0.8）。
                # 2026-12-12 e2e 实测修正：首版「参考切 3s 块自测 mu−3σ」的
                # 参照错了 —— 同一段录音切半两两余弦天然 ≥0.9（说话人+信道+
                # 内容风格全同），拿它当门限会把 0.740 的合格克隆句全杀
                # （60 句语料大面积误弃）。门限改回固定带：默认 0.45（拦异人
                # 级漂移、不误杀同人克隆），MTTS_TIMBRE_GATE_CAMPPLUS 可覆盖。
                try:
                    timbre_gate = float(os.environ.get(
                        "MTTS_TIMBRE_GATE_CAMPPLUS", "0.45"))
                except ValueError:
                    timbre_gate = 0.45
                print("[mt] 音色门（%s）：门限 %.3f（同人跨录音带 ≥0.64 / "
                      "异人 ≤0.18；克隆输出落在同人带）"
                      % (timbre_enc.kind, timbre_gate))
            print("[mt] 音色门开启：门限 %.3f（锚 = 净化参考，编码器 = %s）"
                  % (timbre_gate, timbre_enc.kind))
        except Exception as e:  # noqa: BLE001
            print("[mt] 音色门不可用，跳过逐句音色校验：" + str(e)[:120])

    def _timbre_cos(path):
        """产物对净化参考的倒谱余弦；测量失败抛异常（调用方跳过本句判定）。"""
        import soundfile as _sf2
        _wx, _wsr = _sf2.read(str(path), dtype="float64", always_2d=True)
        _emb = timbre_enc.embed(_wx.mean(axis=1), _wsr, model_sr=8000)
        _den = float(np.linalg.norm(_emb) * np.linalg.norm(timbre_ref) + 1e-9)
        return float(np.dot(_emb, timbre_ref) / _den)

    def _validate_existing(path, text):
        """断点复用前的**当前门**校验（时长上下限 + 音色门，可用时）。

        旧版本脚本产出的文件可能带着旧门的漏网缺陷（截断/音色漂移）——
        复用 ≠ 免检。合格返回 None，不合格返回原因串。
        """
        try:
            dur = _wav_seconds(path)
        except Exception:
            return "无法读取时长"
        bad = []
        if dur > _dur_limit(text):
            bad.append("时长 %.1fs 超上限" % dur)
        if dur < _dur_floor(text):
            bad.append("时长 %.1fs 低于截断下限 %.1fs" % (dur, _dur_floor(text)))
        if timbre_enc is not None:
            try:
                cos = _timbre_cos(path)
                if cos < timbre_gate:
                    bad.append("音色余弦 %.3f < 门限 %.3f" % (cos, timbre_gate))
            except Exception:
                pass  # 测量失败不阻塞复用（保守）
        return "；".join(bad) if bad else None

    out_dir = Path(spec["out_wavs"][0]).parent
    os.makedirs(out_dir, exist_ok=True)
    # 断点续跑标记：以「语料文本 + 参考音频内容」哈希为键——语料或参考音频变了，
    # 旧产物一律不复用；同规格重跑（含看门狗重启/用户取消后重试）已完成且非空
    # 的句子直接跳过。父进程按 JSON 事件记账，跳过句也会发事件，计数不受影响。
    # 扫描放在模型加载**之前**：全部完成的重跑直接秒退，不白等 45-70s 冷启动。
    # ⚠️ resumable 必须在 touch **之前**判定：touch 放前面的话，新规格第一次
    # 运行也会自造标记，把上一规格留下的同名 wav 错误复用（哈希守门失效，
    # 2026-11-21 复查时抓到的回归）。
    # ⚠️ 复用 ≠ 免检：每个现有产物先过**当前门**（含 2026-11-22 新增的截断
    # 下限与音色门），不合格 → 隔离进 rejected/ 并重造——旧版本脚本留下的
    # 坏文件（lll 的 1.3s 截断句）不能因为"文件存在"就一直混在语料里。
    import hashlib
    ref_hash = hashlib.sha256(Path(a.ref).read_bytes()).hexdigest()[:16]
    spec_key = hashlib.sha256(json.dumps(
        {"texts": spec["texts"], "ref": ref_hash}, ensure_ascii=False,
        sort_keys=True).encode("utf-8")).hexdigest()[:16]
    marker = out_dir / f".corpus_{spec_key}.resumed"
    resumable = marker.exists()
    pending = []
    quarantined = 0
    for i, (text, out) in enumerate(zip(spec["texts"], spec["out_wavs"])):
        if resumable and Path(out).is_file() and Path(out).stat().st_size > 44:
            bad = _validate_existing(out, text)
            if bad:
                try:
                    rej_dir = out_dir / "rejected"
                    rej_dir.mkdir(parents=True, exist_ok=True)
                    os.replace(out, rej_dir / Path(out).name)
                    quarantined += 1
                    print("[mt] 复用校验不合格（%s）：%s 已隔离，将重造" % (
                        bad, Path(out).name), flush=True)
                    pending.append(i)
                    continue
                except OSError:
                    pass  # 隔离失败 → 保守复用
            print(json.dumps({"i": i, "ok": True, "skipped": True},
                             ensure_ascii=False), flush=True)
        else:
            pending.append(i)
    if quarantined:
        print("[mt] 复用校验共隔离 %d 个旧产物（corpus/rejected/ 下可查）" % quarantined,
              flush=True)
    marker.touch(exist_ok=True)
    if not pending:
        print("[mt] all sentences already done (resume scan), exiting without model load")
        if clean_ref:
            try:
                os.remove(clean_ref)
            except OSError:
                pass
        return

    # ── 确有句子要合成：参考音频必须可读、辅助模型必须齐备 ──
    # 两项都在装载模型之前拦下并给出明确原因，不让 IndexTTS 静默联网下载。
    if ref_decode_error is not None:
        raise ref_decode_error
    check_aux_models(a.model_dir)

    # 不指定 device，交给 IndexTTS2 按机器实际能力自动选择（CUDA / XPU / MPS / CPU）；
    # 硬编码 device="cuda" 会在 CPU 版 torch 的环境里一构造就崩。
    # use_bf16=True 只在 GPU 分支生效，构造器在 CPU 分支会强制回退 fp32。
    from indextts.infer_v2_5 import IndexTTS2
    cfg = os.path.join(a.model_dir, "config.yaml")
    tts = IndexTTS2(cfg_path=cfg, model_dir=a.model_dir, use_bf16=True)

    # 设备/显存如实上报（2026-11-21 排障补的观测点）：用户分不清"没在用 GPU"
    # 和"显存溢写导致 30-60 倍减速"，日志里必须能直接看到设备与剩余显存。
    # 按构造器**实际选中**的后端上报（cuda/mps/xpu/cpu），不写死 CUDA ——
    # Apple Silicon（MPS）/ Intel XPU / 纯 CPU 机器上也能给出正确的观测信息。
    try:
        _dev = str(getattr(tts, "device", "") or "?")
        import torch as _torch
        if _dev.startswith("cuda"):
            _idx = int(_dev.split(":")[-1]) if ":" in _dev else 0
            free_b, total_b = _torch.cuda.mem_get_info(_idx)
            print("[mt] GPU=%s（%s）| 已用 %.1fGB / 总 %.1fGB（空闲 %.1fGB）" % (
                _torch.cuda.get_device_name(_idx), _dev,
                (total_b - free_b) / 2**30, total_b / 2**30, free_b / 2**30))
            if free_b / 2**30 < 1.5:
                print("[mt] 警告：空闲显存不足 1.5GB，长句可能触发驱动内存溢写"
                      "（Sysmem Fallback，速度骤降 30-60 倍）；建议关闭其它占显存的程序。")
        elif _dev == "mps":
            print("[mt] 设备=%s（Apple Silicon MPS 统一内存，无独立显存上限观测）" % _dev)
        elif _dev == "xpu":
            print("[mt] 设备=%s（Intel XPU）" % _dev)
        else:
            print("[mt] 设备=cpu（未检测到可用 GPU 后端，每句约 1-3 分钟）。")
    except Exception:  # noqa: BLE001
        pass

    # 束搜索档位：父进程看门狗重启时用 --beams 1 强制降束；平时按机器能力自动——
    # 低显存卡（IndexTTS2 自判 <10GB）上束 3 的 KV cache 会顶爆显存，触发驱动
    # Sysmem Fallback（实测 2026-11-16：8GB 卡一局构建从第 31 句起劣化 3 倍，
    # 2026-11-21 第 13 句劣化 30-60 倍）。宁可束 1 保全程流畅；语料另有 ASR 门
    # （语料 ASR 门，默认 CER>0.15，MTTS_CORPUS_CER_GATE 可调）兜底。
    # MTTS_CORPUS_NUM_BEAMS 仍可覆盖（试听链路仍用 1 快速出声）。
    if a.beams > 0:
        num_beams = a.beams
    else:
        env_beams = os.environ.get("MTTS_CORPUS_NUM_BEAMS", "").strip()
        if env_beams.isdigit() and int(env_beams) >= 1:
            num_beams = int(env_beams)
        else:
            num_beams = 1 if getattr(tts, "low_vram", False) else 3
    print("[mt] num_beams=%d low_vram=%s" % (num_beams,
                                             bool(getattr(tts, "low_vram", False))))

    # （音色门编码器/参照锚已在断点续跑扫描前初始化完成 —— 2026-11-26 审计
    # 删除了此处与前面完全重复的第二次初始化块：重复块除了多付一次编码器
    # 加载与参照重读外无任何行为差异，还给日志输出顺序添乱。）

    for i in pending:
        text = spec["texts"][i]
        out = spec["out_wavs"][i]
        # **原子写**：先写 .part，成功后 os.replace 改名 —— 进程被杀/断电不会把
        # 半截 wav 留在正式名字下（残缺语料曾一路溜进微调数据集才报错）
        # 临时名保留 .wav 扩展名：torchaudio 按扩展名识别格式，".part" 会报 Unsupported format
        tmp = out + ".part.wav"
        ok = False
        err = ""
        try:
            for attempt in range(2):
                # 失控重试降到束 1：采样跑飞是随机事件，束 1（近贪心 +
                # repetition_penalty=10）复跑飞概率低得多，显存也只有束 3 的 1/3
                beams_try = 1 if attempt else num_beams
                try:
                    tts.infer(spk_audio_prompt=ref, text=text, lang="zh",
                              output_path=tmp, verbose=False,
                              # 显式隔离情感参考：官方在 emo_audio_prompt=None 时会强制
                              # 回退到 spk_audio_prompt 且 emo_alpha=1.0，带噪参考里的
                              # 笑声/背景声会被情感通道全强度放大（同试听链路口径）。
                              emo_audio_prompt=ref, emo_alpha=emo_alpha,
                              use_random=False,
                              # 束搜索：语料是**训练数据**，漏字/串词会直接污染音素-
                              # 音频对齐（_corpus_asr_gate 拦 CER 超标的坏条目——默认线 0.15，
                              # 漏 1-2 个字的条目全放行进微调集）。档位推导见上方注释。
                              num_beams=beams_try, do_sample=True,
                              max_text_tokens_per_segment=400,
                              # **生成上限按句长收紧**（2026-11-21 卡死修复）：默认
                              # 1500 token ≈ 60s 音频，16 字短句采样跑飞会烧满上限，
                              # 8GB 卡上顶爆显存触发驱动 Sysmem Fallback（界面表现
                              # 为"卡死"，实测一句烧掉 62 分钟）。
                              max_mel_tokens=_mel_cap(text))
                except Exception as e:  # noqa: BLE001
                    err = str(e)
                    break
                # **时长哨兵**（2026-11-22 补下限）：上限 = 期望×2.5（≥10s，跑飞
                # 检测）；下限 = 期望×0.4（≥0.8s，截断检测）——lll 实测 24 字句
                # 仅合成出 1.3s，旧哨兵只拦长不拦短，内容残缺的截断句漏进语料。
                # **音色门**（2026-11-22 新增）：零样本克隆逐句有方差，个别句
                # 音色漂移（lll 实测 60 句中 8 句余弦 <0.97、最差 0.906 ≈ 底模
                # 随机水平）。ASR 门只拦"内容不对"，拦不住"内容对但音色漂"。
                # 用项目自带的 CMN 倒谱声纹（轻量、无模型下载），以净化参考为
                # 锚逐句算余弦；低于门限 → 束 1 重试一次 → 仍低则弃句。
                dur = _wav_seconds(tmp)
                lim = _dur_limit(text)
                floor = _dur_floor(text)
                cos = None
                if timbre_enc is not None:
                    try:
                        cos = _timbre_cos(tmp)
                    except Exception as e:  # noqa: BLE001
                        print("[mt] 音色相似度测量失败（本句跳过音色判定）："
                              + str(e)[:120])
                bad = []
                if dur > lim:
                    bad.append("时长 %.1fs 超上限 %.1fs（疑似采样失控）" % (dur, lim))
                if dur < floor:
                    bad.append("时长 %.1fs 低于截断下限 %.1fs" % (dur, floor))
                if cos is not None and cos < timbre_gate:
                    bad.append("音色余弦 %.3f < 门限 %.3f" % (cos, timbre_gate))
                if not bad:
                    ok = True
                    break
                err = "；".join(bad)
                print("[mt] 第 %d 句质检未过（%d 字 -> %.1fs / 余弦 %s），%s" % (
                    i + 1, len(text), dur,
                    ("%.3f" % cos) if cos is not None else "未测",
                    "改用 num_beams=1 重试" if attempt == 0 else "放弃本句"))
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            if ok:
                # 训练语料后处理（P1-5 规格）：只做去直流/低频轰鸣、修削波、
                # 轻度谱门；保留句首句尾静音与自然换气。`post_clean_wav`
                # 只服务试听链路，不再作用于训练语料（会重拉段间电平）。
                if denoise_on:
                    try:
                        dn.denoise_wav(tmp, None, stage="output", preserve_prosody=True)
                    except Exception as e:  # noqa: BLE001
                        print("[mt] denoise output failed (raw wav kept): %s" % e)
                # 音色对齐：以净化后的参考音频为目标做零相位限幅 EQ，
                # 让整批语料的厚度/明亮度/共振特征与参考一致（不改变基频与时长）。
                if timbre_on:
                    try:
                        _tinfo = tm.match_file(tmp, ref)
                        # P1 验收：语料 LTAS 100–8000 与参考差 >2 dB 时如实提示
                        # （EQ 已尽力；仍超标说明素材/参考谱形差太大）。
                        _lt = _tinfo.get("ltas_100_8000_after_db")
                        if _lt is not None and _lt > 2.0:
                            print("[mt] 语料 LTAS 100–8000 距参考 %.2f dB（>2.0）" % _lt)
                    except Exception as e:  # noqa: BLE001
                        print("[mt] timbre EQ failed (raw wav kept): %s" % e)
                os.replace(tmp, out)
                print(json.dumps({"i": i, "ok": True}, ensure_ascii=False), flush=True)
            else:
                try:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                except OSError:
                    pass
                print(json.dumps({"i": i, "ok": False, "error": err},
                                 ensure_ascii=False), flush=True)
        except Exception as e:  # noqa: BLE001
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            print(json.dumps({"i": i, "ok": False, "error": str(e)},
                             ensure_ascii=False), flush=True)
        finally:
            # 每句回收缓存显存：束搜索的 KV/激活碎片不清理会在 8GB 卡上累积，
            # 触发驱动内存溢写（实测 2026-11-16 构建第 31 句起速度劣化 3 倍）
            try:
                import torch as _torch2
                if _torch2.cuda.is_available():
                    _torch2.cuda.empty_cache()
            except Exception:  # noqa: BLE001
                pass
    if clean_ref:
        try:
            os.remove(clean_ref)
        except OSError:
            pass

if __name__ == "__main__":
    main()
'''


# dots.tts 批量语料脚本：与 INDEX_BATCH_SCRIPT 同一套契约（断点续跑 + 质检门 +
# 原子写 + JSON 事件），差异只在模型装载与生成调用：dots.tts 走
# DotsTtsRuntime.from_pretrained + generate()，权重自包含（无辅助模型预检）。
# ⚠️ 与 runtime.rs 的 DOTS_ENTRY_SCRIPT 是同一段实现的两份拷贝；改其中一份
# 必须同步另一份（两边脚本都刻意自包含，不 import mtts_engine 包）。
DOTS_BATCH_SCRIPT = r'''# -*- coding: utf-8 -*-
"""由 mtts_engine.sources 生成：批量把同一音色的文本合成 dots.tts 语料 wav。"""
import argparse, hashlib, importlib.util, json, os, shutil, subprocess, sys, traceback
from pathlib import Path


def load_denoise_module(engine_dir, src_dir=None):
    """按文件路径加载 engine/mtts_engine/denoise.py（不 import 整个包）。"""
    candidates = []
    if engine_dir:
        candidates.append(Path(engine_dir) / "mtts_engine" / "denoise.py")
    env_dir = os.environ.get("MTTS_ENGINE_DIR")
    if env_dir:
        candidates.append(Path(env_dir) / "mtts_engine" / "denoise.py")
    if src_dir:
        candidates.append(Path(src_dir) / "mtts_denoise.py")
    candidates.append(Path(__file__).resolve().parent / "mtts_engine" / "denoise.py")
    candidates.append(Path(__file__).resolve().parent / "mtts_denoise.py")
    candidates.append(Path(__file__).resolve().parent / "denoise.py")
    for p in candidates:
        try:
            if p.is_file():
                spec = importlib.util.spec_from_file_location("mtts_denoise", str(p))
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
        except Exception as e:  # noqa: BLE001
            print("[mt] denoise module unavailable at %s: %s" % (p, e))
    return None


def load_timbre_module(engine_dir, src_dir=None):
    """按文件路径加载 engine/mtts_engine/timbre.py（音色对齐模块）。"""
    candidates = []
    if engine_dir:
        candidates.append(Path(engine_dir) / "mtts_engine" / "timbre.py")
    env_dir = os.environ.get("MTTS_ENGINE_DIR")
    if env_dir:
        candidates.append(Path(env_dir) / "mtts_engine" / "timbre.py")
    if src_dir:
        candidates.append(Path(src_dir) / "mtts_timbre.py")
    candidates.append(Path(__file__).resolve().parent / "mtts_engine" / "timbre.py")
    candidates.append(Path(__file__).resolve().parent / "mtts_timbre.py")
    candidates.append(Path(__file__).resolve().parent / "timbre.py")
    for p in candidates:
        try:
            if p.is_file():
                spec = importlib.util.spec_from_file_location("mtts_timbre", str(p))
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
        except Exception as e:  # noqa: BLE001
            print("[mt] timbre module unavailable at %s: %s" % (p, e))
    return None


# libsndfile（soundfile）读不了的格式要靠 ffmpeg 解码。候选顺序与 util.py::find_ffmpeg 一致
FFMPEG_TIMEOUT_S = 1800


def find_ffmpeg():
    """定位 ffmpeg；找不到返回 None。"""
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    explicit = os.environ.get("MTTS_FFMPEG", "").strip()
    if explicit and Path(explicit).is_file():
        return explicit
    hit = shutil.which("ffmpeg")
    if hit:
        return hit
    candidates = [
        os.path.join(os.environ.get("APPDATA") or "", "bilibili", "ffmpeg", exe),
        "C:/Users/LY/Desktop/LosslessCut-win-x64/resources/" + exe,
        "C:/Users/LY/Desktop/Topaz Video AI/App/Topaz Video AI/" + exe,
    ]
    for probe in (os.environ.get("MTTS_FFPROBE", "").strip(), shutil.which("ffprobe") or ""):
        if probe:
            candidates.append(str(Path(probe).with_name(exe)))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def _remove_quietly(path):
    try:
        os.remove(path)
    except OSError:
        pass


def ensure_readable_ref(path, cache_dir):
    """参考音频准入第 0 步：确认 libsndfile 能读；读不了就用 ffmpeg 解成 WAV。

    与 INDEX_BATCH_SCRIPT 同口径（只解码、不重采样，输出 32-bit 线性 PCM WAV）。
    """
    import soundfile as sf
    src = Path(path)
    reason = ""
    try:
        with sf.SoundFile(str(src)) as f:
            if f.frames > 0:
                return str(src), None
        reason = "文件里没有音频帧"
    except Exception as e:  # noqa: BLE001
        reason = " ".join(str(e).split())
    print(f"[mt] reference: libsndfile 无法直接读取 {src.name}（{reason}），改用 ffmpeg 解码",
          flush=True)
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            f"参考音频 {src.name} 的格式需要 ffmpeg 解码（libsndfile 不支持该格式），"
            "但找不到 ffmpeg。请安装 ffmpeg 到 PATH，或用环境变量 MTTS_FFMPEG "
            "指向 ffmpeg.exe；也可以先把该文件另存为 wav 再构建。")
    digest = hashlib.sha256()
    with open(src, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    out = Path(cache_dir) / f"{src.stem[:40]}.{digest.hexdigest()[:16]}.wav"
    if out.is_file() and out.stat().st_size > 44:
        info = sf.info(str(out))
        return str(out), (f"命中解码缓存：{info.samplerate} Hz / {info.channels} 声道 / "
                          f"{info.subtype} / {info.duration:.2f} 秒")
    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f"{out.stem}.{os.getpid()}.tmp.wav")
    cmd = [ffmpeg, "-v", "error", "-nostdin", "-y", "-i", str(src),
           "-map", "0:a:0", "-vn", "-sn", "-dn",
           "-c:a", "pcm_s32le", "-f", "wav", str(tmp)]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, timeout=FFMPEG_TIMEOUT_S,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        _remove_quietly(tmp)
        raise RuntimeError(f"ffmpeg 解码 {src.name} 超时（{FFMPEG_TIMEOUT_S} 秒），已中止")
    if proc.returncode != 0 or not tmp.is_file() or tmp.stat().st_size <= 44:
        _remove_quietly(tmp)
        err = " ".join(proc.stderr.decode("utf-8", "replace").split())
        raise RuntimeError(
            f"ffmpeg 解码 {src.name} 失败（退出码 {proc.returncode}）：{err[-300:]}")
    info = sf.info(str(tmp))
    if info.frames <= 0:
        _remove_quietly(tmp)
        raise RuntimeError(f"{src.name} 里没有可用的音频轨（解不出任何音频帧）")
    os.replace(tmp, out)
    note = (f"已解码为 {info.subtype} WAV：{info.samplerate} Hz / {info.channels} 声道 / "
            f"{info.duration:.2f} 秒（原生采样率与声道，未重采样）")
    return str(out), note


def _dur_limit(text):
    """产物时长哨兵上限：期望秒数（4 字/秒 + 1s 余量）× 2.5，下限 10s。"""
    n = max(1, len((text or "").strip()))
    return max(10.0, (n / 4.0 + 1.0) * 2.5)


def _dur_floor(text):
    """截断下限：期望秒数 × 0.4，≥0.8s（内容残缺的截断句必须拦下）。"""
    n = max(1, len((text or "").strip()))
    return max(0.8, (n / 4.0 + 1.0) * 0.4)


def _wav_seconds(path):
    import contextlib, wave
    with contextlib.closing(wave.open(str(path))) as w:
        return w.getnframes() / float(w.getframerate() or 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--ref", required=True)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--src-dir", default=None)
    ap.add_argument("--engine-dir", default=None)
    ap.add_argument("--denoise", default="auto", choices=("auto", "on", "off"))
    ap.add_argument("--steps", type=int, default=None, help="SOAR 采样步数（默认 10）")
    ap.add_argument("--guidance", type=float, default=None, help="CFG 引导强度（默认 1.2）")
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:  # noqa: BLE001
        pass
    if a.src_dir:
        sys.path.insert(0, a.src_dir)
    spec = json.load(open(a.spec, encoding="utf-8"))

    # 降噪默认开启：克隆前净化参考音频，否则背景声会进 speaker_encoder 污染整批语料
    dn = None if a.denoise == "off" else load_denoise_module(a.engine_dir, a.src_dir)
    denoise_on = dn is not None and a.denoise != "off" and (
        a.denoise == "on" or dn.enabled())
    print("[mt] denoise=%s module=%s" % ("on" if denoise_on else "off",
                                         "ok" if dn else "missing"))

    # ── 参考音频准入第 0 步：格式可读性（解码失败延后抛出，见下）──
    ref_src, ref_note, ref_decode_error = a.ref, None, None
    try:
        ref_src, ref_note = ensure_readable_ref(
            a.ref, Path(spec["out_wavs"][0]).parent / ".ref_wav")
    except Exception as e:  # noqa: BLE001
        ref_decode_error = e
        print(f"[mt] reference: 参考音频解码失败：{e}", flush=True)
    if ref_note:
        print("[mt] reference: %s -> %s" % (Path(a.ref).name, ref_src))
        print("[mt] reference: %s" % ref_note)

    ref = ref_src
    clean_ref = None
    if denoise_on and ref_decode_error is None:
        try:
            clean_ref = str(Path(spec["out_wavs"][0]).parent / ".ref_clean.wav")
            info = dn.denoise_wav(ref_src, clean_ref, stage="reference")
            ref = clean_ref
            print("[mt] denoise reference noise_floor %.1f -> %.1f dBFS (gate=%s)" % (
                info["before"]["noise_floor_dbfs"], info["after"]["noise_floor_dbfs"],
                info.get("reference", {}).get("gate", {}).get("mode", "fixed")))
        except Exception as e:  # noqa: BLE001
            print("[mt] denoise reference failed (using raw audio): %s" % e)
            ref = ref_src
            clean_ref = None

    tm = None if os.environ.get("MTTS_TIMBRE_MATCH", "1").strip().lower() in (
        "0", "false", "off", "no", "disabled") else load_timbre_module(a.engine_dir, a.src_dir)
    timbre_on = tm is not None and tm.enabled()
    print("[mt] timbre=%s module=%s" % ("on" if timbre_on else "off",
                                        "ok" if tm else "missing"))

    # 逐句音色门：以净化参考为锚的 CMN 倒谱余弦，拦"内容对但音色漂"的句子
    timbre_enc = None
    timbre_ref = None
    timbre_gate = 0.0
    try:
        _tg = float(os.environ.get("MTTS_CORPUS_TIMBRE_GATE", "0.975"))
    except ValueError:
        _tg = 0.975
    if _tg > 0 and a.engine_dir:
        try:
            import numpy as np  # noqa: F401
            import soundfile as sf
            if a.engine_dir not in sys.path:
                sys.path.insert(0, a.engine_dir)
            from mtts_engine.speaker import SpeakerEncoder as _SE
            timbre_enc = _SE(prefer=os.environ.get("MTTS_SPEAKER_PREFER", "auto"))
            _rx, _rsr = sf.read(ref, dtype="float64", always_2d=True)
            timbre_ref = timbre_enc.embed(_rx.mean(axis=1), _rsr, model_sr=8000)
            timbre_gate = _tg
            if timbre_enc.kind != "cepstral":
                # 全带宽声纹门限（与 IndexTTS 脚本同口径，2026-12-12 e2e 修正）：
                # 固定 0.45——同人跨录音带 ≥0.64、异人 ≤0.18，克隆输出落在
                # 同人带；同源切半自测的 mu−3σ 会算出 ≥0.9（参照错误，已废弃，
                # 实测把 0.740 的合格克隆句全杀）。MTTS_TIMBRE_GATE_CAMPPLUS 覆盖。
                try:
                    timbre_gate = float(os.environ.get(
                        "MTTS_TIMBRE_GATE_CAMPPLUS", "0.45"))
                except ValueError:
                    timbre_gate = 0.45
                print("[mt] 音色门（%s）：门限 %.3f（同人跨录音带 ≥0.64 / "
                      "异人 ≤0.18；克隆输出落在同人带）"
                      % (timbre_enc.kind, timbre_gate))
            print("[mt] 音色门开启：门限 %.3f（锚 = 净化参考，编码器 = %s）"
                  % (timbre_gate, timbre_enc.kind))
        except Exception as e:  # noqa: BLE001
            print("[mt] 音色门不可用，跳过逐句音色校验：" + str(e)[:120])

    def _timbre_cos(path):
        import soundfile as _sf2
        _wx, _wsr = _sf2.read(str(path), dtype="float64", always_2d=True)
        _emb = timbre_enc.embed(_wx.mean(axis=1), _wsr, model_sr=8000)
        _den = float(np.linalg.norm(_emb) * np.linalg.norm(timbre_ref) + 1e-9)
        return float(np.dot(_emb, timbre_ref) / _den)

    def _validate_existing(path, text):
        """断点复用前的当前门校验（时长上下限 + 音色门）。"""
        try:
            dur = _wav_seconds(path)
        except Exception:
            return "无法读取时长"
        bad = []
        if dur > _dur_limit(text):
            bad.append("时长 %.1fs 超上限" % dur)
        if dur < _dur_floor(text):
            bad.append("时长 %.1fs 低于截断下限 %.1fs" % (dur, _dur_floor(text)))
        if timbre_enc is not None:
            try:
                cos = _timbre_cos(path)
                if cos < timbre_gate:
                    bad.append("音色余弦 %.3f < 门限 %.3f" % (cos, timbre_gate))
            except Exception:
                pass
        return "；".join(bad) if bad else None

    out_dir = Path(spec["out_wavs"][0]).parent
    os.makedirs(out_dir, exist_ok=True)
    # 断点续跑标记：以「语料文本 + 参考音频内容」哈希为键
    import hashlib
    ref_hash = hashlib.sha256(Path(a.ref).read_bytes()).hexdigest()[:16]
    spec_key = hashlib.sha256(json.dumps(
        {"texts": spec["texts"], "ref": ref_hash}, ensure_ascii=False,
        sort_keys=True).encode("utf-8")).hexdigest()[:16]
    marker = out_dir / f".corpus_{spec_key}.resumed"
    resumable = marker.exists()
    pending = []
    quarantined = 0
    for i, (text, out) in enumerate(zip(spec["texts"], spec["out_wavs"])):
        if resumable and Path(out).is_file() and Path(out).stat().st_size > 44:
            bad = _validate_existing(out, text)
            if bad:
                try:
                    rej_dir = out_dir / "rejected"
                    rej_dir.mkdir(parents=True, exist_ok=True)
                    os.replace(out, rej_dir / Path(out).name)
                    quarantined += 1
                    print("[mt] 复用校验不合格（%s）：%s 已隔离，将重造" % (
                        bad, Path(out).name), flush=True)
                    pending.append(i)
                    continue
                except OSError:
                    pass
            print(json.dumps({"i": i, "ok": True, "skipped": True},
                             ensure_ascii=False), flush=True)
        else:
            pending.append(i)
    if quarantined:
        print("[mt] 复用校验共隔离 %d 个旧产物（corpus/rejected/ 下可查）" % quarantined,
              flush=True)
    marker.touch(exist_ok=True)
    if not pending:
        print("[mt] all sentences already done (resume scan), exiting without model load")
        if clean_ref:
            _remove_quietly(clean_ref)
        return

    # ── 确有句子要合成：参考音频必须可读（装载模型之前拦下）──
    if ref_decode_error is not None:
        raise ref_decode_error

    import torch
    from dots_tts.runtime import DotsTtsRuntime

    use_cuda = torch.cuda.is_available()
    precision = "bfloat16" if use_cuda else "float32"
    runtime = DotsTtsRuntime.from_pretrained(
        a.model_dir, precision=precision, optimize=False)

    try:
        if use_cuda:
            _free_b, _total_b = torch.cuda.mem_get_info(0)
            print("[mt] GPU=%s | 已用 %.1fGB / 总 %.1fGB（空闲 %.1fGB）" % (
                torch.cuda.get_device_name(0),
                (_total_b - _free_b) / 2**30, _total_b / 2**30, _free_b / 2**30))
            if _free_b / 2**30 < 1.5:
                print("[mt] 警告：空闲显存不足 1.5GB，长句可能触发驱动内存溢写"
                      "（Sysmem Fallback，速度骤降）；建议关闭其它占显存的程序。")
        else:
            print("[mt] 设备=cpu（未检测到可用 GPU，每句约 1-3 分钟）。")
    except Exception:  # noqa: BLE001
        pass

    num_steps = a.steps if a.steps else 10
    guidance_scale = a.guidance if a.guidance is not None else 1.2
    print("[mt] dots.tts precision=%s steps=%d guidance=%.2f sample_rate=%d" % (
        precision, num_steps, guidance_scale, runtime.sample_rate))

    for i in pending:
        text = spec["texts"][i]
        out = spec["out_wavs"][i]
        # 原子写：先写 .part，成功后 os.replace 改名（进程被杀不留半截语料）
        tmp = out + ".part.wav"
        ok = False
        err = ""
        try:
            try:
                result = runtime.generate(
                    text=text, prompt_audio_path=ref,
                    language="zh", num_steps=num_steps,
                    guidance_scale=guidance_scale)
                import soundfile as sf
                sf.write(tmp, result["audio"].float().cpu().numpy().squeeze(),
                         runtime.sample_rate)
            except Exception as e:  # noqa: BLE001
                err = str(e)
            # 时长哨兵（上限=跑飞检测，下限=截断检测）+ 音色门
            if not err:
                dur = _wav_seconds(tmp)
                lim = _dur_limit(text)
                floor = _dur_floor(text)
                cos = None
                if timbre_enc is not None:
                    try:
                        cos = _timbre_cos(tmp)
                    except Exception as e:  # noqa: BLE001
                        print("[mt] 音色相似度测量失败（本句跳过音色判定）：" + str(e)[:120])
                bad = []
                if dur > lim:
                    bad.append("时长 %.1fs 超上限 %.1fs（疑似采样失控）" % (dur, lim))
                if dur < floor:
                    bad.append("时长 %.1fs 低于截断下限 %.1fs" % (dur, floor))
                if cos is not None and cos < timbre_gate:
                    bad.append("音色余弦 %.3f < 门限 %.3f" % (cos, timbre_gate))
                if bad:
                    err = "；".join(bad)
                    print("[mt] 第 %d 句质检未过（%d 字 -> %.1fs / 余弦 %s），放弃本句" % (
                        i + 1, len(text), dur,
                        ("%.3f" % cos) if cos is not None else "未测"))
                    _remove_quietly(tmp)
            if not err:
                # 训练语料后处理（P1-5 规格）：只做轻量谱门，保留首尾静音；
                # `post_clean_wav` 只在试听链路用，不作用于训练语料。
                if denoise_on:
                    try:
                        dn.denoise_wav(tmp, None, stage="output", preserve_prosody=True)
                    except Exception as e:  # noqa: BLE001
                        print("[mt] denoise output failed (raw wav kept): %s" % e)
                if timbre_on:
                    try:
                        _tinfo = tm.match_file(tmp, ref)
                        # P1 验收：语料 LTAS 100–8000 与参考差 >2 dB 时如实提示
                        # （EQ 已尽力；仍超标说明素材/参考谱形差太大）。
                        _lt = _tinfo.get("ltas_100_8000_after_db")
                        if _lt is not None and _lt > 2.0:
                            print("[mt] 语料 LTAS 100–8000 距参考 %.2f dB（>2.0）" % _lt)
                    except Exception as e:  # noqa: BLE001
                        print("[mt] timbre EQ failed (raw wav kept): %s" % e)
                os.replace(tmp, out)
                ok = True
                print(json.dumps({"i": i, "ok": True}, ensure_ascii=False), flush=True)
            else:
                _remove_quietly(tmp)
                print(json.dumps({"i": i, "ok": False, "error": err},
                                 ensure_ascii=False), flush=True)
        except Exception as e:  # noqa: BLE001
            _remove_quietly(tmp)
            print(json.dumps({"i": i, "ok": False, "error": str(e)},
                             ensure_ascii=False), flush=True)
        finally:
            # 每句回收缓存显存：激活碎片不清理会在 8GB 卡上累积触发溢写
            try:
                import torch as _torch2
                _torch2.cuda.empty_cache()
            except Exception:  # noqa: BLE001
                pass
    if clean_ref:
        _remove_quietly(clean_ref)


if __name__ == "__main__":
    main()
'''


class CorpusSource:
    kind = "base"
    label = "基础来源"

    def __init__(self, cfg: dict):
        self.cfg = cfg or {}
        # 本机 NVIDIA 显存（GB）—— Rust 探测后随规格下发；None = 无 N 卡/未知。
        # 放在基类：HTTP 型适配器（GSV/Breeze）的 check() 都要按它做分档建议
        self.vram_gb = cfg.get("gpu_vram_gb")

    def check(self) -> dict:
        return {"available": True, "reason": "", "details": {}}

    def generate(self, texts: list[str], ref_audio: str | Path, out_dir: str | Path,
                 progress: ProgressFn) -> list[str]:
        raise NotImplementedError

    def generate_pairs(self, texts: list[str], ref_audio: str | Path, out_dir: str | Path,
                       progress: ProgressFn) -> list[tuple[str, str]]:
        """返回 [(wav_path, 对应文本)]。微调需要文本做音素化。

        默认实现：调用 generate，文本按顺序对齐；参考音频切片没有文本，
        此时返回 ("", ) —— 调用方应据此判断能否微调。
        """
        paths = self.generate(texts, ref_audio, out_dir, progress)
        pairs: list[tuple[str, str]] = []
        if self.kind == "reference":
            # 真人录音切片：没有转写，除非另做 ASR
            pairs = [(p, "") for p in paths]
        else:
            # TTS 生成：我给的文本就是它的内容，按顺序对齐
            for i, p in enumerate(paths):
                pairs.append((p, texts[i] if i < len(texts) else ""))
        return pairs


def cleaned_reference_wav(ref_audio: str | Path, out_path: str | Path) -> str:
    """生成参考音频的**全时间线**净化副本，供真声切片 / 声纹锚点使用。

    P1-B（2026-11-21）：此前真声切片直接切**原始**参考音频，而三大模型克隆
    路径早有净化 —— 整条流水线里唯一进训练（且 ×3 加权）的真声反而是唯一
    没净化的音频，噪声会被当作音色学进模型。现在切片前统一净化。

    ⚠️ 必须显式 `ref_select=False`：`stage="reference"` 默认会滑动窗口裁出
    3~8 秒最干净的单段（给克隆用）—— 真声切片需要**完整时间线**做 VAD，
    裁段会把可切素材从几十秒缩到一段。降噪模块缺失 / 被 MTTS_DENOISE 关闭 /
    单次失败时返回原始路径（降级不阻断，与克隆路径策略一致）。
    """
    ref = Path(ref_audio)
    try:
        from . import denoise as dn
    except Exception:  # noqa: BLE001
        return str(ref)
    if not dn.enabled():
        return str(ref)
    dst = Path(out_path)
    _tmp_in: Path | None = None
    try:
        readable: str | Path = ref
        # denoise 模块只用 soundfile；m4a/aac/wma 等 libsndfile 不认。
        # 先用引擎统一的 ffmpeg 解码成 44100Hz 单声道 WAV（Phase 1：与
        # melo 底模同采样率，保留 11–22 kHz），再走净化；否则会整段退回
        # 原始音频、噪声直接进训练集（2026-12-12 端到端实测踩到）。
        try:
            import soundfile as _sf
            with _sf.SoundFile(str(ref)) as _f:
                if _f.frames <= 0:
                    raise RuntimeError("文件里没有音频帧")
        except Exception as _e:  # noqa: BLE001 —— 读不了就走 ffmpeg
            dst.parent.mkdir(parents=True, exist_ok=True)
            _tmp_in = dst.parent / f".{dst.stem}.denoise_in.wav"
            # Phase 1：解码到 44.1 kHz（与 melo 底模同采样率），不再降到 22.05k。
            save_wav(_tmp_in, decode(ref, 44100), 44100)
            readable = _tmp_in
            log("info", "参考音频格式 libsndfile 不支持（"
                        + " ".join(str(_e).split()) + "），已用 ffmpeg 转为 "
                        "44100Hz WAV 再净化")
        info = dn.denoise_wav(readable, dst, stage="reference", ref_select=False,
                              preserve_prosody=True)
        # 素材干净时谱门自适应关闭（只做高通/谱门，保留换气与停顿），文案如实说明
        _gate = info.get("reference", info).get("gate", {})
        log("info", "参考音频已%s（真声切片/声纹锚点共用）：噪声底 "
                    f"{info['before']['noise_floor_dbfs']} → "
                    f"{info['after']['noise_floor_dbfs']} dBFS → {dst.name}"
                    % ("整理、未谱门" if _gate.get("mode") == "off" else "净化"))
        return str(dst)
    except Exception as e:  # noqa: BLE001
        log("warn", f"参考音频净化失败（退回原始音频，噪声可能进训练集）：{e}")
        return str(ref)
    finally:
        if _tmp_in is not None:
            try:
                _tmp_in.unlink()
            except OSError:
                pass


def _log_slice_quality(report: dict, n_slices: int, *,
                       clips: list | None = None, sr: int = 44100) -> None:
    """切片质检提示：素材不可用时升为 warn —— 此前是 info 级，用户几乎
    不会注意，而垃圾素材会一路跑完整个构建并产出"与目标无关"的音色。

    P1 验收（2026-12-12）：额外报告真声切片 **11–16 kHz 能量占比**。
    44.1k 链路只有在源素材本身有 11k 以上内容时才有高频可学；22.05k
    源（或电话录音）上采样到 44.1k 后该段恒为 0，产物只能靠 vocoder 猜，
    听感即「沙沙/发闷」。这里如实告警，避免用户以为升采样就获得了高频。
    """
    msg = f"参考音频切出 {n_slices} 段有效人声；质检：{report['hint']}"
    if report.get("usable"):
        log("info", msg)
    else:
        log("warn", msg + "（素材可用性不达标，音色结果可能不可信）")
    if not clips:
        return
    try:
        x = np.concatenate([np.asarray(c, dtype=np.float64).reshape(-1)
                            for c in clips])
        if x.size < sr // 2:
            return
        x = x * np.hanning(x.size)
        p = np.abs(np.fft.rfft(x)) ** 2
        f = np.fft.rfftfreq(x.size, 1.0 / sr)
        total = float(p.sum()) + 1e-18
        hf = float(p[(f >= 11000.0) & (f < 16000.0)].sum()) / total
        if hf < 0.001:
            log("warn", f"真声切片 11–16 kHz 能量仅 {hf:.4%}：参考音频上限可能 "
                        "≤22.05 kHz（或为电话/低码率录音），44.1 kHz 链路没有高频"
                        "可学，产物高频只能由 vocoder 外推（沙沙/发闷的根因之一）")
        else:
            log("info", f"真声切片 11–16 kHz 能量 {hf:.2%}（44.1 kHz 高频可用）")
    except Exception as e:  # noqa: BLE001 —— 诊断失败不阻断构建
        log("warn", f"真声切片高频诊断失败（不影响构建）：{e}")


class ReferenceSource(CorpusSource):
    """直接用参考音频的 VAD 片段作为目标音色样本（无需任何 TTS 引擎）。"""

    kind = "reference"
    label = "参考音频"

    def check(self) -> dict:
        return {"available": True, "reason": "", "details": {"note": "使用上传音频中检测到的有效人声片段"}}

    def generate(self, texts, ref_audio, out_dir, progress_fn):
        from .audio_io import slice_reference
        root = Path(out_dir)
        # 先净化再切片：切片会进训练集 / 目标声纹 / F0 锚点，必须与克隆
        # 路径同一净化口径（P1-B）
        ref_for_slices = cleaned_reference_wav(ref_audio, root / ".ref_clean.wav")
        # Phase 1：与 melo 底模同采样率 44.1 kHz；22.05k 会让 11 kHz 以上无监督。
        clips, report = slice_reference(ref_for_slices, sr=44100)
        out = root / "reference"
        paths = []
        for i, c in enumerate(clips):
            paths.append(save_wav(out / f"ref-{i:03d}.wav", c, 44100))
            progress_fn(i + 1, len(clips), f"切分参考人声 {i+1}/{len(clips)}")
        _log_slice_quality(report, len(paths), clips=clips)
        return paths


class IndexTtsSource(CorpusSource):
    """本地 IndexTTS-2.5（PyTorch）批量合成。"""

    kind = "index"
    label = "IndexTTS-2.5"

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        # 未显式配置时，按项目约定的数据目录自动发现已经下载好的运行时与权重
        data = Path(cfg.get("data_dir") or ".")
        # 候选顺序：用户显式配置 → **应用自建 venv** → 系统 Python → PATH。
        # venv 必须排在系统 Python 前面：它的 torch/torchaudio 由应用按官方规格
        # 装好并验证过（cu128 + torchaudio 2.8）；系统 Python 的 torchaudio 版本
        # 不可控 —— 实测 torchaudio>=2.9 走 TorchCodec，DLL 缺失时每句合成必失败
        # （2026-11-07 回归实测：C:/Python312 全部句子报 libtorchcodec_image.dll）。
        explicit = cfg.get("python")
        candidates = []
        if explicit:
            candidates.append(explicit)
        candidates.append(str(data / "runtimes/envs/pytorch-tts-py310/Scripts/python.exe"))
        # 只使用应用自建环境或 PATH 中的解释器；不再硬编码 C:/Python3xx。
        # 系统 Python 的 torchaudio 版本不可控（实测 >=2.9 走 TorchCodec，
        # DLL 缺失时每句合成必失败），硬编码路径容易把用户带进这个坑。
        env_py = os.environ.get("MTTS_PYTHON")
        if env_py:
            candidates.append(env_py)
        import shutil as _sh
        for n in ("python", "python3"):
            w = _sh.which(n)
            if w:
                candidates.append(w)
        self.python = None
        for c in candidates:
            if not c or not Path(c).is_file():
                continue
            # 只验证 torch 可 import —— **不调用 torch.cuda.is_available()**：
            # 那会 cuInit 建立一个 CUDA 上下文（占数百 MB 显存），向导每次挂载探测
            # 都来一次，与正在进行的合成争抢 8GB 显存（2026-11-07 试听退出码 120 的
            # 头号嫌疑）。GPU 是否可用由真正的推理步骤去发现，check 只管"能不能跑"。
            import subprocess as _sp
            try:
                r = _sp.run([c, "-c", "import torch;print('ok')"],
                            capture_output=True, text=True, timeout=60)
                if r.returncode == 0 and "ok" in (r.stdout or ""):
                    self.python = c
                    break
            except Exception:
                continue
        if not self.python:
            self.python = explicit or candidates[-1]
        self.src_dir = cfg.get("src_dir") or str(data / "runtimes/src/pytorch-tts-py310")
        model = cfg.get("model_dir")
        if not model:
            # 标准位在前（models/ 是唯一权重根，2026-11-22 目录统一）；
            # engines/ 历史落点保留在尾部兼容。
            for c in (data / "models/index-2.5", data / "engines/index", data / "engines/index-2.5"):
                if (c / "gpt.pth").is_file():
                    model = str(c)
                    break
        self.model_dir = model
        # 环境隔离的可观测性：IndexTTS 必须跑在 py310 venv（torch 2.8+cu128），
        # 不能与引擎的 CUDA 13 环境混用；把实际解释器写进构建日志。
        log("info", f"IndexTTS 解释器：{self.python}")

    def check(self) -> dict:
        py, src, md = self.python, self.src_dir, self.model_dir
        details = {"python": py, "src_dir": src, "model_dir": md}
        if not py or not Path(py).is_file():
            return {"available": False, "reason": "未找到 IndexTTS 运行时 Python", "details": details}
        if not src or not (Path(src) / "indextts").is_dir():
            return {"available": False, "reason": "未找到 IndexTTS 源码目录", "details": details}
        if not md:
            return {"available": False, "reason": "IndexTTS 权重目录未配置", "details": details}
        md_p = Path(md)
        # 2.5 需要的关键文件（缺任一都无法推理；这是实测踩过的坑）
        required = [
            ("gpt.pth", 3259599833),        # IndexTTS-2.5 官方大小
            ("s2mel.pth", 414908601),
            ("codec.pth", 607290935),
        ]
        missing = []
        mismatch = []
        for name, official in required:
            f = md_p / name
            if not f.is_file():
                missing.append(name)
                continue
            actual = f.stat().st_size
            # 允许 2% 误差（不同镜像可能有细微差异），但 3.48GB vs 3.26GB 这种必被拦下
            if abs(actual - official) > official * 0.02:
                mismatch.append(f"{name}: 本地 {actual/2**30:.2f}GB vs 官方 {official/2**30:.2f}GB")
        if missing:
            return {"available": False,
                    "reason": f"IndexTTS-2.5 缺少权重：{', '.join(missing)}",
                    "details": {**details, "missing": missing,
                                "fix": "在「引擎中心」重新下载 IndexTTS 权重（需 gpt/s2mel/codec 三个文件）"}}
        if mismatch:
            return {"available": False,
                    "reason": "IndexTTS 权重版本与源码不匹配（会导致 CUDA 越界崩溃）："
                              + "；".join(mismatch),
                    "details": {**details, "mismatch": mismatch,
                                "fix": "删除 engines/index 下这些文件后重新下载官方 IndexTTS-2.5 权重"}}
        if not (md_p / "bigvgan" ).is_dir() and not (md_p / "hf_cache" / "bigvgan").is_dir():
            return {"available": False,
                    "reason": "缺少 BigVGAN 声码器权重（bigvgan_generator.pt）",
                    "details": {**details,
                                "fix": "首次推理会自动下载到 hf_cache/bigvgan；若失败请手动放置"}}
        try:
            # 把源码目录加进 PYTHONPATH —— indextts 未 pip install 时也能 import
            import os as _os
            env = dict(_os.environ)
            env["PYTHONPATH"] = str(self.src_dir) + _os.pathsep + env.get("PYTHONPATH", "")
            import subprocess as _sp
            r = _sp.run([str(py), "-c", "import torch, transformers, indextts; print('ok')"],
                        capture_output=True, text=True, env=env, timeout=180)
            if r.returncode != 0 or "ok" not in (r.stdout or ""):
                msg = (r.stderr or "").strip().splitlines()[-1:] or ["依赖未安装"]
                return {"available": False,
                        "reason": f"IndexTTS 运行时依赖未装齐：{msg[0][:160]}",
                        "details": {**details, "fix": "在设置页重新安装「PyTorch TTS 环境」，或用 uv pip install -e . 安装 IndexTTS 依赖"}}
        except Exception as e:  # noqa: BLE001
            return {"available": False, "reason": f"无法探测运行时：{e}", "details": details}
        return {"available": True, "reason": "", "details": details}

    def generate(self, texts, ref_audio, out_dir, progress_fn):
        root = Path(out_dir)
        root.mkdir(parents=True, exist_ok=True)
        script = root / "mt_corpus.py"
        script.write_text(INDEX_BATCH_SCRIPT, encoding="utf-8")
        out_wavs = [str(root / f"index-{i:04d}.wav") for i in range(len(texts))]
        spec = root / "corpus_spec.json"
        spec.write_text(json.dumps({"texts": texts, "out_wavs": out_wavs}, ensure_ascii=False), encoding="utf-8")
        # 降噪模块在仓库 engine/mtts_engine/denoise.py；把 engine/ 目录交给脚本
        # 按文件路径加载，避免依赖 mtts_engine 包内的其它模块。
        engine_dir = Path(__file__).resolve().parents[1]
        has_denoise = (engine_dir / "mtts_engine" / "denoise.py").is_file()
        env = dict(os.environ)
        if self.src_dir:
            env["PYTHONPATH"] = str(self.src_dir) + os.pathsep + env.get("PYTHONPATH", "")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

        def launch(force_beams: int) -> subprocess.Popen:
            cmd = [str(self.python), str(script), "--model-dir", str(self.model_dir),
                   "--ref", str(ref_audio), "--spec", str(spec)]
            if self.src_dir:
                cmd += ["--src-dir", str(self.src_dir)]
            if has_denoise:
                cmd += ["--engine-dir", str(engine_dir)]
            if force_beams > 0:
                cmd += ["--beams", str(force_beams)]
            return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, encoding="utf-8", errors="replace", env=env,
                                    creationflags=creationflags)

        # 看门狗（2026-11-21 卡死修复）：单句超过预算即杀掉子进程重启续跑。
        # 触发场景：8GB 卡显存溢写后单句实测 62 分钟（正常 4-5 秒）——脚本侧的
        # 生成上限/时长哨兵已把概率压到很低，这里是最后一道兜底，把"无限卡死"
        # 变成"重启续跑"（脚本按 spec 哈希跳过已完成句子，重启代价 ≈ 冷启动 45s）。
        try:
            sentence_timeout = max(5.0, float(os.environ.get(
                "MTTS_SENTENCE_TIMEOUT_S", "900")))
        except ValueError:
            sentence_timeout = 900.0
        import threading as _threading

        total = max(1, len(texts))
        produced: dict[int, str] = {}
        failures = 0
        wd_state = {"cur_started": 0.0, "cur_idx": 0, "killed": False}
        wd_stop = _threading.Event()

        def watchdog(proc: subprocess.Popen) -> None:
            while not wd_stop.wait(5.0):
                if wd_state["killed"]:
                    continue
                if time.monotonic() - wd_state["cur_started"] > sentence_timeout:
                    wd_state["killed"] = True
                    log("warn", f"语料合成看门狗：第 {wd_state['cur_idx'] + 1} 句超过 "
                                f"{sentence_timeout:.0f}s 无进展（疑似显存溢写或生成失控），"
                                f"终止子进程并将剩余句子降束续跑…")
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    return

        restarts = 0
        killed = False
        while True:
            force_beams = 1 if restarts > 0 else 0
            if restarts:
                log("info", f"语料合成续跑（第 {restarts + 1} 次启动，已完成的 "
                            f"{len(produced)} 句将跳过，剩余句子改用束 1）…")
            p = launch(force_beams)
            wd_state.update({"cur_started": time.monotonic(), "cur_idx": 0,
                             "killed": False})
            wd = _threading.Thread(target=watchdog, args=(p,), daemon=True)
            wd.start()
            cur_idx = 0       # 正在合成的句子下标（0 基）
            cur_pct = 0       # 当前句的 tqdm 百分比（0~100）
            failures = 0      # 每次启动独立计数（失败句会在续跑时重试，以末次为准）
            assert p.stdout is not None

            # 批量子进程把 tqdm 进度条（stderr）合并进了 stdout，且 tqdm 用 **\r** 分帧
            # （只在句末补 \n）——按行迭代会让整句的帧黏成一条巨行、进度失去实时性。
            # 这里按 \r / \n 双分隔符逐帧读取：JSON 行照旧解析，tqdm 帧实时折算成
            # 「整体进度 =（已完成句数 + 本句百分比）/ 总句数」。
            buf = ""
            while True:
                ch = p.stdout.read(1)
                if not ch:
                    break
                if ch not in "\r\n":
                    buf += ch
                    continue
                line = buf.strip()
                buf = ""
                if not line:
                    continue
                if line.startswith("{"):
                    try:
                        ev = json.loads(line)
                    except Exception:
                        continue
                    i = int(ev.get("i", cur_idx))
                    cur_idx = i + 1
                    cur_pct = 0
                    wd_state["cur_idx"] = cur_idx
                    wd_state["cur_started"] = time.monotonic()
                    if ev.get("ok"):
                        produced[i] = out_wavs[i]
                        progress_fn(len(produced), total,
                                    f"语料合成 {len(produced)}/{total} 句 · 失败 {failures}")
                    else:
                        failures += 1
                        # error 字段缺失/为 None 时给出可读兑底：旧版会打出
                        # 「第 N 句失败：None」，排障时这是纯噪声（2026-11-26）
                        err_txt = str(ev.get("error") or "未知错误（子进程未返回错误信息）")
                        log("warn", f"IndexTTS 第 {i + 1} 句失败：{err_txt[:160]}")
                        progress_fn(len(produced), total,
                                    f"语料合成 {len(produced)}/{total} 句 · 第 {i + 1} 句失败")
                else:
                    # tqdm 帧：取帧内最后一个百分比（句末整行可能黏多帧）
                    import re as _re
                    matches = _re.findall(r"(\d{1,3})%\|", line)
                    if matches:
                        cur_pct = int(matches[-1])
                        overall = 100.0 * (len(produced) + cur_pct / 100.0) / total
                        progress_fn(len(produced), total,
                                    f"语料合成 第 {cur_idx + 1}/{total} 句 · 本句 {cur_pct}%",
                                    percent=overall)
                    elif line.startswith("[mt]") or line.startswith(">>"):
                        # IndexTTS 的关键运行时输出（设备/显存/Low-VRAM/失控重试）
                        # 此前被静默丢弃——排障时（如 2026-11-21 卡死）这些是唯一线索
                        if line.startswith("[mt]"):
                            wd_state["cur_started"] = time.monotonic()
                        log("info", line[:200])
            wd_stop.set()
            wd.join(timeout=2.0)
            wd_stop.clear()
            p.wait()
            killed = wd_state["killed"]
            if killed and restarts < 2:
                restarts += 1
                continue
            break

        if killed:
            raise RuntimeError(
                f"IndexTTS 批量合成反复停滞，看门狗已重启 {restarts} 次仍无进展"
                f"（多为显存不足触发驱动内存溢写：请关闭其它占显存的程序，或减少后台负载后重试）")
        if p.returncode != 0:
            raise RuntimeError(f"IndexTTS 批量合成退出码 {p.returncode}")
        # 产物校验：只有**存在且非空**的 wav 才算数（防残缺文件溜进数据集）
        produced_list = [out_wavs[i] for i in sorted(produced)]
        valid = [w for w in produced_list if Path(w).is_file() and Path(w).stat().st_size > 44]
        if len(valid) != len(produced_list):
            log("warn", f"IndexTTS 有 {len(produced_list) - len(valid)} 个产物文件缺失/为空，已剔除")
        if failures:
            log("warn", f"IndexTTS 语料有 {failures} 句合成失败/失控被放弃（不影响其余句子）")
        self._last_pairs = [(w, texts[int(Path(w).stem.split("-")[-1])] if texts else "")
                            for w in valid if Path(w).stem.split("-")[-1].isdigit()]
        return valid

    def generate_pairs(self, texts, ref_audio, out_dir, progress_fn):
        paths = self.generate(texts, ref_audio, out_dir, progress_fn)
        pairs = getattr(self, "_last_pairs", [])
        if len(pairs) == len(paths):
            return pairs
        # 兜底：按文件名序号对齐
        out = []
        for p in paths:
            idx = Path(p).stem.split("-")[-1]
            out.append((p, texts[int(idx)] if idx.isdigit() and int(idx) < len(texts) else ""))
        return out


class DotsTtsSource(CorpusSource):
    """本地 dots.tts（PyTorch）批量合成。"""

    kind = "dots"
    label = "dots.tts"

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        # 未显式配置时，按项目约定的数据目录自动发现已经下载好的运行时与权重
        data = Path(cfg.get("data_dir") or ".")
        # 候选顺序与 IndexTtsSource 同理：用户显式配置 → **应用自建 venv** →
        # MTTS_PYTHON → PATH。venv 排前面：torch 规格由应用按官方 pyproject 装好并验证过
        explicit = cfg.get("python")
        candidates = []
        if explicit:
            candidates.append(explicit)
        candidates.append(
            str(data / "runtimes/envs/pytorch-tts-dots-py310/Scripts/python.exe"))
        env_py = os.environ.get("MTTS_PYTHON")
        if env_py:
            candidates.append(env_py)
        import shutil as _sh
        for n in ("python", "python3"):
            w = _sh.which(n)
            if w:
                candidates.append(w)
        self.python = None
        for c in candidates:
            if not c or not Path(c).is_file():
                continue
            # 只验证 torch 可 import（不碰 cuda，与 IndexTtsSource 同口径）
            import subprocess as _sp
            try:
                r = _sp.run([c, "-c", "import torch;print('ok')"],
                            capture_output=True, text=True, timeout=60)
                if r.returncode == 0 and "ok" in (r.stdout or ""):
                    self.python = c
                    break
            except Exception:
                continue
        if not self.python:
            self.python = explicit or candidates[-1]
        self.src_dir = cfg.get("src_dir") or str(
            data / "runtimes/src/pytorch-tts-dots-py310")
        model = cfg.get("model_dir")
        if not model:
            # 标准位在前（models/ 是唯一权重根）；engines/ 历史落点保留尾部兼容
            for c in (data / "models/dots", data / "engines/dots"):
                if (c / "model.safetensors").is_file():
                    model = str(c)
                    break
        self.model_dir = model

    def check(self) -> dict:
        py, src, md = self.python, self.src_dir, self.model_dir
        details = {"python": py, "src_dir": src, "model_dir": md}
        if not py or not Path(py).is_file():
            return {"available": False, "reason": "未找到 dots.tts 运行时 Python",
                    "details": details}
        if not src or not (Path(src) / "dots_tts").is_dir():
            return {"available": False, "reason": "未找到 dots.tts 源码目录",
                    "details": details}
        if not md:
            return {"available": False, "reason": "dots.tts 权重目录未配置",
                    "details": details}
        md_p = Path(md)
        # soar 权重关键文件（HF dots-studio/dots.tts-soar 发布清单实测字节数）
        required = [
            ("model.safetensors", 4396289197),       # 主模型 4.1GB
            ("vocoder.safetensors", 723585584),      # 声码器 723MB
            ("speaker_encoder.safetensors", 29150484),  # 说话人编码器 29MB
        ]
        missing = []
        mismatch = []
        for name, official in required:
            f = md_p / name
            if not f.is_file():
                missing.append(name)
                continue
            actual = f.stat().st_size
            # 允许 2% 误差（镜像副本可能有细微差异），量级差异必被拦下
            if abs(actual - official) > official * 0.02:
                mismatch.append(f"{name}: 本地 {actual/2**30:.2f}GB vs 官方 {official/2**30:.2f}GB")
        if missing:
            return {"available": False,
                    "reason": f"dots.tts 缺少权重：{', '.join(missing)}",
                    "details": {**details, "missing": missing,
                                "fix": "在「引擎中心」重新下载 dots.tts 权重"
                                       "（model/vocoder/speaker_encoder 三个 safetensors）"}}
        if mismatch:
            return {"available": False,
                    "reason": "dots.tts 权重版本与源码不匹配："
                              + "；".join(mismatch),
                    "details": {**details, "mismatch": mismatch,
                                "fix": "删除权重目录后重新下载官方 dots.tts-soar 权重"}}
        try:
            # 把源码目录加进 PYTHONPATH —— dots_tts 未 pip install 时也能 import
            env = dict(os.environ)
            env["PYTHONPATH"] = str(self.src_dir) + os.pathsep + env.get("PYTHONPATH", "")
            import subprocess as _sp
            r = _sp.run([str(py), "-c", "import torch, dots_tts; print('ok')"],
                        capture_output=True, text=True, env=env, timeout=180)
            if r.returncode != 0 or "ok" not in (r.stdout or ""):
                msg = (r.stderr or "").strip().splitlines()[-1:] or ["依赖未安装"]
                return {"available": False,
                        "reason": f"dots.tts 运行时依赖未装齐：{msg[0][:160]}",
                        "details": {**details,
                                    "fix": "在设置页重新安装「PyTorch TTS 环境（dots.tts）」"}}
        except Exception as e:  # noqa: BLE001
            return {"available": False, "reason": f"无法探测运行时：{e}", "details": details}
        return {"available": True, "reason": "", "details": details}

    def generate(self, texts, ref_audio, out_dir, progress_fn):
        root = Path(out_dir)
        root.mkdir(parents=True, exist_ok=True)
        script = root / "mt_corpus.py"
        script.write_text(DOTS_BATCH_SCRIPT, encoding="utf-8")
        out_wavs = [str(root / f"dots-{i:04d}.wav") for i in range(len(texts))]
        spec = root / "corpus_spec.json"
        spec.write_text(json.dumps({"texts": texts, "out_wavs": out_wavs}, ensure_ascii=False),
                        encoding="utf-8")
        # 降噪模块在仓库 engine/mtts_engine/denoise.py；把 engine/ 目录交给脚本
        # 按文件路径加载，避免依赖 mtts_engine 包内的其它模块。
        engine_dir = Path(__file__).resolve().parents[1]
        has_denoise = (engine_dir / "mtts_engine" / "denoise.py").is_file()
        env = dict(os.environ)
        if self.src_dir:
            env["PYTHONPATH"] = str(self.src_dir) + os.pathsep + env.get("PYTHONPATH", "")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

        def launch() -> subprocess.Popen:
            cmd = [str(self.python), str(script), "--model-dir", str(self.model_dir),
                   "--ref", str(ref_audio), "--spec", str(spec)]
            if self.src_dir:
                cmd += ["--src-dir", str(self.src_dir)]
            if has_denoise:
                cmd += ["--engine-dir", str(engine_dir)]
            return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, encoding="utf-8", errors="replace", env=env,
                                   creationflags=creationflags)

        # 看门狗（2026-11-21 卡死修复，同 IndexTtsSource）：单句超过预算即杀掉
        # 子进程重启续跑（脚本按 spec 哈希跳过已完成句子，重启代价 ≈ 冷启动）。
        try:
            sentence_timeout = max(5.0, float(os.environ.get(
                "MTTS_SENTENCE_TIMEOUT_S", "900")))
        except ValueError:
            sentence_timeout = 900.0
        import threading as _threading

        total = max(1, len(texts))
        produced: dict[int, str] = {}

        wd_state = {"cur_started": 0.0, "cur_idx": 0, "killed": False}
        wd_stop = _threading.Event()

        def watchdog(proc: subprocess.Popen) -> None:
            while not wd_stop.wait(5.0):
                if wd_state["killed"]:
                    continue
                if time.monotonic() - wd_state["cur_started"] > sentence_timeout:
                    wd_state["killed"] = True
                    log("warn", f"语料合成看门狗：第 {wd_state['cur_idx'] + 1} 句超过 "
                                f"{sentence_timeout:.0f}s 无进展（疑似显存溢写或生成失控），"
                                f"终止子进程并重启续跑…")
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    return

        restarts = 0
        killed = False
        p = None
        while True:
            p = launch()
            wd_state.update({"cur_started": time.monotonic(), "cur_idx": 0,
                             "killed": False})
            wd = _threading.Thread(target=watchdog, args=(p,), daemon=True)
            wd.start()
            cur_idx = 0       # 正在合成的句子下标（0 基）
            failures = 0      # 每次启动独立计数（失败句会在续跑时重试，以末次为准）
            assert p.stdout is not None

            # 子进程把 stdout 合并了 stderr；按 \r / \n 双分隔符逐帧读取：
            # JSON 行照旧解析，[mt] 诊断行实时进构建日志
            buf = ""
            while True:
                ch = p.stdout.read(1)
                if not ch:
                    break
                if ch not in "\r\n":
                    buf += ch
                    continue
                line = buf.strip()
                buf = ""
                if not line:
                    continue
                if line.startswith("{"):
                    try:
                        ev = json.loads(line)
                    except Exception:
                        continue
                    i = int(ev.get("i", cur_idx))
                    cur_idx = i + 1
                    wd_state["cur_idx"] = cur_idx
                    wd_state["cur_started"] = time.monotonic()
                    if ev.get("ok"):
                        produced[i] = out_wavs[i]
                        progress_fn(len(produced), total,
                                   f"语料合成 {len(produced)}/{total} 句 · 失败 {failures}")
                    else:
                        failures += 1
                        err_txt = str(ev.get("error")
                                      or "未知错误（子进程未返回错误信息）")
                        log("warn", f"dots.tts 第 {i + 1} 句失败：{err_txt[:160]}")
                        progress_fn(len(produced), total,
                                   f"语料合成 {len(produced)}/{total} 句 · 第 {i + 1} 句失败")
                elif line.startswith("[mt]") or line.startswith(">>"):
                    if line.startswith("[mt]"):
                        wd_state["cur_started"] = time.monotonic()
                    log("info", line[:200])
            wd_stop.set()
            wd.join(timeout=2.0)
            wd_stop.clear()
            p.wait()
            killed = wd_state["killed"]
            if killed and restarts < 2:
                restarts += 1
                continue
            break

        if killed:
            raise RuntimeError(
                f"dots.tts 批量合成反复停滞，看门狗已重启 {restarts} 次仍无进展"
                f"（多为显存不足触发驱动内存溢写：请关闭其它占显存的程序，或减少后台负载后重试）")
        if p.returncode != 0:
            raise RuntimeError(f"dots.tts 批量合成退出码 {p.returncode}")
        # 产物校验：只有**存在且非空**的 wav 才算数（防残缺文件溜进数据集）
        produced_list = [out_wavs[i] for i in sorted(produced)]
        valid = [w for w in produced_list if Path(w).is_file() and Path(w).stat().st_size > 44]
        if len(valid) != len(produced_list):
            log("warn", f"dots.tts 有 {len(produced_list) - len(valid)} 个产物文件缺失/为空，已剔除")
        if failures:
            log("warn", f"dots.tts 语料有 {failures} 句合成失败/失控被放弃（不影响其余句子）")
        self._last_pairs = [(w, texts[int(Path(w).stem.split("-")[-1])] if texts else "")
                            for w in valid if Path(w).stem.split("-")[-1].isdigit()]
        return valid

    def generate_pairs(self, texts, ref_audio, out_dir, progress_fn):
        paths = self.generate(texts, ref_audio, out_dir, progress_fn)
        pairs = getattr(self, "_last_pairs", [])
        if len(pairs) == len(paths):
            return pairs
        # 兜底：按文件名序号对齐
        out = []
        for p in paths:
            idx = Path(p).stem.split("-")[-1]
            out.append((p, texts[int(idx)] if idx.isdigit() and int(idx) < len(texts) else ""))
        return out


class HttpTtsSource(CorpusSource):
    """GPT-SoVITS 的 HTTP 适配器（官方 api_v2，默认 `http://127.0.0.1:9880/tts`）。

    端点与请求体可由设置覆盖；参考音频 + 参考文本走零样本克隆合成语料。
    """

    def __init__(self, cfg: dict, kind: str, label: str, default_endpoint: str):
        super().__init__(cfg)
        self.kind = kind
        self.label = label
        self.endpoint = cfg.get("endpoint") or default_endpoint
        self.ref_text = cfg.get("ref_text") or ""

    def check(self) -> dict:
        try:
            import urllib.error
            import urllib.request
            base = self.endpoint.split("/tts")[0]
            try:
                with urllib.request.urlopen(base, timeout=3) as r:
                    ok = r.status < 500
            except urllib.error.HTTPError as e:
                # 服务已在监听但根路径没有路由（GSV api_v2 只定义 /tts）时，
                # urllib 会把 404 抛成异常。4xx 说明进程活着，不能当成“未启动”。
                ok = e.code < 500
            return {"available": ok, "reason": "" if ok else "服务返回异常",
                    "details": {"endpoint": self.endpoint}}
        except Exception as e:  # noqa: BLE001
            return {"available": False,
                    "reason": f"{self.label} 推理服务未启动：{type(e).__name__}",
                    "details": {"endpoint": self.endpoint,
                                "fix": self._launch_hint()}}

    def _launch_hint(self) -> str:
        """按本机显存给出分档启动/精度建议（GSV 的设备与半精度在 tts_infer.yaml，
        api_v2 没有对应命令行参数 —— 2026-11-07 联网核实）。"""
        if self.kind == "gsv":
            # 设备建议按**本机是否检测到 NVIDIA**给（2026-11-21 设备适配）：
            # `vram_gb` 只可能来自 NVIDIA 检测，None 即无 N 卡/未知 —— 此时
            # "device: cuda + is_half: true" 是一条用户无法执行的建议
            #（AMD/Intel 独显、核显、纯 CPU 机器都没有 CUDA 可设）。
            if self.vram_gb is None:
                return ("请先在本机启动 api_v2（本机未检测到 NVIDIA 显卡，"
                        "请在 tts_infer.yaml 里设 device: cpu、is_half: false；"
                        "若使用其它 GPU 后端请按官方文档配置）；语料合成请求会自动带上"
                        " batch_size/sample_steps 等性能参数（如已配置）")
            hint = ("请先在本机启动 api_v2，并在 tts_infer.yaml 里设 device: cuda、"
                    "is_half: true（fp16 可省一半显存）；语料合成请求会自动带上"
                    " batch_size/sample_steps 等性能参数（如已配置）")
            if self.vram_gb >= 6:
                hint += f"。本机显存 {self.vram_gb:.0f}GB：半精度绰绰有余"
            elif self.vram_gb >= 4:
                hint += f"。本机显存 {self.vram_gb:.0f}GB：半精度可跑（官方称 4GB 级），长文本注意分句"
            else:
                hint += f"。本机显存 {self.vram_gb:.0f}GB：建议 device: cpu 或换更大显存"
            return hint
        return f"请先在本机启动 {self.label} 推理服务，并在设置中填写端点"

    def _payload(self, text: str, ref_audio: str) -> dict:
        payload = {
            "text": text,
            "text_lang": "zh",
            "ref_audio_path": str(ref_audio),
            "prompt_text": self.ref_text,
            "prompt_lang": "zh",
            "top_k": 5, "top_p": 1.0, "temperature": 1.0,
            "speed_factor": 1.0,
        }
        # 请求级性能参数（api_v2 支持，缺省走服务端默认）：来源 cfg 可选传入，
        # 不主动注入 —— 旧版服务端对未知参数的行为不做假设
        for key in ("batch_size", "sample_steps", "use_flash_attention"):
            if self.cfg.get(key) is not None:
                payload[key] = self.cfg[key]
        return payload

    def generate(self, texts, ref_audio, out_dir, progress_fn):
        import urllib.request
        # GSV 零样本克隆必须有参考文本；空 prompt_text 会导致服务端克隆失败
        # 或产出与参考音色无关的音频。这里提前给出可执行的错误，而不是逐句失败。
        if self.kind == "gsv" and not self.ref_text.strip():
            raise RuntimeError(
                "GPT-SoVITS 零样本克隆需要参考音频对应的文字稿（ref_text）；"
                "请在向导的「参考文本」中填写这段音频逐字说了什么"
            )
        root = Path(out_dir) / self.kind
        root.mkdir(parents=True, exist_ok=True)
        # ⚠️ 必须按**原始下标**记录产物：任一句失败后，用「成功列表」的下标去索引
        # texts 会让音频与文本整体错位（第 0 句失败时 wav1 会被标注成 texts[0]），
        # 污染微调集的「音频+音素」配对。用定长数组按 i 落位，杜绝错配。
        produced: list[str | None] = [None] * len(texts)
        for i, text in enumerate(texts):
            req = urllib.request.Request(
                self.endpoint,
                data=json.dumps(self._payload(text, ref_audio)).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(req, timeout=180) as resp:
                    data = resp.read()
                # 必须校验 RIFF 魔数：长度 >=1000 的 HTML/JSON 错误页也可能带 200，
                # 旧条件会把它们当 WAV 落盘，随后在解码阶段拖垮整个构建。
                if not data.startswith(b"RIFF"):
                    raise RuntimeError(data[:200].decode("utf-8", "replace"))
                p = root / f"{self.kind}-{i:04d}.wav"
                p.write_bytes(data)
                produced[i] = str(p)
            except Exception as e:  # noqa: BLE001
                log("warn", f"{self.label} 第 {i+1} 句失败：{e}")
            progress_fn(i + 1, len(texts), f"{self.label} 语料合成 {i+1}/{len(texts)}")
        pairs: list[tuple[str, str]] = [
            (str(produced[i]), texts[i]) for i in range(len(texts)) if produced[i] is not None
        ]
        self._last_pairs = list(pairs)
        return [p for p, _ in pairs]

    def generate_pairs(self, texts, ref_audio, out_dir, progress_fn):
        paths = self.generate(texts, ref_audio, out_dir, progress_fn)
        pairs = getattr(self, "_last_pairs", [])
        if len(pairs) == len(paths):
            return pairs
        return [(p, texts[i] if i < len(texts) else "") for i, p in enumerate(paths)]


class BreezeTtsSource(CorpusSource):
    """BreezeTTS-2（BreezeBlue）本地推理服务适配器。

    ## 与 GSV 的关键差异（2026-11-07 按官方 README 核实）

    - 官方服务：`python -m breeze_infer.api <模型目录> --host 127.0.0.1 --port 7860`
    - 端点：`POST /v1/audio/speech/batch`，**multipart/form-data**（不是 JSON）；
      字段 `texts`（JSON 数组，≤128 条）、`ref_audio`（文件）、`ref_text`（参考文字稿）、
      `instruction`（声音描述）、`cfg_scale`、`seed`。
    - 返回**原始 PCM**（mono 24kHz s16le），不是 WAV；`X-Segment-Bytes` 头给出各段字节数。
    - 两种音色模式：
      - **Voice Clone**：`ref_audio + ref_text`（不支持同时给 instruction）；
      - **Voice Design**：只要 `instruction`（自然语言描述），**完全无需参考音频** ——
        这正是"零录音做音色"的路线，描述生成的音色直接合成语料再转译离线包。
    - 单并发：请求进行中再发会返回 409。
    """

    kind = "breeze"
    label = "BreezeTTS-2"
    # 官方输出：mono 24kHz s16le
    PCM_SR = 24000

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        base = cfg.get("endpoint") or "http://127.0.0.1:7860"
        base = base.rstrip("/")
        # 允许用户只填 host:port；否则接受完整端点（截去已有路径）
        if "/v1/audio" not in base:
            self.batch_endpoint = f"{base}/v1/audio/speech/batch"
            self.info_endpoint = f"{base}/v1/model"
        else:
            self.batch_endpoint = base
            self.info_endpoint = base.rsplit("/v1/audio", 1)[0] + "/v1/model"
        self.ref_text = cfg.get("ref_text") or ""
        self.instruction = cfg.get("description") or cfg.get("instruction") or ""
        self.cfg_scale = float(cfg.get("cfg_scale") or 4.0)
        self.seed = cfg.get("seed")

    # ── 模式判定：有参考音频走 Clone；只有描述走 Design；两者都没有则不可用 ──
    @property
    def mode(self) -> str:
        ref = self.cfg.get("ref_audio")
        if ref and Path(ref).is_file():
            return "clone"
        if self.instruction.strip():
            return "design"
        return "none"

    def check(self) -> dict:
        details: dict = {"endpoint": self.batch_endpoint, "mode": self.mode}
        try:
            import urllib.request
            with urllib.request.urlopen(self.info_endpoint, timeout=3) as r:
                ok = r.status < 500
                if ok:
                    try:
                        details["model"] = json.loads(r.read().decode("utf-8", "replace"))
                    except Exception:  # noqa: BLE001
                        pass
        except Exception as e:  # noqa: BLE001
            return {"available": False,
                    "reason": f"BreezeTTS 推理服务未启动：{type(e).__name__}",
                    "details": {**details, "fix": self._launch_hint()}}
        if not ok:
            return {"available": False, "reason": "服务返回异常", "details": details}
        if self.mode == "clone" and not self.ref_text.strip():
            return {"available": False,
                    "reason": "Voice Clone 需要参考音频的完整文字稿（ref_text）",
                    "details": details}
        return {"available": True, "reason": "", "details": details}

    def _launch_hint(self) -> str:
        """按本机显存分档给出启动命令（2026-11-07 联网核实官方 README：
        eager ≈7.7GiB / fast path（CUDA Graphs）≈14.4GiB，官方建议 12GB / 24GB；
        fast path 可 --fast-all 一次开满，或按段 --fast-text-encoder 等逐项开）。"""
        base = "python -m breeze_infer.api <模型目录> --host 127.0.0.1 --port 7860"
        if self.vram_gb is not None and self.vram_gb >= 24:
            return (f"启动（本机 {self.vram_gb:.0f}GB 显存，可用 fast path："
                    f"CUDA Graphs、TTFA<40ms）：{base} --fast-all（需 Linux/WSL2）")
        if self.vram_gb is not None and self.vram_gb >= 12:
            return (f"启动（默认 eager 路径约 7.7GiB，本机 {self.vram_gb:.0f}GB 可跑；"
                    f"显存富余可逐段开 --fast-text-encoder 等）：{base}（需 Linux/WSL2）")
        if self.vram_gb is not None:
            return (f"本机显存 {self.vram_gb:.0f}GB 不足：官方要求 ≥12GB"
                    f"（eager 7.7GiB / fast path 14.4GiB、推荐 24GB）。"
                    f"建议换更大显存的机器（Linux/WSL2）后启动：{base}")
        return f"启动（官方要求 ≥12GB 显存，Linux/WSL2）：{base}"

    def _pcm_to_wav(self, pcm: bytes, path: Path) -> str:
        import soundfile as sf
        audio = np.frombuffer(pcm, dtype=np.int16)
        sf.write(str(path), audio, self.PCM_SR, subtype="PCM_16")
        return str(path)

    def generate(self, texts, ref_audio, out_dir, progress_fn):
        # 生成时以调用方传入的 ref_audio 为准（编排层把参考音频放在 spec 顶层）
        if ref_audio and Path(ref_audio).is_file():
            self.cfg["ref_audio"] = ref_audio
        mode = self.mode
        if mode == "none":
            raise RuntimeError(
                "BreezeTTS 需要「参考音频+文字稿」（Voice Clone）或「声音描述」（Voice Design）之一"
            )
        try:
            import requests
        except ImportError as e:  # noqa: BLE001
            raise RuntimeError("缺少 requests 库（随 transformers 安装）：" + str(e)) from e
        root = Path(out_dir) / self.kind
        root.mkdir(parents=True, exist_ok=True)
        data: dict = {"texts": json.dumps(list(texts), ensure_ascii=False)}
        if mode == "clone":
            data["ref_text"] = self.ref_text
        else:
            data["instruction"] = self.instruction
            data["cfg_scale"] = str(self.cfg_scale)
        if self.seed is not None:
            data["seed"] = str(self.seed)
        paths: list[str] = []
        # 只有拿到 X-Segment-Bytes 并成功分段时，paths[i] 才与 texts[i] 一一对应。
        # 降级为整批单文件时没有逐句对应关系，文本必须留空（只参与声纹/F0，
        # 不能进微调集），否则整段音频会被错误标注成 texts[0]。
        segmented = False
        if mode == "clone":
            # ref_audio 文件句柄用 with 管理（2026-11-16 P3-2）：异常路径
            # （requests.post 抛出/409 重试）不再依赖 finally 手动 close
            with open(self.cfg["ref_audio"], "rb") as fh:
                files = {"ref_audio": fh}
                resp = requests.post(self.batch_endpoint, data=data, files=files, timeout=3600)
        else:
            resp = requests.post(self.batch_endpoint, data=data, timeout=3600)
        try:
            if resp.status_code == 409:
                raise RuntimeError("服务正被其它请求占用（409），请稍后重试")
            resp.raise_for_status()
            pcm = resp.content
            seg_header = resp.headers.get("X-Segment-Bytes", "")
            sizes = [int(x) for x in seg_header.split(",") if x.strip().isdigit()]
            if sizes and sum(sizes) == len(pcm) and len(sizes) == len(texts):
                offset = 0
                for i, n in enumerate(sizes):
                    p = root / f"{self.kind}-{i:04d}.wav"
                    paths.append(self._pcm_to_wav(pcm[offset:offset + n], p))
                    offset += n
                    progress_fn(i + 1, len(texts), f"Breeze 语料合成 {i+1}/{len(texts)}")
                segmented = True
            else:
                # 分段头缺失/不匹配：只能拿到整体 PCM，如实降级为单文件；
                # 该文件没有逐句文本对应关系，_last_pairs 的文本留空。
                log("warn", "未返回有效的 X-Segment-Bytes 分段头，整批语料将保存为单个 wav；"
                            "该文件只参与声纹/F0，不进入微调集")
                p = root / f"{self.kind}-0000.wav"
                paths.append(self._pcm_to_wav(pcm, p))
                progress_fn(1, 1, "Breeze 语料合成 1/1")
        finally:
            pass
        self._last_pairs = [(p, texts[i] if segmented and i < len(paths) and i < len(texts) else "")
                            for i, p in enumerate(paths)]
        return paths

    def generate_pairs(self, texts, ref_audio, out_dir, progress_fn):
        paths = self.generate(texts, ref_audio, out_dir, progress_fn)
        pairs = getattr(self, "_last_pairs", [])
        if len(pairs) == len(paths):
            return pairs
        return [(p, texts[i] if i < len(paths) and i < len(texts) else "")
                for i, p in enumerate(paths)]


def build_source(spec: dict) -> CorpusSource:
    raw = spec.get("source") or {"kind": "reference"}
    cfg = dict(raw)
    # 顶层 data_dir 供适配器自动发现运行时/权重；顶层 ref_audio 供 Clone/Design 模式判定；
    # 顶层 gpu_vram_gb 由 Rust 注入（本机 NVIDIA 显存）—— HTTP 型模型（GSV/Breeze）
    # 的推理跑在用户自己启动的服务里，适配器拿不到硬件，靠它做分档建议
    if spec.get("data_dir") and not cfg.get("data_dir"):
        cfg["data_dir"] = spec["data_dir"]
    if spec.get("ref_audio") and not cfg.get("ref_audio"):
        cfg["ref_audio"] = spec["ref_audio"]
    if spec.get("gpu_vram_gb") is not None and cfg.get("gpu_vram_gb") is None:
        cfg["gpu_vram_gb"] = spec["gpu_vram_gb"]
    kind = cfg.get("kind", "reference")
    if kind == "reference":
        return ReferenceSource(cfg)
    if kind == "index":
        return IndexTtsSource(cfg)
    if kind == "dots":
        return DotsTtsSource(cfg)
    if kind == "gsv":
        return HttpTtsSource(cfg, "gsv", "GPT-SoVITS", "http://127.0.0.1:9880/tts")
    if kind == "breeze":
        return BreezeTtsSource(cfg)
    raise ValueError(f"未知音色来源：{kind}")


def source_catalog(spec: dict) -> list[dict]:
    """给 UI 用：列出各来源及可用性，避免展示点了没反应的按钮。"""
    out = []
    # 顶层上下文逐个转发：data_dir（运行时/权重发现）、gpu_vram_gb（分档建议）
    ctx = {"data_dir": spec.get("data_dir"), "gpu_vram_gb": spec.get("gpu_vram_gb")}
    for kind in ("reference", "gsv", "index", "dots", "breeze"):
        cfg = dict(spec.get("source") or {})
        cfg["kind"] = kind
        s = build_source({"source": cfg, **ctx})
        c = s.check()
        out.append({"kind": kind, "label": s.label, **c})
    return out
