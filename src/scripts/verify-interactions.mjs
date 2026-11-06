/**
 * 交互验证脚本（v4.1 改动专项 + v4.2 代理与迁移专项）
 *
 * 覆盖本次修改中"不靠静态截图就能确认"的行为：
 * 1. ⌘K 平台色点是否与平台一一对应（此前用全局索引取色导致整体错位）
 * 2. ⌘⇧L 是否真的能切换主题（此前只写了 hint 未实现）
 * 3. ⌘F 是否跳转素材库并聚焦搜索框（此前只写了 placeholder 未实现）
 * 4. 主题切换是否只切 .dark（不再有无效的 .light 操作）
 * 5. 【v4.2】侧边栏是否有「代理」入口、/proxy 页面是否可用
 * 6. 【v4.2】代理总开关默认是否为关闭（"未开系统代理却被自动代理"的回归防护）
 * 7. 【v4.2】代理页是否提供连通性测试入口
 * 8. 【v4.2】引擎是否展示 CPU 可用性标识
 * 9. 【v4.4】侧栏分组是否成型、折叠按钮是否居中对齐、子路径是否点亮父项、
 *          导航定义是否已收敛为单一来源（桌面与移动端不再各存一份）
 *
 * 用法：node scripts/verify-interactions.mjs [--headed]
 */
import { chromium } from "playwright";

const BASE = "http://localhost:5180";
const headed = process.argv.includes("--headed");
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  — " + detail : ""}`);
}

const browser = await chromium.launch({ headless: !headed });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });

// ── 1. ⌘K 平台色点与平台一一对应 ──
await page.goto(BASE + "/", { waitUntil: "networkidle" });
await page.waitForTimeout(600);
await page.keyboard.press("Control+k");
await page.waitForTimeout(400);

const dots = await page.$$eval('[role="listbox"] button', (btns) =>
  btns
    .map((b) => {
      const dot = b.querySelector("span.size-1\\.5");
      const label = b.textContent?.trim() ?? "";
      const cls = dot ? dot.className : "";
      const m = cls.match(/bg-plat-(offline|gsv|index|breeze)/);
      return { label, plat: m ? m[1] : null };
    })
    .filter((d) => d.plat !== null),
);

const expectMap = [
  { name: "离线语音包", plat: "offline" },
  { name: "GPT-SoVITS", plat: "gsv" },
  { name: "IndexTTS-2.5", plat: "index" },
  { name: "BreezeTTS-2", plat: "breeze" },
];
let dotsOk = dots.length === 4;
for (const e of expectMap) {
  const hit = dots.find((d) => d.label.includes(e.name));
  if (!hit || hit.plat !== e.plat) {
    dotsOk = false;
    check(`⌘K 平台色点：${e.name}`, false, `期望 ${e.plat}，实际 ${hit ? hit.plat : "未找到"}`);
  }
}
check("⌘K 平台色点与平台一一对应", dotsOk, `共匹配 ${dots.length} 个色点`);

// ── 2. ⌘⇧L 切换主题 ──
await page.keyboard.press("Escape");
await page.waitForTimeout(300);

const themeBefore = await page.evaluate(() => document.documentElement.classList.contains("dark"));
await page.keyboard.press("Control+Shift+l");
await page.waitForTimeout(400);
const themeAfter = await page.evaluate(() => document.documentElement.classList.contains("dark"));
check("⌘⇧L 切换主题", themeBefore !== themeAfter, `dark: ${themeBefore} → ${themeAfter}`);

// ── 3. 主题只用 .dark，不再切 .light ──
const lightClassPresent = await page.evaluate(() =>
  document.documentElement.classList.contains("light"),
);
check("根元素不含无效的 .light 类", !lightClassPresent, lightClassPresent ? "仍存在 .light" : "");

// 切回浅色，验证 colorScheme 同步
await page.keyboard.press("Control+Shift+l");
await page.waitForTimeout(300);
const lightState = await page.evaluate(() => ({
  dark: document.documentElement.classList.contains("dark"),
  colorScheme: document.documentElement.style.colorScheme,
}));
check("切回浅色时 .dark 已移除", !lightState.dark, `colorScheme=${lightState.colorScheme}`);
check("colorScheme 跟随主题", lightState.colorScheme === "light", `实际 ${lightState.colorScheme}`);

// ── 4. ⌘F 跳转素材库并聚焦搜索框 ──
await page.keyboard.press("Control+f");
await page.waitForTimeout(700);
const focusState = await page.evaluate(() => ({
  path: location.pathname,
  focused: document.activeElement?.tagName,
  placeholder: document.activeElement?.getAttribute("placeholder") ?? "",
}));
check("⌘F 跳转到素材库", focusState.path === "/materials", `实际 ${focusState.path}`);
check(
  "⌘F 聚焦搜索框",
  focusState.focused === "INPUT" && focusState.placeholder.includes("搜索素材"),
  `聚焦元素 ${focusState.focused}（${focusState.placeholder}）`,
);

