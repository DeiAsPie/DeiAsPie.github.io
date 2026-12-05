import { execSync } from "node:child_process";
import fs from "node:fs";

// One URL rule for both browser audit runners: commas and whitespace separate entries.
export function splitUrls(raw) {
  return (raw || "")
    .split(/[\s,]+/)
    .map((s) => s.trim())
    .filter((s) => s.length > 0);
}

// Playwright's own Chromium path. The file may not exist yet.
async function playwrightChromiumPath() {
  let playwright;
  try {
    playwright = await import("playwright");
  } catch (err) {
    throw new Error(`cannot load Playwright (${err.message})`);
  }
  return playwright.chromium.executablePath();
}

// Lookup only. CHROME_PATH wins when the caller sets it. The caller passes the
// Playwright path when it already has it.
export async function findChromium(bundled = null) {
  if (process.env.CHROME_PATH) {
    if (!fs.existsSync(process.env.CHROME_PATH)) {
      throw new Error(
        `CHROME_PATH is set to ${process.env.CHROME_PATH}, but no file exists there`,
      );
    }
    return process.env.CHROME_PATH;
  }
  const path = bundled ?? (await playwrightChromiumPath());
  if (!fs.existsSync(path)) {
    throw new Error(
      `Chromium not found at ${path}. Run: npx playwright install chromium`,
    );
  }
  return path;
}

// Finds Chromium, and runs one install when it is missing. An install failure stops the run.
export async function setUpChromium() {
  const bundled = process.env.CHROME_PATH
    ? null
    : await playwrightChromiumPath();
  if (bundled && !fs.existsSync(bundled)) {
    try {
      execSync("npx -y playwright install chromium", { stdio: "inherit" });
    } catch (err) {
      const why = err.status === undefined ? err.message : `exit ${err.status}`;
      throw new Error(
        `Chromium install failed (npx playwright install chromium, ${why})`,
      );
    }
  }
  return findChromium(bundled);
}
