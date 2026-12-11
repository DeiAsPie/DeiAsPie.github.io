#!/usr/bin/env node
import { execSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const MIME_TYPES = {
  ".avif": "image/avif",
  ".css": "text/css; charset=utf-8",
  ".html": "text/html; charset=utf-8",
  ".ico": "image/x-icon",
  ".js": "application/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".mjs": "application/javascript; charset=utf-8",
  ".png": "image/png",
  ".svg": "image/svg+xml",
  ".txt": "text/plain; charset=utf-8",
  ".webp": "image/webp",
  ".woff2": "font/woff2",
  ".xml": "application/xml; charset=utf-8",
};

/**
 * Create a deterministic 32-bit PRNG (Mulberry32) from an arbitrary seed string.
 */
function createSeededRng(seed) {
  const hash = createHash("sha256").update(String(seed)).digest();
  let state = hash.readUInt32LE(0);
  return function nextRandom() {
    state = (state + 0x6d2b79f5) | 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * Recursively collect all `index.html` files under `dir`.
 */
function findIndexFiles(dir) {
  if (!fs.existsSync(dir)) {
    return [];
  }
  const results = [];
  const entries = fs.readdirSync(dir, { withFileTypes: true });
  for (const entry of entries) {
    const fullPath = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...findIndexFiles(fullPath));
    } else if (entry.isFile() && entry.name === "index.html") {
      results.push(fullPath);
    }
  }
  return results;
}

/**
 * Return true if the HTML head (first 512 bytes) declares an http-equiv=refresh redirect.
 */
function isMetaRefreshRedirect(filePath) {
  try {
    const fd = fs.openSync(filePath, "r");
    try {
      const buf = Buffer.alloc(512);
      const bytesRead = fs.readSync(fd, buf, 0, buf.length, 0);
      const head = buf.toString("utf8", 0, bytesRead);
      return /http-equiv\s*=\s*["']?refresh/i.test(head);
    } finally {
      fs.closeSync(fd);
    }
  } catch {
    return true;
  }
}

/**
 * Sample between 3 and 5 leaf recommendation URLs (or all if fewer than 3)
 * deterministically from `publicDir` using `seed`.
 */
export function sampleAuditUrls({
  publicDir = "public",
  baseUrl = "http://localhost:8080",
  seed = "",
} = {}) {
  const recDir = path.join(publicDir, "recommendations");
  const excluded = new Set([
    path.normalize(path.join(recDir, "index.html")),
    path.normalize(path.join(recDir, "courses", "index.html")),
  ]);
  const leafPaths = findIndexFiles(recDir)
    .filter((filePath) => {
      const normalized = path.normalize(filePath);
      const slashNormalized = normalized.split(path.sep).join("/");
      if (excluded.has(normalized) || slashNormalized.includes("/page/")) {
        return false;
      }
      return !isMetaRefreshRedirect(filePath);
    })
    .sort();
  if (leafPaths.length === 0) {
    return [];
  }

  const rng = createSeededRng(seed);
  const targetCount = Math.min(leafPaths.length, 3 + Math.floor(rng() * 3));
  const pool = [...leafPaths];
  const selected = [];
  for (let i = 0; i < targetCount; i += 1) {
    const idx = i + Math.floor(rng() * (pool.length - i));
    [pool[i], pool[idx]] = [pool[idx], pool[i]];
    selected.push(pool[i]);
  }

  const cleanBase = baseUrl.replace(/\/+$/, "");
  return selected.map((filePath) => {
    const relDir = path
      .relative(publicDir, path.dirname(filePath))
      .split(path.sep)
      .join("/")
      .replace(/^\/+|\/+$/g, "");
    return `${cleanBase}/${relDir}/`;
  });
}

function splitUrls(raw) {
  if (Array.isArray(raw)) {
    return raw.map((s) => String(s).trim()).filter((s) => s.length > 0);
  }
  return String(raw || "")
    .split(/[\s,]+/)
    .map((s) => s.trim())
    .filter((s) => s.length > 0);
}

function resolveTargetUrls({ urls, publicDir, baseUrl, seed }) {
  const explicit = splitUrls(urls);
  if (explicit.length > 0) {
    return explicit;
  }
  const cleanBase = baseUrl.replace(/\/+$/, "");
  const coreUrls = [
    `${cleanBase}/`,
    `${cleanBase}/about/`,
    `${cleanBase}/recommendations/`,
  ];
  const sampled = sampleAuditUrls({ publicDir, baseUrl: cleanBase, seed });
  return [...coreUrls, ...sampled];
}

function writeTempLighthouseConfig({
  lighthousercPath,
  urls,
  chromePath,
  lighthouseOutputDir,
}) {
  const raw = fs.readFileSync(lighthousercPath, "utf8");
  const cfg = JSON.parse(raw);
  cfg.ci = cfg.ci || {};
  cfg.ci.collect = cfg.ci.collect || {};
  cfg.ci.collect.url = urls;
  cfg.ci.collect.settings = cfg.ci.collect.settings || {};
  cfg.ci.collect.settings.chromePath = chromePath;
  // --no-sandbox is required where unprivileged user namespaces are disabled;
  // space-separated string because lhci appends " --headless=new".
  cfg.ci.collect.settings.chromeFlags = "--no-sandbox";
  if (lighthouseOutputDir) {
    cfg.ci.upload = cfg.ci.upload || {};
    cfg.ci.upload.outputDir = lighthouseOutputDir;
  }
  const tempDir = fs.mkdtempSync(path.join(os.tmpdir(), "lhci-"));
  const configPath = path.join(tempDir, "lighthouserc.json");
  fs.writeFileSync(configPath, JSON.stringify(cfg, null, 2), "utf8");
  return { tempDir, configPath };
}

function resolveStaticFile(rootDir, urlPath) {
  const cleanPath = decodeURIComponent(urlPath.split("?")[0]);
  const candidate = path.resolve(rootDir, cleanPath.replace(/^\/+/, ""));
  if (!candidate.startsWith(rootDir)) {
    return null;
  }
  if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
    return candidate;
  }
  const indexCandidate = path.join(candidate, "index.html");
  if (fs.existsSync(indexCandidate) && fs.statSync(indexCandidate).isFile()) {
    return indexCandidate;
  }
  return null;
}

async function defaultStartServer({ publicDir = "public", port = 8080 }) {
  const rootDir = path.resolve(publicDir);
  if (!fs.existsSync(rootDir) || !fs.statSync(rootDir).isDirectory()) {
    throw new Error(`Static directory does not exist: ${rootDir}`);
  }

  const server = http.createServer((req, res) => {
    const filePath = resolveStaticFile(rootDir, req.url || "/");
    if (!filePath) {
      res.writeHead(404, { "Content-Type": "text/plain; charset=utf-8" });
      res.end("Not Found");
      return;
    }
    const ext = path.extname(filePath).toLowerCase();
    res.writeHead(200, {
      "Content-Type": MIME_TYPES[ext] || "application/octet-stream",
    });
    fs.createReadStream(filePath).pipe(res);
  });

  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, "127.0.0.1", () => {
      server.removeListener("error", reject);
      resolve();
    });
  });

  const addr = server.address();
  const actualPort = typeof addr === "object" && addr ? addr.port : port;
  return {
    baseUrl: `http://localhost:${actualPort}`,
    stop: async () => {
      server.closeAllConnections?.();
      await new Promise((resolve) => server.close(() => resolve()));
    },
  };
}