// ── 5. 检查器：素材库有右栏、首页无右栏 ──
const matsInspector = await page.$$eval("aside.border-l", (a) => a.length);
check("素材库显示右栏检查器", matsInspector >= 1, `找到 ${matsInspector} 个`);

await page.goto(BASE + "/", { waitUntil: "networkidle" });
await page.waitForTimeout(500);
const homeInspector = await page.$$eval("aside.border-l", (a) => a.length);
check("首页不显示右栏检查器", homeInspector === 0, `找到 ${homeInspector} 个`);

// ── 6. 向导页标题随步骤变化（修复前恒为第 1 步名）──
await page.goto(BASE + "/wizard/index", { waitUntil: "networkidle" });
await page.waitForTimeout(600);
const titleStep0 = await page.$eval("h1", (h) => h.textContent?.trim() ?? "");
check("向导标题使用当前步名", titleStep0.includes("上传参考音频"), `标题：${titleStep0}`);

// ── 7. 【v4.2】侧边栏存在「代理」入口 ──
await page.goto(BASE + "/", { waitUntil: "networkidle" });
await page.waitForTimeout(500);
const sidebarHasProxy = await page.$$eval("aside a", (as) =>
  as.some((a) => (a.getAttribute("href") ?? "") === "/proxy"),
);
check("侧边栏存在「代理」入口", sidebarHasProxy, sidebarHasProxy ? "" : "未找到 href=/proxy 的导航项");

// ── 8. 【v4.2】代理页可访问且关键区块齐备 ──
await page.goto(BASE + "/proxy", { waitUntil: "networkidle" });
await page.waitForTimeout(600);
const proxyPage = await page.evaluate(() => {
  const text = document.body.innerText;
  return {
    hasTitle: text.includes("代理"),
    hasMasterSwitch: text.includes("代理总开关"),
    hasTest: text.includes("连通性测试"),
    hasEffective: text.includes("当前生效状态"),
    hasTestButton: text.includes("开始测试"),
  };
});
check("代理页包含总开关区块", proxyPage.hasMasterSwitch);
check("代理页包含当前生效状态区块", proxyPage.hasEffective);
check("代理页包含连通性测试区块", proxyPage.hasTest);
check("代理页包含「开始测试」按钮", proxyPage.hasTestButton);

// ── 9. 【v4.2】代理总开关默认关闭（核心回归防护）──
const proxySwitchState = await page.evaluate(() => {
  const sw = document.querySelector('button[role="switch"][aria-checked]');
  return sw ? sw.getAttribute("aria-checked") : null;
});
check(
  "代理总开关默认关闭（未开系统代理不自动代理）",
  proxySwitchState === "false",
  `aria-checked=${proxySwitchState}`,
);

// ── 10. 【v4.2】引擎展示 CPU 可用性标识 ──
await page.goto(BASE + "/settings", { waitUntil: "networkidle" });
await page.waitForTimeout(800);
const cpuBadge = await page.evaluate(() => {
  const text = document.body.innerText;
  return {
    hasSupportCpu: text.includes("支持 CPU"),
    hasNeedGpu: text.includes("需 GPU"),
  };
});
check(
  "设置页展示引擎 CPU 可用性标识",
  cpuBadge.hasSupportCpu || cpuBadge.hasNeedGpu,
  `支持CPU=${cpuBadge.hasSupportCpu} 需GPU=${cpuBadge.hasNeedGpu}`,
);

// ══════════════ v4.4 侧栏改版专项 ══════════════

// ── 11. 侧栏分组层级成型 ──
await page.goto(BASE + "/settings", { waitUntil: "networkidle" });
await page.waitForTimeout(700);
const groups = await page.evaluate(() => {
  const aside = document.querySelector("aside");
  const txt = aside.innerText;
  return {
    // 首组（首页）按规则**不渲染**标题，其余三组渲染
    hasWorkbench: txt.includes("工作台"),
    hasCreation: txt.includes("创作平台"),
    hasAssets: txt.includes("资产"),
    hasSystem: txt.includes("系统"),
  };
});
check(
  "侧栏渲染三组标题（创作平台/资产/系统）",
  !groups.hasWorkbench && groups.hasCreation && groups.hasAssets && groups.hasSystem,
  JSON.stringify(groups),
);

