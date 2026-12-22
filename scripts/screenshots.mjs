// Real screenshots and basic accessibility checks against a running local server.
//
//   python -m recalldb serve &            # with the `manual` collection indexed (python app.py)
//   node scripts/screenshots.mjs          # BASE=http://127.0.0.1:8000 by default
//
// Writes docs/screenshots/*.png and docs/screenshots/checks.json. Fails (exit 1) if a check fails.
import { createRequire } from "node:module";
// require() so a globally installed Playwright (NODE_PATH) is found as well as a local one.
const { chromium } = createRequire(import.meta.url)("playwright");
import { mkdirSync, writeFileSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = join(ROOT, "docs", "screenshots");
const BASE = process.env.BASE || "http://127.0.0.1:8000";
mkdirSync(OUT, { recursive: true });
const checks = {};
const ok = (name, pass, detail = "") => { checks[name] = { pass: !!pass, detail }; console.log(`${pass ? "PASS" : "FAIL"} ${name} ${detail}`); };

function luminance(hex) {
  const c = hex.replace("#", "").match(/../g).map((x) => parseInt(x, 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}
function contrast(a, b) { const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); }

// Contrast of the palette in app.css, both themes (WCAG AA: 4.5 for text).
const css = readFileSync(join(ROOT, "recalldb", "static", "app.css"), "utf8");
for (const [theme, block] of [["light", css.split("@media (prefers-color-scheme: dark)")[0]], ["dark", css.split("@media (prefers-color-scheme: dark)")[1]]]) {
  const v = Object.fromEntries([...block.matchAll(/--([\w-]+):\s*(#[0-9a-fA-F]{6})/g)].map((m) => [m[1], m[2]]));
  for (const [fg, bg] of [["fg", "bg"], ["muted", "bg"], ["muted", "panel"], ["accent", "bg"], ["accent-fg", "accent"], ["bad", "bg"], ["warn-fg", "warn-bg"], ["fg", "mark"]]) {
    const r = contrast(v[fg], v[bg]);
    ok(`contrast_${theme}_${fg}_on_${bg}`, r >= 4.5, r.toFixed(2));
  }
}

const browser = await chromium.launch();
async function page(opts = {}) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2, ...opts });
  const p = await ctx.newPage();
  const errors = [];
  p.on("pageerror", (e) => errors.push(String(e)));
  p.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  return { ctx, p, errors };
}

// 1. Demo question, desktop light.
{
  const { ctx, p, errors } = await page();
  await p.goto(`${BASE}/#/search`);
  await p.waitForSelector("#answer-body .quote");
  const quotes = await p.$$eval("#answer-body .quote blockquote", (n) => n.map((x) => x.textContent));
  ok("demo_answer_has_two_quotes", quotes.length === 2, JSON.stringify(quotes));
  ok("demo_quotes_v1_2_v2_5", quotes.some((q) => q.includes("to 2.")) && quotes.some((q) => q.includes("to 5.")));
  await p.screenshot({ path: join(OUT, "answer-desktop.png") });

  // Keyboard: tab through the page; every focused control must show an outline.
  await p.goto(`${BASE}/#/search`);
  await p.waitForSelector("#answer-body .quote");
  await p.keyboard.press("Tab");
  const skip = await p.evaluate(() => document.activeElement.textContent);
  ok("keyboard_first_tab_is_skip_link", skip.includes("Skip"), skip);
  const seen = [];
  let unfocusable = 0;
  for (let i = 0; i < 25; i++) {
    await p.keyboard.press("Tab");
    const info = await p.evaluate(() => {
      const el = document.activeElement;
      const s = getComputedStyle(el);
      return { tag: el.tagName, label: (el.getAttribute("aria-label") || el.textContent || el.id || "").trim().slice(0, 30), outline: s.outlineStyle !== "none" && parseFloat(s.outlineWidth) >= 2 };
    });
    seen.push(info);
    if (!info.outline) unfocusable++;
  }
  ok("keyboard_focus_visible_on_all_tab_stops", unfocusable === 0, `${seen.length} stops, ${unfocusable} without outline`);
  ok("keyboard_reaches_search_button", seen.some((s) => s.tag === "BUTTON" && s.label === "Search"));

  // Open the v2 citation with the keyboard-equivalent click and check the highlight.
  await p.click("#answer-body .quote:nth-of-type(2) a");
  await p.waitForSelector("#source-text mark");
  const mark = await p.$eval("#source-text mark", (m) => m.textContent);
  ok("source_highlights_exact_passage", mark.includes("to 5"), mark);
  ok("source_panel_has_focus", await p.evaluate(() => document.activeElement.id === "source"));
  await p.screenshot({ path: join(OUT, "source-desktop.png") });
  await p.keyboard.press("Escape");
  ok("escape_closes_source", await p.$eval("#source", (s) => s.hidden));

  // Abstention.
  await p.fill("#q", "weather forecast");
  await p.click("#search-form button[type=submit]");
  await p.waitForFunction(() => document.querySelector("#answer-body .missing")?.textContent.includes("Insufficient"));
  await p.screenshot({ path: join(OUT, "abstain-desktop.png") });
  ok("abstention_shown", true);

  // Compare view.
  await p.goto(`${BASE}/#/compare`);
  await p.click("#compare-form button[type=submit]");
  await p.waitForSelector("#compare-out .quote");
  ok("compare_shows_both", (await p.$$("#compare-out .quote")).length === 2);
  await p.screenshot({ path: join(OUT, "compare-desktop.png") });

  // Library with a rejected scanned PDF (real failure reason from the server).
  await p.goto(`${BASE}/#/library`);
  // A well-formed one-page PDF with no text (what a scan without OCR looks like to a parser).
  const objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << >> >>"];
  let body = "%PDF-1.4\n";
  const offsets = objs.map((o, i) => { const at = body.length; body += `${i + 1} 0 obj\n${o}\nendobj\n`; return at; });
  const xref = body.length;
  body += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n` + offsets.map((o) => `${String(o).padStart(10, "0")} 00000 n \n`).join("");
  body += `trailer\n<< /Size ${objs.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  const pdf = Buffer.from(body, "latin1");
  await p.setInputFiles("#file", { name: "scanned-manual-v3.pdf", mimeType: "application/pdf", buffer: pdf });
  await p.click("#upload-form button[type=submit]");
  await p.waitForFunction(() => [...document.querySelectorAll("#jobs td.reason")].some((td) => td.textContent.length > 0), null, { timeout: 30000 });
  const reasons = await p.$$eval("#jobs td.reason", (tds) => tds.map((td) => td.textContent).filter(Boolean));
  const reason = reasons.find((r) => r.includes("no extractable text")) || reasons.join(" | ");
  ok("library_shows_failure_reason", /no extractable text/.test(reason) && /OCR is not available/.test(reason), reason);
  await p.screenshot({ path: join(OUT, "library-desktop.png") });
  ok("no_console_errors_desktop", errors.length === 0, errors.join(" | "));
  await ctx.close();
}

// 2. Phone width, 390 px.
{
  const { ctx, p, errors } = await page({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  await p.goto(`${BASE}/#/search`);
  await p.waitForSelector("#answer-body .quote");
  const overflow = await p.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  ok("mobile_no_horizontal_scroll", overflow <= 0, `overflow ${overflow}px`);
  await p.screenshot({ path: join(OUT, "answer-mobile.png"), fullPage: false });
  ok("no_console_errors_mobile", errors.length === 0, errors.join(" | "));
  await ctx.close();
}

// 3. Dark theme, reduced motion, 200% text zoom.
{
  const { ctx, p } = await page({ colorScheme: "dark", reducedMotion: "reduce" });
  await p.goto(`${BASE}/#/search`);
  await p.waitForSelector("#answer-body .quote");
  // A query the result cache has not seen, so the per-stage latency bars are drawn.
  await p.fill("#q", `retry_limit attempts ${Date.now()}`);
  await p.click("#search-form button[type=submit]");
  await p.waitForSelector("#latency .bar");
  await p.fill("#q", "Which retry setting changed?");
  await p.click("#search-form button[type=submit]");
  await p.waitForSelector("#answer-body .quote");
  const transition = await p.$eval(".bar", (b) => getComputedStyle(b).transitionDuration);
  ok("reduced_motion_disables_transitions", transition === "0s", transition);
  await p.screenshot({ path: join(OUT, "answer-dark.png") });
  await p.evaluate(() => { document.documentElement.style.fontSize = "200%"; });
  const overflow = await p.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  ok("text_zoom_200_no_horizontal_scroll", overflow <= 0, `overflow ${overflow}px`);
  await ctx.close();
}

// 4. A deep link opened by another principal must not reveal the passage.
{
  const { ctx, p } = await page({ viewport: { width: 1000, height: 700 }, deviceScaleFactor: 1 });
  await p.goto(`${BASE}/`);
  await p.evaluate(() => localStorage.setItem("principal", "mallory"));
  await p.goto(`${BASE}/#/source/manual/retry_limit-v2-0`);
  await p.reload();  // a fresh load, as when someone else opens the shared link
  await p.waitForSelector("#source-text .error");
  const txt = await p.$eval("#source", (s) => s.textContent);
  ok("deep_link_does_not_leak", txt.includes("Not found") && !txt.includes("retry_limit sets"), txt.slice(0, 80));
  await ctx.close();
}

// 5. 404 for unknown API paths and the social preview image.
{
  const { ctx, p } = await page({ viewport: { width: 1280, height: 640 }, deviceScaleFactor: 1 });
  const r = await p.goto(`${BASE}/no-such-page`);
  ok("unknown_path_404", r.status() === 404, String(r.status()));
  await p.goto("file://" + join(ROOT, "docs", "launch", "social-preview.html"));
  await p.screenshot({ path: join(ROOT, "docs", "launch", "social-preview.png") });
  await ctx.close();
}

await browser.close();
writeFileSync(join(OUT, "checks.json"), JSON.stringify(checks, null, 1) + "\n");
const failed = Object.entries(checks).filter(([, v]) => !v.pass).map(([k]) => k);
console.log(failed.length ? `FAILED: ${failed.join(", ")}` : "all checks passed");
process.exit(failed.length ? 1 : 0);
