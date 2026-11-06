/**
 * InstallTaskList 视觉验证脚本（v4.3 新增 / v4.5 增加真实进度场景）
 *
 * 用途：注入**真实 uv 日志样本**到运行中的应用，截图确认四种状态下的渲染：
 *   1. 安装中-开始（真实进度 0%，字节明细为空）
 *   2. 安装中-下载中（**真实字节进度**：确定态进度条 + "X MiB / Y MiB" + 百分比）
 *   3. 安装完成（自动收起为摘要）
 *   4. 安装失败（失败项红色 + 摘要措辞）
 *
 * 为什么用注入而不是改 Rust 侧 mock：本项目的硬约定是"不做假"——
 * 生产代码里不塞演示数据。验证所需的假数据只存在于这个一次性脚本中。
 *
 * 前置：`npx vite` 已在 :5180 运行。
 * 用法：node scripts/verify-install-ui.mjs [输出目录]
 */
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
import { join, resolve } from "node:path";

const BASE = "http://localhost:5180";
const outDir = resolve(process.cwd(), process.argv[2] ?? ".screenshots/install-ui");
mkdirSync(outDir, { recursive: true });

/**
 * 真实日志样本 + **与之严格同步的真实字节进度**。
 *
 * 字节数据取自 uv 0.12.24 的实测捕获（examples/uv_progress_probe.rs），
 * 不是编造的：6 个包的目标体积之和恰为 78 957 771 字节（75.3 MiB），
 * `Downloaded` 的到达顺序也按实测还原。日志与字节必须**同步推进**，
 * 否则会造出"已完成 6/6 项但进度 40%"这种现实中不存在的画面。
 */
const TOTAL_BYTES = 78_957_771; // 6 个包体积之和（实测）

/** 真实日志样本（取自用户报告的截图，另补上里程碑阶段行） */
const REAL_LOG = [
  "未启用代理，直连（优先国内镜像）",
  "正在下载 uv 组件…",
  "uv 已下载（15236317 字节）",
  "正在解压 uv 组件…",
  "正在下载自带 Python 3.10…",
  "Python 3.10 已就绪",
  "正在下载引擎源码…",
  "引擎源码已解压",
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

const browser = await chromium.launch();

/**
 * 注入状态并截图。
 * @param {string} name 文件名
 * @param {object} state 要写入 store 的运行时状态
 */
async function shoot(name, state) {
  const page = await browser.newPage({
    viewport: { width: 1440, height: 1200 },
    deviceScaleFactor: 2,
  });
  await page.goto(BASE + "/settings", { waitUntil: "networkidle" });
  await page.waitForTimeout(500);

  // 通过 __vue_app__ 拿到 Pinia 实例，直接写 store（详见下方说明）
  const ok = await page.evaluate((s) => {
    const app = document.querySelector("#app");
    if (!app || !app.__vue_app__) return false;
    // Pinia 实例通过 app._context.provides 暴露（symbol key）
    const provides = app.__vue_app__._context.provides;
    let pinia = null;
    for (const k of Reflect.ownKeys(provides)) {
      const v = provides[k];
      if (v && typeof v === "object" && v._s instanceof Map) {
        pinia = v;
        break;
      }
    }
    if (!pinia) return false;
    const store = pinia._s.get("app");
    if (!store) return false;

    store.runtimeLogs = s.logs;
    store.runtimeInstalling = s.installing;
    store.runtimeSucceeded = s.succeeded;
    store.runtimeStage = s.stage ?? "";
    store.runtimePercent = s.percent ?? 0;
    store.runtimeBytes = s.bytes ?? null;
    return true;
  }, state);

  if (!ok) {
    console.log(`WARN  无法注入状态（${name}）—— 截图可能不含目标内容`);
  }

  await page.waitForTimeout(900);
  // 滚动到安装面板
  await page.evaluate(() => {
    const el = document.querySelector('[aria-label="安装任务列表"]');
    (el ?? document.querySelector("main"))?.scrollIntoView({ block: "center" });
  });
  await page.waitForTimeout(400);
  await page.screenshot({ path: join(outDir, `${name}.png`) });
  console.log(`OK  ${name}`);
  await page.close();
}

// 1) 安装中-开始：真实进度 0%，还没有任何包下载完
await shoot("installing-start", {
  logs: REAL_LOG,
  installing: true,
  succeeded: true,
  stage: "正在下载依赖包…",
  percent: 0,
  bytes: { downloaded: 0, total: TOTAL_BYTES },
});

// 2) 安装中-下载中：真实字节进度（这是用户报告的"没有实际进度"场景的修复效果）
await shoot("installing-progress", {
  logs: [
    ...REAL_LOG,
    "Downloading scipy (34.9MiB)",
    "Downloading numpy (12.0MiB)",
    "Downloading pandas (10.2MiB)",
    "Downloading matplotlib (8.9MiB)",
    "Downloading fonttools (2.4MiB)",
    "Downloading pillow (6.9MiB)",
    " Downloaded fonttools",
    " Downloaded pillow",
    " Downloaded matplotlib",
    " Downloaded numpy",
  ],
  installing: true,
  succeeded: true,
  stage: "正在下载依赖包…",
  percent: 53.7,
  bytes: { downloaded: 42_362_469, total: TOTAL_BYTES },
});

// 3) 安装完成：自动收起为摘要
const DONE_LOG = [
  ...REAL_LOG,
  "Downloaded pyicu",
  "Downloaded tensorboard",
  "Downloaded jedi",
  "Downloaded torch",
  "Downloaded g2p-en",
  "Installing collected packages: pyicu, tensorboard, jedi, torch, torchaudio, g2p-en",
  "Successfully installed jedi-0.19.1 pyicu-2.14 torch-2.1.0 torchaudio-2.1.0",
  "环境已就绪，可以开始合成",
];
await shoot("done", {
  logs: DONE_LOG,
  installing: false,
  succeeded: true,
  stage: "运行环境已就绪",
  percent: 100,
  bytes: { downloaded: TOTAL_BYTES, total: TOTAL_BYTES },
});

// 4) 安装失败
await shoot("failed", {
  logs: [
    "Downloading torch (3.2GiB)",
    "error: Failed to download torch: connection reset by peer",
  ],
  installing: false,
  succeeded: false,
  stage: "CUDA 版 PyTorch 安装失败",
  percent: 0,
  bytes: { downloaded: 0, total: 3_435_973_836 },
});

await browser.close();
console.log(`DONE -> ${outDir}`);