async function playwrightChromiumPath() {
  let playwright;
  try {
    playwright = await import("playwright");
  } catch (err) {
    throw new Error(`cannot load Playwright (${err.message})`);
  }
  return playwright.chromium.executablePath();
}

async function defaultEnsureChromium() {
  if (process.env.CHROME_PATH) {
    if (!fs.existsSync(process.env.CHROME_PATH)) {
      throw new Error(
        `CHROME_PATH is set to ${process.env.CHROME_PATH}, but no file exists there`,
      );
    }
    return process.env.CHROME_PATH;
  }
  const bundled = await playwrightChromiumPath();
  if (!fs.existsSync(bundled)) {
    try {
      execSync("npx -y playwright install chromium", { stdio: "inherit" });
    } catch (err) {
      const why = err.status === undefined ? err.message : `exit ${err.status}`;
      throw new Error(
        `Chromium install failed (npx playwright install chromium, ${why})`,
      );
    }
  }
  if (!fs.existsSync(bundled)) {
    throw new Error(
      `Chromium not found at ${bundled}. Run: npx playwright install chromium`,
    );
  }
  return bundled;
}

async function defaultRunLighthouse({
  urls,
  chromePath,
  configPath,
  outputDir,
}) {
  fs.mkdirSync(outputDir || "ci/lighthouse", { recursive: true });
  const env = {
    ...process.env,
    CHROME_PATH: chromePath,
    LHCI_CHROME_PATH: chromePath,
    LHCI_COLLECT_CHROME_PATH: chromePath,
    LHCI_COLLECT_SETTINGS_CHROME_PATH: chromePath,
    LIGHTHOUSE_CHROMIUM_PATH: chromePath,
    CHROME_BIN: chromePath,
  };
  const collectTimeout =
    Number(process.env.LHCI_TIMEOUT_MS) ||
    Math.max(360000, urls.length * 60000);
  execSync(`npx -y @lhci/cli collect --config=${configPath}`, {
    stdio: "inherit",
    env,
    timeout: collectTimeout,
  });
  execSync(`npx -y @lhci/cli assert --config=${configPath}`, {
    stdio: "inherit",
    env,
    timeout: 120000,
  });
}