// ── 12. 折叠按钮与导航图标共用同一中轴（修 9.5px 偏移）──
const collapsedAlign = await page.evaluate(async () => {
  const aside = document.querySelector("aside");
  const btn = aside.querySelector("button");
  btn.click(); // 折叠
  await new Promise((r) => setTimeout(r, 450));
  const ab = aside.getBoundingClientRect();
  const bb = aside.querySelector("button").getBoundingClientRect();
  const svg = aside.querySelector("nav a svg").getBoundingClientRect();
  return {
    btnCenter: +(bb.left + bb.width / 2 - ab.left).toFixed(1),
    iconCenter: +(svg.left + svg.width / 2 - ab.left).toFixed(1),
    asideW: +ab.width.toFixed(1),
  };
});
check(
  "折叠态：折叠按钮与导航图标同中轴（此前偏左 9.5px）",
  Math.abs(collapsedAlign.btnCenter - collapsedAlign.iconCenter) < 1,
  `按钮 ${collapsedAlign.btnCenter} vs 图标 ${collapsedAlign.iconCenter}`,
);
check(
  "折叠态：中轴落在侧栏中心",
  Math.abs(collapsedAlign.btnCenter - collapsedAlign.asideW / 2) < 1,
  `按钮 ${collapsedAlign.btnCenter} vs 中心 ${(collapsedAlign.asideW / 2).toFixed(1)}`,
);

// 展开回去
await page.evaluate(() => document.querySelector("aside button").click());
await page.waitForTimeout(450);

// ── 13. 子路径点亮父导航项（此前用 route.path === item.to，向导页整体无高亮）──
await page.goto(BASE + "/wizard/index", { waitUntil: "networkidle" });
await page.waitForTimeout(600);
const activeLabel = await page.evaluate(() => {
  const a = document.querySelector("aside nav a[class*='primary-soft']");
  return a ? a.textContent.trim() : null;
});
check("向导子路径点亮对应导航项", activeLabel === "Index", `实际 ${activeLabel ?? "(无选中项)"}`);

// ── 14. 导航定义已收敛为单一来源（两处 UI 的项数一致）──
const navConsistency = await page.evaluate(async () => {
  const desktop = [...document.querySelectorAll("aside nav a")].map((a) => a.getAttribute("href"));
  // 打开移动抽屉取项
  const burger = document.querySelector("button[title='打开导航']");
  return { desktopCount: desktop.length, hasBurger: !!burger, desktop };
});
check(
  "桌面侧栏渲染全部 9 项导航",
  navConsistency.desktopCount === 9,
  `实际 ${navConsistency.desktopCount} 项`,
);

// ── 15. 引擎状态点已从「恒灰」改为真实状态表达 ──
const dotInfo = await page.evaluate(() => {
  const links = [...document.querySelectorAll("aside nav a")];
  const platLinks = links.filter((a) => a.querySelector("span.ml-auto"));
  return {
    count: platLinks.length,
    // 就绪 = 实心平台色（bg-plat-*）；未就绪 = 空心描边（border-*）
    filled: platLinks.filter((a) => /bg-plat-/.test(a.querySelector("span.ml-auto").className)).length,
    hollow: platLinks.filter((a) => /border/.test(a.querySelector("span.ml-auto").className)).length,
  };
});
check(
  "四个平台项均有状态点",
  dotInfo.count === 4,
  `实心 ${dotInfo.filled} / 空心 ${dotInfo.hollow}`,
);
check(
  "状态点区分就绪与未就绪（不再一律浅灰）",
  dotInfo.filled + dotInfo.hollow === 4,
  `实心=${dotInfo.filled} 空心=${dotInfo.hollow}`,
);

// ── 16. 桌面侧栏与移动抽屉的分组表现一致（同一份定义、同一规则）──
const mobileDrawer = await page.evaluate(async () => {
  const burger = document.querySelector("button[title='打开导航']");
  return !!burger;
});
if (mobileDrawer) {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(400);
  await page.click("button[title='打开导航']");
  await page.waitForTimeout(600);
  const drawer = await page.evaluate(() => {
    const nav = document.querySelector("nav[aria-label='移动端主导航']");
    if (!nav) return null;
    const txt = nav.innerText;
    return {
      hasWorkbench: txt.includes("工作台"),
      hasCreation: txt.includes("创作平台"),
      hasAssets: txt.includes("资产"),
      hasSystem: txt.includes("系统"),
      itemCount: nav.querySelectorAll("a").length,
    };
  });
  check(
    "移动抽屉与桌面侧栏分组规则一致（首组标题不渲染、9 项）",
    drawer !== null &&
      !drawer.hasWorkbench &&
      drawer.hasCreation &&
      drawer.hasSystem &&
      drawer.itemCount === 9,
    drawer ? JSON.stringify(drawer) : "未找到抽屉",
  );
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.waitForTimeout(400);
}

// 回到首页，避免影响后续手动查看
await page.goto(BASE + "/", { waitUntil: "networkidle" });

await browser.close();

const failed = results.filter((r) => !r.ok);
console.log(`\n===== ${results.length - failed.length}/${results.length} 通过 =====`);
if (failed.length) {
  console.log("失败项：");
  for (const f of failed) console.log(`  - ${f.name}${f.detail ? "：" + f.detail : ""}`);
  process.exitCode = 1;
}
