/**
 * 安装日志解析器 验证脚本（v4.3）
 *
 * 用途：用**真实 uv/pip 输出样本**验证 `lib/installLog.ts` 的归约结果。
 * 为什么单独跑而不进单元测试框架：本项目前端暂无测试运行器（见 README「测试」行），
 * 引入 vitest 属独立决策；此处先用「可执行的断言脚本」达成同等保障，
 * 并与已有的 `verify-interactions.mjs` 保持同一形态（node 直跑 + 非零退出码）。
 *
 * 用法：node scripts/verify-install-log.mjs
 */
import { summarizeInstallLog, parseSize, isNoiseLine } from "../src/lib/installLog.ts";

let pass = 0;
let fail = 0;
function check(name, ok, detail = "") {
  if (ok) {
    pass += 1;
    console.log(`PASS  ${name}`);
  } else {
    fail += 1;
    console.log(`FAIL  ${name}${detail ? "  — " + detail : ""}`);
  }
}

// ── 体积解析 ──
check("parseSize 3.2GiB", parseSize("3.2GiB") === Math.round(3.2 * 1024 ** 3));
check("parseSize 5.3MiB", parseSize("5.3MiB") === Math.round(5.3 * 1024 ** 2));
check("parseSize 带空格 1.2 MB", parseSize("1.2 MB") === Math.round(1.2 * 1024 ** 2));
check("parseSize 无法识别返回 null", parseSize("abc") === null);
check("parseSize 空串返回 null", parseSize("") === null);

// ── 真实日志样本（取自用户报告的截图，torch 环境安装）──
const realLog = [
  "正在安装 PyTorch TTS 环境（IndexTTS-2.5）官方依赖（源码安装，首次较慢，已缓存的包不会重复下载）…",
  "Downloading pyicu (5.3MiB)",
  "Downloading tensorboard (5.3MiB)",
  "Downloading jedi (4.7MiB)",
  "Downloading torch (3.2GiB)",
  "Downloading torchaudio (4.5MiB)",
  "Built jieba==0.42.1",
  "Downloaded torchaudio",
  "Downloading g2p-en (3.0MiB)",
  "Built unidic-lite==1.0.8",
];

const s = summarizeInstallLog(realLog);

// 应识别出各下载项
const names = s.items.map((i) => i.name);
check("识别 pyicu", names.includes("pyicu"));
check("识别 torch", names.includes("torch"));
check("识别 torchaudio", names.includes("torchaudio"));
check("识别 tensorboard", names.includes("tensorboard"));

// 体积应被解析
const torch = s.items.find((i) => i.name === "torch");
check("torch 体积解析为 3.2GiB", torch?.size === "3.2GiB", `实际 ${torch?.size}`);
check(
  "torch 体积字节数正确",
  torch?.sizeBytes === Math.round(3.2 * 1024 ** 3),
  `实际 ${torch?.sizeBytes}`,
);

// torchaudio 出现在 Downloaded 中，状态应推进为 downloaded
const ta = s.items.find((i) => i.name === "torchaudio");
check("torchaudio 状态推进为 downloaded", ta?.status === "downloaded", `实际 ${ta?.status}`);

// jieba 只出现在 Built 中，应为 built
const jieba = s.items.find((i) => i.name === "jieba==0.42.1");
check("jieba 识别为 built", jieba?.status === "built", `实际 ${jieba?.status}`);

// torch 只有 Downloading（无 Downloaded），应为 downloading
check("torch 状态为 downloading", torch?.status === "downloading", `实际 ${torch?.status}`);

// 有进行中的项：uv 是**并行下载**，因此断言"数量"而非"某一项"
check("报告进行中项数 > 0", s.inProgressCount > 0, `inProgressCount=${s.inProgressCount}`);
check(
  "并行下载时 active 为 null（不谎称'正在下载某一项'）",
  s.active === null,
  `active=${s.active?.name}`,
);
check("进行中项数 = 5（pyicu/tensorboard/jedi/torch/g2p-en 均在下载中）",
  s.inProgressCount === 5, `实际 ${s.inProgressCount}`);
