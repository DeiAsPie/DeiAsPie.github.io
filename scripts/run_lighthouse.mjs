#!/usr/bin/env node
import { execSync } from "node:child_process";
import fs from "node:fs";
import { setUpChromium, splitUrls } from "./browser_setup.mjs";

const urls = splitUrls(process.env.LH_URLS);
if (urls.length === 0) {
  console.error("No LH_URLS provided");
  process.exit(2);
}

// Ensure output dir exists
fs.mkdirSync("ci/lighthouse", { recursive: true });

// Find Chromium, or install it once. A run without Chromium stops here, so the
// no-sandbox setting below is never dropped without a message.
let chromePath;
try {
  chromePath = await setUpChromium();
} catch (err) {
  console.error(`Lighthouse audit stopped: ${err.message}`);
  process.exit(1);
}
const env = { ...process.env };
env.CHROME_PATH = chromePath;
env.LHCI_CHROME_PATH = chromePath;
env.LHCI_COLLECT_CHROME_PATH = chromePath;
env.LHCI_COLLECT_SETTINGS_CHROME_PATH = chromePath;
env.LIGHTHOUSE_CHROMIUM_PATH = chromePath;
env.CHROME_BIN = chromePath;
console.error(`[lhci] Using Chrome at: ${chromePath}`);

// Write a temporary config that injects chromePath and LH_URLS for collect
let cfgPath = "ci/lighthouserc.json";
try {
  const raw = fs.readFileSync("ci/lighthouserc.json", "utf8");
  const cfg = JSON.parse(raw);
  cfg.ci = cfg.ci || {};
  cfg.ci.collect = cfg.ci.collect || {};
  cfg.ci.collect.url = urls;
  cfg.ci.collect.settings = cfg.ci.collect.settings || {};
  cfg.ci.collect.settings.chromePath = chromePath;
  // --no-sandbox is required wherever unprivileged user namespaces are
  // disabled (Ubuntu 23.10+ under AppArmor, most containers, GitHub's
  // runner images). Without it Chrome aborts with "No usable sandbox!"
  // before the debugging port ever opens.
  // Must be a space-separated string: lhci concatenates this value with
  // " --headless=new", so an array turns into "a,b --headless=new" and every
  // flag but the last is lost.
  cfg.ci.collect.settings.chromeFlags = "--no-sandbox";
  fs.mkdirSync("ci", { recursive: true });
  fs.writeFileSync(
    "ci/lighthouserc.with.chrome.json",
    JSON.stringify(cfg, null, 2),
  );
  cfgPath = "ci/lighthouserc.with.chrome.json";
} catch (err) {
  console.error("Failed to generate Lighthouse CI config:", err);
  process.exit(1);
}

const collectTimeout =
  Number(process.env.LHCI_TIMEOUT_MS) || Math.max(360000, urls.length * 60000);

try {
  execSync(`npx -y @lhci/cli collect --config=${cfgPath}`, {
    stdio: "inherit",
    env,
    timeout: collectTimeout,
  });
  execSync(`npx -y @lhci/cli assert --config=${cfgPath}`, {
    stdio: "inherit",
    env,
    timeout: 120000,
  });
} catch (err) {
  console.error("Lighthouse CI failed:", err.message || err);
  process.exit(err.status || 1);
}