async function defaultRunAxe({ urls, chromePath, outputDir = "ci/axe" }) {
  fs.mkdirSync(outputDir, { recursive: true });
  const { chromium } = await import("playwright");
  const require = createRequire(import.meta.url);

  let axeScriptPath = null;
  let axeInlineSource = null;
  try {
    axeScriptPath = require.resolve("axe-core/axe.min.js");
  } catch {}
  if (!axeScriptPath) {
    try {
      const axeMod = await import("axe-core");
      axeInlineSource = axeMod?.default?.source || axeMod?.source || null;
    } catch {}
  }

  let failed = false;
  const results = [];
  const browser = await chromium.launch({
    headless: true,
    executablePath: chromePath,
  });
  try {
    for (const url of urls) {
      const safe = url.replace(/[^a-z0-9]+/gi, "_").replace(/^_+|_+$/g, "");
      const out = path.join(outputDir, `${safe}.json`);
      const context = await browser.newContext({ bypassCSP: true });
      const page = await context.newPage();
      try {
        await page.goto(url, { waitUntil: "networkidle" });
        if (axeScriptPath) {
          await page.addScriptTag({ path: axeScriptPath });
        } else if (axeInlineSource) {
          await page.addScriptTag({ content: axeInlineSource });
        } else {
          throw new Error("axe-core script not found");
        }
        const axeReport = await page.evaluate(async () => {
          return await axe.run(document, {
            resultTypes: ["violations"],
            reporter: "v2",
          });
        });
        fs.writeFileSync(out, JSON.stringify(axeReport, null, 2));
        results.push({ url, violations: axeReport.violations || [] });
      } catch (err) {
        console.error(
          `AXE execution failed for ${url}: ${err?.message || err}`,
        );
        failed = true;
      } finally {
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
  return { results, failed };
}

function countSevereAxeViolations(axeOutcome) {
  const entries = axeOutcome?.results || [];
  let total = 0;
  for (const entry of entries) {
    const violations = entry?.violations || [];
    for (const violation of violations) {
      if (violation.impact === "serious" || violation.impact === "critical") {
        total += 1;
      }
    }
  }
  return total;
}

/**
 * Orchestrate static server lifecycle, URL resolution, Chromium setup,
 * Lighthouse, and axe audits behind injectable adapters.
 */
export async function runAudits(options = {}, adapters = {}) {
  const {
    only = null,
    urls = null,
    seed = "",
    port = 8080,
    publicDir = "public",
    lighthousercPath = "ci/lighthouserc.json",
    axeOutputDir = "ci/axe",
    lighthouseOutputDir = "ci/lighthouse",
  } = options;

  if (
    only !== null &&
    only !== undefined &&
    only !== "axe" &&
    only !== "lighthouse"
  ) {
    throw new Error(
      `Invalid --only value: ${only}. Expected 'axe' or 'lighthouse'.`,
    );
  }

  const startServer = adapters.startServer || defaultStartServer;
  const ensureChromium = adapters.ensureChromium || defaultEnsureChromium;
  const runLighthouse = adapters.runLighthouse || defaultRunLighthouse;
  const runAxe = adapters.runAxe || defaultRunAxe;

  const server = await startServer({ publicDir, port });
  let tempLhDir = null;
  try {
    const baseUrl = server?.baseUrl || `http://localhost:${port}`;
    const targetUrls = resolveTargetUrls({ urls, publicDir, baseUrl, seed });
    const chromePath = await ensureChromium();

    const runLh = !only || only === "lighthouse";
    const runAx = !only || only === "axe";

    if (runLh) {
      const { tempDir, configPath } = writeTempLighthouseConfig({
        lighthousercPath,
        urls: targetUrls,
        chromePath,
        lighthouseOutputDir,
      });
      tempLhDir = tempDir;
      await runLighthouse({
        urls: targetUrls,
        chromePath,
        configPath,
        outputDir: lighthouseOutputDir,
      });
    }

    if (runAx) {
      const axeOutcome = await runAxe({
        urls: targetUrls,
        chromePath,
        outputDir: axeOutputDir,
      });
      const severeCount = countSevereAxeViolations(axeOutcome);
      if (axeOutcome?.failed || severeCount > 0) {
        throw new Error(
          `AXE audit failed (${severeCount} serious/critical violation(s))`,
        );
      }
    }
  } finally {
    if (tempLhDir) {
      fs.rmSync(tempLhDir, { recursive: true, force: true });
    }
    if (server && typeof server.stop === "function") {
      await server.stop();
    }
  }
}

function defaultSeed() {
  if (process.env.AUDIT_SEED) {
    return process.env.AUDIT_SEED;
  }
  try {
    return execSync("git rev-parse HEAD", {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
    }).trim();
  } catch {
    return new Date().toISOString().slice(0, 10).replace(/-/g, "");
  }
}

function parseCliArgs(argv) {
  const options = {
    only: null,
    urls: null,
    seed: defaultSeed(),
    port: Number(process.env.PORT || 8080),
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg.startsWith("--only=")) {
      options.only = arg.slice("--only=".length);
    } else if (arg === "--only" && i + 1 < argv.length) {
      options.only = argv[++i];
    } else if (arg.startsWith("--urls=")) {
      options.urls = arg.slice("--urls=".length);
    } else if (arg === "--urls" && i + 1 < argv.length) {
      options.urls = argv[++i];
    } else if (arg.startsWith("--seed=")) {
      options.seed = arg.slice("--seed=".length);
    } else if (arg === "--seed" && i + 1 < argv.length) {
      options.seed = argv[++i];
    } else if (arg.startsWith("--port=")) {
      options.port = Number(arg.slice("--port=".length));
    } else if (arg === "--port" && i + 1 < argv.length) {
      options.port = Number(argv[++i]);
    } else {
      throw new Error(`Unknown CLI argument: ${arg}`);
    }
  }

  if (Number.isNaN(options.port) || options.port < 0) {
    throw new Error(`Invalid --port value: ${options.port}`);
  }
  return options;
}

function isMainModule() {
  if (!process.argv[1]) {
    return false;
  }
  try {
    return (
      import.meta.url === pathToFileURL(fs.realpathSync(process.argv[1])).href
    );
  } catch {
    return false;
  }
}

if (isMainModule()) {
  try {
    const options = parseCliArgs(process.argv.slice(2));
    await runAudits(options);
  } catch (err) {
    console.error(`audit failed: ${err?.message || err}`);
    process.exit(1);
  }
}