check("未全部完成", s.allDone === false);
check("总项数为 6（pyicu/tensorboard/jedi/torch/torchaudio/g2p-en + 2 built）",
  s.totalCount === 8, `实际 ${s.totalCount}`);

// ── 空日志 ──
const empty = summarizeInstallLog([]);
check("空日志 → 0 项", empty.totalCount === 0);
check("空日志 → allDone 为 false（不能把'没开始'当'已完成'）", empty.allDone === false);
check("空日志 → bytesPercent 为 null", empty.bytesPercent === null);

// ── 全部完成场景 ──
const doneLog = [
  "Downloading torch (3.2GiB)",
  "Downloaded torch",
  "Downloading pyicu (5.3MiB)",
  "Downloaded pyicu",
];
const ds = summarizeInstallLog(doneLog);
check("全部下载完成 → allDone", ds.allDone === true, `doneCount=${ds.doneCount}/${ds.totalCount}`);
check("全部完成 → bytesPercent 为 100", ds.bytesPercent === 100, `实际 ${ds.bytesPercent}`);
check("全部完成 → 无进行中项", ds.inProgressCount === 0, `实际 ${ds.inProgressCount}`);

// ── 单项进行中时应点名 ──
const oneRunning = summarizeInstallLog([
  "Downloading torch (3.2GiB)",
  "Downloaded pyicu",
  "Downloading pyicu (5.3MiB)",
]);
check(
  "恰好 1 项进行中时点名该项",
  oneRunning.inProgressCount === 1 && oneRunning.active?.name === "torch",
  `count=${oneRunning.inProgressCount} active=${oneRunning.active?.name}`,
);

// ── 体积不全时不臆造"体积百分比"，但可回退为"项数百分比" ──
const mixedLog = [
  "Downloading torch (3.2GiB)",
  "Downloaded torch",
  "Building wheel for tokenizer",
  "Built tokenizer",
];
const ms = summarizeInstallLog(mixedLog);
check(
  "项体积不全 → 标记为项数百分比（不谎称体积进度）",
  ms.percentByCount === true,
  `percentByCount=${ms.percentByCount}`,
);
check("该项数百分比数值正确（2 项全完成 → 100%）", ms.bytesPercent === 100, `实际 ${ms.bytesPercent}`);

// ── 失败行归因 ──
const failLog = [
  "Downloading torch (3.2GiB)",
  "error: Failed to download torch",
];
const fs = summarizeInstallLog(failLog);
const failedItem = fs.items.find((i) => i.status === "failed");
check("失败行被识别并归因到对应项", failedItem !== undefined);
check("失败项是 torch", failedItem?.name === "torch", `实际 ${failedItem?.name}`);

// ── 未知行原样保留，不丢弃 ──
const noiseLog = ["some totally unknown tool output", "another strange line"];
const ns = summarizeInstallLog(noiseLog);
check("未知行全部保留为 raw 项", ns.items.filter((i) => i.status === "raw").length === 2,
  `实际 ${ns.items.filter((i) => i.status === "raw").length}`);
check("raw 项不计入 totalCount（避免污染完成度）", ns.totalCount === 0, `实际 ${ns.totalCount}`);

// ── pip 瞬时进度帧不产生独立项 ──
const frameLog = [
  "Downloading torch-2.1.0.whl (2.1 GB)",
  "  50%|██████████          | 1.0/2.1 GB",
  "100%|████████████████████| 2.1/2.1 GB",
];
const ffs = summarizeInstallLog(frameLog);
check("pip 进度帧不产生独立项", ffs.totalCount === 1, `实际 ${ffs.totalCount}`);

// ── 已知清单预置待办项 ──
const withKnown = summarizeInstallLog([], { knownPackages: ["torch", "torchaudio", "numpy"] });
check("已知清单预置待办项", withKnown.totalCount === 3, `实际 ${withKnown.totalCount}`);
check("预置项状态为 pending", withKnown.items.every((i) => i.status === "pending"));

// ── 名称规范化：下划线与连字符视为同一项 ──
const normLog = ["Downloading g2p_en (3.0MiB)", "Downloaded g2p-en"];
const nls = summarizeInstallLog(normLog);
check("下划线/连字符名称归并为同一项", nls.totalCount === 1, `实际 ${nls.totalCount}`);
check("归并后状态推进为 downloaded", nls.items[0]?.status === "downloaded",
  `实际 ${nls.items[0]?.status}`);

