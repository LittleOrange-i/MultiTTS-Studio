"""公共工具：JSONL 进度协议、外部工具定位、哈希。

所有子进程输出都走 stdout 的 **一行一个 JSON**，Rust 侧逐行解析后转成 Tauri Channel 事件。
日志一律走 stderr，避免污染协议流。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

_FFMPEG_CANDIDATES = [
    "MTTS_FFMPEG",
    "ffmpeg",
    "C:/Users/LY/Desktop/LosslessCut-win-x64/resources/ffmpeg.exe",
    "C:/Users/LY/AppData/Roaming/bilibili/ffmpeg/ffmpeg.exe",
    "C:/Users/LY/Desktop/Topaz Video AI/App/Topaz Video AI/ffmpeg.exe",
]


def emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
    sys.stdout.flush()


# ── 分阶段加权总进度（2026-11-21「进度不真实」修复）──────────────────
# 旧协议里 progress.percent 是「当前阶段内部」的百分比：语料合成冲到 100% 后
# 微调又从 0% 开始，导出/回验阶段干脆停在半路不动 —— 用户看到"进度完成了
# 怎么后面还有一段"，或以为卡死。这里引入每模式的阶段权重表 + era（纪元）模型：
# * stage() 切换阶段并累计已完成权重，事件附带 stage_index/stage_total；
# * progress() 把「阶段内百分比」自动折算成**全程单调**的总百分比，
#   同时携带 stage_percent（本阶段内百分比）供前端分区展示；
# * 阶段重入（交付态不达标 → 续训 → 再导出）会开启新 era：把当前总百分比
#   封账为基线，后续工作映射到剩余区间 —— 总进度绝不回退、也绝不会在
#   还有工作未做时提前顶到 100%。
# 阶段上下文为空（试听/合成等非构建流程）时行为与旧协议完全一致。
_STAGE_PLANS: dict[str, list[tuple[str, float]]] = {
    # 权重只是相对占比（归一化在折算时进行，总和不必为 100）
    "finetune": [("probe", 2), ("source", 18), ("encoder", 2), ("bank", 6),
                 ("dataset", 3), ("finetune", 55), ("export", 4), ("verify", 10)],
    "match": [("probe", 2), ("source", 18), ("encoder", 2), ("bank", 10),
              ("bake", 8), ("verify", 10)],
    "adapt": [("probe", 2), ("source", 14), ("encoder", 2), ("bank", 8),
              ("optimize", 60), ("bake", 4), ("verify", 10)],
}
_STAGE_STATE: dict[str, Any] = {
    "plan": [],         # 当前模式的全量阶段计划 [[name, weight], ...]
    "current": None,    # 当前阶段名
    "era_order": [],    # 本 era 已封账的阶段顺序
    "era_done": 0.0,    # 本 era 已封账权重
    "banked_pct": 0.0,  # era 基线（重入时封账的全程百分比）
    "seen": set(),      # 历史上出现过的阶段（跨 era）—— era 分母只算未跑过的计划阶段
}


def reset_stage_progress(mode: str | None = None) -> None:
    """构建开始时调用：按构建模式装载阶段计划，清零累计状态。

    引擎进程一次只跑一场构建，全局状态是安全的；但仍显式 reset，
    避免同一进程内连续两次 run_build（未来可能的批处理）互相污染。
    """
    _STAGE_STATE["plan"] = [list(p) for p in _STAGE_PLANS.get(mode or "", [])]
    _STAGE_STATE["current"] = None
    _STAGE_STATE["era_order"] = []
    _STAGE_STATE["era_done"] = 0.0
    _STAGE_STATE["banked_pct"] = 0.0
    _STAGE_STATE["seen"] = set()


def _plan_weight(name: str) -> float:
    """阶段权重；未列入计划的阶段兜底 2，并动态补进计划（分母同步生长）。"""
    for row in _STAGE_STATE["plan"]:
        if row[0] == name:
            return float(row[1])
    _STAGE_STATE["plan"].append([name, 2])
    return 2.0


def _era_overall(fraction: float) -> tuple[float, int, int]:
    """折算全程总百分比（0~100）与「阶段 N/M」序号。

    `fraction` 是当前阶段内的完成度（0~1）。era 分母 = 本 era 已封账阶段 +
    当前阶段 + 计划中**尚未跑过**的阶段 —— 尾部工作永远占有一段可见区间
    （不会在还有回验/组包时提前显示 100%），而上一 era 已跑过的阶段
    （续训场景）不再重复占权重。
    """
    st = _STAGE_STATE
    cur = st["current"]
    # era 全量阶段集合：本 era 已封账 + 当前 + 计划里还没跑过的
    names: list[str] = list(st["era_order"])
    if cur and cur not in names:
        names.append(cur)
    for row in st["plan"]:
        if row[0] not in names and row[0] not in st["seen"]:
            names.append(row[0])
    total_w = sum(_plan_weight(n) for n in names) or 1.0
    # 当前阶段若已在本 era 封账名单里（重入封账时刻），其权重已在 era_done
    # 内 —— 不再加 cur_w，避免同一阶段被计两次
    cur_w = _plan_weight(cur) if (cur and cur not in st["era_order"]) else 0.0
    frac = (st["era_done"] + cur_w * min(max(fraction, 0.0), 1.0)) / total_w
    frac = min(max(frac, 0.0), 1.0)
    overall = st["banked_pct"] + (100.0 - st["banked_pct"]) * frac
    idx = names.index(cur) + 1 if cur in names else 0
    return round(overall, 1), idx, len(names)


def stage(name: str, message: str, **extra: Any) -> None:
    st = _STAGE_STATE
    # 上一个未封账的阶段权重落账
    if st["current"] and st["current"] not in st["era_order"]:
        st["era_order"].append(st["current"])
        st["era_done"] += _plan_weight(st["current"])
    # 阶段重入（导出 → 续训 → 再导出）：该阶段此前跑过（本 era 已封账，
    # 或更早 era 出现过）→ 封账当前总百分比为新 era 基线。
    # 当前阶段（如 export）已完成，按 frac=1 计入后再封账。
    if (name in st["era_order"]) or (name in st["seen"]):
        st["era_done"] = sum(_plan_weight(n) for n in st["era_order"])
        st["banked_pct"] = _era_overall(1.0)[0]
        st["era_order"] = []
        st["era_done"] = 0.0
    st["current"] = name
    st["seen"].add(name)
    overall, idx, tot = _era_overall(0.0)
    emit({"type": "stage", "stage": name, "message": message,
          "stage_index": idx, "stage_total": tot,
          "percent": overall, **extra})


def progress(done: int, total: int, message: str = "", **extra: Any) -> None:
    total = max(1, int(total))
    # 调用方显式传 percent=（如语料合成的句内平滑百分比）时，优先作为
    # 「阶段内百分比」参与折算；无阶段上下文时保持旧语义（直接覆盖）。
    override = extra.pop("percent", None)
    if not _STAGE_STATE["current"]:
        emit({
            "type": "progress",
            "done": int(done),
            "total": total,
            "percent": round(float(override) if override is not None
                             else 100.0 * done / total, 1),
            "message": message,
            **extra,
        })
        return
    fraction = (float(override) / 100.0) if override is not None else done / total
    overall, idx, tot = _era_overall(fraction)
    emit({
        "type": "progress",
        "done": int(done),
        "total": total,
        "percent": overall,
        "stage_index": idx,
        "stage_total": tot,
        "stage_percent": round(min(max(fraction, 0.0), 1.0) * 100.0, 1),
        "message": message,
        **extra,
    })


def log(level: str, message: str, **extra: Any) -> None:
    emit({"type": "log", "level": level, "message": message, **extra})


# ── 中文文本归一化与 CER（build.py 与 finetune.py 共用的比对口径）────────
# 原先只在 build.py 里定义；可懂度探针下沉到 finetune.py 后需要同一套口径，
# 移到公共工具层避免两处定义漂移（口径变了必须两边同时生效）。
import re as _re

_RE_NON_CJK = _re.compile(r"[^\u4e00-\u9fff]")
# 数字读法在 ASR 输出里常变成阿拉伯数字（"二零二六年"→"2026年"），读法不唯一；
# 比较前统一剔除中文数字字符。
_RE_CN_NUM = _re.compile(r"[零〇一二三四五六七八九十百千万亿两]")


def norm_zh(s: str) -> str:
    """只保留通用汉字并剔除中文数字（内容比对的归一化口径）。"""
    return _RE_CN_NUM.sub("", _RE_NON_CJK.sub("", s or ""))


def cer(hyp: str, ref: str) -> float:
    """字符错误率 = 编辑距离 / 参考长度（ref 为参考文本）。"""
    if not ref:
        return 0.0
    if not hyp:
        return 1.0
    prev = list(range(len(ref) + 1))
    for i, ca in enumerate(hyp, 1):
        cur = [i]
        for j, cb in enumerate(ref, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] / len(ref)


def done(**payload: Any) -> None:
    emit({"type": "done", **payload})


# ── 中文数字/符号转写（P1 复审：降低 OOV 整条丢弃）──────────────────────
# ASR 常把音频里念的「三件」转成「3件」，而底模 lexicon 只有汉字词条 ——
# 一条含阿拉伯数字的语料会在 OOV 门前被整条丢掉（音频说的是汉字、文本却
# 进不了音素化）。这里做**保守**的数字→汉字转写，只处理不会歧义的形态：
# 年份式逐位读（2016年）、一般整数（万进制）、小数（点）、百分号。
# 英文字母不做转写：melо 系 lexicon 本就带英文词条，aishell3 系丢英文字母
# 的行为与端侧一致，强行音译反而制造音素/音频错位。
_CN_DIGITS = "零一二三四五六七八九"
_UNITS = ["", "十", "百", "千"]
_BIG_UNITS = ["", "万", "亿"]
_NUM_RE = _re.compile(r"\d+(?:\.\d+)?%?|\d+")


def _int_to_cn(n: int) -> str:
    """整数 → 中文读法（万进制分组，高→低）。

    组内：千/百/十 + 数字，「10~19」读「十X」不读「一十X」，组内零插一个；
    组间：当前组值 < 1000 且前面已有更高组时补一个「零」（一亿零三十），
    全零组不发声（100000030 → 一亿零三十）。
    """
    if n == 0:
        return "零"
    if n < 0:
        return "负" + _int_to_cn(-n)

    def four(q: int) -> str:
        s = ""
        zero = False
        for ui in (3, 2, 1, 0):
            d = (q // 10 ** ui) % 10
            if d == 0:
                if s:
                    zero = True
                continue
            if zero and s:
                s += "零"
            zero = False
            s += _CN_DIGITS[d] + _UNITS[ui]
        if s.startswith("一十"):
            s = s[1:]
        return s

    groups: list[int] = []
    while n > 0:
        groups.append(n % 10000)
        n //= 10000
    out = ""
    for gi in range(len(groups) - 1, -1, -1):
        g = groups[gi]
        if g == 0:
            continue
        seg = four(g)
        if gi > 0:
            seg += _BIG_UNITS[gi]
        if out and g < 1000:
            seg = "零" + seg
        out += seg
    return out or "零"


def _match_to_cn(m: "_re.Match") -> str:
    s = m.group(0)
    if s.endswith("%"):
        body = s[:-1]
        if "." in body:
            ip, dp = body.split(".", 1)
            tail = "".join(_CN_DIGITS[int(c)] if c.isdigit() else c for c in dp)
            return f"百分之{_int_to_cn(int(ip))}点{tail}"
        return f"百分之{_int_to_cn(int(body))}"
    if "." in s:
        ip, dp = s.split(".", 1)
        tail = "".join(_CN_DIGITS[int(c)] if c.isdigit() else c for c in dp)
        return f"{_int_to_cn(int(ip))}点{tail}"
    # 「年份式」：4 位数字紧跟「年」，按逐位读（2026 → 二零二六）
    try:
        n = int(s)
    except ValueError:
        return s
    if len(s) == 4 and n >= 1000:
        return "".join(_CN_DIGITS[int(c)] for c in s)
    return _int_to_cn(n)


def normalize_cn_numbers(text: str) -> str:
    """把阿拉伯数字/百分号转成中文读法（微调语料文本口径，P1 复审）。

    只在**训练语料文本**上使用：合成/交付前端的文本契约必须与端侧一致，
    不能动。目标：ASR 转写出的「3件」「2026年」「50%」能过 lexicon 的
    OOV 门，音频内容（念的是汉字）与音素序列重新对齐。
    """
    if not text:
        return text
    return _NUM_RE.sub(_match_to_cn, text)


def fail(message: str, **extra: Any) -> None:
    emit({"type": "error", "message": message, **extra})


def warn_stderr(message: str) -> None:
    sys.stderr.write(str(message) + "\n")
    sys.stderr.flush()


def find_ffmpeg() -> str:
    for candidate in _FFMPEG_CANDIDATES:
        if candidate.startswith("MTTS_"):
            v = os.environ.get(candidate)
            if v and Path(v).is_file():
                return v
            continue
        if "/" in candidate or "\\" in candidate:
            if Path(candidate).is_file():
                return candidate
        else:
            found = shutil.which(candidate)
            if found:
                return found
    raise RuntimeError(
        "找不到 ffmpeg。请设置环境变量 MTTS_FFMPEG 指向 ffmpeg.exe，或安装 ffmpeg 到 PATH。"
    )


def run(cmd: list[str], *, capture: bool = True, check: bool = True, text: bool = False):
    """运行外部命令，Windows 下隐藏控制台窗口。"""
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        cmd,
        capture_output=capture,
        check=check,
        text=text,
        creationflags=creationflags,
    )


def sha256_file(path: str | Path, limit: int | None = None) -> str:
    """流式计算文件哈希（用于缓存键）。

    默认全文件；`limit` 仅用于确实只需要头部特征且能接受碰撞风险的场景。
    旧实现只读头 1MB，模型中部权重变化而大小不变时会错误复用旧声纹库。
    """
    h = hashlib.sha256()
    remaining = limit
    with open(path, "rb") as f:
        while remaining is None or remaining > 0:
            n = 1 << 20 if remaining is None else min(1 << 20, remaining)
            chunk = f.read(n)
            if not chunk:
                break
            h.update(chunk)
            if remaining is not None:
                remaining -= len(chunk)
    h.update(str(Path(path).stat().st_size).encode())
    return h.hexdigest()[:24]


def as_path(value: str | Path | None) -> Path | None:
    if value is None or value == "":
        return None
    return Path(str(value)).expanduser()
