import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, it } from "node:test";
import { runAudits, sampleAuditUrls } from "../scripts/run_audits.mjs";

const tempDirs = [];

function makeTempDir(prefix = "audit-test-") {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
  tempDirs.push(dir);
  return dir;
}

function writePage(publicDir, relPath, html = "<html><body>ok</body></html>") {
  const fullPath = path.join(publicDir, relPath);
  fs.mkdirSync(path.dirname(fullPath), { recursive: true });
  fs.writeFileSync(fullPath, html, "utf8");
}

afterEach(() => {
  while (tempDirs.length > 0) {
    fs.rmSync(tempDirs.pop(), { recursive: true, force: true });
  }
});

describe("sampleAuditUrls", () => {
  it("returns empty array when no leaf recommendation pages exist", () => {
    const publicDir = makeTempDir();
    const urls = sampleAuditUrls({
      publicDir,
      baseUrl: "http://localhost:8080",
      seed: "seed-1",
    });
    assert.deepEqual(urls, []);
  });

  it("returns all available leaf pages when fewer than 3 exist", () => {
    const publicDir = makeTempDir();
    writePage(publicDir, "recommendations/alpha/index.html");
    writePage(publicDir, "recommendations/beta/index.html");

    const urls = sampleAuditUrls({
      publicDir,
      baseUrl: "http://localhost:8080",
      seed: "seed-1",
    });

    assert.equal(urls.length, 2);
    assert.deepEqual(
      new Set(urls),
      new Set([
        "http://localhost:8080/recommendations/alpha/",
        "http://localhost:8080/recommendations/beta/",
      ]),
    );
  });

  it("samples between 3 and 5 leaf pages deterministically for a given seed", () => {
    const publicDir = makeTempDir();
    for (let i = 1; i <= 7; i += 1) {
      writePage(publicDir, `recommendations/tool-${i}/index.html`);
    }

    const first = sampleAuditUrls({
      publicDir,
      baseUrl: "http://localhost:8080/",
      seed: "deterministic-seed",
    });
    const second = sampleAuditUrls({
      publicDir,
      baseUrl: "http://localhost:8080/",
      seed: "deterministic-seed",
    });

    assert.ok(
      first.length >= 3 && first.length <= 5,
      `expected 3..5 URLs, got ${first.length}`,
    );
    assert.deepEqual(first, second);
    assert.equal(new Set(first).size, first.length);
  });

  it("excludes index pages, /page/ pagination, and http-equiv=refresh redirects", () => {
    const publicDir = makeTempDir();
    writePage(publicDir, "recommendations/index.html");
    writePage(publicDir, "recommendations/courses/index.html");
    writePage(publicDir, "recommendations/page/2/index.html");
    writePage(
      publicDir,
      "recommendations/redirect-quoted/index.html",
      '<!doctype html><html><head><meta http-equiv="refresh" content="0; url=/new/"></head></html>',
    );
    writePage(
      publicDir,
      "recommendations/redirect-unquoted/index.html",
      "<!doctype html><html><head><meta http-equiv=refresh content=0;url=/new/></head></html>",
    );
    writePage(publicDir, "recommendations/real-one/index.html");
    writePage(publicDir, "recommendations/courses/real-two/index.html");

    const urls = sampleAuditUrls({
      publicDir,
      baseUrl: "http://localhost:8080",
      seed: "seed-1",
    });

    assert.deepEqual(
      new Set(urls),
      new Set([
        "http://localhost:8080/recommendations/real-one/",
        "http://localhost:8080/recommendations/courses/real-two/",
      ]),
    );
  });
});

