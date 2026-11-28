#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AISHELL-3 → 自训底模：语料预处理器（支持魔搭标准格式，无 torch 依赖）。

## 支持两种数据格式（自动检测，无需手动指定）

**格式 A（魔搭 `speech_tts/AISHELL-3`，推荐）**：
  `modelscope download` 拿到 `aishell3.zip`（19.1GB，LFS）→ 解压后：
  ```
  aishell3/SSB0005/wav/SSB00050001.wav      ← 原始 44.1kHz 音频
  aishell3/SSB0005/prosody/SSB00050001.txt  ← 韵律转录（含文本）
  ```
  文本从 prosody/*.txt 的首行提取（去除韵律标记后取汉字）。

**格式 B（openslr 原始格式）**：
  `content.txt`（每行 `SSB00050001.wav 文本`）+ `wav/SSB*/` 目录。

## 职责

  1. 自动解压 zip / 定位数据（递归 ≤3 层）；
  2. 44.1kHz 原始音频 → 重采样到目标采样率（默认 22050）；
  3. 逐说话人建索引（行号 = sid，与 G_*.pth 的 emb_g 行号对齐）；
  4. 文本 → 音素串（与 aishell3/tokens.txt、lexicon.txt 同一符号表）；
  5. 产出 `filelists/AISHELL-3_{train,val}.txt.cleaned`（`wav路径|sid|音素`）+ `spk_map.json`。

用法（在包根目录）：
  python prep_aishell3.py --aishell3 /mnt/workspace/AISHELL-3 --sr 22050 --val-spk 18

产物规模（AISHELL-3 全量 218 人 / 88035 句 / 85h）：
  train 约 200 人、val 18 人（按人切分防泄漏）。
  重采样 wav ≈ 13.5GB（44.1k 原始 ≈ 27GB，prep 完成后可删除原始目录）。
"""
import argparse
import json
import random
import re
import sys
import tarfile
import zipfile
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf
from tqdm import tqdm

from test_aishell3 import Pinyin, MyConverter, chinese_to_phonemes, load_pinyin_dict

# openslr 格式的 content.txt 每行：SSB00050001.wav 说话内容
_CONTENT_RE = re.compile(r"^(SSB\d{4,5}\d{4})\.wav\s+(.+)$")
# 韵律标记（#0/#1/#2/#3 等）与多余空白
_PROSODY_MARK = re.compile(r"#[0-4]|\s+")
_ARCHIVE_PATS = ("*.tar.gz", "*.tgz", "*.tar", "*.zip")


def clean_prosody_text(line: str) -> str:
    """从韵律转录行提取纯文本：去除 #N 标记、多余空白，只留汉字。"""
    cleaned = _PROSODY_MARK.sub("", line.strip())
    # 只保留有实际汉字的结果（防止空行/纯标记行）
    if any("\u4e00" <= c <= "\u9fff" for c in cleaned):
        return cleaned
    return ""


def find_speakers(raw: Path) -> dict[str, Path]:
    """定位所有 SSB* 说话人目录。

    不要求里面有 wav/ 或 prosody/ 子目录 —— 只要目录名是 SSB 加 4~5 位数字
    即认为是一个说话人目录（子目录结构由 collect_utterances 的递归
    文件匹配处理，这里不做结构假设）。
    """
    result: dict[str, Path] = {}
    for d in sorted(raw.iterdir()):
        if d.is_dir() and re.match(r"^SSB\d{4,5}$", d.name):
            result[d.name] = d
    if result:
        return result
    # openslr 格式 —— root/wav/SSB*/
    wav_root = raw / "wav"
    if wav_root.is_dir():
        for d in sorted(wav_root.iterdir()):
            if d.is_dir() and re.match(r"^SSB\d{4,5}$", d.name):
                result[d.name] = d
    return result


def locate_data(raw: Path) -> tuple[Path, str]:
    """定位语料根目录，返回 (数据目录, 格式标识)。

    格式标识："ali" = 魔搭（有 SSB* 目录或符合 SSB 命名的 wav/txt 文件）；
              "openslr" = 原始格式（content.txt + wav/SSB*/）。
    """
    # 检查自身与一层子目录（解压后的 aishell3/ 等就在这里）
    for cand in (raw, raw / "train", *(p for p in raw.glob("*") if p.is_dir())):
        if not cand.is_dir():
            continue
        # openslr 格式优先（有 content.txt 就一定是 openslr）
        if (cand / "content.txt").is_file():
            return cand, "openslr"
        # 阿里格式：有 SSB* 目录
        speakers = find_speakers(cand)
        if speakers:
            return cand, "ali"
    return raw, "unknown"


def find_archives(raw: Path) -> list[Path]:
    """在下载目录及其一层子目录里找压缩包。"""
    found: list[Path] = []
    for pat in _ARCHIVE_PATS:
        found += list(raw.glob(pat)) + list(raw.glob("*/" + pat))
    return sorted(set(found))


def extract_archive(arc: Path) -> None:
    """就地解压到压缩包所在目录。"""
    gb = arc.stat().st_size / 2**30
    print(f"[prep] 解压 {arc.name}（{gb:.1f} GB）到 {arc.parent} …")
    if arc.suffix == ".zip":
        with zipfile.ZipFile(arc) as z:
            z.extractall(arc.parent)
    else:
        with tarfile.open(arc) as t:
            try:
                t.extractall(arc.parent, filter="data")
            except TypeError:
                t.extractall(arc.parent)
    print(f"[prep] 解压完成：{arc.name}")


def _parse_prosody_file(path: Path) -> dict[str, str]:
    """解析每个说话人的 prosody.txt（魔搭实际格式：每行一条转录）。

    自动检测两种行格式：
    1. SSB ID 前缀 + 空格/tab 分隔的文本
    2. 纯文本行（无 ID 前缀，按行号顺序对应 wav）

    返回 {utt_id: text} 映射；格式二时返回 {"__lines__": [文本列表]}。
    """
    try:
        lines = path.read_text(encoding="utf-8").strip().splitlines()
    except (UnicodeDecodeError, OSError):
        return {}

    result: dict[str, str] = {}
    has_ids = False
    for line in lines:
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^(SSB\d{4,5}\d{4})[\t\s]+(.+)$", line)
        if m:
            result[m.group(1)] = m.group(2).strip()
            has_ids = True

    if has_ids:
        return result
    # 无 ID 前缀：整行是文本，按顺序返回（调用方按行号匹配 wav）
    return {"__lines__": "\n".join(lines)}


def collect_utterances(root: Path, fmt: str,
                       raw_dir: Path | None = None) -> dict[str, list[tuple[Path, str]]]:
    """收集 (说话人 -> [(wav路径, 文本)]) 映射。

    ali 格式（魔搭实际结构，2026-11-28 实测确认）：
    aishell3/SSB0005/wav/SSB00050001.wav  <- 每句话一个 wav
    aishell3/SSB0005/prosody/prosody.txt   <- 每个说话人一个汇总转录文件
    prosody.txt 可能带 SSB ID 前缀也可能纯文本行，自动检测。
    openslr 格式不变（content.txt）。
    """
    spk_utts: dict[str, list[tuple[Path, str]]] = {}
    if fmt == "openslr":
        for line in (root / "content.txt").read_text(encoding="utf-8").splitlines():
            m = _CONTENT_RE.match(line.strip())
            if not m:
                continue
            utt_id, text = m.group(1), m.group(2).strip()
            wav = root / "wav" / utt_id[:7] / f"{utt_id}.wav"
            if wav.is_file():
                spk_utts.setdefault(utt_id[:7], []).append((wav, text))
    elif fmt == "ali":
        speakers = find_speakers(root)
        for spk, spk_dir in tqdm(speakers.items(), desc="读取转录", unit="spk"):
            wav_dir = spk_dir / "wav"
            prosody_file = spk_dir / "prosody" / "prosody.txt"
            if not wav_dir.is_dir():
                continue
            if not prosody_file.is_file():
                candidates = list(spk_dir.rglob("prosody.txt"))
                if candidates:
                    prosody_file = candidates[0]
                else:
                    continue
            wavs = sorted(wav_dir.glob("*.wav"))
            parsed = _parse_prosody_file(prosody_file)
            if "__lines__" in parsed:
                # 格式二：纯文本行，按行号顺序匹配 wav
                text_lines = parsed["__lines__"].split("\n")
                for i, wav in enumerate(wavs):
                    if i < len(text_lines):
                        text = clean_prosody_text(text_lines[i])
                        if text:
                            spk_utts.setdefault(spk, []).append((wav, text))
            else:
                # 格式一：带 SSB ID 前缀
                for wav in wavs:
                    if wav.stem in parsed:
                        text = clean_prosody_text(parsed[wav.stem])
                        if text:
                            spk_utts.setdefault(spk, []).append((wav, text))

        # 方案A 没找到 -> 尝试 AISHELL-3.csv（下载目录里的元数据表）
        if not spk_utts and raw_dir is not None:
            csv_path = raw_dir / "AISHELL-3.csv"
            if csv_path.is_file():
                print("[prep] prosody.txt 未匹配到文本，尝试 AISHELL-3.csv …")
                spk_utts = _parse_csv_transcripts(csv_path, root)

        # 全部失败 -> 打样本内容帮排障
        if not spk_utts and speakers:
            sample_dir = speakers[next(iter(speakers))]
            txts = list(sample_dir.rglob("*.txt"))
            print("\n[prep] ⚠️ 没有匹配到任何文本。样本排障信息：")
            print(f"       说话人目录：{sample_dir}")
            print(f"       子目录：{[d.name for d in sample_dir.iterdir() if d.is_dir()]}")
            if txts:
                s = txts[0]
                print(f"       转录文件：{s}")
                for line in s.read_text(encoding="utf-8").splitlines()[:5]:
                    print(f"         {line[:80]}")
            else:
                print("       该说话人目录下没有任何 .txt 文件")
            wavs = list((sample_dir / "wav").glob("*.wav"))[:3] if (sample_dir / "wav").is_dir() else []
            print(f"       wav 文件（前 3 个）：{wavs}")
    return spk_utts


def _parse_csv_transcripts(csv_path: Path, data_root: Path) -> dict[str, list[tuple[Path, str]]]:
    """解析魔搭的 AISHELL-3.csv 元数据表（多列尝试法：找 SSB ID / wav 路径 / 中文文本）。"""
    import csv
    spk_utts: dict[str, list[tuple[Path, str]]] = {}
    try:
        with open(csv_path, encoding="utf-8") as f:
            reader = csv.reader(f)
            header = next(reader, None)
            if header:
                print(f"[prep] CSV 列头：{header}")
            for row in reader:
                if len(row) < 2:
                    continue
                utt_id, wav_path, text = None, None, None
                for cell in row:
                    cell = cell.strip()
                    if re.match(r"^SSB\d{4,5}\d{4}$", cell):
                        utt_id = cell
                    elif ".wav" in cell.lower():
                        wav_path = cell
                    elif any("\u4e00" <= c <= "\u9fff" for c in cell) and len(cell) > 2:
                        if text is None:
                            text = cell
                if utt_id and wav_path:
                    wav = data_root / wav_path
                    if not wav.is_file():
                        wav = data_root / "aishell3" / wav_path
                    if wav.is_file() and text:
                        spk_utts.setdefault(utt_id[:7], []).append((wav, text))
    except Exception as e:
        print(f"[prep] AISHELL-3.csv 解析失败：{e}")
    return spk_utts


def diagnose(raw: Path) -> None:
    """数据找不到时输出目录实况与指引。"""
    print(f"\n[prep] 诊断：{raw} 的内容（最多两层）：")
    if not raw.is_dir():
        print(f"    ⚠️ 目录本身不存在：{raw}")
        return
    shown = 0
    for p in sorted(raw.rglob("*")):
        if len(p.relative_to(raw).parts) <= 2:
            print(f"    {p.relative_to(raw)}{'/' if p.is_dir() else ''}")
            shown += 1
        if shown >= 60:
            print("    …（其余省略）")
            break
    if not shown:
        print("    （目录为空）")
    print("\n[prep] 请确认：")
    print("  1. 数据已下载完成（modelscope download --dataset speech_ttts/AISHELL-3）")
    print("  2. 下载目录里有 aishell3.zip（约 19.1GB）——prep 会自动解压")
    print("  3. 如已手动解压，确认解压后有 SSB*/ 目录")


def resample_wav(src: Path, dst: Path, target_sr: int) -> bool:
    """44.1kHz → 目标采样率单声道 wav（int16）。解码失败返回 False。"""
    try:
        x, sr = sf.read(str(src), dtype="float32", always_2d=True)
    except Exception:
        return False
    x = x.mean(axis=1)
    if x.size < target_sr // 4:
        return False
    if sr != target_sr:
        x = librosa.resample(x, orig_sr=sr, target_sr=target_sr)
    x16 = np.clip(x, -1.0, 1.0) * 32768.0
    sf.write(str(dst), x16.astype(np.int16), target_sr, subtype="PCM_16")
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--aishell3", required=True, help="AISHELL-3 下载目录（含 aishell3.zip 或已解压）")
    ap.add_argument("--out", default="./filelists", help="filelist 输出目录")
    ap.add_argument("--wavs-out", default="./aishell3_wavs", help="重采样后 wav 根目录")
    ap.add_argument("--sr", type=int, default=22050, help="目标采样率（与 config.json 一致）")
    ap.add_argument("--val-spk", type=int, default=18, help="验证集说话人数（按人切分）")
    ap.add_argument("--max-spk", type=int, default=0, help="只用前 N 个说话人（0=全量 218）")
    ap.add_argument("--min-s", type=float, default=1.5, help="最短句长（秒）")
    ap.add_argument("--max-s", type=float, default=15.0, help="最长句长（秒）")
    args = ap.parse_args()

    # ── 0) 定位 & 解压 ─────────────────────────────────────────────────
    raw = Path(args.aishell3)
    root, fmt = locate_data(raw)
    if fmt == "unknown":
        # 尝试解压
        for arc in find_archives(raw):
            extract_archive(arc)
        root, fmt = locate_data(raw)
    if fmt == "unknown":
        diagnose(raw)
        sys.exit(1)
    print(f"[prep] 语料根目录：{root}（格式：{'魔搭阿里标准' if fmt == 'ali' else 'openslr'}）")

    # ── 1) 收集 (wav, text) 对 ─────────────────────────────────────────
    spk_utts = collect_utterances(root, fmt)
    if not spk_utts:
        if fmt == "ali":
            print("[prep] 错误：找到了 SSB* 目录但没有匹配的 (wav, prosody) 对。")
            print("       请检查解压后的目录结构（应有 SSB*/wav/ 与 SSB*/prosody/）。")
        else:
            print(f"[prep] 错误：content.txt 有内容但在 {root / 'wav'} 下没找到 wav。")
        diagnose(raw)
        sys.exit(1)

    spks = sorted(spk_utts.keys())
    if args.max_spk:
        spks = spks[: args.max_spk]
    spk2sid = {s: i for i, s in enumerate(spks)}  # 行号 = sid，与 emb_g 严格对齐
    n_found = sum(len(v) for v in spk_utts.values())
    print(f"[prep] 说话人 {len(spks)} 人（全量 218），匹配音频 {n_found} 句")
    if len(spks) < 196 or n_found < 79200:
        print("[prep] ⚠️ 数量偏少（正常约 218 人 / 88035 句）——数据可能不完整。")

    # ── 2) 按人切分 train / val ────────────────────────────────────────
    random.seed(1234)
    val_spks = set(random.sample(spks, min(args.val_spk, len(spks))))

    # ── 3) 音素化 + 重采样 + filelist ─────────────────────────────────
    load_pinyin_dict()
    pinyin_parser = Pinyin(MyConverter())

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    wavs_out = Path(args.wavs_out)
    wavs_out.mkdir(parents=True, exist_ok=True)

    train_rows, val_rows = [], []
    skipped_decode, skipped_text, skipped_dur = 0, 0, 0
    for spk in tqdm(spks, desc="预处理说话人", unit="spk"):
        for wav, text in spk_utts[spk]:
            try:
                phonemes = chinese_to_phonemes(pinyin_parser, text).split()
            except Exception:
                skipped_text += 1
                continue
            if phonemes and phonemes[-1] == "eos":
                phonemes = phonemes[1:-2]
            else:
                phonemes = phonemes[1:]
            if not (1 <= len(phonemes) <= 190):
                skipped_text += 1
                continue
            dst = wavs_out / spk / (wav.stem + ".wav")
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.is_file():
                if not resample_wav(wav, dst, args.sr):
                    skipped_decode += 1
                    continue
            try:
                info = sf.info(str(dst))
            except Exception:
                dst.unlink(missing_ok=True)
                skipped_decode += 1
                continue
            dur = info.frames / info.samplerate
            if not (args.min_s <= dur <= args.max_s):
                dst.unlink(missing_ok=True)
                skipped_dur += 1
                continue
            row = f"{dst.resolve()}|{spk2sid[spk]}|{' '.join(phonemes)}"
            (val_rows if spk in val_spks else train_rows).append(row)

    if not train_rows:
        print("[prep] 错误：没有产出任何训练条目，请检查丢弃统计与目录结构。")
        sys.exit(1)

    (out / "AISHELL-3_train.txt.cleaned").write_text(
        "\n".join(train_rows) + "\n", encoding="utf-8")
    (out / "AISHELL-3_val.txt.cleaned").write_text(
        "\n".join(val_rows) + "\n", encoding="utf-8")
    (out / "spk_map.json").write_text(
        json.dumps({"sr": args.sr, "spk2sid": spk2sid,
                    "n_speakers": len(spks),
                    "train_utts": len(train_rows), "val_utts": len(val_rows),
                    "skipped_decode": skipped_decode,
                    "skipped_text": skipped_text,
                    "skipped_dur": skipped_dur},
                   ensure_ascii=False, indent=2),
        encoding="utf-8")

    print(f"[prep] 完成：{len(spks)} 说话人 / train {len(train_rows)} 句 / val {len(val_rows)} 句")
    print(f"[prep] 丢弃：解码 {skipped_decode}、文本 {skipped_text}、时长 {skipped_dur}")
    print("[prep] 下一步：")
    print("  python check_env.py --prep")
    print("  python train_ms.py -c configs/aishell3_22050.json -m aishell3_22050")


if __name__ == "__main__":
    main()
