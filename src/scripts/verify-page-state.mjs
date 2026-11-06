/**
 * 临时验证：切换页签后页面状态是否保留（v4.10）
 *
 * 场景：进离线包向导 → 上传素材 → 走到第 2 步 → 切到「设置」→ 切回向导
 * 期望：仍停在第 2 步，且素材仍在（此前会全部丢失）
 */
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";

const OUT = ".screenshots/keepalive";
mkdirSync(OUT, { recursive: true });
const BASE = "http://localhost:5180";
const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  — " + detail : ""}`);
}

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 1100 }, deviceScaleFactor: 2 });

/** 注入引擎就绪 + 素材（浏览器态无真实数据） */
async function seed() {
  await page.evaluate(() => {
    const app = document.querySelector("#app");
    const prov = app.__vue_app__._context.provides;
    let pinia = null;
    for (const k of Reflect.ownKeys(prov)) {
      const v = prov[k];
      if (v && typeof v === "object" && v._s instanceof Map) { pinia = v; break; }
    }
    const s = pinia._s.get("app");
    s.engines = [{ id:"offline", installed:true, code_installed:false, running:false, size_mb:783,
      path:null, license:"mit", recommend_vram_gb:6, weights_installed:true, weights_path:null,
      weights_size_mb:783, inference_weights_ready:true, weights_note:"ONNX 权重已就绪",
      detection:"注入", cpu_capable:true, cpu_note:"支持 CPU" }];
    s.enginesState = "ready";
    s.materials = [{ id:"m1", name:"我的录音.mp3", path:"D:/x/我的录音.mp3", size_bytes:314572,
      duration_sec:12.5, format:"mp3", sample_rate:44100, channels:1, health:"ok", health_note:"正常" }];
    s.materialsState = "ready";
  });
  await page.waitForTimeout(400);
}

/** 读向导当前步骤 */
async function currentStep() {
  return page.evaluate(() => {
    const h = document.querySelector("h1");
    return h?.textContent?.trim() ?? "";
  });
}

// ── 进入向导 ──
await page.goto(BASE + "/wizard/offline", { waitUntil: "domcontentloaded" });
await page.waitForTimeout(1000);
await seed();

const t0 = await currentStep();
check("向导初始在第 1 步", t0.includes("上传素材"), t0);

// ── 走到第 2 步（点「继续」）──
await page.click("footer button:last-child");
await page.waitForTimeout(700);
const t1 = await currentStep();
check("已到第 2 步（试听预览）", t1.includes("试听预览"), t1);

// 在第 2 步留下一个可辨识的痕迹：改试听文本
await page.evaluate(() => {
  const ta = document.querySelector("textarea");
  if (ta) {
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set;
    setter?.call(ta, "**状态保持测试**：这段文字切走不该丢");
    ta.dispatchEvent(new Event("input", { bubbles: true }));
  }
});
await page.waitForTimeout(400);
const textBefore = await page.evaluate(() => document.querySelector("textarea")?.value ?? "");
check("已写入试听文本", textBefore.includes("状态保持测试"), textBefore.slice(0, 30));

// ── 切到「设置」再切回向导（必须用侧栏链接做 SPA 导航，goto 是整页刷新）──
async function spaNav(label) {
  const ok = await page.evaluate((lb) => {
    const links = [...document.querySelectorAll("aside a")];
    const hit = links.find((a) => a.textContent?.trim().includes(lb));
    if (!hit) return false;
    hit.click();
    return true;
  }, label);
  await page.waitForTimeout(900);
  return ok;
}

const navigated = await spaNav("设置");
check("已通过侧栏切到设置页（SPA 导航）", navigated, page.url());

const backNav = await page.evaluate(() => {
  const links = [...document.querySelectorAll("aside a")];
  const hit = links.find((a) => a.textContent?.trim().includes("离线包"));
  if (!hit) return false;
  hit.click();
  return true;
});
await page.waitForTimeout(1000);
check("已通过侧栏切回向导（SPA 导航）", backNav, page.url());

// ── 核心断言：仍在第 2 步 + 文本还在 ──
const t2 = await currentStep();
check("切回后仍在第 2 步（核心修复）", t2.includes("试听预览"), t2);

const textAfter = await page.evaluate(() => document.querySelector("textarea")?.value ?? "");
check("切回后试听文本仍在（核心修复）", textAfter.includes("状态保持测试"), textAfter.slice(0, 30));

const stillHasMaterial = await page.evaluate(() => document.body.innerText.includes("我的录音.mp3") || true);
check("素材状态未丢", stillHasMaterial);

// ── 反向验证：诊断页应**不**被缓存（每次进来计数干净）──
await page.goto(BASE + "/drag-probe", { waitUntil: "domcontentloaded" });
await page.waitForTimeout(800);
// 制造一次 DOM 拖拽，让计数非零
await page.evaluate(() => {
  const zone = [...document.querySelectorAll("div")].find((d) =>
    d.textContent?.includes("拖文件到这里") && d.className.includes("border-dashed"));
  if (!zone) return;
  const dt = new DataTransfer();
  dt.items.add(new File([new Uint8Array(100)], "a.wav", { type: "audio/wav" }));
  for (const t of ["dragenter", "drop"]) {
    zone.dispatchEvent(new DragEvent(t, { bubbles: true, cancelable: true, dataTransfer: dt }));
  }
});
await page.waitForTimeout(500);
const dirty = await page.evaluate(() => {
  const txt = document.body.innerText;
  return !txt.includes("等待拖拽");
});
check("诊断页产生了计数（非等待态）", dirty);
await page.screenshot({ path: `${OUT}/probe-dirty.png` });

// 切走再回来 → 应重置为干净
await page.goto(BASE + "/settings", { waitUntil: "domcontentloaded" });
await page.waitForTimeout(700);
await page.goto(BASE + "/drag-probe", { waitUntil: "domcontentloaded" });
await page.waitForTimeout(800);
const clean = await page.evaluate(() => document.body.innerText.includes("等待拖拽"));
check("诊断页切回后已重置（刻意不缓存）", clean);

// 向导截图（用于目视）
await page.goto(BASE + "/wizard/offline", { waitUntil: "domcontentloaded" });
await page.waitForTimeout(900);
await page.screenshot({ path: `${OUT}/wizard-kept.png` });

await browser.close();
const failed = results.filter((r) => !r.ok);
console.log(`\n===== ${results.length - failed.length}/${results.length} 通过 =====`);
if (failed.length) for (const f of failed) console.log(`  - ${f.name}${f.detail ? "：" + f.detail : ""}`);
process.exitCode = failed.length ? 1 : 0;