describe("runAudits", () => {
  it("fails immediately when static server startup fails without calling Chromium or runners", async () => {
    const publicDir = makeTempDir();
    let chromiumCalled = false;
    let lhCalled = false;
    let axeCalled = false;

    await assert.rejects(
      () =>
        runAudits(
          { publicDir, port: 8080 },
          {
            startServer: async () => {
              throw new Error("port 8080 in use");
            },
            ensureChromium: async () => {
              chromiumCalled = true;
              return "/fake/chrome";
            },
            runLighthouse: async () => {
              lhCalled = true;
            },
            runAxe: async () => {
              axeCalled = true;
              return { results: [], failed: false };
            },
          },
        ),
      /port 8080 in use/,
    );

    assert.equal(chromiumCalled, false);
    assert.equal(lhCalled, false);
    assert.equal(axeCalled, false);
  });

  it("stops the static server when Chromium resolution fails", async () => {
    const publicDir = makeTempDir();
    let serverStopped = false;

    await assert.rejects(
      () =>
        runAudits(
          { publicDir, port: 8080 },
          {
            startServer: async () => ({
              baseUrl: "http://localhost:8080",
              stop: async () => {
                serverStopped = true;
              },
            }),
            ensureChromium: async () => {
              throw new Error("Chromium install failed");
            },
            runLighthouse: async () => {},
            runAxe: async () => ({ results: [], failed: false }),
          },
        ),
      /Chromium install failed/,
    );

    assert.equal(serverStopped, true);
  });

  it("runs only axe when only='axe' and resolves Chromium once", async () => {
    const publicDir = makeTempDir();
    writePage(publicDir, "recommendations/item-1/index.html");
    let chromiumCalls = 0;
    let lhCalls = 0;
    let axeParams = null;

    await runAudits(
      { publicDir, port: 8080, seed: "s1", only: "axe" },
      {
        startServer: async () => ({
          baseUrl: "http://localhost:8080",
          stop: async () => {},
        }),
        ensureChromium: async () => {
          chromiumCalls += 1;
          return "/fake/chromium";
        },
        runLighthouse: async () => {
          lhCalls += 1;
        },
        runAxe: async (params) => {
          axeParams = params;
          return { results: [], failed: false };
        },
      },
    );

    assert.equal(chromiumCalls, 1);
    assert.equal(lhCalls, 0);
    assert.equal(axeParams.chromePath, "/fake/chromium");
    assert.deepEqual(axeParams.urls, [
      "http://localhost:8080/",
      "http://localhost:8080/about/",
      "http://localhost:8080/recommendations/",
      "http://localhost:8080/recommendations/item-1/",
    ]);
  });

  it("runs only lighthouse with temp config and leaves repo clean", async () => {
    const publicDir = makeTempDir();
    const repoLhConfig = path.join(
      process.cwd(),
      "ci/lighthouserc.with.chrome.json",
    );
    let axeCalls = 0;
    let seenConfigPath = null;
    let seenConfigData = null;

    await runAudits(
      {
        publicDir,
        port: 9090,
        only: "lighthouse",
        urls: ["http://localhost:9090/custom/"],
      },
      {
        startServer: async () => ({
          baseUrl: "http://localhost:9090",
          stop: async () => {},
        }),
        ensureChromium: async () => "/fake/chrome-bin",
        runLighthouse: async ({ configPath, urls, chromePath }) => {
          seenConfigPath = configPath;
          seenConfigData = JSON.parse(fs.readFileSync(configPath, "utf8"));
          assert.equal(chromePath, "/fake/chrome-bin");
          assert.deepEqual(urls, ["http://localhost:9090/custom/"]);
        },
        runAxe: async () => {
          axeCalls += 1;
          return { results: [], failed: false };
        },
      },
    );

    assert.equal(axeCalls, 0);
    assert.ok(seenConfigPath.startsWith(os.tmpdir()));
    assert.equal(fs.existsSync(seenConfigPath), false);
    assert.equal(fs.existsSync(repoLhConfig), false);
    assert.deepEqual(seenConfigData.ci.collect.url, [
      "http://localhost:9090/custom/",
    ]);
    assert.equal(
      seenConfigData.ci.collect.settings.chromePath,
      "/fake/chrome-bin",
    );
    assert.equal(
      seenConfigData.ci.collect.settings.chromeFlags,
      "--no-sandbox",
    );
  });

  it("passes when axe reports only moderate/minor violations and fails on serious/critical", async () => {
    const publicDir = makeTempDir();
    const baseAdapters = {
      startServer: async () => ({
        baseUrl: "http://localhost:8080",
        stop: async () => {},
      }),
      ensureChromium: async () => "/fake/chrome",
      runLighthouse: async () => {},
    };

    await runAudits(
      { publicDir, only: "axe" },
      {
        ...baseAdapters,
        runAxe: async () => ({
          results: [
            {
              url: "http://localhost:8080/",
              violations: [{ id: "heading-order", impact: "moderate" }],
            },
          ],
          failed: false,
        }),
      },
    );

    await assert.rejects(
      () =>
        runAudits(
          { publicDir, only: "axe" },
          {
            ...baseAdapters,
            runAxe: async () => ({
              results: [
                {
                  url: "http://localhost:8080/",
                  violations: [{ id: "color-contrast", impact: "serious" }],
                },
              ],
              failed: false,
            }),
          },
        ),
      /serious|critical/i,
    );

    await assert.rejects(
      () =>
        runAudits(
          { publicDir, only: "axe" },
          {
            ...baseAdapters,
            runAxe: async () => ({
              results: [
                {
                  url: "http://localhost:8080/",
                  violations: [{ id: "label", impact: "critical" }],
                },
              ],
              failed: false,
            }),
          },
        ),
      /serious|critical/i,
    );
  });

  it("stops server and cleans temp config when Lighthouse fails", async () => {
    const publicDir = makeTempDir();
    let serverStopped = false;
    let seenConfigPath = null;

    await assert.rejects(
      () =>
        runAudits(
          { publicDir, only: "lighthouse" },
          {
            startServer: async () => ({
              baseUrl: "http://localhost:8080",
              stop: async () => {
                serverStopped = true;
              },
            }),
            ensureChromium: async () => "/fake/chrome",
            runLighthouse: async ({ configPath }) => {
              seenConfigPath = configPath;
              throw new Error("Lighthouse assertion failed");
            },
          },
        ),
      /Lighthouse assertion failed/,
    );

    assert.equal(serverStopped, true);
    assert.ok(seenConfigPath);
    assert.equal(fs.existsSync(seenConfigPath), false);
  });

  it("starts and stops default static server around publicDir and fails on invalid CLI flags", async () => {
    const publicDir = makeTempDir();
    writePage(publicDir, "index.html", "<html><body>home</body></html>");
    let fetchedBody = null;
    let serverBaseUrl = null;

    await runAudits(
      { publicDir, port: 0, only: "axe" },
      {
        ensureChromium: async () => "/fake/chrome",
        runAxe: async ({ urls }) => {
          serverBaseUrl = new URL(urls[0]).origin;
          const res = await fetch(`${serverBaseUrl}/`);
          fetchedBody = await res.text();
          return { results: [], failed: false };
        },
      },
    );

    assert.match(fetchedBody, /home/);
    await assert.rejects(() => fetch(`${serverBaseUrl}/`));

    const badOnly = spawnSync(
      process.execPath,
      ["scripts/run_audits.mjs", "--only=invalid"],
      { encoding: "utf8" },
    );
    assert.notEqual(badOnly.status, 0);
    assert.match(badOnly.stderr, /Invalid --only value/);
  });

  it("stops the run and names the cause when Chromium install fails", () => {
    const work = makeTempDir("chromium-fail-");
    const publicDir = path.join(work, "public");
    writePage(publicDir, "index.html", "<html><body>home</body></html>");
    const fakeBin = path.join(work, "bin");
    fs.mkdirSync(fakeBin, { recursive: true });
    const fakeNpx = path.join(fakeBin, "npx");
    fs.writeFileSync(fakeNpx, "#!/bin/sh\nexit 7\n", { mode: 0o755 });

    const env = { ...process.env };
    delete env.CHROME_PATH;
    env.PATH = `${fakeBin}${path.delimiter}${env.PATH}`;
    env.PLAYWRIGHT_BROWSERS_PATH = path.join(work, "browsers");

    const scriptUrl = new URL("../scripts/run_audits.mjs", import.meta.url)
      .href;
    const result = spawnSync(
      process.execPath,
      [
        "--input-type=module",
        "--eval",
        `import { runAudits } from ${JSON.stringify(scriptUrl)}; runAudits({ publicDir: ${JSON.stringify(publicDir)}, port: 0 }).catch((err) => { console.error(err.message); process.exit(3); });`,
      ],
      { env, encoding: "utf8" },
    );

    assert.equal(result.status, 3, result.stdout + result.stderr);
    assert.match(result.stderr, /Chromium install failed/);
    assert.match(result.stderr, /exit 7/);
  });
});