// ── 状态不倒退：先 Downloaded 后又被 Downloading 提及 ──
const noRegress = summarizeInstallLog(["Downloaded torch", "Downloading torch (3.2GiB)"]);
const nrItem = noRegress.items.find((i) => i.name === "torch");
check(
  "状态不倒退（downloaded 优先于 downloading）",
  nrItem?.status === "downloaded",
  `实际 ${nrItem?.status}`,
);

// ── `Successfully installed` 是安装完成的权威信号 ──
// 回归防护：缺了这一行，安装成功时摘要会显示"完成 2/8 项"这种与事实不符的结果（实测踩到）
const successLog = [
  "Downloading torch (3.2GiB)",
  "Downloaded torch",
  "Downloading pyicu (5.3MiB)",
  "Downloaded pyicu",
  "Installing collected packages: pyicu, torch",
  "Successfully installed pyicu-2.14 torch-2.1.0",
];
const sl = summarizeInstallLog(successLog);
check(
  "Successfully installed 推送项为 installed",
  sl.items.every((i) => i.status === "installed"),
  sl.items.map((i) => `${i.name}=${i.status}`).join(", "),
);
check("成功后全部完成 → allDone", sl.allDone === true, `doneCount=${sl.doneCount}/${sl.totalCount}`);
check("成功后 bytesPercent 为 100", sl.bytesPercent === 100, `实际 ${sl.bytesPercent}`);

// 回归防护：`Successfully installed` 只点名部分包时，
// 当时所有 installing 项也应被推为 installed（否则摘要显示"完成 6/8 项"与事实不符）
const partialSuccess = summarizeInstallLog([
  "Downloading a (1MiB)",
  "Downloading b (1MiB)",
  "Downloading c (1MiB)",
  "Downloaded a",
  "Downloaded b",
  "Downloaded c",
  "Installing collected packages: a, b, c",
  "Successfully installed a-1.0", // 只点名了 a
]);
check(
  "Successfully installed 未点名的 installing 项也被推为 installed",
  partialSuccess.doneCount === partialSuccess.totalCount,
  `doneCount=${partialSuccess.doneCount}/${partialSuccess.totalCount}`,
);
check("上述场景 allDone 为 true", partialSuccess.allDone === true);

// 有源码构建项（无体积）时，用**项数**百分比回退（仍是真实进度）
const mixedPercent = summarizeInstallLog([
  "Downloading a (1MiB)",
  "Downloaded a",
  "Building wheel for b", // b 无下载体积，且**尚未**完成
]);
check(
  "体积数据不全时回退项数百分比",
  mixedPercent.percentByCount === true && mixedPercent.bytesPercent !== null,
  `percentByCount=${mixedPercent.percentByCount} percent=${mixedPercent.bytesPercent}`,
);
check(
  "项数百分比数值正确（1/2 → 50%）",
  mixedPercent.bytesPercent === 50,
  `实际 ${mixedPercent.bytesPercent}（done=${mixedPercent.doneCount}/${mixedPercent.totalCount}）`,
);

// 版本号后缀应被正确剥离（含连字符的包名不能被切坏）
const dashName = summarizeInstallLog([
  "Installing collected packages: torch-audio-helper",
  "Successfully installed torch-audio-helper-1.2.3",
]);
check(
  "带连字符的包名与版本号正确切分",
  dashName.items.length === 1,
  `实际 ${dashName.items.length} 项：${dashName.items.map((i) => i.name).join(", ")}`,
);

// ── 噪声行识别 ──
check("Resolved 行识别为噪声", isNoiseLine("Resolved 38 packages in 1.2s"));
check("Audited 行识别为噪声", isNoiseLine("Audited 40 packages in 0.3s"));
check("普通行不识别为噪声", !isNoiseLine("Downloading torch (3.2GiB)"));

console.log(`\n===== ${pass}/${pass + fail} 通过 =====`);
if (fail > 0) {
  console.log(`失败 ${fail} 项`);
  process.exitCode = 1;
}
