/**
 * 页面截图脚本：对全部路由页面逐一截图，供 UI 识图审计使用
 * 用法：node scripts/screenshot-pages.mjs [输出目录]
 */
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
import { join, resolve } from "node:path";

const BASE = "http://localhost:5180";
// 输出目录：默认 .screenshots/audit，可通过命令行参数覆盖
const outDir = resolve(process.cwd(), process.argv[2] ?? ".screenshots/audit");
mkdirSync(outDir, { recursive: true });

// 待截图页面清单（路由路径 -> 文件名）
const pages = [
  { path: "/", name: "home" },
  { path: "/wizard/offline", name: "wizard" },
  { path: "/training", name: "training" },
  { path: "/materials", name: "materials" },
  { path: "/voices", name: "voices" },
  { path: "/settings", name: "settings" },
];

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });

for (const p of pages) {
  await page.goto(BASE + p.path, { waitUntil: "networkidle" });
  // 等待字体、页面过渡（200ms）与卡片 stagger 入场（最长 6×55ms + 380ms）完全结束
  await page.waitForTimeout(1400);
  await page.screenshot({ path: join(outDir, `${p.name}.png`) });
  console.log(`OK ${p.name}`);
}

await browser.close();
console.log(`DONE -> ${outDir}`);
