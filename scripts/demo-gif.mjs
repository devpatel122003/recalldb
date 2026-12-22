// Records docs/screenshots/demo.gif from a running local server (the same setup as screenshots.mjs).
//
//   python app.py && python -m recalldb serve &
//   node scripts/demo-gif.mjs            # needs ffmpeg; BASE=http://127.0.0.1:8000 by default
//
// Every frame is the real application answering real requests; nothing is mocked.
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");
import { execFileSync } from "node:child_process";
import { mkdtempSync, readdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = join(ROOT, "docs", "screenshots", "demo.gif");
const BASE = process.env.BASE || "http://127.0.0.1:8000";
const SIZE = { width: 1280, height: 760 };
const dir = mkdtempSync(join(tmpdir(), "recalldb-demo-"));

const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: SIZE, recordVideo: { dir, size: SIZE }, colorScheme: "light" });
const p = await ctx.newPage();
const pause = (ms) => p.waitForTimeout(ms);
async function ask(text) {
  await p.fill("#q", "");
  await p.type("#q", text, { delay: 55 });
  await pause(300);
  await p.click("#search-form button[type=submit]");
}

await p.goto(`${BASE}/#/search`);
await p.waitForSelector("#answer-body .quote");
await p.fill("#q", "");
await pause(600);

// 1. One release only: the v1 value, quoted with its citation.
await p.selectOption("#version", "v1");
await ask("retry attempts after failure");
await p.waitForFunction(() => document.querySelectorAll("#answer-body .quote").length === 1);
await pause(2400);

// 2. A comparison across releases: one quotation from each.
await p.selectOption("#version", "");
await ask("How did retry_limit change between v1 and v2?");
await p.waitForFunction(() => document.querySelectorAll("#answer-body .quote").length === 2);
await pause(2600);

// 3. A citation opens the stored source with the exact range highlighted.
await p.click("#answer-body .quote:nth-of-type(2) a");
await p.waitForSelector("#source-text mark");
await pause(2600);
await p.keyboard.press("Escape");
await pause(500);

// 4. Nothing in the documents answers it: say so instead of guessing.
await ask("weather forecast");
await p.waitForFunction(() => document.querySelector("#answer-body .missing")?.textContent.includes("Insufficient"));
await pause(2800);

await ctx.close();
await browser.close();
const video = join(dir, readdirSync(dir).find((f) => f.endsWith(".webm")));
const filters = "fps=10,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=96:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle";
execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-i", video, "-vf", filters, "-loop", "0", OUT]);
rmSync(dir, { recursive: true, force: true });
console.log(`wrote ${OUT}`);
