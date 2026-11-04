/** 布局诊断脚本：输出各页面关键骨架元素的实际几何信息 */
import { chromium } from "playwright";

const BASE = "http://localhost:5180";
const pages = ["/", "/wizard/offline", "/training", "/materials", "/voices", "/settings"];

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });

for (const p of pages) {
  await page.goto(BASE + p, { waitUntil: "networkidle" });
  await page.waitForTimeout(600);
  const info = await page.evaluate(() => {
    const pick = (sel) => {
      const el = document.querySelector(sel);
      if (!el) return null;
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      return {
        x: Math.round(r.x), y: Math.round(r.y),
        w: Math.round(r.width), h: Math.round(r.height),
        bg: cs.backgroundColor, ov: `${cs.overflowX}/${cs.overflowY}`,
      };
    };
    // 右缘探针：视口右侧 12px 处最顶元素
    const probe = document.elementFromPoint(innerWidth - 12, 300);
    return {
      aside: pick("aside"),
      main: pick("main"),
      probeRight: probe ? `${probe.tagName}.${String(probe.className).slice(0, 60)}` : null,
      scrollW: document.documentElement.scrollWidth,
      clientW: document.documentElement.clientWidth,
    };
  });
  console.log(`\n=== ${p} ===`);
  console.log(JSON.stringify(info, null, 1));
}
await browser.close();
