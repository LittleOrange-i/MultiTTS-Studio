/**
 * 页面截图脚本：对全部路由页面逐一截图，供 UI 识图审计使用。
 * v3.0：新增多分辨率支持（桌面/平板/移动），用于验证响应式布局。
 *
 * 用法：
 *   node scripts/screenshot-pages.mjs [输出目录] [--all-sizes]
 *   - 默认仅截 1440×900
 *   - --all-sizes 额外截 834（平板）与 390（移动）
 */
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
import { join, resolve } from "node:path";

const BASE = "http://localhost:5180";
const args = process.argv.slice(2);
const allSizes = args.includes("--all-sizes");
const outDir = resolve(process.cwd(), args.find((a) => !a.startsWith("--")) ?? ".screenshots/audit");
mkdirSync(outDir, { recursive: true });

// 待截图页面清单（路由路径 -> 文件名）。
// 旧「离线语音包」向导已下线（2026-11-07），向导页以 /wizard/gsv 为代表。
const pages = [
  { path: "/", name: "home" },
  { path: "/wizard/gsv", name: "wizard" },
  { path: "/training", name: "training" },
  { path: "/materials", name: "materials" },
  { path: "/voices", name: "voices" },
  { path: "/proxy", name: "proxy" },
  { path: "/settings", name: "settings" },
];

// 视口档位：桌面 / 平板 / 移动
const viewports = allSizes
  ? [
      { label: "desktop", width: 1440, height: 900 },
      { label: "tablet", width: 834, height: 1112 },
      { label: "mobile", width: 390, height: 844 },
    ]
  : [{ label: "", width: 1440, height: 900 }];

const browser = await chromium.launch();

for (const vp of viewports) {
  const page = await browser.newPage({
    viewport: { width: vp.width, height: vp.height },
    deviceScaleFactor: 2,
  });

  for (const p of pages) {
    await page.goto(BASE + p.path, { waitUntil: "networkidle" });
    // 等待字体、页面过渡（200ms）与卡片 stagger 入场完全结束
    await page.waitForTimeout(1400);

    // 检测横向溢出（响应式最常见缺陷）
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    if (overflow > 1) {
      console.warn(`  ⚠ ${p.name}${vp.label ? "(" + vp.label + ")" : ""} 横向溢出 ${overflow}px`);
    }

    const suffix = vp.label ? `-${vp.label}` : "";
    await page.screenshot({ path: join(outDir, `${p.name}${suffix}.png`) });
    console.log(`OK ${p.name}${suffix}`);
  }

  await page.close();
}

await browser.close();
console.log(`DONE -> ${outDir}`);
