// Runs Hugo production build and emits GitHub Actions warning annotations for skipped Odysee feeds.
const { spawnSync } = require("node:child_process");

const FEED_SKIP_WARNING = /^WARN\s+(Odysee feed for channel .+)$/;

const result = spawnSync(
  "hugo",
  ["--minify", "--gc", ...process.argv.slice(2)],
  {
    encoding: "utf8",
    stdio: ["inherit", "pipe", "pipe"],
  },
);

if (result.stdout) {
  process.stdout.write(result.stdout);
}
if (result.stderr) {
  process.stderr.write(result.stderr);
  if (process.env.GITHUB_ACTIONS === "true") {
    for (const line of result.stderr.split(/\r?\n/)) {
      const match = FEED_SKIP_WARNING.exec(line);
      if (match) {
        process.stdout.write(`::warning::${match[1]}\n`);
      }
    }
  }
}

if (result.error) {
  console.error(result.error.message);
  process.exit(1);
}
process.exit(result.status ?? 1);
