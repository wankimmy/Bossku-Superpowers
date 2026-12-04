#!/usr/bin/env node
// BosskuAI visual verification: screenshot a URL at phone (390x844) and desktop
// (1440x900) so the model can Read the PNGs and look at what it built.
//
//   node scripts/shot.mjs <url> [outDir] [--wait <ms>] [--no-full] [--widths 320,768]
//
// --widths adds one screenshot per width, for the widths scripts/layout-check.mjs flagged.
//
// Uses Playwright from the current project and the installed Microsoft Edge Stable browser.
import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { isMain } from "../hooks/_lib.mjs";

export const PLAYWRIGHT_HINT = "Run from a project with Playwright already available. For test suites, put Playwright in the test image.";
export const EDGE_HINT = "Use an environment with Microsoft Edge Stable (msedge) available and retry. No browser is downloaded or substituted.";

// Resolve the project dependency without running a package manager.
export async function loadPlaywright({ cwd = process.cwd(), resolve = (id, from) => createRequire(path.join(from, "noop.js")).resolve(id) } = {}) {
  const file = resolve("playwright", cwd);
  return import(pathToFileURL(file).href);
}

export function launchEdge(pw) {
  const chromium = pw.chromium || pw.default?.chromium;
  return chromium.launch({ channel: "msedge" });
}

// The two fixed sizes, then one 900-high viewport for each extra width ("320,768"). Junk and repeats add nothing.
export function viewports(widths = "") {
  const extra = String(widths).split(",").map((w) => parseInt(w, 10)).filter((w) => w >= 200 && w <= 4000 && w !== 390 && w !== 1440);
  return [["phone-390", "390,844"], ["desktop-1440", "1440,900"], ...[...new Set(extra)].map((w) => [`w-${w}`, `${w},900`])];
}

// A page-thrown message is untrusted. Keep it on one line and strip terminal controls.
export const oneLine = (err) => String(err?.message || err).split("\n")[0].replace(/[\x00-\x1f\x7f-\x9f\u2028\u2029]/g, " ").slice(0, 300);

async function main() {
  const args = process.argv.slice(2);
  const urlArg = args.find((a) => /^https?:\/\//.test(a)) || (args[0] && !args[0].startsWith("--") ? args[0] : null);
  let url = null;
  try {
    // a bare host:port gets http://; any other scheme (file:, javascript:) is refused
    const candidate = urlArg && (/^[a-z][a-z0-9+.-]*:\/\//i.test(urlArg) ? urlArg : `http://${urlArg}`);
    if (candidate && /^https?:$/.test(new URL(candidate).protocol)) url = candidate;
  } catch {
    /* usage below */
  }
  if (!url) {
    console.error("usage: node scripts/shot.mjs <url> [outDir] [--wait <ms>] [--no-full] [--widths 320,768]");
    console.error("example: node scripts/shot.mjs http://localhost:3000");
    process.exit(1);
  }
  const waitIdx = args.indexOf("--wait");
  const parsedWait = parseInt(args[waitIdx + 1], 10);
  const wait = waitIdx < 0 || Number.isNaN(parsedWait) ? 1500 : parsedWait;
  if (wait < 0 || wait > 60_000) {
    console.error("screenshot not run: --wait must be between 0 and 60000 milliseconds");
    process.exitCode = 1;
    return;
  }
  const fullPage = !args.includes("--no-full");
  const widthsIdx = args.indexOf("--widths");
  const isValue = (i) => (waitIdx >= 0 && i === waitIdx + 1) || (widthsIdx >= 0 && i === widthsIdx + 1);
  const explicitOut = args.filter((a, i) => !a.startsWith("--") && a !== urlArg && !isValue(i))[0];
  const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
  const outDir = explicitOut || path.join(process.cwd(), ".bossku", "shots", stamp);
  let pw;
  try {
    pw = await loadPlaywright();
  } catch {
    console.error(`screenshot not run: Playwright cannot be resolved.\n${PLAYWRIGHT_HINT}`);
    process.exitCode = 2;
    return;
  }
  let browser;
  try {
    browser = await launchEdge(pw);
  } catch (err) {
    console.error(`screenshot not run: browser did not start: ${oneLine(err)}\n${EDGE_HINT}`);
    process.exitCode = 2;
    return;
  }

  const written = [];
  try {
    fs.mkdirSync(outDir, { recursive: true });
    for (const [name, size] of viewports(widthsIdx >= 0 ? args[widthsIdx + 1] : "")) {
      const out = path.join(outDir, `${name}.png`);
      const [width, height] = size.split(",").map(Number);
      const page = await browser.newPage({ viewport: { width, height } });
      await page.goto(url, { timeout: 30_000 });
      await page.waitForTimeout(wait);
      await page.screenshot({ path: out, fullPage, timeout: 30_000 });
      await page.close();
      written.push(out);
    }
  } catch (err) {
    console.error(`screenshot failed: ${oneLine(err)}`);
    process.exitCode = 2;
    return;
  } finally {
    await browser.close().catch(() => {});
  }
  console.log(written.join("\n"));
  console.log(
    "\nNow Read each PNG and check: hero fits the viewport, nothing overflows at 390, CTA visible, no placeholder blocks, spacing rhythm consistent, contrast readable.",
  );
}

if (isMain(import.meta.url)) main();
